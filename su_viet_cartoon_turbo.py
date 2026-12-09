import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from concurrent.futures import ProcessPoolExecutor

try:
    import cairo
except ImportError:  # Allow validation/metadata tools to import without pycairo
    cairo = None
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import cartoon_declarative
import cartoon_shorts

# ==============================================================================
# SỬ VIỆT CARTOON ENGINE v4.0 TURBO HQ — Phòng Lab Tám Chuyện
# - Modular HQ Puppet Compositor: Share_Core/pictures/{armors,hats,heads,props}
#   + animated Cairo noodle arms/legs + blinking eyes + WAV RMS lip-sync mouth
# - Multi-layer Foreground/Background Scenery & Stickers Parallax
# - Museum-Accurate Bạch Đằng 938 Tactical Map Renderer (6-Prong Ambush)
# - 100% Original Foley/SFX from Share_SFX_Cartoon (ZERO synthetic foley!)
# - 4-Core Parallel 720p@15fps -> FFmpeg Lanczos 1080p + 16-Scene QC + Shorts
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
    parser = argparse.ArgumentParser(description="Su Viet Cartoon Engine v4.0 Turbo HQ")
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
        "--qc-only",
        action="store_true",
        help="Validate episode and render only QC contact sheet (~30s fast preview)",
    )
    parser.add_argument(
        "--test-bench",
        action="store_true",
        help="Run synthetic in-memory CPU benchmark without external assets",
    )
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
    return {
        "EP_DIR": ep_dir,
        "AUDIO_DIR": ep_dir,
        "SFX_ROOT": os.path.join(drive_carton, "Share_SFX_Cartoon"),
        "ASSETS_DIR": drive_carton,
        "OUT_DIR": ep_dir,
    }

