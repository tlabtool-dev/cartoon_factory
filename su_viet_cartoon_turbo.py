import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import wave
from concurrent.futures import ProcessPoolExecutor

import cairo
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import cartoon_shorts

# ==============================================================================
# SU VIET CARTOON ENGINE v3.0 TURBO — 10x Faster Parallel Renderer (~2-3 min)
# - Renders at crisp 1280x720 @ 15 fps (classic 2D cartoon cadence) -> FFmpeg
#   fast C-level Lanczos upscale to 1920x1080!
# - Zero per-frame PIL background resize (instant RAM copy!)
# - Multi-core parallel rendering per scene + instant FFmpeg concat!
# ==============================================================================

W, H = 1280, 720
FPS = 15
SR = 24000

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]
FONT_BOLD = next((f for f in FONT_CANDIDATES if os.path.exists(f)), None)
_FONT_CACHE = {}


def get_font(size):
    sz = max(10, int(size))
    if sz not in _FONT_CACHE:
        if FONT_BOLD:
            _FONT_CACHE[sz] = ImageFont.truetype(FONT_BOLD, sz)
        else:
            _FONT_CACHE[sz] = ImageFont.load_default()
    return _FONT_CACHE[sz]


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Su Viet Cartoon Engine v3.0 Turbo")
    parser.add_argument(
        "--carton-dir",
        default="",
        help="Root carton directory containing <ep-name>/storyboard.json",
    )
    parser.add_argument(
        "--ep-name",
        default="",
        help="Episode folder name (defaults to EP_NAME env var or Ep01_Bach_Dang_938)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=0,
        help="Number of parallel render worker processes (0 = auto up to 4)",
    )
    parser.add_argument(
        "--shorts-count",
        type=int,
        default=-1,
        help="Number of 9:16 Shorts to auto-cut (0=disable, -1=read SHORTS_COUNT env or default 5)",
    )
    parser.add_argument(
        "--test-bench",
        action="store_true",
        help="Run synthetic in-memory CPU benchmark without external assets",
    )
    return parser.parse_args(argv)


# ---- Global Path Resolver (runs once in main, passed cleanly to workers) ----
def resolve_dirs(carton_dir="", ep_name=""):
    ep_name = ep_name or os.environ.get("EP_NAME", "Ep01_Bach_Dang_938")
    candidates = [
        carton_dir,
        os.environ.get("CARTON_DIR", ""),
        os.path.join(os.getcwd(), "work"),
        "/tmp/carton_work",
        os.path.join(tempfile.gettempdir(), "carton_work"),
        "/content/drive/MyDrive/carton",
    ]
    drive_carton = None
    for c in candidates:
        if c and os.path.isfile(os.path.join(c, ep_name, "storyboard.json")):
            drive_carton = c
            break

    if drive_carton is None:
        checked = [c for c in candidates if c]
        raise FileNotFoundError(
            f"Could not find {ep_name}/storyboard.json in any carton directory: {checked}"
        )

    print(f"[READY] Working carton directory: {drive_carton}")
    ep_dir = os.path.join(drive_carton, ep_name)
    return {
        "EP_DIR": ep_dir,
        "AUDIO_DIR": ep_dir,
        "FOLEY_DIR": os.path.join(drive_carton, "Share_SFX_Cartoon", "vocal_foley"),
        "ASSETS_DIR": drive_carton,
        "OUT_DIR": ep_dir,
    }


# ---- Per-worker Asset Cache ----
_ASSETS_DIR = ""
_EP_DIR = ""
_BG_CACHE = {}
_SHIP_CUTOUT = None


def init_worker(assets_dir, ep_dir):
    global _ASSETS_DIR, _EP_DIR
    _ASSETS_DIR = assets_dir
    _EP_DIR = ep_dir


def find_asset(filename):
    for sub in ["", os.path.basename(_EP_DIR), "Ep01_Bach_Dang_938", "demo_03_bach_dang_studio", "demo_02_bach_dang_bo_doi"]:
        p = os.path.join(_ASSETS_DIR, sub, filename) if sub else os.path.join(_ASSETS_DIR, filename)
        if os.path.exists(p):
            return p
    p2 = os.path.join(_EP_DIR, filename)
    if os.path.exists(p2):
        return p2
    raise FileNotFoundError(f"Asset not found: {filename}")


def get_bg(filename, crop_margin=0.03):
    if filename not in _BG_CACHE:
        im = Image.open(find_asset(filename)).convert("RGB")
        iw, ih = im.size
        mx, my = int(iw * crop_margin), int(ih * crop_margin)
        im = im.crop((mx, my, iw - mx, ih - my)).resize((W, H), Image.LANCZOS)
        _BG_CACHE[filename] = im
    return _BG_CACHE[filename].copy()


