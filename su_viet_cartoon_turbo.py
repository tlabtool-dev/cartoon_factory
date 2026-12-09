import os
import sys
import json
import math
import time
import wave
import shutil
import subprocess
from concurrent.futures import ProcessPoolExecutor
import numpy as np
import cairo
from PIL import Image, ImageDraw, ImageFont

# ==============================================================================
# SỬ VIỆT CARTOON ENGINE v5.0 PRO SYNC HQ — Phòng Lab Tám Chuyện
# - Dedicated Five Dynasties China Map (map_ngu_dai_thap_quoc_938.png)
# - Clean Historic & Painted Backgrounds (ZERO overlapping scenery props!)
# - Throne Staging: Emperor Luu Cung seated on throne in S04 & S05
# - Lined Silver/White Beard + Animated Lip-Sync Mouth DRAWN ABOVE Beard
# - 180-deg Sword Rotation Fix (pointing outward/upward, never inward!)
# - Dai Viet Command Tent Generals Council (bg_leu_chi_huy_hq.png)
# - Realistic 2D Illustrated Bach Dang Tactical Map (map_bach_dang_938_hq.png)
# - Beat-Synced Audio-Visual Timing (exact WAV segment boundaries)
# - 4-Core Parallel 720p@15fps -> FFmpeg Lanczos 1080p + 16-Scene QC Sheet
# ==============================================================================

TEST_MODE = "--test-bench" in sys.argv
W, H = 1280, 720
FPS = 15
SR = 24000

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

# ---- Global Path Resolver ----
def resolve_dirs():
    ep_name = os.environ.get("EP_NAME", "Ep01_Bach_Dang_938")
    drive_root = os.environ.get("DRIVE_ROOT", "/content/drive/MyDrive")
    drive_carton = None
    for c in [
        os.environ.get("CARTON_DIR", ""),
        os.path.join(drive_root, "1. CÁ NHÂN", "carton"),
        os.path.join(drive_root, "carton"),
    ]:
        if c and os.path.exists(os.path.join(c, ep_name, "storyboard.json")):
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

    if drive_carton is None and os.environ.get("CI_HEADLESS") == "1":
        raise FileNotFoundError(f"CI_HEADLESS: Không thấy {ep_name}/storyboard.json trong {os.environ.get('CARTON_DIR')}")
    if drive_carton is None:
        print("[DRIVE API] Đang tải tài nguyên HQ & Foley gốc từ Google Drive API...")
        from google.colab import auth
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaIoBaseDownload
        auth.authenticate_user()
        service = build("drive", "v3")
        local_carton = "/content/carton_work"
        os.makedirs(local_carton, exist_ok=True)
        folder_map = {
            "Ep01_Bach_Dang_938": "15LugDMDIsfusE0P11JcWM5_qhTW06XC-",
            "Share_Core/pictures/armors": "1JywsNwBHmGG_lnd9vhxee3nnKHjYqiXK",
            "Share_Core/pictures/hats": "1-CLgSVXiABoMk1nUH4XBsUfbzuGCGgiv",
            "Share_Core/pictures/heads": "1tYN1TZ9By3aHuk_LxJJHgEoW0Fgrqu4G",
            "Share_Core/pictures/props": "1mAedNGKHH83EnZzpP9Ajql41oI8JEx-0",
            "Share_Core/pictures/backgrounds": "1peCVMym0d0XN3onpj4tGvSPrMYToZBCh",
            "Share_Core/pictures/scenery": "1DwBbwYEHCaz4aX-uk1F3RCzuPLwrxKd9",
            "Share_Core/pictures/stickers": "1Fi4pTj_dHlC17hgy8dAbmp6yqlWFCRaF",
            "Share_SFX_Cartoon/vocal_foley": "1VFtvIRmdeIHqBnPZ4FVqR3E2y7-B7lAW",
            "Share_SFX_Cartoon/battle_sword_impact": "129OPV7SiJto49455ZpSu6nzJyghrR_Pa",
            "Share_SFX_Cartoon/cartoon_ui_whoosh": "1WSGLTAaFLNCG5tpU77Nxnp23oXTofJ64",
            "Share_SFX_Cartoon/water_nature_weather": "1dvIHJ84MktaZ0bB9JBWaYMYPXqQLO9LR",
            "Share_SFX_Cartoon/music_drum_fanfare": "1EOKloGMWICPckqwy0J75zVxbi8joAfhJ",
            "Share_SFX_Cartoon/wood_ship_creak": "16A5Xx4pzXSQQMS86eQUsXGICVW01yDGR",
            "demo_03_bach_dang_studio": "12yora2WynX3zah0_gYG7uh31J0zwhTIf",
            "demo_02_bach_dang_bo_doi": "1XZKyjfDWSLBldS5KgZotlDA_xaqXGf7w",
        }
        for rel_dir, fid in folder_map.items():
            dst_dir = os.path.join(local_carton, rel_dir)
            os.makedirs(dst_dir, exist_ok=True)
            page_token = None
            while True:
                res = service.files().list(
                    q=f"'{fid}' in parents and trashed=false",
                    fields="nextPageToken, files(id, name, mimeType)", pageSize=100,
                    pageToken=page_token, supportsAllDrives=True, includeItemsFromAllDrives=True
                ).execute()
                for item in res.get("files", []):
                    if item["mimeType"] == "application/vnd.google-apps.folder":
                        continue
                    if not any(item["name"].lower().endswith(ext) for ext in (".wav", ".mp3", ".png", ".jpg", ".jpeg", ".json")):
                        continue
                    out_p = os.path.join(dst_dir, item["name"])
                    if os.path.exists(out_p) and os.path.getsize(out_p) > 0:
                        continue
                    req = service.files().get_media(fileId=item["id"], supportsAllDrives=True)
                    with open(out_p, "wb") as fh:
                        dl = MediaIoBaseDownload(fh, req)
                        done = False
                        while not done:
                            _, done = dl.next_chunk()
                page_token = res.get("nextPageToken")
                if not page_token:
                    break
        drive_carton = local_carton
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

def init_worker(assets_dir, ep_dir):
    global _ASSETS_DIR, _EP_DIR
    _ASSETS_DIR = assets_dir
    _EP_DIR = ep_dir

def find_asset_optional(filename):
    if not filename:
        return None
    for sub in _ASSET_SEARCH_SUBS:
        p = os.path.join(_ASSETS_DIR, sub, filename) if sub else os.path.join(_ASSETS_DIR, filename)
        if os.path.exists(p):
            return p
    p2 = os.path.join(_EP_DIR, filename)
    if os.path.exists(p2):
        return p2
    return None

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

