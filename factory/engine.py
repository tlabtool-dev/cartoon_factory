import argparse
import os
import sys
import json
import math
import time
import wave
import shutil
import subprocess
import tempfile
from concurrent.futures import ProcessPoolExecutor
import numpy as np
try:
    import cairo
except ImportError:  # Allow validation/metadata tools to import without pycairo
    cairo = None
from PIL import Image, ImageDraw, ImageFont

from factory import shorts as cartoon_shorts

# ==============================================================================
# SỬ VIỆT CARTOON ENGINE v6.0 UNIVERSAL DATA-DRIVEN HQ — Phòng Lab Tám Chuyện
# - Dedicated Five Dynasties China Map (map_ngu_dai_thap_quoc_938.png)
# - Clean Historic & Painted Backgrounds (ZERO overlapping scenery props!)
# - Throne Staging: Emperor Luu Cung seated on throne in S04 & S05
# - Lined Silver/White Beard + Animated Lip-Sync Mouth DRAWN ABOVE Beard
# - 180-deg Sword Rotation Fix (pointing outward/upward, never inward!)
# - Dai Viet Command Tent Generals Council (bg_leu_chi_huy_hq.png)
# - Realistic 2D Illustrated Bach Dang Tactical Map (map_bach_dang_938_hq.png)
# - Beat-Synced Audio-Visual Timing (exact WAV segment boundaries)
# - 4-Core Parallel 720p@15fps -> FFmpeg Lanczos 1080p + QC Sheet + 9:16 Shorts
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
    parser = argparse.ArgumentParser(description="Su Viet Cartoon Engine v6.0 Universal Data-Driven HQ")
    parser.add_argument("--carton-dir", default="", help="Root carton directory containing <ep-name>/storyboard.json")
    parser.add_argument("--ep-name", default="", help="Episode folder name (defaults to EP_NAME or Ep01_Bach_Dang_938)")
    parser.add_argument("--workers", type=int, default=0, help="Parallel worker processes (0 = auto up to 4)")
    parser.add_argument("--shorts-count", type=int, default=-1, help="Number of 9:16 Shorts to cut (0=disable, -1=env/default 5)")
    parser.add_argument("--qc-only", action="store_true", help="Render only the QC contact sheet (~20s preview)")
    parser.add_argument("--test-bench", action="store_true", help="Run synthetic in-memory v6.0 benchmark")
    return parser.parse_args(argv)


# ---- Global Path Resolver ----
def resolve_dirs(carton_dir="", ep_name=""):
    ep_name = ep_name or os.environ.get("EP_NAME", "Ep01_Bach_Dang_938")
    drive_root = os.environ.get("DRIVE_ROOT", "/content/drive/MyDrive")
    candidates = [
        carton_dir,
        os.environ.get("CARTON_DIR", ""),
        os.path.join(os.getcwd(), "work"),
        "/tmp/carton_work",
        os.path.join(tempfile.gettempdir(), "carton_work"),
        os.path.join(drive_root, "carton"),
    ]
    drive_carton = None
    for c in candidates:
        if c and os.path.isfile(os.path.join(c, ep_name, "storyboard.json")):
            drive_carton = c
            break
    if drive_carton is None and os.path.exists(drive_root):
        for root, dirs, files in os.walk(drive_root):
            if root[len(drive_root):].count(os.sep) > 4:
                dirs[:] = []
                continue
            if os.path.basename(root) == ep_name and "storyboard.json" in files:
                drive_carton = os.path.dirname(root)
                break

    if drive_carton is None:
        checked = [c for c in candidates if c]
        raise FileNotFoundError(
            f"Could not find {ep_name}/storyboard.json in any carton directory: {checked}"
        )

    print(f"[READY] Thư mục làm việc: {drive_carton}")
    ep_dir = os.path.join(drive_carton, ep_name)
    out_dir = os.path.join(ep_dir, "output")
    os.makedirs(out_dir, exist_ok=True)
    return {
        "EP_DIR": ep_dir,
        "AUDIO_DIR": ep_dir,
        "SFX_ROOT": os.path.join(drive_carton, "Share_SFX_Cartoon"),
        "ASSETS_DIR": drive_carton,
        "OUT_DIR": out_dir,
    }


# ---- Per-Worker Asset Caches ----
_ASSETS_DIR = ""
_EP_DIR = ""
_CUSTOM_ROLES = {}
_BG_CACHE = {}
_SPRITE_RAW_CACHE = {}
_SPRITE_SIZE_CACHE = {}
_ASSET_SEARCH_SUBS = [
    "",
    "Share_Core/pictures/backgrounds",
    "Share_Core/pictures/armors",
    "Share_Core/pictures/hats",
    "Share_Core/pictures/heads",
    "Share_Core/pictures/props",
    "Share_Core/pictures/scenery",
    "Share_Core/pictures/stickers",
]


def init_worker(assets_dir, ep_dir, custom_roles=None):
    global _ASSETS_DIR, _EP_DIR, _CUSTOM_ROLES
    _ASSETS_DIR = assets_dir
    _EP_DIR = ep_dir
    _CUSTOM_ROLES = custom_roles or {}


def find_asset_optional(filename):
    if not filename:
        return None
    if os.path.isabs(filename) and os.path.exists(filename):
        return filename
    if _EP_DIR:
        for cand in (os.path.join(_EP_DIR, "assets", filename), os.path.join(_EP_DIR, filename)):
            if os.path.exists(cand):
                return cand
    ep_base = os.path.basename(_EP_DIR) if _EP_DIR else ""
    ep_assets_rel = os.path.join(ep_base, "assets") if ep_base else ""
    search_subs = [""] + ([ep_assets_rel, ep_base] if ep_base else []) + _ASSET_SEARCH_SUBS[1:]
    for sub in search_subs:
        p = os.path.join(_ASSETS_DIR, sub, filename) if sub else os.path.join(_ASSETS_DIR, filename)
        if os.path.exists(p):
            return p
    return None


def resolve_audio_path(ep_dir, af):
    for cand in (
        os.path.join(ep_dir, "voice", af),
        os.path.join(ep_dir, af),
    ):
        if os.path.isfile(cand):
            return cand
    return os.path.join(ep_dir, af)


def resolve_foley_path(sfx_root, assets_dir, file_rel, locale="vi"):
    base = os.path.basename(file_rel)
    cands = [
        os.path.join(sfx_root, file_rel),
        os.path.join(sfx_root, "vocal_foley", base),
    ]
    if assets_dir:
        cands.extend([
            os.path.join(assets_dir, "Share_Core", "vocal_foley", locale, base),
            os.path.join(assets_dir, "Share_Core", "vocal_foley", file_rel),
        ])
    for cand in cands:
        if os.path.isfile(cand):
            return cand
    return cands[0]


def resolve_sfx_path(sfx_root, ep_dir, file_rel):
    cands = [os.path.join(sfx_root, file_rel)]
    if ep_dir:
        cands.extend([
            os.path.join(ep_dir, "assets", file_rel),
            os.path.join(ep_dir, file_rel),
        ])
    for cand in cands:
        if os.path.isfile(cand):
            return cand
    return cands[0]

def get_bg(filename, crop_margin=0.025, fallback_hex="#FFF8E7"):
    if filename not in _BG_CACHE:
        p = find_asset_optional(filename)
        if p:
            im = Image.open(p).convert("RGB")
            iw, ih = im.size
            if crop_margin > 0:
                mx, my = int(iw * crop_margin), int(ih * crop_margin)
                im = im.crop((mx, my, iw - mx, ih - my))
            im = im.resize((W, H), Image.LANCZOS)
            _BG_CACHE[filename] = im
        else:
            r, g, b = [int(v * 255) for v in hex_rgb(fallback_hex)]
            _BG_CACHE[filename] = Image.new("RGB", (W, H), (r, g, b))
    return _BG_CACHE[filename].copy()

def get_sprite_raw(filename):
    if filename not in _SPRITE_RAW_CACHE:
        p = find_asset_optional(filename)
        if not p:
            _SPRITE_RAW_CACHE[filename] = None
            return None
        im = Image.open(p).convert("RGBA")
        arr = np.array(im)
        if np.mean(arr[:10, :10, 3]) > 240 and np.mean(arr[:10, :10, :3]) > 235:
            r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
            arr[(r > 238) & (g > 238) & (b > 238), 3] = 0
        ys, xs = np.where(arr[:, :, 3] > 20)
        if len(xs) > 0:
            arr = arr[ys.min():ys.max()+1, xs.min():xs.max()+1]
        _SPRITE_RAW_CACHE[filename] = Image.fromarray(arr, "RGBA")
    return _SPRITE_RAW_CACHE[filename]

