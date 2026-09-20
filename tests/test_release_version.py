#!/usr/bin/env python3
"""end-to-end tests for scripts/release-version.sh.

the release workflow builds nothing until this script agrees that the tag and
Cargo.toml name the same version, so a wrong answer here either blocks a real
release or publishes mislabeled tarballs. neither is visible until a tag is
already pushed, hence the coverage.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "release-version.sh"

FAILURES = []


def run(*args, version="0.6.0"):
    """run the script against a synthetic manifest pinned at `version`."""
    with tempfile.TemporaryDirectory() as tmp:
        manifest = Path(tmp) / "Cargo.toml"
        manifest.write_text(f'[package]\nname = "flow-rs"\nversion = "{version}"\n')
        return subprocess.run(
            [str(SCRIPT), *args],
            capture_output=True,
            text=True,
            env={"PATH": "/usr/bin:/bin", "CARGO_MANIFEST": str(manifest)},
        )


def check(name, cond, detail=""):
    if cond:
        print(f"  ok: {name}")
    else:
        print(f"  FAIL: {name} {detail}")
        FAILURES.append(name)


def outputs(proc):
    return dict(
        line.split("=", 1) for line in proc.stdout.strip().splitlines() if "=" in line
    )


def test_matching_tag():
    print("matching tag publishes")
    proc = run("tag", "v0.6.0", version="0.6.0")
    check("exits 0", proc.returncode == 0, proc.stderr)
    out = outputs(proc)
    check("is_release", out.get("is_release") == "true", out)
    check("version", out.get("version") == "0.6.0", out)
    check("not a prerelease", out.get("prerelease") == "false", out)


def test_mismatched_tag():
    print("tag that disagrees with Cargo.toml is refused")
    proc = run("tag", "v0.6.0", version="0.5.0")
    check("exits non-zero", proc.returncode != 0, proc.returncode)
    check("names both versions", "0.6.0" in proc.stderr and "0.5.0" in proc.stderr, proc.stderr)
    check("says what to do", "bump Cargo.toml" in proc.stderr, proc.stderr)
    check("emits no outputs", "is_release=true" not in proc.stdout, proc.stdout)


def test_prerelease_tag():
    print("suffixed tag is flagged as a prerelease")
    proc = run("tag", "v0.6.0-rc1", version="0.6.0-rc1")
    check("exits 0", proc.returncode == 0, proc.stderr)
    out = outputs(proc)
    check("is_release", out.get("is_release") == "true", out)
    check("version keeps suffix", out.get("version") == "0.6.0-rc1", out)
    check("prerelease", out.get("prerelease") == "true", out)


def test_branch_ref():
    print("branch ref builds without releasing")
    proc = run("branch", "master", version="0.6.0")
    check("exits 0", proc.returncode == 0, proc.stderr)
    out = outputs(proc)
    check("is_release false", out.get("is_release") == "false", out)
    check("no version", "version" not in out, out)


def test_malformed_tags():
    print("malformed tags are refused")
    for tag in ["v0.6", "vfoo", "0.6.0", "v0.6.0.1", "release-0.6.0"]:
        proc = run("tag", tag, version="0.6.0")
        check(f"{tag} rejected", proc.returncode != 0, proc.stdout)


def main():
    for test in [
        test_matching_tag,
        test_mismatched_tag,
        test_prerelease_tag,
        test_branch_ref,
        test_malformed_tags,
    ]:
        test()
    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} check(s): {', '.join(FAILURES)}")
        return 1
    print("all release version checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