def paste_hq_character(rgb_img, cx, cy, scale=1.0, role="ngoquyen", mood="smug", talk=0.0, facing=1, t=0.0, dead=False, prop_override=None, show_prop=True, seated=False):
    spec = ROLE_SPEC.get(role, ROLE_SPEC["ngoquyen"])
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
# REALISTIC 2D ILLUSTRATED BẠCH ĐẰNG 938 TACTICAL MAP RENDERER
# Uses map_bach_dang_938_hq.png (verified with 100px grid!)
# ==============================================================================
def render_bach_dang_museum_map(t, phase="layout", progress=1.0):
    img = get_bg("map_bach_dang_938_hq.png", crop_margin=0.0, fallback_hex="#EAD7B7")
    surf, ctx = new_cairo()

    # Bãi cọc bịt sắt (Red X & wooden stake markers across main channel north-east of Vũ Yên: (555, 315) -> (655, 405))
    ctx.set_source_rgba(1.0, 0.95, 0.90, 0.92); ctx.set_line_width(8.0)
    for k in range(7):
        frac = k / 6.0
        sx = 565 + 105 * frac
        sy = 335 + 85 * frac
        ctx.move_to(sx - 9, sy - 9); ctx.line_to(sx + 9, sy + 9)
        ctx.move_to(sx + 9, sy - 9); ctx.line_to(sx - 9, sy + 9); ctx.stroke()
    ctx.set_source_rgb(0.88, 0.12, 0.14); ctx.set_line_width(4.5)
    for k in range(7):
        frac = k / 6.0
        sx = 565 + 105 * frac
        sy = 335 + 85 * frac
        ctx.move_to(sx - 9, sy - 9); ctx.line_to(sx + 9, sy + 9)
        ctx.move_to(sx + 9, sy - 9); ctx.line_to(sx - 9, sy + 9); ctx.stroke()

    # 4 Red Naval Ambush Flanks aligned to 100px grid on map_bach_dang_938_hq.png
    p = min(1.0, progress)
    if phase in ("layout", "pincer", "infantry"):
        pulse = 1.0 + 0.10 * math.sin(t * 7.0)
        # 1. Sông Giá (top-left tributary: 120,105 -> 310,165)
        draw_arrow(ctx, 115, 102, 115 + 215*p, 102 + 65*p, width=10*pulse)
        # 2. Thượng nguồn Bạch Đằng (top-center: 390,35 -> 420,235)
        draw_arrow(ctx, 395, 35, 395 + 30*p, 35 + 205*p, width=12*pulse)
        # 3. Sông Chanh (top-right tributary: 960,65 -> 735,310)
        draw_arrow(ctx, 955, 72, 955 - 215*p, 72 + 230*p, width=10*pulse)
        # 4. Sông Cấm (mid-left tributary: 85,435 -> 395,385)
        draw_arrow(ctx, 95, 435, 95 + 295*p, 435 - 48*p, width=10*pulse)

    # 2 Red Infantry Ambush Brackets (West: Gia Viên/Lương Xâm; East bank: Quảng Yên)
    if phase in ("layout", "infantry"):
        ctx.set_source_rgba(0.86, 0.14, 0.16, 0.92); ctx.set_line_width(12)
        ctx.move_to(255, 255); ctx.curve_to(310, 315, 345, 395, 365, 475); ctx.stroke()
        ctx.move_to(545, 195); ctx.curve_to(625, 235, 695, 265, 765, 285); ctx.stroke()
        if phase == "infantry":
            draw_arrow(ctx, 320, 370, 465, 345, color=(0.95, 0.35, 0.10), width=10)
            draw_arrow(ctx, 640, 225, 595, 320, color=(0.95, 0.35, 0.10), width=10)

    # Enemy fleet dark-slate path (Cửa Nam Triệu -> between Đình Vũ & Vũ Yên -> up Bạch Đằng)
    if phase == "layout":
        draw_arrow(ctx, 1020, 645, 490, 290, color=(0.24, 0.28, 0.34), width=10)
    elif phase == "pincer":
        draw_arrow(ctx, 480, 275, 625, 375, color=(0.24, 0.28, 0.34), width=10)

    overlay_cairo_on_rgb(img, surf)

    # Ship icons on map
    if phase == "layout":
        frac = min(1.0, t / 18.0)
        paste_sprite(img, "ship_warship_2d.png", 955 - 240 * frac, 625 - 165 * frac, width=115)
    elif phase in ("pincer", "infantry"):
        for idx, (sx, sy) in enumerate([(575, 325), (625, 375), (675, 425)]):
            paste_sprite(img, "ship_warship_2d.png", sx + math.sin(t * 14 + idx) * 4, sy, width=92, angle=math.sin(t * 10 + idx) * 14)
            paste_sprite(img, "sticker_flame.png", sx, sy - 24, width=50)

    # Crisp Vietnamese map labels aligned to 100px grid
    draw_label_pill(img, 640, 40, "SA BÀN TRẬN BẠCH ĐẰNG 938 — 6 GỌNG KÌM MAI PHỤC", bg=(255, 243, 176), font_size=23)
    draw_label_pill(img, 175, 165, "SÔNG GIÁ\n(Thủy quân)", bg=(255, 224, 224), text_col=(150, 20, 20), font_size=16)
    draw_label_pill(img, 1015, 130, "SÔNG CHANH\n(Thủy quân)", bg=(255, 224, 224), text_col=(150, 20, 20), font_size=16)
    draw_label_pill(img, 165, 375, "SÔNG CẤM\n(Thủy quân)", bg=(255, 224, 224), text_col=(150, 20, 20), font_size=16)
    draw_label_pill(img, 240, 565, "GIA VIÊN - LƯƠNG XÂM\n(Bộ binh Đỗ Cảnh Thạc)", bg=(255, 235, 210), text_col=(140, 30, 10), font_size=16)
    draw_label_pill(img, 645, 155, "BỜ ĐÔNG (Dương Tam Kha)", bg=(255, 235, 210), text_col=(140, 30, 10), font_size=16)
    draw_label_pill(img, 625, 290, "BÃI CỌC BỊT SẮT", bg=(255, 205, 210), text_col=(175, 15, 15), font_size=17)
    draw_label_pill(img, 545, 420, "ĐẢO VŨ YÊN", bg=(232, 245, 224), text_col=(30, 60, 25), font_size=15)
    draw_label_pill(img, 885, 455, "ĐÌNH VŨ", bg=(232, 245, 224), text_col=(30, 60, 25), font_size=16)
    draw_label_pill(img, 1045, 655, "CỬA NAM TRIỆU (Địch vào)", bg=(220, 235, 248), text_col=(25, 40, 65), font_size=17)
    return img

