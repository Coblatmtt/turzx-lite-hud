"""Validated configuration snapshots, shared by the preview and the live loop."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.json"
DEFAULTS = {
    "rotation": 0,
    "top_safe_margin": 70,
    "brightness": 100,
    "jpeg_quality": 94,
    "refresh_interval_sec": 0.25,
    "netmap_url": "",
    "demo_netmap": True,
    "vram_tag": "VRAM",
    "ram_tag": "RAM",
    "lanes": None,
    "node_rules": None,
    "mask_network": False,
    "font_path": "",
}
RENDER_FIELDS = ("lanes", "node_rules", "vram_tag", "ram_tag", "font_path", "mask_network")
NETWORK_FIELDS = ("netmap_url", "demo_netmap")
LOG = logging.getLogger(__name__)


def require(ok, field):
    if not ok:
        raise ValueError(f"Invalid setting: {field}")


def text(value, limit=64, empty=False):
    return (
        isinstance(value, str)
        and len(value) <= limit
        and value.isprintable()
        and (empty or bool(value.strip()))
    )


def validate_url(url):
    require(text(url, 2048, True) and not any(c.isspace() for c in url), "netmap_url")
    if not url:
        return
    try:
        u = urlsplit(url)
        ok = (
            u.scheme in {"http", "https"}
            and u.hostname
            and u.username is None
            and not u.fragment
            and u.port != 0
            and "%" not in u.hostname
            and "\\" not in url
            and url.isascii()
        )
    except ValueError:
        ok = False
    require(ok, "netmap_url")


def validated(raw):
    require(isinstance(raw, dict), "expected an object")
    require(not raw.keys() - DEFAULTS.keys(), "unknown key, compare config.example.json")
    cfg = {**DEFAULTS, **raw}
    for key, low, high in (
        ("brightness", 15, 100),
        ("jpeg_quality", 1, 100),
        ("top_safe_margin", 0, 90),
    ):
        require(type(cfg[key]) is int and low <= cfg[key] <= high, key)
    require(type(cfg["rotation"]) is int and cfg["rotation"] in (0, 90, 180, 270), "rotation")
    period = cfg["refresh_interval_sec"]
    require(
        type(period) in (int, float) and 0.15 <= period <= 60 and math.isfinite(period),
        "refresh_interval_sec",
    )
    for key in ("demo_netmap", "mask_network"):
        require(type(cfg[key]) is bool, key)
    for key in ("vram_tag", "ram_tag"):
        require(text(cfg[key], 24), key)
    require(text(cfg["font_path"], 512, True), "font_path")
    if cfg["font_path"]:
        font = Path(cfg["font_path"])
        require(
            font.is_absolute()
            and not str(font).startswith("\\\\")
            and font.suffix.lower() in {".ttf", ".ttc", ".otf"}
            and font.is_file(),
            "font_path",
        )
        from PIL import ImageFont

        try:
            ImageFont.truetype(str(font), 20)
        except (OSError, ValueError):
            raise ValueError("Unreadable font_path") from None
    require(isinstance(cfg["netmap_url"], str), "netmap_url")
    cfg["netmap_url"] = cfg["netmap_url"].strip()
    validate_url(cfg["netmap_url"])
    if "lanes" in raw:
        lanes = cfg["lanes"]
        require(isinstance(lanes, list) and len(lanes) == 3, "lanes: exactly three")
        for lane in lanes:
            require(isinstance(lane, dict) and set(lane) == {"key", "label", "color"}, "lanes[]")
            require(text(lane["key"]) and text(lane["label"], 16), "lane key/label")
            color = lane["color"]
            require(
                isinstance(color, list)
                and len(color) == 3
                and all(type(c) is int and 0 <= c <= 255 for c in color),
                "RGB color",
            )
        require(len({lane["key"] for lane in lanes}) == 3, "duplicate lane key")
    if "node_rules" in raw:
        rules = cfg["node_rules"]
        require(isinstance(rules, list) and len(rules) <= 32, "node_rules")
        for rule in rules:
            require(
                isinstance(rule, dict)
                and set(rule) <= {"name", "sub", "pattern"}
                and text(rule.get("name"), 40)
                and text(rule.get("sub", ""), 40, True)
                and text(rule.get("pattern"), 96),
                "node_rules[]",
            )
            pattern = rule["pattern"]
            # Local rules match remote node names. Allow simple prefix and class patterns.
            require(
                not re.search(r"(?<!\\)[(){}]|\\[1-9]", pattern)
                and len(re.findall(r"(?<!\\)[*+?]", pattern)) <= 2,
                "node_rules.pattern",
            )
            try:
                re.compile(pattern, re.I)
            except re.error:
                raise ValueError("Invalid node_rules.pattern") from None
    return cfg


def read_raw(path):
    with path.open("rb") as f:
        data = f.read(65537)
    require(len(data) <= 65536, "config exceeds 64 KiB")
    return json.loads(data.decode("utf-8-sig"))


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp"
        ) as f:
            tmp = Path(f.name)
            json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.025 * (attempt + 1))
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def save_rotation(path, angle=None):
    raw = read_raw(path) if path.exists() else {}
    current = validated(raw)["rotation"]
    raw["rotation"] = (0 if current == 180 else 180) if angle is None else angle
    validated(raw)
    atomic_json(path, raw)
    return raw["rotation"]


class ConfigLoader:
    def __init__(self, path=CONFIG):
        self.path = path
        self._stamp = object()
        self._cfg = None

    def get(self):
        try:
            stat = self.path.stat()
            stamp = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
        except FileNotFoundError:
            stamp = None
        except OSError:
            if self._cfg is None:
                raise
            LOG.warning("Configuration unavailable. Retaining the last valid settings.")
            return self._cfg
        if self._stamp != stamp:
            try:
                new = validated(read_raw(self.path) if stamp is not None else {})
            except (ValueError, OSError, RecursionError) as exc:
                if self._cfg is None:
                    raise
                reason = str(exc) if type(exc) is ValueError else type(exc).__name__
                LOG.warning("Rejected config change (%s). Keeping last valid settings.", reason)
            else:
                self._cfg = new
            self._stamp = stamp
        return self._cfg
