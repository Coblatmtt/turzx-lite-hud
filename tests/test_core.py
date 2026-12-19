"""Cross-platform tests. No panel, user configuration or network needed."""

import json
import math
import socket
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import main
from demo import build_demo_hardware_snap, build_demo_netmap
from hud_renderer import HudRenderer
from netmap_client import LIMIT, NetmapClient, parse_snapshot
from settings import DEFAULTS, ROOT, ConfigLoader, atomic_json, save_rotation, validated


class ConfigTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "config.json"

    def test_template(self):
        raw = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        cfg = validated(raw)
        self.assertEqual(set(raw), set(DEFAULTS))
        for key in DEFAULTS.keys() - {"lanes", "node_rules"}:
            self.assertEqual(cfg[key], DEFAULTS[key])
        main.make_renderer(cfg)

    def test_reverting_fields_and_deleting_file(self):
        loader = ConfigLoader(self.path)
        self.assertEqual(loader.get(), DEFAULTS)
        atomic_json(self.path, {"netmap_url": "https://example.invalid/api"})
        self.assertTrue(loader.get()["netmap_url"])
        atomic_json(self.path, {"rotation": 180})
        self.assertEqual(loader.get()["netmap_url"], "")
        self.path.unlink()
        self.assertEqual(loader.get(), DEFAULTS)

    def test_reload_preserves_last_valid_settings(self):
        self.path.write_text('{"rotation":90}', encoding="utf-8-sig")
        loader = ConfigLoader(self.path)
        self.assertEqual(loader.get()["rotation"], 90)
        self.path.write_bytes(b"{")
        with self.assertLogs("settings", level="WARNING"):
            self.assertEqual(loader.get()["rotation"], 90)
        with self.assertRaises(ValueError):
            ConfigLoader(self.path).get()

    def test_rotation_is_atomic(self):
        self.assertEqual(save_rotation(self.path, 90), 90)
        self.assertEqual(save_rotation(self.path), 180)
        self.assertEqual(save_rotation(self.path), 0)
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            save_rotation(self.path, 360)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_bad_fields(self):
        for key, bad in (
            ("rotation", 22),
            ("brightness", True),
            ("refresh_interval_sec", math.inf),
            ("lanes", [None]),
            ("node_rules", ["rule"]),
            ("top_safe_margin", None),
            ("not_a_field", True),
            ("netmap_url", "file:///sample"),
            ("demo_netmap", 1),
            ("node_rules", [{"pattern": "[", "name": "bad"}]),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validated({key: bad})

    def test_rgb_and_duplicate_keys(self):
        rows = [{"key": k, "label": k, "color": [0, 128, 255]} for k in "abc"]
        for invalid in ([1], [0, 2, 256], ["red", 0, 1]):
            with self.assertRaises(ValueError):
                validated({"lanes": [{**rows[0], "color": invalid}, *rows[1:]]})
        with self.assertRaises(ValueError):
            validated({"lanes": [rows[0]] * 3})

    def test_runtime_rebuilds_only_affected_components(self):
        with patch("main.make_client") as factory:
            runtime = main.Runtime(DEFAULTS, demo=False)
            old = runtime.renderer
            runtime.update(validated({"brightness": 80}))
            self.assertIs(runtime.renderer, old)
            runtime.update(validated({"ram_tag": "MEM"}))
            self.assertIsNot(runtime.renderer, old)
            self.assertEqual(factory.call_count, 1)
            runtime.update(validated({"netmap_url": "https://example.invalid"}))
            runtime.update(DEFAULTS)
            self.assertEqual(factory.call_count, 3)
            self.assertEqual(factory.return_value.close.call_count, 2)
            runtime.close()


class NetworkTests(unittest.TestCase):
    def test_offline(self):
        with patch.object(socket, "create_connection", side_effect=AssertionError) as net:
            for url, enabled, mode in [
                ("", True, "demo"),
                ("  ", False, "down"),
                (None, True, "demo"),
            ]:
                client = NetmapClient(url, demo_fallback=enabled)
                self.assertIsNone(client._thread)
                self.assertEqual(client.get_snapshot()[0], mode)
                client.close()
            net.assert_not_called()

    def test_protocol(self):
        data = build_demo_netmap(4.2)
        self.assertEqual(parse_snapshot(json.dumps(data).encode()), data)
        for bad in (
            [],
            {"lanes": [None]},
            {"lanes": {}, "standby": [None]},
            {"lanes": {"x": {"node": "edge", "up_bps": "?"}}},
            {"lanes": {"x": {"node": "edge", "down_bps": math.nan}}},
        ):
            with self.assertRaises(ValueError):
                parse_snapshot(json.dumps(bad).encode())
        with self.assertRaises(ValueError):
            parse_snapshot(b" " * (LIMIT + 1))

    def test_redirect_refused(self):
        client = NetmapClient()
        client._url = "http://example.invalid/netmap"
        with patch("netmap_client.http.client.HTTPConnection") as connection:
            response = connection.return_value.getresponse.return_value.__enter__.return_value
            response.status = 301
            with self.assertRaises(ValueError):
                client._fetch_once()
            self.assertEqual(connection.call_count, 1)
            connection.return_value.close.assert_called_once()

    def test_two_failures_then_recovery(self):
        client = NetmapClient()
        client._url = "http://example.invalid/netmap"
        data = build_demo_netmap(1)
        modes = []

        def wait(_):
            modes.append(client.get_snapshot()[0])
            if len(modes) == 4:
                client._stop.set()

        with (
            patch.object(client, "_fetch_once", side_effect=[data, OSError(), OSError(), data]),
            patch.object(client._stop, "wait", side_effect=wait),
            self.assertLogs("netmap_client", level="WARNING"),
        ):
            client._loop()
        self.assertEqual(modes, ["live", "live", "down", "live"])

    def test_masking(self):
        data = build_demo_netmap(1)
        hidden = main.masked(data, DEFAULTS, share=True)
        self.assertFalse(hidden["wan_ip"])
        self.assertFalse(hidden["standby"])
        self.assertNotIn("NODE", str(hidden))
        self.assertNotIn("203.0.113.", str(hidden))
        self.assertEqual(hidden["lanes"]["route_a"]["node"], hidden["lanes"]["route_b"]["node"])
        self.assertTrue(data["wan_ip"])

    def test_no_stale_animation(self):
        renderer = HudRenderer()
        renderer._apply_netmap("live", build_demo_netmap(1))
        renderer._apply_netmap("down", None)
        self.assertTrue(all(not lane.parts and lane.bps == 0 for lane in renderer._lanes))
        self.assertEqual(renderer._standby, [])


class PreviewTests(unittest.TestCase):
    def test_preview_without_hardware_or_config(self):
        with (
            tempfile.TemporaryDirectory() as work,
            patch.object(main, "ConfigLoader", side_effect=AssertionError),
            patch.object(main, "make_client", side_effect=AssertionError),
        ):
            for angle in (0, 90, 180, 270):
                path = Path(work) / "demo image.png"
                self.assertEqual(
                    main.main(["--demo", "--preview", str(path), "--rotation", str(angle)]), 0
                )
                with Image.open(path) as img:
                    self.assertEqual(img.size, (1280, 800) if angle % 180 else (800, 1280))
                    self.assertFalse(img.getexif())

    def test_deterministic(self):
        def render():
            renderer = main.make_renderer(DEFAULTS, fixed=True)
            main.seed_history(renderer)
            return renderer.render(
                build_demo_hardware_snap(8), net_mode="demo", net_data=build_demo_netmap(4.2)
            ).tobytes()

        self.assertEqual(render(), render())

    def test_missing_sensors(self):
        img = HudRenderer().render({}, net_mode="down")
        self.assertEqual(img.size, (800, 1280))

    def test_public_png_has_no_extra_chunks(self):
        raw = (ROOT / "docs/preview.png").read_bytes()
        pos = 8
        chunks = []
        while pos < len(raw):
            length, kind = struct.unpack_from(">I4s", raw, pos)
            pos += length + 12
            chunks.append(kind)
        self.assertEqual(set(chunks), {b"IHDR", b"IDAT", b"IEND"})
        self.assertEqual(pos, len(raw))
        with Image.open(ROOT / "docs/preview.png") as img:
            self.assertEqual(img.size, (800, 1280))
            img.verify()
