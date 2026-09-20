#!/usr/bin/env python3
"""end-to-end tests for the model dropdowns: the openai nodes fetch /v1/models
and turn it into select options, filtering by the modality a node can use and
offering each llama-swap alias as its own selectable row.

run with `make test-e2e`."""

import sys

import flowe2e
from flowe2e import check
import fakeopenai

# a model list shaped like a llama-swap server's, spanning every modality the
# openai nodes filter on.
MODELS = [
    fakeopenai.llamaswap_model("qwen3.6-27b:Q8_0", aliases=["llm-1"], modsi="text,image", modso="text"),
    fakeopenai.llamaswap_model("gpt-oss-20b:Q8_0", modsi="text", modso="text"),
    fakeopenai.llamaswap_model("ernie-image:Q8_0", aliases=["tti-1", "img-1"], modsi="text", modso="image"),
    fakeopenai.llamaswap_model("kokoro-v1:Q8_0", aliases=["tts-1"], modsi="text", modso="audio",
                               voices=["af_bella", "am_onyx"]),
    fakeopenai.llamaswap_model("whisper-v3:Q8_0", aliases=["stt-1"], modsi="audio", modso="text"),
    # cloning-only, like qwen3-tts base: no presets, but takes a reference wav,
    # which is what declaring audio as an input modality means.
    fakeopenai.llamaswap_model("tts-clone:Q8_0", aliases=["clone-1"], modsi="text,audio", modso="audio"),
    # a server old enough to tag modalities but not voices: it publishes no
    # voice data at all, so the registry is still the only listing there is.
    fakeopenai.llamaswap_model("legacy-tts:Q8_0", modsi="text", modso="audio"),
    # and one publishing the field with nothing in it -- llama-swap emits
    # voices:"" for a model with no presets, and that empty answer is an answer.
    {"id": "tts-silent:Q8_0",
     "meta": {"llamaswap": {"modsi": "text", "modso": "audio", "voices": ""}}},
]


def model_options(fake, node_type, node_id):
    """spin up a server holding one node and ask for its model options."""
    fake.set_models(MODELS)
    with flowe2e.Server(fake.base_url) as srv:
        inputs = {"api_base": fake.base_url, "api_key": "test"}
        srv.write_workflow("probe", [flowe2e.node(node_id, node_type, inputs)])
        return srv.options("probe", node_id, "model", inputs)


def values(options):
    return [o["value"] for o in options]


def test_aliases_are_offered_as_their_own_rows():
    """the alias leads, labelled with the model id it currently points at, so a
    workflow can pin the stable name instead of a versioned id."""
    with fakeopenai.FakeOpenAI() as fake:
        opts = model_options(fake, "OpenAI_LLM", "llm1")
        vals = values(opts)
        check("the alias is selectable", "llm-1" in vals, vals)
        check("the model id is selectable too", "qwen3.6-27b:Q8_0" in vals, vals)
        check("aliases sort ahead of raw ids", vals.index("llm-1") < vals.index("qwen3.6-27b:Q8_0"), vals)

        alias = next(o for o in opts if o["value"] == "llm-1")
        check("the alias row is labelled with its target", alias.get("label") == "qwen3.6-27b:Q8_0", alias)

        plain = next(o for o in opts if o["value"] == "gpt-oss-20b:Q8_0")
        check("an unaliased row carries no extra label", plain.get("label") == plain["value"], plain)


def test_every_alias_of_a_model_gets_a_row():
    """a model advertising two aliases is reachable by either."""
    with fakeopenai.FakeOpenAI() as fake:
        vals = values(model_options(fake, "OpenAI_TTI", "tti1"))
        check("the first alias is offered", "tti-1" in vals, vals)
        check("the second alias is offered", "img-1" in vals, vals)


def test_options_are_filtered_to_the_node_modality():
    """each node lists only models whose input/output modalities it can use, so
    an image model never shows up in the text-generation picker."""
    with fakeopenai.FakeOpenAI() as fake:
        text = values(model_options(fake, "OpenAI_LLM", "llm1"))
        check("text models are listed", "gpt-oss-20b:Q8_0" in text, text)
        check("image models are excluded", "ernie-image:Q8_0" not in text, text)
        check("speech models are excluded", "kokoro-v1:Q8_0" not in text, text)

    with fakeopenai.FakeOpenAI() as fake:
        image = values(model_options(fake, "OpenAI_TTI", "tti1"))
        check("image models are listed", "ernie-image:Q8_0" in image, image)
        check("text models are excluded", "gpt-oss-20b:Q8_0" not in image, image)

    with fakeopenai.FakeOpenAI() as fake:
        stt = values(model_options(fake, "OpenAI_STT", "stt1"))
        check("audio-in models are listed", "whisper-v3:Q8_0" in stt, stt)
        check("audio-out models are excluded", "kokoro-v1:Q8_0" not in stt, stt)


def voice_options(fake, model):
    """the voice dropdown for a tts node pinned to one model."""
    fake.set_models(MODELS)
    with flowe2e.Server(fake.base_url) as srv:
        inputs = {"api_base": fake.base_url, "api_key": "test", "model": model}
        srv.write_workflow("probe", [flowe2e.node("tts1", "OpenAI_TTS", inputs)])
        return values(srv.options("probe", "tts1", "voice", inputs))


