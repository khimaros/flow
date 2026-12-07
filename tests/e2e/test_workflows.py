#!/usr/bin/env python3
"""end-to-end tests that run the shipped workflows in ./workflows against a
fake-openai mock, so the openai-backed nodes are exercised for real -- request
shape out, response handling and asset writing back -- without a live provider.

covers every openai-backed workflow except three that need something a mock
cannot stand in for: `feedcast` (FetchRSS) and `fetch-summarize`
(WebSearch/WebFetch) reach the open internet, and `mesh-quip` (MeshtasticSend)
needs radio hardware.

run with `make test-e2e`. skips cleanly when flow-cli or the fake-openai binary
is not built."""

import base64
import json
import sys

import flowe2e
from flowe2e import check
import fakeopenai

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def test_chat_reaches_the_workflow_output():
    """haiku-echo: a programmed completion flows through to the echo output."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        fake.program([{"content": "an old silent pond"}])
        run = ws.run(fake.base_url, "haiku-echo.json")
        check("haiku-echo runs", run.ok, run.output)
        check("completion reaches stdout", "an old silent pond" in run.stdout, run.output)

        bodies = flowe2e.chat_bodies(fake)
        check("one chat request was made", len(bodies) == 1, bodies)
        check("the pinned model was sent", bodies[0].get("model") == "fake-model", bodies)


def test_structured_output_is_parsed():
    """text-structured: JsonQuery pulls a field out of the model's json."""
    payload = json.dumps({"name": "barack obama", "height_cm": 185})
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        fake.program([{"content": payload}])
        run = ws.run(fake.base_url, "text-structured.json")
        check("text-structured runs", run.ok, run.output)
        check("the queried field is extracted", "185" in run.output, run.output)


def tool_call(name, arguments):
    """one assistant turn asking for a tool, as the mock replays it verbatim."""
    return {
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": name, "arguments": arguments},
            }
        ]
    }


def tool_results(fake):
    """the `tool` messages the loop sent back -- what the model gets to react
    to, and so where a rejection has to end up to be worth anything."""
    return [
        m
        for body in flowe2e.chat_bodies(fake)
        for m in body.get("messages", [])
        if m.get("role") == "tool"
    ]


def run_tool_use(fake, ws, call, tools):
    """one tool-calling round trip: the call, then a final answer. `tools` is
    what the node advertises, which is also the set the model is held to."""
    llm = flowe2e.node_ids("tool-use.json", "OpenAI_LLM")[0]
    fake.program([call, {"content": "done reading"}])
    return ws.run(
        fake.base_url,
        "tool-use.json",
        sets=[f"{llm}/tools=" + json.dumps(tools)],
        stdout_targets=[f"{llm}/text"],
    )


def test_tool_calling_round_trip():
    """tool-use: the agent loop dispatches a tool then sends the result back."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        run = run_tool_use(fake, ws, tool_call("List", '{"list": ["alpha", "beta"]}'), ["List"])
        check("tool-use runs", run.ok, run.output)

        bodies = flowe2e.chat_bodies(fake)
        check("the loop made a second request", len(bodies) >= 2, len(bodies))
        if len(bodies) >= 1:
            check("tools were advertised", bool(bodies[0].get("tools")), bodies[0].keys())
        results = tool_results(fake)
        check("the tool result was sent back", bool(results), results)
        check("the tool actually ran", any("alpha" in str(m.get("content")) for m in results),
              results)
        # a model should get json back, not rhai's own `#{...}` map rendering
        parsed = [json.loads(m["content"]) for m in results if m["content"].startswith("{")]
        check("the result is json the model can parse", bool(parsed), results)
        check("the final answer surfaces", "done reading" in run.output, run.output)


def test_the_advertised_tool_schema_forbids_extra_parameters():
    """said in the schema as well as enforced on dispatch, so a provider that
    constrains generation can stop a bad call before it is ever made."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        run_tool_use(fake, ws, tool_call("List", '{"list": ["alpha"]}'), ["List"])
        tools = flowe2e.chat_bodies(fake)[0].get("tools", [])
        params = [t.get("function", {}).get("parameters", {}) for t in tools]
        check("the schema forbids extra parameters",
              all(p.get("additionalProperties") is False for p in params), params)
        check("required is still declared",
              all("required" in p for p in params), params)


