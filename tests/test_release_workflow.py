#!/usr/bin/env python3
"""static checks on .github/workflows/release.yml and release tooling."""

import os
import pathlib
import re
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/release.yml"
RELEASE_NOTES = ROOT / ".github/release-notes.md"
BUNDLE_SCRIPT = ROOT / "scripts/bundle-release.sh"
VERSION_SCRIPT = ROOT / "scripts/release-version.sh"
BUMP_SCRIPT = ROOT / "scripts/bump.py"
BUILD_RS = ROOT / "build.rs"
CARGO_TOML = ROOT / "Cargo.toml"
MAKEFILE = ROOT / "Makefile"

SHA_USES = re.compile(r"^\s*-?\s*uses:\s*([^\s#]+)")
FULL_SHA = re.compile(r"^[^@]+@[0-9a-f]{40}$")
BAD_TAG_GLOB = re.compile(r"v\[0-9\]\+")


class ReleaseWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")
        cls.bundle_text = BUNDLE_SCRIPT.read_text(encoding="utf-8")
        cls.version_script_text = VERSION_SCRIPT.read_text(encoding="utf-8")
        cls.build_rs_text = BUILD_RS.read_text(encoding="utf-8")
        cls.cargo_text = CARGO_TOML.read_text(encoding="utf-8")
        cls.makefile_text = MAKEFILE.read_text(encoding="utf-8")

    def test_exists_and_ascii(self):
        self.assertTrue(WORKFLOW.is_file())
        self.assertTrue(self.text.isascii(), "workflow must be ASCII only")

    def test_tag_glob_has_no_regex_plus(self):
        top = self.text.split("\njobs:", 1)[0]
        self.assertIsNone(
            BAD_TAG_GLOB.search(top),
            "github actions tag filters use glob syntax, not regex '+'",
        )
        self.assertIn("v[0-9]*.[0-9]*.[0-9]*", top)

    def test_actions_pinned_to_full_sha(self):
        uses = [
            m.group(1)
            for line in self.text.splitlines()
            if (m := SHA_USES.match(line))
        ]
        self.assertTrue(uses, "expected at least one uses: step")
        for ref in uses:
            self.assertRegex(ref, FULL_SHA, f"action not pinned to 40-char sha: {ref}")

    def test_concurrency_and_least_privilege(self):
        self.assertIn("cancel-in-progress: false", self.text)
        # top-level permissions must be read-only (write belongs only on publish)
        top, jobs = self.text.split("\njobs:", 1)
        self.assertIn("contents: read", top)
        self.assertNotIn("contents: write", top)
        # only the publish job may hold contents: write
        before_publish, _, _ = jobs.partition("\n  publish:")
        self.assertNotIn(
            "contents: write",
            before_publish,
            "contents: write must be scoped to the publish job only",
        )

    def test_no_workflow_level_secrets(self):
        top = self.text.split("\njobs:", 1)[0]
        self.assertNotIn(
            "secrets.", top, "scope secrets to individual steps, not workflow env"
        )

    def test_pinned_toolchain_via_mise(self):
        self.assertNotIn("dtolnay/rust-toolchain", self.text)
        self.assertIn("jdx/mise-action@", self.text)
        self.assertIn('MISE_AUTO_INSTALL: "0"', self.text)

    def test_uses_gh_release_and_checksums(self):
        self.assertNotIn("softprops/action-gh-release", self.text)
        self.assertIn("gh release create", self.text)
        self.assertIn("SHA256SUMS", self.text)
        self.assertIn("LC_ALL=C sha256sum", self.text)

    def test_release_notes_and_reap_installability(self):
        self.assertTrue(RELEASE_NOTES.is_file(), ".github/release-notes.md must exist")
        notes = RELEASE_NOTES.read_text(encoding="utf-8")
        self.assertTrue(notes.isascii(), ".github/release-notes.md must be ASCII only")
        self.assertIn("## install", notes)
        self.assertIn("reap install", notes)
        self.assertIn("-a '*-", notes)
        self.assertIn("SHA256SUMS", notes)
        self.assertIn("## quick start", notes)
        _, _, publish_section = self.text.partition("\n  publish:")
        self.assertIn("actions/checkout@", publish_section)
        self.assertIn(".github/release-notes.md", publish_section)
        self.assertIn("--generate-notes", publish_section)

    def test_makefile_canonical_targets(self):
        for target in (
            "build",
            "lint",
            "test",
            "test-e2e",
            "precommit",
            "bump",
            "release",
            "clean",
            "clean-intermediates",
        ):
            self.assertRegex(
                self.makefile_text,
                rf"(?m)^{re.escape(target)}:",
                f"Makefile missing canonical target: {target}",
            )

    def test_cargo_build_locked_remapped_and_stripped(self):
        self.assertIn("--locked", self.bundle_text)
        self.assertIn("--remap-path-prefix", self.bundle_text)
        self.assertIn("[profile.release]", self.cargo_text)
        self.assertIn("strip = true", self.cargo_text)

    def test_manifest_version_matches_tag(self):
        self.assertIn(
            "GITHUB_REF_NAME#v",
            self.text,
            "prepare job must verify Cargo.toml version == tag",
        )
        self.assertIn("Cargo.toml", self.text)
        self.assertIn("Cargo.toml", self.version_script_text)

    def test_no_build_rs_git_version_override(self):
        self.assertNotIn("APP_VERSION", self.build_rs_text)
        self.assertNotIn("describe", self.build_rs_text)

    def test_make_bump_target_and_script(self):
        self.assertTrue(BUMP_SCRIPT.is_file(), "scripts/bump.py must exist")
        self.assertIn("\nbump:\n", self.makefile_text)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            manifest = tmp_path / "Cargo.toml"
            manifest.write_text('[package]\nname = "flow-rs"\nversion = "0.5.3"\n', encoding="utf-8")
            # default minor bump resets patch to 0
            proc = subprocess.run(
                ["python3", str(BUMP_SCRIPT), "--root", str(tmp_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn('version = "0.6.0"', manifest.read_text(encoding="utf-8"))
            self.assertIn("git tag v0.6.0", proc.stdout)
            # explicit patch bump
            proc = subprocess.run(
                ["python3", str(BUMP_SCRIPT), "--root", str(tmp_path), "--level", "patch"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn('version = "0.6.1"', manifest.read_text(encoding="utf-8"))
            # explicit major bump
            proc = subprocess.run(
                ["python3", str(BUMP_SCRIPT), "--root", str(tmp_path), "--level", "major"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn('version = "1.0.0"', manifest.read_text(encoding="utf-8"))
            # explicit version override
            proc = subprocess.run(
                ["python3", str(BUMP_SCRIPT), "--root", str(tmp_path), "--version", "v1.2.3"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn('version = "1.2.3"', manifest.read_text(encoding="utf-8"))

    def test_bump_refreshes_cargo_lock_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            empty_cargo_home = tmp_path / "empty_cargo_home"
            empty_cargo_home.mkdir()
            (tmp_path / "Cargo.toml").write_text(self.cargo_text, encoding="utf-8")
            lock_text = (ROOT / "Cargo.lock").read_text(encoding="utf-8")
            (tmp_path / "Cargo.lock").write_text(lock_text, encoding="utf-8")
            env = {**os.environ, "CARGO_HOME": str(empty_cargo_home)}
            proc = subprocess.run(
                ["python3", str(BUMP_SCRIPT), "--root", str(tmp_path), "--version", "9.8.7"],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            updated_lock = (tmp_path / "Cargo.lock").read_text(encoding="utf-8")
            self.assertIn('name = "flow-rs"\nversion = "9.8.7"', updated_lock)
            # only the single local package version line may differ
            old_lines = lock_text.splitlines()
            new_lines = updated_lock.splitlines()
            self.assertEqual(len(old_lines), len(new_lines))
            diffs = [
                (old, new)
                for old, new in zip(old_lines, new_lines)
                if old != new
            ]
            self.assertEqual(len(diffs), 1, f"expected 1 changed line in Cargo.lock, got {diffs}")
            self.assertEqual(diffs[0][1], 'version = "9.8.7"')


if __name__ == "__main__":
    unittest.main()