# ==============================================================================
# 16 DYNAMIC SCENE RENDERERS (v5.0 PRO SYNC — Clean BGs + Exact Beat Timing)
# ==============================================================================
def render_s01(t, dur, env, beats):
    if t < 17.8:
        img = get_bg("bg_harbor_rally.png")
        paste_hq_character(img, 960, 520, scale=1.32, role="hoangthao", mood="pointing" if t < 8.5 else "smug", talk=env if t < 8.5 else 0.0, facing=-1, t=t)
        paste_hq_character(img, 280, 555, scale=0.95, role="linh_han", mood="chill", facing=1, t=t)
        draw_label_pill(img, 245, 52, "NĂM 938 — CỬA BIỂN BẠCH ĐẰNG", bg=(255, 243, 176))
        if 0.4 < t < 8.5:
            draw_speech_bubble(img, 795, 225, "CHÈO MẠNH TAY LÊN!\nLÀM GỌN TRƯỚC TRƯA\nCÒN UỐNG RƯỢU NHÁ!", scale=ease_out_back((t - 0.4) / 0.25), font_size=24)
        elif t >= 8.7:
            paste_sprite(img, "sticker_sweat_drop.png", 1045, 365, width=65)
            draw_stamp(img, 620, 250, "VƯỢT MỨC PICKLEBALL!", color=(215, 32, 39), angle=-9, scale=ease_out_back((t - 8.7) / 0.25), font_size=48)
        return img
    else:
        dt = t - 17.8
        # Clean background: NO extra scenery_ban_tra_da / scenery_bui_tre covering the art!
        img = get_bg("bg_quan_tra_da.png", fallback_hex="#FFF3D6")
        paste_hq_character(img, 360, 515, scale=1.18, role="host", mood="thumbsup" if dt > 17.5 else "pointing", talk=env, facing=1, t=t, seated=True)
        draw_label_pill(img, 640, 54, "PHÒNG LAB TÁM CHUYỆN — TRẬN BẠCH ĐẰNG 938", bg=(255, 243, 176), font_size=25)
        if dt > 17.5:
            draw_speech_bubble(img, 860, 250, "Bạch Đằng sóng vỗ tràn trề\nKèo thơm hóa thối đường về còn đâu!", tail_dir="left", bg=(255, 253, 231), font_size=24, scale=ease_out_back((dt - 17.5) / 0.25))
        return img

def render_s02(t, dur, env, beats):
    if t < 29.6:
        # Dedicated Fragmented Five Dynasties China Map (verified with 100px grid!)
        img = get_bg("map_ngu_dai_thap_quoc_938.png", crop_margin=0.0)
        surf, ctx = new_cairo()
        # Animated arrows showing 930-931 Southern Han invasion & retreat from Guangzhou -> Giao Chau
        if t > 11.0:
            p_att = ease_out_cubic(min(1.0, (t - 11.0) / 4.5))
            draw_arrow(ctx, 735, 560, 735 - 220 * p_att, 560 + 55 * p_att, color=(0.82, 0.16, 0.18), width=10)
        if t > 17.5:
            p_ret = ease_out_cubic(min(1.0, (t - 17.5) / 4.0))
            draw_arrow(ctx, 515, 600, 515 + 210 * p_ret, 600 - 50 * p_ret, color=(0.15, 0.58, 0.28), width=11)
        overlay_cairo_on_rgb(img, surf)

        draw_label_pill(img, 640, 42, "TRUNG QUỐC THỜI NGŨ ĐẠI THẬP QUỐC (CÁT CỨ) & NAM HÁN", bg=(255, 243, 176), font_size=23)
        # Territory labels aligned to 100px grid
        draw_label_pill(img, 600, 210, "HẬU TẤN", bg=(255, 245, 200), font_size=18)
        draw_label_pill(img, 465, 360, "HẬU THỤC", bg=(220, 245, 215), font_size=16)
        draw_label_pill(img, 655, 385, "SỞ", bg=(240, 225, 250), font_size=17)
        draw_label_pill(img, 800, 365, "NAM ĐƯỜNG", bg=(210, 242, 248), font_size=16)
        draw_label_pill(img, 920, 415, "NGÔ VIỆT", bg=(255, 232, 205), font_size=15)
        draw_label_pill(img, 865, 485, "MÂN", bg=(255, 222, 235), font_size=15)
        draw_label_pill(img, 705, 535, "NAM HÁN (Quảng Châu)", bg=(255, 195, 195), text_col=(155, 15, 15), font_size=20)
        draw_label_pill(img, 465, 645, "GIAO CHÂU (ĐẠI VIỆT)", bg=(200, 242, 205), text_col=(15, 95, 30), font_size=19)

        if t > 18.5:
            draw_stamp(img, 640, 290, "931: CHẠY TỤT QUẦN!", color=(215, 32, 39), angle=-8, scale=ease_out_back((t - 18.5) / 0.25), font_size=48)
        return img
    else:
        dt = t - 29.6
        img = get_bg("bg_cung_dien_trieu_dinh.png")
        # Emperor Luu Cung seated on the golden throne!
        paste_hq_character(img, 640, 415, scale=1.22, role="luucung", mood="pointing", talk=env if dt < 20.0 else 0.0, facing=-1, t=t, seated=True)
        paste_sprite(img, "sticker_anger_vein.png", 705, 275, width=65)
        draw_label_pill(img, 340, 52, "HOÀNG ĐẾ NAM HÁN LƯU CUNG (QUẢNG CHÂU)", bg=(255, 224, 224), text_col=(145, 20, 20))
        if 1.5 < dt < 20.0:
            draw_speech_bubble(img, 310, 235, "Bảy năm ôm hận...\nNay cơ hội nuốt trọn\nGiao Châu đã tới!", tail_dir="right", bg=(255, 248, 220), font_size=23, scale=ease_out_back((dt - 1.5) / 0.25))
        return img