def test_unparseable_tool_arguments_are_handed_back_to_the_model():
    """a rejection is only useful where the model can see it: as the tool result,
    so the next turn can be a corrected call."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        run = run_tool_use(fake, ws, tool_call("List", "{not json at all"), ["List"])
        check("the loop survives", run.ok, run.output)
        results = tool_results(fake)
        content = " ".join(str(m.get("content")) for m in results)
        check("the model is told the json was bad", "json" in content.lower(), results)
        check("and what the tool accepts", "list (list, required)" in content, results)
        check("the final answer still surfaces", "done reading" in run.output, run.output)


def test_an_unknown_tool_parameter_is_rejected_with_the_accepted_ones():
    """strict: a parameter the tool does not have is an error naming it, rather
    than a silently ignored key that makes the call mean something else."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        run = run_tool_use(fake, ws, tool_call(
            "FetchHtmlSelect", '{"url": "http://127.0.0.1:1/", "queries": "//p"}'),
            ["FetchHtmlSelect"])
        check("the loop survives", run.ok, run.output)
        content = " ".join(str(m.get("content")) for m in tool_results(fake))
        check("the unknown parameter is named", "'queries'" in content, content)
        check("the accepted parameters are listed", "query (string, required)" in content,
              content)
        check("nothing was dispatched", "xml_select_node" not in content, content)


def test_a_missing_required_tool_parameter_is_named():
    """the rust-side message for this names an INNER node id (`missing required
    input 'query' for node xml_select_node`), which is not part of the tool the
    model called and cannot tell it what to fix."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        run = run_tool_use(fake, ws, tool_call(
            "FetchHtmlSelect", '{"url": "http://127.0.0.1:1/"}'), ["FetchHtmlSelect"])
        check("the loop survives", run.ok, run.output)
        content = " ".join(str(m.get("content")) for m in tool_results(fake))
        check("the missing parameter is named", "'query'" in content, content)
        check("the tool name is named", "FetchHtmlSelect" in content, content)
        check("the inner node id does not leak", "xml_select_node" not in content, content)


def test_a_tool_argument_of_the_wrong_type_is_rejected():
    """strict: a string where the schema says integer is a mistake the model can
    fix, if it is told which parameter and which type."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        run = run_tool_use(fake, ws, tool_call(
            "FetchArticle", '{"url": "http://127.0.0.1:1/", "max_length": "lots"}'),
            ["FetchArticle"])
        check("the loop survives", run.ok, run.output)
        content = " ".join(str(m.get("content")) for m in tool_results(fake))
        check("the parameter is named", "'max_length'" in content, content)
        check("the expected type is named", "integer" in content, content)


def test_a_call_to_a_tool_that_does_not_exist_lists_the_real_ones():
    """models invent tools. the reply has to say which ones exist."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        run = run_tool_use(fake, ws, tool_call("SearchTheWeb", '{"q": "hi"}'),
                            ["FetchArticle", "FetchHtmlSelect"])
        check("the loop survives", run.ok, run.output)
        content = " ".join(str(m.get("content")) for m in tool_results(fake))
        check("the unknown tool is named", "SearchTheWeb" in content, content)
        check("the available tools are listed", "FetchArticle" in content, content)


def test_a_tool_call_with_a_duplicated_argument_key_still_dispatches():
    """a model repeating a parameter is valid json -- the last occurrence wins --
    but rhai's parse_json parses json AS a rhai map literal unless the crate's
    `metadata` feature is on, and a duplicated map property is a SYNTAX error
    there. rhai syntax errors are not catchable, so the try/catch the node wraps
    the parse in cannot save the run: one repeated key kills the whole agent
    loop, several turns in, naming the key rather than the parser."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        run = run_tool_use(fake, ws, tool_call(
            "Echo", '{"message": "first", "message": "second"}'), ["Echo"])
        check("the loop survives the duplicated key", run.ok, run.output)

        results = tool_results(fake)
        check("the tool still ran, and its result went back", bool(results), results)
        check(
            "the last value of the repeated key won",
            any("second" in str(m.get("content")) for m in results),
            results,
        )