def get_ship_cutout():
    global _SHIP_CUTOUT
    if _SHIP_CUTOUT is None:
        im = Image.open(find_asset("ship_warship_2d.png")).convert("RGBA")
        arr = np.array(im)
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        arr[(r > 238) & (g > 238) & (b > 238), 3] = 0
        ys, xs = np.where(arr[:, :, 3] > 20)
        if len(xs) > 0:
            arr = arr[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
        _SHIP_CUTOUT = Image.fromarray(arr, "RGBA")
    return _SHIP_CUTOUT


# ---- Audio & Procedural SFX ----
def load_wav(path, norm_peak=0.86):
    with wave.open(path, "rb") as wf:
        sr = wf.getframerate()
        n = wf.getnframes()
        ch = wf.getchannels() if hasattr(wf, "getchannels") else wf.getnchannels()
        data = np.frombuffer(wf.readframes(n), dtype=np.int16).astype(np.float32) / 32768.0
        if ch > 1:
            data = data.reshape(-1, ch).mean(axis=1)
        if sr != SR:
            x_old = np.linspace(0, 1, len(data))
            x_new = np.linspace(0, 1, int(len(data) * SR / sr))
            data = np.interp(x_new, x_old, data).astype(np.float32)
    return data * (norm_peak / (np.max(np.abs(data)) + 1e-6))


def compute_envelope(audio, fps=FPS):
    spf = int(SR / fps)
    nf = max(1, int(math.ceil(len(audio) / spf)))
    env = np.zeros(nf, dtype=np.float32)
    for i in range(nf):
        seg = audio[i * spf : (i + 1) * spf]
        if len(seg) > 0:
            env[i] = float(np.sqrt(np.mean(seg ** 2)))
    if len(env) > 2:
        env = np.convolve(env, [0.25, 0.5, 0.25], mode="same")
    mx = np.percentile(env, 95) + 1e-6
    return np.clip(env / mx, 0.0, 1.0)


def sfx_whoosh(dur=0.22, vol=0.20):
    n = int(SR * dur)
    t = np.linspace(0, dur, n, endpoint=False)
    noise = np.convolve(np.random.randn(n).astype(np.float32), np.ones(12) / 12, mode="same")
    return (noise * (np.sin(np.pi * t / dur) ** 1.5) * vol).astype(np.float32)


def sfx_slam(dur=0.38, vol=0.55):
    n = int(SR * dur)
    t = np.linspace(0, dur, n, endpoint=False)
    phase = 2 * np.pi * np.cumsum(150 * np.exp(-t * 14) + 42) / SR
    return ((np.sin(phase) * np.exp(-t * 9) + np.random.randn(n) * np.exp(-t * 35) * 0.45) * vol).astype(np.float32)


def sfx_bleep(dur=0.26, freq=1000, vol=0.24):
    n = int(SR * dur)
    t = np.linspace(0, dur, n, endpoint=False)
    env = np.ones(n)
    fade = int(SR * 0.015)
    env[:fade] = np.linspace(0, 1, fade)
    env[-fade:] = np.linspace(1, 0, fade)
    return (np.sin(2 * np.pi * freq * t) * env * vol).astype(np.float32)


def sfx_splash(dur=0.55, vol=0.28):
    n = int(SR * dur)
    t = np.linspace(0, dur, n, endpoint=False)
    noise = np.convolve(np.random.randn(n).astype(np.float32), np.ones(6) / 6, mode="same")
    return (noise * np.exp(-t * 4.5) * (1 - np.exp(-t * 40)) * vol).astype(np.float32)


def sfx_battle_clash(dur=0.8, vol=0.25):
    n = int(SR * dur)
    t = np.linspace(0, dur, n, endpoint=False)
    sig = np.zeros(n, dtype=np.float32)
    for k in range(4):
        i0 = int(k * 0.18 * SR)
        tt = t[i0:] - k * 0.18
        sig[i0:] += np.sin(2 * np.pi * (1400 + k * 230) * tt) * np.exp(-tt * 18) * 0.5
        sig[i0:] += np.random.randn(len(tt)) * np.exp(-tt * 22) * 0.4
    return (sig * vol).astype(np.float32)


def sfx_fanfare(dur=1.4, vol=0.26):
    n = int(SR * dur)
    t = np.linspace(0, dur, n, endpoint=False)
    sig = np.zeros(n, dtype=np.float32)
    for start, f in [(0.0, 523.25), (0.14, 659.25), (0.28, 783.99), (0.42, 1046.5)]:
        i0 = int(start * SR)
        tt = t[i0:] - start
        env = np.exp(-tt * 2.4) * (1 - np.exp(-tt * 60))
        sig[i0:] += (np.sin(2 * np.pi * f * tt) + 0.35 * np.sin(4 * np.pi * f * tt)) * env
    return (sig * vol).astype(np.float32)


def make_quirky_bgm(total_dur, mute_ranges, n_samples=None):
    n = int(n_samples) if n_samples is not None else int(math.ceil(total_dur * SR))
    bgm = np.zeros(n, dtype=np.float32)
    beat = 60.0 / 118.0
    pattern = [
        (0.0, 261.63, 0.25), (0.5, 329.63, 0.20), (1.0, 392.00, 0.25), (1.5, 329.63, 0.18),
        (2.0, 220.00, 0.25), (2.5, 261.63, 0.20), (3.0, 329.63, 0.25), (3.5, 293.66, 0.18),
        (4.0, 174.61, 0.25), (4.5, 220.00, 0.20), (5.0, 261.63, 0.25), (5.5, 220.00, 0.18),
        (6.0, 196.00, 0.25), (6.5, 246.94, 0.20), (7.0, 293.66, 0.25), (7.5, 392.00, 0.20),
    ]
    bar_dur = 8.0 * beat
    t_bar = 0.0
    while t_bar < total_dur:
        for b_off, freq, amp in pattern:
            ts = t_bar + b_off * beat
            if ts >= total_dur:
                break
            i0 = int(ts * SR)
            nl = min(int(0.24 * SR), n - i0)
            if nl <= 0:
                break
            tt = np.arange(nl) / SR
            bgm[i0 : i0 + nl] += (
                (np.sin(2 * np.pi * freq * tt) + 0.25 * np.sin(4 * np.pi * freq * tt))
                * np.exp(-tt * 14.0)
                * (1 - np.exp(-tt * 200))
                * amp
            )
        t_bar += bar_dur
    bgm *= 0.08
    for m0, m1 in mute_ranges:
        bgm[max(0, int(m0 * SR)) : min(n, int(m1 * SR))] *= 0.04
    return bgm


def mix_sfx(track, sfx, t_sec):
    i0 = int(t_sec * SR)
    if i0 < 0 or i0 >= len(track):
        return
    i1 = min(len(track), i0 + len(sfx))
    track[i0:i1] += sfx[: i1 - i0]


# ---- Fast Drawing Primitives (Direct 720p RGB + Alpha-Paste Overlay) ----
def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4))


def ease_out_back(x):
    x = max(0.0, min(1.0, x))
    return 1 + 2.70158 * ((x - 1) ** 3) + 1.70158 * ((x - 1) ** 2)


