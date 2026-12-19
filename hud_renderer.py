"""TURZX 8寸竖屏 (800x1280) 硬件 + 网络流量拓扑点阵渲染引擎。

视觉规范：
- 纯黑底板 `#000`，全局 6px 物理整数点阵（抗锯齿圆点瓦片缓存）；
- 顶部默认留白 70px（机箱遮挡安全区，由 config.json 的 top_safe_margin 控制）；
- 上半屏 (y=0..480)：CPU / GPU / 显存 / 内存 四格白色点阵描边方框（四角缺一点）+ 左上红点缀
  + 白色超大百分比与副值 + 底部 8 行点阵实时历史柱（>=85% 或高温变红呼吸）；
- 下半屏 (y=480..1280，800x800 正方形)：可配置三通道网络出口流向图：
  三色实心点阵方角块（左上红点缀） -> 10px 网格点阵流动管道（支持多通道汇流 S 曲线）
  -> 点阵承接线与彩色大字/胶囊/IP 出口卡 -> 底栏红色「备用」状态灯与实时连接状态。
"""

from __future__ import annotations

import functools
import math
import os
import random
import re
import time
from collections import deque
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

W = 800
H = 1280
NET_Y_OFF = 480
SCALE = W / 720.0  # 1.111111...

STEP = 5
PSTEP = 10

# Resolve Windows fonts from the actual system drive. No font is distributed.
FONT_DIR = Path(os.environ.get("WINDIR", os.environ.get("SystemRoot", "C:/Windows"))) / "Fonts"
F_ZH_BOLD = str(FONT_DIR / "HarmonyOS_Sans_SC_Bold.ttf")
F_EN_BLACK = str(FONT_DIR / "HarmonyOS_Sans_Black.ttf")
F_MONO_BOLD = str(FONT_DIR / "consolab.ttf")
F_FALLBACK_ZH = str(FONT_DIR / "msyhbd.ttc")
F_FALLBACK_BLK = str(FONT_DIR / "ariblk.ttf")
# 调色板
C_BLACK = (0, 0, 0)
C_WHITE = (255, 255, 255)
C_RED = (255, 65, 54)  # #FF4136
C_DIM = (140, 140, 140)  # #8C8C8C
C_FOOT = (164, 164, 164)  # #A4A4A4
C_LIVE = (76, 224, 122)  # #4CE07A
C_DEMO = (255, 194, 74)  # #FFC24A
C_DOWN = (255, 90, 90)  # #FF5A5A
C_WARN_TXT = (255, 207, 122)
C_WARN_DOT = (255, 190, 80)

DEFAULT_LANES: list[dict[str, Any]] = [
    {"key": "route_a", "label": "通道A", "color": [102, 200, 255]},
    {"key": "route_b", "label": "通道B", "color": [255, 181, 71]},
    {"key": "direct", "label": "直连", "color": [110, 231, 160]},
]

DEFAULT_NODE_RULES: list[dict[str, str]] = [
    {"pattern": r"^NODE-US", "name": "US-West", "sub": "Tunnel · Primary"},
    {"pattern": r"^NODE-SG", "name": "SG-Edge", "sub": "Tunnel · Backup"},
    {"pattern": r"^DIRECT$", "name": "ISP Direct", "sub": "Local · WAN"},
]

IP_RE = re.compile(r"\(([\d.]+)\)")

# 几何常量（逻辑坐标 720 宽）
G_P = 24
G_GAP = 12
G_BAR_Y = 24
G_BAR_H = 152
G_BAR_B = G_BAR_Y + G_BAR_H  # 176
G_CARD_Y = 474
G_FOOT_Y = 702
G_INNER_W = 720 - G_P * 2  # 672
G_SEG_W = (G_INNER_W - G_GAP * 2) / 3.0  # 216.0
HIST_N = 58
PHYS_STEP = 6  # 物理像素整数点阵步长，减少非整数缩放造成的摩尔纹


def _sx(v: float) -> float:
    return v * SCALE


def _sy_hw(v: float) -> float:
    return v * SCALE


def _sy_net(v: float) -> float:
    return NET_Y_OFF + v * SCALE


def _snap(v: float, s: int) -> int:
    return int(round(v / s) * s)


def _blend(col: tuple[int, int, int], alpha: float) -> tuple[int, int, int]:
    """纯黑底色下的预乘混合，避免全屏 RGBA 合成开销。"""
    a = max(0.0, min(1.0, alpha))
    return (int(col[0] * a), int(col[1] * a), int(col[2] * a))


def _short_cpu_tag(raw: str) -> str:
    txt = (raw or "CPU").upper()
    m = re.search(
        r"(\d{4,5}X3D|\d{4,5}[A-Z]{0,2}|I[3579]-\d{4,5}[A-Z]{0,2}|ULTRA\s+\d+\s+\d+[A-Z]*)", txt
    )
    if m:
        return m.group(1)[:12]
    cleaned = re.sub(r"\(R\)|\(TM\)|AMD|INTEL|CORE|RYZEN|PROCESSOR", "", txt).strip()
    return (cleaned or txt)[:12]


def _short_gpu_tag(raw: str) -> str:
    txt = (raw or "GPU").upper()
    m = re.search(
        r"(RTX\s*\d{4}(?:\s*(?:TI|SUPER))?|GTX\s*\d{4}(?:\s*(?:TI|SUPER))?|RX\s*\d{4}(?:\s*XTX?)?)",
        txt,
    )
    if m:
        return re.sub(r"\s+", " ", m.group(1))[:12]
    cleaned = re.sub(r"NVIDIA|GEFORCE|AMD|RADEON", "", txt).strip()
    return (cleaned or txt)[:12]


