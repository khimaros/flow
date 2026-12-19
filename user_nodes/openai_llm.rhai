fn spec() {
    return #{
        name: "OpenAI_LLM",
        title: "OpenAI Text Generation",
        category: "Generative",
        description: "Query an OpenAI-compatible LLM endpoint, optionally with tool calling",
        inputs: [
            #{
                name: "api_base",
                "type": "string",
                "default": "https://api.openai.com/v1",
                description: "API base URL",
                env_var: "OPENAI_API_BASE"
            },
            #{
                name: "api_key",
                "type": "string",
                ui: "password",
                description: "API key",
                env_var: "OPENAI_API_KEY"
            },
            #{
                name: "model",
                "type": "string",
                ui: "dynamic_select",
                "default": "llm-1",
                description: "model ID",
                depends_on: ["api_base", "api_key"]
            },
            #{
                name: "system_prompt",
                "type": "string",
                ui: "textarea",
                "default": "You are a helpful assistant.",
                description: "system instruction"
            },
            #{
                name: "prompt",
                "type": "string",
                ui: "textarea",
                required: true,
                description: "user prompt"
            },
            #{
                name: "tools",
                "type": "list",
                ui: "dynamic_multi_select",
                depends_on: [],
                description: "node types to expose to the model as callable tools"
            },
            #{
                name: "json_schema",
                "type": "object",
                ui: "textarea",
                description: "JSON schema for structured output (llama.cpp compatible, leave empty for free-form text)"
            },
            #{
                name: "temperature",
                "type": "float",
                description: "sampling temperature"
            },
            #{
                name: "seed",
                "type": "integer",
                description: "random seed"
            },
            #{
                name: "max_turns",
                "type": "integer",
                "default": 10,
                description: "maximum conversation turns (0 = unlimited)"
            },
            #{
                name: "max_tokens",
                "type": "integer",
                description: "maximum tokens to generate"
            },
            #{
                name: "thinking_budget_tokens",
                "type": "integer",
                description: "max thinking tokens for reasoning models"
            }
        ],
        outputs: [
            #{ name: "text", "type": "string", description: "final-turn response text" },
            #{ name: "thinking", "type": "string", description: "final-turn thinking content (if supported)" },
            #{ name: "usage", "type": "object", description: "token usage statistics (summed across tool iterations)" },
            #{ name: "messages", "type": "list", description: "full conversation transcript: system/user/assistant/tool messages (tool calls are embedded on assistant turns and tool results follow as role:tool messages)" }
        ]
    };
}

// what a declared input type accepts from a tool call, as rhai reports it.
// `any` and `file` take whatever fits: a file is a path string or an object
// carrying one, and a float is happy with a whole number.
const ARG_TYPES = #{
    string: ["string"],
    integer: ["i64"],
    float: ["f64", "i64"],
    boolean: ["bool"],
    list: ["array"],
    object: ["map"],
    file: ["string", "map"],
};

// closing every rejection the same way: the model's next turn should be a
// corrected call, and it can only manage that if it knows what is on offer.
const RETRY_HINT = "re-issue the call with corrected arguments.";

fn comma_list(items) {
    let out = "";
    for item in items {
        if out != "" { out += ", "; }
        out += item;
    }
    return out;
}

// "url (string, required), query (string, required)" -- the tool's parameters as
// a model should see them when it got them wrong.
fn params_line(spec) {
    let parts = [];
    for inp in spec.inputs {
        let part = inp.name + " (" + inp["type"];
        if inp.required == true { part += ", required"; }
        parts.push(part + ")");
    }
    return comma_list(parts);
}

fn type_accepted(declared, value) {
    if declared == "any" { return true; }
    let accepted = global::ARG_TYPES[declared];
    if accepted == () { return true; }
    return accepted.contains(type_of(value));
}

