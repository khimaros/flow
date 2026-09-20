#!/usr/bin/env python3
"""end-to-end tests for the AudioConvert node.

these drive flow-cli over a workflow written into the scratch dir, so no mock
server is involved -- the node is pure local work on a wav.

run with `make test-e2e`. skips cleanly when flow-cli is not built."""

import json
import math
import struct
import sys
import wave

import flowe2e
from flowe2e import check

SRC_RATE = 48000
SRC_SECONDS = 4.0
TONE_HZ = 440.0


def write_tone(path, rate=SRC_RATE, seconds=SRC_SECONDS, channels=1):
    """a sine rather than silence: resampling silence proves nothing, and a tone
    that survived at the right pitch proves the samples were really rewritten."""
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray()
        for i in range(int(rate * seconds)):
            v = int(20000 * math.sin(2 * math.pi * TONE_HZ * i / rate))
            frames += struct.pack("<h", v) * channels
        w.writeframes(bytes(frames))
    return path


def convert_workflow(ws, name, src, **inputs):
    """a two-node workflow: read the wav, convert it, and print the result."""
    nodes = [
        flowe2e.node("src", "AudioInput", {"audio_data": str(src)}),
        flowe2e.node("conv", "AudioConvert", inputs),
    ]
    edges = [{
        "id": "e-src-conv",
        "source": "src",
        "sourceHandle": "audio",
        "target": "conv",
        "targetHandle": "audio",
    }]
    path = ws.dir / f"{name}.json"
    path.write_text(json.dumps({"nodes": nodes, "edges": edges}))
    return path


def run_convert(ws, name, src, **inputs):
    """run the conversion and open what it wrote.

    the source tone lives in the workspace root and only the conversion writes
    into generated_assets, so the one asset there IS the output.
    """
    wf = convert_workflow(ws, name, src, **inputs)
    run = ws.run("", str(wf), stdout_targets=["conv/audio"])
    check(f"{name}: conversion runs", run.ok, run.output)
    assets = run.assets(".wav")
    check(f"{name}: wrote one wav", len(assets) == 1, assets)
    return run, wave.open(str(assets[0])) if assets else None


def tone_hz(w):
    """pitch by zero crossings. a header can say 24000 while the samples are
    garbage, aliased or silent; only the waveform proves the resampler worked."""
    w.rewind()
    frames = w.readframes(w.getnframes())
    vals = struct.unpack(f"<{len(frames) // 2}h", frames)
    crossings = sum(1 for a, b in zip(vals, vals[1:]) if (a < 0) != (b < 0))
    return crossings * w.getframerate() / (2 * len(vals))


def test_resamples_to_the_requested_rate():
    with flowe2e.Workspace() as ws:
        src = write_tone(ws.dir / "in.wav")
        _, w = run_convert(ws, "rate", src, sample_rate=24000)
        check("rate is 24000", w and w.getframerate() == 24000, w and w.getframerate())
        secs = w.getnframes() / w.getframerate()
        check("duration is preserved", abs(secs - SRC_SECONDS) < 0.05, secs)
        check("the tone survived at pitch", abs(tone_hz(w) - TONE_HZ) < 5, tone_hz(w))


def test_trims_to_max_seconds():
    """a long reference is the failure that has no error: qwen3-tts accepts it
    and synthesizes near-silence, so the trim has to happen before the upload."""
    with flowe2e.Workspace() as ws:
        src = write_tone(ws.dir / "in.wav")
        _, w = run_convert(ws, "trim", src, sample_rate=24000, max_seconds=1.5)
        secs = w.getnframes() / w.getframerate()
        check("trimmed to 1.5s", abs(secs - 1.5) < 0.05, secs)


def test_downmixes_to_mono():
    with flowe2e.Workspace() as ws:
        src = write_tone(ws.dir / "stereo.wav", channels=2)
        _, w = run_convert(ws, "mono", src, channels=1)
        check("one channel out", w.getnchannels() == 1, w.getnchannels())
        secs = w.getnframes() / w.getframerate()
        check("downmix keeps the length", abs(secs - SRC_SECONDS) < 0.05, secs)


def test_leaves_a_conforming_file_alone():
    """converting to what it already is must not resample it a second time."""
    with flowe2e.Workspace() as ws:
        src = write_tone(ws.dir / "in.wav", rate=24000, seconds=1.0)
        _, w = run_convert(ws, "noop", src, sample_rate=24000, channels=1)
        check("rate unchanged", w.getframerate() == 24000, w.getframerate())
        secs = w.getnframes() / w.getframerate()
        check("length unchanged", abs(secs - 1.0) < 0.02, secs)


if __name__ == "__main__":
    if not flowe2e.CLI.exists():
        print("SKIP: flow-cli not built")
        sys.exit(0)
    test_resamples_to_the_requested_rate()
    test_trims_to_max_seconds()
    test_downmixes_to_mono()
    test_leaves_a_conforming_file_alone()
    sys.exit(flowe2e.summary())
