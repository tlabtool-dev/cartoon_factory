import math

from PIL import Image

DEFAULT_ROLE_SPEC = {
    "armor": None,
    "hat": None,
    "beard": None,
    "glasses": None,
    "prop": None,
    "skin": "#F5CBA7",
    "fallback": "#B03A2E",
}


def parse_color_rgb(val, default=(255, 255, 255)):
    """Parse '#RRGGBB' or [r, g, b] (0..255) into an (r, g, b) integer tuple."""
    if val is None:
        return tuple(default)
    if isinstance(val, str):
        h = val.strip().lstrip("#")
        if len(h) == 6:
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
        return tuple(default)
    if isinstance(val, (list, tuple)) and len(val) >= 3:
        return (int(val[0]), int(val[1]), int(val[2]))
    return tuple(default)


def parse_color_float(val, default=(0.86, 0.14, 0.16)):
    """Parse '#RRGGBB' or [r, g, b] (0..255 or 0..1) into normalized floats."""
    if val is None:
        return tuple(default)
    if isinstance(val, str):
        r, g, b = parse_color_rgb(val, default=(219, 36, 41))
        return (r / 255.0, g / 255.0, b / 255.0)
    if isinstance(val, (list, tuple)) and len(val) >= 3:
        vals = [float(val[0]), float(val[1]), float(val[2])]
        if max(vals) > 1.0:
            return tuple(v / 255.0 for v in vals)
        return tuple(vals)
    return tuple(default)


def merge_roles(base_roles, custom_roles):
    """Merge built-in ROLE_SPEC with episode-defined custom roles."""
    merged = {k: dict(v) for k, v in (base_roles or {}).items()}
    if not isinstance(custom_roles, dict):
        return merged
    for name, spec in custom_roles.items():
        if not isinstance(spec, dict):
            continue
        merged_spec = dict(DEFAULT_ROLE_SPEC)
        merged_spec.update({k: v for k, v in spec.items() if k in DEFAULT_ROLE_SPEC})
        merged[str(name)] = merged_spec
    return merged


def _visible(item, dt):
    at = float(item.get("at", 0.0))
    until = item.get("until")
    if dt < at:
        return False
    if until is not None and dt >= float(until):
        return False
    return True


def _select_shot(shots, t):
    active = shots[0]
    for sh in sorted(shots, key=lambda s: float(s.get("from", 0.0))):
        sh_from = float(sh.get("from", 0.0))
        sh_to = sh.get("to")
        if t >= sh_from and (sh_to is None or t < float(sh_to)):
            active = sh
    return active


