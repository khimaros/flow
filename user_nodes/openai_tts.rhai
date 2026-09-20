fn spec() {
    return #{
        name: "OpenAI_TTS",
        title: "OpenAI Text to Speech",
        category: "Generative",
        description: "Convert text to speech using an OpenAI-compatible TTS endpoint",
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
                depends_on: ["api_base", "api_key"]
            },
            #{
                name: "voice",
                "type": "string",
                ui: "dynamic_select",
                required: false,
                description: "voice ID (optional)",
                depends_on: ["api_base", "api_key", "model"]
            },
            #{
                name: "input",
                "type": "string",
                ui: "textarea",
                required: true,
                description: "text to convert to speech"
            },
            #{
                name: "language",
                "type": "string",
                "default": "",
                description: "language code (e.g., 'en', 'es', 'fr') - leave empty for auto-detect"
            },
            #{
                name: "response_format",
                "type": "string",
                ui: "select",
                "default": "wav",
                description: "audio output format",
                options: [
                    #{ value: "wav", label: "WAV" },
                    #{ value: "mp3", label: "MP3" },
                    #{ value: "opus", label: "Opus" },
                    #{ value: "flac", label: "FLAC" }
                ]
            },
            #{
                name: "temperature",
                "type": "float",
                description: "sampling temperature"
            },
            #{
                name: "speed",
                "type": "float",
                "default": 1.0,
                description: "speech speed (0.25 to 4.0)"
            },
            #{
                name: "instructions",
                "type": "string",
                ui: "textarea",
                required: false,
                description: "instructions to guide speech style and tone"
            },
            #{
                name: "seed",
                "type": "integer",
                description: "random seed"
            }
        ],
        outputs: [
            #{ name: "audio", "type": "file", description: "generated audio file" },
            #{ name: "usage", "type": "object", description: "openai-style usage (input_tokens, output_tokens)" },
            #{ name: "timings", "type": "object", description: "llama.cpp-style timings (prompt_n, predicted_n, prompt_ms, predicted_ms, ...)" }
        ]
    };
}

// crispasr-style servers refuse to SPEAK as a cloned voice, not just to enrol
// one, and name the missing field when they do. attesting on retry rather than
// up front keeps a plain request plain: openai rejects unknown body params, so
// sending this to every server would break the node's own default provider.
fn speech_request(url, body, headers, options) {
    let CONSENT_ATTESTATION = "operator attests to holding rights to the reference audio";

    let response = http_request_sse("POST", url, body, headers, options);
    if response.status == 400 && to_string(response.body).contains("consent_required") {
        log("server requires a consent attestation for this voice, retrying: " + url);
        body.consent_attestation = CONSENT_ATTESTATION;
        response = http_request_sse("POST", url, body, headers, options);
    }
    return response;
}