def paste_sprite(rgb_img, filename, cx, cy, width=None, height=None, flip=False, angle=0.0):
    raw = get_sprite_raw(filename)
    if raw is None:
        return False
    rw, rh = raw.size
    if width is not None:
        tw = max(8, int(width))
        th = max(8, int(rh * (tw / rw)))
    elif height is not None:
        th = max(8, int(height))
        tw = max(8, int(rw * (th / rh)))
    else:
        tw, th = rw, rh
    ang_q = int(round(angle / 3.0) * 3) if abs(angle) > 1.5 else 0
    key = (filename, tw, th, bool(flip), ang_q)
    if key not in _SPRITE_SIZE_CACHE:
        im = raw.resize((tw, th), Image.LANCZOS)
        if flip:
            im = im.transpose(Image.FLIP_LEFT_RIGHT)
        if ang_q != 0:
            im = im.rotate(ang_q, resample=Image.BICUBIC, expand=True)
        _SPRITE_SIZE_CACHE[key] = im
    sp = _SPRITE_SIZE_CACHE[key]
    rgb_img.paste(sp, (int(cx - sp.width / 2), int(cy - sp.height / 2)), sp)
    return True

# ---- Original Audio Loader (WAV + MP3 via FFmpeg — ZERO Synthetic Foley) ----
def load_audio_any(path, norm_peak=0.86):
    if not os.path.exists(path):
        print(f"  [AUDIO WARN] Không thấy file gốc: {path}")
        return np.zeros(0, dtype=np.float32)
    if path.lower().endswith(".wav"):
        with wave.open(path, "rb") as wf:
            sr = wf.getframerate(); n = wf.getnframes(); ch = wf.getnchannels()
            data = np.frombuffer(wf.readframes(n), dtype=np.int16).astype(np.float32) / 32768.0
            if ch > 1:
                data = data.reshape(-1, ch).mean(axis=1)
            if sr != SR:
                x_old = np.linspace(0, 1, len(data))
                x_new = np.linspace(0, 1, int(len(data) * SR / sr))
                data = np.interp(x_new, x_old, data).astype(np.float32)
    else:
        cmd = ["ffmpeg", "-v", "error", "-i", path, "-f", "s16le", "-ac", "1", "-ar", str(SR), "-"]
        raw = subprocess.check_output(cmd)
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if len(data) == 0:
        return data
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

def sfx_bleep(dur=0.42, freq=1000, vol=0.22):
    n = int(SR * dur); t = np.linspace(0, dur, n, endpoint=False)
    env = np.ones(n); fade = int(SR * 0.015)
    env[:fade] = np.linspace(0, 1, fade); env[-fade:] = np.linspace(1, 0, fade)
    return (np.sin(2 * np.pi * freq * t) * env * vol).astype(np.float32)

def make_subtle_bgm(total_dur, mute_ranges, n_samples=None):
    n = int(n_samples) if n_samples is not None else int(math.ceil(total_dur * SR))
    bgm = np.zeros(n, dtype=np.float32)
    beat = 60.0 / 116.0
    pattern = [
        (0.0, 261.63, 0.25), (0.5, 329.63, 0.18), (1.0, 392.00, 0.24), (1.5, 329.63, 0.16),
        (2.0, 220.00, 0.25), (2.5, 261.63, 0.18), (3.0, 392.00, 0.24), (3.5, 293.66, 0.16),
        (4.0, 174.61, 0.25), (4.5, 220.00, 0.18), (5.0, 261.63, 0.24), (5.5, 220.00, 0.16),
        (6.0, 196.00, 0.25), (6.5, 246.94, 0.18), (7.0, 293.66, 0.24), (7.5, 392.00, 0.18),
    ]
    bar_dur = 8.0 * beat; t_bar = 0.0
    while t_bar < total_dur:
        for b_off, freq, amp in pattern:
            ts = t_bar + b_off * beat
            if ts >= total_dur: break
            i0 = int(ts * SR); nl = min(int(0.24 * SR), n - i0)
            if i0 >= n or nl <= 0:
                continue
            tt = np.arange(nl) / SR
            bgm[i0:i0+nl] += (np.sin(2 * np.pi * freq * tt) + 0.22 * np.sin(4 * np.pi * freq * tt)) * np.exp(-tt * 14.0) * (1 - np.exp(-tt * 200)) * amp
        t_bar += bar_dur
    bgm *= 0.055
    for m0, m1 in mute_ranges:
        bgm[max(0, int(m0 * SR)) : min(n, int(m1 * SR))] *= 0.03
    return bgm


make_quirky_bgm = make_subtle_bgm

def mix_sfx(track, sfx, t_sec):
    if len(sfx) == 0: return
    i0 = int(t_sec * SR)
    if i0 < 0 or i0 >= len(track): return
    i1 = min(len(track), i0 + len(sfx))
    track[i0:i1] += sfx[:i1 - i0]

# ---- Drawing Primitives ----
def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i+2], 16) / 255.0 for i in (0, 2, 4))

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
    arr = np.frombuffer(surface.get_data(), dtype=np.uint8).reshape((H, W, 4))
    rgba = Image.fromarray(arr[:, :, [2, 1, 0, 3]], "RGBA")
    rgb_img.paste(rgba, (0, 0), rgba)

def cairo_to_rgb(surface):
    arr = np.frombuffer(surface.get_data(), dtype=np.uint8).reshape((H, W, 4))
    return Image.fromarray(arr[:, :, [2, 1, 0]].copy(), "RGB")

# ==============================================================================
# HQ MODULAR PUPPET ENGINE v5.0
# - Lined Silver/White Beard drawn cleanly UNDER animated lip-sync mouth
# - Sword rotated 180 deg so hilt is in hand and blade points outward/upward
# - Distinct purple robe for Kieu Cong Tien & red-bronze armor for Viet generals
# ==============================================================================
ROLE_SPEC = {
    "ngoquyen":      {"armor": "armor_tuong_viet_co_hq.png",    "hat": "hat_mu_tuong_viet_hq.png",  "beard": "beard_quai_non.png", "beard_style": None,     "glasses": None,                 "prop": "prop_kiem_co_hq.png",       "skin": "#F5CBA7", "fallback": "#B03A2E"},
    "ngoquyen_king": {"armor": "armor_long_bao_vua_hq.png",     "hat": "hat_binh_thien_hq.png",     "beard": "beard_quai_non.png", "beard_style": None,     "glasses": None,                 "prop": "prop_co_ngu_sac_hq.png",    "skin": "#F5CBA7", "fallback": "#D4AC0D"},
    "tuong_viet":    {"armor": "armor_tuong_phu_viet_hq.png",   "hat": "hat_mu_tuong_viet_hq.png",  "beard": None,                 "beard_style": None,     "glasses": None,                 "prop": "prop_giao_tua_do_hq.png",   "skin": "#F5CBA7", "fallback": "#943126"},
    "hoangthao":     {"armor": "armor_tuong_phuong_bac_hq.png", "hat": "hat_quan_tong_hq.png",      "beard": None,                 "beard_style": None,     "glasses": None,                 "prop": "prop_kiem_co_hq.png",       "skin": "#FAD7A0", "fallback": "#C0392B"},
    "luucung":       {"armor": "armor_long_bao_vua_hq.png",     "hat": "hat_binh_thien_hq.png",     "beard": None,                 "beard_style": "silver", "glasses": None,                 "prop": "prop_chieu_chi.png",        "skin": "#F5CBA7", "fallback": "#922B21"},
    "tieuich":       {"armor": "armor_quan_van_hq.png",         "hat": "hat_canh_chuon_hq.png",     "beard": None,                 "beard_style": "silver", "glasses": "glasses_can.png",    "prop": "prop_chieu_chi.png",        "skin": "#FDEBD0", "fallback": "#1F618D"},
    "kieu":          {"armor": "armor_kieu_tim_than_hq.png",    "hat": "hat_canh_chuon_hq.png",     "beard": "beard_ria_mep.png",  "beard_style": None,     "glasses": None,                 "prop": "prop_tui_tien.png",         "skin": "#FDEBD0", "fallback": "#6C3483"},
    "duong":         {"armor": "armor_tuong_phu_viet_hq.png",   "hat": "hat_khan_dong_hq.png",      "beard": "beard_kem.png",      "beard_style": None,     "glasses": None,                 "prop": "prop_khien_go_sat_hq.png",  "skin": "#F5CBA7", "fallback": "#1F618D"},
    "linh_vn":       {"armor": "armor_linh_dai_viet_hq.png",    "hat": "hat_khan_dong_hq.png",      "beard": None,                 "beard_style": None,     "glasses": None,                 "prop": "prop_cung_ten.png",         "skin": "#F5CBA7", "fallback": "#2874A6"},
    "linh_han":      {"armor": "armor_tuong_phuong_bac_hq.png", "hat": "hat_quan_nguyen.png",       "beard": None,                 "beard_style": None,     "glasses": None,                 "prop": "prop_giao_tua_do_hq.png",   "skin": "#FAD7A0", "fallback": "#5D6D7E"},
    "danlang":       {"armor": "armor_nong_dan_ao_nau_hq.png",  "hat": "hat_non_la_hq.png",         "beard": None,                 "beard_style": None,     "glasses": None,                 "prop": "prop_coc_bach_dang_hq.png", "skin": "#F5CBA7", "fallback": "#7D6608"},
    "host":          {"armor": "armor_nong_dan_ao_nau_hq.png",  "hat": "hat_khan_dong_hq.png",      "beard": None,                 "beard_style": None,     "glasses": "glasses_ram_den.png","prop": "prop_ly_tra_da.png",        "skin": "#F5CBA7", "fallback": "#8E5A2B"},
}