def sd_extra_args(fake):
    """the stable-diffusion.cpp params each image request tucked into its prompt."""
    args = []
    for c in fake.captures():
        if "images/generations" in c["path"]:
            prompt = c["body"]["prompt"]
            start = prompt.index("<sd_cpp_extra_args>") + len("<sd_cpp_extra_args>")
            args.append(json.loads(prompt[start : prompt.index("</sd_cpp_extra_args>")]))
    return args


def test_image_generation_writes_a_png():
    """stable-diffusion: the tti node decodes and saves real image bytes."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        fake.set_default({"content": "a cat wearing a hat"})
        tti = flowe2e.node_ids("stable-diffusion.json", "OpenAI_TTI")[0]
        run = ws.run(fake.base_url, "stable-diffusion.json", sets=[f"{tti}/cfg_scale=4.5"])
        check("stable-diffusion runs", run.ok, run.output)

        pngs = run.assets(".png")
        check("a png asset was written", len(pngs) == 1, run.assets())
        if pngs:
            check("the asset is real png bytes", pngs[0].read_bytes().startswith(PNG_MAGIC))
        check(
            "the image request carried the prompt",
            any("images/generations" in p for p in flowe2e.captured_paths(fake)),
            flowe2e.captured_paths(fake),
        )
        args = sd_extra_args(fake)
        steps = [a.get("sample_params", {}).get("sample_steps") for a in args]
        check("the workflow's pinned steps reach the server", steps == [12], args)
        # sd.cpp reads cfg only from here; a top-level cfg_scale is ignored
        cfg = [a.get("sample_params", {}).get("guidance", {}).get("txt_cfg") for a in args]
        check("a set cfg reaches the server where sd.cpp reads it", cfg == [4.5], args)


def test_text_to_speech_writes_audio():
    """text-to-speech: the tts node saves the returned audio."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        fake.set_default({"content": "hello there"})
        run = ws.run(fake.base_url, "text-to-speech.json")
        check("text-to-speech runs", run.ok, run.output)
        check("an audio asset was written", len(run.assets()) >= 1, run.assets())
        check(
            "speech was requested",
            any("audio/speech" in p for p in flowe2e.captured_paths(fake)),
            flowe2e.captured_paths(fake),
        )


def test_transcription_drives_the_workflow():
    """speech-to-text: a wav goes up, the transcript comes back down."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        wav = ws.wav()
        audio_node = flowe2e.node_ids("speech-to-text.json", "AudioInput")[0]
        run = ws.run(
            fake.base_url,
            "speech-to-text.json",
            sets=[f"{audio_node}/audio_data={wav}"],
        )
        check("speech-to-text runs", run.ok, run.output)
        check("the transcript surfaces", "test transcription" in run.output, run.output)


def test_shell_and_speech_compose():
    """shell-to-speech: shell output feeds the model, whose reply is spoken."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        fake.set_default({"content": "the system looks healthy"})
        run = ws.run(fake.base_url, "shell-to-speech.json")
        check("shell-to-speech runs", run.ok, run.output)
        check("an audio asset was written", len(run.assets()) >= 1, run.assets())


def test_upstream_fallback_recovers_a_failed_request():
    """every openai node retries a non-200 against llama-swap's per-model route.
    failing the first request proves that fallback works, not just the happy path."""
    with fakeopenai.FakeOpenAI("--llamaswap") as fake, flowe2e.Workspace() as ws:
        fake.program(
            [
                {"error": {"message": "model not loaded"}, "status": 503},
                {"content": "via upstream"},
            ]
        )
        run = ws.run(fake.base_url, "haiku-echo.json")
        check("the workflow still completes", run.ok, run.output)
        check("the retry's response came through", "via upstream" in run.stdout, run.output)
        paths = flowe2e.captured_paths(fake)
        check("the upstream route was used", any(p.startswith("/upstream/") for p in paths), paths)


