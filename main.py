"""TURZX Lite HUD. Offline preview, Windows telemetry and USB display."""

from __future__ import annotations

import argparse
import importlib
import logging
import math
import os
import re
import signal
import time
from contextlib import ExitStack
from pathlib import Path

import hud_renderer
from demo import build_demo_hardware_snap, build_demo_netmap
from netmap_client import NetmapClient
from settings import (
    CONFIG,
    DEFAULTS,
    NETWORK_FIELDS,
    RENDER_FIELDS,
    ROOT,
    ConfigLoader,
    atomic_json,
    save_rotation,
)
from transforms import rotated

LOG = logging.getLogger("turzx")


def make_renderer(cfg, *, fixed=False, share=False):
    options = {key: cfg[key] for key in RENDER_FIELDS if key != "mask_network"}
    if cfg["mask_network"]:
        options["node_rules"] = []
    if share:
        options.update(vram_tag="VRAM", ram_tag="RAM", lanes=None, node_rules=[])
    return hud_renderer.HudRenderer(**options, seed=42 if fixed else None)


def make_client(cfg):
    return NetmapClient(cfg["netmap_url"], demo_fallback=cfg["demo_netmap"])


def masked(data, cfg, share=False):
    if not data or not (share or cfg["mask_network"]):
        return data
    lanes = cfg["lanes"] or hud_renderer.DEFAULT_LANES
    labels = {}
    hidden = {}
    for index, lane in enumerate(lanes):
        value = data["lanes"].get(lane["key"], {})
        node = value.get("node", "")
        alias = labels.setdefault(node, f"Exit {len(labels) + 1}")
        key = hud_renderer.DEFAULT_LANES[index]["key"] if share else lane["key"]
        hidden[key] = {
            "node": alias,
            "up_bps": value.get("up_bps", 0),
            "down_bps": value.get("down_bps", 0),
        }
    return {"lanes": hidden, "standby": [], "wan_ip": ""}


def seed_history(renderer):
    renderer.seed_history(
        [44 + 20 * math.sin(i * 0.22) + 8 * math.cos(i * 0.51) for i in range(48)],
        [62 + 18 * math.sin(i * 0.16 + 0.8) for i in range(48)],
        [58 + 8 * math.sin(i * 0.11) for i in range(48)],
        [56 + 6 * math.cos(i * 0.09) for i in range(48)],
    )


def preview(args):
    target = Path(args.preview)
    if target.suffix.lower() != ".png":
        raise ValueError("--preview requires a .png filename")
    if target.resolve() == (ROOT / "docs/preview.png").resolve() and (
        not args.demo or args.use_config
    ):
        raise ValueError("Use clean --demo data for the tracked image")
    # The public demo is reproducible even on a machine with a private config.
    cfg = DEFAULTS if args.demo and not args.use_config else ConfigLoader().get()
    renderer = make_renderer(cfg, fixed=args.demo, share=args.share)
    if args.demo:
        snap = build_demo_hardware_snap(8)
        seed_history(renderer)
        mode, data = "demo", build_demo_netmap(4.2)
    else:
        from sensors import HardwareMonitor

        with ExitStack() as stack:
            hw = HardwareMonitor()
            stack.callback(hw.close)
            client = make_client(cfg)
            stack.callback(client.close)
            hw.sample_all()
            time.sleep(2.2)
            snap = hw.sample_all()
            mode, data = client.get_snapshot()
    if args.share:
        snap["cpu"]["name"] = "CPU"
        snap["gpu"]["name"] = "GPU"
    image = renderer.render(
        snap,
        top_margin=cfg["top_safe_margin"],
        net_mode=mode,
        net_data=masked(data, cfg, args.share),
    )
    angle = cfg["rotation"] if args.rotation is None else args.rotation
    target.parent.mkdir(parents=True, exist_ok=True)
    rotated(image, angle).save(target, format="PNG")
    print(f"Saved {target}")
    return 0