def render_tactical_map(map_cfg, t, dur, engine_mod):
    """Render either a named preset map or a fully data-driven tactical map."""
    if map_cfg.get("preset") == "bach_dang_938":
        prog_raw = map_cfg.get("progress", 1.0)
        if prog_raw == "auto":
            anim_dur = max(0.1, float(map_cfg.get("anim_dur", 12.0)))
            progress = min(1.0, max(0.0, t / anim_dur))
        else:
            progress = float(prog_raw)
        return engine_mod.render_bach_dang_museum_map(
            t,
            phase=map_cfg.get("phase", "layout"),
            progress=progress,
        )

    img = engine_mod.get_bg(
        map_cfg.get("bg", "bg_ban_do_giay_co.png"),
        fallback_hex=map_cfg.get("fallback_hex", "#EAD7B7"),
    )
    surf, ctx = engine_mod.new_cairo()

    land_col = map_cfg.get("land_color")
    if land_col:
        lr, lg, lb = parse_color_float(land_col, (0.36, 0.53, 0.30))
        ctx.set_source_rgba(lr, lg, lb, float(map_cfg.get("land_alpha", 0.88)))
        ctx.rectangle(0, 0, engine_mod.W, engine_mod.H)
        ctx.fill()

    for poly in map_cfg.get("water_polygons", []):
        pts = poly.get("points") or []
        if len(pts) < 3:
            continue
        wr, wg, wb = parse_color_float(poly.get("color"), (0.24, 0.56, 0.78))
        ctx.set_source_rgba(wr, wg, wb, float(poly.get("alpha", 0.94)))
        ctx.move_to(float(pts[0][0]), float(pts[0][1]))
        for px, py in pts[1:]:
            ctx.line_to(float(px), float(py))
        ctx.close_path()
        ctx.fill()

    for path in map_cfg.get("water_paths", []):
        pts = path.get("points") or []
        if len(pts) < 2:
            continue
        wr, wg, wb = parse_color_float(path.get("color"), (0.24, 0.56, 0.78))
        ctx.set_source_rgba(wr, wg, wb, float(path.get("alpha", 0.94)))
        ctx.set_line_width(float(path.get("width", 48)))
        ctx.set_line_cap(1)  # cairo.LINE_CAP_ROUND
        ctx.set_line_join(1)  # cairo.LINE_JOIN_ROUND
        ctx.move_to(float(pts[0][0]), float(pts[0][1]))
        for px, py in pts[1:]:
            ctx.line_to(float(px), float(py))
        ctx.stroke()

    pending_pills = []
    for zone in map_cfg.get("zones", []):
        if t < float(zone.get("at", 0.0)):
            continue
        zr, zg, zb = parse_color_float(zone.get("color"), (0.86, 0.15, 0.15))
        zx, zy = float(zone.get("x", 0)), float(zone.get("y", 0))
        zw, zh = float(zone.get("w", 120)), float(zone.get("h", 60))
        ctx.set_source_rgba(zr, zg, zb, float(zone.get("alpha", 0.45)))
        engine_mod.draw_rounded_rect(ctx, zx, zy, zw, zh, float(zone.get("radius", 14)))
        ctx.fill()
        if zone.get("label"):
            pending_pills.append(
                (
                    zx + zw / 2.0,
                    zy + zh / 2.0,
                    str(zone["label"]),
                    parse_color_rgb(zone.get("label_bg"), (255, 248, 220)),
                    parse_color_rgb(zone.get("text_col"), (30, 25, 20)),
                    int(zone.get("font_size", 18)),
                )
            )

    for arr in map_cfg.get("arrows", []):
        at = float(arr.get("at", 0.0))
        if t < at:
            continue
        p0 = arr.get("from", [100, 100])
        p1 = arr.get("to", [300, 300])
        anim_dur = max(0.05, float(arr.get("anim_dur", 1.0)))
        prog = min(1.0, max(0.05, (t - at) / anim_dur))
        ex = float(p0[0]) + (float(p1[0]) - float(p0[0])) * prog
        ey = float(p0[1]) + (float(p1[1]) - float(p0[1])) * prog
        col = parse_color_float(arr.get("color"), (0.86, 0.14, 0.16))
        engine_mod.draw_arrow(
            ctx,
            float(p0[0]),
            float(p0[1]),
            ex,
            ey,
            color=col,
            width=float(arr.get("width", 12)),
        )

    for mk in map_cfg.get("markers", []):
        if t < float(mk.get("at", 0.0)):
            continue
        style = mk.get("style", "pill")
        mx, my = float(mk.get("x", 640)), float(mk.get("y", 360))
        if style == "x_cross":
            mr, mg, mb = parse_color_float(mk.get("color"), (0.85, 0.12, 0.12))
            sz = float(mk.get("size", 14))
            ctx.set_source_rgba(mr, mg, mb, 0.95)
            ctx.set_line_width(float(mk.get("width", 5)))
            ctx.move_to(mx - sz, my - sz)
            ctx.line_to(mx + sz, my + sz)
            ctx.move_to(mx + sz, my - sz)
            ctx.line_to(mx - sz, my + sz)
            ctx.stroke()
            if mk.get("text"):
                pending_pills.append(
                    (
                        mx,
                        my - sz - 22,
                        str(mk["text"]),
                        parse_color_rgb(mk.get("bg"), (255, 224, 224)),
                        parse_color_rgb(mk.get("text_col"), (150, 20, 20)),
                        int(mk.get("font_size", 18)),
                    )
                )
        elif style == "star":
            mr, mg, mb = parse_color_float(mk.get("color"), (0.95, 0.72, 0.10))
            rad = float(mk.get("size", 16))
            ctx.set_source_rgba(mr, mg, mb, 0.96)
            ctx.arc(mx, my, rad, 0, 2 * math.pi)
            ctx.fill()
            if mk.get("text"):
                pending_pills.append(
                    (
                        mx,
                        my - rad - 22,
                        str(mk["text"]),
                        parse_color_rgb(mk.get("bg"), (255, 248, 220)),
                        parse_color_rgb(mk.get("text_col"), (30, 25, 20)),
                        int(mk.get("font_size", 18)),
                    )
                )
        elif mk.get("text"):
            pending_pills.append(
                (
                    mx,
                    my,
                    str(mk["text"]),
                    parse_color_rgb(mk.get("bg"), (255, 248, 220)),
                    parse_color_rgb(mk.get("text_col"), (30, 25, 20)),
                    int(mk.get("font_size", 18)),
                )
            )

    engine_mod.overlay_cairo_on_rgb(img, surf)
    for px, py, txt, bg_c, tc, fs in pending_pills:
        engine_mod.draw_label_pill(img, px, py, txt, bg=bg_c, text_col=tc, font_size=fs)
    return img