def render_s03(t, dur, env, beats):
    # Clean village background: NO scenery_nui_xa or scenery_bui_tre covering the art!
    img = get_bg("bg_lang_que_vn.png")
    paste_hq_character(img, 330, 505, scale=1.18, role="duong", mood="chill", facing=1, t=t, dead=t > 15.2)
    paste_hq_character(img, 650, 510, scale=1.20, role="kieu", mood="smug", facing=-1, t=t)
    if t >= 22.0:
        paste_hq_character(img, 1005, 515, scale=1.15, role="danlang", mood="panic", talk=env, facing=-1, t=t)
        paste_sprite(img, "sticker_question.png", 1005, 335, width=72)
    draw_label_pill(img, 640, 52, "NĂM 937: PHẢN ĐỒ KIỀU CÔNG TIỄN ĐÂM LÉN CHA NUÔI", bg=(255, 205, 210), text_col=(150, 20, 20), font_size=24)
    if 15.2 <= t < 22.0:
        draw_stamp(img, 485, 285, "ĐÂM LÉN!", color=(215, 32, 39), angle=-12, scale=ease_out_back((t - 15.2) / 0.25))
    if t >= 22.6:
        draw_speech_bubble(img, 955, 230, "ỦA? CÁI GÌ DẬY\nCHA NỘI?!", bg=(255, 253, 231), font_size=25, scale=ease_out_back((t - 22.6) / 0.25))
    return img

def render_s04(t, dur, env, beats):
    if t < 31.2:
        # Replaced bg_kieu_betrayal.png (which had baked-in duplicate figures) with clean palace throne room!
        img = get_bg("bg_cung_dien_trieu_dinh.png")
        paste_hq_character(img, 640, 410, scale=1.18, role="luucung", mood="smug", talk=env if t > 28.0 else 0.0, facing=-1, t=t, seated=True)
        paste_hq_character(img, 305, 525, scale=1.22, role="kieu", mood="panic", talk=env if 12.0 < t < 28.0 else 0.0, facing=1, t=t)
        draw_label_pill(img, 340, 52, "TRIỀU ĐÌNH NAM HÁN — CÕNG RẮN CẮN GÀ NHÀ", bg=(255, 243, 176))
        if 12.5 < t < 28.5:
            draw_speech_bubble(img, 345, 235, "XIN ĐẠI VƯƠNG CỨU THẦN!\nGIAO CHÂU NÀY THẦN\nXIN DÂNG HAI TAY Ạ!", bg=(245, 238, 255), font_size=22, scale=ease_out_back((t - 12.5) / 0.25))
        return img
    else:
        dt = t - 31.2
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

def render_s05(t, dur, env, beats):
    cut1 = beats[1] if len(beats) > 1 else 60.0
    if t < cut1:
        img = get_bg("bg_cung_dien_trieu_dinh.png")
        # Emperor Luu Cung seated on the throne in the center!
        paste_hq_character(img, 640, 405, scale=1.12, role="luucung", mood="smug", talk=0.0, facing=-1, t=t, seated=True)
        # Elder advisor Tieu Ich (lined silver beard + animated mouth ABOVE beard!) reporting on the left
        paste_hq_character(img, 290, 520, scale=1.22, role="tieuich", mood="pointing" if t > 18.0 else "chill", talk=env if 18.0 < t < 52.0 else 0.0, facing=1, t=t)
        # Prince Hoang Thao standing on the right
        paste_hq_character(img, 985, 520, scale=1.24, role="hoangthao", mood="smug", talk=0.0, facing=-1, t=t)
        draw_label_pill(img, 640, 52, "LÃO QUÂN SƯ TIÊU ÍCH CAN GIÁN TRƯỚC NGAI VÀNG LƯU CUNG", bg=(202, 240, 248), font_size=23)
        if 18.5 < t < 52.0:
            draw_speech_bubble(img, 365, 215, "Cuối đông mưa dầm tầm tã,\ncon nước Bạch Đằng hiểm trở!\nChớ khinh suất trước Ngô Quyền!", tail_dir="bottom", bg=(255, 253, 231), font_size=21, scale=ease_out_back((t - 18.5) / 0.25))
        return img
    else:
        dt = t - cut1
        img = get_bg("bg_comic_radial_red.png", fallback_hex="#FF595E")
        paste_hq_character(img, 640 + math.sin(dt * 55) * 7, 485, scale=1.78, role="hoangthao", mood="shout", talk=env if dt < 17.0 else 0.0, facing=-1, t=t)
        paste_sprite(img, "sticker_anger_vein.png", 765, 265, width=95)
        if dt < 3.8:
            draw_stamp(img, 640, 160, "ÔNG IM [BÍP!] CÁI MỒM ĐI!", color=(20, 20, 25), angle=-5, scale=ease_out_back(dt / 0.20), font_size=48)
        else:
            draw_speech_bubble(img, 955, 210, "GIÓ ĐÔNG BẮC THUẬN BUỒM!\nKHỞI HÀNH NGAY!", tail_dir="left", bg=(255, 249, 196), font_size=24, scale=ease_out_back((dt - 3.8) / 0.25))
        return img

def render_s06(t, dur, env, beats):
    cut1 = beats[1] if len(beats) > 1 else 33.9
    if t < cut1:
        # Clean historic Dai La Citadel background — ZERO scenery_cong_thanh or horse covering the monument!
        img = get_bg("thanh_dai_la.jpg", crop_margin=0.0)
        if t < 22.0:
            paste_hq_character(img, 385, 520, scale=1.24, role="ngoquyen", mood="shout" if t > 12.0 else "pointing", talk=env if 12.0 < t < 22.0 else 0.0, facing=1, t=t)
            paste_hq_character(img, 885, 530, scale=1.18, role="kieu", mood="panic", talk=0.0, facing=-1, t=t)
            if 12.0 < t < 22.0:
                draw_speech_bubble(img, 540, 225, "KẺ PHẢN ĐỒ CÕNG RẮN CẮN GÀ NHÀ!\nBẮT XỬ TRẢM NGAY TRƯỚC CỔNG THÀNH!", tail_dir="bottom", bg=(255, 253, 231), font_size=21, scale=ease_out_back((t - 12.0) / 0.25))
        elif t < 26.8:
            surf, ctx = new_cairo()
            draw_cartoon_melee_dust(ctx, 640, 470, t, scale=1.85)
            overlay_cairo_on_rgb(img, surf)
            paste_sprite(img, "sticker_fight_cloud.png", 640, 455, width=300)
            draw_stamp(img, 640, 210, "THẦN TỐC XỬ GỌN!", color=(230, 80, 20), angle=-7, font_size=54)
        else:
            paste_hq_character(img, 395, 520, scale=1.24, role="ngoquyen", mood="thumbsup", talk=0.0, facing=1, t=t)
            paste_hq_character(img, 885, 555, scale=1.15, role="kieu", mood="smug", dead=True, t=t)
            draw_stamp(img, 885, 295, "XIN VĨNH BIỆT CỤ!", color=(215, 32, 39), angle=9, scale=ease_out_back((t - 26.8) / 0.25), font_size=44)
        draw_label_pill(img, 310, 52, "ÁI CHÂU → THÀNH ĐẠI LA (ĐÁNH PHỦ ĐẦU)", bg=(255, 243, 176))
        return img
    else:
        dt = t - cut1
        img = get_bg("bg_comic_halftone_blue.png", fallback_hex="#264653")
        paste_hq_character(img, 640 + math.sin(dt * 45) * 6, 495, scale=1.70, role="hoangthao", mood="panic", talk=env if dt > 8.0 else 0.0, facing=1, t=t)
        paste_sprite(img, "sticker_exclamation.png", 455, 250, width=90)
        paste_sprite(img, "sticker_sweat_drop.png", 780, 285, width=85)
        if dt > 8.0:
            draw_speech_bubble(img, 945, 210, "NỘI ỨNG TOANG RỒI?!\nCÁI QUÁI GÌ THẾ NÀY?!", tail_dir="left", bg=(255, 249, 196), font_size=24, scale=ease_out_back((dt - 8.0) / 0.25))
        return img