def ease_out_cubic(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def draw_rounded_rect(ctx, x, y, w, h, r):
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    ctx.close_path()


def new_cairo():
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    return surf, cairo.Context(surf)


def overlay_cairo_on_rgb(rgb_img, surface):
    """Fast composite of Cairo ARGB32 overlay onto RGB PIL image."""
    arr = np.frombuffer(surface.get_data(), dtype=np.uint8).reshape((H, W, 4))
    rgba = Image.fromarray(arr[:, :, [2, 1, 0, 3]], "RGBA")
    rgb_img.paste(rgba, (0, 0), rgba)


def cairo_to_rgb(surface):
    arr = np.frombuffer(surface.get_data(), dtype=np.uint8).reshape((H, W, 4))
    return Image.fromarray(arr[:, :, [2, 1, 0]].copy(), "RGB")


def draw_character(ctx, cx, cy, scale=1.0, role="hoangthao", mood="smug", talk=0.0, facing=1, t=0.0, dead=False):
    ctx.save()
    bounce = -abs(math.sin(t * 14)) * 7 * min(1.0, talk * 1.5) if not dead else 0
    ctx.translate(cx, cy + bounce)
    ctx.scale(scale * facing, scale)
    pal = {
        "hoangthao": ("#C0392B", "#F1C40F", "#FAD7A0", "prince"),
        "linh": ("#5D6D7E", "#D5D8DC", "#F5CBA7", "cone_soldier"),
        "kieu": ("#6C3483", "#BB8FCE", "#FDEBD0", "official"),
        "ngoquyen": ("#B03A2E", "#F4D03F", "#F5CBA7", "general_vn"),
        "duong": ("#1F618D", "#F4D03F", "#F5CBA7", "general_vn"),
        "danlang": ("#7D6608", "#F9E79F", "#F5CBA7", "nonla"),
    }
    bc, tc, sc, hat_style = pal.get(role, pal["hoangthao"])
    body_col, trim_col, skin_col = hex_rgb(bc), hex_rgb(tc), hex_rgb(sc)

    if not dead:
        ctx.set_source_rgba(0, 0, 0, 0.24)
        ctx.save()
        ctx.translate(0, 118)
        ctx.scale(1.0, 0.25)
        ctx.arc(0, 0, 56, 0, 2 * math.pi)
        ctx.fill()
        ctx.restore()

    ctx.set_line_width(6.0)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    draw_rounded_rect(ctx, -46, 18, 92, 98, 28)
    ctx.set_source_rgb(*body_col)
    ctx.fill_preserve()
    ctx.set_source_rgb(0.08, 0.08, 0.1)
    ctx.stroke()
    ctx.set_source_rgb(*trim_col)
    ctx.rectangle(-12, 22, 24, 90)
    ctx.fill()
    ctx.set_source_rgb(0.08, 0.08, 0.1)
    ctx.set_line_width(3.5)
    ctx.rectangle(-12, 22, 24, 90)
    ctx.stroke()
    ctx.set_source_rgb(*trim_col)
    ctx.rectangle(-44, 72, 88, 14)
    ctx.fill_preserve()
    ctx.set_source_rgb(0.08, 0.08, 0.1)
    ctx.stroke()

    ctx.set_line_width(9)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_source_rgb(0.08, 0.08, 0.1)
    if mood == "pointing":
        ctx.move_to(38, 46)
        ctx.line_to(95, 22 + math.sin(t * 10) * 5)
        ctx.stroke()
        ctx.move_to(-38, 46)
        ctx.line_to(-65, 80)
        ctx.stroke()
    elif mood == "panic":
        w = math.sin(t * 28) * 14
        ctx.move_to(38, 46)
        ctx.line_to(82, -15 + w)
        ctx.stroke()
        ctx.move_to(-38, 46)
        ctx.line_to(-82, -15 - w)
        ctx.stroke()
    elif mood == "thumbsup":
        ctx.move_to(38, 48)
        ctx.line_to(82, 20)
        ctx.stroke()
        ctx.set_source_rgb(*skin_col)
        ctx.arc(86, 16, 11, 0, 2 * math.pi)
        ctx.fill_preserve()
        ctx.set_line_width(4)
        ctx.set_source_rgb(0.08, 0.08, 0.1)
        ctx.stroke()
        ctx.move_to(86, 6)
        ctx.line_to(86, -8)
        ctx.set_line_width(7)
        ctx.stroke()
    else:
        ctx.move_to(38, 46)
        ctx.line_to(62, 86)
        ctx.stroke()
        ctx.move_to(-38, 46)
        ctx.line_to(-62, 86)
        ctx.stroke()

    ctx.set_line_width(6.0)
    ctx.arc(0, -28, 48, 0, 2 * math.pi)
    ctx.set_source_rgb(*skin_col)
    ctx.fill_preserve()
    ctx.set_source_rgb(0.08, 0.08, 0.1)
    ctx.stroke()
    ctx.set_source_rgba(0.95, 0.45, 0.45, 0.35)
    ctx.arc(-26, -16, 7, 0, 2 * math.pi)
    ctx.arc(26, -16, 7, 0, 2 * math.pi)
    ctx.fill()

    blink = (int(t * 10) % 37 == 0) and not dead and mood != "panic"
    ctx.set_source_rgb(0.08, 0.08, 0.1)
    if dead:
        ctx.set_line_width(4.5)
        for ex in [-17, 17]:
            ctx.move_to(ex - 7, -39)
            ctx.line_to(ex + 7, -25)
            ctx.move_to(ex + 7, -39)
            ctx.line_to(ex - 7, -25)
            ctx.stroke()
    elif mood == "panic":
        for ex in [-17, 17]:
            ctx.set_source_rgb(1, 1, 1)
            ctx.arc(ex, -32, 13, 0, 2 * math.pi)
            ctx.fill_preserve()
            ctx.set_line_width(3.5)
            ctx.set_source_rgb(0.08, 0.08, 0.1)
            ctx.stroke()
            ctx.arc(ex + math.sin(t * 30) * 1.5, -32, 3.2, 0, 2 * math.pi)
            ctx.fill()
        ctx.set_source_rgb(0.35, 0.78, 0.98)
        ctx.arc(36, -50 + (t * 60) % 30, 6, 0, 2 * math.pi)
        ctx.fill()
    elif blink:
        ctx.set_line_width(4)
        for ex in [-17, 17]:
            ctx.move_to(ex - 7, -32)
            ctx.line_to(ex + 7, -32)
            ctx.stroke()
    else:
        for ex in [-17, 17]:
            ctx.arc(ex, -32, 6, 0, 2 * math.pi)
            ctx.fill()
            ctx.set_source_rgb(1, 1, 1)
            ctx.arc(ex + 2, -34, 2, 0, 2 * math.pi)
            ctx.fill()
            ctx.set_source_rgb(0.08, 0.08, 0.1)

    ctx.set_line_width(4.5)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_source_rgb(0.08, 0.08, 0.1)
    if mood in ("smug", "pointing"):
        ctx.move_to(-28, -46)
        ctx.line_to(-8, -42)
        ctx.stroke()
        ctx.move_to(8, -42)
        ctx.line_to(28, -48)
        ctx.stroke()
    elif mood == "panic":
        ctx.move_to(-28, -48)
        ctx.line_to(-8, -54)
        ctx.stroke()
        ctx.move_to(8, -54)
        ctx.line_to(28, -48)
        ctx.stroke()
    elif mood == "shout":
        ctx.move_to(-28, -50)
        ctx.line_to(-7, -42)
        ctx.stroke()
        ctx.move_to(7, -42)
        ctx.line_to(28, -50)
        ctx.stroke()

    if role in ("ngoquyen", "duong"):
        ctx.set_source_rgb(0.12, 0.12, 0.15)
        ctx.set_line_width(4.5)
        ctx.move_to(-18, -14)
        ctx.curve_to(-6, -20, 6, -20, 18, -14)
        ctx.stroke()
        ctx.move_to(-8, 12)
        ctx.line_to(0, 26)
        ctx.line_to(8, 12)
        ctx.close_path()
        ctx.fill()
    elif role == "kieu":
        ctx.set_source_rgb(0.15, 0.15, 0.18)
        ctx.set_line_width(3.5)
        ctx.move_to(-22, -12)
        ctx.line_to(-4, -15)
        ctx.move_to(4, -15)
        ctx.line_to(22, -12)
        ctx.stroke()

    open_h = 4 + talk * 19
    if dead:
        ctx.set_line_width(4)
        ctx.set_source_rgb(0.08, 0.08, 0.1)
        ctx.move_to(-14, -4)
        ctx.line_to(14, -4)
        ctx.stroke()
        ctx.set_source_rgb(0.92, 0.42, 0.48)
        ctx.arc(6, 2, 7, 0, math.pi)
        ctx.fill_preserve()
        ctx.set_source_rgb(0.08, 0.08, 0.1)
        ctx.set_line_width(3)
        ctx.stroke()
    elif talk > 0.12 or mood in ("panic", "shout"):
        mh = max(12, open_h) if mood in ("panic", "shout") else open_h
        ctx.save()
        ctx.translate(0, -6)
        ctx.scale(1.0, mh / 14.0)
        ctx.arc(0, 0, 14, 0, 2 * math.pi)
        ctx.set_source_rgb(0.55, 0.12, 0.15)
        ctx.fill_preserve()
        ctx.set_line_width(3.5)
        ctx.set_source_rgb(0.08, 0.08, 0.1)
        ctx.stroke()
        ctx.restore()
    else:
        ctx.set_line_width(4)
        ctx.set_source_rgb(0.08, 0.08, 0.1)
        ctx.arc(0, -10, 12, 0.15 * math.pi, 0.85 * math.pi)
        ctx.stroke()

    ctx.set_line_width(4.5)
    if hat_style == "prince":
        ctx.set_source_rgb(*hex_rgb("#F1C40F"))
        ctx.move_to(-42, -62)
        ctx.line_to(-32, -96)
        ctx.line_to(-12, -78)
        ctx.line_to(0, -104)
        ctx.line_to(12, -78)
        ctx.line_to(32, -96)
        ctx.line_to(42, -62)
        ctx.close_path()
        ctx.fill_preserve()
        ctx.set_source_rgb(0.08, 0.08, 0.1)
        ctx.stroke()
        ctx.set_source_rgb(*hex_rgb("#E74C3C"))
        ctx.arc(0, -76, 7, 0, 2 * math.pi)
        ctx.fill_preserve()
        ctx.stroke()
    elif hat_style == "cone_soldier":
        ctx.set_source_rgb(*hex_rgb("#5D6D7E"))
        ctx.move_to(-52, -58)
        ctx.line_to(0, -96)
        ctx.line_to(52, -58)
        ctx.close_path()
        ctx.fill_preserve()
        ctx.set_source_rgb(0.08, 0.08, 0.1)
        ctx.stroke()
    elif hat_style == "nonla":
        ctx.set_source_rgb(*hex_rgb("#F9E79F"))
        ctx.move_to(-60, -56)
        ctx.line_to(0, -100)
        ctx.line_to(60, -56)
        ctx.close_path()
        ctx.fill_preserve()
        ctx.set_source_rgb(0.08, 0.08, 0.1)
        ctx.stroke()
    elif hat_style == "official":
        ctx.set_source_rgb(0.15, 0.15, 0.2)
        draw_rounded_rect(ctx, -36, -86, 72, 28, 8)
        ctx.fill_preserve()
        ctx.stroke()
        ctx.rectangle(-66, -74, 30, 10)
        ctx.fill()
        ctx.rectangle(36, -74, 30, 10)
        ctx.fill()
    elif hat_style == "general_vn":
        ctx.set_source_rgb(*hex_rgb("#D4AC0D"))
        ctx.arc(0, -56, 46, math.pi, 2 * math.pi)
        ctx.close_path()
        ctx.fill_preserve()
        ctx.set_source_rgb(0.08, 0.08, 0.1)
        ctx.stroke()
        ctx.set_source_rgb(*hex_rgb("#E74C3C"))
        ctx.arc(0, -106, 10, 0, 2 * math.pi)
        ctx.fill_preserve()
        ctx.stroke()
    ctx.restore()


def draw_cartoon_melee_dust(ctx, cx, cy, t, scale=1.0):
    ctx.save()
    ctx.translate(cx, cy)
    ctx.scale(scale, scale)
    for i in range(8):
        ang = i * (2 * math.pi / 8) + t * 5.5
        ctx.set_source_rgba(0.95, 0.93, 0.88, 0.92)
        ctx.arc(
            math.cos(ang) * (48 + math.sin(t * 14 + i) * 12),
            math.sin(ang) * (34 + math.cos(t * 12 + i) * 10),
            46 + math.sin(t * 10 + i * 2) * 8,
            0,
            2 * math.pi,
        )
        ctx.fill()
    ctx.set_source_rgba(0.98, 0.96, 0.92, 0.96)
    ctx.arc(0, 0, 66, 0, 2 * math.pi)
    ctx.fill()
    ctx.set_line_width(5)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    for k in range(5):
        a = k * 1.25 + t * 8.0
        ctx.set_source_rgb(*hex_rgb("#E63946" if k % 2 == 0 else "#FFB703"))
        ctx.move_to(math.cos(a) * 68, math.sin(a) * 68)
        ctx.line_to(math.cos(a) * (105 + (k % 2) * 18), math.sin(a) * (105 + (k % 2) * 18))
        ctx.stroke()
    ctx.set_source_rgb(*hex_rgb("#FFD166"))
    for k in range(3):
        a = -t * 4.0 + k * 2.1
        ctx.arc(math.cos(a) * 95, math.sin(a) * 70, 9, 0, 2 * math.pi)
        ctx.fill()
    ctx.restore()


def draw_raging_fire_and_arrows(ctx, t, intensity=1.0):
    ctx.save()
    for idx, fx in enumerate([90, 210, 340, 520, 740, 930, 1090, 1200]):
        fl = math.sin(t * 18 + idx * 1.7) * 18
        fh = (120 + (idx % 3) * 35 + fl) * intensity
        fw = 68 + (idx % 2) * 16
        by = 735
        ctx.set_source_rgba(0.92, 0.24, 0.08, 0.85)
        ctx.move_to(fx - fw, by)
        ctx.curve_to(fx - fw * 0.6, by - fh * 0.55, fx + fl * 0.4, by - fh * 0.85, fx + fl * 0.3, by - fh)
        ctx.curve_to(fx + fw * 0.3, by - fh * 0.75, fx + fw * 0.7, by - fh * 0.4, fx + fw, by)
        ctx.close_path()
        ctx.fill()
        ctx.set_source_rgba(1.0, 0.78, 0.12, 0.92)
        fh2 = fh * 0.62
        fw2 = fw * 0.52
        ctx.move_to(fx - fw2, by)
        ctx.curve_to(fx - fw2 * 0.5, by - fh2 * 0.5, fx + fl * 0.2, by - fh2 * 0.9, fx, by - fh2)
        ctx.curve_to(fx + fw2 * 0.4, by - fh2 * 0.6, fx + fw2 * 0.6, by - fh2 * 0.3, fx + fw2, by)
        ctx.close_path()
        ctx.fill()
    for i in range(16):
        ctx.set_source_rgba(1.0, 0.82, 0.25, 0.75)
        ctx.arc((i * 73 + math.sin(t * 3 + i) * 35) % 1280, 720 - ((t * 140 + i * 55) % 520), 3.5 + (i % 3), 0, 2 * math.pi)
        ctx.fill()
    ctx.set_line_width(4.0)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    for i in range(10):
        pr = (t * 1.9 + i * 0.19) % 1.0
        fl = i % 2 == 0
        ax = (-60 + pr * 860) if fl else (1340 - pr * 860)
        ay = 140 + (i % 5) * 65 + pr * 280
        ctx.set_source_rgba(0.15, 0.12, 0.1, 0.9)
        ctx.move_to(ax - (38 if fl else -38), ay - 16)
        ctx.line_to(ax, ay)
        ctx.stroke()
        ctx.set_source_rgba(1.0, 0.92, 0.65, 0.95)
        ctx.arc(ax, ay, 3.5, 0, 2 * math.pi)
        ctx.fill()
    ctx.restore()


_SHIP_SIZES = {}


def paste_ship(rgb_img, cx, cy, width=220):
    w_px = int(width)
    if w_px not in _SHIP_SIZES:
        cut = get_ship_cutout()
        nh = max(10, int(cut.height * (w_px / cut.width)))
        _SHIP_SIZES[w_px] = cut.resize((w_px, nh), Image.LANCZOS)
    sh = _SHIP_SIZES[w_px]
    rgb_img.paste(sh, (int(cx - sh.width / 2), int(cy - sh.height / 2)), sh)


def draw_speech_bubble(rgb_img, cx, cy, text, tail_dir="bottom", bg=(255, 255, 255), text_col=(20, 20, 25), font_size=28, scale=1.0):
    if scale <= 0.05:
        return
    draw = ImageDraw.Draw(rgb_img)
    font = get_font(font_size * scale)
    lines = text.split("\n")
    bboxes = [draw.textbbox((0, 0), ln, font=font) for ln in lines]
    tw = max(b[2] - b[0] for b in bboxes)
    lh = max(b[3] - b[1] for b in bboxes) + 8
    th = lh * len(lines)
    px, py = int(24 * scale), int(15 * scale)
    x0, y0 = int(cx - (tw + 2 * px) / 2), int(cy - (th + 2 * py) / 2)
    x1, y1 = x0 + tw + 2 * px, y0 + th + 2 * py
    t_sz = int(24 * scale)
    if tail_dir == "bottom":
        tri = [(cx - 14, y1 - 4), (cx + 14, y1 - 4), (cx, y1 + t_sz)]
    elif tail_dir == "left":
        tri = [(x0 + 4, cy - 12), (x0 + 4, cy + 12), (x0 - t_sz, cy + 6)]
    else:
        tri = [(x1 - 4, cy - 12), (x1 - 4, cy + 12), (x1 + t_sz, cy + 6)]
    draw.polygon(tri, fill=bg, outline=(20, 20, 25))
    draw.rounded_rectangle([x0, y0, x1, y1], radius=int(18 * scale), fill=bg, outline=(20, 20, 25), width=max(2, int(4 * scale)))
    if tail_dir == "bottom":
        draw.line([(cx - 11, y1), (cx + 11, y1)], fill=bg, width=max(2, int(5 * scale)))
    for idx, ln in enumerate(lines):
        b = draw.textbbox((0, 0), ln, font=font)
        draw.text((cx - (b[2] - b[0]) / 2, y0 + py + idx * lh - 2), ln, font=font, fill=text_col)


_STAMP_CACHE = {}


def draw_stamp(rgb_img, cx, cy, text, color=(215, 32, 39), angle=-12, scale=1.0, font_size=64):
    if scale <= 0.05:
        return
    key = (text, color, angle, font_size)
    if key not in _STAMP_CACHE:
        font = get_font(font_size)
        b = ImageDraw.Draw(Image.new("RGBA", (10, 10))).textbbox((0, 0), text, font=font)
        tw, th = b[2] - b[0], b[3] - b[1]
        cw, ch = tw + 104, th + 80
        layer = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        d.rounded_rectangle(
            [(cw - tw) // 2 - 32, (ch - th) // 2 - 20, (cw + tw) // 2 + 32, (ch + th) // 2 + 20],
            radius=18,
            fill=(255, 255, 255, 238),
            outline=color + (255,),
            width=10,
        )
        d.text(((cw - tw) // 2, (ch - th) // 2 - 6), text, font=font, fill=color + (255,))
        _STAMP_CACHE[key] = layer.rotate(angle, resample=Image.BICUBIC, expand=True)
    rot = _STAMP_CACHE[key]
    if abs(scale - 1.0) > 0.04:
        nw, nh = max(4, int(rot.width * scale)), max(4, int(rot.height * scale))
        rot = rot.resize((nw, nh), Image.BILINEAR)
    rgb_img.paste(rot, (int(cx - rot.width / 2), int(cy - rot.height / 2)), rot)


def draw_label_pill(rgb_img, cx, cy, text, bg=(255, 248, 220), text_col=(30, 25, 20), font_size=24):
    draw = ImageDraw.Draw(rgb_img)
    font = get_font(font_size)
    b = draw.textbbox((0, 0), text, font=font)
    tw, th = b[2] - b[0], b[3] - b[1]
    x0, y0, x1, y1 = int(cx - tw / 2 - 18), int(cy - th / 2 - 9), int(cx + tw / 2 + 18), int(cy + th / 2 + 11)
    draw.rounded_rectangle([x0, y0, x1, y1], radius=12, fill=bg, outline=(25, 25, 30), width=3)
    draw.text((cx - tw / 2, cy - th / 2 - 2), text, font=font, fill=text_col)


# ---- 12 Fast Scene Renderers (Zero per-frame BG resize!) ----
def render_s01(t, dur, env):
    img = get_bg("bg_harbor_rally.png")
    surf, ctx = new_cairo()
    draw_character(ctx, 975, 535, scale=1.35, role="hoangthao", mood="pointing" if t < 11.2 else "smug", talk=env if t < 11.2 else 0.0, facing=-1, t=t)
    overlay_cairo_on_rgb(img, surf)
    draw_label_pill(img, 235, 52, "NĂM 938 — BIỂN ĐÔNG", bg=(255, 243, 176))
    if 1.0 < t < 11.2:
        draw_speech_bubble(img, 875, 245, "CHÈO LẸ LÊN!\nLÀM GỌN TRƯỚC TRƯA\nCÒN ĐI NHẬU NHÁ!", scale=ease_out_back((t - 1.0) / 0.25), font_size=26)
    elif t >= 12.0:
        draw_stamp(img, 640, 260, "GÁY SỚM!", color=(215, 32, 39), angle=-10, scale=ease_out_back((t - 12.0) / 0.25))
    return img


def render_s02(t, dur, env):
    surf, ctx = new_cairo()
    ctx.set_source_rgb(*hex_rgb("#FFF8E7"))
    ctx.rectangle(0, 0, 1280, 720)
    ctx.fill()
    ctx.set_source_rgb(*hex_rgb("#457B9D"))
    draw_rounded_rect(ctx, 130, 130, 1020, 20, 10)
    ctx.fill()
    for tx, col in [(240, "#2A9D8F"), (640, "#E76F51"), (1020, "#E63946")]:
        ctx.set_source_rgb(*hex_rgb(col))
        ctx.arc(tx, 140, 22, 0, 2 * math.pi)
        ctx.fill()
    draw_character(ctx, 240, 440, scale=1.1, role="duong", mood="chill", talk=0.0, facing=1, t=t, dead=t > 14.5)
    draw_character(ctx, 640, 440, scale=1.15, role="kieu", mood="smug", talk=0.0, facing=-1, t=t)
    if t >= 20.0:
        draw_character(ctx, 1020, 450, scale=1.1, role="danlang", mood="panic", talk=env, facing=-1, t=t)
    img = cairo_to_rgb(surf)
    draw_label_pill(img, 240, 82, "931: DƯƠNG ĐÌNH NGHỆ", bg=(202, 240, 248), font_size=22)
    draw_label_pill(img, 640, 82, "937: KIỀU CÔNG TIỄN", bg=(245, 238, 255), font_size=22)
    draw_label_pill(img, 1020, 82, "PHẢN BỘI!", bg=(255, 205, 210), font_size=22)
    if 14.5 <= t < 20.0:
        draw_stamp(img, 440, 320, "ĐÂM LÉN!", color=(215, 32, 39), angle=-14, scale=ease_out_back((t - 14.5) / 0.25))
    if t >= 20.5:
        draw_speech_bubble(img, 960, 240, "ỦA? CÁI GÌ DẬY\nCHA NỘI?!", scale=ease_out_back((t - 20.5) / 0.25), bg=(255, 253, 231), font_size=26)
    return img


def render_s03(t, dur, env):
    if t < 28.0:
        img = get_bg("bg_kieu_betrayal.png")
        draw_label_pill(img, 320, 52, "TRIỀU ĐÌNH NAM HÁN — QUẢNG CHÂU", bg=(255, 243, 176))
        if 10.5 < t < 24.5:
            draw_speech_bubble(img, 370, 210, "ỐI LÀNG NƯỚC ƠI!\nCỨU EM VỚI ĐẠI VƯƠNG!", scale=ease_out_back((t - 10.5) / 0.25), bg=(245, 238, 255), font_size=24)
        elif t >= 24.5:
            draw_speech_bubble(img, 880, 170, "Á À... HÓA RA LÀ MÀY!\nHOẰNG THÁO ĐÂU, HÚP KÈO!", scale=ease_out_back((t - 24.5) / 0.25), bg=(255, 243, 176), font_size=24)
        return img
    else:
        dt = t - 28.0
        img = get_bg("map_vietnam_938.png")
        surf, ctx = new_cairo()
        pts = [(1155, 260), (1035, 355), (905, 395), (790, 355)]
        prog = ease_out_cubic(min(1.0, dt / 10.0))
        last_pt = pts[0]
        if prog > 0.02:
            ctx.set_line_width(14)
            ctx.set_line_cap(cairo.LINE_CAP_ROUND)
            ctx.set_source_rgba(0.86, 0.16, 0.18, 0.92)
            ctx.set_dash([24, 16])
            ctx.move_to(*pts[0])
            cp = prog * (len(pts) - 1)
            for i in range(len(pts) - 1):
                if cp >= i + 1:
                    ctx.line_to(*pts[i + 1])
                    last_pt = pts[i + 1]
                elif cp > i:
                    f = cp - i
                    last_pt = (pts[i][0] + (pts[i + 1][0] - pts[i][0]) * f, pts[i][1] + (pts[i + 1][1] - pts[i][1]) * f)
                    ctx.line_to(*last_pt)
                    break
            ctx.stroke()
        overlay_cairo_on_rgb(img, surf)
        paste_ship(img, last_pt[0], last_pt[1] - 26, width=165)
        draw_label_pill(img, 985, 195, "NAM HÁN (2 VẠN QUÂN)", bg=(255, 205, 210), text_col=(150, 20, 20))
        draw_label_pill(img, 335, 125, "THÀNH ĐẠI LA", bg=(255, 248, 220))
        draw_stamp(img, 640, 340, "CÕNG RẮN CẮN GÀ NHÀ!", color=(215, 32, 39), angle=-8, scale=ease_out_back(dt / 0.3), font_size=56)
        return img


def render_s04(t, dur, env):
    img = get_bg("bg_dai_la_gate.png")
    surf, ctx = new_cairo()
    if t < 19.5:
        draw_character(ctx, 410, 520, scale=1.25, role="ngoquyen", mood="shout", talk=env, facing=1, t=t)
        draw_character(ctx, 840, 540, scale=1.15, role="kieu", mood="panic", talk=0.0, facing=-1, t=t)
    elif t < 24.5:
        draw_cartoon_melee_dust(ctx, 640, 480, t, scale=1.9)
    else:
        draw_character(ctx, 410, 520, scale=1.25, role="ngoquyen", mood="thumbsup", talk=0.0, facing=1, t=t)
        draw_character(ctx, 840, 560, scale=1.15, role="kieu", mood="smug", dead=True, t=t)
    overlay_cairo_on_rgb(img, surf)
    draw_label_pill(img, 280, 52, "ÁI CHÂU → THÀNH ĐẠI LA", bg=(255, 243, 176))
    if 19.5 <= t < 24.5:
        draw_stamp(img, 640, 260, "BỐP! CHÁT! XOẢNG!", color=(230, 80, 20), angle=-8, font_size=60)
    elif t >= 24.5:
        draw_stamp(img, 840, 320, "GÕ BAY MÀU!", color=(215, 32, 39), angle=10, scale=ease_out_back((t - 24.5) / 0.25))
    return img


def render_s05(t, dur, env):
    if t < 10.5:
        img = get_bg("map_vietnam_938.png")
        paste_ship(img, 825, 340 + math.sin(t * 4) * 5, width=190)
        draw_label_pill(img, 815, 455, "CỬA SÔNG BẠCH ĐẰNG", bg=(202, 240, 248))
        return img
    else:
        dt = t - 10.5
        surf, ctx = new_cairo()
        ctx.set_source_rgb(*hex_rgb("#FF595E"))
        ctx.rectangle(0, 0, 1280, 720)
        ctx.fill()
        ctx.save()
        ctx.translate(640, 360)
        ctx.set_source_rgba(1.0, 0.88, 0.42, 0.45)
        for i in range(18):
            a = i * (2 * math.pi / 18) + dt * 0.45
            ctx.move_to(math.cos(a) * 180, math.sin(a) * 180)
            ctx.line_to(math.cos(a - 0.06) * 850, math.sin(a - 0.06) * 850)
            ctx.line_to(math.cos(a + 0.06) * 850, math.sin(a + 0.06) * 850)
            ctx.close_path()
            ctx.fill()
        ctx.restore()
        draw_character(ctx, 640 + math.sin(dt * 65) * 8, 455, scale=2.2, role="hoangthao", mood="panic", talk=env, facing=1, t=t)
        img = cairo_to_rgb(surf)
        if dt < 3.5:
            draw_stamp(img, 640, 165, "[BÍP!]", color=(20, 20, 25), angle=-6, font_size=72)
        else:
            draw_speech_bubble(img, 965, 215, "CÁI QUÁI GÌ THẾ?!\nXÔNG THẲNG VÀO SÔNG!", scale=ease_out_back((dt - 3.5) / 0.25), font_size=26)
        return img


def render_s06(t, dur, env):
    img = get_bg("bg_ngo_quyen_strategy.png")
    draw_label_pill(img, 300, 52, "BÀN CHIẾN THUẬT — LỊCH THỦY TRIỀU 938", bg=(255, 243, 176))
    if 8.0 <= t < 28.0:
        draw_speech_bubble(img, 960, 240, "TÀU NÓ TO RỨA,\nĐÁNH RĂNG ĐƯỢC MÔ?!", scale=ease_out_back((t - 8.0) / 0.25), bg=(245, 245, 245), font_size=25)
    elif t >= 28.0:
        draw_speech_bubble(img, 955, 440, "X Đánh tay bo (Tổn quân)\n✓ Dùng Mưu & Thủy Triều!", scale=ease_out_back((t - 28.0) / 0.25), bg=(255, 253, 231), font_size=26)
    return img


def render_s07(t, dur, env):
    if t < 15.0:
        img = get_bg("bg_stakes_construction.png")
        draw_label_pill(img, 380, 52, "BƯỚC 1: ĐÓNG CỌC GỖ LIM BỊT SẮT", bg=(255, 243, 176))
        return img
    else:
        dt = t - 15.0
        surf, ctx = new_cairo()
        ctx.set_source_rgb(*hex_rgb("#BDE0FE"))
        ctx.rectangle(0, 0, 1280, 720)
        ctx.fill()
        ctx.set_source_rgb(*hex_rgb("#7F5539"))
        ctx.rectangle(0, 540, 1280, 180)
        ctx.fill()
        for sx in [190, 320, 450, 580, 710, 840, 970, 1100]:
            ctx.set_line_width(4.5)
            ctx.set_source_rgb(*hex_rgb("#9C6644"))
            ctx.rectangle(sx - 13, 380, 26, 175)
            ctx.fill_preserve()
            ctx.set_source_rgb(0.1, 0.1, 0.12)
            ctx.stroke()
            ctx.set_source_rgb(*hex_rgb("#E5E8E8"))
            ctx.move_to(sx - 16, 380)
            ctx.line_to(sx, 334)
            ctx.line_to(sx + 16, 380)
            ctx.close_path()
            ctx.fill_preserve()
            ctx.stroke()
        wy = 505 - 215 * ease_out_cubic(min(1.0, dt / 4.0))
        ctx.set_source_rgba(0.14, 0.54, 0.90, 0.66)
        ctx.move_to(0, wy)
        for x in range(0, 1320, 40):
            ctx.line_to(x, wy + math.sin(x * 0.02 + t * 4.5) * 7)
        ctx.line_to(1280, 545)
        ctx.line_to(0, 545)
        ctx.close_path()
        ctx.fill()
        img = cairo_to_rgb(surf)
        draw_label_pill(img, 640, 54, "BƯỚC 2: THỦY TRIỀU DÂNG — PHỦ PHẲNG LÌ BÃI CỌC", bg=(202, 240, 248), font_size=26)
        return img


def render_s08(t, dur, env):
    surf, ctx = new_cairo()
    ctx.set_source_rgb(*hex_rgb("#BDE0FE"))
    ctx.rectangle(0, 0, 1280, 720)
    ctx.fill()
    ctx.set_source_rgb(*hex_rgb("#A3B18A"))
    ctx.arc(240, 520, 260, math.pi, 2 * math.pi)
    ctx.fill()
    ctx.arc(980, 520, 310, math.pi, 2 * math.pi)
    ctx.fill()
    ctx.set_source_rgb(*hex_rgb("#7F5539"))
    ctx.rectangle(0, 540, 1280, 180)
    ctx.fill()
    for sx in [190, 320, 450, 580, 710, 840, 970, 1100]:
        ctx.set_line_width(4.5)
        ctx.set_source_rgb(*hex_rgb("#9C6644"))
        ctx.rectangle(sx - 13, 380, 26, 175)
        ctx.fill_preserve()
        ctx.set_source_rgb(0.1, 0.1, 0.12)
        ctx.stroke()
        ctx.set_source_rgb(*hex_rgb("#E5E8E8"))
        ctx.move_to(sx - 16, 380)
        ctx.line_to(sx, 334)
        ctx.line_to(sx + 16, 380)
        ctx.close_path()
        ctx.fill_preserve()
        ctx.stroke()
    wy = 290 + math.sin(t * 3.0) * 5
    ctx.set_source_rgba(0.14, 0.54, 0.90, 0.66)
    ctx.move_to(0, wy)
    for x in range(0, 1320, 40):
        ctx.line_to(x, wy + math.sin(x * 0.02 + t * 4.5) * 7)
    ctx.line_to(1280, 545)
    ctx.line_to(0, 545)
    ctx.close_path()
    ctx.fill()
    img = cairo_to_rgb(surf)
    decoy_x = max(160, 1080 - (t * 55) % 850)
    paste_ship(img, decoy_x, wy - 35, width=145)
    paste_ship(img, decoy_x + 340, wy - 70, width=320)
    paste_ship(img, decoy_x + 660, wy - 65, width=290)
    draw_label_pill(img, 640, 54, "BƯỚC 3: THẢ THÍNH — NHỬ ĐỊCH LAO ĐẦU VÀO RỌ!", bg=(255, 205, 210), font_size=26)
    draw_speech_bubble(img, decoy_x, wy - 165, "LÊU LÊU!\nĐUỔI BẮT ĐÊ!", bg=(255, 249, 196), font_size=24)
    return img


def render_s09(t, dur, env):
    if t < 8.5:
        surf, ctx = new_cairo()
        ctx.set_source_rgb(*hex_rgb("#FFB703"))
        ctx.rectangle(0, 0, 1280, 720)
        ctx.fill()
        ctx.save()
        ctx.translate(640, 360)
        ctx.set_source_rgba(1, 0.95, 0.7, 0.42)
        for i in range(16):
            a = i * (2 * math.pi / 16) + t * 0.65
            ctx.move_to(0, 0)
            ctx.line_to(math.cos(a) * 900, math.sin(a) * 900)
            ctx.line_to(math.cos(a + 0.14) * 900, math.sin(a + 0.14) * 900)
            ctx.close_path()
            ctx.fill()
        ctx.restore()
        draw_character(ctx, 410, 440, scale=1.65, role="ngoquyen", mood="shout", talk=env, facing=1, t=t)
        img = cairo_to_rgb(surf)
        draw_speech_bubble(
            img,
            890,
            275,
            "NƯỚC RÚT RỒI!\nPHẢN CÔNG TỔNG LỰC!",
            tail_dir="left",
            text_col=(185, 20, 20),
            scale=ease_out_back(t / 0.25),
            font_size=32,
        )
        return img
    else:
        dt = t - 8.5
        img = get_bg("bg_stakes_ambush.png")
        surf, ctx = new_cairo()
        draw_raging_fire_and_arrows(ctx, t, intensity=1.1)
        if 4.0 <= dt <= 14.0:
            draw_cartoon_melee_dust(ctx, 320, 420, t, scale=1.2)
            draw_cartoon_melee_dust(ctx, 960, 430, t + 0.5, scale=1.15)
        overlay_cairo_on_rgb(img, surf)
        draw_stamp(img, 640, 165, "XIÊN NHƯ BÚN CHẢ!", color=(215, 32, 39), angle=-8, scale=ease_out_back(dt / 0.25), font_size=64)
        return img


def render_s10(t, dur, env):
    img = get_bg("bg_coronation_939.png")
    surf, ctx = new_cairo()
    draw_character(ctx, 640, 505, scale=1.45, role="ngoquyen", mood="thumbsup", talk=0.0, facing=1, t=t)
    overlay_cairo_on_rgb(img, surf)
    draw_label_pill(img, 640, 54, "Ý NGHĨA LỊCH SỬ — CHẤM DỨT 1.000 NĂM BẮC THUỘC", bg=(255, 243, 176), font_size=26)
    if t >= 12.0:
        draw_stamp(img, 640, 220, "939: ĐỘC LẬP TỰ CHỦ!", color=(192, 57, 43), angle=-5, scale=ease_out_back((t - 12.0) / 0.25), font_size=58)
    return img


def render_s11(t, dur, env):
    surf, ctx = new_cairo()
    ctx.set_source_rgb(*hex_rgb("#264653"))
    ctx.rectangle(0, 0, 1280, 720)
    ctx.fill()
    draw_rounded_rect(ctx, 60, 50, 1160, 620, 24)
    ctx.set_source_rgb(*hex_rgb("#2A9D8F"))
    ctx.fill_preserve()
    ctx.set_line_width(8)
    ctx.set_source_rgb(*hex_rgb("#E9C46A"))
    ctx.stroke()
    img = cairo_to_rgb(surf)
    draw_label_pill(img, 640, 110, "3 BÀI HỌC CHUẨN SÁCH GIÁO KHOA", bg=(255, 243, 176), font_size=30)
    for at, cy, txt, col in [
        (5.5, 245, "1. LẤY ÍT ĐỊCH NHIỀU BẰNG TRÍ TUỆ & ĐỊA HÌNH", (255, 255, 255)),
        (13.5, 385, "2. DỌN SẠCH NỘI PHẢN TRƯỚC KHI ĐÁNH GIẶC NGOÀI", (255, 249, 196)),
        (20.0, 525, "3. SỨC MẠNH ĐẠI ĐOÀN KẾT QUÂN VÀ DÂN", (202, 240, 248)),
    ]:
        if t >= at:
            draw_label_pill(img, 640, cy, txt, bg=col, font_size=28)
    return img


def render_s12(t, dur, env):
    img = get_bg("bg_tra_da_outro.png")
    draw_label_pill(img, 640, 54, "GÓC TRÀ ĐÁ VỈA HÈ — BÀI HỌC ĐỜI THƯỜNG", bg=(255, 243, 176), font_size=26)
    if t >= 4.0:
        draw_label_pill(img, 360, 165, "1. RA ĐƯỜNG ĐỪNG GÁY SỚM!", bg=(255, 205, 210), font_size=22)
    if t >= 13.0:
        draw_label_pill(img, 920, 165, "2. NÉ XA BỌN BÁN ĐỨNG ANH EM!", bg=(245, 238, 255), font_size=22)
    if t >= 23.0:
        draw_label_pill(img, 640, 245, "3. LÀM GÌ CŨNG PHẢI DÙNG CÁI ĐẦU!", bg=(202, 240, 248), font_size=24)
    if t >= 34.0:
        draw_stamp(img, 640, 565, "ĐĂNG KÝ KÊNH NHÁ!", color=(215, 32, 39), angle=-4, font_size=56)
    return img


RENDERERS = {
    "SCENE_01": render_s01,
    "SCENE_02": render_s02,
    "SCENE_03": render_s03,
    "SCENE_04": render_s04,
    "SCENE_05": render_s05,
    "SCENE_06": render_s06,
    "SCENE_07": render_s07,
    "SCENE_08": render_s08,
    "SCENE_09": render_s09,
    "SCENE_10": render_s10,
    "SCENE_11": render_s11,
    "SCENE_12": render_s12,
}


def render_scene_worker(args):
    sid, sdur, env_list, clip_path = args
    t0 = time.time()
    nf = int(round(sdur * FPS))
    fn = RENDERERS[sid]
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-s",
        f"{W}x{H}",
        "-pix_fmt",
        "rgb24",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-vf",
        "scale=1920:1080:flags=lanczos",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        clip_path,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    for f in range(nf):
        rgb = fn(f / FPS, sdur, float(env_list[min(f, len(env_list) - 1)]))
        proc.stdin.write(rgb.tobytes())
    proc.stdin.close()
    err = proc.stderr.read()
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg {sid} failed: {err.decode('utf-8', errors='replace')}")
    return sid, nf, time.time() - t0


def run_synthetic_benchmark(workers=0):
    """Run an in-memory benchmark using procedural Cairo + Pillow scenes with zero external files."""
    t0 = time.time()
    fn = RENDERERS["SCENE_09"]
    for f in range(120):  # 8.0 seconds @ 15fps (procedural sunbeams + character + bubble)
        _ = fn(f / FPS, 50.0, 0.7).tobytes()
    dt = time.time() - t0
    fps_speed = 120.0 / max(dt, 1e-6)
    n_workers = workers if workers > 0 else max(1, min(4, os.cpu_count() or 2))
    est_total = (455.0 * FPS) / (fps_speed * n_workers)
    print(
        f"BENCHMARK SCENE_09 (Procedural): 120 frames in {dt:.2f}s ({fps_speed:.1f} fps/core) "
        f"-> Est full render ({n_workers} workers): ~{est_total / 60:.1f} min!"
    )


def validate_episode_inputs(sb, audio_dir, foley_dir):
    """Fail fast if any storyboard scene renderer, audio, or foley file is missing."""
    missing_errors = []
    for sc in sb.get("scenes", []):
        sid = sc.get("id", "<missing>")
        if sid not in RENDERERS:
            missing_errors.append(f"Unknown scene renderer id: {sid}")
        for af in sc.get("audio", []):
            ap = os.path.join(audio_dir, af)
            if not os.path.isfile(ap):
                missing_errors.append(f"Missing scene audio ({sid}): {ap}")
        for fo in sc.get("foley", []):
            fp = os.path.join(foley_dir, fo["file"])
            if not os.path.isfile(fp):
                missing_errors.append(f"Missing foley audio ({sid}): {fp}")
    if missing_errors:
        raise FileNotFoundError(
            "Pre-render validation failed:\n  - " + "\n  - ".join(missing_errors)
        )


def main(argv=None):
    args = parse_args(argv)
    if args.test_bench:
        run_synthetic_benchmark(workers=args.workers)
        return

    t_start = time.time()
    dirs = resolve_dirs(carton_dir=args.carton_dir, ep_name=args.ep_name)
    ep_dir, audio_dir, foley_dir, assets_dir, out_dir = (
        dirs["EP_DIR"],
        dirs["AUDIO_DIR"],
        dirs["FOLEY_DIR"],
        dirs["ASSETS_DIR"],
        dirs["OUT_DIR"],
    )
    with open(os.path.join(ep_dir, "storyboard.json"), "r", encoding="utf-8") as f:
        sb = json.load(f)

    validate_episode_inputs(sb, audio_dir, foley_dir)

    # 1. Build master audio track
    seg_audios, seg_envs, seg_durs, offsets = [], [], [], []
    cur_t, gap = 0.0, 0.16
    mute_ranges = []
    for sc in sb["scenes"]:
        parts = [load_wav(os.path.join(audio_dir, af)) for af in sc["audio"]]
        joined = np.concatenate(parts) if len(parts) > 1 else parts[0]
        seg_audios.append(joined)
        d = len(joined) / SR
        seg_durs.append(d)
        seg_envs.append(compute_envelope(joined, FPS).tolist())
        offsets.append(cur_t)
        if sc["id"] in ("SCENE_05", "SCENE_09"):
            mute_ranges.append((cur_t + 8.0, cur_t + 11.5))
        cur_t += d + gap

    total_dur = cur_t + 0.4
    n_master = int(math.ceil(total_dur * SR))
    master = np.zeros(n_master, dtype=np.float32)
    master += make_quirky_bgm(total_dur, mute_ranges, n_samples=n_master)
    for idx, sc in enumerate(sb["scenes"]):
        off = offsets[idx]
        mix_sfx(master, seg_audios[idx], off)
        mix_sfx(master, sfx_whoosh(), off)
        for fo in sc.get("foley", []):
            mix_sfx(master, load_wav(os.path.join(foley_dir, fo["file"]), norm_peak=0.55), off + fo["at"])
        for bt in sc.get("bleep_at", []):
            mix_sfx(master, sfx_bleep(), off + bt)
        if sc["id"] == "SCENE_04":
            mix_sfx(master, sfx_battle_clash(), off + 19.8)
            mix_sfx(master, sfx_slam(), off + 24.5)
        elif sc["id"] == "SCENE_09":
            mix_sfx(master, sfx_slam(vol=0.65), off + 8.6)
            mix_sfx(master, sfx_splash(vol=0.35), off + 9.0)
            mix_sfx(master, sfx_battle_clash(), off + 12.5)
        elif sc["id"] in ("SCENE_10", "SCENE_12"):
            mix_sfx(master, sfx_fanfare(), off + (12.0 if sc["id"] == "SCENE_10" else 34.0))

    master = np.tanh(master * 0.95) * 0.95
    tmp_dir = os.path.join(tempfile.gettempdir(), f"cartoon_tmp_{sb['episode_id']}")
    os.makedirs(tmp_dir, exist_ok=True)
    master_wav = os.path.join(tmp_dir, "master.wav")
    with wave.open(master_wav, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes((master * 32767).astype(np.int16).tobytes())

    # 2. Parallel render all scenes across CPU cores!
    workers = args.workers if args.workers > 0 else max(1, min(4, os.cpu_count() or 2))
    print(f"[TURBO] Starting parallel render ({len(sb['scenes'])} scenes, {workers} workers @ {FPS}fps -> 1080p)...")
    jobs = []
    clip_paths = []
    for idx, sc in enumerate(sb["scenes"]):
        cp = os.path.join(tmp_dir, f"{sc['id']}.mp4")
        clip_paths.append(cp)
        jobs.append((sc["id"], seg_durs[idx] + gap, seg_envs[idx], cp))

    with ProcessPoolExecutor(max_workers=workers, initializer=init_worker, initargs=(assets_dir, ep_dir)) as ex:
        for sid, nf, dt in ex.map(render_scene_worker, jobs):
            print(f"  [OK] {sid} ({nf} frames) in {dt:.1f}s")

    # 3. Instant FFmpeg concat + audio mux!
    concat_txt = os.path.join(tmp_dir, "concat.txt")
    with open(concat_txt, "w", encoding="utf-8") as f:
        for cp in clip_paths:
            norm_cp = cp.replace("\\", "/")
            f.write(f"file '{norm_cp}'\n")
    out_mp4 = os.path.join(out_dir, f"{sb['episode_id']}_1080p_turbo.mp4")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            concat_txt,
            "-i",
            master_wav,
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            "-shortest",
            out_mp4,
        ],
        check=True,
    )
    print(f"\n[DONE] Rendered 1080p MP4 in {(time.time() - t_start) / 60:.1f} min -> {out_mp4}")

    # Generate 12-scene QC contact sheet automatically
    try:
        init_worker(assets_dir, ep_dir)
        sheet = Image.new("RGB", (426 * 4, 240 * 3), (20, 20, 20))
        for idx, sc in enumerate(sb["scenes"][:12]):
            im = RENDERERS[sc["id"]](min(15.0, seg_durs[idx] * 0.5), seg_durs[idx], 0.6).resize((426, 240), Image.LANCZOS)
            sheet.paste(im, ((idx % 4) * 426, (idx // 4) * 240))
        sheet.save(os.path.join(out_dir, "qc_12scenes.png"))
        print("[QC] Saved qc_12scenes.png")
    except Exception as e:
        print("[QC NOTE]", e)

    # 4. Auto-cut 3-5 viral 9:16 Shorts directly to out_dir/Shorts/
    shorts_count = args.shorts_count if args.shorts_count >= 0 else int(os.environ.get("SHORTS_COUNT", "5"))
    if shorts_count > 0:
        scene_timings = [
            {
                "idx": idx,
                "scene": sc,
                "start": max(0.0, offsets[idx] - 0.04),
                "dur": seg_durs[idx] + 0.12,
            }
            for idx, sc in enumerate(sb["scenes"])
        ]
        shorts_dir = os.path.join(out_dir, "Shorts")
        shorts_tmp = os.path.join(tmp_dir, "shorts_tmp")
        generated_shorts = cartoon_shorts.generate_shorts(
            full_mp4=out_mp4,
            sb=sb,
            scene_timings=scene_timings,
            out_shorts_dir=shorts_dir,
            count=shorts_count,
            font_path=FONT_BOLD,
            tmp_dir=shorts_tmp,
        )
        print(f"[SHORTS] Generated {len(generated_shorts)} vertical Shorts -> {shorts_dir}")


if __name__ == "__main__":
    main()
