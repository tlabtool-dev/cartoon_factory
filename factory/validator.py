import argparse
import json
import os
import sys

from factory import engine

BLACKLISTED_ASSETS = {
    "bg_ngo_quyen_strategy.png",
}


def validate_episode(carton_dir, ep_name, strict=False):
    """Validate a v6.0 storyboard.json and all referenced assets for an episode.

    Returns (warnings, failures, summary_dict).
    """
    ep_dir = os.path.join(carton_dir, ep_name)
    sb_path = os.path.join(ep_dir, "storyboard.json")
    warnings = []
    failures = []

    if not os.path.isfile(sb_path):
        failures.append(f"Missing storyboard.json: {sb_path}")
        return warnings, failures, {"episode_id": ep_name, "scenes": 0}

    with open(sb_path, "r", encoding="utf-8") as f:
        sb = json.load(f)

    ep_id = str(sb.get("episode_id") or "").strip()
    if not ep_id:
        failures.append("storyboard.json missing non-empty 'episode_id'")

    scenes = sb.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        failures.append("storyboard.json missing non-empty 'scenes' list")
        return warnings, failures, {"episode_id": ep_id or ep_name, "scenes": 0}

    locale = sb.get("locale", "vi")
    sfx_root = os.path.join(carton_dir, "Share_SFX_Cartoon")
    custom_roles = sb.get("roles") or {}
    merged_roles = engine.merge_roles(custom_roles)

    engine.init_worker(carton_dir, ep_dir, custom_roles=custom_roles)

    if isinstance(custom_roles, dict):
        for rname, rspec in custom_roles.items():
            if not isinstance(rspec, dict):
                failures.append(f"Custom role '{rname}' must be an object")
                continue
            for key in ("armor", "hat", "beard", "glasses", "prop"):
                val = rspec.get(key)
                if val:
                    if os.path.basename(val) in BLACKLISTED_ASSETS:
                        failures.append(f"Blacklisted asset '{val}' in custom role '{rname}'")
                    elif engine.find_asset_optional(val) is None:
                        failures.append(f"Missing asset '{val}' for custom role '{rname}.{key}'")

    seen_ids = set()
    seen_audio = {}
    allow_dup_audio = bool(sb.get("allow_duplicate_audio", False))

    for idx, sc in enumerate(scenes):
        if not isinstance(sc, dict):
            failures.append(f"Scene at index {idx} must be an object")
            continue
        sid = str(sc.get("id") or "").strip()
        if not sid:
            failures.append(f"Scene at index {idx} missing 'id'")
            continue
        if sid in seen_ids:
            failures.append(f"Duplicate scene id: {sid}")
        seen_ids.add(sid)

        phases = sc.get("phases")
        if not isinstance(phases, list) or not phases:
            failures.append(f"Scene {sid} missing non-empty 'phases' list")
            continue

        af_raw = sc.get("audio")
        audio_list = af_raw if isinstance(af_raw, list) else ([af_raw] if isinstance(af_raw, str) and af_raw else [])
        if not audio_list:
            failures.append(f"Scene {sid} missing non-empty 'audio'")
        else:
            for af in audio_list:
                ap = engine.resolve_audio_path(ep_dir, af)
                if not os.path.isfile(ap):
                    failures.append(f"Missing audio ({sid}): {ap}")
                if af in seen_audio and not allow_dup_audio:
                    warnings.append(f"Duplicate audio file '{af}' reused in {seen_audio[af]} and {sid}")
                else:
                    seen_audio[af] = sid

        for fo in sc.get("foley") or []:
            f_rel = fo.get("file", "")
            fp = engine.resolve_foley_path(sfx_root, carton_dir, f_rel, locale=locale)
            if not f_rel or not os.path.isfile(fp):
                failures.append(f"Missing foley ({sid}): {f_rel}")

        for sx in sc.get("sfx") or []:
            s_rel = sx.get("file", "")
            sp = engine.resolve_sfx_path(sfx_root, ep_dir, s_rel)
            if not s_rel or not os.path.isfile(sp):
                failures.append(f"Missing sfx ({sid}): {s_rel}")

        for p_idx, ph in enumerate(phases):
            if not isinstance(ph, dict):
                failures.append(f"Scene {sid} phase[{p_idx}] must be an object")
                continue

            bg = ph.get("bg")
            if bg:
                if os.path.basename(bg) in BLACKLISTED_ASSETS:
                    failures.append(f"Blacklisted anachronistic background '{bg}' in {sid} phase[{p_idx}]")
                elif engine.find_asset_optional(bg) is None:
                    failures.append(f"Missing background '{bg}' in {sid} phase[{p_idx}]")

            for sp in ph.get("sprites") or []:
                sf = sp.get("file", "")
                if not sf:
                    failures.append(f"Empty sprite filename in {sid} phase[{p_idx}]")
                elif os.path.basename(sf) in BLACKLISTED_ASSETS:
                    failures.append(f"Blacklisted sprite '{sf}' in {sid} phase[{p_idx}]")
                elif engine.find_asset_optional(sf) is None:
                    failures.append(f"Missing sprite '{sf}' in {sid} phase[{p_idx}]")

            for ch in ph.get("characters") or []:
                rname = ch.get("role", "")
                if rname not in merged_roles:
                    failures.append(f"Unknown character role '{rname}' in {sid} phase[{p_idx}]")
                prop_ov = ch.get("prop_override")
                if prop_ov and engine.find_asset_optional(prop_ov) is None:
                    failures.append(f"Missing character prop '{prop_ov}' in {sid} phase[{p_idx}]")

    if strict and warnings:
        failures.extend([f"[STRICT] {w}" for w in warnings])
        warnings = []

    return warnings, failures, {"episode_id": ep_id or ep_name, "scenes": len(scenes)}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Pre-flight validator for Su Viet Cartoon v6.0 episodes")
    parser.add_argument("--carton-dir", required=True, help="Root carton directory")
    parser.add_argument("--ep-name", required=True, help="Episode directory name")
    parser.add_argument("--strict", action="store_true", help="Treat warnings as failures")
    args = parser.parse_args(argv)

    warnings, failures, summary = validate_episode(
        carton_dir=args.carton_dir,
        ep_name=args.ep_name,
        strict=args.strict,
    )
    for w in warnings:
        print(f"  [WARN] {w}")
    for fl in failures:
        print(f"  [FAIL] {fl}")
    print(
        f"[CARTOON VALIDATOR] {summary['episode_id']} ({summary['scenes']} scenes): "
        f"{len(warnings)} WARN | {len(failures)} FAIL"
    )
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
