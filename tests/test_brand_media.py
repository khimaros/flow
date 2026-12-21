#!/usr/bin/env python3
"""checks for brand-identity icons/tokens and deterministic media capture assets."""

import pathlib
import re
import struct
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
MEDIA_DIR = ROOT / "docs" / "media"
ICON_COLOR = MEDIA_DIR / "icon.svg"
ICON_MONO = MEDIA_DIR / "icon-mono.svg"
UI_ICON = ROOT / "ui" / "public" / "icon.svg"
UI_INDEX_HTML = ROOT / "ui" / "index.html"
UI_CSS = ROOT / "ui" / "src" / "index.css"
MAKEFILE = ROOT / "Makefile"

MAX_ICON_BYTES = 10 * 1024
MAX_HERO_BYTES = 500 * 1024


def read_webp_dimensions(data: bytes) -> tuple[int, int]:
    """parse width and height from a RIFF WEBP header (VP8, VP8L, or VP8X)."""
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("not a WEBP file")
    chunk = data[12:16]
    if chunk == b"VP8X":
        w = 1 + int.from_bytes(data[24:27], "little")
        h = 1 + int.from_bytes(data[27:30], "little")
        return w, h
    if chunk == b"VP8L":
        bits = struct.unpack_from("<I", data, 21)[0]
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8 ":
        w, h = struct.unpack_from("<HH", data, 26)
        return w & 0x3FFF, h & 0x3FFF
    raise ValueError(f"unsupported WEBP chunk: {chunk!r}")


def read_png_dimensions(data: bytes) -> tuple[int, int]:
    """parse width and height from a PNG IHDR chunk."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG file")
    return struct.unpack_from(">II", data, 16)


class BrandAndMediaTest(unittest.TestCase):
    def test_icons_exist_and_meet_craft_rules(self):
        for path in (ICON_COLOR, ICON_MONO):
            self.assertTrue(path.is_file(), f"missing icon: {path}")
            raw = path.read_bytes()
            self.assertLessEqual(len(raw), MAX_ICON_BYTES, f"icon > 10KB: {path}")
            text = raw.decode("utf-8")
            self.assertTrue(text.isascii(), f"icon must be ASCII only: {path}")
            self.assertIn('viewBox="0 0 48 48"', text)
            self.assertNotIn("<text", text)
            self.assertNotIn("<filter", text)
            self.assertNotIn("<rect", text, "icon background must be transparent")
        mono = ICON_MONO.read_text(encoding="utf-8")
        self.assertIn('fill="none"', mono)
        self.assertIn('stroke="currentColor"', mono)

    def test_favicon_wired_in_ui(self):
        self.assertTrue(UI_ICON.is_file(), "ui/public/icon.svg must exist")
        self.assertEqual(
            UI_ICON.read_text(encoding="utf-8"),
            ICON_COLOR.read_text(encoding="utf-8"),
            "ui/public/icon.svg must match docs/media/icon.svg",
        )
        html = UI_INDEX_HTML.read_text(encoding="utf-8")
        self.assertIn('href="/icon.svg"', html)

    def test_brand_tokens_in_ui_css(self):
        css = UI_CSS.read_text(encoding="utf-8")
        for token in (
            "--bg: #09090b;",
            "--surface: #121215;",
            "--border: #232329;",
            "--accent: #60a5fa;",
            "--accent: #3b82f6;",
            "--space-1: 4px;",
            "--space-5: 26px;",
            "--radius: 14px;",
            "--radius-sm: 9px;",
            "--radius-xs: 5px;",
        ):
            self.assertIn(token, css, f"missing brand token in ui/src/index.css: {token}")

    def test_hero_media_exists_and_within_budget(self):
        heroes = [
            p
            for p in (MEDIA_DIR / "hero.webp", MEDIA_DIR / "hero.png")
            if p.is_file()
        ]
        self.assertTrue(heroes, "missing docs/media/hero.webp or docs/media/hero.png")
        hero = heroes[0]
        raw = hero.read_bytes()
        self.assertGreater(len(raw), 0, "hero image must be non-empty")
        self.assertLessEqual(len(raw), MAX_HERO_BYTES, f"hero image > 500KB: {len(raw)} bytes")
        if hero.suffix == ".webp":
            w, h = read_webp_dimensions(raw)
        else:
            w, h = read_png_dimensions(raw)
        self.assertEqual((w, h), (1280, 800), f"expected 1280x800 hero, got {w}x{h}")

    def test_makefile_has_media_target(self):
        mk = MAKEFILE.read_text(encoding="utf-8")
        self.assertRegex(mk, r"(?m)^media:", "Makefile missing media target")


if __name__ == "__main__":
    unittest.main()