// check one tool call against the tool's declared schema BEFORE dispatching it.
// returns #{ args, error }; a non-empty error is meant to be handed back as the
// tool result rather than thrown.
//
// the engine's own rejections are written for a workflow author -- "missing
// required input 'query' for node xml_select_node" names an inner node the model
// never saw -- and a model cannot act on that. checking here also keeps the
// model to the tools it was offered: dispatch_node will run ANY registered node,
// so without this a workflow advertising one harmless tool could still be talked
// into ShellCommand.
fn check_tool_call(tool_name, tool_names, raw_args) {
    let out = #{ args: #{}, error: "" };

    if !tool_names.contains(tool_name) {
        out.error = "unknown tool '" + tool_name + "'. available tools: "
            + comma_list(tool_names) + ". " + global::RETRY_HINT;
        return out;
    }

    let spec = node_spec(tool_name);
    let accepted = "accepted parameters: " + params_line(spec) + ".";

    if raw_args != () && raw_args != "" {
        try {
            out.args = parse_json(raw_args);
        } catch (e) {
            out.error = tool_name + ": arguments were not valid JSON (" + to_string(e)
                + "). send one JSON object. " + accepted + " " + global::RETRY_HINT;
            return out;
        }
    }
    if type_of(out.args) != "map" {
        out.error = tool_name + ": arguments must be a JSON object, got "
            + type_of(out.args) + ". " + accepted + " " + global::RETRY_HINT;
        out.args = #{};
        return out;
    }

    let declared = #{};
    for inp in spec.inputs { declared[inp.name] = inp; }

    let problems = [];
    for key in out.args.keys() {
        if declared[key] == () { problems.push("unknown parameter '" + key + "'"); }
    }
    for inp in spec.inputs {
        let value = out.args[inp.name];
        if value == () {
            if inp.required == true {
                problems.push("missing required parameter '" + inp.name + "'");
            }
        } else if !type_accepted(inp["type"], value) {
            problems.push("parameter '" + inp.name + "' expects " + inp["type"]
                + ", got " + type_of(value));
        }
    }

    if problems.len > 0 {
        out.error = tool_name + ": invalid arguments -- " + comma_list(problems) + ". "
            + accepted + " " + global::RETRY_HINT;
    }
    return out;
}

// reassemble a single chat-completion turn from an SSE events array.
// returns #{ content, thinking, tool_calls, usage } where tool_calls is an
// array of #{ id, name, arguments } (arguments is a JSON string).
fn reassemble_turn(events) {
    let content = "";
    let thinking = "";
    let usage = #{};
    // tool_calls accumulator keyed by index; rebuilt into an ordered array at end.
    let tc_by_index = #{};

    for ev in events {
        if ev.event != "message" { continue; }
        let choices = ev.data.choices;
        if choices != () && type_of(choices) == "array" && choices.len > 0 {
            let delta = choices[0].delta;
            if delta != () {
                if delta.content != () { content += delta.content; }
                if delta.reasoning_content != () { thinking += delta.reasoning_content; }
                if delta.tool_calls != () && type_of(delta.tool_calls) == "array" {
                    for tc in delta.tool_calls {
                        // tool_calls deltas arrive as fragments keyed by `index`.
                        // first fragment carries id+name; subsequent ones append
                        // to `function.arguments`. servers vary, so be permissive.
                        let idx = if tc.index != () { tc.index } else { 0 };
                        let key = idx.to_string();
                        let acc = if tc_by_index[key] != () { tc_by_index[key] } else { #{ id: "", name: "", arguments: "" } };
                        if tc.id != () { acc.id = tc.id; }
                        if tc.function != () {
                            if tc.function.name != () && tc.function.name != "" { acc.name = tc.function.name; }
                            if tc.function.arguments != () { acc.arguments += tc.function.arguments; }
                        }
                        tc_by_index[key] = acc;
                    }
                }
            }
        }
        if ev.data.usage != () { usage = ev.data.usage; }
    }

    // ordered array by numeric index. assumes contiguous from 0; in practice
    // OpenAI emits them that way.
    let tool_calls = [];
    let idx = 0;
    loop {
        let key = idx.to_string();
        if tc_by_index[key] == () { break; }
        tool_calls.push(tc_by_index[key]);
        idx += 1;
    }

    return #{
        content: content,
        thinking: thinking,
        tool_calls: tool_calls,
        usage: usage
    };
}

