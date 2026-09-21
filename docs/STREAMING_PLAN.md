# streaming plan

status: draft -- captures the current state of flow's streaming support and the
work needed to let downstream nodes actually *consume* streams from sources
like `openai_llm` and `openai_tts`. not yet scheduled; revisit once the
qwen3-tts.cpp chunked vocoder lands (producing real progressive audio chunks).

## current model

flow has three levels of streaming involvement:

1. **source** -- a node that produces streaming output calls
   `emit_partial_output(output_name, delta, accumulated)` from inside its
   `execute()`. this sends a `PartialOutput` event on the engine's execution
   event channel.
   - `openai_llm.rhai` uses this via `http_request_sse` emit specs to stream
     `text` and `thinking` as SSE chunks arrive.
   - `openai_tts.rhai` uses this via the same mechanism to stream
     `audio_base64` as `speech.audio.delta` events arrive.
   - the rhai host function `emit_output(name, delta)` is available for
     scripts that want to emit manually.

2. **passthrough** -- a node marked `is_stream_passthrough() = true` in its
   node trait. when a passthrough node sits downstream of a source, the
   engine's `propagate_partial_output` (engine.rs:1002-1055) forwards the
   `PartialOutput` event under the passthrough's own first output name, then
   recurses through further passthroughs.
   - only rust-implemented nodes can declare this today
     (`display.rs`, `common.rs`). scripts cannot.
   - the passthrough's `execute()` still runs exactly once, at the end, with
     the fully-accumulated value.

3. **consumer** -- a node that actually processes streaming data mid-flight.
   **does not exist.** every node's `execute()` is called once with its
   inputs fully resolved. there is no per-chunk invocation hook.

## what streaming delivers today

- [x] source -> UI: text/audio-base64 appears live in the UI via the event
  channel (the frontend subscribes to `PartialOutput` events).
- [x] source -> passthrough -> UI: stream relays through passthroughs, still
  visible live in UI at each hop.
- [ ] source -> non-passthrough node (e.g. LLM -> TTS, TTS -> some processor):
  the downstream node waits for the source to finish and sees only the final
  accumulated value. no progressive execution.

## why this matters

the gap is not visible today because:
- text streaming is fundamentally a UI-facing feature; users watch tokens
  appear, they don't chain LLM output into further nodes progressively.
- TTS streaming is not yet useful end-to-end: qwen3-tts.cpp currently sends a
  single `speech.audio.delta` per request with the full audio buffer, so
  there are no intermediate chunks to propagate anyway. this changes when
  the server's chunked vocoder decode lands (qwen3-tts.cpp task #14).

once the TTS server emits progressive chunks, a natural child use case
appears: an `AudioPlayer` node (or a `FilePipe` node) that starts playing
/ writing as bytes arrive instead of waiting for the full buffer. today
that node cannot exist -- its `execute()` would fire too late.

## proposed scope levels

three independent increments, roughly ordered by cost:

### level 1 -- declare streaming outputs in node specs (cheap)

currently `openai_tts.rhai` emits `audio_base64` partial outputs but does
not declare `audio_base64` as a formal output in its spec. downstream wiring
can't see or connect to it.

change:
- add `audio_base64` as a declared output of `openai_tts.rhai` (and any
  future scripted streaming source).
- optionally add a `streaming: true` flag on the output spec so the UI /
  connection editor can render it distinctly.

effect: downstream passthroughs can now be wired to the audio stream and
relay it to the UI. no engine changes.

### level 2 -- expose `is_stream_passthrough` to rhai script specs (small)

let scripted nodes declare themselves as stream-passthrough. required changes:
- add `streaming_passthrough: bool` to the script `spec()` return map.
- in `nodes/script.rs`, have the scripted node's `Node::is_stream_passthrough()`
  read that flag.

effect: users can build rhai-based formatters/filters that relay streams
(e.g. a node that prefixes or decorates streaming text). still no
per-chunk `execute()`; just relay.

### level 3 -- per-chunk consumer hook (big)

introduce a new optional node trait method, e.g.:

```rust
async fn execute_chunk(
    &self,
    output_name: &str,
    delta: Value,
    accumulated: Value,
    ctx: NodeContext,
) -> Result<()>;
```

and an opt-in flag (`fn is_stream_consumer() -> bool`) that makes the engine
call `execute_chunk` on each upstream `PartialOutput` event instead of
waiting for the final `execute()`.

open design questions:
- does `execute_chunk` replace `execute()` or coexist? (probably coexist --
  final `execute()` still fires with accumulated values so the node can flush
  / close / return outputs).
- backpressure: can a slow consumer pause the source? today no -- events are
  fire-and-forget on an mpsc channel. might need bounded channels or
  per-edge watermarks.
- error propagation: how does a consumer error affect upstream production?
  most natural is to cancel the whole execution, matching current behavior.
- UI/graph semantics: does a consumer edge look different from a normal
  edge? probably yes -- it should visually convey "this runs per chunk."

effect: real streaming-to-children. unblocks nodes like `AudioPlayer`,
`FilePipe`, `StreamingWebhookPost`, etc.

## dependencies / sequencing

- **qwen3-tts.cpp task #14** (chunked vocoder decode) is the motivating
  upstream work for level 3. until that lands, audio "streams" arrive as a
  single chunk and level 3 has no practical demo.
- level 1 is free-standing and can ship now.
- level 2 is free-standing.
- level 3 is the real engine change; worth doing alongside a concrete
  consumer node so the design gets validated by a real use case (audition
  mode playback in autiobook or a `FilePipe` node).

## out of scope for this document

- protocol-specific streaming formats (SSE, websockets, raw chunked
  transfer). the `http_request_sse` host function already generalizes this
  on the ingress side.
- rate limiting / buffering / backpressure in the source itself.
- persisting streamed artifacts (partial files, resumable streams).