# ---- Per-Worker Asset Caches ----
_ASSETS_DIR = ""
_EP_DIR = ""
_CUSTOM_ROLES = {}
_SCENE_SPECS = {}
_BG_CACHE = {}
_SPRITE_RAW_CACHE = {}
_SPRITE_SIZE_CACHE = {}
_ASSET_SEARCH_SUBS = [
    "",
    "Ep01_Bach_Dang_938",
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


def init_worker(assets_dir, ep_dir, custom_roles=None, scene_specs=None):
    global _ASSETS_DIR, _EP_DIR, _CUSTOM_ROLES, _SCENE_SPECS
    _ASSETS_DIR = assets_dir
    _EP_DIR = ep_dir
    _CUSTOM_ROLES = custom_roles or {}
    _SCENE_SPECS = scene_specs or {}


def find_asset_optional(filename):
    if not filename:
        return None
    if os.path.isabs(filename) and os.path.exists(filename):
        return filename
    ep_base = os.path.basename(_EP_DIR) if _EP_DIR else ""
    ep_assets_rel = os.path.join(ep_base, "assets") if ep_base else ""
    search_subs = [""] + ([ep_assets_rel, ep_base] if ep_base else []) + _ASSET_SEARCH_SUBS[1:]
    for sub in search_subs:
        p = os.path.join(_ASSETS_DIR, sub, filename) if sub else os.path.join(_ASSETS_DIR, filename)
        if os.path.exists(p):
            return p
    if _EP_DIR:
        for cand in (os.path.join(_EP_DIR, "assets", filename), os.path.join(_EP_DIR, filename)):
            if os.path.exists(cand):
                return cand
    return None


def resolve_audio_path(audio_dir, af):
    for cand in (
        os.path.join(audio_dir, af),
        os.path.join(audio_dir, "voice", af),
    ):
        if os.path.isfile(cand):
            return cand
    return os.path.join(audio_dir, af)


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
            mx, my = int(iw * crop_margin), int(ih * crop_margin)
            im = im.crop((mx, my, iw - mx, ih - my)).resize((W, H), Image.LANCZOS)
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
        # If image has opaque near-white background (like ship_warship_2d.png), key it out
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
    """Standard 1kHz censor bleep strictly for [BÍP!] comedic moments."""
    n = int(SR * dur); t = np.linspace(0, dur, n, endpoint=False)
    env = np.ones(n); fade = int(SR * 0.015)
    env[:fade] = np.linspace(0, 1, fade); env[-fade:] = np.linspace(1, 0, fade)
    return (np.sin(2 * np.pi * freq * t) * env * vol).astype(np.float32)

def make_subtle_bgm(total_dur, mute_ranges, n_samples=None):
    """Very light low-level pizzicato bed (0.05 vol) under narration."""
    n = int(n_samples) if n_samples is not None else int(math.ceil(total_dur * SR))
    bgm = np.zeros(n, dtype=np.float32)
    beat = 60.0 / 116.0
    pattern = [
        (0.0, 261.63, 0.25), (0.5, 329.63, 0.18), (1.0, 392.00, 0.24), (1.5, 329.63, 0.16),
        (2.0, 220.00, 0.25), (2.5, 261.63, 0.18), (3.0, 329.63, 0.24), (3.5, 293.66, 0.16),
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
# HQ MODULAR PUPPET ENGINE (Share_Core/pictures HQ PNGs + Animated Python Limbs)
# ==============================================================================
ROLE_SPEC = {
    "ngoquyen":      {"armor": "armor_tuong_viet_co_hq.png",    "hat": "hat_mu_tuong_viet_hq.png",  "beard": "beard_quai_non.png", "glasses": None,                 "prop": "prop_kiem_co_hq.png",       "skin": "#F5CBA7", "fallback": "#B03A2E"},
    "ngoquyen_king": {"armor": "armor_long_bao_vua_hq.png",     "hat": "hat_binh_thien_hq.png",     "beard": "beard_quai_non.png", "glasses": None,                 "prop": "prop_co_ngu_sac_hq.png",    "skin": "#F5CBA7", "fallback": "#D4AC0D"},
    "hoangthao":     {"armor": "armor_tuong_phuong_bac_hq.png", "hat": "hat_quan_tong_hq.png",      "beard": None,                 "glasses": None,                 "prop": "prop_giao_tua_do_hq.png",   "skin": "#FAD7A0", "fallback": "#C0392B"},
    "luucung":       {"armor": "armor_long_bao_vua_hq.png",     "hat": "hat_binh_thien_hq.png",     "beard": "beard_dai.png",      "glasses": None,                 "prop": "prop_chieu_chi.png",        "skin": "#F5CBA7", "fallback": "#922B21"},
    "tieuich":       {"armor": "armor_quan_van_hq.png",         "hat": "hat_canh_chuon_hq.png",     "beard": "beard_dai.png",      "glasses": "glasses_can.png",    "prop": "prop_chieu_chi.png",        "skin": "#FDEBD0", "fallback": "#1F618D"},
    "kieu":          {"armor": "armor_quan_van_hq.png",         "hat": "hat_canh_chuon_hq.png",     "beard": "beard_ria_mep.png",  "glasses": None,                 "prop": "prop_tui_tien.png",         "skin": "#FDEBD0", "fallback": "#6C3483"},
    "duong":         {"armor": "armor_tuong_viet_co_hq.png",    "hat": "hat_khan_dong_hq.png",      "beard": "beard_kem.png",      "glasses": None,                 "prop": "prop_khien_go_sat_hq.png",  "skin": "#F5CBA7", "fallback": "#1F618D"},
    "linh_vn":       {"armor": "armor_linh_dai_viet_hq.png",    "hat": "hat_khan_dong_hq.png",      "beard": None,                 "glasses": None,                 "prop": "prop_cung_ten.png",         "skin": "#F5CBA7", "fallback": "#2874A6"},
    "linh_han":      {"armor": "armor_tuong_phuong_bac_hq.png", "hat": "hat_quan_nguyen.png",       "beard": None,                 "glasses": None,                 "prop": "prop_giao_tua_do_hq.png",   "skin": "#FAD7A0", "fallback": "#5D6D7E"},
    "danlang":       {"armor": "armor_nong_dan_ao_nau_hq.png",  "hat": "hat_non_la_hq.png",         "beard": None,                 "glasses": None,                 "prop": "prop_coc_bach_dang_hq.png", "skin": "#F5CBA7", "fallback": "#7D6608"},
    "host":          {"armor": "armor_nong_dan_ao_nau_hq.png",  "hat": "hat_khan_dong_hq.png",      "beard": None,                 "glasses": "glasses_ram_den.png","prop": "prop_ly_tra_da.png",        "skin": "#F5CBA7", "fallback": "#8E5A2B"},
}

def paste_hq_character(rgb_img, cx, cy, scale=1.0, role="ngoquyen", mood="smug", talk=0.0, facing=1, t=0.0, dead=False, prop_override=None, show_prop=True, role_spec_override=None):
    spec = role_spec_override if role_spec_override is not None else ROLE_SPEC.get(role, ROLE_SPEC["ngoquyen"])
    bounce = -abs(math.sin(t * 14.0)) * 7.0 * min(1.0, talk * 1.5) if not dead else 0.0
    by = cy + bounce
    flip = (facing < 0)

    # 1) Ground shadow + animated noodle legs & back arm (Cairo)
    surf, ctx = new_cairo()
    ctx.save()
    ctx.translate(cx, by); ctx.scale(scale * facing, scale)
    if not dead:
        ctx.set_source_rgba(0, 0, 0, 0.24)
        ctx.save(); ctx.translate(0, 128); ctx.scale(1.0, 0.22); ctx.arc(0, 0, 58, 0, 2 * math.pi); ctx.fill(); ctx.restore()
    # Animated legs
    walk_sw = math.sin(t * 10.0) * 6.0 if (not dead and mood in ("shout", "panic")) else 0.0
    ctx.set_line_width(9.0); ctx.set_line_cap(cairo.LINE_CAP_ROUND); ctx.set_source_rgb(0.08, 0.08, 0.1)
    ctx.move_to(-20, 96); ctx.line_to(-24 - walk_sw, 126); ctx.stroke()
    ctx.move_to(20, 96);  ctx.line_to(24 + walk_sw, 126);  ctx.stroke()

    # Animated noodle arms
    hand_x, hand_y = 66, 78
    if mood == "pointing":
        hand_x, hand_y = 96, 20 + math.sin(t * 10.0) * 5.0
        ctx.move_to(36, 42); ctx.line_to(hand_x, hand_y); ctx.stroke()
        ctx.move_to(-36, 42); ctx.line_to(-66, 78); ctx.stroke()
    elif mood == "panic":
        w = math.sin(t * 28.0) * 14.0
        hand_x, hand_y = 84, -18 + w
        ctx.move_to(36, 42); ctx.line_to(hand_x, hand_y); ctx.stroke()
        ctx.move_to(-36, 42); ctx.line_to(-84, -18 - w); ctx.stroke()
    elif mood == "shout":
        hand_x, hand_y = 88, -10 + math.sin(t * 14.0) * 6.0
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

    # 2) Composite HQ Armor PNG on torso (fallback to Cairo tunic if missing)
    armor_ok = paste_sprite(rgb_img, spec["armor"], cx, by + 64 * scale, width=116 * scale, flip=flip)
    if not armor_ok:
        s2, c2 = new_cairo()
        c2.translate(cx, by); c2.scale(scale * facing, scale)
        draw_rounded_rect(c2, -46, 18, 92, 92, 24)
        c2.set_source_rgb(*hex_rgb(spec["fallback"])); c2.fill_preserve()
        c2.set_line_width(5.5); c2.set_source_rgb(0.08, 0.08, 0.1); c2.stroke()
        overlay_cairo_on_rgb(rgb_img, s2)

    # 3) Animated Cartoon Head + Blinking Eyes + WAV Lip-Sync Mouth (Cairo)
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

    # Mouth (RMS lip-sync)
    open_h = 4 + talk * 19
    if dead:
        ch.set_line_width(4); ch.set_source_rgb(0.08, 0.08, 0.1); ch.move_to(-13, -6); ch.line_to(13, -6); ch.stroke()
        ch.set_source_rgb(0.92, 0.42, 0.48); ch.arc(6, 0, 6.5, 0, math.pi); ch.fill_preserve(); ch.set_source_rgb(0.08, 0.08, 0.1); ch.set_line_width(3); ch.stroke()
    elif talk > 0.11 or mood in ("panic", "shout"):
        mh = max(11, open_h) if mood in ("panic", "shout") else open_h
        ch.save(); ch.translate(0, -8); ch.scale(1.0, mh / 14.0); ch.arc(0, 0, 13.5, 0, 2 * math.pi)
        ch.set_source_rgb(0.55, 0.12, 0.15); ch.fill_preserve(); ch.set_line_width(3.4); ch.set_source_rgb(0.08, 0.08, 0.1); ch.stroke(); ch.restore()
    elif mood == "sad":
        ch.set_line_width(4); ch.set_source_rgb(0.08, 0.08, 0.1); ch.arc(0, 2, 11, 1.15 * math.pi, 1.85 * math.pi); ch.stroke()
    else:
        ch.set_line_width(4); ch.set_source_rgb(0.08, 0.08, 0.1); ch.arc(0, -12, 12, 0.15 * math.pi, 0.85 * math.pi); ch.stroke()
    ch.restore()
    overlay_cairo_on_rgb(rgb_img, sh)

    # 4) Beard & Glasses PNG overlays
    if spec.get("beard"):
        by_off = 2 * scale if "dai" in spec["beard"] else -8 * scale
        paste_sprite(rgb_img, spec["beard"], cx, by + by_off, width=68 * scale, flip=flip)
    if spec.get("glasses"):
        paste_sprite(rgb_img, spec["glasses"], cx, by - 34 * scale, width=66 * scale, flip=flip)

    # 5) HQ Hat PNG on top of head
    hat_file = spec.get("hat")
    if hat_file:
        is_tall = ("mu_tuong_viet" in hat_file or "binh_thien" in hat_file or "quan_tong" in hat_file or "quan_nguyen" in hat_file)
        hat_w = 124 * scale if ("non_la" in hat_file or "binh_thien" in hat_file or "canh_chuon" in hat_file) else 104 * scale
        hat_y = by - (104 * scale if is_tall else 86 * scale)
        paste_sprite(rgb_img, hat_file, cx, hat_y, width=hat_w, flip=flip)

    # 6) HQ Prop PNG in hand
    prop_file = prop_override if prop_override is not None else (spec.get("prop") if show_prop else None)
    if prop_file and not dead:
        px = cx + hand_x * scale * facing
        py = by + hand_y * scale
        pw = 92 * scale if ("giao" in prop_file or "co_" in prop_file or "coc_" in prop_file) else 66 * scale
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

def draw_speech_bubble(rgb_img, cx, cy, text, tail_dir="bottom", bg=(255, 255, 255), text_col=(20, 20, 25), font_size=25, scale=1.0):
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
def draw_stamp(rgb_img, cx, cy, text, color=(215, 32, 39), angle=-10, scale=1.0, font_size=56):
    if scale <= 0.05: return
    key = (text, color, angle, font_size)
    if key not in _STAMP_CACHE:
        font = get_font(font_size)
        b = ImageDraw.Draw(Image.new("RGBA", (10, 10))).textbbox((0, 0), text, font=font)
        tw, th = b[2] - b[0], b[3] - b[1]
        cw, ch = tw + 96, th + 72
        layer = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        d.rounded_rectangle([(cw-tw)//2-28, (ch-th)//2-18, (cw+tw)//2+28, (ch+th)//2+18], radius=16, fill=(255, 255, 255, 240), outline=color + (255,), width=9)
        d.text(((cw - tw) // 2, (ch - th) // 2 - 5), text, font=font, fill=color + (255,))
        _STAMP_CACHE[key] = layer.rotate(angle, resample=Image.BICUBIC, expand=True)
    rot = _STAMP_CACHE[key]
    if abs(scale - 1.0) > 0.04:
        nw, nh = max(4, int(rot.width * scale)), max(4, int(rot.height * scale))
        rot = rot.resize((nw, nh), Image.BILINEAR)
    rgb_img.paste(rot, (int(cx - rot.width / 2), int(cy - rot.height / 2)), rot)

def draw_label_pill(rgb_img, cx, cy, text, bg=(255, 248, 220), text_col=(30, 25, 20), font_size=23):
    draw = ImageDraw.Draw(rgb_img)
    font = get_font(font_size)
    b = draw.textbbox((0, 0), text, font=font); tw, th = b[2] - b[0], b[3] - b[1]
    x0, y0, x1, y1 = int(cx - tw/2 - 18), int(cy - th/2 - 8), int(cx + tw/2 + 18), int(cy + th/2 + 10)
    draw.rounded_rectangle([x0, y0, x1, y1], radius=12, fill=bg, outline=(25, 25, 30), width=3)
    draw.text((cx - tw / 2, cy - th / 2 - 2), text, font=font, fill=text_col)

# ==============================================================================
# MUSEUM-ACCURATE BẠCH ĐẰNG 938 TACTICAL MAP RENDERER
# Matches uploaded museum relief map: Cửa Nam Triệu -> Đình Vũ -> Vũ Yên ->
# Bãi cọc bịt sắt; 4 naval flanks (Sông Giá, Sông Chanh, Sông Cấm, Thượng nguồn);
# 2 infantry flanks (Thủy Nguyên/Gia Viên/Lương Xâm & Bờ Đông)
# ==============================================================================
def draw_arrow(ctx, x0, y0, x1, y1, color=(0.86, 0.14, 0.16), width=12):
    ctx.save()
    ctx.set_source_rgba(color[0], color[1], color[2], 0.94)
    ctx.set_line_width(width); ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.move_to(x0, y0); ctx.line_to(x1, y1); ctx.stroke()
    ang = math.atan2(y1 - y0, x1 - x0)
    hl = width * 2.2
    ctx.move_to(x1, y1)
    ctx.line_to(x1 - hl * math.cos(ang - 0.5), y1 - hl * math.sin(ang - 0.5))
    ctx.line_to(x1 - hl * math.cos(ang + 0.5), y1 - hl * math.sin(ang + 0.5))
    ctx.close_path(); ctx.fill()
    ctx.restore()

def render_bach_dang_museum_map(t, phase="layout", progress=1.0):
    img = get_bg("bg_ban_do_giay_co.png", fallback_hex="#EAD7B7")
    surf, ctx = new_cairo()

    # Land masses (West bank: Thủy Nguyên / Gia Viên / Lương Xâm; East bank: Quảng Yên)
    ctx.set_source_rgba(0.36, 0.53, 0.30, 0.92)
    ctx.rectangle(0, 0, W, H); ctx.fill()

    # Main Bạch Đằng River & tributaries (blue water)
    ctx.set_source_rgba(0.24, 0.56, 0.78, 0.96)
    # Main vertical channel
    ctx.move_to(560, 0); ctx.line_to(720, 0); ctx.line_to(700, 380); ctx.line_to(890, 520)
    ctx.line_to(1280, 560); ctx.line_to(1280, 720); ctx.line_to(470, 720); ctx.line_to(520, 420); ctx.close_path(); ctx.fill()
    # Sông Giá (top-left)
    ctx.set_line_width(54); ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.move_to(240, 20); ctx.curve_to(400, 60, 490, 95, 595, 130); ctx.stroke()
    # Sông Chanh (top-right)
    ctx.set_line_width(52)
    ctx.move_to(1160, 145); ctx.curve_to(960, 145, 820, 140, 685, 145); ctx.stroke()
    # Sông Cấm / Nam Triệu (mid-left)
    ctx.set_line_width(48)
    ctx.move_to(80, 345); ctx.curve_to(260, 375, 420, 425, 565, 455); ctx.stroke()

    # Islands: Vũ Yên & Đình Vũ
    ctx.set_source_rgba(0.42, 0.58, 0.32, 0.96)
    ctx.save(); ctx.translate(615, 480); ctx.scale(1.0, 0.72); ctx.arc(0, 0, 56, 0, 2*math.pi); ctx.fill(); ctx.restore()
    ctx.save(); ctx.translate(745, 610); ctx.scale(1.35, 0.68); ctx.arc(0, 0, 68, 0, 2*math.pi); ctx.fill(); ctx.restore()

    # Bãi cọc bịt sắt (Red X line just north of Vũ Yên)
    ctx.set_source_rgb(0.85, 0.12, 0.14); ctx.set_line_width(5.0)
    for sx in range(548, 692, 24):
        sy = 408
        ctx.move_to(sx - 8, sy - 8); ctx.line_to(sx + 8, sy + 8)
        ctx.move_to(sx + 8, sy - 8); ctx.line_to(sx - 8, sy + 8); ctx.stroke()

    # 4 Red Naval Ambush Flanks (animated pulse)
    p = min(1.0, progress)
    if phase in ("layout", "pincer", "infantry"):
        pulse = 1.0 + 0.12 * math.sin(t * 7.0)
        # 1. Sông Giá
        draw_arrow(ctx, 330, 48, 330 + 210*p, 48 + 75*p, width=11*pulse)
        # 2. Sông Chanh
        draw_arrow(ctx, 980, 145, 980 - 240*p, 145, width=11*pulse)
        # 3. Thượng nguồn Bạch Đằng (Dương Tam Kha & Ngô Xương Ngập)
        draw_arrow(ctx, 640, 35, 640, 35 + 195*p, width=13*pulse)
        # 4. Sông Cấm
        draw_arrow(ctx, 210, 365, 210 + 255*p, 365 + 75*p, width=11*pulse)

    # 2 Red Infantry Ambush Brackets (West: Gia Viên/Lương Xâm; East bank)
    if phase in ("layout", "infantry"):
        ctx.set_source_rgba(0.82, 0.12, 0.15, 0.92); ctx.set_line_width(14)
        # West bank ambush arc
        ctx.move_to(255, 465); ctx.curve_to(350, 505, 420, 545, 465, 585); ctx.stroke()
        # East bank ambush arc
        ctx.move_to(785, 235); ctx.curve_to(755, 310, 755, 370, 775, 430); ctx.stroke()
        if phase == "infantry":
            draw_arrow(ctx, 435, 530, 545, 470, color=(0.95, 0.35, 0.10), width=11)
            draw_arrow(ctx, 775, 340, 675, 360, color=(0.95, 0.35, 0.10), width=11)

    # Enemy fleet grey path (from Cửa Nam Triệu -> past stakes -> trapped!)
    if phase == "layout":
        draw_arrow(ctx, 980, 645, 650, 285, color=(0.38, 0.42, 0.48), width=10)
    elif phase == "pincer":
        draw_arrow(ctx, 640, 265, 640, 405, color=(0.32, 0.35, 0.40), width=10)

    overlay_cairo_on_rgb(img, surf)

    # Ship icons on map
    if phase == "layout":
        paste_sprite(img, "ship_warship_2d.png", 920 - 110 * min(1.0, t / 18.0), 615 - 95 * min(1.0, t / 18.0), width=115)
    elif phase in ("pincer", "infantry"):
        for idx, (sx, sy) in enumerate([(625, 330), (665, 385), (595, 405)]):
            paste_sprite(img, "ship_warship_2d.png", sx + math.sin(t * 14 + idx) * 4, sy, width=95, angle=math.sin(t * 10 + idx) * 14)
            paste_sprite(img, "sticker_flame.png", sx, sy - 22, width=52)

    # Crisp Vietnamese map labels
    draw_label_pill(img, 640, 42, "SA BÀN BẢO TÀNG — TRẬN BẠCH ĐẰNG 938", bg=(255, 243, 176), font_size=24)
    draw_label_pill(img, 245, 95, "SÔNG GIÁ (Thủy quân)", bg=(255, 224, 224), text_col=(150, 20, 20), font_size=18)
    draw_label_pill(img, 1020, 105, "SÔNG CHANH (Thủy quân)", bg=(255, 224, 224), text_col=(150, 20, 20), font_size=18)
    draw_label_pill(img, 215, 315, "SÔNG CẤM (Thủy quân)", bg=(255, 224, 224), text_col=(150, 20, 20), font_size=18)
    draw_label_pill(img, 265, 565, "GIA VIÊN - LƯƠNG XÂM\n(Bộ binh Đỗ Cảnh Thạc)", bg=(255, 235, 210), text_col=(140, 30, 10), font_size=17)
    draw_label_pill(img, 965, 335, "BỜ ĐÔNG\n(Bộ binh mai phục)", bg=(255, 235, 210), text_col=(140, 30, 10), font_size=17)
    draw_label_pill(img, 620, 445, "BÃI CỌC BỊT SẮT", bg=(255, 205, 210), text_col=(175, 15, 15), font_size=18)
    draw_label_pill(img, 615, 495, "VŨ YÊN", bg=(232, 245, 224), text_col=(30, 60, 25), font_size=15)
    draw_label_pill(img, 745, 612, "ĐÌNH VŨ", bg=(232, 245, 224), text_col=(30, 60, 25), font_size=16)
    draw_label_pill(img, 1045, 655, "CỬA NAM TRIỆU (Địch vào)", bg=(220, 235, 248), text_col=(25, 40, 65), font_size=18)
    return img

# ==============================================================================
# 16 DYNAMIC SCENE RENDERERS (Sub-shots change every 8-14s; HQ PNG + Scenery!)
# ==============================================================================
def render_s01(t, dur, env):
    if t < 16.0:
        img = get_bg("bg_harbor_rally.png")
        paste_sprite(img, "scenery_may_trang_hq.png", 260 + (t * 14) % 900, 95, width=210)
        paste_sprite(img, "scenery_chim_bay.png", 920 - (t * 28) % 850, 145, width=110)
        paste_hq_character(img, 960, 520, scale=1.32, role="hoangthao", mood="pointing" if t < 8.5 else "smug", talk=env if t < 8.5 else 0.0, facing=-1, t=t)
        paste_hq_character(img, 280, 555, scale=0.95, role="linh_han", mood="chill", facing=1, t=t)
        draw_label_pill(img, 245, 52, "NĂM 938 — CỬA BIỂN BẠCH ĐẰNG", bg=(255, 243, 176))
        if 0.4 < t < 8.5:
            draw_speech_bubble(img, 810, 230, "CHÈO MẠNH TAY LÊN!\nLÀM GỌN TRƯỚC TRƯA\nCÒN UỐNG RƯỢU NHÁ!", scale=ease_out_back((t - 0.4) / 0.25), font_size=24)
        elif t >= 8.7:
            paste_sprite(img, "sticker_sweat_drop.png", 1045, 365, width=65)
            draw_stamp(img, 620, 250, "VƯỢT MỨC PICKLEBALL!", color=(215, 32, 39), angle=-9, scale=ease_out_back((t - 8.7) / 0.25), font_size=48)
        return img
    else:
        dt = t - 16.0
        img = get_bg("bg_quan_tra_da.png", fallback_hex="#FFF3D6")
        paste_sprite(img, "scenery_bui_tre.png", 110, 420, width=240)
        paste_sprite(img, "scenery_ban_tra_da.png", 640, 565, width=380)
        paste_hq_character(img, 420, 505, scale=1.22, role="host", mood="thumbsup" if dt > 18.0 else "pointing", talk=env, facing=1, t=t)
        draw_label_pill(img, 640, 54, "PHÒNG LAB TÁM CHUYỆN — TRẬN BẠCH ĐẰNG 938", bg=(255, 243, 176), font_size=26)
        if dt > 18.5:
            draw_speech_bubble(img, 895, 265, "Bạch Đằng sóng vỗ tràn trề\nKèo thơm hóa thối đường về còn đâu!", tail_dir="left", bg=(255, 253, 231), font_size=24, scale=ease_out_back((dt - 18.5) / 0.25))
        return img

def render_s02(t, dur, env):
    if t < 24.0:
        img = get_bg("bg_ban_do_giay_co.png")
        paste_sprite(img, "scenery_may_trang_hq.png", 200 + t * 10, 110, width=180)
        paste_hq_character(img, 360, 495, scale=1.18, role="duong", mood="thumbsup", facing=1, t=t)
        paste_hq_character(img, 920, 495, scale=1.18, role="luucung", mood="panic" if t > 12.0 else "smug", facing=-1, t=t)
        draw_label_pill(img, 640, 52, "CHECK VAR SỬ 931: NGŨ ĐẠI THẬP QUỐC & NAM HÁN", bg=(255, 243, 176), font_size=24)
        if t > 12.0:
            paste_sprite(img, "sticker_anger_vein.png", 985, 330, width=70)
            draw_stamp(img, 640, 265, "931: CHẠY TỤT QUẦN!", color=(215, 32, 39), angle=-8, scale=ease_out_back((t - 12.0) / 0.25), font_size=50)
        return img
    else:
        dt = t - 24.0
        img = get_bg("bg_cung_dien_trieu_dinh.png")
        paste_hq_character(img, 640, 490, scale=1.38, role="luucung", mood="pointing", talk=env if dt < 16.0 else 0.0, facing=-1, t=t)
        draw_label_pill(img, 310, 52, "HOÀNG ĐẾ NAM HÁN LƯU CUNG (QUẢNG CHÂU)", bg=(255, 224, 224), text_col=(145, 20, 20))
        if 2.0 < dt < 18.0:
            draw_speech_bubble(img, 325, 235, "Bảy năm ôm hận...\nNay cơ hội nuốt trọn\nGiao Châu đã tới!", tail_dir="right", bg=(255, 248, 220), font_size=24, scale=ease_out_back((dt - 2.0) / 0.25))
        return img

def render_s03(t, dur, env):
    img = get_bg("bg_lang_que_vn.png")
    paste_sprite(img, "scenery_nui_xa.png", 640, 290, width=960)
    paste_sprite(img, "scenery_bui_tre.png", 115, 470, width=210)
    paste_hq_character(img, 320, 485, scale=1.18, role="duong", mood="chill", facing=1, t=t, dead=t > 15.2)
    paste_hq_character(img, 650, 490, scale=1.20, role="kieu", mood="smug", facing=-1, t=t)
    if t >= 20.5:
        paste_hq_character(img, 1005, 495, scale=1.15, role="danlang", mood="panic", talk=env, facing=-1, t=t)
        paste_sprite(img, "sticker_question.png", 1005, 315, width=72)
    draw_label_pill(img, 640, 52, "NĂM 937: PHẢN ĐỒ KIỀU CÔNG TIỄN ĐÂM LÉN CHA NUÔI", bg=(255, 205, 210), text_col=(150, 20, 20), font_size=24)
    if 15.2 <= t < 20.5:
        draw_stamp(img, 485, 285, "ĐÂM LÉN!", color=(215, 32, 39), angle=-12, scale=ease_out_back((t - 15.2) / 0.25))
    if t >= 21.0:
        draw_speech_bubble(img, 955, 225, "ỦA? CÁI GÌ DẬY\nCHA NỘI?!", bg=(255, 253, 231), font_size=25, scale=ease_out_back((t - 21.0) / 0.25))
    return img

def render_s04(t, dur, env):
    if t < 31.0:
        img = get_bg("bg_kieu_betrayal.png")
        paste_hq_character(img, 330, 515, scale=1.22, role="kieu", mood="panic", talk=env if 12.0 < t < 28.0 else 0.0, facing=1, t=t)
        paste_hq_character(img, 935, 505, scale=1.28, role="luucung", mood="smug", facing=-1, t=t)
        draw_label_pill(img, 340, 52, "TRIỀU ĐÌNH NAM HÁN — CÕNG RẮN CẮN GÀ NHÀ", bg=(255, 243, 176))
        if 12.5 < t < 28.5:
            draw_speech_bubble(img, 420, 215, "XIN ĐẠI VƯƠNG CỨU THẦN!\nGIAO CHÂU NÀY THẦN\nXIN DÂNG HAI TAY Ạ!", bg=(245, 238, 255), font_size=23, scale=ease_out_back((t - 12.5) / 0.25))
        return img
    else:
        dt = t - 31.0
        img = get_bg("map_vietnam_938.png")
        surf, ctx = new_cairo()
        pts = [(1155, 255), (1020, 355), (890, 390), (785, 355)]
        prog = ease_out_cubic(min(1.0, dt / 9.0))
        last_pt = pts[0]
        ctx.set_line_width(13); ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.set_source_rgba(0.86, 0.16, 0.18, 0.92); ctx.set_dash([22, 14]); ctx.move_to(*pts[0])
        cp = prog * (len(pts) - 1)
        for i in range(len(pts) - 1):
            if cp >= i + 1: ctx.line_to(*pts[i + 1]); last_pt = pts[i + 1]
            elif cp > i:
                f = cp - i; last_pt = (pts[i][0]+(pts[i+1][0]-pts[i][0])*f, pts[i][1]+(pts[i+1][1]-pts[i][1])*f)
                ctx.line_to(*last_pt); break
        ctx.stroke()
        overlay_cairo_on_rgb(img, surf)
        paste_sprite(img, "ship_warship_2d.png", last_pt[0], last_pt[1] - 24, width=165)
        draw_label_pill(img, 965, 195, "NAM HÁN: 2 VẠN QUÂN + HÀNG TRĂM CHIẾN THUYỀN", bg=(255, 205, 210), text_col=(150, 20, 20), font_size=20)
        draw_stamp(img, 640, 345, "CÕNG RẮN CẮN GÀ NHÀ!", color=(215, 32, 39), angle=-7, scale=ease_out_back(dt / 0.28), font_size=50)
        return img

def render_s05(t, dur, env):
    if t < 60.0:
        img = get_bg("bg_cung_dien_trieu_dinh.png")
        surf, ctx = new_cairo()
        if t > 20.0:
            draw_winter_rain(ctx, t, count=36)
        overlay_cairo_on_rgb(img, surf)
        if t > 20.0:
            paste_sprite(img, "scenery_may_den_sam_set.png", 260, 120, width=230)
            paste_sprite(img, "scenery_may_den_sam_set.png", 1020, 120, width=230)
        paste_hq_character(img, 360, 505, scale=1.28, role="tieuich", mood="pointing" if t > 18.0 else "chill", talk=env if 18.0 < t < 51.0 else 0.0, facing=1, t=t)
        paste_hq_character(img, 930, 505, scale=1.28, role="hoangthao", mood="smug", facing=-1, t=t)
        draw_label_pill(img, 640, 52, "LÃO QUÂN SƯ TIÊU ÍCH CẢNH BÁO MƯA DẦM GIÓ BẤC", bg=(202, 240, 248), font_size=24)
        if 19.0 < t < 51.0:
            draw_speech_bubble(img, 540, 225, "Cuối đông mưa dầm tầm tã,\ncon nước Bạch Đằng hiểm trở!\nChớ khinh suất trước Ngô Quyền!", tail_dir="bottom", bg=(255, 253, 231), font_size=23, scale=ease_out_back((t - 19.0) / 0.25))
        return img
    else:
        dt = t - 60.0
        img = get_bg("bg_comic_radial_red.png", fallback_hex="#FF595E")
        paste_hq_character(img, 640 + math.sin(dt * 55) * 7, 485, scale=1.85, role="hoangthao", mood="shout", talk=env if dt < 16.0 else 0.0, facing=-1, t=t)
        paste_sprite(img, "sticker_anger_vein.png", 765, 265, width=95)
        if dt < 3.5:
            draw_stamp(img, 640, 165, "ÔNG IM [BÍP!] CÁI MỒM ĐI!", color=(20, 20, 25), angle=-5, scale=ease_out_back(dt / 0.20), font_size=50)
        else:
            draw_speech_bubble(img, 955, 210, "GIÓ ĐÔNG BẮC THUẬN BUỒM!\nKHỞI HÀNH NGAY!", tail_dir="left", bg=(255, 249, 196), font_size=25, scale=ease_out_back((dt - 3.5) / 0.25))
        return img

def render_s06(t, dur, env):
    if t < 26.0:
        img = get_bg("thanh_dai_la.jpg")
        paste_sprite(img, "scenery_cong_thanh.png", 640, 390, width=520)
        paste_sprite(img, "scenery_ngua_chien.png", 210, 555, width=210)
        if t < 11.5:
            paste_hq_character(img, 395, 510, scale=1.26, role="ngoquyen", mood="shout", talk=env, facing=1, t=t)
            paste_hq_character(img, 865, 525, scale=1.18, role="kieu", mood="panic", facing=-1, t=t)
        elif t < 16.5:
            surf, ctx = new_cairo()
            draw_cartoon_melee_dust(ctx, 640, 470, t, scale=1.9)
            overlay_cairo_on_rgb(img, surf)
            paste_sprite(img, "sticker_fight_cloud.png", 640, 455, width=320)
            draw_stamp(img, 640, 210, "THẦN TỐC XỬ GỌN!", color=(230, 80, 20), angle=-7, font_size=54)
        else:
            paste_hq_character(img, 405, 515, scale=1.26, role="ngoquyen", mood="thumbsup", facing=1, t=t)
            paste_hq_character(img, 865, 555, scale=1.15, role="kieu", mood="smug", dead=True, t=t)
            draw_stamp(img, 865, 295, "XIN VĨNH BIỆT CỤ!", color=(215, 32, 39), angle=9, scale=ease_out_back((t - 16.5) / 0.25), font_size=46)
        draw_label_pill(img, 310, 52, "ÁI CHÂU → THÀNH ĐẠI LA (ĐÁNH PHỦ ĐẦU)", bg=(255, 243, 176))
        return img
    else:
        dt = t - 26.0
        img = get_bg("bg_comic_halftone_blue.png", fallback_hex="#264653")
        paste_hq_character(img, 640 + math.sin(dt * 45) * 6, 495, scale=1.72, role="hoangthao", mood="panic", talk=env, facing=1, t=t)
        paste_sprite(img, "sticker_exclamation.png", 455, 250, width=90)
        paste_sprite(img, "sticker_sweat_drop.png", 780, 285, width=85)
        draw_speech_bubble(img, 945, 210, "NỘI ỨNG TOANG RỒI?!\nCÁI QUÁI GÌ THẾ NÀY?!", tail_dir="left", bg=(255, 249, 196), font_size=24, scale=ease_out_back(dt / 0.25))
        return img

def render_s07(t, dur, env):
    # NO bg_ngo_quyen_strategy.png! 100% dynamic animated weather + tide + Ngo Quyen HQ puppet!
    if t < 24.0:
        img = get_bg("bg_bo_song_bien.png")
        surf, ctx = new_cairo()
        draw_winter_rain(ctx, t, count=38)
        # Animated Northeast Monsoon Wind arrows
        ctx.set_source_rgba(0.95, 0.98, 1.0, 0.85); ctx.set_line_width(7.0)
        for wy in [180, 275, 370]:
            wx = 1120 - ((t * 260 + wy) % 980)
            ctx.move_to(wx + 120, wy); ctx.line_to(wx, wy + 25); ctx.stroke()
        overlay_cairo_on_rgb(img, surf)
        paste_sprite(img, "scenery_may_den_sam_set.png", 980, 120, width=260)
        paste_sprite(img, "ship_warship_2d.png", 940 - (t * 28) % 520, 485, width=230)
        draw_label_pill(img, 640, 52, "BÍ MẬT THỜI TIẾT: GIÓ MÙA ĐÔNG BẮC (THÁNG 11–12/938)", bg=(202, 240, 248), font_size=24)
        draw_speech_bubble(img, 320, 235, "Tại sao đánh mùa đông?\nGió mùa Đông Bắc đẩy tàu\nNam Hán xuôi thẳng cửa biển!", bg=(255, 253, 231), font_size=22)
        return img
    elif t < 44.0:
        dt = t - 24.0
        surf, ctx = new_cairo()
        ctx.set_source_rgb(*hex_rgb("#BDE0FE")); ctx.rectangle(0, 0, W, H); ctx.fill()
        ctx.set_source_rgb(*hex_rgb("#7F5539")); ctx.rectangle(0, 560, W, 160); ctx.fill()
        # Tide wave sine animation (3-4m diurnal tide)
        tide_h = math.sin(dt * 0.7) * 0.5 + 0.5
        wy = 490 - 210 * tide_h
        ctx.set_source_rgba(0.12, 0.52, 0.88, 0.72)
        ctx.move_to(0, wy)
        for x in range(0, W + 40, 40):
            ctx.line_to(x, wy + math.sin(x * 0.02 + t * 4.5) * 8)
        ctx.line_to(W, 560); ctx.line_to(0, 560); ctx.close_path(); ctx.fill()
        img = cairo_to_rgb(surf)
        paste_sprite(img, "scenery_mat_troi_hq.png", 180, 130, width=130)
        paste_sprite(img, "scenery_mat_trang.png", 1090, 130, width=120)
        draw_label_pill(img, 640, 54, "CHẾ ĐỘ NHẬT TRIỀU BẠCH ĐẰNG: 1 CHU KỲ/NGÀY — CHÊNH 3 ĐẾN 4 MÉT!", bg=(255, 243, 176), font_size=23)
        draw_label_pill(img, 640, int(wy) - 28, "TRIỀU CƯỜNG (NGẬP CỌC)" if tide_h > 0.5 else "TRIỀU KỆT (LỘ RỪNG CỌC!)", bg=(255, 205, 210) if tide_h <= 0.5 else (202, 240, 248), font_size=22)
        return img
    else:
        dt = t - 44.0
        img = get_bg("bg_chien_truong_doi_nui.png")
        paste_sprite(img, "scenery_leu_trai.png", 190, 470, width=270)
        paste_sprite(img, "scenery_bui_co.png", 1110, 625, width=220)
        paste_hq_character(img, 420, 505, scale=1.35, role="ngoquyen", mood="pointing", talk=env, facing=1, t=t)
        paste_hq_character(img, 920, 515, scale=1.12, role="duong", mood="chill", facing=-1, t=t)
        paste_sprite(img, "sticker_lightbulb.png", 420, 275, width=85)
        draw_label_pill(img, 640, 52, "DIỆU KẾ NGÔ QUYỀN — DÙNG THIÊN NHIÊN LÀM VŨ KHÍ!", bg=(255, 243, 176), font_size=24)
        draw_speech_bubble(img, 760, 215, "Đóng cọc gỗ lim bịt sắt!\nTriều lên dụ địch vào,\nTriều rút khóa chặt đường về!", tail_dir="left", bg=(255, 253, 231), font_size=23, scale=ease_out_back(dt / 0.25))
        if dt > 22.0:
            draw_stamp(img, 860, 420, "THUA GIA CÁT ĐÚNG CÁI QUẠT!", color=(192, 57, 43), angle=-6, scale=ease_out_back((dt - 22.0) / 0.25), font_size=38)
        return img

def render_s08(t, dur, env):
    if t < 26.0:
        img = get_bg("bg_stakes_construction.png")
        surf, ctx = new_cairo()
        draw_winter_rain(ctx, t, count=36)
        overlay_cairo_on_rgb(img, surf)
        paste_hq_character(img, 260, 535, scale=1.08, role="danlang", mood="shout", facing=1, t=t)
        paste_hq_character(img, 1020, 535, scale=1.08, role="linh_vn", mood="pointing", facing=-1, t=t, prop_override="prop_coc_bach_dang_hq.png")
        draw_label_pill(img, 640, 52, "ĐÊM ĐÔNG GIÁ RÉT — TOÀN DÂN ĐÓNG NGHÌN CỌC LIM BỊT SẮT", bg=(255, 243, 176), font_size=24)
        return img
    else:
        dt = t - 26.0
        surf, ctx = new_cairo()
        ctx.set_source_rgb(*hex_rgb("#BDE0FE")); ctx.rectangle(0, 0, W, H); ctx.fill()
        ctx.set_source_rgb(*hex_rgb("#7F5539")); ctx.rectangle(0, 540, W, 180); ctx.fill()
        for sx in [190, 320, 450, 580, 710, 840, 970, 1100]:
            ctx.set_line_width(4.5); ctx.set_source_rgb(*hex_rgb("#9C6644")); ctx.rectangle(sx - 13, 380, 26, 175); ctx.fill_preserve()
            ctx.set_source_rgb(0.1, 0.1, 0.12); ctx.stroke()
            ctx.set_source_rgb(*hex_rgb("#E5E8E8")); ctx.move_to(sx - 16, 380); ctx.line_to(sx, 334); ctx.line_to(sx + 16, 380); ctx.close_path(); ctx.fill_preserve(); ctx.stroke()
        wy = 505 - 215 * ease_out_cubic(min(1.0, dt / 6.0))
        ctx.set_source_rgba(0.14, 0.54, 0.90, 0.68)
        ctx.move_to(0, wy)
        for x in range(0, W + 40, 40): ctx.line_to(x, wy + math.sin(x * 0.02 + t * 4.5) * 7)
        ctx.line_to(W, 545); ctx.line_to(0, 545); ctx.close_path(); ctx.fill()
        img = cairo_to_rgb(surf)
        draw_label_pill(img, 640, 54, "TRIỀU CƯỜNG PHỦ PHẲNG LÌ — BẪY TỬ THẦN VÔ HÌNH!", bg=(202, 240, 248), font_size=25)
        if dt > 20.0:
            draw_speech_bubble(img, 640, 200, "Mưa dầm gió bấc tràn về\nThuyền to cậy sức mải mê tiến vào\nNào ngờ nước rút ào ào\nCọc lim bịt sắt đón chào quân xâm!", bg=(255, 253, 231), font_size=23, scale=ease_out_back((dt - 20.0) / 0.25))
        return img

def render_s09(t, dur, env):
    img = render_bach_dang_museum_map(t, phase="layout", progress=min(1.0, t / 14.0))
    if t > 52.0:
        draw_stamp(img, 640, 340, "TUYỆT ĐỐI ĐIỆN ẢNH!", color=(215, 32, 39), angle=-6, scale=ease_out_back((t - 52.0) / 0.25), font_size=56)
    return img

def render_s10(t, dur, env):
    if t < 32.0:
        surf, ctx = new_cairo()
        ctx.set_source_rgb(*hex_rgb("#BDE0FE")); ctx.rectangle(0, 0, W, H); ctx.fill()
        ctx.set_source_rgb(*hex_rgb("#A3B18A")); ctx.arc(240, 520, 260, math.pi, 2*math.pi); ctx.fill(); ctx.arc(980, 520, 310, math.pi, 2*math.pi); ctx.fill()
        ctx.set_source_rgb(*hex_rgb("#7F5539")); ctx.rectangle(0, 545, W, 175); ctx.fill()
        for sx in [190, 320, 450, 580, 710, 840, 970, 1100]:
            ctx.set_line_width(4.0); ctx.set_source_rgb(*hex_rgb("#9C6644")); ctx.rectangle(sx - 12, 385, 24, 170); ctx.fill_preserve()
            ctx.set_source_rgb(0.1, 0.1, 0.12); ctx.stroke()
            ctx.set_source_rgb(*hex_rgb("#E5E8E8")); ctx.move_to(sx - 15, 385); ctx.line_to(sx, 340); ctx.line_to(sx + 15, 385); ctx.close_path(); ctx.fill_preserve(); ctx.stroke()
        wy = 295 + math.sin(t * 3.0) * 5
        ctx.set_source_rgba(0.14, 0.54, 0.90, 0.68); ctx.move_to(0, wy)
        for x in range(0, W + 40, 40): ctx.line_to(x, wy + math.sin(x * 0.02 + t * 4.5) * 7)
        ctx.line_to(W, 545); ctx.line_to(0, 545); ctx.close_path(); ctx.fill()
        img = cairo_to_rgb(surf)
        decoy_x = max(160, 1060 - (t * 44) % 820)
        paste_sprite(img, "scenery_thuyen_nho.png", decoy_x, wy - 28, width=155)
        paste_sprite(img, "ship_warship_2d.png", decoy_x + 340, wy - 65, width=300)
        paste_sprite(img, "ship_warship_2d.png", decoy_x + 640, wy - 60, width=270)
        draw_label_pill(img, 640, 52, "NGUYỄN TẤT TỐ THẢ THÍNH CÀ KHỊA — NHỬ ĐỊCH QUA BÃI CỌC!", bg=(255, 205, 210), font_size=24)
        draw_speech_bubble(img, decoy_x, wy - 145, "LÊU LÊU!\nĐUỔI BẮT ĐÊ!", bg=(255, 249, 196), font_size=23)
        return img
    else:
        dt = t - 32.0
        img = get_bg("bg_harbor_rally.png")
        paste_hq_character(img, 640, 505, scale=1.50, role="hoangthao", mood="shout", talk=env if dt < 16.0 else 0.0, facing=-1, t=t)
        paste_sprite(img, "sticker_anger_vein.png", 740, 290, width=85)
        draw_speech_bubble(img, 340, 225, "BỎ ĐỘI HÌNH DÒ ĐƯỜNG!\nĐUỔI THEO BĂM VẰM\nBỌN CHÚNG CHO TA!", tail_dir="right", bg=(255, 224, 224), font_size=24, scale=ease_out_back(dt / 0.25))
        return img

def render_s11(t, dur, env):
    if t < 18.0:
        img = render_bach_dang_museum_map(t, phase="pincer", progress=min(1.0, t / 12.0))
        draw_label_pill(img, 640, 670, "QUA GIỜ NGỌ: THỦY TRIỀU RÚT CỰC NHANH RA CỬA NAM TRIỆU!", bg=(255, 243, 176), font_size=22)
        return img
    else:
        dt = t - 18.0
        img = get_bg("bg_comic_radial_yellow.png", fallback_hex="#FFB703")
        paste_hq_character(img, 410, 485, scale=1.60, role="ngoquyen", mood="shout", talk=env, facing=1, t=t)
        paste_sprite(img, "sticker_exclamation.png", 260, 240, width=90)
        draw_speech_bubble(img, 895, 265, "THỜI CƠ ĐÃ ĐIỂM!\nNỔI TRỐNG TỔNG PHẢN CÔNG!\nKHÔNG CHO MỘT THUYỀN NÀO VỀ!", tail_dir="left", text_col=(180, 20, 20), bg=(255, 253, 231), font_size=26, scale=ease_out_back(dt / 0.25))
        if dt > 17.5:
            draw_stamp(img, 885, 485, "XÔNG LÊN!", color=(215, 32, 39), angle=-8, scale=ease_out_back((dt - 17.5) / 0.22), font_size=60)
        return img

def render_s12(t, dur, env):
    if t < 18.0:
        return render_bach_dang_museum_map(t, phase="pincer", progress=1.0)
    else:
        dt = t - 18.0
        img = get_bg("bg_stakes_ambush.png")
        paste_sprite(img, "scenery_coc_bach_dang_cum.png", 340, 580, width=290)
        paste_sprite(img, "scenery_coc_bach_dang_cum.png", 940, 580, width=290)
        surf, ctx = new_cairo()
        draw_raging_fire_and_arrows(ctx, t, intensity=1.15)
        draw_cartoon_melee_dust(ctx, 310, 415, t, scale=1.15)
        draw_cartoon_melee_dust(ctx, 970, 425, t + 0.5, scale=1.15)
        overlay_cairo_on_rgb(img, surf)
        draw_stamp(img, 640, 155, "XIÊN NHƯ BÚN CHẢ!", color=(215, 32, 39), angle=-7, scale=ease_out_back(dt / 0.25), font_size=60)
        if dt > 17.5:
            draw_stamp(img, 640, 565, "KIẾP NẠN THỨ 82!", color=(20, 20, 25), angle=5, scale=ease_out_back((dt - 17.5) / 0.25), font_size=50)
        return img

def render_s13(t, dur, env):
    if t < 24.0:
        return render_bach_dang_museum_map(t, phase="infantry", progress=1.0)
    else:
        dt = t - 24.0
        img = get_bg("Tran-bach-Dang-01.jpg", fallback_hex="#264653")
        paste_sprite(img, "scenery_bui_tre.png", 120, 480, width=220)
        paste_sprite(img, "scenery_khoi_bui.png", 640, 560, width=420)
        paste_hq_character(img, 310, 515, scale=1.18, role="linh_vn", mood="shout", facing=1, t=t, prop_override="prop_cung_ten.png")
        paste_hq_character(img, 915, 535, scale=1.28, role="hoangthao", mood="panic", dead=dt > 12.0, facing=-1, t=t)
        surf, ctx = new_cairo()
        draw_raging_fire_and_arrows(ctx, t, intensity=0.85)
        overlay_cairo_on_rgb(img, surf)
        draw_label_pill(img, 640, 52, "BỘ BINH ĐỖ CẢNH THẠC PHỤC KÍCH — LƯU HOẰNG THÁO TỬ TRẬN!", bg=(255, 205, 210), text_col=(150, 20, 20), font_size=23)
        if dt > 20.0:
            draw_stamp(img, 640, 260, "CÒN CÁI NỊT!", color=(215, 32, 39), angle=-9, scale=ease_out_back((dt - 20.0) / 0.25), font_size=62)
        return img

def render_s14(t, dur, env):
    if t < 25.0:
        img = get_bg("bg_cung_dien_trieu_dinh.png")
        paste_hq_character(img, 640, 505, scale=1.42, role="luucung", mood="sad", facing=-1, t=t)
        paste_sprite(img, "sticker_sweat_drop.png", 735, 345, width=75)
        paste_sprite(img, "sticker_dizzy_stars.png", 640, 265, width=155)
        draw_label_pill(img, 640, 52, "HẢI MÔN: VUA NAM HÁN LƯU CUNG ÔM MẶT KHÓC RỐNG!", bg=(220, 235, 248), font_size=24)
        if t > 14.5:
            draw_stamp(img, 640, 215, "HƠN 70 TUỔI CHƯA THẤY CẢNH NÀY!", color=(180, 20, 20), angle=-5, scale=ease_out_back((t - 14.5) / 0.25), font_size=38)
        return img
    else:
        dt = t - 25.0
        img = get_bg("bg_coronation_939.png")
        paste_hq_character(img, 640, 505, scale=1.45, role="ngoquyen_king", mood="thumbsup", facing=1, t=t)
        draw_label_pill(img, 640, 52, "MÙA XUÂN 939 — NGÔ QUYỀN XƯNG VƯƠNG TẠI CỔ LOA", bg=(255, 243, 176), font_size=25)
        if dt > 3.0:
            draw_stamp(img, 640, 210, "CHẤM DỨT 1.000 NĂM BẮC THUỘC!", color=(192, 57, 43), angle=-4, scale=ease_out_back((dt - 3.0) / 0.25), font_size=44)
        if dt > 17.0:
            draw_stamp(img, 970, 520, "10 ĐIỂM!", color=(30, 130, 76), angle=8, scale=ease_out_back((dt - 17.0) / 0.25), font_size=52)
        return img

def render_s15(t, dur, env):
    surf, ctx = new_cairo()
    ctx.set_source_rgb(*hex_rgb("#264653")); ctx.rectangle(0, 0, W, H); ctx.fill()
    draw_rounded_rect(ctx, 56, 46, 1168, 628, 24); ctx.set_source_rgb(*hex_rgb("#2A9D8F")); ctx.fill_preserve()
    ctx.set_line_width(8); ctx.set_source_rgb(*hex_rgb("#E9C46A")); ctx.stroke()
    img = cairo_to_rgb(surf)
    paste_hq_character(img, 185, 535, scale=1.08, role="host", mood="pointing", talk=env, facing=1, t=t)
    draw_label_pill(img, 640, 108, "3 BÀI HỌC KINH ĐIỂN CHUẨN SÁCH GIÁO KHOA", bg=(255, 243, 176), font_size=28)
    for at, cy, txt, col in [
        (7.5,  245, "1. BIẾN THIÊN THỜI (GIÓ BẤC, NHẬT TRIỀU) THÀNH VŨ KHÍ", (255, 255, 255)),
        (22.0, 385, "2. ĐÁNH PHỦ ĐẦU — DỌN SẠCH NỘI GIÁN KIỀU CÔNG TIỄN", (255, 249, 196)),
        (36.0, 525, "3. SỨC MẠNH ĐẠI ĐOÀN KẾT QUÂN VÀ DÂN ĐẠI VIỆT", (202, 240, 248)),
    ]:
        if t >= at:
            draw_label_pill(img, 710, cy, txt, bg=col, font_size=24)
    return img

def render_s16(t, dur, env):
    img = get_bg("bg_tra_da_outro.png")
    paste_sprite(img, "scenery_ban_tra_da.png", 260, 585, width=320)
    paste_hq_character(img, 180, 510, scale=1.18, role="host", mood="thumbsup", talk=env, facing=1, t=t)
    draw_label_pill(img, 640, 52, "GÓC TRÀ ĐÁ VỈA HÈ — 3 BÀI HỌC ĐỜI THƯỜNG", bg=(255, 243, 176), font_size=25)
    if t >= 5.0:  draw_label_pill(img, 725, 160, "1. XEM DỰ BÁO THỜI TIẾT & NGHE LỜI CỐ VẤN — ĐỪNG GÁY SỚM!", bg=(255, 205, 210), font_size=21)
    if t >= 15.5: draw_label_pill(img, 725, 245, "2. TUYỆT ĐỐI KHÔNG PHẢN THẦY BÁN ĐỨNG ĐỒNG ĐỘI!", bg=(245, 238, 255), font_size=21)
    if t >= 24.5: draw_label_pill(img, 725, 330, "3. GẶP ĐỐI THỦ TO XÁC: DÙNG CÁI ĐẦU KÉO VỀ SÂN NHÀ!", bg=(202, 240, 248), font_size=21)
    if t >= 34.5:
        draw_speech_bubble(img, 750, 460, "Tàu to cậy sức nghênh ngang\nGặp ngay bãi cọc tan hoang cả đàn\nRa đường chớ vội gáy càn\nKẻo rồi sập bẫy nát tan đường về!", bg=(255, 253, 231), font_size=22, scale=ease_out_back((t - 34.5) / 0.25))
    if t >= 47.0:
        draw_stamp(img, 640, 610, "ĐĂNG KÝ PHÒNG LAB TÁM CHUYỆN NHÉ!", color=(215, 32, 39), angle=-3, scale=ease_out_back((t - 47.0) / 0.25), font_size=40)
    return img

RENDERERS = {
    "SCENE_01": render_s01, "SCENE_02": render_s02, "SCENE_03": render_s03, "SCENE_04": render_s04,
    "SCENE_05": render_s05, "SCENE_06": render_s06, "SCENE_07": render_s07, "SCENE_08": render_s08,
    "SCENE_09": render_s09, "SCENE_10": render_s10, "SCENE_11": render_s11, "SCENE_12": render_s12,
    "SCENE_13": render_s13, "SCENE_14": render_s14, "SCENE_15": render_s15, "SCENE_16": render_s16,
}

def render_scene_frame(sid, t, dur, env):
    spec = _SCENE_SPECS.get(sid)
    if spec and spec.get("shots"):
        roles = cartoon_declarative.merge_roles(ROLE_SPEC, _CUSTOM_ROLES)
        return cartoon_declarative.render_declarative_scene(
            spec, t, dur, env, sys.modules[__name__], role_map=roles
        )
    if sid in RENDERERS:
        return RENDERERS[sid](t, dur, env)
    raise KeyError(f"Unknown scene renderer id: {sid}")


def render_scene_worker(args):
    sid, sdur, env_list, clip_path = args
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
        rgb = render_scene_frame(sid, f / FPS, sdur, float(env_list[min(f, len(env_list) - 1)]))
        proc.stdin.write(rgb.tobytes())
    proc.stdin.close()
    err = proc.stderr.read()
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg {sid} failed: {err.decode('utf-8', errors='replace')}")
    return sid, nf, time.time() - t0


def run_synthetic_benchmark(workers=0):
    """Run an in-memory 120-frame CPU benchmark on the procedural museum map scene."""
    t0 = time.time()
    fn = RENDERERS["SCENE_09"]
    for f in range(120):
        fn(f / FPS, 25.0, 0.5)
    dt = time.time() - t0
    fps_speed = 120.0 / max(dt, 1e-6)
    n_workers = workers if workers > 0 else max(1, min(4, os.cpu_count() or 2))
    est_total = (455.0 * FPS) / (fps_speed * n_workers)
    print(
        f"BENCHMARK SCENE_09 (Procedural): 120 frames in {dt:.2f}s ({fps_speed:.1f} fps/core) "
        f"-> Est full render ({n_workers} workers): ~{est_total / 60:.1f} min!"
    )


def validate_episode_inputs(sb, audio_dir, sfx_root, assets_dir=""):
    """Fail fast if any storyboard scene renderer, audio, foley, or SFX file is missing."""
    locale = sb.get("locale", "vi")
    missing_errors = []
    for sc in sb.get("scenes", []):
        sid = sc.get("id", "<missing>")
        has_shots = isinstance(sc.get("shots"), list) and len(sc.get("shots")) > 0
        if not has_shots and sid not in RENDERERS:
            missing_errors.append(f"Unknown scene renderer id (and no declarative shots): {sid}")
        for af in sc.get("audio", []):
            ap = resolve_audio_path(audio_dir, af)
            if not os.path.isfile(ap):
                missing_errors.append(f"Missing scene audio ({sid}): {ap}")
        for fo in sc.get("foley", []):
            fp = resolve_foley_path(sfx_root, assets_dir, fo["file"], locale=locale)
            if not os.path.isfile(fp):
                missing_errors.append(f"Missing foley audio ({sid}): {fp}")
        for sx in sc.get("sfx", []):
            sp = resolve_sfx_path(sfx_root, audio_dir, sx["file"])
            if not os.path.isfile(sp):
                missing_errors.append(f"Missing sfx audio ({sid}): {sp}")
    if missing_errors:
        raise FileNotFoundError(
            "Pre-render validation failed:\n  - " + "\n  - ".join(missing_errors)
        )


def _save_qc_sheets(sb, seg_durs, assets_dir, ep_dir, out_dir):
    custom_roles = sb.get("roles") or {}
    scene_specs = {sc["id"]: sc for sc in sb.get("scenes", []) if "id" in sc}
    init_worker(assets_dir, ep_dir, custom_roles=custom_roles, scene_specs=scene_specs)
    scenes = sb.get("scenes", [])
    n_sc = len(scenes)
    rows = max(3, int(math.ceil(max(1, n_sc) / 4.0)))
    sheet = Image.new("RGB", (426 * 4, 240 * rows), (20, 20, 20))
    for idx, sc in enumerate(scenes):
        dur_sc = seg_durs[idx] if idx < len(seg_durs) else 30.0
        t_sample = float(sc.get("qc_at", min(15.0, dur_sc * 0.5)))
        im = render_scene_frame(sc["id"], t_sample, dur_sc, 0.6).resize((426, 240), Image.LANCZOS)
        sheet.paste(im, ((idx % 4) * 426, (idx // 4) * 240))
    qc_generic = os.path.join(out_dir, "qc_scenes.png")
    qc_numbered = os.path.join(out_dir, f"qc_{n_sc}scenes.png")
    sheet.save(qc_generic)
    if qc_numbered != qc_generic:
        shutil.copyfile(qc_generic, qc_numbered)
    if n_sc == 16:
        shutil.copyfile(qc_generic, os.path.join(out_dir, "qc_12scenes.png"))
    print(f"[QC] Saved {qc_generic} and {qc_numbered}")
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

    validate_episode_inputs(sb, audio_dir, sfx_root, assets_dir=assets_dir)

    locale = sb.get("locale", "vi")
    custom_roles = sb.get("roles") or {}
    scene_specs = {sc["id"]: sc for sc in sb.get("scenes", []) if "id" in sc}

    if qc_only:
        seg_durs_qc = []
        for sc in sb["scenes"]:
            if sc.get("audio"):
                parts = [load_audio_any(resolve_audio_path(audio_dir, af), norm_peak=0.88) for af in sc["audio"]]
                joined = np.concatenate(parts) if len(parts) > 1 else parts[0]
                seg_durs_qc.append(max(1.0, len(joined) / SR))
            else:
                seg_durs_qc.append(float(sc.get("dur", 30.0)))
        _save_qc_sheets(sb, seg_durs_qc, assets_dir, ep_dir, out_dir)
        print(f"[QC-ONLY] Done in {time.time() - t_start:.1f}s")
        return

    # 1. Build master audio track (100% original TTS + original Share_SFX_Cartoon foley/SFX!)
    seg_audios, seg_envs, seg_durs, offsets = [], [], [], []
    cur_t, gap = 0.0, 0.18
    mute_ranges = []
    for sc in sb["scenes"]:
        parts = [load_audio_any(resolve_audio_path(audio_dir, af), norm_peak=0.88) for af in sc["audio"]]
        joined = np.concatenate(parts) if len(parts) > 1 else parts[0]
        seg_audios.append(joined)
        d = len(joined) / SR
        seg_durs.append(d)
        seg_envs.append(compute_envelope(joined, FPS).tolist())
        offsets.append(cur_t)
        if isinstance(sc.get("mute_bgm"), list) and len(sc["mute_bgm"]) >= 2:
            mute_ranges.append((cur_t + float(sc["mute_bgm"][0]), cur_t + float(sc["mute_bgm"][1])))
        elif sc.get("mute_bgm_tail") is not None:
            mute_ranges.append((cur_t + max(0.0, d - float(sc["mute_bgm_tail"])), cur_t + d))
        elif not sc.get("shots") and sc["id"] in ("SCENE_05", "SCENE_11"):
            mute_ranges.append((cur_t + max(0.0, d - 16.0), cur_t + d))
        cur_t += d + gap

    total_dur = cur_t + 0.5
    n_master = int(math.ceil(total_dur * SR))
    master = np.zeros(n_master, dtype=np.float32)
    master += make_subtle_bgm(total_dur, mute_ranges, n_samples=n_master)

    for idx, sc in enumerate(sb["scenes"]):
        off = offsets[idx]
        mix_sfx(master, seg_audios[idx], off)
        for fo in sc.get("foley", []):
            p = resolve_foley_path(sfx_root, assets_dir, fo["file"], locale=locale)
            mix_sfx(master, load_audio_any(p, norm_peak=fo.get("vol", 0.58)), off + fo["at"])
        for sx in sc.get("sfx", []):
            p = resolve_sfx_path(sfx_root, ep_dir, sx["file"])
            mix_sfx(master, load_audio_any(p, norm_peak=sx.get("vol", 0.42)), off + sx["at"])
        for bt in sc.get("bleep_at", []):
            mix_sfx(master, sfx_bleep(), off + bt)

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
    print(f"[TURBO v5] Render song song {n_sc} cảnh ({total_dur/60:.1f} phút) với {workers} luồng CPU @ {FPS}fps -> upscale 1080p...")
    jobs, clip_paths = [], []
    for idx, sc in enumerate(sb["scenes"]):
        cp = os.path.join(tmp_dir, f"{sc['id']}.mp4")
        clip_paths.append(cp)
        jobs.append((sc["id"], seg_durs[idx] + gap, seg_envs[idx], cp))

    with ProcessPoolExecutor(
        max_workers=workers,
        initializer=init_worker,
        initargs=(assets_dir, ep_dir, custom_roles, scene_specs),
    ) as ex:
        for sid, nf, dt in ex.map(render_scene_worker, jobs):
            print(f"  [OK] {sid} ({nf} frames) in {dt:.1f}s")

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
    print(f"\n[DONE] Rendered 1080p MP4 in {(time.time()-t_start)/60:.1f} min -> {out_mp4}")

    # 4. Generate QC contact sheets
    try:
        _save_qc_sheets(sb, seg_durs, assets_dir, ep_dir, out_dir)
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
            print("[NOTE] Video saved at:", out_mp4, "|", e)


if __name__ == "__main__":
    main()
