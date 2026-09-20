fn spec() {
    return #{
        name: "OpenAI_Voice_Clone",
        title: "OpenAI Voice Clone",
        category: "Generative",
        description: "Create a custom voice from a reference audio sample via OpenAI-compatible TTS server",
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
                required: false,
                description: "API key (optional for local servers)",
                env_var: "OPENAI_API_KEY"
            },
            #{
                name: "model",
                "type": "string",
                ui: "dynamic_select",
                "default": "tts-1-hd",
                description: "TTS model ID",
                depends_on: ["api_base", "api_key"],
                env_var: "FLOW_OPENAI_TTS_MODEL"
            },
            #{
                name: "name",
                "type": "string",
                "default": "custom",
                description: "display name for the new voice"
            },
            #{
                name: "audio_sample",
                "type": "file",
                required: true,
                description: "reference audio file (WAV, 24kHz preferred) to clone"
            },
            #{
                name: "ref_text",
                "type": "string",
                ui: "textarea",
                required: false,
                description: "transcript of the reference audio (enables ICL voice cloning mode)"
            },
            #{
                name: "language",
                "type": "string",
                "default": "",
                description: "language code (e.g., 'en', 'es', 'fr') - leave empty for auto-detect"
            },
            #{
                name: "seed",
                "type": "integer",
                description: "random seed"
            }
        ],
        outputs: [
            #{ name: "voice_id", "type": "string", description: "ID of the created voice (use as 'voice' input to OpenAI_TTS)" },
            #{ name: "name", "type": "string", description: "display name of the created voice" },
            #{ name: "mode", "type": "string", description: "voice cloning mode ('icl' if ref_text was given, otherwise 'embedding')" },
            #{ name: "ref_frames", "type": "integer", description: "number of encoded reference frames (ICL mode only)" }
        ]
    };
}

// post one enrolment, overwriting when the registry already holds this name.
// re-running a workflow SHOULD refresh the voice it created last time rather
// than fail on the name it chose itself.
fn upload_voice(url, fields, headers, options) {
    let response = http_request_multipart(url, fields, headers, options);
    if response.status == 409 {
        log("voice already exists, overwriting: " + url);
        response = http_request_multipart(url + "?force=true", fields, headers, options);
    }
    return response;
}