def render_s07(t, dur, env, beats):
    # Exact 3-part sync: s07a (weather + tide), s07b (generals council + Central cameo), s07c (Ngo Quyen Northern voice strategy)
    cut_tent = beats[1] if len(beats) > 1 else 39.14
    cut_ngo  = beats[2] if len(beats) > 2 else 59.99
    if t < cut_tent * 0.5:
        img = get_bg("bg_bo_song_bien.png")
        surf, ctx = new_cairo()
        draw_winter_rain(ctx, t, count=36)
        ctx.set_source_rgba(0.95, 0.98, 1.0, 0.85); ctx.set_line_width(7.0)
        for wy in [180, 275, 370]:
            wx = 1120 - ((t * 260 + wy) % 980)
            ctx.move_to(wx + 120, wy); ctx.line_to(wx, wy + 25); ctx.stroke()
        overlay_cairo_on_rgb(img, surf)
        paste_sprite(img, "ship_warship_2d.png", 940 - (t * 28) % 520, 485, width=230)
        draw_label_pill(img, 640, 52, "BÍ MẬT THỜI TIẾT: GIÓ MÙA ĐÔNG BẮC (THÁNG 11–12/938)", bg=(202, 240, 248), font_size=24)
        draw_speech_bubble(img, 325, 235, "Tại sao đánh mùa đông?\nGió mùa Đông Bắc đẩy tàu\nNam Hán xuôi thẳng cửa biển!", bg=(255, 253, 231), font_size=22)
        return img
    elif t < cut_tent:
        dt = t - cut_tent * 0.5
        surf, ctx = new_cairo()
        ctx.set_source_rgb(*hex_rgb("#BDE0FE")); ctx.rectangle(0, 0, W, H); ctx.fill()
        ctx.set_source_rgb(*hex_rgb("#7F5539")); ctx.rectangle(0, 560, W, 160); ctx.fill()
        tide_h = math.sin(dt * 0.7) * 0.5 + 0.5
        wy = 490 - 210 * tide_h
        ctx.set_source_rgba(0.12, 0.52, 0.88, 0.72)
        ctx.move_to(0, wy)
        for x in range(0, W + 40, 40):
            ctx.line_to(x, wy + math.sin(x * 0.02 + t * 4.5) * 8)
        ctx.line_to(W, 560); ctx.line_to(0, 560); ctx.close_path(); ctx.fill()
        img = cairo_to_rgb(surf)
        draw_label_pill(img, 640, 54, "CHẾ ĐỘ NHẬT TRIỀU BẠCH ĐẰNG: 1 CHU KỲ/NGÀY — CHÊNH 3 ĐẾN 4 MÉT!", bg=(255, 243, 176), font_size=23)
        draw_label_pill(img, 640, int(wy) - 28, "TRIỀU CƯỜNG (NGẬP CỌC)" if tide_h > 0.5 else "TRIỀU KỆT (LỘ RỪNG CỌC!)", bg=(255, 205, 210) if tide_h <= 0.5 else (202, 240, 248), font_size=22)
        return img
    else:
        # NEW: Dai Viet Military Command Tent — Generals Council around the war table!
        img = get_bg("bg_leu_chi_huy_hq.png", crop_margin=0.0)
        is_central_turn = (cut_tent + 13.0 <= t < cut_ngo)
        is_ngo_turn = (cut_ngo <= t < cut_ngo + 28.0)
        # 4 Generals standing around the central wooden war table
        paste_hq_character(img, 230, 430, scale=0.98, role="duong", mood="chill", talk=0.0, facing=1, t=t, show_prop=False)
        paste_hq_character(img, 465, 400, scale=1.14, role="ngoquyen", mood="pointing" if is_ngo_turn else "chill", talk=env if is_ngo_turn else 0.0, facing=1, t=t, show_prop=is_ngo_turn)
        paste_hq_character(img, 815, 405, scale=1.02, role="tuong_viet", mood="panic" if is_central_turn else "chill", talk=env if is_central_turn else 0.0, facing=-1, t=t, show_prop=False)
        paste_hq_character(img, 1050, 430, scale=0.98, role="linh_vn", mood="chill", talk=0.0, facing=-1, t=t, show_prop=False)
        draw_label_pill(img, 640, 48, "LỀU TRẠI CHỈ HUY — NGÔ QUYỀN & CÁC TƯỚNG HỘI HỌP BÀN MƯU!", bg=(255, 243, 176), font_size=23)
        if is_central_turn:
            draw_speech_bubble(img, 895, 195, "Thưa chủ tướng, tàu Nam Hán to rứa,\nđông quân rứa, đánh trực diện\nrăng mà lại được tụi nó mô?!", tail_dir="bottom", bg=(255, 253, 231), font_size=20, scale=ease_out_back((t - (cut_tent + 13.0)) / 0.25))
        elif t >= cut_ngo:
            dt = t - cut_ngo
            paste_sprite(img, "sticker_lightbulb.png", 465, 195, width=78)
            draw_speech_bubble(img, 815, 185, "Đóng cọc gỗ lim bịt sắt dưới lòng sông!\nTriều lên dụ địch vào rọ,\nTriều rút khóa chặt đường về!", tail_dir="left", bg=(255, 253, 231), font_size=21, scale=ease_out_back(dt / 0.25))
            if dt > 30.0:
                draw_stamp(img, 850, 390, "THUA GIA CÁT ĐÚNG CÁI QUẠT!", color=(192, 57, 43), angle=-6, scale=ease_out_back((dt - 30.0) / 0.25), font_size=36)
        return img

