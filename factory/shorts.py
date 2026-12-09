import os
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SHORT_W = 1080
SHORT_H = 1920
SHORT_FPS = 30
MAX_SHORT_DUR = 58.0
MIN_SHORT_DUR = 12.0

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]


def find_bold_font(font_path=None):
    if font_path and os.path.exists(font_path):
        return font_path
    for cand in FONT_CANDIDATES:
        if os.path.exists(cand):
            return cand
    return None


def _load_font(size, font_path=None):
    fp = find_bold_font(font_path)
    sz = max(12, int(size))
    if fp:
        return ImageFont.truetype(fp, sz)
    return ImageFont.load_default()


def _wrap_text(draw, text, font, max_w):
    words = text.split()
    lines = []
    cur = ""
    for wd in words:
        cand = f"{cur} {wd}".strip()
        bb = draw.textbbox((0, 0), cand, font=font)
        if (bb[2] - bb[0]) <= max_w or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = wd
    if cur:
        lines.append(cur)
    return lines


def _build_hook_title(scene):
    label = str(scene.get("label_vi") or scene.get("label_en") or scene.get("title") or scene.get("id") or "").strip()
    stamps = scene.get("stamps") or []
    stamp_text = ""
    if stamps and isinstance(stamps[0], dict):
        stamp_text = str(stamps[0].get("text_vi") or stamps[0].get("text_en") or "").strip()

    if stamp_text and label:
        if stamp_text.lower() in label.lower():
            return label
        return f"{stamp_text} — {label}"
    return stamp_text or label


def select_viral_scenes(sb, scene_timings, count=5):
    """Select top 3-5 viral scenes and return them sorted chronologically."""
    if count <= 0 or not scene_timings:
        return []

    by_id = {}
    for entry in scene_timings:
        sc = entry.get("scene") or {}
        sid = sc.get("id")
        if sid:
            by_id[sid] = entry

    explicit_shorts = sb.get("shorts")
    if isinstance(explicit_shorts, list) and explicit_shorts:
        selected = []
        for item in explicit_shorts:
            if isinstance(item, str):
                sid = item
                hook_override = ""
            elif isinstance(item, dict):
                sid = item.get("scene_id") or item.get("id") or ""
                hook_override = str(item.get("hook_vi") or item.get("hook") or "").strip()
            else:
                continue
            entry = by_id.get(sid)
            if not entry:
                continue
            raw_dur = float(entry["dur"])
            clamped_dur = min(MAX_SHORT_DUR, max(1.0, raw_dur))
            if raw_dur > MAX_SHORT_DUR:
                clamped_dur = min(MAX_SHORT_DUR, 57.5)
            selected.append(
                {
                    "idx": int(entry["idx"]),
                    "scene": entry["scene"],
                    "start": float(entry["start"]),
                    "dur": clamped_dur,
                    "score": 100,
                    "hook_title": hook_override or _build_hook_title(entry["scene"]),
                }
            )
            if len(selected) >= count:
                break
        if selected:
            return selected

    scored = []
    for entry in scene_timings:
        idx = int(entry["idx"])
        sc = entry.get("scene") or {}
        sid = str(sc.get("id") or "")
        sec = str(sc.get("section") or "")
        dur = float(entry.get("dur", 0.0))

        score = 0
        if 22.0 <= dur <= MAX_SHORT_DUR:
            score += 15
        elif 15.0 <= dur < 22.0:
            score += 8
        elif dur > MAX_SHORT_DUR:
            score += 10
        elif dur < MIN_SHORT_DUR:
            score -= 20

        if sc.get("stamps"):
            score += 25
        if sc.get("bleep_at"):
            score += 20
        if sc.get("screen_shake_at"):
            score += 20
        if sc.get("foley"):
            score += 12
        if sc.get("sfx"):
            score += 8
        if sec == "dien_bien":
            score += 10
        elif sec == "boi_canh":
            score += 5
        if idx == 0 or sid == "SCENE_01":
            score += 18
        if (
            sec in ("bai_hoc_tra_da", "bai_hoc_sach")
            or (sid == "SCENE_12" and len(scene_timings) <= 12)
            or (len(scene_timings) >= 14 and idx >= len(scene_timings) - 2)
        ):
            score -= 25

        clamped_dur = min(57.5, MAX_SHORT_DUR) if dur > MAX_SHORT_DUR else max(1.0, dur)
        scored.append(
            {
                "idx": idx,
                "scene": sc,
                "start": float(entry["start"]),
                "dur": clamped_dur,
                "score": score,
                "hook_title": _build_hook_title(sc),
            }
        )

    scored.sort(key=lambda x: (-x["score"], x["idx"]))
    picked = scored[: min(count, len(scored))]
    picked.sort(key=lambda x: x["idx"])
    return picked


