"""Windows adapter tests, using synthetic mappings and USB endpoints."""

import struct
import sys
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

if sys.platform == "win32":
    import sensors
    import usb_screen as usb


@unittest.skipUnless(sys.platform == "win32", "Windows sensors")
class SensorTests(unittest.TestCase):
    def test_hwinfo(self):
        self.assertEqual(sensors.SM2_HEADER.size, 44)
        for size in (316, 460):
            raw = bytearray(44 + size)
            struct.pack_into("<4sIIqIIIIII", raw, 0, b"HWiS", 2, 1, 0, 44, 0, 0, 44, size, 1)
            struct.pack_into("<I", raw, 44, 1)
            raw[56:67] = b"CPU Package"
            struct.pack_into("<d", raw, 44 + 284, 63.5)
            self.assertEqual(sensors.parse_hwinfo(raw), 63.5)
            with self.assertRaises(ValueError):
                sensors.parse_hwinfo(raw[:-1])
            raw[:4] = b"DEAD"
            with self.assertRaises(ValueError):
                sensors.parse_hwinfo(raw)

    def test_mapping_limits(self):
        for size, count in [(8, 1), (316, 0), (460, 100000), (4096, 8192)]:
            raw = struct.pack("<4sIIqIIIIII", b"HWiS", 2, 1, 0, 44, 0, 0, 44, size, count)
            with self.assertRaises(ValueError):
                sensors.reading_layout(raw)

    def test_missing_nvml(self):
        with patch.object(sensors.NvmlGpuProbe, "_init_nvml"):
            result = sensors.NvmlGpuProbe().sample()
            self.assertIsNone(result["load_pct"])
            self.assertIsNone(result["vram_total_gb"])

    def test_no_clr_by_default(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertTrue(sensors.CpuTempProbe()._clr_disabled)


@unittest.skipUnless(sys.platform == "win32", "Windows panel")
class DisplayTests(unittest.TestCase):
    def setUp(self):
        self.dev = MagicMock()
        self.write = MagicMock(side_effect=lambda data, timeout: len(data))
        self.endpoint = MagicMock()
        self.endpoint.write = self.write
        self.endpoint.read.return_value = b""
        for obj, name, value in [
            (usb.libusb_package, "get_libusb1_backend", MagicMock()),
            (usb.usb.core, "find", self.dev),
            (usb.usb.util, "find_descriptor", self.endpoint),
            (usb.usb.util, "dispose_resources", None),
            (usb.time, "sleep", None),
        ]:
            ctx = patch.object(obj, name, return_value=value)
            ctx.start()
            self.addCleanup(ctx.stop)
        self.panel = usb.TurzxUsbDisplay()
        self.img = Image.new("RGB", (20, 30))

    def test_partial_write_never_confirms_sync(self):
        self.write.side_effect = [1]
        self.assertFalse(self.panel.connect())
        self.assertFalse(self.panel.connected)
        usb.usb.util.dispose_resources.assert_called_once_with(self.dev)

    def test_brightness_retry_and_cache(self):
        self.write.side_effect = [512, 1]
        self.assertFalse(self.panel.push_frame(self.img))
        self.assertIsNone(self.panel._last_brightness)
        self.write.side_effect = lambda data, timeout: len(data)
        self.assertTrue(self.panel.push_frame(self.img))
        self.assertEqual(self.panel._last_brightness, 100)
        self.assertTrue(self.panel.push_frame(self.img))
        self.assertEqual(self.write.call_count, 5)
        self.assertEqual(self.panel._err_count, 0)

    def test_three_incomplete_frames_reset_then_recover(self):
        self.write.side_effect = [512, 512, 1, 1, 1]
        for _ in range(3):
            self.assertFalse(self.panel.push_frame(self.img))
        self.dev.reset.assert_called_once()
        self.assertFalse(self.panel.connected)
        self.write.side_effect = lambda data, timeout: len(data)
        self.assertTrue(self.panel.push_frame(self.img))

    def test_bad_keep_alive_skips_frame(self):
        self.assertTrue(self.panel.connect())
        self.panel._last_sync -= 60
        self.write.side_effect = [0]
        self.assertFalse(self.panel.push_frame(self.img))
        self.assertEqual(self.write.call_count, 2)

    def test_missing_panel_is_retryable(self):
        usb.usb.core.find.return_value = None
        self.assertFalse(self.panel.push_frame(self.img))
        self.assertFalse(self.panel.connected)
        self.assertIn("not detected", self.panel.last_error)