def render_s08(t, dur, env, beats):
    if t < 29.0:
        img = get_bg("bg_stakes_construction.png")
        surf, ctx = new_cairo()
        draw_winter_rain(ctx, t, count=36)
        overlay_cairo_on_rgb(img, surf)
        paste_hq_character(img, 245, 540, scale=1.06, role="danlang", mood="shout", talk=env if 8.0 < t < 22.0 else 0.0, facing=1, t=t)
        paste_hq_character(img, 1035, 540, scale=1.06, role="linh_vn", mood="pointing", facing=-1, t=t, prop_override="prop_coc_bach_dang_hq.png")
        draw_label_pill(img, 640, 52, "ĐÊM ĐÔNG GIÁ RÉT — TOÀN DÂN ĐÓNG NGHÌN CỌC LIM BỊT SẮT", bg=(255, 243, 176), font_size=24)
        return img
    else:
        dt = t - 29.0
        img = get_bg("bg_bo_song_bien.png", fallback_hex="#BDE0FE")
        surf, ctx = new_cairo()
        ctx.set_source_rgba(0.38, 0.25, 0.16, 0.88); ctx.rectangle(0, 540, W, 180); ctx.fill()
        for sx in [190, 320, 450, 580, 710, 840, 970, 1100]:
            ctx.set_line_width(4.5); ctx.set_source_rgb(*hex_rgb("#8D5524")); ctx.rectangle(sx - 13, 380, 26, 175); ctx.fill_preserve()
            ctx.set_source_rgb(0.1, 0.1, 0.12); ctx.stroke()
            ctx.set_source_rgb(*hex_rgb("#E5E8E8")); ctx.move_to(sx - 16, 380); ctx.line_to(sx, 334); ctx.line_to(sx + 16, 380); ctx.close_path(); ctx.fill_preserve(); ctx.stroke()
        wy = 505 - 215 * ease_out_cubic(min(1.0, dt / 6.0))
        ctx.set_source_rgba(0.10, 0.48, 0.82, 0.72)
        ctx.move_to(0, wy)
        for x in range(0, W + 40, 40): ctx.line_to(x, wy + math.sin(x * 0.02 + t * 4.5) * 7)
        ctx.line_to(W, 545); ctx.line_to(0, 545); ctx.close_path(); ctx.fill()
        overlay_cairo_on_rgb(img, surf)
        draw_label_pill(img, 640, 54, "TRIỀU CƯỜNG PHỦ PHẲNG LÌ — BẪY TỬ THẦN VÔ HÌNH!", bg=(202, 240, 248), font_size=25)
        if dt > 17.5:
            draw_speech_bubble(img, 640, 200, "Mưa dầm gió bấc tràn về\nThuyền to cậy sức mải mê tiến vào\nNào ngờ nước rút ào ào\nCọc lim bịt sắt đón chào quân xâm!", bg=(255, 253, 231), font_size=23, scale=ease_out_back((dt - 17.5) / 0.25))
        return img

def render_s09(t, dur, env, beats):
    img = render_bach_dang_museum_map(t, phase="layout", progress=min(1.0, t / 14.0))
    if t > 52.0:
        draw_stamp(img, 640, 340, "TUYỆT ĐỐI ĐIỆN ẢNH!", color=(215, 32, 39), angle=-6, scale=ease_out_back((t - 52.0) / 0.25), font_size=56)
    return img

def render_s10(t, dur, env, beats):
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

def render_s11(t, dur, env, beats):
    cut1 = beats[1] if len(beats) > 1 else 22.78
    if t < cut1:
        img = render_bach_dang_museum_map(t, phase="pincer", progress=min(1.0, t / 14.0))
        draw_label_pill(img, 640, 675, "QUA GIỜ NGỌ: THỦY TRIỀU RÚT CỰC NHANH RA CỬA NAM TRIỆU!", bg=(255, 243, 176), font_size=21)
        return img
    else:
        dt = t - cut1
        img = get_bg("bg_comic_radial_yellow.png", fallback_hex="#FFB703")
        # Ngo Quyen (Northern voice!) raising rotated sword outward/upward to rally!
        paste_hq_character(img, 395, 485, scale=1.58, role="ngoquyen", mood="shout", talk=env, facing=1, t=t)
        paste_sprite(img, "sticker_exclamation.png", 250, 240, width=90)
        draw_speech_bubble(img, 895, 255, "GIỜ LÀNH ĐÃ ĐIỂM!\nNỔI TRỐNG TỔNG PHẢN CÔNG!\nKHÔNG CHO MỘT THUYỀN NÀO THOÁT!", tail_dir="left", text_col=(180, 20, 20), bg=(255, 253, 231), font_size=24, scale=ease_out_back(dt / 0.25))
        if dt > 12.5:
            draw_stamp(img, 885, 485, "XÔNG LÊN!", color=(215, 32, 39), angle=-8, scale=ease_out_back((dt - 12.5) / 0.22), font_size=60)
        return img

def render_s12(t, dur, env, beats):
    if t < 18.0:
        return render_bach_dang_museum_map(t, phase="pincer", progress=1.0)
    else:
        dt = t - 18.0
        # Clean stakes ambush background — NO extra scenery_coc_bach_dang_cum covering the art!
        img = get_bg("bg_stakes_ambush.png")
        surf, ctx = new_cairo()
        draw_raging_fire_and_arrows(ctx, t, intensity=1.12)
        draw_cartoon_melee_dust(ctx, 310, 415, t, scale=1.10)
        draw_cartoon_melee_dust(ctx, 970, 425, t + 0.5, scale=1.10)
        overlay_cairo_on_rgb(img, surf)
        draw_stamp(img, 640, 155, "XIÊN NHƯ BÚN CHẢ!", color=(215, 32, 39), angle=-7, scale=ease_out_back(dt / 0.25), font_size=58)
        if 3.2 < dt < 7.5:
            draw_label_pill(img, 640, 625, "TRỜI ƠI, RĂNG MÀ RA NÔNG NỖI RỨA?!", bg=(255, 249, 196), text_col=(165, 25, 25), font_size=24)
        if dt > 17.5:
            draw_stamp(img, 640, 565, "KIẾP NẠN THỨ 82!", color=(20, 20, 25), angle=5, scale=ease_out_back((dt - 17.5) / 0.25), font_size=50)
        return img