def build_short_overlay_png(
    hook_title,
    short_index,
    out_png,
    font_path=None,
    series_badge="SỬ VIỆT CARTOON",
):
    """Build a 1080x1920 comic-styled RGBA overlay for a centered 16:9 cartoon short."""
    im = Image.new("RGBA", (SHORT_W, SHORT_H), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im, "RGBA")

    # 1. Top crimson series pill badge (y ~ 155)
    badge_text = f"{series_badge} • PHẦN {short_index}"
    font_badge = _load_font(30, font_path)
    b_bb = dr.textbbox((0, 0), badge_text, font=font_badge)
    bw = b_bb[2] - b_bb[0]
    bh = b_bb[3] - b_bb[1]
    bx0 = (SHORT_W - bw) // 2 - 36
    bx1 = (SHORT_W + bw) // 2 + 36
    by0 = 148
    by1 = by0 + bh + 28
    dr.rounded_rectangle(
        [bx0, by0, bx1, by1],
        radius=22,
        fill=(215, 32, 39, 250),
        outline=(20, 20, 25, 255),
        width=5,
    )
    dr.text(((SHORT_W - bw) // 2, by0 + 11), badge_text, font=font_badge, fill=(255, 255, 255, 255))

    # 2. Main comic hook card (y ~ 235..490, cleanly above centered 16:9 window y=656..1264)
    title_upper = str(hook_title or "").strip().upper()
    max_text_w = 940
    fs = 54
    font_h = _load_font(fs, font_path)
    lines = _wrap_text(dr, title_upper, font_h, max_text_w)
    while (len(lines) > 3 or (len(lines) * int(fs * 1.24)) > 210) and fs > 34:
        fs -= 2
        font_h = _load_font(fs, font_path)
        lines = _wrap_text(dr, title_upper, font_h, max_text_w)
    if len(lines) > 3:
        lines = lines[:3]
        lines[-1] = lines[-1].rstrip(" .,-—") + "..."

    line_h = int(fs * 1.24)
    card_pad_y = 32
    card_h = len(lines) * line_h + card_pad_y * 2
    card_y0 = max(235, 235 + max(0, (255 - card_h) // 2))
    card_y1 = min(560, card_y0 + card_h)
    card_x0 = 48
    card_x1 = SHORT_W - 48

    dr.rounded_rectangle(
        [card_x0 + 6, card_y0 + 8, card_x1 + 6, card_y1 + 8],
        radius=26,
        fill=(15, 15, 20, 175),
    )
    dr.rounded_rectangle(
        [card_x0, card_y0, card_x1, card_y1],
        radius=26,
        fill=(255, 248, 220, 248),
        outline=(20, 20, 25, 255),
        width=6,
    )

    cur_y = card_y0 + card_pad_y - 4
    for ln in lines:
        bb = dr.textbbox((0, 0), ln, font=font_h)
        tx = (SHORT_W - (bb[2] - bb[0])) // 2
        dr.text((tx, cur_y), ln, font=font_h, fill=(25, 22, 20, 255))
        cur_y += line_h

    # 3. Crisp warm gold/cream frame around centered 16:9 cartoon window (y=656..1264)
    dr.rectangle([2, 654, SHORT_W - 3, 1266], outline=(255, 243, 176, 255), width=5)

    # 4. Bottom CTA comic pill (y ~ 1445, safely above YouTube Shorts bottom UI)
    cta_text = "XEM FULL TẬP TRÊN KÊNH!"
    font_cta = _load_font(34, font_path)
    c_bb = dr.textbbox((0, 0), cta_text, font=font_cta)
    cw = c_bb[2] - c_bb[0]
    ch = c_bb[3] - c_bb[1]
    cx0 = (SHORT_W - cw) // 2 - 42
    cx1 = (SHORT_W + cw) // 2 + 42
    cy0 = 1445
    cy1 = cy0 + ch + 34
    dr.rounded_rectangle(
        [cx0 + 5, cy0 + 6, cx1 + 5, cy1 + 6],
        radius=24,
        fill=(15, 15, 20, 170),
    )
    dr.rounded_rectangle(
        [cx0, cy0, cx1, cy1],
        radius=24,
        fill=(255, 230, 109, 250),
        outline=(20, 20, 25, 255),
        width=5,
    )
    dr.text(((SHORT_W - cw) // 2, cy0 + 14), cta_text, font=font_cta, fill=(20, 20, 25, 255))

    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    im.save(out_png)
    return str(out_png)


def render_single_short(
    full_mp4,
    start_s,
    dur_s,
    hook_title,
    short_index,
    out_mp4,
    tmp_dir,
    font_path=None,
):
    """Cut and format a single 1080x1920 viral Short from the full 16:9 cartoon MP4."""
    tmp_path = Path(tmp_dir)
    tmp_path.mkdir(parents=True, exist_ok=True)
    out_path = Path(out_mp4)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    clip_dur = min(MAX_SHORT_DUR, max(1.0, float(dur_s)))
    overlay_png = tmp_path / f"{out_path.stem}_overlay.png"
    build_short_overlay_png(hook_title, short_index, overlay_png, font_path=font_path)

    d_in = min(0.25, clip_dur * 0.2)
    d_out = min(0.45, clip_dur * 0.3)
    fade_out_st = max(0.2, clip_dur - d_out)

    d_a_in = min(0.20, clip_dur * 0.2)
    d_a_out = min(0.45, clip_dur * 0.3)
    afade_out_st = max(0.2, clip_dur - d_a_out)

    fc = (
        f"[0:v]split=2[bg][fg];"
        f"[bg]scale={SHORT_W}:{SHORT_H}:force_original_aspect_ratio=increase,"
        f"crop={SHORT_W}:{SHORT_H},gblur=sigma=28,eq=brightness=-0.18:saturation=1.15[bgb];"
        f"[fg]scale={SHORT_W}:608:flags=lanczos[fgf];"
        f"[bgb][fgf]overlay=(W-w)/2:(H-h)/2[base];"
        f"[base][1:v]overlay=0:0:shortest=1,"
        f"fade=t=in:st=0:d={d_in:.2f},fade=t=out:st={fade_out_st:.2f}:d={d_out:.2f},"
        f"fps={SHORT_FPS},format=yuv420p[vout]"
    )
    af = (
        f"alimiter=limit=0.95,"
        f"afade=t=in:st=0:d={d_a_in:.2f},afade=t=out:st={afade_out_st:.2f}:d={d_a_out:.2f}"
    )

    cmd = [
        "ffmpeg",
        "-y",
        "-nostdin",
        "-v",
        "error",
        "-ss",
        f"{max(0.0, float(start_s)):.2f}",
        "-t",
        f"{clip_dur:.2f}",
        "-i",
        str(full_mp4),
        "-loop",
        "1",
        "-t",
        f"{clip_dur:.2f}",
        "-i",
        str(overlay_png),
        "-filter_complex",
        fc,
        "-map",
        "[vout]",
        "-map",
        "0:a:0",
        "-af",
        af,
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "20",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        "-shortest",
        str(out_path),
    ]
    res = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg Short {out_path.name} failed: {res.stderr.strip()[:600]}")
    return str(out_path)


def generate_shorts(
    full_mp4,
    sb,
    scene_timings,
    out_shorts_dir,
    count=5,
    font_path=None,
    tmp_dir=None,
):
    """Select top viral scenes, render 9:16 Shorts MP4s, and write SHORTS_METADATA.txt."""
    picks = select_viral_scenes(sb, scene_timings, count=count)
    if not picks:
        return []

    out_dir = Path(out_shorts_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    work_tmp = Path(tmp_dir) if tmp_dir else Path(tempfile.gettempdir()) / "cartoon_shorts_tmp"
    work_tmp.mkdir(parents=True, exist_ok=True)

    ep_title = str(sb.get("title_vi") or sb.get("episode_id") or "Su Viet Cartoon").strip()
    meta_lines = [
        f"EPISODE: {sb.get('episode_id', 'Episode')}",
        f"FULL_TITLE: {ep_title}",
        f"SHORTS_COUNT: {len(picks)}",
        "=" * 60,
        "",
    ]
    outputs = []
    for i, pick in enumerate(picks, start=1):
        sid = pick["scene"].get("id", f"SCENE_{i:02d}")
        out_mp4 = out_dir / f"Short_{i:02d}_{sid}.mp4"
        rendered = render_single_short(
            full_mp4=full_mp4,
            start_s=pick["start"],
            dur_s=pick["dur"],
            hook_title=pick["hook_title"],
            short_index=i,
            out_mp4=out_mp4,
            tmp_dir=work_tmp,
            font_path=font_path,
        )
        outputs.append(rendered)
        yt_title = f"{pick['hook_title']} | Sử Việt Cartoon #shorts"
        meta_lines.extend(
            [
                f"[{i}] {out_mp4.name} ({sid} | start={pick['start']:.1f}s | dur={pick['dur']:.1f}s | score={pick['score']})",
                f"Title: {yt_title}",
                "Tags: #shorts #lichsuvietnam #suvietcartoon #hoathinhlichsu",
                "",
            ]
        )

    (out_dir / "SHORTS_METADATA.txt").write_text("\n".join(meta_lines), encoding="utf-8")
    return outputs