def test_voices_come_from_the_selected_model():
    """a preset belongs to one model. the server-wide voice listing cannot say
    which, so the model's own metadata is the only source that gets it right."""
    with fakeopenai.FakeOpenAI() as fake:
        vals = voice_options(fake, "kokoro-v1:Q8_0")
        check("the model's presets are offered", {"af_bella", "am_onyx"} <= set(vals), vals)


def test_cloned_voices_are_offered_to_a_model_that_takes_them():
    """a workflow that just enrolled a voice has to be able to pick it, so the
    registry is merged in for a model declaring it accepts audio in."""
    with fakeopenai.FakeOpenAI() as fake:
        vals = voice_options(fake, "tts-clone:Q8_0")
        check("the registry clone is offered", "alloy" in vals, vals)


def test_cloned_voices_are_withheld_from_a_model_that_cannot_take_them():
    """the registry is server-wide but a clone is not universally usable. a
    model declaring only text in cannot load a reference, and choosing one
    anyway synthesizes empty audio rather than reporting a bad voice."""
    with fakeopenai.FakeOpenAI() as fake:
        vals = voice_options(fake, "kokoro-v1:Q8_0")
        check("its own presets are offered", {"af_bella", "am_onyx"} <= set(vals), vals)
        check("the registry clone is withheld", "alloy" not in vals, vals)


def test_the_voice_list_follows_the_model_default_the_node_shows():
    """an untouched model field shows its default as a placeholder and RUNS as
    that default, so the dropdown has to resolve it the same way. asking for
    voices with no model at all is what the ui does, and answering nothing
    leaves an empty list under the very model the node is about to use."""
    with fakeopenai.FakeOpenAI() as fake:
        # the pinned FLOW_OPENAI_TTS_MODEL would stand in for the default
        with flowe2e.Server(fake.base_url, env={"FLOW_OPENAI_TTS_MODEL": None}) as srv:
            default = srv.input_default("OpenAI_TTS", "model")
            check("the node declares a model default", bool(default), default)
            fake.set_models([fakeopenai.llamaswap_model(
                "tts-default:Q8_0", aliases=[default], modsi="text", modso="audio",
                voices=["serena", "vivian"])])
            inputs = {"api_base": fake.base_url, "api_key": "test"}
            srv.write_workflow("probe", [flowe2e.node("tts1", "OpenAI_TTS", inputs)])
            vals = values(srv.options("probe", "tts1", "voice", inputs))
        check("the default model's presets are offered", {"serena", "vivian"} <= set(vals), vals)


def test_voices_resolve_through_an_alias():
    """an alias never appears as its own /v1/models entry -- it lives inside the
    target's metadata -- so the voice lookup has to resolve it. the model
    dropdown offers aliases as selectable rows, and picking one has to reach the
    same voices as picking the id it points at."""
    with fakeopenai.FakeOpenAI() as fake:
        vals = voice_options(fake, "tts-1")
        check("the target's presets are offered", {"af_bella", "am_onyx"} <= set(vals), vals)
        check("the registry is withheld, as for the id", "alloy" not in vals, vals)

    with fakeopenai.FakeOpenAI() as fake:
        vals = voice_options(fake, "clone-1")
        check("a clone-capable target still merges the registry", "alloy" in vals, vals)


def test_a_model_publishing_no_voice_data_falls_back_to_the_registry():
    """the metadata is authoritative only where there is some. a server that
    tags modalities but publishes no voices field says nothing about voices, so
    the registry has to keep answering or the dropdown comes back empty."""
    with fakeopenai.FakeOpenAI() as fake:
        vals = voice_options(fake, "legacy-tts:Q8_0")
        check("the registry listing is offered", "alloy" in vals, vals)


def test_an_empty_voices_field_is_taken_at_its_word():
    """publishing the field with nothing in it is a statement that the model has
    no presets, not a gap to fill: a preset the model cannot load synthesizes
    empty audio instead of reporting a bad voice."""
    with fakeopenai.FakeOpenAI() as fake:
        vals = voice_options(fake, "tts-silent:Q8_0")
        check("no listing is invented for it", vals == [], vals)


def test_a_model_with_no_presets_offers_none_of_anothers():
    """the failure this prevents is a silent one: picking a preset the model
    cannot load synthesizes empty audio rather than reporting a bad voice."""
    with fakeopenai.FakeOpenAI() as fake:
        vals = voice_options(fake, "tts-clone:Q8_0")
        check("another model's presets are not offered",
              not {"af_bella", "am_onyx"} & set(vals), vals)


def test_a_plain_server_still_lists_every_model():
    """with no llama-swap metadata there is nothing to filter or alias, so the
    picker falls back to listing what the server reports."""
    with fakeopenai.FakeOpenAI() as fake:
        fake.set_models(["gpt-4o", "dall-e-3"])
        with flowe2e.Server(fake.base_url) as srv:
            inputs = {"api_base": fake.base_url, "api_key": "test"}
            srv.write_workflow("probe", [flowe2e.node("llm1", "OpenAI_LLM", inputs)])
            vals = values(srv.options("probe", "llm1", "model", inputs))
        check("both models are offered", vals == ["gpt-4o", "dall-e-3"], vals)


def main():
    if not flowe2e.available():
        print("skipping: flow binaries or fake-openai not built")
        return 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            print(f"\n--- {name}")
            fn()
    return flowe2e.summary()


if __name__ == "__main__":
    sys.exit(main())