def _compile_node_rules(
    rules_cfg: Sequence[dict[str, str]] | None,
) -> list[tuple[re.Pattern, str, str]]:
    out: list[tuple[re.Pattern, str, str]] = []
    for item in DEFAULT_NODE_RULES if rules_cfg is None else rules_cfg:
        try:
            pat = re.compile(str(item.get("pattern") or ""), re.I)
            out.append((pat, str(item.get("name") or ""), str(item.get("sub") or "")))
        except re.error:
            continue
    return out


@functools.lru_cache(maxsize=256)
def _aa_dot_tile(cell_px: int, radius_q: int, col: tuple[int, int, int]) -> Image.Image:
    """4x 超采样抗锯齿圆点瓦片（radius_q 为半径的 100 倍整数以便缓存）。"""
    ss = 4
    sz = cell_px * ss
    r = (radius_q / 100.0) * ss
    c = sz * 0.5
    hi = Image.new("RGB", (sz, sz), C_BLACK)
    ImageDraw.Draw(hi).ellipse([c - r, c - r, c + r, c + r], fill=col)
    return hi.resize((cell_px, cell_px), Image.Resampling.LANCZOS)


def _paste_aa_circle(
    img: Image.Image, cx: float, cy: float, radius_px: float, col: tuple[int, int, int]
) -> None:
    """4x 超采样抗锯齿实心圆（用于左上红点缀与挖空环）。"""
    ss = 4
    rad_i = int(math.ceil(radius_px)) + 1
    side = rad_i * 2
    hi = Image.new("L", (side * ss, side * ss), 0)
    c = side * ss * 0.5
    r = radius_px * ss
    ImageDraw.Draw(hi).ellipse([c - r, c - r, c + r, c + r], fill=255)
    mask = hi.resize((side, side), Image.Resampling.LANCZOS)
    img.paste(col, (int(round(cx)) - rad_i, int(round(cy)) - rad_i), mask)


def _lerp_color(cols: Sequence[tuple[int, int, int]], t: float) -> tuple[int, int, int]:
    if not cols:
        return C_WHITE
    if len(cols) == 1:
        return cols[0]
    t = max(0.0, min(1.0, t))
    pos = t * (len(cols) - 1)
    idx = min(len(cols) - 2, int(pos))
    frac = pos - idx
    c0, c1 = cols[idx], cols[idx + 1]
    return (
        int(c0[0] + (c1[0] - c0[0]) * frac),
        int(c0[1] + (c1[1] - c0[1]) * frac),
        int(c0[2] + (c1[2] - c0[2]) * frac),
    )


@functools.lru_cache(maxsize=128)
def get_font(path: str, px_size: int) -> ImageFont.FreeTypeFont:
    sz = max(8, int(round(px_size)))
    for p in (
        path,
        F_ZH_BOLD,
        F_FALLBACK_ZH,
        str(FONT_DIR / "simhei.ttf"),
        F_FALLBACK_BLK,
        str(FONT_DIR / "arialbd.ttf"),
        "DejaVuSans-Bold.ttf",
    ):
        if not p:
            continue
        try:
            return ImageFont.truetype(p, sz)
        except (OSError, ValueError):
            continue
    return ImageFont.load_default(size=sz)


def supports_chinese(font):
    try:
        return bytes(font.getmask("显")) != bytes(font.getmask("存"))
    except (OSError, UnicodeError):
        return False


def fitted_text(draw, value, font, available):
    if _text_w(draw, value, font) <= available:
        return value
    while value and _text_w(draw, value + "...", font) > available:
        value = value[:-1]
    return value + "..." if value else ""


def _text_w(
    draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, stroke: int = 0
) -> float:
    if not text:
        return 0.0
    b = draw.textbbox((0, 0), text, font=font, stroke_width=stroke)
    return float(b[2] - b[0])


def _fit_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    path: str,
    logical_size: float,
    max_logical_w: float,
    stroke: int = 0,
) -> tuple[ImageFont.FreeTypeFont, float]:
    px_sz = max(8, int(round(logical_size * SCALE)))
    f = get_font(path, px_sz)
    w_px = _text_w(draw, text, f, stroke=stroke)
    max_px = max_logical_w * SCALE
    if w_px > max_px and w_px > 1.0:
        px_sz = max(8, int(round(px_sz * max_px / w_px)))
        f = get_font(path, px_sz)
        w_px = _text_w(draw, text, f, stroke=stroke)
    return f, w_px


def _level(bps: float) -> float:
    if bps <= 4096.0:
        return 0.0
    return min(1.0, math.log10(bps / 4096.0) / math.log10(3072.0))


def _band_w(bps: float) -> float:
    return 6.0 + (_level(bps) ** 1.4) * 54.0


def _spawn_rate(bps: float) -> float:
    if bps < 1024.0:
        return 0.0
    return 1.5 + (_level(bps) ** 1.5) * 95.0


def _fmt_bps(bps: float) -> str:
    if bps < 1024.0:
        return "空闲"
    if bps < 1000.0 * 1024.0:
        k = bps / 1024.0
        return f"{k:.1f} KB/s" if k < 100.0 else f"{int(round(k))} KB/s"
    m = bps / 1048576.0
    return f"{m:.2f} MB/s" if m < 10.0 else f"{m:.1f} MB/s"


