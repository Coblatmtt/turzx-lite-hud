"""Bounded, opt-in HTTP(S) polling for the three-lane overlay."""

from __future__ import annotations

import http.client
import json
import logging
import math
import socket
import threading
import time
from urllib.parse import urlsplit

from demo import build_demo_netmap
from settings import text, validate_url

LIMIT = 256 * 1024
TIMEOUT = 2.5
LOG = logging.getLogger(__name__)


def parse_snapshot(raw):
    if len(raw) > LIMIT:
        raise ValueError("response too large")
    obj = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(obj, dict) or not text(obj.get("wan_ip", ""), 64, True):
        raise ValueError("invalid snapshot")
    lanes = obj.get("lanes")
    if not isinstance(lanes, dict) or len(lanes) > 32:
        raise ValueError("invalid lanes")
    for key, lane in lanes.items():
        if not text(key) or not isinstance(lane, dict) or not text(lane.get("node"), 128):
            raise ValueError("invalid node")
        for field in ("up_bps", "down_bps"):
            rate = lane.get(field, 0)
            if type(rate) not in (int, float) or not 0 <= rate <= 1e15 or not math.isfinite(rate):
                raise ValueError("invalid rate")
    standby = obj.get("standby", [])
    if not isinstance(standby, list) or len(standby) > 32:
        raise ValueError("invalid standby list")
    for item in standby:
        if (
            not isinstance(item, dict)
            or not text(item.get("name"), 128)
            or type(item.get("conns", 0)) is not int
            or not 0 <= item.get("conns", 0) <= 10**9
        ):
            raise ValueError("invalid standby entry")
    return obj


class NetmapClient:
    def __init__(self, url="", interval_sec=2.0, demo_fallback=True):
        self._url = (url or "").strip()
        validate_url(self._url)
        self._interval = max(1.5, float(interval_sec))
        self._demo = demo_fallback
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._socket = None
        self._mode = "connecting"
        self._data = None
        self._fails = 0
        self._last_ok = 0.0
        if self._url:
            self._thread = threading.Thread(target=self._loop, name="netmap", daemon=True)
            self._thread.start()

    def _fetch_once(self):
        url = urlsplit(self._url)
        cls = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
        conn = cls(url.hostname, url.port, timeout=TIMEOUT)
        try:
            conn.connect()
            with self._lock:
                if self._stop.is_set():
                    raise InterruptedError
                self._socket = conn.sock
            target = url.path or "/"
            if url.query:
                target += "?" + url.query
            conn.request(
                "GET", target, headers={"Accept": "application/json", "Cache-Control": "no-cache"}
            )
            with conn.getresponse() as reply:
                if reply.status != 200:
                    raise ValueError("unexpected HTTP status")
                if reply.length is not None and reply.length > LIMIT:
                    raise ValueError("response too large")
                deadline = time.monotonic() + TIMEOUT
                raw = bytearray()
                while not self._stop.is_set():
                    part = reply.read1(min(16384, LIMIT + 1 - len(raw)))
                    if not part:
                        if reply.length:
                            raise ValueError("truncated snapshot")
                        return parse_snapshot(raw)
                    raw.extend(part)
                    if len(raw) > LIMIT or time.monotonic() > deadline:
                        raise ValueError("response limit")
                raise InterruptedError
        finally:
            with self._lock:
                self._socket = None
            conn.close()

    def _loop(self):
        while not self._stop.is_set():
            start = time.monotonic()
            try:
                data = self._fetch_once()
            except (
                OSError,
                ValueError,
                http.client.HTTPException,
                RecursionError,
                OverflowError,
            ) as exc:
                with self._lock:
                    self._fails += 1
                    if self._fails >= 2:
                        self._mode, self._data = "down", None
                    if self._fails == 2 and not self._stop.is_set():
                        LOG.warning("Netmap unavailable (%s)", type(exc).__name__)
            else:
                with self._lock:
                    self._mode, self._data = "live", data
                    self._fails = 0
                    self._last_ok = time.monotonic()
            self._stop.wait(max(0.2, self._interval - (time.monotonic() - start)))

    def get_snapshot(self):
        if self._stop.is_set():
            return "down", None
        if not self._url:
            return ("demo", build_demo_netmap()) if self._demo else ("down", None)
        with self._lock:
            if self._last_ok and time.monotonic() - self._last_ok > 2 * (self._interval + TIMEOUT):
                return "down", None
            return self._mode, self._data

    def close(self, wait=True):
        self._stop.set()
        with self._lock:
            sock = self._socket
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        if self._thread and wait:
            self._thread.join(TIMEOUT + 0.5)