def doctor(handshake=False):
    import sensors  # noqa: F401  # Verify live dependencies before takeover.
    from usb_screen import PRODUCT_ID, VENDOR_ID, SingleInstanceGuard, TurzxUsbDisplay, usb

    cfg = ConfigLoader().get()
    make_renderer(cfg)
    print("Configuration and display dependencies OK")
    guard = SingleInstanceGuard()
    if not guard.acquire():
        print("Another HUD owns the display")
        return 2
    with ExitStack() as stack:
        stack.callback(guard.release)
        panel = TurzxUsbDisplay()
        stack.callback(panel.close)
        if panel._backend is None:
            print("libusb backend unavailable")
            return 2
        print("libusb backend OK")
        device = usb.core.find(idVendor=VENDOR_ID, idProduct=PRODUCT_ID, backend=panel._backend)
        if device is None:
            print("Panel not found. Check the USB cable and the bound device driver.")
            return 2
        print("1CBE:0080 detected")
        usb.util.dispose_resources(device)
        if handshake:
            if not panel.connect():
                print(panel.last_error)
                return 2
            print("Interface and handshake write OK")
    return 0


class Runtime:
    """Replace long-lived objects only when their inputs change."""

    def __init__(self, cfg, demo):
        self.demo = demo
        self.cfg = cfg
        self.renderer = make_renderer(cfg)
        self.client = None if demo else make_client(cfg)

    def update(self, cfg, reload_renderer=False):
        if cfg is self.cfg and not reload_renderer:
            return
        if reload_renderer or any(cfg[k] != self.cfg[k] for k in RENDER_FIELDS + NETWORK_FIELDS):
            self.renderer = make_renderer(cfg)
        if not self.demo and any(cfg[k] != self.cfg[k] for k in NETWORK_FIELDS):
            self.client.close(wait=False)
            self.client = make_client(cfg)
        self.cfg = cfg

    def close(self):
        if self.client:
            self.client.close()


class ManagedSession:
    """A per-install status file and cooperative shutdown, never process-name killing."""

    def __init__(self, tag):
        directory = Path(os.environ["LOCALAPPDATA"]) / "TurzxLiteHud"
        self.status = directory / f"{tag}.json"
        self.stop_file = directory / f"{tag}.stop"
        self.last = None

    def mark(self, state):
        if self.last != state:
            atomic_json(self.status, {"pid": os.getpid(), "state": state})
            self.last = state

    def close(self):
        self.status.unlink(missing_ok=True)
        self.stop_file.unlink(missing_ok=True)