def _bez(a: float, b: float, c: float, d: float, t: float) -> float:
    m = 1.0 - t
    return m * m * m * a + 3.0 * m * m * t * b + 3.0 * m * t * t * c + t * t * t * d


def _build_path(
    sx: float, ex: float
) -> tuple[list[tuple[float, float, float, float, float]], float]:
    y0 = G_BAR_B + 2.0
    y1 = G_CARD_Y - 4.0
    my = (y0 + y1) * 0.5
    n = 48
    raw: list[tuple[float, float, float]] = []
    length = 0.0
    for k in range(n + 1):
        t = k / n
        x = _bez(sx, sx, ex, ex, t)
        y = _bez(y0, my, my, y1, t)
        if k > 0:
            length += math.hypot(x - raw[k - 1][0], y - raw[k - 1][1])
        raw.append((x, y, length))
    pts: list[tuple[float, float, float, float, float]] = []
    for k in range(n + 1):
        a = raw[max(0, k - 1)]
        b = raw[min(n, k + 1)]
        dx, dy = b[0] - a[0], b[1] - a[1]
        dist = math.hypot(dx, dy) or 1.0
        pts.append((raw[k][0], raw[k][1], raw[k][2], -dy / dist, dx / dist))
    return pts, max(1.0, length)


def _path_at(
    pts: Sequence[tuple[float, float, float, float, float]], length: float, u: float
) -> tuple[float, float, float, float]:
    s = max(0.0, min(1.0, u)) * length
    lo, hi = 0, len(pts) - 1
    while hi - lo > 1:
        mid = (lo + hi) >> 1
        if pts[mid][2] < s:
            lo = mid
        else:
            hi = mid
    a, b = pts[lo], pts[hi]
    denom = (b[2] - a[2]) or 1.0
    f = (s - a[2]) / denom
    return (
        a[0] + (b[0] - a[0]) * f,
        a[1] + (b[1] - a[1]) * f,
        a[3],
        a[4],
    )


def _edge_fade(u: float) -> float:
    return min(1.0, u / 0.05, (1.0 - u) / 0.06)


def _draw_grad_text(
    img: Image.Image,
    draw: ImageDraw.ImageDraw,
    text: str,
    cx_px: float,
    baseline_y_px: float,
    font: ImageFont.FreeTypeFont,
    cols: Sequence[tuple[int, int, int]],
    alpha: float = 1.0,
    stroke: int = 0,
) -> None:
    """绘制单色或横向平滑渐变文字（用于汇流出口卡大字与 IP）。"""
    if not text or alpha <= 0.02:
        return
    if len(cols) == 1:
        col = _blend(cols[0], alpha)
        draw.text(
            (cx_px, baseline_y_px),
            text,
            font=font,
            fill=col,
            anchor="ms",
            stroke_width=stroke,
            stroke_fill=col,
        )
        return

    b = draw.textbbox((0, 0), text, font=font, anchor="ms", stroke_width=stroke)
    tw = max(2, b[2] - b[0] + 4)
    th = max(2, b[3] - b[1] + 4)
    ox = int(round(cx_px + b[0] - 2))
    oy = int(round(baseline_y_px + b[1] - 2))

    mask = Image.new("L", (tw, th), 0)
    md = ImageDraw.Draw(mask)
    md.text(
        (2 - b[0], 2 - b[1]),
        text,
        font=font,
        fill=int(255 * max(0.0, min(1.0, alpha))),
        anchor="ms",
        stroke_width=stroke,
        stroke_fill=int(255 * max(0.0, min(1.0, alpha))),
    )
    grad = Image.new("RGB", (tw, 1))
    gpx = grad.load()
    for x in range(tw):
        gpx[x, 0] = _lerp_color(cols, x / max(1, tw - 1))
    grad = grad.resize((tw, th), Image.Resampling.NEAREST)
    img.paste(grad, (ox, oy), mask)


def _draw_grad_pill(
    img: Image.Image,
    x0: int,
    y0: int,
    pw: int,
    ph: int,
    cols: Sequence[tuple[int, int, int]],
    alpha: float = 1.0,
) -> None:
    """绘制实色或横向渐变胶囊。"""
    if pw <= 2 or ph <= 2 or alpha <= 0.02:
        return
    if len(cols) == 1:
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([x0, y0, x0 + pw, y0 + ph], radius=ph // 2, fill=_blend(cols[0], alpha))
        return
    mask = Image.new("L", (pw, ph), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, pw - 1, ph - 1], radius=ph // 2, fill=int(255 * max(0.0, min(1.0, alpha)))
    )
    grad = Image.new("RGB", (pw, 1))
    gpx = grad.load()
    for x in range(pw):
        gpx[x, 0] = _lerp_color(cols, x / max(1, pw - 1))
    grad = grad.resize((pw, ph), Image.Resampling.NEAREST)
    img.paste(grad, (x0, y0), mask)


class _LaneState:
    def __init__(self, idx: int, key: str, label: str, col: tuple[int, int, int]) -> None:
        self.i = idx
        self.key = key
        self.label = label
        self.col = col
        self.sx = G_P + idx * (G_SEG_W + G_GAP) + G_SEG_W * 0.5
        self.bps = 0.0
        self.w = 6.0
        self.lv = 0.0
        self.ex = self.sx
        self.tex = self.sx
        self.parts: list[list[float]] = []  # [u, f, v]
        self.acc = 0.0
        self._bg_key: tuple[int, int] | None = None
        self._bg_dots: list[tuple[int, int]] = []