// non-streaming fallback for one turn. returns the same shape as reassemble_turn.
// parse a non-streamed chat-completion body into the same turn shape that
// reassemble_turn produces. shared by the explicit non-stream fetch and by
// servers that ignore `stream` and return a 200 json payload to an sse request.
fn parse_turn_body(rbody) {
    let content = "";
    let thinking = "";
    let tool_calls = [];
    let usage = #{};
    let choices = rbody.choices;
    if choices != () && type_of(choices) == "array" && choices.len > 0 {
        let msg = choices[0].message;
        if msg != () {
            if msg.content != () && msg.content != "" { content = msg.content; }
            if msg.reasoning_content != () { thinking = msg.reasoning_content; }
            if msg.tool_calls != () && type_of(msg.tool_calls) == "array" {
                for tc in msg.tool_calls {
                    let entry = #{ id: "", name: "", arguments: "" };
                    if tc.id != () { entry.id = tc.id; }
                    if tc.function != () {
                        if tc.function.name != () { entry.name = tc.function.name; }
                        if tc.function.arguments != () { entry.arguments = tc.function.arguments; }
                    }
                    tool_calls.push(entry);
                }
            }
        }
    }
    if rbody.usage != () { usage = rbody.usage; }
    return #{ content: content, thinking: thinking, tool_calls: tool_calls, usage: usage };
}

