import os
import sys
import json
import re
from pathlib import Path
import math
import time
import wave
import hashlib
import shutil
import subprocess
from concurrent.futures import ProcessPoolExecutor
import numpy as np
import cairo
from PIL import Image, ImageDraw, ImageFont, ImageEnhance

# ==============================================================================
# SỬ VIỆT CARTOON ENGINE v7.0 CINEMA 2.5D + SCENE CACHE — Phòng Lab Tám Chuyện
# Nâng cấp từ v6.0 (100% tương thích ngược với storyboard.json v6.0):
# - Virtual 2.5D Camera: zoom, pan (cx, cy), instant punch-in cut, camera_shake,
#   multi-keyframe camera_timeline (easing: linear / ease_out / ease_in_out / cut)
# - Dynamic Character Motion (Depth Walk): motion {from, to, start, dur, ease,
#   arc, walk_bob} & multi-waypoint paths; auto-scale depth, auto-facing flip,
#   elastic pose-swap pop, foreground depth dimming (fg_dim)
# - Thanh Pahm x Tuấn Tiền Tỉ Auto-Acting: per-character desynced natural blink,
#   subtle eye dart, audio-driven head tilt/nod, new moods (deadpan, skeptic,
#   heroic, shock)
# - Scene-Level MD5 Cache (_scene_cache/): sửa 1 scene chỉ render lại đúng
#   scene đó (~5-10s), ghép concat -c copy tức thì (~2s)!
# - CLI Flags: --scenes S01,S05 | --no-cache | --qc-grid | --test-bench
# - Scene Ambience Loop support (Share_SFX_Cartoon/water_nature_weather/...)
# ==============================================================================

ENGINE_CACHE_VER = "v7.2-native-9x16"
NATIVE_9X16 = True
SRC_W_16X9, SRC_H_16X9 = 1280.0, 720.0
MAX_SHORT_DUR = float(os.environ.get("MAX_DUR_S", "58"))
TEST_MODE = "--test-bench" in sys.argv
NO_CACHE = "--no-cache" in sys.argv
QC_GRID = ("--qc-grid" in sys.argv) or (os.environ.get("QC_GRID", "1") == "1")
W, H = 720, 1280
FPS = 15
SR = 24000

def _parse_only_scenes():
    for idx, arg in enumerate(sys.argv):
        if arg == "--scenes" and idx + 1 < len(sys.argv):
            return {s.strip() for s in sys.argv[idx + 1].split(",") if s.strip()}
        if arg.startswith("--scenes="):
            return {s.strip() for s in arg.split("=", 1)[1].split(",") if s.strip()}
    env_sc = os.environ.get("ONLY_SCENES", "").strip()
    if env_sc:
        return {s.strip() for s in env_sc.split(",") if s.strip()}
    return set()

ONLY_SCENES = _parse_only_scenes()

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]
FONT_BOLD = next((f for f in FONT_CANDIDATES if os.path.exists(f)), FONT_CANDIDATES[0])
_FONT_CACHE = {}

def get_font(size):
    sz = max(10, int(size))
    if sz not in _FONT_CACHE:
        _FONT_CACHE[sz] = ImageFont.truetype(FONT_BOLD, sz)
    return _FONT_CACHE[sz]

# ---- Global Path Resolver (Giữ nguyên 100% cấu trúc thư mục hiện tại) ----
def resolve_dirs():
    ep_name = os.environ.get("EP_NAME", "Ep01_Bach_Dang_938_v7")
    carton_dir = os.environ.get("CARTON_DIR", "").strip()
    if not carton_dir or not os.path.exists(os.path.join(carton_dir, ep_name, "storyboard.json")):
        raise FileNotFoundError(
            f"Missing {ep_name}/storyboard.json inside CARTON_DIR='{carton_dir}'. "
            "Sync episode assets via rclone before running."
        )
    ep_dir = os.path.join(carton_dir, ep_name)
    base_ep = re.sub(r"_v\d+$", "", ep_name)
    audio_dir = ep_dir
    if not any(Path(ep_dir).glob("*.wav")) and not (Path(ep_dir) / "voice").is_dir():
        alt = os.path.join(carton_dir, base_ep)
        if os.path.isdir(alt):
            audio_dir = alt
    out_dir = os.path.join(ep_dir, "output", "Shorts_9x16_Native")
    os.makedirs(out_dir, exist_ok=True)
    return {
        "EP_DIR": ep_dir,
        "AUDIO_DIR": audio_dir,
        "SFX_ROOT": os.path.join(carton_dir, "Share_SFX_Cartoon"),
        "ASSETS_DIR": carton_dir,
        "OUT_DIR": out_dir,
    }

# ---- Per-Worker Asset Caches ----
_ASSETS_DIR = ""
_EP_DIR = ""
_BG_CACHE = {}
_SPRITE_RAW_CACHE = {}
_SPRITE_SIZE_CACHE = {}
_ASSET_SEARCH_SUBS = [
    "",
    "assets",
    "Ep01_Bach_Dang_938",
    "Ep01_Bach_Dang_938/assets",
    "Share_Core/pictures/backgrounds",
    "Share_Core/pictures/armors",
    "Share_Core/pictures/hats",
    "Share_Core/pictures/heads",
    "Share_Core/pictures/props",
    "Share_Core/pictures/scenery",
    "Share_Core/pictures/stickers",
    "demo_03_bach_dang_studio",
    "demo_02_bach_dang_bo_doi",
]

def init_worker(assets_dir, ep_dir):
    global _ASSETS_DIR, _EP_DIR
    _ASSETS_DIR = assets_dir
    _EP_DIR = ep_dir

def find_asset_optional(filename):
    if not filename:
        return None
    for sub in ("", "assets"):
        p2 = os.path.join(_EP_DIR, sub, filename) if sub else os.path.join(_EP_DIR, filename)
        if os.path.exists(p2):
            return p2
    for sub in _ASSET_SEARCH_SUBS:
        p = os.path.join(_ASSETS_DIR, sub, filename) if sub else os.path.join(_ASSETS_DIR, filename)
        if os.path.exists(p):
            return p
    return None

def get_bg(filename, crop_margin=0.025, fallback_hex="#FFF8E7", pan_norm=0.5):
    """Native 9:16 full-height background (0% black bars, 0% blur letterbox)."""
    cache_key = (filename, round(crop_margin, 4), fallback_hex)
    if cache_key not in _BG_CACHE:
        p = find_asset_optional(filename)
        if p:
            im = Image.open(p).convert("RGB")
            iw, ih = im.size
            if crop_margin > 0:
                mx, my = int(iw * crop_margin), int(ih * crop_margin)
                im = im.crop((mx, my, iw - mx, ih - my))
                iw, ih = im.size
            # Scale so height fills 100% of H=1280 while keeping exact aspect ratio
            scale_h = H / float(max(1, ih))
            new_w = max(W, int(round(iw * scale_h)))
            im = im.resize((new_w, H), Image.LANCZOS)
            _BG_CACHE[cache_key] = im
        else:
            r, g, b = [int(v * 255) for v in hex_rgb(fallback_hex)]
            _BG_CACHE[cache_key] = Image.new("RGB", (W, H), (r, g, b))
    pano = _BG_CACHE[cache_key]
    pw = pano.width
    if pw <= W:
        return pano.copy()
    u = max(0.0, min(1.0, float(pan_norm)))
    x0 = int(round((pw - W) * u))
    return pano.crop((x0, 0, x0 + W, H)).copy()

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

def paste_sprite(rgb_img, filename, cx, cy, width=None, height=None, flip=False, angle=0.0, dim=1.0):
    raw = get_sprite_raw(filename)
    if raw is None:
        return False
    rw, rh = raw.size
    if width is not None:
        tw = max(8, int(round(width / 2.0) * 2))
        th = max(8, int(rh * (tw / rw)))
    elif height is not None:
        th = max(8, int(round(height / 2.0) * 2))
        tw = max(8, int(rw * (th / rh)))
    else:
        tw, th = rw, rh
    ang_q = int(round(angle / 2.0) * 2) if abs(angle) > 1.0 else 0
    dim_q = round(dim, 2)
    key = (filename, tw, th, bool(flip), ang_q, dim_q)
    if key not in _SPRITE_SIZE_CACHE:
        im = raw.resize((tw, th), Image.LANCZOS)
        if flip:
            im = im.transpose(Image.FLIP_LEFT_RIGHT)
        if ang_q != 0:
            im = im.rotate(ang_q, resample=Image.BICUBIC, expand=True)
        if dim_q < 0.99:
            r, g, b, a = im.split()
            rgb = ImageEnhance.Brightness(Image.merge("RGB", (r, g, b))).enhance(dim_q)
            im = Image.merge("RGBA", (*rgb.split(), a))
        if len(_SPRITE_SIZE_CACHE) > 800:
            _SPRITE_SIZE_CACHE.clear()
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

