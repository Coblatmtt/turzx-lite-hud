"""Guard the boundaries between public samples, local configuration and hardware."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import main
from netmap_client import parse_snapshot
from settings import DEFAULTS, ROOT


class ReleaseTests(unittest.TestCase):
    def test_bilingual_examples(self):
        samples = []
        for name in ("README.md", "README.en.md"):
            doc = (ROOT / name).read_text(encoding="utf-8")
            for key in DEFAULTS:
                self.assertIn(f"`{key}`", doc)
            sample = re.search(r"```json\n(.*?)\n```", doc, re.S)
            self.assertIsNotNone(sample)
            samples.append(parse_snapshot(sample[1].encode()))
            for target in re.findall(r"\]\(([^)]+)\)", doc):
                if not target.startswith("https://"):
                    self.assertTrue((ROOT / target).is_file(), target)
        self.assertEqual(samples[0], samples[1])

    def test_animated_asset(self):
        with Image.open(ROOT / "docs/preview.gif") as image:
            self.assertEqual(image.n_frames, 48)
            self.assertEqual(image.size, (400, 640))
            for i in range(image.n_frames):
                image.seek(i)
                self.assertNotIn("comment", image.info)

    def test_live_image_cannot_replace_public_image(self):
        with (
            patch.object(main, "ConfigLoader", side_effect=AssertionError),
            self.assertLogs("turzx", level="ERROR"),
        ):
            path = str(ROOT / "docs/preview.png")
            self.assertEqual(main.main(["--preview", path]), 1)
            self.assertEqual(main.main(["--demo", "--use-config", "--preview", path]), 1)

    def test_public_template(self):
        data = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        self.assertEqual(data["netmap_url"], "")
        self.assertEqual(data["font_path"], "")
        self.assertNotIn("://", str(data))

    def test_launcher_actions(self):
        for action in ("takeover", "restore", "flip", "reset"):
            path = Path(ROOT, f"{action}.bat")
            launcher = path.read_text(encoding="ascii")
            self.assertIn(f'-File "%~dp0manage_turzx.ps1" -Action {action}', launcher)