def _render_sprites(img, sprites, dt, t, engine_mod, target_layer):
    for sp in sprites:
        if not _visible(sp, dt):
            continue
        fname = sp.get("file", "")
        default_layer = "front" if fname.startswith("sticker_") else "back"
        if sp.get("layer", default_layer) != target_layer:
            continue
        x = float(sp.get("x", 640))
        y = float(sp.get("y", 360))
        bob = float(sp.get("bob", 0.0))
        if bob:
            y += math.sin(t * float(sp.get("bob_speed", 4.0))) * bob
        slide = sp.get("slide")
        if isinstance(slide, (list, tuple)) and len(slide) >= 2:
            anim_dur = max(0.05, float(sp.get("anim_dur", 0.8)))
            prog = engine_mod.ease_out_cubic((dt - float(sp.get("at", 0.0))) / anim_dur)
            x += float(slide[0]) * (1.0 - prog)
            y += float(slide[1]) * (1.0 - prog)
        engine_mod.paste_sprite(
            img,
            fname,
            x,
            y,
            width=sp.get("width"),
            height=sp.get("height"),
            flip=bool(sp.get("flip", False)),
            angle=float(sp.get("angle", 0.0)),
        )


def _eval_talk(talk_cfg, dt, env):
    if isinstance(talk_cfg, bool):
        return env if talk_cfg else 0.0
    if isinstance(talk_cfg, (list, tuple)) and len(talk_cfg) >= 2:
        return env if float(talk_cfg[0]) <= dt <= float(talk_cfg[1]) else 0.0
    if isinstance(talk_cfg, (int, float)):
        return float(talk_cfg)
    return 0.0


def _eval_dead(dead_cfg, dt):
    if isinstance(dead_cfg, bool):
        return dead_cfg
    if isinstance(dead_cfg, (int, float)):
        return dt >= float(dead_cfg)
    return False


def _apply_screen_shake(img, t, scene_spec, shot, dt, engine_mod):
    amp = 0.0
    for ts in scene_spec.get("screen_shake_at") or []:
        if float(ts) <= t < float(ts) + 0.45:
            amp = max(amp, 12.0)
    for ef in shot.get("effects") or []:
        if ef.get("type") == "screen_shake":
            at = float(ef.get("at", 0.0))
            sdur = float(ef.get("dur", 0.45))
            if at <= dt < at + sdur:
                amp = max(amp, float(ef.get("amp", 12.0)))
    if amp <= 0.0:
        return img
    ox = int(math.sin(t * 75.0) * amp)
    oy = int(math.cos(t * 63.0) * amp)
    shaken = Image.new("RGB", (engine_mod.W, engine_mod.H), (18, 16, 16))
    shaken.paste(img, (ox, oy))
    return shaken