def make_subtle_bgm(total_dur, mute_ranges):
    n = int(SR * total_dur)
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
            tt = np.arange(nl) / SR
            bgm[i0:i0+nl] += (np.sin(2 * np.pi * freq * tt) + 0.22 * np.sin(4 * np.pi * freq * tt)) * np.exp(-tt * 14.0) * (1 - np.exp(-tt * 200)) * amp
        t_bar += bar_dur
    bgm *= 0.055
    for m0, m1 in mute_ranges:
        bgm[max(0, int(m0 * SR)) : min(n, int(m1 * SR))] *= 0.03
    return bgm

def mix_sfx(track, sfx, t_sec):
    if len(sfx) == 0: return
    i0 = int(t_sec * SR)
    if i0 < 0 or i0 >= len(track): return
    i1 = min(len(track), i0 + len(sfx))
    track[i0:i1] += sfx[:i1 - i0]

def mix_ambience_loop(track, amb, t_start, dur, fade=0.6):
    if len(amb) == 0 or dur <= 0:
        return
    need = int(dur * SR)
    reps = int(math.ceil(need / len(amb)))
    looped = np.tile(amb, reps)[:need].copy()
    fn = min(int(fade * SR), need // 3)
    if fn > 1:
        looped[:fn] *= np.linspace(0.0, 1.0, fn, dtype=np.float32)
        looped[-fn:] *= np.linspace(1.0, 0.0, fn, dtype=np.float32)
    mix_sfx(track, looped, t_start)

# ---- Easing & Drawing Primitives ----
def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i+2], 16) / 255.0 for i in (0, 2, 4))

def ease_out_back(x):
    x = max(0.0, min(1.0, x))
    return 1 + 2.70158 * ((x - 1) ** 3) + 1.70158 * ((x - 1) ** 2)