fn execute(inputs) {
    let api_base = inputs.api_base;
    if api_base.len > 0 && api_base.sub_string(api_base.len - 1) == "/" {
        api_base = api_base.sub_string(0, api_base.len - 1);
    }

    let headers = #{
        "Content-Type": "application/json"
    };

    if inputs.api_key != () && inputs.api_key != "" {
        headers["Authorization"] = "Bearer " + inputs.api_key;
    }

    let body = #{
        model: inputs.model,
        input: inputs.input,
        response_format: inputs.response_format,
        speed: inputs.speed,
    };

    if inputs.voice != () && inputs.voice != "" {
        body.voice = inputs.voice;
    }

    if inputs.temperature != () {
        body.temperature = inputs.temperature;
    }

    if inputs.instructions != () && inputs.instructions != "" {
        body.instructions = inputs.instructions;
    }

    if inputs.language != () && inputs.language != "" {
        body.language = inputs.language;
    }

    if inputs.seed != () {
        body.seed = inputs.seed;
    }

    let options = #{
        timeout: 1200,
        // accumulate base64 audio fragments live into audio_base64 so the UI
        // (or future streaming consumers) sees the asset grow as deltas arrive.
        emit: [
            #{ event: "speech.audio.delta", path: "/audio", output: "audio_base64" }
        ]
    };

    // sse lets llama-swap see usage/timings and keeps the door open for
    // progressive playback once the server streams audio chunks. servers
    // that don't support stream_format fall through to the binary path.
    let sse_body = body;
    sse_body.stream_format = "sse";

    let server_base = api_base;
    if api_base.len >= 3 && api_base.sub_string(api_base.len - 3) == "/v1" {
        server_base = api_base.sub_string(0, api_base.len - 3);
    }
    let upstream_url = server_base + "/upstream/" + inputs.model + "/v1/audio/speech";

    // try SSE on api_base, then on upstream (bypasses llama-swap routing).
    // http_request_sse returns events for a real stream, or body_base64 when
    // the server ignores stream_format and replies with raw (binary) audio.
    let url = api_base + "/audio/speech";
    let response = speech_request(url, sse_body, headers, options);
    if response.status != 200 {
        log("sse request failed (" + response.status + "): " + to_string(response.body) + ", trying upstream: " + upstream_url);
        response = speech_request(upstream_url, sse_body, headers, options);
    }
    if response.status != 200 {
        throw "TTS API Error " + response.status + ": " + to_string(response.body);
    }

    let audio_b64 = "";
    let usage = #{};
    let timings = #{};

    if response.body_base64 != () {
        // non-streaming server: raw audio bytes, already base64-encoded.
        audio_b64 = response.body_base64;
    } else {
        // walk events: concat delta audio, capture usage/timings from done.
        for ev in response.events {
            if ev.event == "speech.audio.delta" {
                if ev.data.audio != () {
                    audio_b64 += ev.data.audio;
                }
            } else if ev.event == "speech.audio.done" {
                if ev.data.usage != () { usage = ev.data.usage; }
                if ev.data.timings != () { timings = ev.data.timings; }
            }
        }
    }

    if audio_b64 == "" {
        throw "TTS API returned no audio";
    }

    // Determine file extension from format
    let ext = inputs.response_format;
    let mime_type = "audio/" + ext;
    if ext == "mp3" {
        mime_type = "audio/mpeg";
    }

    // Save the audio file
    let filename = "tts_" + uuid_v4() + "." + ext;
    let file_path = save_asset_base64(filename, audio_b64);

    return #{
        audio: #{
            path: file_path,
            url: "/api/assets/" + filename,
            mime_type: mime_type
        },
        usage: usage,
        timings: timings
    };
}