class _SlotState:
    def __init__(self) -> None:
        self.x = float(G_P)
        self.w = float(G_INNER_W)
        self.alpha = 0.0
        self.tx = float(G_P)
        self.tw = float(G_INNER_W)
        self.ta = 0.0
        self.lanes: list[int] = []
        self.info: dict[str, str] = {"name": "", "sub": "", "ip": ""}


class HudRenderer:
    """硬件 + 网络流量拓扑统一渲染引擎（支持 config.json 自定义通道与节点映射）。"""

    def __init__(
        self,
        lanes: Sequence[dict[str, Any]] | None = None,
        node_rules: Sequence[dict[str, str]] | None = None,
        vram_tag: str = "VRAM",
        ram_tag: str = "RAM",
        font_path: str = "",
        seed: int | None = None,
    ) -> None:
        self._font = font_path or F_ZH_BOLD
        self._number_font = font_path or F_EN_BLACK
        self._mono_font = font_path or F_MONO_BOLD
        self._zh = supports_chinese(get_font(self._font, 24))
        self._rng = random.Random(seed)
        self._fixed = seed is not None
        self._cached_key: tuple[Any, ...] | None = None
        self._base_rgb: Image.Image | None = None
        self._cell_rects: list[tuple[int, int, int, int, int, int, int]] = []
        self._vram_tag = vram_tag or "VRAM"
        self._ram_tag = ram_tag or "RAM"
        self._node_rules = _compile_node_rules(node_rules)

        # 硬件历史队列（每秒推进一列，最长保留 58 秒）
        self._hist: dict[str, deque[float]] = {
            "cpu": deque(maxlen=HIST_N),
            "gpu": deque(maxlen=HIST_N),
            "vram": deque(maxlen=HIST_N),
            "mem": deque(maxlen=HIST_N),
        }
        self._last_hist_ts = 0.0

        lane_defs = list(lanes or DEFAULT_LANES)[:3]
        while len(lane_defs) < 3:
            lane_defs.append(DEFAULT_LANES[len(lane_defs)])

        self._lanes = [
            _LaneState(
                i,
                str(ld.get("key") or f"lane_{i}"),
                str(ld.get("label") or f"通道{i + 1}"),
                tuple(int(c) for c in (ld.get("color") or [102, 200, 255])[:3]),  # type: ignore[arg-type]
            )
            for i, ld in enumerate(lane_defs)
        ]
        if not self._zh:
            for lane in self._lanes:
                if not lane.label.isascii():
                    lane.label = ("Lane A", "Lane B", "Direct")[lane.i]
        self._slots = [_SlotState() for _ in range(3)]
        self._standby: list[dict[str, Any]] = []
        self._net_first = True
        self._net_mode = "down"
        self._last_frame_ts = 10.0 if self._fixed else time.monotonic()

    def seed_history(
        self,
        cpu_hist: Sequence[float],
        gpu_hist: Sequence[float],
        vram_hist: Sequence[float],
        mem_hist: Sequence[float],
    ) -> None:
        """用于 --demo 预览时预填充平滑的历史柱状曲线。"""
        for key, seq in (
            ("cpu", cpu_hist),
            ("gpu", gpu_hist),
            ("vram", vram_hist),
            ("mem", mem_hist),
        ):
            self._hist[key].clear()
            self._hist[key].extend(float(v) for v in seq[-HIST_N:])

    def _node_info(self, raw: str, wan_ip: str = "") -> dict[str, str]:
        raw_s = str(raw or "")
        m = IP_RE.search(raw_s)
        ip = m.group(1) if m else (wan_ip if raw_s.upper() == "DIRECT" else "")
        for pat, name, sub in self._node_rules:
            if pat.search(raw_s):
                return {"name": name, "sub": sub, "ip": ip}
        clean = re.sub(r"\s*\(.*\)$", "", raw_s).strip() or "—"
        return {"name": clean, "sub": "", "ip": ip}

    def _ensure_backdrop(self, top_margin: int, cpu_tag: str, gpu_tag: str) -> None:
        lanes_sig = tuple((lane.key, lane.label, lane.col) for lane in self._lanes)
        key = (top_margin, cpu_tag, gpu_tag, self._vram_tag, self._ram_tag, lanes_sig)
        if self._base_rgb is not None and self._cached_key == key:
            return

        base = Image.new("RGB", (W, H), C_BLACK)
        d = ImageDraw.Draw(base)

        # ---- 1. 上半屏硬件四格静态框架（物理 6px 严格整数网格 + 抗锯齿圆点，零摩尔纹）----
        safe_l = max(0.0, top_margin / SCALE)
        y0_area = safe_l + 12.0
        y1_area = 420.0
        cw = (720.0 - G_P * 2 - G_GAP) * 0.5
        ch = (y1_area - y0_area - G_GAP) * 0.5

        hw_meta = [
            ("CPU", cpu_tag),
            ("GPU", gpu_tag),
            ("显存" if self._zh else "VRAM", self._vram_tag),
            ("内存" if self._zh else "RAM", self._ram_tag),
        ]
        border_tile = _aa_dot_tile(PHYS_STEP, 205, _blend(C_WHITE, 0.72))
        dim_tile = _aa_dot_tile(PHYS_STEP, 150, _blend(C_WHITE, 0.12))
        r_red = 6.0 * SCALE

        f_lbl = get_font(self._font, int(round(28 * SCALE)))
        f_tag = get_font(self._font, int(round(18 * SCALE)))

        rects: list[tuple[int, int, int, int, int, int, int]] = []
        for idx, (label, tag) in enumerate(hw_meta):
            cx = G_P + (idx % 2) * (cw + G_GAP)
            cy = y0_area + (idx // 2) * (ch + G_GAP)
            x0, x1 = _snap(cx, STEP), _snap(cx + cw, STEP)
            y0, y1 = _snap(cy, STEP), _snap(cy + ch, STEP)

            bx0 = int(round(_sx(x0)))
            by0 = int(round(_sy_hw(y0)))
            b_cols = max(10, int(round((_sx(x1) - bx0) / PHYS_STEP)))
            b_rows = max(10, int(round((_sy_hw(y1) - by0) / PHYS_STEP)))
            bx1 = bx0 + b_cols * PHYS_STEP
            by1 = by0 + b_rows * PHYS_STEP

            for c in range(1, b_cols):
                base.paste(border_tile, (bx0 + c * PHYS_STEP, by0))
                base.paste(border_tile, (bx0 + c * PHYS_STEP, by1))
            for r in range(1, b_rows):
                base.paste(border_tile, (bx0, by0 + r * PHYS_STEP))
                base.paste(border_tile, (bx1, by0 + r * PHYS_STEP))

            _paste_aa_circle(base, _sx(x0 + 22), _sy_hw(y0 + 24), r_red, C_RED)
            d.text((_sx(x0 + 38), _sy_hw(y0 + 35)), label, font=f_lbl, fill=C_WHITE, anchor="ls")
            tag = fitted_text(d, tag, f_tag, _sx(165))
            d.text((_sx(x1 - 18), _sy_hw(y0 + 34)), tag, font=f_tag, fill=C_DIM, anchor="rs")

            hx0_px = bx0 + 3 * PHYS_STEP
            hy1_px = by1 - 3 * PHYS_STEP
            h_cols = max(10, b_cols - 5)
            for c in range(h_cols):
                px_cell = hx0_px + c * PHYS_STEP
                for r in range(8):
                    base.paste(dim_tile, (px_cell, hy1_px - r * PHYS_STEP))

            rects.append((x0, y0, x1, y1, hx0_px, hy1_px, h_cols))

        # ---- 2. 下半屏顶部三色点阵方角块 ----
        seg_cols = 40
        seg_rows = 28
        for lane in self._lanes:
            lx0 = lane.sx - G_SEG_W * 0.5
            ly0 = float(G_BAR_Y)
            lx0_px = int(round(_sx(lx0)))
            ly0_px = int(round(_sy_net(ly0)))
            dot_tile = _aa_dot_tile(PHYS_STEP, 255, lane.col)

            for c in range(seg_cols):
                px_cell = lx0_px + c * PHYS_STEP
                for r in range(seg_rows):
                    if (c == 0 or c == seg_cols - 1) and (r == 0 or r == seg_rows - 1):
                        continue
                    base.paste(dot_tile, (px_cell, ly0_px + r * PHYS_STEP))

            f_lane_lbl, _ = _fit_font(d, lane.label, self._font, 64.0, G_SEG_W - 24.0, stroke=0)
            d.text(
                (lx0_px + seg_cols * PHYS_STEP * 0.5, _sy_net(ly0 + 88)),
                lane.label,
                font=f_lane_lbl,
                fill=C_BLACK,
                anchor="ms",
            )

            rcx, rcy = lx0_px + 24.0, ly0_px + 24.0
            _paste_aa_circle(base, rcx, rcy, 9.5 * SCALE, C_BLACK)
            _paste_aa_circle(base, rcx, rcy, 6.0 * SCALE, C_RED)

        self._base_rgb = base
        self._cell_rects = rects
        self._cached_key = key

    def _apply_netmap(self, net_mode: str, net_data: dict[str, Any] | None) -> None:
        self._net_mode = net_mode
        if not net_data:
            self._net_first = True
            self._standby = []
            if any(slot.lanes for slot in self._slots):
                self._slots = [_SlotState() for _ in range(3)]
            for lane in self._lanes:
                lane.bps = lane.acc = 0
                lane.parts.clear()
            return

        wan_ip = str(net_data.get("wan_ip") or "")
        lanes_raw = net_data.get("lanes") or {}
        parsed = []
        for lane in self._lanes:
            v = lanes_raw.get(lane.key) or {}
            node = str(v.get("node") or ("DIRECT" if lane.key == "direct" else "—"))
            if node.lower() == "direct":
                node = "DIRECT"
            bps = float(v.get("up_bps") or 0.0) + float(v.get("down_bps") or 0.0)
            parsed.append((node, bps))

        groups: list[dict[str, Any]] = []
        for idx, (node, _bps) in enumerate(parsed):
            g = next((x for x in groups if x["node"] == node), None)
            if g is None:
                g = {"node": node, "lanes": []}
                groups.append(g)
            g["lanes"].append(idx)

        n = len(groups)
        cw = (G_INNER_W - G_GAP * (n - 1)) / max(1, n)
        for j, g in enumerate(groups):
            gx = G_P + j * (cw + G_GAP)
            gl = g["lanes"]
            for k, li in enumerate(gl):
                ex = gx + cw * (k + 1) / (len(gl) + 1)
                if abs(ex - self._lanes[li].sx) < 8.0:
                    ex = self._lanes[li].sx
                self._lanes[li].tex = ex
            sl = self._slots[j]
            sl.tx, sl.tw, sl.ta = gx, cw, 1.0
            sl.lanes = list(gl)
            sl.info = self._node_info(g["node"], wan_ip)

        for j in range(n, 3):
            self._slots[j].ta = 0.0

        for idx, (_node, bps) in enumerate(parsed):
            self._lanes[idx].bps = bps

        self._standby = list(net_data.get("standby") or [])

        if self._net_first:
            self._net_first = False
            for lane in self._lanes:
                lane.ex = lane.tex
                lane.w = _band_w(lane.bps)
                lane.lv = _level(lane.bps)
                pts, plen = _build_path(lane.sx, lane.ex)
                for _ in range(90):
                    self._step_particles(lane, plen, 1.0 / 30.0)
            for sl in self._slots:
                sl.x, sl.w, sl.alpha = sl.tx, sl.tw, sl.ta

    def _step_particles(self, lane: _LaneState, plen: float, dt: float) -> None:
        lane.acc += _spawn_rate(lane.bps) * dt
        while lane.acc >= 1.0:
            v = (150.0 + 170.0 * lane.lv) * (0.85 + self._rng.random() * 0.30)
            lane.parts.append([0.0, self._rng.random() - 0.5, v])
            lane.acc -= 1.0
        alive: list[list[float]] = []
        for p in lane.parts:
            p[0] += p[2] * dt / plen
            if p[0] < 1.0:
                alive.append(p)
        lane.parts = alive

    def _draw_hardware(
        self, img: Image.Image, d: ImageDraw.ImageDraw, snap: dict[str, Any], now_mono: float
    ) -> None:
        cpu = snap.get("cpu") or {}
        gpu = snap.get("gpu") or {}
        ram = snap.get("ram") or {}

        cpu_pct = max(0.0, min(100.0, float(cpu.get("load_pct") or 0.0)))
        cpu_temp = cpu.get("temp_c")
        gpu_pct = max(0.0, min(100.0, float(gpu.get("load_pct") or 0.0)))
        gpu_temp = float(gpu.get("temp_c") or 0.0)
        vram_u = float(gpu.get("vram_used_gb") or 0.0)
        vram_t = max(1.0, float(gpu.get("vram_total_gb") or 0.0))
        vram_pct = max(0.0, min(100.0, float(gpu.get("vram_pct") or (vram_u * 100.0 / vram_t))))
        mem_u = float(ram.get("used_gb") or 0.0)
        mem_t = max(1.0, float(ram.get("total_gb") or 0.0))
        mem_pct = max(0.0, min(100.0, float(ram.get("pct") or (mem_u * 100.0 / mem_t))))

        available = [
            cpu.get("load_pct") is not None,
            gpu.get("load_pct") is not None,
            bool(gpu.get("vram_total_gb")),
            bool(ram.get("total_gb")),
        ]
        if now_mono - self._last_hist_ts >= 0.95 or not self._hist["cpu"]:
            self._last_hist_ts = now_mono
            self._hist["cpu"].append(cpu_pct)
            self._hist["gpu"].append(gpu_pct)
            self._hist["vram"].append(vram_pct)
            self._hist["mem"].append(mem_pct)

        nom_vram = int(round(vram_t))
        nom_mem = int(round(mem_t))
        if 30 <= nom_mem <= 33:
            nom_mem = 32
        elif 61 <= nom_mem <= 65:
            nom_mem = 64

        cards = [
            (
                "cpu",
                cpu_pct,
                f"{int(round(cpu_temp))}°C" if cpu_temp is not None else "--°C",
                (cpu_temp or 0) >= 85,
            ),
            (
                "gpu",
                gpu_pct,
                f"{int(round(gpu_temp))}°C" if gpu_temp > 0 else "--°C",
                gpu_temp >= 83,
            ),
            ("vram", vram_pct, f"{vram_u:.1f}/{nom_vram}G", False),
            ("mem", mem_pct, f"{mem_u:.1f}/{nom_mem}G", False),
        ]

        f_big = get_font(self._number_font, int(round(74 * SCALE)))
        f_unit = get_font(self._number_font, int(round(74 * 0.42 * SCALE)))
        pulse = 0.65 + 0.35 * math.sin(now_mono * 5.0)

        for idx, (key, pct, side_str, side_hot) in enumerate(cards):
            x0, y0, x1, y1, hx0_px, hy1_px, cols = self._cell_rects[idx]
            cw = x1 - x0
            is_hot = pct >= 85.0
            num_col = _blend(C_RED, pulse) if is_hot else C_WHITE

            num_s = str(int(round(pct))) if available[idx] else "--"
            if not available[idx] and idx >= 2:
                side_str = "--"
            nx = _sx(x0 + 16)
            ny = _sy_hw(y0 + 104)
            d.text((nx, ny), num_s, font=f_big, fill=num_col, anchor="ls")
            wn = _text_w(d, num_s, f_big)
            d.text((nx + wn + _sx(74 * 0.05), ny), "%", font=f_unit, fill=num_col, anchor="ls")

            side_base_sz = 26.0 if len(side_str) > 4 else 34.0
            f_side, _ = _fit_font(d, side_str, self._font, side_base_sz, cw * 0.44, stroke=0)
            side_col = C_RED if side_hot else C_WHITE
            d.text(
                (_sx(x1 - 18), _sy_hw(y0 + 100)), side_str, font=f_side, fill=side_col, anchor="rs"
            )

            if not available[idx]:
                self._hist[key].clear()
                continue
            hist = list(self._hist[key])
            n = min(cols, len(hist))
            start_c = cols - n
            for c in range(start_c, cols):
                v = hist[len(hist) - n + (c - start_c)]
                lit = max(1, int(round(v / 100.0 * 8)))
                age = (cols - 1 - c) / max(1, cols)
                a = 1.0 if c == cols - 1 else round((0.95 - age * 0.40) * 16) / 16.0
                col = _blend(C_RED if v >= 85.0 else C_WHITE, a)
                tile = _aa_dot_tile(PHYS_STEP, 225, col)
                px_cell = hx0_px + c * PHYS_STEP
                for r in range(lit):
                    img.paste(tile, (px_cell, hy1_px - r * PHYS_STEP))

    def _draw_netmap(
        self, img: Image.Image, d: ImageDraw.ImageDraw, dt: float, now_mono: float
    ) -> None:
        k = 1.0 - math.exp(-dt * 3.5)

        f_rate = get_font(self._font, int(round(33 * SCALE)))
        for lane in self._lanes:
            rate_s = _fmt_bps(lane.bps) if not self._net_first else "连接中"
            if self._net_first and self._net_mode == "down":
                rate_s = "--"
            draw_s = "空 闲" if rate_s == "空闲" else rate_s
            if not self._zh:
                draw_s = {"空 闲": "Idle", "连接中": "Waiting"}.get(draw_s, draw_s)
            d.text(
                (_sx(lane.sx), _sy_net(G_BAR_Y + 135)),
                draw_s,
                font=f_rate,
                fill=C_BLACK,
                anchor="ms",
            )

        if not self._net_first:
            r_bg = 1.7 * SCALE
            sq_half = 4.0 * SCALE
            sq_rad = max(1, int(round(2.0 * SCALE)))
            for lane in self._lanes:
                lane.ex += (lane.tex - lane.ex) * k
                lane.w += (_band_w(lane.bps) - lane.w) * k
                lane.lv += (_level(lane.bps) - lane.lv) * k
                pts, plen = _build_path(lane.sx, lane.ex)
                self._step_particles(lane, plen, dt)

                bg_key = (int(round(lane.ex * 2)), int(round(lane.w * 2)))
                if lane._bg_key != bg_key:
                    seen = set()
                    dots: list[tuple[int, int]] = []
                    half_w = lane.w * 0.5
                    s_cur = 0.0
                    step_s = PSTEP * 0.5
                    while s_cur <= plen:
                        ax, ay, nx, ny = _path_at(pts, plen, s_cur / plen)
                        o = -half_w
                        while o <= half_w + 0.1:
                            gx = _snap(ax + nx * o, PSTEP)
                            gy = _snap(ay + ny * o, PSTEP)
                            if G_BAR_B < gy < G_CARD_Y:
                                ck = (gx, gy)
                                if ck not in seen:
                                    seen.add(ck)
                                    dots.append(ck)
                            o += step_s
                        s_cur += step_s
                    lane._bg_key = bg_key
                    lane._bg_dots = dots

                bg_col = _blend(lane.col, 0.24)
                for gx, gy in lane._bg_dots:
                    pxp, pyp = _sx(gx), _sy_net(gy)
                    d.ellipse([pxp - r_bg, pyp - r_bg, pxp + r_bg, pyp + r_bg], fill=bg_col)

                for p in lane.parts:
                    ax, ay, nx, ny = _path_at(pts, plen, p[0])
                    o = p[1] * lane.w
                    gx = _snap(ax + nx * o, PSTEP)
                    gy = _snap(ay + ny * o, PSTEP)
                    if G_BAR_B < gy < G_CARD_Y:
                        col = _blend(lane.col, _edge_fade(p[0]))
                        pxp, pyp = _sx(gx), _sy_net(gy)
                        d.rounded_rectangle(
                            [pxp - sq_half, pyp - sq_half, pxp + sq_half, pyp + sq_half],
                            radius=sq_rad,
                            fill=col,
                        )

            r_sock = 2.1 * SCALE
            for sl in self._slots:
                sl.x += (sl.tx - sl.x) * k
                sl.w += (sl.tw - sl.w) * k
                sl.alpha += (sl.ta - sl.alpha) * k
                if sl.alpha < 0.02 or not sl.lanes:
                    continue

                cols = [self._lanes[i].col for i in sl.lanes]
                hits = [
                    (self._lanes[i].ex, max(float(PSTEP), self._lanes[i].w), self._lanes[i].col)
                    for i in sl.lanes
                ]
                y_sock = _sy_net(G_CARD_Y)
                px_start = _snap(sl.x + 6.0, STEP)
                px_end = int(sl.x + sl.w - 6.0)
                dim_sock = _blend(C_WHITE, 0.30 * sl.alpha)
                for px in range(px_start, px_end + 1, STEP):
                    hit_col = None
                    for hx, hw, hcol in hits:
                        if abs(px - hx) <= hw * 0.5 + 2.0:
                            hit_col = hcol
                            break
                    col = _blend(hit_col, sl.alpha) if hit_col else dim_sock
                    pxp = _sx(px)
                    d.ellipse(
                        [pxp - r_sock, y_sock - r_sock, pxp + r_sock, y_sock + r_sock], fill=col
                    )

                cx_l = sl.x + sl.w * 0.5
                cx_px = _sx(cx_l)
                mw_l = max(40.0, sl.w - 36.0)

                name = sl.info.get("name") or "—"
                f_name, _ = _fit_font(d, name, self._font, 62.0, mw_l, stroke=0)
                _draw_grad_text(
                    img,
                    d,
                    name,
                    cx_px,
                    _sy_net(G_CARD_Y + 90),
                    f_name,
                    cols,
                    alpha=sl.alpha,
                    stroke=0,
                )

                sub = sl.info.get("sub") or ""
                if sub:
                    f_sub, tw_px = _fit_font(
                        d, sub, self._font, 22.0, max(30.0, mw_l - 28.0), stroke=0
                    )
                    ph_px = int(round(36.0 * SCALE))
                    pw_px = int(round(tw_px + 30.0 * SCALE))
                    px0 = int(round(cx_px - pw_px * 0.5))
                    py0 = int(round(_sy_net(G_CARD_Y + 110)))
                    _draw_grad_pill(img, px0, py0, pw_px, ph_px, cols, alpha=sl.alpha)
                    d.text(
                        (cx_px, _sy_net(G_CARD_Y + 136)),
                        sub,
                        font=f_sub,
                        fill=C_BLACK,
                        anchor="ms",
                    )

                ip = sl.info.get("ip") or ""
                if ip:
                    f_ip, _ = _fit_font(d, ip, self._mono_font, 21.0, mw_l, stroke=0)
                    _draw_grad_text(
                        img,
                        d,
                        ip,
                        cx_px,
                        _sy_net(G_CARD_Y + 178),
                        f_ip,
                        cols,
                        alpha=sl.alpha,
                        stroke=0,
                    )

        # 底栏：左侧红色「备用」+ 备用节点状态灯；右侧实时/演示/断开状态
        y_foot = _sy_net(G_FOOT_Y)
        f_foot_b = get_font(self._font, int(round(24 * SCALE)))
        f_stat = get_font(self._font, int(round(22 * SCALE)))

        x_cur = _sx(G_P)
        standby_title = "备用" if self._zh else "Standby"
        d.text((x_cur, y_foot), standby_title, font=f_foot_b, fill=C_RED, anchor="ls")
        x_cur += _text_w(d, standby_title, f_foot_b) + _sx(22)

        for sb in self._standby:
            available_px = _sx(720 - G_P - 145) - x_cur
            if available_px < _sx(60):
                break
            conns = int(sb.get("conns") or 0)
            on = conns > 0
            dcx = x_cur + _sx(7)
            dcy = _sy_net(G_FOOT_Y - 8)
            dr = _sx(6.5)
            if on:
                a_sb = 0.75 + 0.25 * math.sin(now_mono * 4.0)
                d.ellipse([dcx - dr, dcy - dr, dcx + dr, dcy + dr], fill=_blend(C_WARN_DOT, a_sb))
            else:
                d.ellipse(
                    [dcx - dr, dcy - dr, dcx + dr, dcy + dr],
                    outline=C_FOOT,
                    width=max(2, int(round(2 * SCALE))),
                )
            sb_name = self._node_info(str(sb.get("name") or "")).get("name") or "备用"
            label = f"{sb_name} {conns}" if on else sb_name
            label = fitted_text(d, label, f_foot_b, available_px - _sx(22))
            tx = x_cur + _sx(22)
            d.text(
                (tx, y_foot), label, font=f_foot_b, fill=C_WARN_TXT if on else C_FOOT, anchor="ls"
            )
            x_cur = tx + _text_w(d, label, f_foot_b) + _sx(26)

        st_map = {
            "live": ("实时", C_LIVE),
            "demo": ("演示", C_DEMO),
            "down": ("断开", C_DOWN),
            "connecting": ("连接中", C_DEMO),
        }
        st_txt, st_col = st_map.get(self._net_mode, ("断开", C_DOWN))
        if not self._zh:
            st_txt = self._net_mode.title()
        rx_end = _sx(720 - G_P)
        d.text((rx_end, y_foot), st_txt, font=f_stat, fill=st_col, anchor="rs")
        tw_st = _text_w(d, st_txt, f_stat)
        a_st = 0.72 + 0.28 * math.sin(now_mono * 3.0)
        scx = rx_end - tw_st - _sx(14)
        scy = _sy_net(G_FOOT_Y - 8)
        sr = _sx(6.0)
        d.ellipse([scx - sr, scy - sr, scx + sr, scy + sr], fill=_blend(st_col, a_st))

    def render(
        self,
        snap: dict[str, Any],
        top_margin: int = 70,
        frame_idx: int = 0,
        net_mode: str = "down",
        net_data: dict[str, Any] | None = None,
    ) -> Image.Image:
        now_mono = 10.0 + frame_idx * 0.125 if self._fixed else time.monotonic()
        dt = max(0.01, min(0.35, now_mono - self._last_frame_ts))
        if self._fixed:
            dt = 0.125 if frame_idx else 0.01
        self._last_frame_ts = now_mono

        cpu_tag = _short_cpu_tag(str((snap.get("cpu") or {}).get("name") or "CPU"))
        gpu_tag = _short_gpu_tag(str((snap.get("gpu") or {}).get("name") or "GPU"))

        self._ensure_backdrop(top_margin, cpu_tag, gpu_tag)
        assert self._base_rgb is not None

        if net_data is None and "netmap" in snap:
            nm = snap["netmap"] or {}
            net_mode = str(nm.get("mode") or net_mode)
            net_data = nm.get("data")

        self._apply_netmap(net_mode, net_data)

        img = self._base_rgb.copy()
        d = ImageDraw.Draw(img)
        self._draw_hardware(img, d, snap, now_mono)
        self._draw_netmap(img, d, dt, now_mono)
        return img