def ease_out_cubic(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3

def ease_in_out_cubic(x):
    x = max(0.0, min(1.0, x))
    return 4 * x * x * x if x < 0.5 else 1 - ((-2 * x + 2) ** 3) / 2

def apply_ease(x, mode="ease_out"):
    x = max(0.0, min(1.0, x))
    if mode == "linear":
        return x
    if mode == "cut":
        return 1.0 if x >= 1.0 else 0.0
    if mode == "ease_in_out":
        return ease_in_out_cubic(x)
    if mode in ("overshoot", "ease_out_back"):
        return ease_out_back(x)
    return ease_out_cubic(x)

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

# ==============================================================================
# HQ MODULAR PUPPET ENGINE v7.0 — THANH PAHM x TUẤN TIỀN TỈ AUTO-ACTING
# - Desynced per-role blinking + subtle eye dart when listening
# - Audio-driven head tilt/nod + elastic pose-swap pop
# - New expressive moods: deadpan, skeptic, heroic, shock
# - 2.5D walk_bob + depth scale + optional foreground dimming (fg_dim)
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
    ctx.save()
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

    ctx.set_line_width(2.2)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_source_rgba(0.50, 0.53, 0.58, 0.85)
    for sx, ex, ey in [(-16, -10, 42), (-7, -4, 52), (0, 0, 56), (7, 4, 52), (16, 10, 42)]:
        ctx.move_to(sx, 6)
        ctx.curve_to(sx * 0.9, 26, ex * 1.1, ey - 10, ex, ey)
        ctx.stroke()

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
    elif mood == "shock" and talk <= 0.15:
        ch.save(); ch.translate(0, y_center + 1)
        ch.arc(0, 0, 9.0, 0, 2 * math.pi)
        ch.set_source_rgb(0.55, 0.10, 0.15); ch.fill_preserve()
        ch.set_line_width(3.4); ch.set_source_rgb(0.08, 0.08, 0.1); ch.stroke(); ch.restore()
    elif talk > 0.10 or mood in ("panic", "shout"):
        mh = max(10, open_h) if mood in ("panic", "shout") else open_h
        ch.save(); ch.translate(0, y_center); ch.scale(1.0, mh / 14.0); ch.arc(0, 0, 12.5, 0, 2 * math.pi)
        ch.set_source_rgb(0.58, 0.12, 0.16); ch.fill_preserve()
        if mh > 11:
            ch.set_source_rgb(0.90, 0.42, 0.46)
            ch.arc(0, 4.5, 6.5, 0, math.pi); ch.fill()
        ch.set_line_width(3.2); ch.set_source_rgb(0.08, 0.08, 0.1); ch.arc(0, 0, 12.5, 0, 2 * math.pi); ch.stroke(); ch.restore()
    elif mood in ("deadpan", "skeptic"):
        ch.set_line_width(3.8); ch.set_source_rgb(0.08, 0.08, 0.1)
        ch.move_to(-11, y_center + 2); ch.line_to(11, y_center + (0 if mood == "deadpan" else -2)); ch.stroke()
    elif mood == "heroic":
        ch.set_line_width(3.8); ch.set_source_rgb(0.08, 0.08, 0.1)
        ch.move_to(-10, y_center + 2); ch.curve_to(-4, y_center + 4, 4, y_center + 4, 10, y_center + 1); ch.stroke()
    elif mood == "sad":
        ch.set_line_width(4); ch.set_source_rgb(0.08, 0.08, 0.1); ch.arc(0, y_center + 10, 10, 1.15 * math.pi, 1.85 * math.pi); ch.stroke()
    else:
        ch.set_line_width(3.8); ch.set_source_rgb(0.08, 0.08, 0.1); ch.arc(0, y_center - 3, 11, 0.15 * math.pi, 0.85 * math.pi); ch.stroke()

def paste_hq_character(
    rgb_img, cx, cy, scale=1.0, role="ngoquyen", mood="smug", talk=0.0,
    facing=1, t=0.0, dead=False, prop_override=None, show_prop=True,
    seated=False, walking=False, tilt_deg=0.0, fg_dim=1.0, role_seed=0
):
    spec = ROLE_SPEC.get(role, ROLE_SPEC["ngoquyen"])
    talk_bounce = -abs(math.sin(t * 14.0)) * (3.5 if seated else 6.5) * min(1.0, talk * 1.5) if not dead else 0.0
    walk_bounce = -abs(math.sin(t * 11.0 + role_seed)) * 10.0 * scale if (walking and not dead and not seated) else 0.0
    by = cy + talk_bounce + walk_bounce
    flip = (facing < 0)

    # Subtle audio-driven head nod & tilt (gives Thanh Pahm puppet life!)
    head_tilt_rad = math.radians(
        tilt_deg + (math.sin(t * 9.5 + role_seed) * 3.8 * min(1.0, talk * 1.6) if not dead else 0.0)
    )
    head_nod_y = -2.5 * min(1.0, talk * 1.4) if not dead else 0.0

    # 1) Ground shadow + animated noodle legs & arms (Cairo)
    surf, ctx = new_cairo()
    ctx.save()
    ctx.translate(cx, by); ctx.scale(scale * facing, scale)
    if not dead and not seated:
        ctx.set_source_rgba(0, 0, 0, 0.24)
        ctx.save(); ctx.translate(0, 128 - (walk_bounce / max(0.2, scale))); ctx.scale(1.0, 0.22); ctx.arc(0, 0, 58, 0, 2 * math.pi); ctx.fill(); ctx.restore()

    walk_sw = 0.0
    if not dead and not seated:
        if walking:
            walk_sw = math.sin(t * 11.0 + role_seed) * 14.0
        elif mood in ("shout", "panic"):
            walk_sw = math.sin(t * 10.0) * 6.0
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
    elif mood in ("panic", "shock"):
        w = math.sin(t * 28.0) * (14.0 if mood == "panic" else 4.0)
        hand_x, hand_y = 84, -18 + w
        ctx.move_to(36, 42); ctx.line_to(hand_x, hand_y); ctx.stroke()
        ctx.move_to(-36, 42); ctx.line_to(-84, -18 - w); ctx.stroke()
    elif mood == "shout":
        hand_x, hand_y = 88, -12 + math.sin(t * 14.0) * 6.0
        ctx.move_to(36, 42); ctx.line_to(hand_x, hand_y); ctx.stroke()
        ctx.move_to(-36, 42); ctx.line_to(-70, 68); ctx.stroke()
    elif mood == "heroic":
        hand_x, hand_y = 78, 30
        ctx.move_to(36, 42); ctx.line_to(hand_x, hand_y); ctx.stroke()
        ctx.move_to(-36, 42); ctx.line_to(-52, 74); ctx.stroke()
    elif mood in ("deadpan", "skeptic"):
        hand_x, hand_y = 58, 72
        ctx.move_to(36, 46); ctx.line_to(hand_x, hand_y); ctx.stroke()
        ctx.move_to(-36, 46); ctx.line_to(-58, 72); ctx.stroke()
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
    armor_ok = paste_sprite(rgb_img, spec["armor"], cx, by + 64 * scale, width=116 * scale, flip=flip, angle=tilt_deg * 0.5, dim=fg_dim)
    if not armor_ok:
        s2, c2 = new_cairo()
        c2.translate(cx, by); c2.scale(scale * facing, scale)
        draw_rounded_rect(c2, -46, 18, 92, 92, 24)
        c2.set_source_rgb(*[v * fg_dim for v in hex_rgb(spec["fallback"])]); c2.fill_preserve()
        c2.set_line_width(5.5); c2.set_source_rgb(0.08, 0.08, 0.1); c2.stroke()
        overlay_cairo_on_rgb(rgb_img, s2)

    # 3) Animated Cartoon Head + Desynced Blink + Eye Dart + Eyebrows (Cairo)
    sh, ch = new_cairo()
    ch.save()
    ch.translate(cx, by + head_nod_y * scale); ch.scale(scale * facing, scale)
    ch.rotate(head_tilt_rad)
    skin_col = [v * fg_dim for v in hex_rgb(spec["skin"])]
    ch.set_line_width(5.8); ch.arc(0, -30, 46, 0, 2 * math.pi)
    ch.set_source_rgb(*skin_col); ch.fill_preserve(); ch.set_source_rgb(0.08, 0.08, 0.1); ch.stroke()
    ch.set_source_rgba(0.95, 0.45, 0.45, 0.28)
    ch.arc(-25, -18, 7, 0, 2 * math.pi); ch.arc(25, -18, 7, 0, 2 * math.pi); ch.fill()

    # Desynced per-character natural blink (every ~3.3s–4.6s) + subtle eye dart
    blink_period = 3.3 + (role_seed % 13) * 0.11
    blink_phase = (t + (role_seed % 7) * 0.47) % blink_period
    blink = (blink_phase < 0.14) and not dead and mood not in ("panic", "shock")
    eye_dart_x = 2.4 if (mood == "skeptic" or (talk < 0.08 and int((t + role_seed) / 2.6) % 3 == 1)) else 0.0

    ch.set_source_rgb(0.08, 0.08, 0.1)
    if dead:
        ch.set_line_width(4.5)
        for ex in [-16, 16]:
            ch.move_to(ex - 7, -40); ch.line_to(ex + 7, -26); ch.move_to(ex + 7, -40); ch.line_to(ex - 7, -26); ch.stroke()
    elif mood in ("panic", "shock"):
        for ex in [-16, 16]:
            ch.set_source_rgb(1, 1, 1); ch.arc(ex, -34, 12.5, 0, 2 * math.pi); ch.fill_preserve()
            ch.set_line_width(3.5); ch.set_source_rgb(0.08, 0.08, 0.1); ch.stroke()
            jit = math.sin(t * 30) * 1.5 if mood == "panic" else 0.0
            ch.arc(ex + jit, -34, 3.0, 0, 2 * math.pi); ch.fill()
    elif blink:
        ch.set_line_width(4)
        for ex in [-16, 16]:
            ch.move_to(ex - 7, -34); ch.line_to(ex + 7, -34); ch.stroke()
    elif mood == "deadpan":
        # Classic Thanh Pahm half-lidded unimpressed eyes
        for ex in [-16, 16]:
            ch.arc(ex + eye_dart_x, -32, 5.2, 0, math.pi); ch.fill()
            ch.set_line_width(3.6)
            ch.move_to(ex - 8, -33); ch.line_to(ex + 8, -33); ch.stroke()
    else:
        for ex in [-16, 16]:
            ch.arc(ex + eye_dart_x, -34, 5.8, 0, 2 * math.pi); ch.fill()
            ch.set_source_rgb(1, 1, 1); ch.arc(ex + eye_dart_x + 2, -36, 2.0, 0, 2 * math.pi); ch.fill()
            ch.set_source_rgb(0.08, 0.08, 0.1)

    # Eyebrows
    ch.set_line_width(4.4); ch.set_line_cap(cairo.LINE_CAP_ROUND); ch.set_source_rgb(0.08, 0.08, 0.1)
    if mood in ("smug", "pointing"):
        ch.move_to(-26, -48); ch.line_to(-7, -44); ch.stroke(); ch.move_to(7, -44); ch.line_to(26, -50); ch.stroke()
    elif mood in ("panic", "sad", "shock"):
        ch.move_to(-26, -48); ch.line_to(-7, -54); ch.stroke(); ch.move_to(7, -54); ch.line_to(26, -48); ch.stroke()
    elif mood in ("shout", "heroic"):
        ch.move_to(-26, -52); ch.line_to(-6, -44); ch.stroke(); ch.move_to(6, -44); ch.line_to(26, -52); ch.stroke()
    elif mood == "deadpan":
        ch.move_to(-26, -45); ch.line_to(-7, -45); ch.stroke(); ch.move_to(7, -45); ch.line_to(26, -45); ch.stroke()
    elif mood == "skeptic":
        ch.move_to(-26, -45); ch.line_to(-7, -44); ch.stroke(); ch.move_to(7, -52); ch.line_to(26, -55); ch.stroke()

    if spec.get("beard_style") == "silver":
        draw_lined_silver_beard(ch)
        draw_animated_mouth(ch, mood, talk, dead, y_center=-6)
    ch.restore()
    overlay_cairo_on_rgb(rgb_img, sh)

    # 4) Non-silver Beard PNG overlay
    if spec.get("beard"):
        paste_sprite(rgb_img, spec["beard"], cx, by + (head_nod_y - 6) * scale, width=66 * scale, flip=flip, dim=fg_dim)

    if spec.get("beard_style") != "silver":
        sm, cm = new_cairo()
        cm.save(); cm.translate(cx, by + head_nod_y * scale); cm.scale(scale * facing, scale); cm.rotate(head_tilt_rad)
        draw_animated_mouth(cm, mood, talk, dead, y_center=-8)
        cm.restore()
        overlay_cairo_on_rgb(rgb_img, sm)

    if spec.get("glasses"):
        paste_sprite(rgb_img, spec["glasses"], cx, by + (head_nod_y - 34) * scale, width=66 * scale, flip=flip, dim=fg_dim)

    # 5) HQ Hat PNG on top of head
    hat_file = spec.get("hat")
    if hat_file:
        is_tall = ("mu_tuong_viet" in hat_file or "binh_thien" in hat_file or "quan_tong" in hat_file or "quan_nguyen" in hat_file)
        hat_w = 124 * scale if ("non_la" in hat_file or "binh_thien" in hat_file or "canh_chuon" in hat_file) else 104 * scale
        hat_y = by + head_nod_y * scale - (104 * scale if is_tall else 86 * scale)
        paste_sprite(rgb_img, hat_file, cx, hat_y, width=hat_w, flip=flip, angle=math.degrees(head_tilt_rad) * 0.6, dim=fg_dim)

    # 6) HQ Prop PNG in hand — 180-deg rotation for sword
    prop_file = prop_override if prop_override is not None else (spec.get("prop") if show_prop else None)
    if prop_file and prop_file != "bonk_stick" and not dead:
        px = cx + hand_x * scale * facing
        py = by + hand_y * scale
        is_sword = ("kiem" in prop_file)
        pw = 96 * scale if ("giao" in prop_file or "co_" in prop_file or "coc_" in prop_file or is_sword) else 66 * scale
        if is_sword:
            base_ang = 180 + (12 * facing if mood == "shout" else 0)
            paste_sprite(rgb_img, prop_file, px + 18 * scale * facing, py - 24 * scale, width=pw, flip=flip, angle=base_ang, dim=fg_dim)
        else:
            paste_sprite(rgb_img, prop_file, px, py - 10 * scale, width=pw, flip=flip, angle=(12 * facing if mood == "shout" else 0), dim=fg_dim)


def draw_bonk_stick_overlay(rgb_img, cx, cy, scale, facing, t, swing_times):
    """Draws a crisp cartoon wooden bonk stick in hand with snappy downward swing + speed arcs."""
    sw_angle = -28.0  # resting angle (slightly raised)
    speed_arc = 0.0
    for st in (swing_times or []):
        dt_s = t - st
        if -0.20 <= dt_s < 0.0:
            # Wind-up anticipation (raise high)
            u = (dt_s + 0.20) / 0.20
            sw_angle = -28.0 - 52.0 * math.sin(u * math.pi * 0.5)
        elif 0.0 <= dt_s < 0.14:
            # Fast downward WHACK!
            u = dt_s / 0.14
            sw_angle = -80.0 + 135.0 * (1.0 - (1.0 - u) ** 3)
            speed_arc = max(0.0, 1.0 - u)
        elif 0.14 <= dt_s < 0.45:
            # Elastic return
            u = (dt_s - 0.14) / 0.31
            sw_angle = 55.0 + (-28.0 - 55.0) * (1.0 - (1.0 - u) ** 2)

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    ctx = cairo.Context(surf)
    ctx.save()
    hx = cx + 42 * scale * facing
    hy = cy - 42 * scale
    ctx.translate(hx, hy)
    if facing < 0:
        ctx.scale(-1, 1)

    # Motion blur speed lines on whack
    if speed_arc > 0.05:
        ctx.save()
        ctx.set_source_rgba(1.0, 0.96, 0.72, 0.85 * speed_arc)
        ctx.set_line_width(5 * scale)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        for r_off in (78, 102, 122):
            ctx.arc(0, 0, r_off * scale, math.radians(-85), math.radians(38))
            ctx.stroke()
        ctx.restore()

    ctx.rotate(math.radians(sw_angle))
    # Wooden bat / club silhouette (tapered handle -> thick bonk head)
    L = 132 * scale
    ctx.move_to(-6 * scale, -7 * scale)
    ctx.line_to(L, -15 * scale)
    ctx.arc(L, 0, 15 * scale, -math.pi / 2, math.pi / 2)
    ctx.line_to(-6 * scale, 7 * scale)
    ctx.close_path()
    ctx.set_source_rgb(0.68, 0.42, 0.18)
    ctx.fill_preserve()
    ctx.set_source_rgb(0.14, 0.08, 0.04)
    ctx.set_line_width(3.5 * scale)
    ctx.stroke()

    # Wood highlight stripe + red grip tape
    ctx.set_source_rgba(0.92, 0.72, 0.42, 0.7)
    ctx.set_line_width(4.0 * scale)
    ctx.move_to(26 * scale, -5 * scale); ctx.line_to(L - 10 * scale, -8 * scale); ctx.stroke()
    ctx.set_source_rgb(0.82, 0.16, 0.16)
    ctx.rectangle(-4 * scale, -7 * scale, 26 * scale, 14 * scale); ctx.fill()
    ctx.restore()

    rgba = Image.frombuffer("RGBA", (W, H), surf.get_data(), "raw", "BGRA", 0, 1)
    rgb_img.paste(rgba, (0, 0), rgba)

def draw_bonked_head_fx(rgb_img, cx, cy, scale, t, bonked_times):
    """Draws cartoon red bump (cục u), orbiting yellow stars, and BỐP! impact burst on bonked victim."""
    active_age = None
    for bt in (bonked_times or []):
        age = t - bt
        if 0.0 <= age <= 5.5:
            if active_age is None or age < active_age:
                active_age = age
    if active_age is None:
        return

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    ctx = cairo.Context(surf)
    top_y = cy - 155 * scale

    # 1) Throbbing red cartoon bump ("cục u sưng vù")
    pulse = 1.0 + 0.14 * math.sin(active_age * 16.0)
    br = 16.0 * scale * pulse
    ctx.save()
    ctx.translate(cx + 8 * scale, top_y - 4 * scale)
    ctx.set_source_rgb(0.92, 0.22, 0.20)
    ctx.arc(0, 0, br, 0, 2 * math.pi)
    ctx.fill_preserve()
    ctx.set_source_rgb(0.22, 0.04, 0.04)
    ctx.set_line_width(3.0 * scale)
    ctx.stroke()
    # Glossy white highlight on bump
    ctx.set_source_rgba(1.0, 0.85, 0.85, 0.9)
    ctx.arc(-br * 0.3, -br * 0.3, br * 0.28, 0, 2 * math.pi); ctx.fill()
    ctx.restore()

    # 2) 3 Orbiting golden stars around head
    for i in range(3):
        ang = active_age * 5.2 + i * (2.0 * math.pi / 3.0)
        sx = cx + math.cos(ang) * 56 * scale
        sy = top_y - 16 * scale + math.sin(ang) * 16 * scale
        sr = (11.0 if math.sin(ang) > 0 else 8.0) * scale
        ctx.save()
        ctx.translate(sx, sy)
        ctx.rotate(active_age * 4.0 + i)
        for k in range(10):
            r = sr if k % 2 == 0 else sr * 0.45
            a = k * math.pi / 5.0 - math.pi / 2.0
            if k == 0: ctx.move_to(math.cos(a) * r, math.sin(a) * r)
            else: ctx.line_to(math.cos(a) * r, math.sin(a) * r)
        ctx.close_path()
        ctx.set_source_rgb(1.0, 0.84, 0.12)
        ctx.fill_preserve()
        ctx.set_source_rgb(0.20, 0.12, 0.0)
        ctx.set_line_width(2.0 * scale)
        ctx.stroke()
        ctx.restore()

    # 3) Instant comic starburst "BỐP!" for first 0.42s
    if active_age < 0.42:
        pop = 0.75 + 0.45 * math.sin((active_age / 0.42) * math.pi)
        ctx.save()
        ctx.translate(cx, top_y - 34 * scale)
        ctx.scale(pop, pop)
        for k in range(16):
            r = (48 if k % 2 == 0 else 24) * scale
            a = k * math.pi / 8.0
            if k == 0: ctx.move_to(math.cos(a) * r, math.sin(a) * r)
            else: ctx.line_to(math.cos(a) * r, math.sin(a) * r)
        ctx.close_path()
        ctx.set_source_rgb(1.0, 0.90, 0.15)
        ctx.fill_preserve()
        ctx.set_source_rgb(0.88, 0.12, 0.12)
        ctx.set_line_width(4.0 * scale)
        ctx.stroke()
        ctx.restore()

    rgba = Image.frombuffer("RGBA", (W, H), surf.get_data(), "raw", "BGRA", 0, 1)
    rgb_img.paste(rgba, (0, 0), rgba)

    if active_age < 0.42:
        draw = ImageDraw.Draw(rgb_img)
        font = get_font(max(18, int(26 * scale)))
        txt = "BỐP!"
        bb = draw.textbbox((0, 0), txt, font=font)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        tx, ty = int(cx - tw / 2), int(top_y - 34 * scale - th / 2 - 2)
        draw.text((tx + 2, ty + 2), txt, font=font, fill=(255, 255, 255))
        draw.text((tx, ty), txt, font=font, fill=(215, 20, 20))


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

def _wrap_vi_lines(draw, text, font, max_w):
    out_lines = []
    for raw_ln in str(text).split("\n"):
        words = raw_ln.split()
        cur = []
        for w in words:
            test = " ".join(cur + [w])
            b = draw.textbbox((0, 0), test, font=font)
            if (b[2] - b[0]) <= max_w or not cur:
                cur.append(w)
            else:
                out_lines.append(" ".join(cur))
                cur = [w]
        if cur:
            out_lines.append(" ".join(cur))
    return out_lines or [""]

def draw_speech_bubble(rgb_img, cx, cy, text, tail_dir="bottom", bg=(255, 255, 255), text_col=(20, 20, 25), font_size=24, scale=1.0):
    if scale <= 0.05: return
    draw = ImageDraw.Draw(rgb_img)
    font = get_font(font_size * scale * 1.08)
    lines = _wrap_vi_lines(draw, text, font, int(490 * scale))
    bboxes = [draw.textbbox((0, 0), ln, font=font) for ln in lines]
    tw = max(b[2] - b[0] for b in bboxes); lh = max(b[3] - b[1] for b in bboxes) + 8; th = lh * len(lines)
    px, py = int(20 * scale), int(14 * scale)
    bw, bh = tw + 2 * px, th + 2 * py
    # Strictly clamp bubble inside YouTube Shorts Safe Zone (avoid right 15% icons & bottom 22% UI)
    cx = max(bw / 2 + 24, min(W - bw / 2 - 96, cx))
    cy = max(bh / 2 + 195, min(H - bh / 2 - 340, cy))
    x0, y0 = int(cx - bw / 2), int(cy - bh / 2)
    x1, y1 = x0 + bw, y0 + bh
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
    max_sw = int(W * 0.80)
    eff_scale = scale
    if rot.width * eff_scale > max_sw:
        eff_scale = max_sw / float(max(1, rot.width))
    if abs(eff_scale - 1.0) > 0.04:
        nw, nh = max(4, int(rot.width * eff_scale)), max(4, int(rot.height * eff_scale))
        rot = rot.resize((nw, nh), Image.BILINEAR)
    cx = max(rot.width / 2 + 16, min(W - rot.width / 2 - 16, cx))
    cy = max(rot.height / 2 + 190, min(H - rot.height / 2 - 340, cy))
    rgb_img.paste(rot, (int(cx - rot.width / 2), int(cy - rot.height / 2)), rot)

def draw_label_pill(rgb_img, cx, cy, text, bg=(255, 248, 220), text_col=(30, 25, 20), font_size=22):
    draw = ImageDraw.Draw(rgb_img)
    font = get_font(font_size)
    lines = _wrap_vi_lines(draw, text, font, W - 84)
    bboxes = [draw.textbbox((0, 0), ln, font=font) for ln in lines]
    tw = max(b[2] - b[0] for b in bboxes)
    lh = max(b[3] - b[1] for b in bboxes) + 6
    th = lh * len(lines)
    bw, bh = tw + 36, th + 18
    cx = max(bw / 2 + 16, min(W - bw / 2 - 16, cx))
    cy = max(bh / 2 + 95, min(H - bh / 2 - 310, cy))
    x0, y0, x1, y1 = int(cx - bw / 2), int(cy - bh / 2), int(cx + bw / 2), int(cy + bh / 2)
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
# v7.0 VIRTUAL 2.5D CAMERA & DYNAMIC CHARACTER MOTION RESOLVERS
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

def _resolve_mood_and_age(ch, t, beats, dur):
    """Returns (active_mood, seconds_since_mood_change) for elastic pose-swap pop!"""
    mood = ch.get("mood", "chill")
    changed_at = _resolve_t(ch.get("start"), beats, dur, 0.0)
    for rule in ch.get("mood_timeline", []):
        st = _resolve_t(rule.get("at"), beats, dur, 0.0)
        if t >= st:
            mood = rule.get("mood", mood)
            changed_at = st
    return mood, max(0.0, t - changed_at)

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

def _resolve_character_pose(ch, t, dt, beats, dur):
    """Resolves 2.5D character (cx, cy, scale, facing, walking, tilt_deg) from:
    - Static v6 keys: x, y, scale, facing
    - Single v7 motion: motion: {from:{x,y,scale}, to:{x,y,scale}, start, dur, ease, arc, walk_bob}
    - Multi-waypoint v7 path: waypoints: [{at, x, y, scale, facing, ease}, ...]
    """
    cx = float(ch.get("x", 640))
    cy = float(ch.get("y", 520))
    scale = float(ch.get("scale", 1.15))
    facing = int(ch.get("facing", 1))
    walking = False
    tilt_deg = 0.0

    # 1) Multi-waypoint path
    wps = ch.get("waypoints")
    if wps and len(wps) >= 1:
        pts = sorted(wps, key=lambda w: _resolve_t(w.get("at"), beats, dur, 0.0))
        t0_first = _resolve_t(pts[0].get("at"), beats, dur, 0.0)
        if t <= t0_first:
            p0 = pts[0]
            cx = float(p0.get("x", cx))
            cy = float(p0.get("y", cy))
            scale = float(p0.get("scale", scale))
            facing = int(p0.get("facing", facing))
        else:
            p_prev = pts[0]
            t_prev = t0_first
            for p_cur in pts[1:]:
                t_cur = _resolve_t(p_cur.get("at"), beats, dur, dur)
                if t <= t_cur:
                    span = max(0.001, t_cur - t_prev)
                    u = apply_ease((t - t_prev) / span, p_cur.get("ease", "ease_out"))
                    x0, y0, s0 = float(p_prev.get("x", cx)), float(p_prev.get("y", cy)), float(p_prev.get("scale", scale))
                    x1, y1, s1 = float(p_cur.get("x", x0)), float(p_cur.get("y", y0)), float(p_cur.get("scale", s0))
                    cx = x0 + (x1 - x0) * u
                    cy = y0 + (y1 - y0) * u - float(p_cur.get("arc", 0.0)) * math.sin(u * math.pi)
                    scale = s0 + (s1 - s0) * u
                    if "facing" in p_cur:
                        facing = int(p_cur["facing"])
                    elif abs(x1 - x0) > 15:
                        facing = 1 if (x1 > x0) else -1
                    if p_cur.get("walk_bob", True) and 0.01 < u < 0.99 and (abs(x1 - x0) + abs(y1 - y0) > 12):
                        walking = True
                        tilt_deg = math.sin(t * 11.0) * 3.5
                    break
                p_prev, t_prev = p_cur, t_cur
            else:
                pl = pts[-1]
                cx = float(pl.get("x", cx))
                cy = float(pl.get("y", cy))
                scale = float(pl.get("scale", scale))
                facing = int(pl.get("facing", facing))

    # 2) Single motion block (from -> to)
    mot = ch.get("motion")
    if isinstance(mot, dict):
        m_st = _resolve_t(mot.get("start"), beats, dur, _resolve_t(ch.get("start"), beats, dur, 0.0))
        m_dur = max(0.001, float(mot.get("dur", 2.0)))
        fr = mot.get("from", {})
        to = mot.get("to", {})
        if isinstance(fr, (list, tuple)):
            x0 = float(fr[0]) if len(fr) > 0 else cx
            y0 = float(fr[1]) if len(fr) > 1 else cy
            s0 = float(fr[2]) if len(fr) > 2 else scale
        else:
            x0, y0, s0 = float(fr.get("x", cx)), float(fr.get("y", cy)), float(fr.get("scale", scale))
        if isinstance(to, (list, tuple)):
            x1 = float(to[0]) if len(to) > 0 else x0
            y1 = float(to[1]) if len(to) > 1 else y0
            s1 = float(to[2]) if len(to) > 2 else s0
        else:
            x1, y1, s1 = float(to.get("x", x0)), float(to.get("y", y0)), float(to.get("scale", s0))
        raw_u = (t - m_st) / m_dur
        u = apply_ease(raw_u, mot.get("ease", "ease_out"))
        cx = x0 + (x1 - x0) * u
        cy = y0 + (y1 - y0) * u - float(mot.get("arc", 0.0)) * math.sin(max(0.0, min(1.0, raw_u)) * math.pi)
        scale = s0 + (s1 - s0) * u
        if mot.get("auto_flip", False) and abs(x1 - x0) > 15:
            facing = 1 if (x1 > x0) else -1
        if mot.get("walk_bob", True) and 0.0 < raw_u < 1.0 and (abs(x1 - x0) + abs(y1 - y0) > 10):
            walking = True
            tilt_deg = math.sin(t * 11.0) * 3.5

    if ch.get("shake"):
        cx += math.sin(dt * float(ch.get("shake_freq", 48.0))) * float(ch["shake"])

    return cx, cy, max(0.25, scale), facing, walking, tilt_deg

def _resolve_camera(active, t, beats, dur):
    """Resolves Virtual 2.5D Camera (zoom, cx, cy, shake_x, shake_y)."""
    zoom, cx, cy = 1.0, W * 0.5, H * 0.5
    sh_x, sh_y = 0.0, 0.0

    # 1) Single phase camera block
    cam = active.get("camera")
    if isinstance(cam, dict):
        c_st = _resolve_t(cam.get("start"), beats, dur, 0.0)
        c_dur = max(0.001, float(cam.get("dur", 0.4)))
        fr = cam.get("from", {"zoom": 1.0, "cx": W * 0.5, "cy": H * 0.5})
        to = cam.get("to", fr)
        u = apply_ease((t - c_st) / c_dur, cam.get("ease", "ease_out"))
        zoom = float(fr.get("zoom", 1.0)) + (float(to.get("zoom", 1.0)) - float(fr.get("zoom", 1.0))) * u
        cx = float(fr.get("cx", W * 0.5)) + (float(to.get("cx", W * 0.5)) - float(fr.get("cx", W * 0.5))) * u
        cy = float(fr.get("cy", H * 0.5)) + (float(to.get("cy", H * 0.5)) - float(fr.get("cy", H * 0.5))) * u

    # 2) Multi-keyframe camera_timeline (supports instant 1-frame punch-in cuts!)
    ctl = active.get("camera_timeline")
    if ctl and len(ctl) >= 1:
        kfs = sorted(ctl, key=lambda k: _resolve_t(k.get("at"), beats, dur, 0.0))
        t0 = _resolve_t(kfs[0].get("at"), beats, dur, 0.0)
        if t <= t0:
            zoom = float(kfs[0].get("zoom", 1.0))
            cx = float(kfs[0].get("cx", W * 0.5))
            cy = float(kfs[0].get("cy", H * 0.5))
        else:
            prev, tp = kfs[0], t0
            for cur in kfs[1:]:
                tc = _resolve_t(cur.get("at"), beats, dur, dur)
                if t <= tc:
                    u = apply_ease((t - tp) / max(0.001, tc - tp), cur.get("ease", "ease_out"))
                    z0, x0, y0 = float(prev.get("zoom", 1.0)), float(prev.get("cx", W * 0.5)), float(prev.get("cy", H * 0.5))
                    z1, x1, y1 = float(cur.get("zoom", z0)), float(cur.get("cx", x0)), float(cur.get("cy", y0))
                    zoom = z0 + (z1 - z0) * u
                    cx = x0 + (x1 - x0) * u
                    cy = y0 + (y1 - y0) * u
                    break
                prev, tp = cur, tc
            else:
                last = kfs[-1]
                zoom = float(last.get("zoom", 1.0))
                cx = float(last.get("cx", W * 0.5))
                cy = float(last.get("cy", H * 0.5))

    # 3) Camera shake windows
    for sk in active.get("camera_shakes", []):
        st = _resolve_t(sk.get("start"), beats, dur, 0.0)
        en = _resolve_t(sk.get("end"), beats, dur, st + 0.5)
        if _in_window(t, st, en):
            amp = float(sk.get("amp", 12.0)) * (1.0 - (t - st) / max(0.05, en - st) * 0.4)
            sh_x += math.sin(t * 58.0) * amp
            sh_y += math.cos(t * 47.0) * amp * 0.7

    return max(1.0, zoom), cx + sh_x, cy + sh_y

def apply_virtual_camera(img, zoom, cx, cy):
    if zoom <= 1.002 and abs(cx - W * 0.5) < 1.5 and abs(cy - H * 0.5) < 1.5:
        return img
    vw = W / zoom
    vh = H / zoom
    x0 = max(0.0, min(W - vw, cx - vw * 0.5))
    y0 = max(0.0, min(H - vh, cy - vh * 0.5))
    cropped = img.crop((int(round(x0)), int(round(y0)), int(round(x0 + vw)), int(round(y0 + vh))))
    return cropped.resize((W, H), Image.BILINEAR)

def _render_effects(img, effects, t, dt, dur, beats):
    if not effects:
        return
    surf, ctx = new_cairo()
    ctx.save()
    ctx.translate(0.0, 260.0)
    ctx.scale(W / SRC_W_16X9, 740.0 / SRC_H_16X9)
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
            x0, y0 = ef["from"]; x1, y1 = ef["to"]; cnt = int(ef.get("count", 7))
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
            pts = ef["pts"]; col = ef.get("color_rgb", [0.86, 0.14, 0.16])
            ctx.set_source_rgba(col[0], col[1], col[2], 0.92); ctx.set_line_width(ef.get("width", 12))
            ctx.move_to(pts[0][0], pts[0][1])
            ctx.curve_to(pts[1][0], pts[1][1], pts[2][0], pts[2][1], pts[3][0], pts[3][1]); ctx.stroke()
            drew = True
        elif et == "arrow":
            x0, y0 = ef["from"]; x1, y1 = ef["to"]
            adur = max(0.1, float(ef.get("anim_dur", 2.0)))
            p = min(1.0, max(0.0, et_local / adur))
            if p > 0.02:
                pulse = (1.0 + 0.10 * math.sin(t * 7.0)) if ef.get("pulse", False) else 1.0
                col = tuple(ef.get("color_rgb", [0.86, 0.14, 0.16]))
                draw_arrow(ctx, x0, y0, x0 + (x1 - x0) * p, y0 + (y1 - y0) * p, color=col, width=ef.get("width", 11) * pulse)
                drew = True
    ctx.restore()
    if drew:
        overlay_cairo_on_rgb(img, surf)

def _map_char_xy_9x16(x16, y16):
    # Remap 16:9 stage (1280x720) -> Native 9:16 stage (720x1280) above bottom 22% UI
    nx = W * 0.5 + (x16 - 640.0) * 0.52
    nx = max(92.0, min(W - 92.0, nx))
    ny = 805.0 + (y16 - 460.0) * 0.85
    ny = max(540.0, min(960.0, ny))
    return nx, ny

def _map_overlay_xy_9x16(x16, y16):
    nx = W * 0.5 + (x16 - 640.0) * 0.56
    ny = 215.0 + (y16 / 720.0) * 580.0
    return nx, ny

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

    # Pre-resolve characters so we know where the active speaker is for smooth BG pan!
    char_draw_list = []
    talk_xs = []
    all_xs = []
    for c_idx, ch in enumerate(active.get("characters", [])):
        st = _resolve_t(ch.get("start"), beats, dur, 0.0)
        en = _resolve_t(ch.get("end"), beats, dur, dur + 1.0)
        if not _in_window(t, st, en):
            continue
        cx16, cy16, scale, facing, walking, tilt_deg = _resolve_character_pose(ch, t, dt, beats, dur)
        mood, mood_age = _resolve_mood_and_age(ch, t, beats, dur)
        pop_mult = 1.0
        if mood_age < 0.20 and ch.get("pop_on_change", True):
            pop_mult = 1.0 + 0.065 * math.sin((mood_age / 0.20) * math.pi)
        dead_at = ch.get("dead_after")
        dead = bool(ch.get("dead", False)) or (dead_at is not None and t >= _resolve_t(dead_at, beats, dur, dur + 1.0))
        talk = env if _is_talking(ch, t, beats, dur) else 0.0
        fg_dim = float(ch.get("fg_dim", 0.78 if ch.get("is_foreground", False) else 1.0))
        z_order = float(ch.get("z", scale))
        all_xs.append(cx16)
        if talk > 0.01:
            talk_xs.append(cx16)
        cx9, cy9 = _map_char_xy_9x16(cx16, cy16)
        char_draw_list.append((z_order, c_idx, ch, cx9, cy9, scale * pop_mult * 1.12, facing, walking, tilt_deg, mood, talk, dead, fg_dim))

    focus_x16 = (sum(talk_xs) / len(talk_xs)) if talk_xs else ((sum(all_xs) / len(all_xs)) if all_xs else 640.0)
    pan_norm = max(0.0, min(1.0, focus_x16 / 1280.0))

    # 1. Native Full-Height 9:16 Background (0% black bars, 0% blur!)
    bg_name = active.get("bg")
    if bg_name:
        img = get_bg(bg_name, crop_margin=float(active.get("crop_margin", 0.025)), fallback_hex=active.get("fallback_hex", "#FFF8E7"), pan_norm=pan_norm)
    else:
        img = Image.new("RGB", (W, H), tuple(int(active.get("fallback_hex", "#FFF8E7").lstrip("#")[i:i+2], 16) for i in (0, 2, 4)))

    # 2. Vector Effects (mapped cleanly into 720x1280)
    _render_effects(img, active.get("effects", []), t, dt, dur, beats)

    # 3. Animated Sprites mapped into 9:16 stage
    for sp in active.get("sprites", []):
        st = _resolve_t(sp.get("start"), beats, dur, 0.0)
        en = _resolve_t(sp.get("end"), beats, dur, dur + 1.0)
        if not _in_window(t, st, en):
            continue
        sdur = max(0.1, float(sp.get("move_dur", 12.0)))
        frac = apply_ease((t - st) / sdur, sp.get("ease", "linear"))
        x16 = sp.get("x0", sp.get("x", 640)) + (sp.get("x1", sp.get("x", 640)) - sp.get("x0", sp.get("x", 640))) * frac
        y16 = sp.get("y0", sp.get("y", 360)) + (sp.get("y1", sp.get("y", 360)) - sp.get("y0", sp.get("y", 360))) * frac
        x = (x16 / 1280.0) * W
        y = 260.0 + (y16 / 720.0) * 740.0
        w0 = float(sp.get("width0", sp.get("width", 96)))
        w1 = float(sp.get("width1", w0))
        cur_w = (w0 + (w1 - w0) * frac) * 0.85
        if sp.get("wobble"):
            x += math.sin(t * 14.0 + sp.get("phase_off", 0.0)) * float(sp["wobble"])
        ang = math.sin(t * 10.0 + sp.get("phase_off", 0.0)) * float(sp.get("angle_amp", 0.0)) + float(sp.get("angle", 0.0))
        paste_sprite(img, sp["file"], x, y, width=cur_w, flip=sp.get("flip", False), angle=ang)

    # 4. Characters — native vector HD on 9:16 stage
    char_draw_list.sort(key=lambda item: (item[0], item[1]))
    for _, c_idx, ch, cx, cy, scale, facing, walking, tilt_deg, mood, talk, dead, fg_dim in char_draw_list:
        role = ch.get("role", "host")
        role_seed = sum(ord(c) for c in role) + c_idx * 17
        bonked_ts = [_resolve_t(bt, beats, dur, -99.0) for bt in ch.get("bonked_at", [])]
        swing_ts = [_resolve_t(st_i, beats, dur, -99.0) for st_i in ch.get("swing_at", [])]
        bonk_dy = 0.0
        for bt_val in bonked_ts:
            if 0.0 <= (t - bt_val) <= 0.22:
                bonk_dy = 16.0 * scale * math.sin(((t - bt_val) / 0.22) * math.pi)
        paste_hq_character(
            img, cx, cy + bonk_dy,
            scale=scale, role=role, mood=mood, talk=talk, facing=facing,
            t=t, dead=dead, show_prop=bool(ch.get("show_prop", True)),
            prop_override=ch.get("prop_override"), seated=bool(ch.get("seated", False)),
            walking=walking, tilt_deg=tilt_deg, fg_dim=fg_dim, role_seed=role_seed,
        )
        if not dead and (ch.get("prop_override") == "bonk_stick" or swing_ts):
            draw_bonk_stick_overlay(img, cx, cy + bonk_dy, scale, facing, t, swing_ts)
        if bonked_ts:
            draw_bonked_head_fx(img, cx, cy + bonk_dy, scale, t, bonked_ts)

    # 5. Gentle Native 9:16 Virtual Camera (clamped so faces stay centered & unclipped)
    cam_zoom, cam_cx16, cam_cy16 = _resolve_camera(active, t, beats, dur)
    cam_cx9, cam_cy9 = _map_char_xy_9x16(cam_cx16, cam_cy16)
    img = apply_virtual_camera(img, min(cam_zoom, 1.28), cam_cx9, cam_cy9)

    # 6. Native 9:16 Screen-Space Overlays (Top Safe-Zone Pills, Auto-Wrapped Bubbles, Stamps)
    for pl in active.get("pills", []):
        st = _resolve_t(pl.get("start"), beats, dur, 0.0)
        en = _resolve_t(pl.get("end"), beats, dur, dur + 1.0)
        if not _in_window(t, st, en):
            continue
        if float(pl.get("y", 0)) <= 120:
            px9, py9 = W * 0.5, 148
        else:
            px9 = (float(pl.get("x", 640)) / 1280.0) * W
            py9 = 260.0 + (float(pl.get("y", 360)) / 720.0) * 740.0
        draw_label_pill(
            img, px9, py9, pl["text"],
            bg=tuple(pl.get("bg", [255, 248, 220])),
            text_col=tuple(pl.get("text_col", [30, 25, 20])),
            font_size=int(pl.get("font_size", 22))
        )

    for bb in active.get("bubbles", []):
        st = _resolve_t(bb.get("start"), beats, dur, 0.0)
        en = _resolve_t(bb.get("end"), beats, dur, dur + 1.0)
        if not _in_window(t, st, en):
            continue
        sc_pop = ease_out_back(min(1.0, (t - st) / 0.25))
        bx, by = _map_overlay_xy_9x16(bb["x"], bb["y"])
        draw_speech_bubble(
            img, bx, by, bb["text"],
            tail_dir=bb.get("tail_dir", "bottom"),
            bg=tuple(bb.get("bg", [255, 255, 255])),
            text_col=tuple(bb.get("text_col", [20, 20, 25])),
            font_size=int(bb.get("font_size", 23)),
            scale=sc_pop
        )

    for sm in active.get("stamps", []):
        st = _resolve_t(sm.get("start"), beats, dur, 0.0)
        en = _resolve_t(sm.get("end"), beats, dur, dur + 1.0)
        if not _in_window(t, st, en):
            continue
        sc_pop = ease_out_back(min(1.0, (t - st) / 0.22))
        sx, sy = _map_overlay_xy_9x16(sm["x"], sm["y"])
        draw_stamp(
            img, sx, sy, sm["text"],
            color=tuple(sm.get("color", [215, 32, 39])),
            angle=float(sm.get("angle", -8)),
            scale=sc_pop,
            font_size=int(sm.get("font_size", 48))
        )

    return img

def draw_qc_grid_overlay(img, sid, st):
    """Draws a crisp 200px X/Y coordinate grid + scene/timestamp tag for 1-line AI Micro-Patching."""
    ov = img.convert("RGBA")
    d = ImageDraw.Draw(ov)
    f_sm = get_font(14)
    for gx in range(200, W, 200):
        d.line([(gx, 0), (gx, H)], fill=(0, 255, 255, 90), width=1)
        d.text((gx + 4, 4), f"x={gx}", font=f_sm, fill=(0, 255, 255, 210))
    for gy in range(180, H, 180):
        d.line([(0, gy), (W, gy)], fill=(0, 255, 255, 90), width=1)
        d.text((4, gy + 4), f"y={gy}", font=f_sm, fill=(0, 255, 255, 210))
    d.rectangle([0, H - 30, 260, H], fill=(0, 0, 0, 190))
    d.text((8, H - 25), f"{sid} | t={st:.1f}s", font=get_font(16), fill=(255, 230, 80, 255))
    return ov.convert("RGB")

def compute_scene_hash(sc, sdur, beat_starts):
    payload = json.dumps({
        "ver": ENGINE_CACHE_VER,
        "sc": sc,
        "sdur": round(sdur, 3),
        "beats": [round(b, 3) for b in beat_starts],
    }, sort_keys=True, ensure_ascii=False)
    return hashlib.md5(payload.encode("utf-8")).hexdigest()[:10]

def render_short_worker(args):
    idx, sc, sdur, env_list, beat_starts, wav_path, out_mp4, qc_only = args
    sid = sc["id"]
    t0 = time.time()
    eff_dur = min(sdur, MAX_SHORT_DUR)
    nf = max(1, int(round(eff_dur * FPS)))
    qc_idxs = {min(nf - 1, int(FPS * 1.5)), nf // 2, max(0, nf - int(FPS * 2.0))}
    qc_frames = []

    if qc_only:
        for fi in sorted(qc_idxs):
            rgb = render_scene_data_driven(fi / FPS, sdur, float(env_list[min(fi, len(env_list) - 1)]), beat_starts, sc)
            qc_frames.append(rgb.copy())
        return idx, sid, eff_dur, time.time() - t0, qc_frames

    tmp_out = out_mp4 + ".rendering.mp4"
    cmd = [
        "ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{W}x{H}", "-pix_fmt", "rgb24", "-r", str(FPS), "-i", "-",
        "-i", wav_path, "-map", "0:v:0", "-map", "1:a:0",
        "-vf", "scale=1080:1920:flags=lanczos",
        "-c:v", "libx264", "-preset", "fast", "-crf", "19", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest",
        tmp_out
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    for f in range(nf):
        rgb = render_scene_data_driven(f / FPS, sdur, float(env_list[min(f, len(env_list) - 1)]), beat_starts, sc)
        if f in qc_idxs:
            qc_frames.append(rgb.copy())
        proc.stdin.write(rgb.tobytes())
    proc.stdin.close()
    err = proc.stderr.read()
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg {sid} failed: {err.decode('utf-8', errors='ignore')}")
    os.replace(tmp_out, out_mp4)
    return idx, sid, eff_dur, time.time() - t0, qc_frames


def main():
    t_start = time.time()
    dirs = resolve_dirs()
    ep_dir, audio_dir, sfx_root, assets_dir, out_dir = (
        dirs["EP_DIR"], dirs["AUDIO_DIR"], dirs["SFX_ROOT"], dirs["ASSETS_DIR"], dirs["OUT_DIR"]
    )
    with open(os.path.join(ep_dir, "storyboard.json"), encoding="utf-8") as f:
        sb = json.load(f)

    qc_only = os.environ.get("QC_ONLY", "0") == "1"
    default_top = ["SCENE_01", "SCENE_05", "SCENE_06", "SCENE_10", "SCENE_12"]
    wanted = list(ONLY_SCENES) if ONLY_SCENES else default_top
    wanted_upper = {s.upper() for s in wanted}

    selected_scenes = [sc for sc in sb["scenes"] if sc["id"].upper() in wanted_upper]
    if not selected_scenes:
        selected_scenes = sb["scenes"][:5]

    print(f"[NATIVE 9:16 SHORTS] Rendering {len(selected_scenes)} scenes natively at 720x1280 -> 1080x1920 (qc_only={qc_only})")

    tasks = []
    tmp_wav_dir = os.path.join(out_dir, "_tmp_wav")
    os.makedirs(tmp_wav_dir, exist_ok=True)

    for idx, sc in enumerate(selected_scenes, start=1):
        sid = sc["id"]
        af_list = sc["audio"] if isinstance(sc["audio"], list) else [sc["audio"]]
        parts = []
        for af in af_list:
            p = os.path.join(audio_dir, af)
            if not os.path.exists(p):
                p = os.path.join(audio_dir, "voice", af)
            parts.append(load_audio_any(p, norm_peak=0.88))
        b_starts, acc = [], 0.0
        for pt in parts:
            b_starts.append(acc)
            acc += len(pt) / SR
        joined = np.concatenate(parts) if len(parts) > 1 else parts[0]
        if len(joined) == 0:
            joined = np.zeros(int(SR * 5.0), dtype=np.float32)
        sdur = len(joined) / SR
        env_list = compute_envelope(joined, FPS).tolist()

        # Build standalone studio audio mix for THIS Short (Voice + Ambience + Foley + SFX + Bleep + BGM)
        eff_dur = min(sdur, MAX_SHORT_DUR)
        n_samp = int(math.ceil((eff_dur + 0.25) * SR))
        mute_ranges = []
        for mr in sc.get("bgm_mute", []):
            mute_ranges.append((_resolve_t(mr[0], b_starts, sdur, 0.0), _resolve_t(mr[1], b_starts, sdur, sdur)))
        mix = np.zeros(n_samp, dtype=np.float32)
        bgm = make_subtle_bgm(eff_dur + 0.25, mute_ranges)
        mix[: min(len(mix), len(bgm))] += bgm[: min(len(mix), len(bgm))]
        mix_sfx(mix, joined[:n_samp], 0.0)

        amb_cfg = sc.get("ambience")
        if isinstance(amb_cfg, dict) and amb_cfg.get("file"):
            ap = os.path.join(sfx_root, amb_cfg["file"])
            if os.path.exists(ap):
                mix_ambience_loop(mix, load_audio_any(ap, norm_peak=float(amb_cfg.get("vol", 0.14))), 0.0, eff_dur, fade=0.5)
        for fo in sc.get("foley", []):
            p = os.path.join(sfx_root, fo["file"])
            if not os.path.exists(p):
                p = os.path.join(sfx_root, "vocal_foley", os.path.basename(fo["file"]))
            at_t = _resolve_t(fo.get("at"), b_starts, sdur, 0.0)
            if at_t < eff_dur and os.path.exists(p):
                mix_sfx(mix, load_audio_any(p, norm_peak=fo.get("vol", 0.58)), at_t)
        for sx in sc.get("sfx", []):
            p = os.path.join(sfx_root, sx["file"])
            at_t = _resolve_t(sx.get("at"), b_starts, sdur, 0.0)
            if at_t < eff_dur and os.path.exists(p):
                mix_sfx(mix, load_audio_any(p, norm_peak=sx.get("vol", 0.45)), at_t)
        for bl in sc.get("bleep_at", []):
            at_t = _resolve_t(bl, b_starts, sdur, 0.0)
            if at_t < eff_dur:
                mix_sfx(mix, sfx_bleep(), at_t)

        peak = float(np.max(np.abs(mix))) if len(mix) else 1.0
        if peak > 0.96:
            mix = mix * (0.96 / peak)
        wav_path = os.path.join(tmp_wav_dir, f"{sid}.wav")
        pcm = (np.clip(mix, -1.0, 1.0) * 32767.0).astype(np.int16)
        with wave.open(wav_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SR)
            wf.writeframes(pcm.tobytes())

        out_mp4 = os.path.join(out_dir, f"Short_{idx:02d}_{sid}_native_9x16.mp4")
        tasks.append((idx, sc, sdur, env_list, b_starts, wav_path, out_mp4, qc_only))

    n_workers = min(len(tasks), max(1, os.cpu_count() or 2))
    results = []
    with ProcessPoolExecutor(max_workers=n_workers, initializer=init_worker, initargs=(assets_dir, ep_dir)) as pool:
        for res in pool.map(render_short_worker, tasks):
            idx, sid, edur, dt_s, qfs = res
            print(f"  [OK] #{idx:02d} {sid} ({edur:.1f}s) rendered natively in {dt_s:.1f}s")
            results.append(res)

    results.sort(key=lambda r: r[0])
    # Build Native 9:16 QC Contact Sheet
    tw, th, pad, hh = 240, 426, 12, 32
    sheet = Image.new("RGB", (3 * tw + 4 * pad, len(results) * (th + hh) + (len(results) + 1) * pad), (18, 20, 28))
    draw = ImageDraw.Draw(sheet)
    qfont = get_font(18)
    for r_i, (idx, sid, edur, _, qfs) in enumerate(results):
        yt = pad + r_i * (th + hh + pad)
        draw.text((pad, yt + 4), f"#{idx:02d} {sid} ({edur:.0f}s) — Native 9:16 1080x1920", fill=(255, 224, 80), font=qfont)
        for c_i, im in enumerate(qfs[:3]):
            sheet.paste(im.resize((tw, th), Image.LANCZOS), (pad + c_i * (tw + pad), yt + hh))
    qc_path = os.path.join(out_dir, "Shorts_Native_9x16_QC.jpg")
    sheet.save(qc_path, quality=90)
    shutil.rmtree(tmp_wav_dir, ignore_errors=True)
    print(f"[DONE] Rendered {len(results)} Native 9:16 Shorts in {time.time() - t_start:.1f}s -> {out_dir}")


if __name__ == "__main__":
    main()