def draw_lined_silver_beard(ctx):
    """Draws a crisp, recognizable flowing silver-white beard with hair strand lines & mustache,
    leaving clear room for the animated mouth right beneath the mustache."""
    ctx.save()
    # Main flowing beard body (tapered chin beard below mouth)
    ctx.move_to(-26, -8)
    ctx.curve_to(-32, 18, -22, 50, 0, 62)
    ctx.curve_to(22, 50, 32, 18, 26, -8)
    ctx.curve_to(12, -2, -12, -2, -26, -8)
    ctx.close_path()
    ctx.set_source_rgb(0.92, 0.93, 0.95)
    ctx.fill_preserve()
    ctx.set_line_width(3.6)
    ctx.set_source_rgb(0.14, 0.15, 0.18)
    ctx.stroke()

    # Subtle silver hair strand lines so viewers immediately recognize it as a beard!
    ctx.set_line_width(2.2)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_source_rgba(0.50, 0.53, 0.58, 0.85)
    for sx, ex, ey in [(-16, -10, 42), (-7, -4, 52), (0, 0, 56), (7, 4, 52), (16, 10, 42)]:
        ctx.move_to(sx, 6)
        ctx.curve_to(sx * 0.9, 26, ex * 1.1, ey - 10, ex, ey)
        ctx.stroke()

    # Crisp upper mustache arches flanking the nose above the mouth
    ctx.set_source_rgb(0.95, 0.96, 0.98)
    ctx.move_to(0, -16)
    ctx.curve_to(-10, -21, -24, -17, -28, -9)
    ctx.curve_to(-18, -9, -8, -12, 0, -12)
    ctx.curve_to(8, -12, 18, -9, 28, -9)
    ctx.curve_to(24, -17, 10, -21, 0, -16)
    ctx.close_path()
    ctx.fill_preserve()
    ctx.set_line_width(2.8)
    ctx.set_source_rgb(0.14, 0.15, 0.18)
    ctx.stroke()
    ctx.restore()

def draw_animated_mouth(ch, mood, talk, dead, y_center=-8):
    open_h = 4 + talk * 18
    if dead:
        ch.set_line_width(4); ch.set_source_rgb(0.08, 0.08, 0.1); ch.move_to(-13, y_center + 2); ch.line_to(13, y_center + 2); ch.stroke()
        ch.set_source_rgb(0.92, 0.42, 0.48); ch.arc(6, y_center + 8, 6.5, 0, math.pi); ch.fill_preserve(); ch.set_source_rgb(0.08, 0.08, 0.1); ch.set_line_width(3); ch.stroke()
    elif talk > 0.10 or mood in ("panic", "shout"):
        mh = max(10, open_h) if mood in ("panic", "shout") else open_h
        ch.save(); ch.translate(0, y_center); ch.scale(1.0, mh / 14.0); ch.arc(0, 0, 12.5, 0, 2 * math.pi)
        ch.set_source_rgb(0.58, 0.12, 0.16); ch.fill_preserve()
        # Small tongue hint when mouth opens wide
        if mh > 11:
            ch.set_source_rgb(0.90, 0.42, 0.46)
            ch.arc(0, 4.5, 6.5, 0, math.pi); ch.fill()
        ch.set_line_width(3.2); ch.set_source_rgb(0.08, 0.08, 0.1); ch.arc(0, 0, 12.5, 0, 2 * math.pi); ch.stroke(); ch.restore()
    elif mood == "sad":
        ch.set_line_width(4); ch.set_source_rgb(0.08, 0.08, 0.1); ch.arc(0, y_center + 10, 10, 1.15 * math.pi, 1.85 * math.pi); ch.stroke()
    else:
        ch.set_line_width(3.8); ch.set_source_rgb(0.08, 0.08, 0.1); ch.arc(0, y_center - 3, 11, 0.15 * math.pi, 0.85 * math.pi); ch.stroke()

DEFAULT_ROLE_SPEC = {
    "armor": None,
    "hat": None,
    "beard": None,
    "beard_style": None,
    "glasses": None,
    "prop": None,
    "skin": "#F5CBA7",
    "fallback": "#B03A2E",
}


def merge_roles(custom_roles=None):
    merged = {k: dict(v) for k, v in ROLE_SPEC.items()}
    if isinstance(custom_roles, dict):
        for name, spec in custom_roles.items():
            if not isinstance(spec, dict):
                continue
            r = dict(DEFAULT_ROLE_SPEC)
            r.update({k: v for k, v in spec.items() if k in DEFAULT_ROLE_SPEC})
            merged[str(name)] = r
    return merged


