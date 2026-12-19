"""Windows transport for the TURZX 800 × 1280 Win207 display."""

from __future__ import annotations

import ctypes
import struct
import time
from io import BytesIO

import libusb_package
import usb.core
import usb.util
from Crypto.Cipher import DES
from PIL import Image

from transforms import rotated

VENDOR_ID = 0x1CBE
PRODUCT_ID = 0x0080
CMD_SYNC = 10
CMD_SET_BRIGHTNESS = 14
CMD_UPLOAD_JPEG = 101
# Public Win207 framing constant, not a user credential. See NOTICE.md.
# Retained solely for device interoperability. Do not use for data security.
WIN207_FRAMING_VALUE = b"slv3tuzx"

ERROR_ALREADY_EXISTS = 183


class SingleInstanceGuard:
    """Coordinate cooperating HUD processes across Windows sessions."""

    def __init__(self, mutex_name: str = "Global\\Turzx8InchLiteHudSingleton_v2") -> None:
        self._name = mutex_name
        self._handle: int | None = None

    def acquire(self) -> bool:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        k32.CreateMutexW.restype = ctypes.c_void_p
        ctypes.set_last_error(0)
        h = k32.CreateMutexW(None, 0, self._name)
        err = ctypes.get_last_error()
        if not h:
            raise ctypes.WinError(err)
        if err == ERROR_ALREADY_EXISTS:
            k32.CloseHandle(ctypes.c_void_p(h))
            return False
        self._handle = h
        return True

    def release(self) -> None:
        if self._handle:
            try:
                ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(self._handle))
            finally:
                self._handle = None


def _build_header(cmd_id: int) -> bytearray:
    pkt = bytearray(500)
    pkt[0] = cmd_id & 0xFF
    pkt[2] = 0x1A
    pkt[3] = 0x6D
    lt = time.localtime()
    midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    ms = int(max(0.0, (time.time() - midnight) * 1000.0)) & 0xFFFFFFFF
    pkt[4:8] = struct.pack("<I", ms)
    return pkt


def _encrypt_header(plain: bytearray) -> bytes:
    cipher = DES.new(WIN207_FRAMING_VALUE, DES.MODE_CBC, WIN207_FRAMING_VALUE)
    padded = bytes(plain).ljust(504, b"\x00")
    enc = cipher.encrypt(padded)
    out = bytearray(512)
    out[: len(enc)] = enc
    out[510] = 0xA1
    out[511] = 0x1A
    return bytes(out)


class TurzxUsbDisplay:
    """Only a completed handshake exposes a connected display."""

    def __init__(self):
        self._backend = libusb_package.get_libusb1_backend()
        self._dev = self._ep_out = self._ep_in = None
        self._ready = False
        self._err_count = 0
        self._last_sync = 0.0
        self._last_brightness = None
        self.last_error = ""

    @property
    def connected(self):
        return self._ready and self._dev is not None and self._ep_out is not None

    def _failed(self, reason, disconnect=False):
        self.last_error = reason
        self._err_count += 1
        if self._err_count >= 3:
            self._err_count = 0
            if self._dev is not None:
                try:
                    self._dev.reset()
                except (usb.core.USBError, OSError, NotImplementedError, ValueError):
                    self.last_error += " (reset unavailable)"
            disconnect = True
        if disconnect:
            self.close()
        return False

    def connect(self):
        self.close()
        if self._backend is None:
            self.last_error = "libusb backend unavailable"
            return False
        try:
            self._dev = usb.core.find(
                idVendor=VENDOR_ID, idProduct=PRODUCT_ID, backend=self._backend
            )
            if self._dev is None:
                self.last_error = "panel not detected or driver unavailable"
                return False
            try:
                self._dev.set_configuration()
            except usb.core.USBError as exc:
                if exc.errno in (13, 16):
                    return self._failed("USB access denied or interface busy", True)
                # Some Windows drivers reject reconfiguring an active interface.
            cfg = self._dev.get_active_configuration()
            intf = usb.util.find_descriptor(cfg, bInterfaceNumber=0)
            if intf is None:
                return self._failed("missing USB interface 0", True)

            def endpoint(direction):
                return usb.util.find_descriptor(
                    intf,
                    custom_match=lambda ep: (
                        usb.util.endpoint_direction(ep.bEndpointAddress) == direction
                    ),
                )

            self._ep_out = endpoint(usb.util.ENDPOINT_OUT)
            self._ep_in = endpoint(usb.util.ENDPOINT_IN)
            if self._ep_out is None or self._ep_in is None:
                return self._failed("missing USB endpoint", True)
            self._drain_in()
            if not self._send_sync():
                return self._failed("initial handshake write failed", True)
        except (usb.core.USBError, OSError, ValueError, NotImplementedError) as exc:
            return self._failed("USB setup failed: " + type(exc).__name__, True)
        self._ready = True
        self.last_error = ""
        return True

    def _drain_in(self):
        if self._ep_in is None:
            return
        for _ in range(2):
            try:
                if len(self._ep_in.read(512, timeout=35)) < 512:
                    break
            except (usb.core.USBError, OSError):
                break

    def _raw_write(self, data, timeout=2500):
        if self._ep_out is None:
            return False
        try:
            if self._ep_out.write(data, timeout=timeout) != len(data):
                return False
            self._drain_in()
            return True
        except (usb.core.USBError, OSError, ValueError, NotImplementedError):
            return False

    def _send_sync(self):
        if not self._raw_write(_encrypt_header(_build_header(CMD_SYNC)), timeout=1200):
            return False
        self._last_sync = time.monotonic()
        time.sleep(0.04)
        return True

    def set_brightness(self, level):
        val = max(15, min(100, int(level)))
        hdr = _build_header(CMD_SET_BRIGHTNESS)
        hdr[8] = val
        if not self._raw_write(_encrypt_header(hdr), timeout=1000):
            return False
        self._last_brightness = val
        return True

    def push_frame(self, img: Image.Image, rotation=0, quality=94, brightness=100):
        if not self.connected and not self.connect():
            return False
        if time.monotonic() - self._last_sync > 45.0 and not self._send_sync():
            return self._failed("keep-alive write failed")
        if brightness != self._last_brightness and not self.set_brightness(brightness):
            return self._failed("brightness write failed")
        frame = rotated(img, rotation)
        if frame.mode != "RGB":
            frame = frame.convert("RGB")
        buf = BytesIO()
        frame.save(buf, format="JPEG", quality=quality, subsampling=0, optimize=False)
        jpg = buf.getvalue()
        hdr = _build_header(CMD_UPLOAD_JPEG)
        hdr[8:12] = struct.pack(">I", len(jpg))
        if not self._raw_write(_encrypt_header(hdr) + jpg, timeout=2800):
            return self._failed("JPEG write failed or incomplete")
        self._err_count = 0
        self.last_error = ""
        return True

    def close(self):
        self._ready = False
        if self._dev is not None:
            try:
                usb.util.dispose_resources(self._dev)
            except (usb.core.USBError, OSError, ValueError, NotImplementedError):
                pass
        self._dev = self._ep_out = self._ep_in = None
        self._last_brightness = None