def render_declarative_scene(scene_spec, t, dur, env, engine_mod, role_map=None):
    """Render one frame of a v3.0 data-driven scene spec."""
    shots = scene_spec.get("shots") or []
    if not shots:
        raise ValueError(f"Declarative scene {scene_spec.get('id')} has no shots")

    shot = _select_shot(shots, t)
    dt = max(0.0, t - float(shot.get("from", 0.0)))

    if shot.get("map"):
        img = render_tactical_map(shot["map"], dt, dur, engine_mod)
    else:
        img = engine_mod.get_bg(
            shot.get("bg", ""),
            crop_margin=float(shot.get("crop_margin", 0.025)),
            fallback_hex=shot.get("fallback_hex", "#FFF8E7"),
        )

    sprites = shot.get("sprites") or []
    _render_sprites(img, sprites, dt, t, engine_mod, target_layer="back")

    roles = role_map if role_map is not None else getattr(engine_mod, "ROLE_SPEC", {})
    for ch in shot.get("characters") or []:
        if not _visible(ch, dt):
            continue
        role_name = ch.get("role", "ngoquyen")
        spec = roles.get(role_name)
        engine_mod.paste_hq_character(
            img,
            float(ch.get("x", 640)),
            float(ch.get("y", 500)),
            scale=float(ch.get("scale", 1.2)),
            role=role_name,
            mood=ch.get("mood", "smug"),
            talk=_eval_talk(ch.get("talk", False), dt, env),
            facing=int(ch.get("facing", 1)),
            t=t,
            dead=_eval_dead(ch.get("dead", False), dt),
            prop_override=ch.get("prop"),
            show_prop=bool(ch.get("show_prop", True)),
            role_spec_override=spec,
        )

    _render_sprites(img, sprites, dt, t, engine_mod, target_layer="front")

    effects = [
        ef for ef in (shot.get("effects") or [])
        if ef.get("type") != "screen_shake" and _visible(ef, dt)
    ]
    if effects:
        surf, ctx = engine_mod.new_cairo()
        for ef in effects:
            etype = ef.get("type")
            if etype == "rain":
                engine_mod.draw_winter_rain(ctx, t, count=int(ef.get("count", 42)))
            elif etype == "fire_arrows":
                engine_mod.draw_raging_fire_and_arrows(
                    ctx, t, intensity=float(ef.get("intensity", 1.0))
                )
            elif etype == "melee_dust":
                engine_mod.draw_cartoon_melee_dust(
                    ctx,
                    float(ef.get("x", 640)),
                    float(ef.get("y", 420)),
                    t + float(ef.get("phase", 0.0)),
                    scale=float(ef.get("scale", 1.0)),
                )
            elif etype == "arrow":
                p0 = ef.get("from", [200, 360])
                p1 = ef.get("to", [500, 360])
                engine_mod.draw_arrow(
                    ctx,
                    float(p0[0]),
                    float(p0[1]),
                    float(p1[0]),
                    float(p1[1]),
                    color=parse_color_float(ef.get("color"), (0.86, 0.14, 0.16)),
                    width=float(ef.get("width", 12)),
                )
        engine_mod.overlay_cairo_on_rgb(img, surf)

    for bb in shot.get("bubbles") or []:
        if not _visible(bb, dt):
            continue
        at = float(bb.get("at", 0.0))
        engine_mod.draw_speech_bubble(
            img,
            float(bb.get("x", 640)),
            float(bb.get("y", 220)),
            str(bb.get("text", "")),
            tail_dir=bb.get("tail_dir", "bottom"),
            bg=parse_color_rgb(bb.get("bg"), (255, 255, 255)),
            text_col=parse_color_rgb(bb.get("text_col"), (20, 20, 25)),
            font_size=int(bb.get("font_size", 24)),
            scale=engine_mod.ease_out_back((dt - at) / 0.25),
        )

    for pill in shot.get("pills") or []:
        if not _visible(pill, dt):
            continue
        engine_mod.draw_label_pill(
            img,
            float(pill.get("x", 640)),
            float(pill.get("y", 52)),
            str(pill.get("text", "")),
            bg=parse_color_rgb(pill.get("bg"), (255, 248, 220)),
            text_col=parse_color_rgb(pill.get("text_col"), (30, 25, 20)),
            font_size=int(pill.get("font_size", 23)),
        )

    for st in shot.get("stamps") or []:
        if not _visible(st, dt):
            continue
        at = float(st.get("at", 0.0))
        engine_mod.draw_stamp(
            img,
            float(st.get("x", 640)),
            float(st.get("y", 220)),
            str(st.get("text", "")),
            color=parse_color_rgb(st.get("color"), (215, 32, 39)),
            angle=float(st.get("angle", -10)),
            scale=engine_mod.ease_out_back((dt - at) / 0.25),
            font_size=int(st.get("font_size", 56)),
        )

    return _apply_screen_shake(img, t, scene_spec, shot, dt, engine_mod)