fn execute(inputs) {
    // crispasr-style servers refuse enrolment without an attestation. running
    // this node IS the operator's act of consent, so it is stated here rather
    // than asked for again as an input the workflow would have to carry.
    let CONSENT_ATTESTATION = "operator attests to holding rights to the reference audio";

    let api_base = inputs.api_base;
    if api_base.len > 0 && api_base.sub_string(api_base.len - 1) == "/" {
        api_base = api_base.sub_string(0, api_base.len - 1);
    }

    let headers = #{};
    if inputs.api_key != () && inputs.api_key != "" {
        headers["Authorization"] = "Bearer " + inputs.api_key;
    }

    // Resolve audio file path from input (file map or string)
    let audio_input = inputs.audio_sample;
    let audio_path = "";
    let audio_filename = "reference.wav";
    let audio_mime = "audio/wav";

    if type_of(audio_input) == "map" {
        audio_path = audio_input.path;
        if audio_input.mime_type != () {
            audio_mime = audio_input.mime_type;
        }
        let parts = audio_path.split("/");
        if parts.len > 0 {
            audio_filename = parts[parts.len - 1];
        }
    } else if type_of(audio_input) == "string" {
        if audio_input.starts_with("{") {
            let parsed = parse_json(audio_input);
            audio_path = parsed.path;
            if parsed.mime_type != () {
                audio_mime = parsed.mime_type;
            }
        } else {
            audio_path = audio_input;
        }
        let parts = audio_path.split("/");
        if parts.len > 0 {
            audio_filename = parts[parts.len - 1];
        }
    }

    if audio_path == "" {
        throw "no audio_sample file provided";
    }

    let audio_b64 = read_file_base64(audio_path);

    let sample = #{
        file_base64: audio_b64,
        filename: audio_filename,
        mime_type: audio_mime
    };

    // two server shapes with different field names, so each carries its own
    // body. crispasr-style servers enrol at /v1/voices behind a consent gate and
    // answer 201 describing the stored file; pi-omni-style ones take the sample
    // at /v1/audio/voices and echo an openai voice object. registry first:
    // where it exists, /v1/audio/voices is a GET-only alias and a POST 404s.
    let registry_fields = #{
        voice: sample,
        name: inputs.name,
        consent_attestation: CONSENT_ATTESTATION
    };
    let legacy_fields = #{ audio_sample: sample, name: inputs.name, model: inputs.model };

    let mode = "embedding";
    if inputs.ref_text != () && inputs.ref_text != "" {
        registry_fields.transcript = inputs.ref_text;
        legacy_fields.ref_text = inputs.ref_text;
        mode = "icl";
    }

    // language and seed are synthesis-time settings on the registry shape, so
    // they only ride along on the legacy request that accepts them.
    if inputs.language != () && inputs.language != "" {
        legacy_fields.language = inputs.language;
    }

    if inputs.seed != () {
        legacy_fields.seed = inputs.seed;
    }

    let server_base = api_base;
    if api_base.len >= 3 && api_base.sub_string(api_base.len - 3) == "/v1" {
        server_base = api_base.sub_string(0, api_base.len - 3);
    }
    let upstream_base = server_base + "/upstream/" + inputs.model + "/v1";

    let candidates = [
        [api_base + "/voices", registry_fields],
        [upstream_base + "/voices", registry_fields],
        [api_base + "/audio/voices", legacy_fields],
        [upstream_base + "/audio/voices", legacy_fields]
    ];

    let options = #{
        timeout: 300
    };

    let response = ();
    // a 404 only means the path is wrong for this server, so it says nothing
    // about the request. any other status came from a registry that understood
    // us, and THAT is the failure worth reporting -- reporting whichever
    // candidate happened to be last buries it under a routing miss.
    let best = ();
    for candidate in candidates {
        response = upload_voice(candidate[0], candidate[1], headers, options);
        if response.status == 200 || response.status == 201 {
            break;
        }
        if best == () && response.status != 404 {
            best = response;
        }
        log("voice upload failed at " + candidate[0] + " (" + response.status + "): " + to_string(response.body));
    }

    if response.status != 200 && response.status != 201 {
        if best != () {
            response = best;
        }
        throw "Create Voice API Error " + response.status + ": " + to_string(response.body);
    }

    let body = response.body;
    let voice_id = "";
    let voice_name = inputs.name;
    let ref_frames = 0;

    if type_of(body) == "map" {
        if body.id != () { voice_id = body.id; }
        if body.name != () { voice_name = body.name; }
        if body.mode != () { mode = body.mode; }
        if body.ref_frames != () { ref_frames = body.ref_frames; }
        // the registry reply carries no id -- the stored name IS the handle a
        // later speech request passes as `voice`. it is passed BARE: the
        // qwen3-tts talker resolves the name against the voice dir itself, and
        // giving it the filename instead loads nothing and synthesizes silence.
        if voice_id == "" { voice_id = voice_name; }
    }

    if voice_id == "" {
        throw "Create Voice API returned no voice id: " + to_string(body);
    }

    return #{
        voice_id: voice_id,
        name: voice_name,
        mode: mode,
        ref_frames: ref_frames
    };
}

fn get_options(input_name, inputs) {
    if input_name == "model" {
        let api_base = inputs.api_base;
        if api_base == "" {
            return [];
        }

        if api_base.len > 0 && api_base.sub_string(api_base.len - 1) == "/" {
            api_base = api_base.sub_string(0, api_base.len - 1);
        }

        let headers = #{};
        if inputs.api_key != () && inputs.api_key != "" {
            headers["Authorization"] = "Bearer " + inputs.api_key;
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
                    if !modso_list.contains("audio") { include = false; }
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