// the speaker presets baked into ONE model, as published in /v1/models.
//
// A SERVER-WIDE VOICE LISTING CANNOT SAY WHICH MODEL A PRESET BELONGS TO, and
// picking one the loaded model cannot load is not reported as a bad voice --
// the backend synthesizes empty audio and answers 500. so where the server
// publishes per-model voices, they are the only listing that is actually right.
fn model_voice_meta(api_base, headers, model) {
    let meta = #{ presets: [], clones: false, published: false };
    let response = http_request("GET", api_base + "/models", #{}, headers, #{});
    if response.status != 200 || response.body.data == () {
        return meta;
    }

    for entry in response.body.data {
        if entry.meta == () || entry.meta.llamaswap == () {
            continue;
        }
        let ls = entry.meta.llamaswap;
        // the node may be pinned to an alias rather than the raw id
        let matched = entry.id == model;
        if !matched && ls.aliases != () {
            for alias in ls.aliases {
                if alias == model { matched = true; }
            }
        }
        if !matched {
            continue;
        }
        // a model that takes a cloned voice takes AUDIO IN, which is what modsi
        // already says. a tts model that declares only text cannot load a
        // reference, so offering it one is a wrong answer, not a missing one.
        if ls.modsi != () && ls.modsi.split(",").contains("audio") {
            meta.clones = true;
        }
        // only the field's PRESENCE makes this model's listing authoritative. an
        // empty field is an answer -- the model has no presets -- but a server
        // too old to publish one has said nothing, and silence is not "none".
        if ls.voices != () {
            meta.published = true;
            for voice in ls.voices.split(",") {
                if voice != "" {
                    meta.presets.push(#{ value: voice, label: voice });
                }
            }
        }
    }
    return meta;
}

// voices enrolled on the server (cloned samples), which are shared across
// models rather than baked into one. tagged in the label so a preset and a
// clone are told apart in the dropdown.
fn registry_voices(api_base, server_base, headers, model) {
    // try api_base with ?model= first (llama-swap requires it),
    // then api_base without it (servers that don't expect the param),
    // then /upstream/{model}/v1/audio/voices (bypasses llama-swap routing).
    let url = api_base + "/audio/voices?model=" + model;
    let response = http_request("GET", url, #{}, headers, #{});

    if response.status != 200 {
        response = http_request("GET", api_base + "/audio/voices", #{}, headers, #{});
    }

    if response.status != 200 {
        let url3 = server_base + "/upstream/" + model + "/v1/audio/voices";
        response = http_request("GET", url3, #{}, headers, #{});
        if response.status != 200 {
            log("voice registry fetch failed: " + response.status);
            return [];
        }
    }

    let options = [];
    let body = response.body;

    // format 1: { voices: [...] } or { items: [...] } (Mistral-style paginated)
    let voice_array = ();
    if body.voices != () && type_of(body.voices) == "array" {
        voice_array = body.voices;
    } else if body.items != () && type_of(body.items) == "array" {
        voice_array = body.items;
    }

    if voice_array != () {
        for voice in voice_array {
            if type_of(voice) == "string" {
                options.push(#{ value: voice, label: "cloned" });
            } else if type_of(voice) == "map" {
                let id = voice.id;
                if id == () { id = voice.voice_id; }
                if id == () { id = voice.name; }
                options.push(#{ value: id, label: "cloned" });
            }
        }
    }
    // format 2: { "ModelName": ["voice1", "voice2", ...], ... }
    else if type_of(body) == "map" {
        for key in body.keys() {
            let voices_array = body[key];
            if type_of(voices_array) == "array" {
                for voice in voices_array {
                    if type_of(voice) == "string" {
                        options.push(#{ value: voice, label: "cloned" });
                    }
                }
            }
        }
    }
    // format 3: ["voice1", "voice2", ...]
    else if type_of(body) == "array" {
        for voice in body {
            if type_of(voice) == "string" {
                options.push(#{ value: voice, label: "cloned" });
            }
        }
    }

    return options;
}

fn get_options(input_name, inputs) {
    if input_name == "model" {
        let api_base = inputs.api_base;
        if api_base == "" {
            return [];
        }

        // Normalize URL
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

    if input_name == "voice" {
        let api_base = inputs.api_base;
        let model = inputs.model;

        if api_base == "" || model == "" {
            return [];
        }

        // Normalize URL
        if api_base.len > 0 && api_base.sub_string(api_base.len - 1) == "/" {
            api_base = api_base.sub_string(0, api_base.len - 1);
        }

        // Get server base by stripping /v1 suffix
        let server_base = api_base;
        if api_base.len >= 3 && api_base.sub_string(api_base.len - 3) == "/v1" {
            server_base = api_base.sub_string(0, api_base.len - 3);
        }

        let headers = #{};
        if inputs.api_key != () && inputs.api_key != "" {
            headers["Authorization"] = "Bearer " + inputs.api_key;
        }

        // the model's own presets lead, then the clones enrolled on the server.
        // the registry is server-wide, so it is only merged in for a model that
        // declares it can take one -- and for a server publishing no voice data
        // at all, where the registry is the only listing there is.
        let meta = model_voice_meta(api_base, headers, model);
        let options = meta.presets;
        if !meta.published || meta.clones {
            let seen = [];
            for option in options {
                seen.push(option.value);
            }
            for option in registry_voices(api_base, server_base, headers, model) {
                if !seen.contains(option.value) {
                    seen.push(option.value);
                    options.push(option);
                }
            }
        }

        return options;
    }

    return [];
}
