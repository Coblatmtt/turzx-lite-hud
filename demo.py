"""Synthetic, offline inputs for the documented preview."""

from __future__ import annotations

import math
import time
from typing import Any


def build_demo_hardware_snap(step: int = 0) -> dict[str, Any]:
    """生成用于 README 预览或无硬件测试的合成演示硬件指标（零真实机器信息）。"""
    phase = step * 0.25
    cpu_load = round(42.0 + 18.0 * math.sin(phase) + 6.0 * math.cos(phase * 2.1), 1)
    gpu_load = round(68.0 + 19.0 * math.sin(phase * 0.7 + 1.0), 1)
    vram_used = round(9.6 + 1.4 * math.sin(phase * 0.4), 1)
    ram_used = round(18.4 + 2.2 * math.cos(phase * 0.3), 1)
    return {
        "cpu": {
            "name": "AMD RYZEN 7 9700X",
            "temp_c": round(58.0 + 7.0 * math.sin(phase), 1),
            "load_pct": max(5.0, min(98.0, cpu_load)),
            "freq_ghz": 5.15,
        },
        "gpu": {
            "name": "GeForce RTX 4080",
            "temp_c": round(63.0 + 6.0 * math.sin(phase * 0.6), 1),
            "load_pct": max(5.0, min(98.0, gpu_load)),
            "vram_used_gb": vram_used,
            "vram_total_gb": 16.0,
            "vram_pct": round(vram_used * 100.0 / 16.0, 1),
            "power_w": 215.0,
            "clock_mhz": 2610,
            "fan_pct": 48,
        },
        "ram": {
            "used_gb": ram_used,
            "total_gb": 32.0,
            "pct": round(ram_used * 100.0 / 32.0, 1),
        },
    }


def build_demo_netmap(t: float | None = None) -> dict[str, Any]:
    """生成仅使用 RFC 5737 文档保留 IP 的实时动态演示拓扑数据。"""
    now = time.monotonic() if t is None else t
    wave_a = 0.5 + 0.5 * math.sin(now * 0.7)
    wave_b = 0.5 + 0.5 * math.cos(now * 0.5 + 1.1)
    wave_c = 0.5 + 0.5 * math.sin(now * 0.9 + 2.3)

    return {
        "wan_ip": "192.0.2.88",
        "lanes": {
            "route_a": {
                "node": "NODE-US (203.0.113.10)",
                "up_bps": 180_000 + wave_a * 420_000,
                "down_bps": 1_250_000 + wave_a * 2_900_000,
            },
            "route_b": {
                "node": "NODE-US (203.0.113.10)",
                "up_bps": 45_000 + wave_b * 120_000,
                "down_bps": 320_000 + wave_b * 880_000,
            },
            "direct": {
                "node": "DIRECT",
                "up_bps": 95_000 + wave_c * 240_000,
                "down_bps": 640_000 + wave_c * 1_600_000,
            },
        },
        "standby": [
            {"name": "NODE-SG (198.51.100.24)", "conns": 0},
            {"name": "Edge-JP", "conns": 2},
        ],
    }