def test_upstream_routes_are_absent_by_default():
    """without the llamaswap extension the fallback has nowhere to go, so the
    node surfaces the original failure instead of silently succeeding."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        fake.program([{"error": {"message": "model not loaded"}, "status": 503}])
        run = ws.run(fake.base_url, "haiku-echo.json")
        check("the workflow fails", not run.ok, run.output)
        paths = flowe2e.captured_paths(fake)
        check("an upstream retry was attempted", any(p.startswith("/upstream/") for p in paths), paths)


def test_self_portrait_composes_llm_and_image():
    """self-portrait: the model writes its own prompt, which drives the image."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        fake.set_default({"content": "a portrait in oil"})
        run = ws.run(fake.base_url, "self-portrait.json")
        check("self-portrait runs", run.ok, run.output)
        check("a png asset was written", len(run.assets(".png")) == 1, run.assets())


def test_speech_to_image_chains_three_models():
    """speech-to-image: stt -> llm -> tti, each feeding the next."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        fake.set_default({"content": "a lighthouse at dusk"})
        wav = ws.wav()
        audio = flowe2e.node_ids("speech-to-image.json", "AudioInput")[0]
        run = ws.run(
            fake.base_url,
            "speech-to-image.json",
            sets=[f"{audio}/audio_data={wav}"],
        )
        check("speech-to-image runs", run.ok, run.output)
        check("a png asset was written", len(run.assets(".png")) == 1, run.assets())
        paths = flowe2e.captured_paths(fake)
        for want in ("audio/transcriptions", "chat/completions", "images/generations"):
            check(f"{want} was called", any(want in p for p in paths), paths)
        # sampling and size are left unset here, so the model's own defaults apply
        args = sd_extra_args(fake)
        pinned = [a for a in args if a.keys() & {"cfg_scale", "sample_params", "width", "height"}]
        check("unset sampling and size are left to the server", args and not pinned, args)
        sizes = [c["body"].get("size") for c in fake.captures() if "images/generations" in c["path"]]
        check("an unset size is not sent either", sizes == [None], sizes)


def test_voice_clone_round_trip():
    """voice-clone: a sample is cloned, then spoken back through the new voice."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        fake.set_default({"content": "the quick brown fox"})
        wav = ws.wav()
        audio = flowe2e.node_ids("voice-clone.json", "AudioInput")[0]
        run = ws.run(
            fake.base_url,
            "voice-clone.json",
            sets=[f"{audio}/audio_data={wav}"],
        )
        check("voice-clone runs", run.ok, run.output)
        paths = flowe2e.captured_paths(fake)
        # the registry path, not the /v1/audio/voices fallback: the mock gates
        # enrolment on the attestation, so reaching it proves the node sent one.
        check("a voice was created", paths.count("/v1/voices") >= 1, paths)
        check("speech was synthesized", any("audio/speech" in p for p in paths), paths)
        speech = [c for c in fake.captures() if "audio/speech" in c["path"]]
        # speaking as a clone is gated too, but that attestation is the HOST's:
        # the proxy injects it into the json body, and openai rejects unknown
        # params, so the node keeps the speech request plain.
        attested = [c for c in speech if "consent_attestation" in json.dumps(c["body"])]
        check("speech leaves the consent attestation to the proxy", not attested, attested)
        # a wav-backed clone is prefilled with reference AUDIO; without the
        # matching transcript the backend has nothing to condition on and
        # synthesizes empty audio.
        # the talker resolves the bare name against its voice dir; handing it
        # the filename instead loads nothing and synthesizes silence.
        voices = {c["body"].get("voice") for c in speech if c["body"].get("voice")}
        check("the clone is referenced by bare name",
              {"recorded", "designed"} <= voices
              and not {"recorded.wav", "designed.wav"} & voices, sorted(voices))
        # the transcript conditions ENROLMENT, not synthesis: a real server
        # returned byte-identical audio with and without it on the speech call.
        cloned = [c for c in speech if c["body"].get("voice") in ("recorded", "designed")]
        check("speech does not resend the reference transcript",
              cloned and not any(c["body"].get("ref_text") for c in cloned), cloned)
        # the registry is keyed by name, so two clones sharing one would overwrite
        # each other and both tts nodes would speak in whichever ran last.
        uploads = [c for c in fake.captures() if c["path"].startswith("/v1/voices")]
        named = [n for n in ("recorded", "designed")
                 if any(n in json.dumps(u["body"]) for u in uploads)]
        check("each clone enrolled under its own name", len(named) == 2, named)