def display(args):
    import ctypes

    from usb_screen import SingleInstanceGuard, TurzxUsbDisplay

    if ctypes.windll.shell32.IsUserAnAdmin():
        raise PermissionError("Run the HUD from a non-elevated terminal")
    guard = SingleInstanceGuard()
    if not guard.acquire():
        LOG.error("Another HUD already owns the display")
        return 2
    with ExitStack() as stack:
        stack.callback(guard.release)
        managed = ManagedSession(args.managed) if args.managed else None
        if managed:
            stack.callback(managed.close)
            managed.mark("starting")
            if managed.stop_file.exists():
                return 0
        config = ConfigLoader()
        runtime = Runtime(config.get(), args.demo)
        stack.callback(runtime.close)
        if not args.demo:
            from sensors import HardwareMonitor

            hw = HardwareMonitor()
            stack.callback(hw.close)
        screen = TurzxUsbDisplay()
        stack.callback(screen.close)
        running = True

        def stop(*_):
            nonlocal running
            running = False

        for sig in (signal.SIGINT, signal.SIGTERM):
            previous = signal.signal(sig, stop)
            stack.callback(signal.signal, sig, previous)
        path = ROOT / "hud_renderer.py"
        stamp = path.stat().st_mtime_ns if args.dev else None
        frame = 0
        next_sample = 0.0
        last_message = None
        next_error = 0.0

        def active():
            return running and not (managed and managed.stop_file.exists())

        while active():
            start = time.monotonic()
            fresh = False
            if args.dev:
                try:
                    current = path.stat().st_mtime_ns
                    if current != stamp:
                        stamp = current
                        importlib.reload(hud_renderer)
                        fresh = True
                except (OSError, SyntaxError, ImportError):
                    LOG.warning("Renderer reload failed")
            cfg = config.get()
            runtime.update(cfg, fresh)
            if start >= next_sample:
                snap = build_demo_hardware_snap(frame) if args.demo else hw.sample_all()
                next_sample = start + 1.0
            mode, data = (
                ("demo", build_demo_netmap()) if args.demo else runtime.client.get_snapshot()
            )
            try:
                img = runtime.renderer.render(
                    snap,
                    top_margin=cfg["top_safe_margin"],
                    frame_idx=frame,
                    net_mode=mode,
                    net_data=masked(data, cfg),
                )
                angle = cfg["rotation"] if args.rotation is None else args.rotation
                ok = screen.push_frame(
                    img, rotation=angle, quality=cfg["jpeg_quality"], brightness=cfg["brightness"]
                )
                message = "Frame written" if ok else screen.last_error
            except (ValueError, TypeError, OSError, OverflowError) as exc:
                ok, message = False, f"Frame error: {type(exc).__name__}"
            if message != last_message or (not ok and start >= next_error):
                LOG.log(logging.INFO if ok else logging.WARNING, message)
                next_error = start + 30
                last_message = message
            if managed:
                managed.mark("ready" if ok else "waiting")
            frame = (frame + 1) % 100000
            end = start + (cfg["refresh_interval_sec"] if ok else 2)
            while active():
                remain = end - time.monotonic()
                if remain <= 0:
                    break
                time.sleep(min(remain, 0.25))
    return 0


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(description="TURZX 8-inch dot-matrix HUD")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--preview", metavar="FILE.png", help="write one PNG and exit")
    actions.add_argument(
        "--display", action="store_true", help="stream to USB (default for live data)"
    )
    actions.add_argument(
        "--doctor", action="store_true", help="check config, backend and USB detection"
    )
    actions.add_argument(
        "--save-rotation", type=int, choices=(0, 90, 180, 270), help="save and exit"
    )
    actions.add_argument("--flip", action="store_true", help="toggle 0/180 in config and exit")
    parser.add_argument(
        "--rotation", type=int, choices=(0, 90, 180, 270), help="override for this run"
    )
    parser.add_argument("--demo", action="store_true", help="use synthetic telemetry and network")
    parser.add_argument(
        "--use-config", action="store_true", help="include local styling in a demo PNG"
    )
    parser.add_argument("--share", action="store_true", help="hide identifiers in a preview")
    parser.add_argument("--handshake", action="store_true", help="also write sync with --doctor")
    parser.add_argument(
        "--dev", action="store_true", help="reload trusted renderer source on changes"
    )
    parser.add_argument("--managed", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.preview is not None and not args.preview.strip():
        parser.error("--preview needs a nonempty PNG path")
    if args.demo and not args.display and not args.preview:
        args.preview = "local-previews/demo.png"
    if (args.doctor or args.flip or args.save_rotation is not None) and (
        args.demo or args.preview or args.rotation is not None or args.dev or args.managed
    ):
        parser.error("Use maintenance actions separately")
    if (args.handshake and not args.doctor) or (args.share and not args.preview):
        parser.error("--handshake needs --doctor and --share needs a preview")
    if args.use_config and not (args.demo and args.preview):
        parser.error("--use-config requires a demo preview")
    if args.dev and (args.preview or args.managed):
        parser.error("--dev requires an interactive display")
    if args.managed is not None and (
        not re.fullmatch("[a-f0-9]{32}", args.managed) or not args.display
    ):
        parser.error("Invalid managed session")
    try:
        if args.flip or args.save_rotation is not None:
            print("Rotation:", save_rotation(CONFIG, args.save_rotation))
            return 0
        if args.preview:
            return preview(args)
        if args.doctor:
            return doctor(args.handshake)
        return display(args)
    except ImportError as exc:
        LOG.error("Missing dependency %s. Install requirements.txt on Windows.", exc.name)
    except (ValueError, OSError, RecursionError, RuntimeError) as exc:
        LOG.error("%s", exc)
    except KeyboardInterrupt:
        return 130
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