def paste_hq_character(rgb_img, cx, cy, scale=1.0, role="ngoquyen", mood="smug", talk=0.0, facing=1, t=0.0, dead=False, prop_override=None, show_prop=True, seated=False, role_spec_override=None):
    if role_spec_override is not None:
        spec = role_spec_override
    else:
        spec = merge_roles(_CUSTOM_ROLES).get(role, ROLE_SPEC["ngoquyen"])
    bounce = -abs(math.sin(t * 14.0)) * (4.0 if seated else 7.0) * min(1.0, talk * 1.5) if not dead else 0.0
    by = cy + bounce
    flip = (facing < 0)

    # 1) Ground shadow + animated noodle legs & arms (Cairo)
    surf, ctx = new_cairo()
    ctx.save()
    ctx.translate(cx, by); ctx.scale(scale * facing, scale)
    if not dead and not seated:
        ctx.set_source_rgba(0, 0, 0, 0.24)
        ctx.save(); ctx.translate(0, 128); ctx.scale(1.0, 0.22); ctx.arc(0, 0, 58, 0, 2 * math.pi); ctx.fill(); ctx.restore()

    walk_sw = math.sin(t * 10.0) * 6.0 if (not dead and not seated and mood in ("shout", "panic")) else 0.0
    ctx.set_line_width(9.0); ctx.set_line_cap(cairo.LINE_CAP_ROUND); ctx.set_source_rgb(0.08, 0.08, 0.1)
    if seated:
        ctx.move_to(-22, 92); ctx.line_to(-32, 118); ctx.stroke()
        ctx.move_to(22, 92);  ctx.line_to(32, 118);  ctx.stroke()
    else:
        ctx.move_to(-20, 96); ctx.line_to(-24 - walk_sw, 126); ctx.stroke()
        ctx.move_to(20, 96);  ctx.line_to(24 + walk_sw, 126);  ctx.stroke()

    hand_x, hand_y = 66, 76
    if mood == "pointing":
        hand_x, hand_y = 94, 18 + math.sin(t * 10.0) * 5.0
        ctx.move_to(36, 42); ctx.line_to(hand_x, hand_y); ctx.stroke()
        ctx.move_to(-36, 42); ctx.line_to(-66, 78); ctx.stroke()
    elif mood == "panic":
        w = math.sin(t * 28.0) * 14.0
        hand_x, hand_y = 84, -18 + w
        ctx.move_to(36, 42); ctx.line_to(hand_x, hand_y); ctx.stroke()
        ctx.move_to(-36, 42); ctx.line_to(-84, -18 - w); ctx.stroke()
    elif mood == "shout":
        hand_x, hand_y = 88, -12 + math.sin(t * 14.0) * 6.0
        ctx.move_to(36, 42); ctx.line_to(hand_x, hand_y); ctx.stroke()
        ctx.move_to(-36, 42); ctx.line_to(-70, 68); ctx.stroke()
    elif mood == "thumbsup":
        hand_x, hand_y = 82, 18
        ctx.move_to(36, 44); ctx.line_to(hand_x, hand_y); ctx.stroke()
        ctx.set_source_rgb(*hex_rgb(spec["skin"])); ctx.arc(86, 14, 10, 0, 2 * math.pi); ctx.fill_preserve()
        ctx.set_line_width(4); ctx.set_source_rgb(0.08, 0.08, 0.1); ctx.stroke()
        ctx.move_to(86, 4); ctx.line_to(86, -10); ctx.set_line_width(7); ctx.stroke()
        ctx.move_to(-36, 44); ctx.line_to(-62, 82); ctx.stroke()
    elif mood == "sad":
        hand_x, hand_y = 54, 88
        ctx.move_to(36, 48); ctx.line_to(hand_x, hand_y); ctx.stroke()
        ctx.move_to(-36, 48); ctx.line_to(-54, 88); ctx.stroke()
    elif get_sprite_raw(spec["armor"]) is None:
        ctx.move_to(36, 44); ctx.line_to(hand_x, hand_y); ctx.stroke()
        ctx.move_to(-36, 44); ctx.line_to(-66, 78); ctx.stroke()
    ctx.restore()
    overlay_cairo_on_rgb(rgb_img, surf)

    # 2) Composite HQ Armor PNG on torso
    armor_ok = paste_sprite(rgb_img, spec["armor"], cx, by + 64 * scale, width=116 * scale, flip=flip)
    if not armor_ok:
        s2, c2 = new_cairo()
        c2.translate(cx, by); c2.scale(scale * facing, scale)
        draw_rounded_rect(c2, -46, 18, 92, 92, 24)
        c2.set_source_rgb(*hex_rgb(spec["fallback"])); c2.fill_preserve()
        c2.set_line_width(5.5); c2.set_source_rgb(0.08, 0.08, 0.1); c2.stroke()
        overlay_cairo_on_rgb(rgb_img, s2)

    # 3) Animated Cartoon Head + Eyes + Eyebrows + Optional Lined Silver Beard (Cairo)
    sh, ch = new_cairo()
    ch.save()
    ch.translate(cx, by); ch.scale(scale * facing, scale)
    skin_col = hex_rgb(spec["skin"])
    ch.set_line_width(5.8); ch.arc(0, -30, 46, 0, 2 * math.pi)
    ch.set_source_rgb(*skin_col); ch.fill_preserve(); ch.set_source_rgb(0.08, 0.08, 0.1); ch.stroke()
    ch.set_source_rgba(0.95, 0.45, 0.45, 0.30)
    ch.arc(-25, -18, 7, 0, 2 * math.pi); ch.arc(25, -18, 7, 0, 2 * math.pi); ch.fill()

    blink = (int(t * 10) % 37 == 0) and not dead and mood != "panic"
    ch.set_source_rgb(0.08, 0.08, 0.1)
    if dead:
        ch.set_line_width(4.5)
        for ex in [-16, 16]:
            ch.move_to(ex - 7, -40); ch.line_to(ex + 7, -26); ch.move_to(ex + 7, -40); ch.line_to(ex - 7, -26); ch.stroke()
    elif mood == "panic":
        for ex in [-16, 16]:
            ch.set_source_rgb(1, 1, 1); ch.arc(ex, -34, 12.5, 0, 2 * math.pi); ch.fill_preserve()
            ch.set_line_width(3.5); ch.set_source_rgb(0.08, 0.08, 0.1); ch.stroke()
            ch.arc(ex + math.sin(t * 30) * 1.5, -34, 3.2, 0, 2 * math.pi); ch.fill()
    elif blink:
        ch.set_line_width(4)
        for ex in [-16, 16]:
            ch.move_to(ex - 7, -34); ch.line_to(ex + 7, -34); ch.stroke()
    else:
        for ex in [-16, 16]:
            ch.arc(ex, -34, 5.8, 0, 2 * math.pi); ch.fill()
            ch.set_source_rgb(1, 1, 1); ch.arc(ex + 2, -36, 2.0, 0, 2 * math.pi); ch.fill()
            ch.set_source_rgb(0.08, 0.08, 0.1)

    # Eyebrows
    ch.set_line_width(4.4); ch.set_line_cap(cairo.LINE_CAP_ROUND); ch.set_source_rgb(0.08, 0.08, 0.1)
    if mood in ("smug", "pointing"):
        ch.move_to(-26, -48); ch.line_to(-7, -44); ch.stroke(); ch.move_to(7, -44); ch.line_to(26, -50); ch.stroke()
    elif mood in ("panic", "sad"):
        ch.move_to(-26, -48); ch.line_to(-7, -54); ch.stroke(); ch.move_to(7, -54); ch.line_to(26, -48); ch.stroke()
    elif mood == "shout":
        ch.move_to(-26, -52); ch.line_to(-6, -43); ch.stroke(); ch.move_to(6, -43); ch.line_to(26, -52); ch.stroke()

    # If silver beard: draw lined silver beard FIRST, then draw animated mouth RIGHT ON TOP so lip-sync is crystal clear!
    if spec.get("beard_style") == "silver":
        draw_lined_silver_beard(ch)
        draw_animated_mouth(ch, mood, talk, dead, y_center=-6)
    ch.restore()
    overlay_cairo_on_rgb(rgb_img, sh)

    # 4) Non-silver Beard PNG overlay (drawn BEFORE mouth so mouth stays visible!)
    if spec.get("beard"):
        paste_sprite(rgb_img, spec["beard"], cx, by - 6 * scale, width=66 * scale, flip=flip)

    # Draw mouth ABOVE PNG beard for non-silver roles
    if spec.get("beard_style") != "silver":
        sm, cm = new_cairo()
        cm.save(); cm.translate(cx, by); cm.scale(scale * facing, scale)
        draw_animated_mouth(cm, mood, talk, dead, y_center=-8)
        cm.restore()
        overlay_cairo_on_rgb(rgb_img, sm)

    if spec.get("glasses"):
        paste_sprite(rgb_img, spec["glasses"], cx, by - 34 * scale, width=66 * scale, flip=flip)

    # 5) HQ Hat PNG on top of head
    hat_file = spec.get("hat")
    if hat_file:
        is_tall = ("mu_tuong_viet" in hat_file or "binh_thien" in hat_file or "quan_tong" in hat_file or "quan_nguyen" in hat_file)
        hat_w = 124 * scale if ("non_la" in hat_file or "binh_thien" in hat_file or "canh_chuon" in hat_file) else 104 * scale
        hat_y = by - (104 * scale if is_tall else 86 * scale)
        paste_sprite(rgb_img, hat_file, cx, hat_y, width=hat_w, flip=flip)

    # 6) HQ Prop PNG in hand — FIXED 180-deg rotation for sword so blade points outward/upward!
    prop_file = prop_override if prop_override is not None else (spec.get("prop") if show_prop else None)
    if prop_file and not dead:
        px = cx + hand_x * scale * facing
        py = by + hand_y * scale
        is_sword = ("kiem" in prop_file)
        pw = 96 * scale if ("giao" in prop_file or "co_" in prop_file or "coc_" in prop_file or is_sword) else 66 * scale
        if is_sword:
            # Original prop_kiem_co_hq.png has hilt at top-right & tip at bottom-left.
            # Rotating 180 deg puts hilt at bottom-left (in hand) & tip pointing UP-RIGHT (outward rallying)!
            base_ang = 180 + (12 * facing if mood == "shout" else 0)
            paste_sprite(rgb_img, prop_file, px + 18 * scale * facing, py - 24 * scale, width=pw, flip=flip, angle=base_ang)
        else:
            paste_sprite(rgb_img, prop_file, px, py - 10 * scale, width=pw, flip=flip, angle=(12 * facing if mood == "shout" else 0))

