#!/usr/bin/env python3
"""probe an openai-compatible tts server's voice cloning protocol end to end.

enrols a reference voice, then sweeps synthesis across models, voice-reference
forms and optional fields, reporting what each combination actually returns.
the point is to find the working combination empirically rather than from docs:
a wrong voice reference comes back as a 500 "empty audio", not as a bad request,
so the failure says nothing about its own cause.

the reference is SYNTHESIZED by default, so its transcript is known exactly --
icl cloning conditions on the reference text matching the reference audio, and a
transcript that came from an asr guess makes a bad clone indistinguishable from
a bad protocol. pass --ref-wav/--ref-text to probe with real audio instead.

stdlib only. run against a live server:

    scripts/probe-voice-clone.py --base http://host:7860 --model qwen3-tts-1.7b-customvoice:Q8_0
"""

import argparse
import io
import json
import mimetypes
import sys
import urllib.error
import urllib.request
import uuid
import wave

TIMEOUT_S = 300
# what the server wants before it will enrol a clone or speak as one.
CONSENT = "operator attests to holding rights to the reference audio"
# spoken by the generated reference, and passed back as its transcript.
REF_TEXT = "the quick brown fox jumps over the lazy dog near the river bank"
REF_INSTRUCT = "an elderly man with a slow deep southern drawl"
SAY = "hello there, this is a test of the cloned voice"
# every way a server might expect a stored voice to be named.
REF_FORMS = ["{name}", "{name}.wav", "voices/{name}.wav"]


def request(url, data=None, headers=None):
    """(status, headers, body). an http error is a result here, not a raise."""
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()
    except Exception as e:
        return 0, {}, str(e).encode()


def post_json(url, obj):
    body = json.dumps(obj).encode()
    return request(url, body, {"Content-Type": "application/json"})


def post_multipart(url, fields, filename, filedata):
    """enrolment is multipart; built by hand to keep this stdlib-only."""
    boundary = uuid.uuid4().hex
    out = io.BytesIO()
    for key, value in fields.items():
        out.write(f"--{boundary}\r\n".encode())
        out.write(f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode())
        out.write(f"{value}\r\n".encode())
    mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    out.write(f"--{boundary}\r\n".encode())
    out.write(
        f'Content-Disposition: form-data; name="voice"; filename="{filename}"\r\n'.encode()
    )
    out.write(f"Content-Type: {mime}\r\n\r\n".encode())
    out.write(filedata + b"\r\n")
    out.write(f"--{boundary}--\r\n".encode())
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    return request(url, out.getvalue(), headers)


def describe(status, headers, body):
    """one line saying what came back, and for audio what it actually is."""
    if body[:4] == b"RIFF":
        try:
            w = wave.open(io.BytesIO(body))
            detail = f"wav {w.getframerate()}hz {w.getnframes() / w.getframerate():.2f}s"
        except wave.Error as e:
            detail = f"unreadable wav: {e}"
        mark = headers.get("X-Crispasr-Spoken-Disclaimer")
        if mark:
            detail += f" disclaimer={mark}"
        return f"{status} {len(body):>7}b {detail}"
    text = body.decode("utf-8", "replace").replace("\n", " ")
    return f"{status} {len(body):>7}b {text[:110]}"


def upstream(base, model):
    return f"{base.rstrip('/')}/upstream/{model}/v1"


def generate_reference(base, model):
    """a reference clip whose transcript we know exactly, rather than guessed."""
    url = upstream(base, model) + "/audio/speech"
    body = {"input": REF_TEXT, "instructions": REF_INSTRUCT, "response_format": "wav"}
    status, headers, data = post_json(url, body)
    print(f"generate reference via {model}: {describe(status, headers, data)}")
    if data[:4] != b"RIFF":
        sys.exit("could not synthesize a reference; pass --ref-wav instead")
    return data


def enrol(base, model, name, wav, transcript):
    """store the reference, overwriting a name a previous run left behind."""
    url = upstream(base, model) + "/voices"
    fields = {"name": name, "consent_attestation": CONSENT, "transcript": transcript}
    status, headers, body = post_multipart(url, fields, f"{name}.wav", wav)
    if status == 409:
        status, headers, body = post_multipart(
            url + "?force=true", fields, f"{name}.wav", wav
        )
    print(f"enrol {name!r} via {model}: {describe(status, headers, body)}")
    return status in (200, 201)


def sweep(base, models, name, transcript):
    """every model against every voice-reference form, with and without ref_text."""
    for model in models:
        url = upstream(base, model) + "/audio/speech"
        listed = request(upstream(base, model) + "/voices")[2]
        print(f"\n=== {model}\n    registry: {listed.decode('utf-8', 'replace')[:150]}")
        cases = [("no voice", {})]
        for form in REF_FORMS:
            ref = form.format(name=name)
            cases.append((f"voice={ref}", {"voice": ref}))
            cases.append((f"voice={ref} +ref_text", {"voice": ref, "ref_text": transcript}))
        for label, extra in cases:
            body = {
                "input": SAY,
                "response_format": "wav",
                "consent_attestation": CONSENT,
                **extra,
            }
            status, headers, data = post_json(url, body)
            print(f"    {label:<34} {describe(status, headers, data)}")


def main():
    p = argparse.ArgumentParser(description="probe tts voice cloning end to end")
    p.add_argument("--base", default="http://kairos:7860", help="server root")
    p.add_argument("--model", action="append", dest="models",
                   help="model to synthesize with (repeatable)")
    p.add_argument("--gen-model", default="qwen3-tts-1.7b-voicedesign:Q8_0",
                   help="model used to synthesize the reference clip")
    p.add_argument("--enrol-model", help="model whose upstream enrols the voice")
    p.add_argument("--name", default="probe", help="registry name for the reference")
    p.add_argument("--ref-wav", help="use this wav as the reference instead")
    p.add_argument("--ref-text", help="transcript of --ref-wav, required with it")
    args = p.parse_args()

    models = args.models or [args.gen_model]
    if args.ref_wav:
        if not args.ref_text:
            sys.exit("--ref-wav needs --ref-text: icl clones on audio AND its transcript")
        wav, transcript = open(args.ref_wav, "rb").read(), args.ref_text
        print(f"reference: {args.ref_wav} ({len(wav)}b)")
    else:
        wav, transcript = generate_reference(args.base, args.gen_model), REF_TEXT
    print(f"transcript: {transcript!r}")

    if not enrol(args.base, args.enrol_model or models[0], args.name, wav, transcript):
        sys.exit("enrolment failed; nothing to probe")
    sweep(args.base, models, args.name, transcript)
    print(f"\ndelete with: curl -X DELETE {upstream(args.base, models[0])}/voices/{args.name}")


if __name__ == "__main__":
    main()