def render_s13(t, dur, env, beats):
    if t < 24.0:
        return render_bach_dang_museum_map(t, phase="infantry", progress=1.0)
    else:
        dt = t - 24.0
        # Clean painted battle background — NO scenery_bui_tre or scenery_khoi_bui covering the art!
        img = get_bg("Tran-bach-Dang-01.jpg", crop_margin=0.0, fallback_hex="#264653")
        paste_hq_character(img, 310, 515, scale=1.18, role="linh_vn", mood="shout", facing=1, t=t, prop_override="prop_cung_ten.png")
        paste_hq_character(img, 915, 535, scale=1.28, role="hoangthao", mood="panic", dead=dt > 12.0, facing=-1, t=t)
        surf, ctx = new_cairo()
        draw_raging_fire_and_arrows(ctx, t, intensity=0.82)
        overlay_cairo_on_rgb(img, surf)
        draw_label_pill(img, 640, 52, "BỘ BINH ĐỖ CẢNH THẠC PHỤC KÍCH — LƯU HOẰNG THÁO TỬ TRẬN!", bg=(255, 205, 210), text_col=(150, 20, 20), font_size=23)
        if dt > 20.0:
            draw_stamp(img, 640, 260, "CÒN CÁI NỊT!", color=(215, 32, 39), angle=-9, scale=ease_out_back((dt - 20.0) / 0.25), font_size=62)
        return img

def render_s14(t, dur, env, beats):
    if t < 25.0:
        img = get_bg("bg_cung_dien_trieu_dinh.png")
        paste_hq_character(img, 640, 415, scale=1.22, role="luucung", mood="sad", facing=-1, t=t, seated=True)
        paste_hq_character(img, 290, 520, scale=1.15, role="tieuich", mood="sad", facing=1, t=t)
        paste_sprite(img, "sticker_sweat_drop.png", 725, 295, width=70)
        paste_sprite(img, "sticker_dizzy_stars.png", 640, 225, width=145)
        draw_label_pill(img, 640, 52, "HẢI MÔN: VUA NAM HÁN LƯU CUNG ÔM MẶT KHÓC RỐNG!", bg=(220, 235, 248), font_size=24)
        if t > 14.5:
            draw_stamp(img, 640, 195, "HƠN 70 TUỔI CHƯA THẤY CẢNH NÀY!", color=(180, 20, 20), angle=-5, scale=ease_out_back((t - 14.5) / 0.25), font_size=36)
        return img
    else:
        dt = t - 25.0
        img = get_bg("bg_coronation_939.png")
        paste_hq_character(img, 640, 505, scale=1.42, role="ngoquyen_king", mood="thumbsup", facing=1, t=t)
        draw_label_pill(img, 640, 52, "MÙA XUÂN 939 — NGÔ QUYỀN XƯNG VƯƠNG TẠI CỔ LOA", bg=(255, 243, 176), font_size=25)
        if dt > 3.0:
            draw_stamp(img, 640, 210, "CHẤM DỨT 1.000 NĂM BẮC THUỘC!", color=(192, 57, 43), angle=-4, scale=ease_out_back((dt - 3.0) / 0.25), font_size=44)
        if dt > 17.0:
            draw_stamp(img, 970, 520, "10 ĐIỂM!", color=(30, 130, 76), angle=8, scale=ease_out_back((dt - 17.0) / 0.25), font_size=52)
        return img

def render_s15(t, dur, env, beats):
    # Exact 3-card sync with s15a, s15b, s15c — ZERO "chuẩn sách giáo khoa" wording!
    b2 = beats[1] if len(beats) > 1 else 19.94
    b3 = beats[2] if len(beats) > 2 else 33.76
    img = get_bg("bg_phong_thi_nghiem.png", fallback_hex="#264653")
    surf, ctx = new_cairo()
    draw_rounded_rect(ctx, 320, 62, 910, 588, 24)
    ctx.set_source_rgba(0.11, 0.31, 0.34, 0.88); ctx.fill_preserve()
    ctx.set_line_width(7); ctx.set_source_rgb(*hex_rgb("#E9C46A")); ctx.stroke()
    overlay_cairo_on_rgb(img, surf)
    paste_hq_character(img, 185, 520, scale=1.18, role="host", mood="pointing", talk=env, facing=1, t=t)
    draw_label_pill(img, 775, 118, "3 BÀI HỌC LỊCH SỬ ĐẮT GIÁ — TRẬN BẠCH ĐẰNG 938", bg=(255, 243, 176), font_size=24)
    for at, cy, txt, col in [
        (5.5,  248, "1. DỌN SẠCH NỘI PHẢN TRƯỚC KHI ĐÁNH NGOẠI XÂM", (255, 255, 255)),
        (b2,   388, "2. BIẾN THIÊN THỜI (GIÓ BẤC, NHẬT TRIỀU) THÀNH VŨ KHÍ", (255, 249, 196)),
        (b3,   528, "3. ĐẠI ĐOÀN KẾT QUÂN DÂN — NỀN MÓNG ĐỘC LẬP NGHÌN NĂM", (202, 240, 248)),
    ]:
        if t >= at:
            draw_label_pill(img, 775, cy, txt, bg=col, font_size=21)
    return img

def render_s16(t, dur, env, beats):
    # Clean street tea stall outro background — NO extra scenery_ban_tra_da covering the painted table!
    img = get_bg("bg_tra_da_outro.png")
    paste_hq_character(img, 175, 520, scale=1.15, role="host", mood="thumbsup", talk=env, facing=1, t=t, seated=True)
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