fn fetch_turn_nonstream(url, upstream_url, body, headers) {
    let resp = http_request("POST", url, body, headers, #{});
    if resp.status != 200 {
        resp = http_request("POST", upstream_url, body, headers, #{});
    }
    if resp.status != 200 {
        throw "API Error " + resp.status + ": " + to_string(resp.body);
    }
    return parse_turn_body(resp.body);
}

// accumulate usage stats across tool-call iterations. mutates `acc` in place.
fn accumulate_usage(acc, turn_usage) {
    if turn_usage == () || type_of(turn_usage) != "map" { return; }
    for k in turn_usage.keys() {
        let v = turn_usage[k];
        if type_of(v) == "i64" || type_of(v) == "int" {
            let prev = if acc[k] != () { acc[k] } else { 0 };
            acc[k] = prev + v;
        } else if acc[k] == () {
            acc[k] = v;
        }
    }
}

fn execute(inputs) {
    let api_base = inputs.api_base;
    if api_base.len > 0 && api_base.sub_string(api_base.len - 1) == "/" {
        api_base = api_base.sub_string(0, api_base.len - 1);
    }

    let api_key = inputs.api_key;

    let headers = #{
        "Content-Type": "application/json",
        "Authorization": "Bearer " + api_key
    };

    let messages = [
        #{ role: "system", content: inputs.system_prompt },
        #{ role: "user", content: inputs.prompt }
    ];

    // build base request body with shared params
    let base_body = #{ model: inputs.model };
    if inputs.temperature != () { base_body.temperature = inputs.temperature; }
    if inputs.seed != () { base_body.seed = inputs.seed; }
    if inputs.max_tokens != () { base_body.max_tokens = inputs.max_tokens; }
    if inputs.thinking_budget_tokens != () { base_body.thinking_budget_tokens = inputs.thinking_budget_tokens; }
    if inputs.json_schema != () && inputs.json_schema != "" {
        let schema = inputs.json_schema;
        if type_of(schema) == "string" { schema = parse_json(schema); }
        base_body.response_format = #{ "type": "json_object", schema: schema };
    }

    // build tool definitions if any tools requested. an empty/missing `tools`
    // input degrades to the original (tool-free) chat-completion path.
    let tool_names = [];
    if inputs.tools != () && type_of(inputs.tools) == "array" {
        for t in inputs.tools {
            if type_of(t) == "string" && t != "" { tool_names.push(t); }
        }
    }
    let has_tools = tool_names.len > 0;
    if has_tools {
        let tool_defs = [];
        for tn in tool_names {
            tool_defs.push(node_to_openai_tool(tn));
        }
        base_body.tools = tool_defs;
        base_body.tool_choice = "auto";
        log("openai_llm: agent loop enabled with " + tool_names.len + " tool(s): " + to_string(tool_names));
    }

    let server_base = api_base;
    if api_base.len >= 3 && api_base.sub_string(api_base.len - 3) == "/v1" {
        server_base = api_base.sub_string(0, api_base.len - 3);
    }
    let url = api_base + "/chat/completions";
    let upstream_url = server_base + "/upstream/" + inputs.model + "/v1/chat/completions";

    let sse_options = #{
        emit: [
            #{ event: "message", path: "/choices/0/delta/content", output: "text" },
            #{ event: "message", path: "/choices/0/delta/reasoning_content", output: "thinking" }
        ]
    };

    let final_content = "";
    let final_thinking = "";
    let cumulative_usage = #{};
    let total_tool_calls = 0;
    // 0 (or unset) = unlimited turns. otherwise decrements each round and we
    // break out when it goes negative.
    let max_t = if inputs.max_turns != () { inputs.max_turns } else { 10 };
    let unlimited_turns = max_t <= 0;
    let budget = max_t;
    let iteration = 0;

    // truncate long values for log readability (preserves head + tail)
    let log_truncate = |s, n| {
        let str = to_string(s);
        if str.len <= n { return str; }
        return str.sub_string(0, n) + "...(" + (str.len - n) + " more)";
    };

    // emit the initial system + user messages before any LLM round-trip, so
    // downstream nodes show the prompt context immediately rather than only
    // after the first assistant turn arrives.
    emit_output_value("messages", messages);

    loop {
        iteration += 1;
        if has_tools {
            let budget_str = if unlimited_turns { "unlimited" } else { to_string(budget) };
            log("openai_llm: turn " + iteration + " (budget=" + budget_str + ") messages=" + messages.len);
        }
        // assemble per-iteration body. `messages` grows as the conversation does.
        let body = base_body;
        body.messages = messages;

        // streaming path: content + thinking emit live; tool_calls reassembled
        // from the events array after the stream completes (partial JSON
        // argument fragments would be useless to a UI listener).
        let sse_body = body;
        sse_body.stream = true;
        sse_body.stream_options = #{ include_usage: true };

        let response = http_request_sse("POST", url, sse_body, headers, sse_options);
        if response.status != 200 {
            log("sse request failed (" + response.status + "): " + to_string(response.body) + ", trying upstream sse: " + upstream_url);
            response = http_request_sse("POST", upstream_url, sse_body, headers, sse_options);
        }

        let turn = #{};
        if response.status == 200 {
            if response.body_base64 != () {
                // server ignored `stream` and returned a 200 json payload.
                turn = parse_turn_body(parse_json(decode_base64_text(response.body_base64)));
            } else {
                turn = reassemble_turn(response.events);
            }
        } else {
            log("sse upstream also failed (" + response.status + "): " + to_string(response.body) + ", falling back to non-streaming");
            turn = fetch_turn_nonstream(url, upstream_url, body, headers);
        }

        accumulate_usage(cumulative_usage, turn.usage);

        // append assistant turn to the running transcript. content +
        // reasoning_content are both stored per-turn so the `messages` output
        // gives callers full intermediate context. tool_calls are stored
        // verbatim in the structure the server expects on the next request.
        let assistant_msg = #{ role: "assistant", content: turn.content };
        if turn.thinking != () && turn.thinking != "" {
            assistant_msg.reasoning_content = turn.thinking;
        }
        if turn.tool_calls.len > 0 {
            let oa_tool_calls = [];
            for tc in turn.tool_calls {
                oa_tool_calls.push(#{
                    id: tc.id,
                    "type": "function",
                    function: #{ name: tc.name, arguments: tc.arguments }
                });
            }
            assistant_msg.tool_calls = oa_tool_calls;
        }
        messages.push(assistant_msg);
        // stream the running transcript so downstream nodes see assistant
        // turns as they complete (mirrors how tool_calls streams below).
        emit_output_value("messages", messages);

        // terminal turn: no tool calls -- this is the final answer.
        if turn.tool_calls.len == 0 {
            final_content = turn.content;
            final_thinking = turn.thinking;
            if has_tools {
                log("openai_llm: agent done after " + iteration + " turn(s), " + total_tool_calls + " tool call(s)");
            }
            break;
        }

        // summarize the model's tool-call request before dispatch
        let tc_names = [];
        for tc in turn.tool_calls { tc_names.push(tc.name); }
        log("openai_llm: model requested " + turn.tool_calls.len + " tool call(s): " + to_string(tc_names));

        if !unlimited_turns {
            budget -= 1;
            if budget < 0 {
                throw "openai_llm: max_turns (" + max_t + ") exhausted after " + iteration + " turn(s) with " + total_tool_calls + " tool call(s); model still requesting tools. raise `max_turns` (0 = unlimited) or simplify the task.";
            }
        }

        // dispatch each tool call, append the result as a `tool` message.
        let call_idx = 0;
        for tc in turn.tool_calls {
            call_idx += 1;
            let checked = check_tool_call(tc.name, tool_names, tc.arguments);
            let args = checked.args;
            let result = ();
            let failed = false;
            if checked.error != "" {
                // a rejection the model can act on, so the next turn can fix the
                // call instead of repeating it. nothing is dispatched, and the
                // text goes back bare -- wrapping it in a map would hand the
                // model rhai syntax to read past before reaching the point.
                result = "error: " + checked.error;
                failed = true;
                log("openai_llm: [turn " + iteration + "/call " + call_idx + "] -> " + tc.name + " REJECTED raw=" + log_truncate.call(tc.arguments, 200));
            } else {
                log("openai_llm: [turn " + iteration + "/call " + call_idx + "] -> " + tc.name + "(" + log_truncate.call(args, 300) + ")");
                try {
                    result = dispatch_node(tc.name, args);
                } catch (e) {
                    // dispatch_node's message already names the tool
                    result = "error: " + to_string(e);
                    failed = true;
                }
            }
            if failed {
                log("openai_llm: [turn " + iteration + "/call " + call_idx + "] <- " + tc.name + " FAILED: " + log_truncate.call(result, 300));
            } else {
                log("openai_llm: [turn " + iteration + "/call " + call_idx + "] <- " + tc.name + " ok result=" + log_truncate.call(result, 300));
            }
            total_tool_calls += 1;
            // tool result must be a string in the OpenAI protocol. a node's
            // outputs go back as JSON rather than rhai's `#{...}` rendering,
            // which a model has no reason to know how to read.
            let content_str = "";
            if type_of(result) == "string" {
                content_str = result;
            } else if type_of(result) == "map" {
                content_str = result.to_json();
            } else {
                content_str = to_string(result);
            }
            messages.push(#{
                role: "tool",
                tool_call_id: tc.id,
                content: content_str
            });
            emit_output_value("messages", messages);
        }
    }

    return #{
        text: final_content,
        thinking: final_thinking,
        usage: cumulative_usage,
        messages: messages
    };
}