def test_voice_clone_reruns_over_an_existing_voice():
    """a second run re-enrols the same names, and the registry refuses a
    duplicate. the node picked those names itself, so it has to overwrite rather
    than fail on its own choice -- otherwise a workflow runs exactly once."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        fake.set_default({"content": "the quick brown fox"})
        wav = ws.wav()
        audio = flowe2e.node_ids("voice-clone.json", "AudioInput")[0]
        sets = [f"{audio}/audio_data={wav}"]
        first = ws.run(fake.base_url, "voice-clone.json", sets=sets)
        check("the first run succeeds", first.ok, first.output)
        second = ws.run(fake.base_url, "voice-clone.json", sets=sets)
        check("a re-run over an existing voice succeeds", second.ok, second.output)
        paths = flowe2e.captured_paths(fake)
        check("the duplicate was overwritten", any("force=true" in p for p in paths), paths)


def test_wicked_shell_queries_the_message_transcript():
    """wicked-shell: the agent's message transcript is turned into json and
    queried, so the run is inspectable as data rather than just prose."""
    llm = flowe2e.node_ids("wicked-shell.json", "OpenAI_LLM")[0]
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        fake.set_default({"content": "try the divelog package"})
        run = ws.run(fake.base_url, "wicked-shell.json", stdout_targets=[f"{llm}/text"])
        check("wicked-shell runs", run.ok, run.output)
        check("the reply surfaces", "divelog" in run.output, run.output)

        tools = flowe2e.chat_bodies(fake)[0].get("tools", [])
        names = [t.get("function", {}).get("name") for t in tools]
        check("the shell tool was advertised", "ShellCommand" in names, names)


def test_declarative_composition_runs():
    """declarative-s2s: a json-composed node wraps llm + tts as one unit."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        fake.set_default({"content": "composed and spoken"})
        run = ws.run(fake.base_url, "declarative-s2s.json")
        check("declarative-s2s runs", run.ok, run.output)
        check("an audio asset was written", len(run.assets()) >= 1, run.assets())


def test_declarative_speech_to_image_runs():
    """declarative-s2i: the SpeechToImage composition, end to end."""
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        fake.set_default({"content": "a red balloon"})
        wav = ws.wav()
        audio = flowe2e.node_ids("declarative-s2i.json", "AudioInput")[0]
        run = ws.run(
            fake.base_url,
            "declarative-s2i.json",
            sets=[f"{audio}/audio_data={wav}"],
        )
        check("declarative-s2i runs", run.ok, run.output)
        check("a png asset was written", len(run.assets(".png")) == 1, run.assets())


def test_generated_node_is_compiled_and_run():
    """dream-node: the model writes a node, which is then loaded and executed --
    the model's output has to be valid source, not just plausible prose."""
    source = '''
def spec():
    return {
        "name": "ReverseString",
        "title": "Reverse String",
        "category": "Text",
        "description": "reverse a string",
        "inputs": [{"name": "text", "type": "string", "description": "input"}],
        "outputs": [{"name": "reversed", "type": "string", "description": "output"}],
    }


def execute(inputs):
    return {"reversed": inputs["text"][::-1]}
'''
    with fakeopenai.FakeOpenAI() as fake, flowe2e.Workspace() as ws:
        fake.set_default({"content": source})
        run = ws.run(fake.base_url, "dream-node.json")
        check("dream-node runs", run.ok, run.output)
        # the workflow feeds "hello, world!" through the generated node
        check("the generated node produced its output", "!dlrow ,olleh" in run.output, run.output)


def main():
    if not flowe2e.available():
        print("skipping: flow-cli or fake-openai binary not built")
        return 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            print(f"\n--- {name}")
            fn()
    return flowe2e.summary()


if __name__ == "__main__":
    sys.exit(main())