# ---- Effects, Speech Bubbles, Stamps, Pills ----
def draw_cartoon_melee_dust(ctx, cx, cy, t, scale=1.0):
    ctx.save(); ctx.translate(cx, cy); ctx.scale(scale, scale)
    for i in range(8):
        ang = i * (2 * math.pi / 8) + t * 5.5
        ctx.set_source_rgba(0.95, 0.93, 0.88, 0.92)
        ctx.arc(math.cos(ang)*(48+math.sin(t*14+i)*12), math.sin(ang)*(34+math.cos(t*12+i)*10), 46+math.sin(t*10+i*2)*8, 0, 2*math.pi); ctx.fill()
    ctx.set_source_rgba(0.98, 0.96, 0.92, 0.96); ctx.arc(0, 0, 66, 0, 2 * math.pi); ctx.fill()
    ctx.set_line_width(5); ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    for k in range(5):
        a = k * 1.25 + t * 8.0
        ctx.set_source_rgb(*hex_rgb("#E63946" if k % 2 == 0 else "#FFB703"))
        ctx.move_to(math.cos(a)*68, math.sin(a)*68); ctx.line_to(math.cos(a)*(105+(k%2)*18), math.sin(a)*(105+(k%2)*18)); ctx.stroke()
    ctx.restore()

def draw_raging_fire_and_arrows(ctx, t, intensity=1.0):
    ctx.save()
    for idx, fx in enumerate([90, 210, 340, 520, 740, 930, 1090, 1200]):
        fl = math.sin(t * 18 + idx * 1.7) * 18
        fh = (115 + (idx % 3) * 32 + fl) * intensity; fw = 64 + (idx % 2) * 16; by = 735
        ctx.set_source_rgba(0.92, 0.24, 0.08, 0.85)
        ctx.move_to(fx - fw, by); ctx.curve_to(fx - fw*0.6, by - fh*0.55, fx + fl*0.4, by - fh*0.85, fx + fl*0.3, by - fh)
        ctx.curve_to(fx + fw*0.3, by - fh*0.75, fx + fw*0.7, by - fh*0.4, fx + fw, by); ctx.close_path(); ctx.fill()
        ctx.set_source_rgba(1.0, 0.78, 0.12, 0.92); fh2 = fh*0.62; fw2 = fw*0.52
        ctx.move_to(fx - fw2, by); ctx.curve_to(fx - fw2*0.5, by - fh2*0.5, fx + fl*0.2, by - fh2*0.9, fx, by - fh2)
        ctx.curve_to(fx + fw2*0.4, by - fh2*0.6, fx + fw2*0.6, by - fh2*0.3, fx + fw2, by); ctx.close_path(); ctx.fill()
    ctx.set_line_width(4.0); ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    for i in range(12):
        pr = ((t * 1.9 + i * 0.17) % 1.0); fl = (i % 2 == 0)
        ax = (-60 + pr * 860) if fl else (1340 - pr * 860); ay = 130 + (i % 5) * 65 + pr * 280
        ctx.set_source_rgba(0.15, 0.12, 0.1, 0.9); ctx.move_to(ax - (38 if fl else -38), ay - 16); ctx.line_to(ax, ay); ctx.stroke()
        ctx.set_source_rgba(1.0, 0.92, 0.65, 0.95); ctx.arc(ax, ay, 3.5, 0, 2 * math.pi); ctx.fill()
    ctx.restore()

def draw_winter_rain(ctx, t, count=42):
    ctx.save()
    ctx.set_source_rgba(0.78, 0.90, 1.0, 0.52)
    ctx.set_line_width(2.5)
    for i in range(count):
        rx = ((i * 97 - t * 240) % (W + 160)) - 80
        ry = ((i * 53 + t * 480) % (H + 120)) - 60
        ctx.move_to(rx, ry); ctx.line_to(rx - 14, ry + 32); ctx.stroke()
    ctx.restore()

def draw_speech_bubble(rgb_img, cx, cy, text, tail_dir="bottom", bg=(255, 255, 255), text_col=(20, 20, 25), font_size=24, scale=1.0):
    if scale <= 0.05: return
    draw = ImageDraw.Draw(rgb_img)
    font = get_font(font_size * scale)
    lines = text.split("\n")
    bboxes = [draw.textbbox((0, 0), ln, font=font) for ln in lines]
    tw = max(b[2] - b[0] for b in bboxes); lh = max(b[3] - b[1] for b in bboxes) + 8; th = lh * len(lines)
    px, py = int(22 * scale), int(14 * scale)
    x0, y0 = int(cx - (tw + 2*px)/2), int(cy - (th + 2*py)/2)
    x1, y1 = x0 + tw + 2*px, y0 + th + 2*py
    t_sz = int(22 * scale)
    if tail_dir == "bottom": tri = [(cx - 13, y1 - 4), (cx + 13, y1 - 4), (cx, y1 + t_sz)]
    elif tail_dir == "left": tri = [(x0 + 4, cy - 11), (x0 + 4, cy + 11), (x0 - t_sz, cy + 6)]
    else: tri = [(x1 - 4, cy - 11), (x1 - 4, cy + 11), (x1 + t_sz, cy + 6)]
    draw.polygon(tri, fill=bg, outline=(20, 20, 25))
    draw.rounded_rectangle([x0, y0, x1, y1], radius=int(18 * scale), fill=bg, outline=(20, 20, 25), width=max(2, int(4 * scale)))
    if tail_dir == "bottom": draw.line([(cx - 10, y1), (cx + 10, y1)], fill=bg, width=max(2, int(5 * scale)))
    for idx, ln in enumerate(lines):
        b = draw.textbbox((0, 0), ln, font=font)
        draw.text((cx - (b[2] - b[0]) / 2, y0 + py + idx * lh - 2), ln, font=font, fill=text_col)