def render_scene_worker(args):
    sid, sdur, env_list, beat_starts, clip_path = args
    t0 = time.time()
    nf = int(round(sdur * FPS))
    fn = RENDERERS[sid]
    cmd = [
        "ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{W}x{H}", "-pix_fmt", "rgb24", "-r", str(FPS), "-i", "-",
        "-vf", "scale=1920:1080:flags=lanczos",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p",
        clip_path
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    for f in range(nf):
        rgb = fn(f / FPS, sdur, float(env_list[min(f, len(env_list) - 1)]), beat_starts)
        proc.stdin.write(rgb.tobytes())
    proc.stdin.close()
    err = proc.stderr.read()
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg {sid} failed: {err.decode('utf-8', errors='ignore')}")
    return sid, nf, time.time() - t0

def main():
    t_start = time.time()
    dirs = resolve_dirs()
    ep_dir, audio_dir, sfx_root, assets_dir, out_dir = (
        dirs["EP_DIR"], dirs["AUDIO_DIR"], dirs["SFX_ROOT"], dirs["ASSETS_DIR"], dirs["OUT_DIR"]
    )
    with open(os.path.join(ep_dir, "storyboard.json"), encoding="utf-8") as f:
        sb = json.load(f)

    # 1. Build master audio track + exact beat_starts per scene!
    seg_audios, seg_envs, seg_durs, seg_beats, offsets = [], [], [], [], []
    cur_t, gap = 0.0, 0.18
    mute_ranges = []
    for sc in sb["scenes"]:
        parts = [load_audio_any(os.path.join(audio_dir, af), norm_peak=0.88) for af in sc["audio"]]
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
        if sc["id"] in ("SCENE_05", "SCENE_11"):
            mute_ranges.append((cur_t + max(0.0, d - 16.0), cur_t + d))
        cur_t += d + gap

    total_dur = cur_t + 0.5
    master = np.zeros(int(math.ceil(total_dur * SR)), dtype=np.float32)
    master += make_subtle_bgm(total_dur, mute_ranges)

    for idx, sc in enumerate(sb["scenes"]):
        off = offsets[idx]
        mix_sfx(master, seg_audios[idx], off)
        for fo in sc.get("foley", []):
            p = os.path.join(sfx_root, fo["file"])
            if not os.path.exists(p):
                p = os.path.join(sfx_root, "vocal_foley", os.path.basename(fo["file"]))
            mix_sfx(master, load_audio_any(p, norm_peak=fo.get("vol", 0.58)), off + fo["at"])
        for sx in sc.get("sfx", []):
            p = os.path.join(sfx_root, sx["file"])
            mix_sfx(master, load_audio_any(p, norm_peak=sx.get("vol", 0.42)), off + sx["at"])
        for bt in sc.get("bleep_at", []):
            mix_sfx(master, sfx_bleep(), off + bt)

    master = np.tanh(master * 0.95) * 0.95
    tmp_dir = "/tmp/cartoon_tmp_clips"
    os.makedirs(tmp_dir, exist_ok=True)
    master_wav = os.path.join(tmp_dir, "master.wav")
    with wave.open(master_wav, "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(SR)
        wf.writeframes((master * 32767).astype(np.int16).tobytes())

    # 2. Parallel render all scenes across CPU cores!
    workers = max(1, min(4, os.cpu_count() or 2))
    n_sc = len(sb["scenes"])
    print(f"[TURBO v5 PRO SYNC HQ] Render song song {n_sc} cảnh ({total_dur/60:.1f} phút) với {workers} luồng CPU @ {FPS}fps -> upscale 1080p...")
    jobs, clip_paths = [], []
    for idx, sc in enumerate(sb["scenes"]):
        cp = os.path.join(tmp_dir, f"{sc['id']}.mp4")
        clip_paths.append(cp)
        jobs.append((sc["id"], seg_durs[idx] + gap, seg_envs[idx], seg_beats[idx], cp))

    with ProcessPoolExecutor(max_workers=workers, initializer=init_worker, initargs=(assets_dir, ep_dir)) as ex:
        for sid, nf, dt in ex.map(render_scene_worker, jobs):
            print(f"  ✓ Xong {sid} ({nf} frames) trong {dt:.1f}s")

    # 3. Instant FFmpeg concat + audio mux!
    concat_txt = os.path.join(tmp_dir, "concat.txt")
    with open(concat_txt, "w") as f:
        for cp in clip_paths:
            f.write(f"file '{cp}'\n")
    out_mp4 = os.path.join(out_dir, f"{sb['episode_id']}_1080p_turbo.mp4")
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt,
        "-i", master_wav, "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", out_mp4
    ], check=True)
    print(f"\nHOÀN TẤT TOÀN BỘ VIDEO 1080p TRONG {(time.time()-t_start)/60:.1f} PHÚT -> {out_mp4}")

    # 4. Generate 16-scene (4x4) QC contact sheet (showing key new shots: China map, Throne, Tent Council, 2D Bach Dang Map!)
    try:
        init_worker(assets_dir, ep_dir)
        rows = max(3, int(math.ceil(n_sc / 4.0)))
        sheet = Image.new("RGB", (426 * 4, 240 * rows), (20, 20, 20))
        qc_sample_t = {
            "SCENE_01": 10.0, "SCENE_02": 20.0, "SCENE_03": 24.0, "SCENE_04": 16.0,
            "SCENE_05": 24.0, "SCENE_06": 15.0, "SCENE_07": 66.0, "SCENE_08": 14.0,
            "SCENE_09": 18.0, "SCENE_10": 15.0, "SCENE_11": 28.0, "SCENE_12": 23.0,
            "SCENE_13": 14.0, "SCENE_14": 16.0, "SCENE_15": 38.0, "SCENE_16": 26.0,
        }
        for idx, sc in enumerate(sb["scenes"]):
            sid = sc["id"]
            st = min(qc_sample_t.get(sid, 15.0), seg_durs[idx] * 0.9)
            im = RENDERERS[sid](st, seg_durs[idx], 0.72, seg_beats[idx]).resize((426, 240), Image.LANCZOS)
            sheet.paste(im, ((idx % 4) * 426, (idx // 4) * 240))
        qc16 = os.path.join(out_dir, "qc_16scenes.png")
        sheet.save(qc16)
        shutil.copyfile(qc16, os.path.join(out_dir, "qc_12scenes.png"))
        print(f"[QC] Đã xuất {qc16}")
    except Exception as e:
        print("[QC NOTE]", e)

    if os.environ.get("CI_HEADLESS") == "1":
        return

    try:
        if os.path.exists("/content/drive/MyDrive"):
            md = os.path.join("/content/drive/MyDrive", os.path.basename(out_mp4))
            shutil.copyfile(out_mp4, md)
            print(f"[SAVED TO MYDRIVE] {md}")
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
        srv = build("drive", "v3")
        f_up = srv.files().create(
            body={"name": os.path.basename(out_mp4), "parents": ["15LugDMDIsfusE0P11JcWM5_qhTW06XC-"]},
            media_body=MediaFileUpload(out_mp4, mimetype="video/mp4", resumable=True),
            fields="id, webViewLink", supportsAllDrives=True
        ).execute()
        print(f"[UPLOADED TO EP01 DRIVE] {f_up.get('webViewLink')}")
    except Exception as e:
        print("[NOTE] Video đã lưu ở:", out_mp4, "|", e)

if __name__ == "__main__":
    main()