fn get_options(input_name, inputs) {
    if input_name == "tools" {
        // expose every registered node as an eligible tool. excludes
        // OpenAI_LLM itself to avoid the agent calling itself recursively.
        let nodes = list_nodes();
        let options = [];
        for n in nodes {
            if n.name == "OpenAI_LLM" { continue; }
            let label = n.name;
            if n.title != () && n.title != "" {
                label = n.title;
            }
            options.push(#{ value: n.name, label: label });
        }
        return options;
    }

    if input_name == "model" {
        let api_base = inputs.api_base;
        let api_key = inputs.api_key;

        if api_base == "" {
            return [];
        }

        // Normalize URL
        if api_base.len > 0 && api_base.sub_string(api_base.len - 1) == "/" {
            api_base = api_base.sub_string(0, api_base.len - 1);
        }

        let headers = #{};
        if api_key != () && api_key != "" {
            headers["Authorization"] = "Bearer " + api_key;
        }

        let url = api_base + "/models";
        let response = http_request("GET", url, #{}, headers, #{});

        if response.status != 200 {
            return [];
        }

        let models_data = response.body.data;
        let alias_options = [];
        let options = [];

        for model in models_data {
            let include = true;
            let aliases = ();
            if model.meta != () && model.meta.llamaswap != () {
                let ls = model.meta.llamaswap;
                if ls.modsi != () {
                    let modsi_list = ls.modsi.split(",");
                    if !modsi_list.contains("text") { include = false; }
                }
                if ls.modso != () {
                    let modso_list = ls.modso.split(",");
                    if !modso_list.contains("text") { include = false; }
                }
                aliases = ls.aliases;
            }
            if include {
                // aliases outlive the model they point at, so offer them as
                // their own rows, listed ahead of the raw ids
                if aliases != () {
                    for alias in aliases {
                        alias_options.push(#{ value: alias, label: model.id });
                    }
                }
                options.push(#{ value: model.id, label: model.id });
            }
        }
        alias_options.append(options);
        return alias_options;
    }
    return [];
}