_STAMP_CACHE = {}
def draw_stamp(rgb_img, cx, cy, text, color=(215, 32, 39), angle=-10, scale=1.0, font_size=54):
    if scale <= 0.05: return
    key = (text, color, angle, font_size)
    if key not in _STAMP_CACHE:
        font = get_font(font_size)
        b = ImageDraw.Draw(Image.new("RGBA", (10, 10))).textbbox((0, 0), text, font=font)
        tw, th = b[2] - b[0], b[3] - b[1]
        cw, ch = tw + 96, th + 72
        layer = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        d.rounded_rectangle([(cw-tw)//2-28, (ch-th)//2-18, (cw+tw)//2+28, (ch+th)//2+18], radius=16, fill=(255, 255, 255, 242), outline=color + (255,), width=9)
        d.text(((cw - tw) // 2, (ch - th) // 2 - 5), text, font=font, fill=color + (255,))
        _STAMP_CACHE[key] = layer.rotate(angle, resample=Image.BICUBIC, expand=True)
    rot = _STAMP_CACHE[key]
    if abs(scale - 1.0) > 0.04:
        nw, nh = max(4, int(rot.width * scale)), max(4, int(rot.height * scale))
        rot = rot.resize((nw, nh), Image.BILINEAR)
    rgb_img.paste(rot, (int(cx - rot.width / 2), int(cy - rot.height / 2)), rot)

def draw_label_pill(rgb_img, cx, cy, text, bg=(255, 248, 220), text_col=(30, 25, 20), font_size=22):
    draw = ImageDraw.Draw(rgb_img)
    font = get_font(font_size)
    lines = text.split("\n")
    bboxes = [draw.textbbox((0, 0), ln, font=font) for ln in lines]
    tw = max(b[2] - b[0] for b in bboxes)
    lh = max(b[3] - b[1] for b in bboxes) + 6
    th = lh * len(lines)
    x0, y0, x1, y1 = int(cx - tw/2 - 18), int(cy - th/2 - 8), int(cx + tw/2 + 18), int(cy + th/2 + 10)
    draw.rounded_rectangle([x0, y0, x1, y1], radius=12, fill=bg, outline=(25, 25, 30), width=3)
    for idx, ln in enumerate(lines):
        b = draw.textbbox((0, 0), ln, font=font)
        draw.text((cx - (b[2] - b[0]) / 2, y0 + 8 + idx * lh - 2), ln, font=font, fill=text_col)

def draw_arrow(ctx, x0, y0, x1, y1, color=(0.86, 0.14, 0.16), width=12, outline=True):
    ctx.save()
    ang = math.atan2(y1 - y0, x1 - x0)
    hl = width * 2.2
    if outline:
        ctx.set_source_rgba(1, 1, 1, 0.90)
        ctx.set_line_width(width + 5); ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.move_to(x0, y0); ctx.line_to(x1, y1); ctx.stroke()
    ctx.set_source_rgba(color[0], color[1], color[2], 0.95)
    ctx.set_line_width(width); ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.move_to(x0, y0); ctx.line_to(x1, y1); ctx.stroke()
    ctx.move_to(x1, y1)
    ctx.line_to(x1 - hl * math.cos(ang - 0.52), y1 - hl * math.sin(ang - 0.52))
    ctx.line_to(x1 - hl * math.cos(ang + 0.52), y1 - hl * math.sin(ang + 0.52))
    ctx.close_path(); ctx.fill()
    ctx.restore()


# ==============================================================================
# UNIVERSAL DATA-DRIVEN SCENE ENGINE (v6.0 — ZERO HARDCODED EPISODE SCENES!)
# Push ONCE to GitHub. Every episode (Ep01, Ep02, Ep03...) is driven 100% by
# its own storyboard.json + WAV + PNG assets in Google Drive!
# ==============================================================================

def _resolve_t(val, beats, dur, default=0.0):
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return float(val)
    if val == "end":
        return float(dur)
    if isinstance(val, dict):
        b_idx = int(val.get("beat", 0))
        off = float(val.get("offset", 0.0))
        base = beats[b_idx] if (beats and 0 <= b_idx < len(beats)) else 0.0
        return base + off
    return default

def _in_window(t, start, end):
    return (t >= start) and (t <= end)

def _resolve_mood(ch, t, beats, dur):
    mood = ch.get("mood", "chill")
    for rule in ch.get("mood_timeline", []):
        st = _resolve_t(rule.get("at"), beats, dur, 0.0)
        if t >= st:
            mood = rule.get("mood", mood)
    return mood

def _is_talking(ch, t, beats, dur):
    wins = ch.get("talk_windows")
    if not wins:
        return False
    if wins == "always":
        return True
    for w in wins:
        t0 = _resolve_t(w[0], beats, dur, 0.0)
        t1 = _resolve_t(w[1], beats, dur, dur)
        if t0 <= t <= t1:
            return True
    return False

def _render_effects(img, effects, t, dt, dur, beats):
    if not effects:
        return
    surf, ctx = new_cairo()
    drew = False
    for ef in effects:
        et = ef.get("type")
        st = _resolve_t(ef.get("start"), beats, dur, 0.0)
        en = _resolve_t(ef.get("end"), beats, dur, dur)
        if not _in_window(t, st, en):
            continue
        et_local = t - st
        if et == "panel":
            draw_rounded_rect(ctx, ef["x"], ef["y"], ef["w"], ef["h"], ef.get("radius", 24))
            rgba = ef.get("fill_rgba", [0.11, 0.31, 0.34, 0.88])
            ctx.set_source_rgba(*rgba); ctx.fill_preserve()
            ctx.set_line_width(ef.get("border_width", 7))
            ctx.set_source_rgb(*hex_rgb(ef.get("border_hex", "#E9C46A"))); ctx.stroke()
            drew = True
        elif et == "winter_rain":
            draw_winter_rain(ctx, t, count=int(ef.get("count", 42)))
            drew = True
        elif et == "melee_dust":
            draw_cartoon_melee_dust(ctx, ef.get("cx", 640), ef.get("cy", 430), t, scale=ef.get("scale", 1.35))
            drew = True
        elif et == "fire_arrows":
            draw_raging_fire_and_arrows(ctx, t, intensity=ef.get("intensity", 1.0))
            drew = True
        elif et == "tide_stakes":
            ctx.set_source_rgba(0.38, 0.25, 0.16, 0.88); ctx.rectangle(0, 540, W, 180); ctx.fill()
            for sx in ef.get("xs", [190, 320, 450, 580, 710, 840, 970, 1100]):
                ctx.set_line_width(4.5); ctx.set_source_rgb(*hex_rgb("#8D5524"))
                ctx.rectangle(sx - 13, 380, 26, 175); ctx.fill_preserve()
                ctx.set_source_rgb(0.1, 0.1, 0.12); ctx.stroke()
                ctx.set_source_rgb(*hex_rgb("#E5E8E8"))
                ctx.move_to(sx - 16, 380); ctx.line_to(sx, 334); ctx.line_to(sx + 16, 380)
                ctx.close_path(); ctx.fill_preserve(); ctx.stroke()
            rise_dur = float(ef.get("rise_dur", 6.0))
            if ef.get("mode", "rise") == "ebb":
                wy = 290 + 215 * ease_out_cubic(min(1.0, et_local / rise_dur))
            else:
                wy = 505 - 215 * ease_out_cubic(min(1.0, et_local / rise_dur))
            ctx.set_source_rgba(0.10, 0.48, 0.82, 0.72)
            ctx.move_to(0, wy)
            for x in range(0, W + 40, 40):
                ctx.line_to(x, wy + math.sin(x * 0.02 + t * 4.5) * 7)
            ctx.line_to(W, 545); ctx.line_to(0, 545); ctx.close_path(); ctx.fill()
            drew = True
        elif et == "stake_x_line":
            x0, y0 = ef["from"]
            x1, y1 = ef["to"]
            cnt = int(ef.get("count", 7))
            ctx.set_source_rgba(1.0, 0.95, 0.90, 0.92); ctx.set_line_width(8.0)
            for k in range(cnt):
                frac = k / max(1, cnt - 1)
                sx, sy = x0 + (x1 - x0) * frac, y0 + (y1 - y0) * frac
                ctx.move_to(sx - 9, sy - 9); ctx.line_to(sx + 9, sy + 9)
                ctx.move_to(sx + 9, sy - 9); ctx.line_to(sx - 9, sy + 9); ctx.stroke()
            ctx.set_source_rgb(0.88, 0.12, 0.14); ctx.set_line_width(4.5)
            for k in range(cnt):
                frac = k / max(1, cnt - 1)
                sx, sy = x0 + (x1 - x0) * frac, y0 + (y1 - y0) * frac
                ctx.move_to(sx - 9, sy - 9); ctx.line_to(sx + 9, sy + 9)
                ctx.move_to(sx + 9, sy - 9); ctx.line_to(sx - 9, sy + 9); ctx.stroke()
            drew = True
        elif et == "curve_bracket":
            pts = ef["pts"]
            col = ef.get("color_rgb", [0.86, 0.14, 0.16])
            ctx.set_source_rgba(col[0], col[1], col[2], 0.92)
            ctx.set_line_width(ef.get("width", 12))
            ctx.move_to(pts[0][0], pts[0][1])
            ctx.curve_to(pts[1][0], pts[1][1], pts[2][0], pts[2][1], pts[3][0], pts[3][1])
            ctx.stroke()
            drew = True
        elif et == "arrow":
            x0, y0 = ef["from"]
            x1, y1 = ef["to"]
            adur = max(0.1, float(ef.get("anim_dur", 2.0)))
            p = min(1.0, max(0.0, et_local / adur))
            if p > 0.02:
                pulse = (1.0 + 0.10 * math.sin(t * 7.0)) if ef.get("pulse", False) else 1.0
                col = tuple(ef.get("color_rgb", [0.86, 0.14, 0.16]))
                draw_arrow(ctx, x0, y0, x0 + (x1 - x0) * p, y0 + (y1 - y0) * p, color=col, width=ef.get("width", 11) * pulse)
                drew = True
    if drew:
        overlay_cairo_on_rgb(img, surf)

def render_scene_data_driven(t, dur, env, beats, sc):
    phases = sc.get("phases", [])
    active = None
    phase_start = 0.0
    for ph in phases:
        st = _resolve_t(ph.get("start"), beats, dur, 0.0)
        en = _resolve_t(ph.get("end"), beats, dur, dur + 1.0)
        if st <= t < en:
            active = ph
            phase_start = st
            break
    if active is None and phases:
        active = phases[-1]
        phase_start = _resolve_t(active.get("start"), beats, dur, 0.0)
    if active is None:
        return Image.new("RGB", (W, H), (255, 248, 231))

    dt = max(0.0, t - phase_start)
    # 1. Background
    bg_name = active.get("bg")
    if bg_name:
        img = get_bg(bg_name, crop_margin=float(active.get("crop_margin", 0.025)), fallback_hex=active.get("fallback_hex", "#FFF8E7"))
    else:
        img = Image.new("RGB", (W, H), tuple(int(active.get("fallback_hex", "#FFF8E7").lstrip("#")[i:i+2], 16) for i in (0, 2, 4)))

    # 2. Vector Effects / Panels / Map Arrows / Rain / Tide / Fire
    _render_effects(img, active.get("effects", []), t, dt, dur, beats)

    # 3. Animated Sprites (ships, flames, stickers)
    for sp in active.get("sprites", []):
        st = _resolve_t(sp.get("start"), beats, dur, 0.0)
        en = _resolve_t(sp.get("end"), beats, dur, dur + 1.0)
        if not _in_window(t, st, en):
            continue
        sdur = max(0.1, float(sp.get("move_dur", 12.0)))
        frac = min(1.0, max(0.0, (t - st) / sdur))
        x = sp.get("x0", sp.get("x", 640)) + (sp.get("x1", sp.get("x", 640)) - sp.get("x0", sp.get("x", 640))) * frac
        y = sp.get("y0", sp.get("y", 360)) + (sp.get("y1", sp.get("y", 360)) - sp.get("y0", sp.get("y", 360))) * frac
        if sp.get("wobble"):
            x += math.sin(t * 14.0 + sp.get("phase_off", 0.0)) * float(sp["wobble"])
        ang = math.sin(t * 10.0 + sp.get("phase_off", 0.0)) * float(sp.get("angle_amp", 0.0)) + float(sp.get("angle", 0.0))
        paste_sprite(img, sp["file"], x, y, width=sp.get("width", 96), flip=sp.get("flip", False), angle=ang)

    # 4. Characters (HQ Armors + Hats + Lined Silver Beard + Lip-Sync + 180-deg Sword)
    for ch in active.get("characters", []):
        st = _resolve_t(ch.get("start"), beats, dur, 0.0)
        en = _resolve_t(ch.get("end"), beats, dur, dur + 1.0)
        if not _in_window(t, st, en):
            continue
        cx = float(ch["x"])
        cy = float(ch["y"])
        if ch.get("shake"):
            cx += math.sin(dt * float(ch.get("shake_freq", 48.0))) * float(ch["shake"])
        dead_at = ch.get("dead_after")
        dead = bool(ch.get("dead", False)) or (dead_at is not None and t >= _resolve_t(dead_at, beats, dur, dur + 1.0))
        mood = _resolve_mood(ch, t, beats, dur)
        talk = env if _is_talking(ch, t, beats, dur) else 0.0
        paste_hq_character(
            img, cx, cy,
            scale=float(ch.get("scale", 1.15)),
            role=ch.get("role", "host"),
            mood=mood,
            talk=talk,
            facing=int(ch.get("facing", 1)),
            t=t,
            dead=dead,
            show_prop=bool(ch.get("show_prop", True)),
            prop_override=ch.get("prop_override"),
            seated=bool(ch.get("seated", False)),
        )

    # 5. Location / Header Pills
    for pl in active.get("pills", []):
        st = _resolve_t(pl.get("start"), beats, dur, 0.0)
        en = _resolve_t(pl.get("end"), beats, dur, dur + 1.0)
        if not _in_window(t, st, en):
            continue
        draw_label_pill(
            img, pl["x"], pl["y"], pl["text"],
            bg=tuple(pl.get("bg", [255, 248, 220])),
            text_col=tuple(pl.get("text_col", [30, 25, 20])),
            font_size=int(pl.get("font_size", 22))
        )

    # 6. Speech Bubbles
    for bb in active.get("bubbles", []):
        st = _resolve_t(bb.get("start"), beats, dur, 0.0)
        en = _resolve_t(bb.get("end"), beats, dur, dur + 1.0)
        if not _in_window(t, st, en):
            continue
        sc_pop = ease_out_back(min(1.0, (t - st) / 0.25))
        draw_speech_bubble(
            img, bb["x"], bb["y"], bb["text"],
            tail_dir=bb.get("tail_dir", "bottom"),
            bg=tuple(bb.get("bg", [255, 255, 255])),
            text_col=tuple(bb.get("text_col", [20, 20, 25])),
            font_size=int(bb.get("font_size", 23)),
            scale=sc_pop
        )

    # 7. Impact Stamps
    for sm in active.get("stamps", []):
        st = _resolve_t(sm.get("start"), beats, dur, 0.0)
        en = _resolve_t(sm.get("end"), beats, dur, dur + 1.0)
        if not _in_window(t, st, en):
            continue
        sc_pop = ease_out_back(min(1.0, (t - st) / 0.22))
        draw_stamp(
            img, sm["x"], sm["y"], sm["text"],
            color=tuple(sm.get("color", [215, 32, 39])),
            angle=float(sm.get("angle", -8)),
            scale=sc_pop,
            font_size=int(sm.get("font_size", 52))
        )

    # 8. Optional Screen Shake
    shake_amp = 0.0
    for ts in sc.get("screen_shake_at") or []:
        t_sh = _resolve_t(ts, beats, dur, -99.0)
        if t_sh <= t < t_sh + 0.45:
            shake_amp = max(shake_amp, 12.0)
    for ef in active.get("effects", []):
        if ef.get("type") == "screen_shake":
            st = _resolve_t(ef.get("start"), beats, dur, 0.0)
            en = _resolve_t(ef.get("end"), beats, dur, st + float(ef.get("dur", 0.45)))
            if _in_window(t, st, en):
                shake_amp = max(shake_amp, float(ef.get("amp", 12.0)))
    if shake_amp > 0.0:
        ox = int(math.sin(t * 75.0) * shake_amp)
        oy = int(math.cos(t * 63.0) * shake_amp)
        shaken = Image.new("RGB", (W, H), (18, 16, 16))
        shaken.paste(img, (ox, oy))
        img = shaken

    return img


def render_scene_worker(args):
    sc, sdur, env_list, beat_starts, clip_path = args
    sid = sc["id"]
    t0 = time.time()
    nf = int(round(sdur * FPS))
    cmd = [
        "ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{W}x{H}", "-pix_fmt", "rgb24", "-r", str(FPS), "-i", "-",
        "-vf", "scale=1920:1080:flags=lanczos",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p",
        clip_path
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    for f in range(nf):
        rgb = render_scene_data_driven(f / FPS, sdur, float(env_list[min(f, len(env_list) - 1)]), beat_starts, sc)
        proc.stdin.write(rgb.tobytes())
    proc.stdin.close()
    err = proc.stderr.read()
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg {sid} failed: {err.decode('utf-8', errors='replace')}")
    return sid, nf, time.time() - t0


def run_synthetic_benchmark(workers=0):
    """Run an in-memory 120-frame CPU benchmark on a synthetic v6.0 data-driven scene."""
    synth_sc = {
        "id": "BENCH_01",
        "phases": [
            {
                "start": 0.0,
                "end": 10.0,
                "fallback_hex": "#EAD7B7",
                "effects": [
                    {"type": "tide_stakes", "mode": "ebb", "rise_dur": 5.0},
                    {"type": "arrow", "from": [200, 180], "to": [900, 320], "anim_dur": 2.0, "pulse": True},
                ],
                "characters": [
                    {"role": "ngoquyen", "x": 380, "y": 490, "scale": 1.25, "mood": "shout", "talk_windows": "always"},
                    {"role": "tieuich", "x": 880, "y": 500, "scale": 1.15, "mood": "sad", "seated": True},
                ],
                "bubbles": [{"x": 640, "y": 170, "text": "BENCHMARK v6.0", "start": 0.0}],
                "stamps": [{"x": 640, "y": 320, "text": "TURBO!", "start": 0.2}],
            }
        ],
    }
    t0 = time.time()
    for f in range(120):
        render_scene_data_driven(f / FPS, 10.0, 0.65, [0.0], synth_sc)
    dt = time.time() - t0
    fps_speed = 120.0 / max(dt, 1e-6)
    n_workers = workers if workers > 0 else max(1, min(4, os.cpu_count() or 2))
    est_total = (455.0 * FPS) / (fps_speed * n_workers)
    print(
        f"BENCHMARK v6.0 (Data-Driven): 120 frames in {dt:.2f}s ({fps_speed:.1f} fps/core) "
        f"-> Est full render ({n_workers} workers): ~{est_total / 60:.1f} min!"
    )


def _save_qc_sheets(sb, seg_durs, seg_beats, assets_dir, ep_dir, out_dir):
    custom_roles = sb.get("roles") or {}
    init_worker(assets_dir, ep_dir, custom_roles=custom_roles)
    scenes = sb.get("scenes", [])
    n_sc = len(scenes)
    rows = max(3, int(math.ceil(max(1, n_sc) / 4.0)))
    sheet = Image.new("RGB", (426 * 4, 240 * rows), (20, 20, 20))
    for idx, sc in enumerate(scenes):
        dur_sc = seg_durs[idx] if idx < len(seg_durs) else 30.0
        beats_sc = seg_beats[idx] if idx < len(seg_beats) else [0.0]
        st = min(float(sc.get("qc_t", dur_sc * 0.5)), dur_sc * 0.9)
        im = render_scene_data_driven(st, dur_sc, 0.72, beats_sc, sc).resize((426, 240), Image.LANCZOS)
        sheet.paste(im, ((idx % 4) * 426, (idx // 4) * 240))
    qc_generic = os.path.join(out_dir, "qc_scenes.png")
    qc_numbered = os.path.join(out_dir, f"qc_{n_sc}scenes.png")
    sheet.save(qc_generic)
    if qc_numbered != qc_generic:
        shutil.copyfile(qc_generic, qc_numbered)
    if n_sc == 16:
        shutil.copyfile(qc_generic, os.path.join(out_dir, "qc_12scenes.png"))
    print(f"[QC] Đã xuất {qc_generic} và {qc_numbered}")
    return qc_generic


def main(argv=None):
    args = parse_args(argv)
    if args.test_bench:
        run_synthetic_benchmark(workers=args.workers)
        return

    qc_only = args.qc_only or os.environ.get("QC_ONLY") == "1"
    t_start = time.time()
    dirs = resolve_dirs(carton_dir=args.carton_dir, ep_name=args.ep_name)
    ep_dir, audio_dir, sfx_root, assets_dir, out_dir = (
        dirs["EP_DIR"], dirs["AUDIO_DIR"], dirs["SFX_ROOT"], dirs["ASSETS_DIR"], dirs["OUT_DIR"]
    )
    with open(os.path.join(ep_dir, "storyboard.json"), "r", encoding="utf-8") as f:
        sb = json.load(f)

    locale = sb.get("locale", "vi")
    custom_roles = sb.get("roles") or {}

    if qc_only:
        seg_durs_qc, seg_beats_qc = [], []
        for sc in sb["scenes"]:
            af_list = sc["audio"] if isinstance(sc["audio"], list) else [sc["audio"]]
            parts = [load_audio_any(resolve_audio_path(audio_dir, af), norm_peak=0.88) for af in af_list]
            b_starts, acc = [], 0.0
            for pt in parts:
                b_starts.append(acc)
                acc += len(pt) / SR
            seg_beats_qc.append(b_starts)
            seg_durs_qc.append(max(1.0, acc if acc > 0 else float(sc.get("dur", 30.0))))
        _save_qc_sheets(sb, seg_durs_qc, seg_beats_qc, assets_dir, ep_dir, out_dir)
        print(f"[QC-ONLY] Hoàn tất trong {time.time() - t_start:.1f}s")
        return

    # 1. Build master audio track + exact beat_starts per scene!
    seg_audios, seg_envs, seg_durs, seg_beats, offsets = [], [], [], [], []
    cur_t, gap = 0.0, 0.18
    mute_ranges = []
    for sc in sb["scenes"]:
        af_list = sc["audio"] if isinstance(sc["audio"], list) else [sc["audio"]]
        parts = [load_audio_any(resolve_audio_path(audio_dir, af), norm_peak=0.88) for af in af_list]
        b_starts = []
        acc = 0.0
        for pt in parts:
            b_starts.append(acc)
            acc += len(pt) / SR
        joined = np.concatenate(parts) if len(parts) > 1 else parts[0]
        seg_audios.append(joined)
        seg_beats.append(b_starts)
        d = len(joined) / SR
        seg_durs.append(d)
        seg_envs.append(compute_envelope(joined, FPS).tolist())
        offsets.append(cur_t)
        for mr in sc.get("bgm_mute", []):
            m0 = _resolve_t(mr[0], b_starts, d, 0.0)
            m1 = _resolve_t(mr[1], b_starts, d, d)
            mute_ranges.append((cur_t + m0, cur_t + m1))
        cur_t += d + gap

    total_dur = cur_t + 0.5
    n_master = int(math.ceil(total_dur * SR))
    master = np.zeros(n_master, dtype=np.float32)
    master += make_subtle_bgm(total_dur, mute_ranges, n_samples=n_master)

    for idx, sc in enumerate(sb["scenes"]):
        off = offsets[idx]
        b_starts = seg_beats[idx]
        d = seg_durs[idx]
        mix_sfx(master, seg_audios[idx], off)
        for fo in sc.get("foley", []):
            p = resolve_foley_path(sfx_root, assets_dir, fo["file"], locale=locale)
            at_t = _resolve_t(fo.get("at"), b_starts, d, 0.0)
            mix_sfx(master, load_audio_any(p, norm_peak=fo.get("vol", 0.58)), off + at_t)
        for sx in sc.get("sfx", []):
            p = resolve_sfx_path(sfx_root, ep_dir, sx["file"])
            at_t = _resolve_t(sx.get("at"), b_starts, d, 0.0)
            mix_sfx(master, load_audio_any(p, norm_peak=sx.get("vol", 0.42)), off + at_t)
        for bt in sc.get("bleep_at", []):
            mix_sfx(master, sfx_bleep(), off + _resolve_t(bt, b_starts, d, 0.0))

    master = np.tanh(master * 0.95) * 0.95
    tmp_dir = os.path.join(tempfile.gettempdir(), f"cartoon_tmp_{sb['episode_id']}")
    os.makedirs(tmp_dir, exist_ok=True)
    master_wav = os.path.join(tmp_dir, "master.wav")
    with wave.open(master_wav, "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(SR)
        wf.writeframes((master * 32767).astype(np.int16).tobytes())

    # 2. Parallel render all scenes across CPU cores!
    workers = args.workers if args.workers > 0 else max(1, min(4, os.cpu_count() or 2))
    n_sc = len(sb["scenes"])
    print(f"[TURBO v6.0 UNIVERSAL DATA-DRIVEN] Render song song {n_sc} cảnh ({total_dur/60:.1f} phút) với {workers} luồng CPU @ {FPS}fps -> upscale 1080p...")
    jobs, clip_paths = [], []
    for idx, sc in enumerate(sb["scenes"]):
        cp = os.path.join(tmp_dir, f"{sc['id']}.mp4")
        clip_paths.append(cp)
        jobs.append((sc, seg_durs[idx] + gap, seg_envs[idx], seg_beats[idx], cp))

    with ProcessPoolExecutor(
        max_workers=workers,
        initializer=init_worker,
        initargs=(assets_dir, ep_dir, custom_roles),
    ) as ex:
        for sid, nf, dt in ex.map(render_scene_worker, jobs):
            print(f"  ✓ Xong {sid} ({nf} frames) trong {dt:.1f}s")

    # 3. Instant FFmpeg concat + audio mux!
    concat_txt = os.path.join(tmp_dir, "concat.txt")
    with open(concat_txt, "w", encoding="utf-8") as f:
        for cp in clip_paths:
            norm_cp = cp.replace("\\", "/")
            f.write(f"file '{norm_cp}'\n")
    out_mp4 = os.path.join(out_dir, f"{sb['episode_id']}_1080p_turbo.mp4")
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt,
        "-i", master_wav, "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart", "-shortest", out_mp4
    ], check=True)
    print(f"\nHOÀN TẤT TOÀN BỘ VIDEO 1080p TRONG {(time.time()-t_start)/60:.1f} PHÚT -> {out_mp4}")

    # 4. Generate dynamic 4-column QC contact sheet from storyboard.json!
    try:
        _save_qc_sheets(sb, seg_durs, seg_beats, assets_dir, ep_dir, out_dir)
    except Exception as e:
        print("[QC NOTE]", e)

    # 5. Auto-cut 3-5 viral 9:16 Shorts directly to out_dir/Shorts/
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

    if os.environ.get("CI_HEADLESS") == "1":
        return

    if os.path.exists("/content/drive/MyDrive"):
        try:
            md = os.path.join("/content/drive/MyDrive", os.path.basename(out_mp4))
            shutil.copyfile(out_mp4, md)
            print(f"[SAVED TO MYDRIVE] {md}")
        except Exception as e:
            print("[NOTE] Video đã lưu ở:", out_mp4, "|", e)


if __name__ == "__main__":
    main()
