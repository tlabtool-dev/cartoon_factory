import json
import math
import pathlib
import py_compile
import re
import shutil
import subprocess
import sys
import wave

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
FACTORY_DIR = REPO_ROOT / "factory"

FORBIDDEN_TOKENS = [
    "1. CÁ NHÂN",
    "1. CA NHAN",
    "/working_dir/",
    "1OgfnjCn5y" + "obIp61b4yaKBBSGKvxXmEP1",
    "15LugDMDIs" + "fusE0P11JcWM5_qhTW06XC-",
    "1VFtvIRmde" + "IHqBnPZ4FVqR3E2y7-B7lAW",
    "12yora2Wyn" + "X3zah0_gYG7uh31J0zwhTIf",
    "1XZKyjfDWS" + "LBldS5KgZotlDA_xaqXGf7w",
    "1JywsNwBHm" + "GG_lnd9vhxee3nnKHjYqiXK",
    "1-CLgSVXiA" + "BoMk1nUH4XBsUfbzuGCGgiv",
    "1tYN1TZ9By" + "3aHuk_LxJJHgEoW0Fgrqu4G",
    "1mAedNGKHH" + "83EnZzpP9Ajql41oI8JEx-0",
    "1peCVMym0d" + "0XN3onpj4tGvSPrMYToZBCh",
    "1DwBbwYEHC" + "az4aX-uk1F3RCzuPLwrxKd9",
    "1Fi4pTj_dH" + "lC17hgy8dAbmp6yqlWFCRaF",
    "129OPV7SiJ" + "to49455ZpSu6nzJyghrR_Pa",
    "1WSGLTAaFL" + "NCG5tpU77Nxnp23oXTofJ64",
    "1dvIHJ84Mk" + "taZ0bB9JBWaYMYPXqQLO9LR",
    "1EOKloGMWI" + "CPckqwy0J75zVxbi8joAfhJ",
    "16A5Xx4pzX" + "SQQMS86eQUsXGICVW01yDGR",
]


def _tracked_text_files():
    files = [
        REPO_ROOT / "README.md",
        REPO_ROOT / "requirements.txt",
        REPO_ROOT / "requirements-dev.txt",
        REPO_ROOT / "docs" / "SKILL.md",
        REPO_ROOT / "docs" / "GEMINI_WEB_PROMPT.md",
        FACTORY_DIR / "__init__.py",
        FACTORY_DIR / "engine.py",
        FACTORY_DIR / "shorts.py",
        FACTORY_DIR / "validator.py",
        FACTORY_DIR / "schema" / "storyboard.schema.json",
    ]
    files.extend(sorted(WORKFLOWS_DIR.glob("*.yml")))
    return files


def test_repo_layout_clean_and_compiles(tmp_path):
    loose_py = list(REPO_ROOT.glob("*.py"))
    assert loose_py == [], f"Root must stay clean (no loose .py files): {loose_py}"
    assert len(list(WORKFLOWS_DIR.glob("*.yml"))) >= 2

    for name in ("__init__.py", "engine.py", "shorts.py", "validator.py"):
        target = FACTORY_DIR / name
        cfile = tmp_path / f"{name}c"
        py_compile.compile(str(target), cfile=str(cfile), doraise=True)
        assert cfile.is_file()


def test_schema_valid_json():
    schema = json.loads((FACTORY_DIR / "schema" / "storyboard.schema.json").read_text(encoding="utf-8"))
    assert "scenes" in schema.get("required", [])
    assert "phases" in schema["properties"]["scenes"]["items"]["properties"]


def test_no_private_ids_or_internal_paths():
    for path in _tracked_text_files():
        text = path.read_text(encoding="utf-8")
        for token in FORBIDDEN_TOKENS:
            assert token not in text, f"Forbidden token {token!r} found in {path.name}"
        ids = re.findall(r'["\'][A-Za-z0-9_-]{25,}["\']', text)
        ids = [i for i in ids if "cartoon_factory" not in i and "su-viet-cartoon" not in i]
        assert ids == [], f"Unexpected long Drive ID literal(s) in {path.name}: {ids}"


def test_workflows_valid_yaml_and_safe():
    yaml = pytest.importorskip("yaml")
    yml_files = sorted(WORKFLOWS_DIR.glob("*.yml"))
    assert len(yml_files) >= 2

    for yml_path in yml_files:
        raw = yml_path.read_text(encoding="utf-8")
        data = yaml.safe_load(raw)
        assert isinstance(data, dict)
        assert data.get("permissions", {}).get("contents") == "read", (
            f"{yml_path.name} must pin permissions.contents: read"
        )
        assert not (
            "--drive-shared-with-me" in raw and "--drive-root-folder-id" in raw
        ), f"{yml_path.name} must never combine --drive-shared-with-me with --drive-root-folder-id"

    render_raw = (WORKFLOWS_DIR / "su_viet_cartoon_factory.yml").read_text(encoding="utf-8")
    assert "upload-artifact" not in render_raw, "Outputs must go straight to Drive, never GitHub Artifacts"
    assert "python3 -m factory.validator" in render_raw
    assert "python3 -m factory.engine" in render_raw
    assert "qc_only" in render_raw
    assert '--exclude "output/**"' in render_raw
    render_wf = yaml.safe_load(render_raw)
    assert "concurrency" in render_wf
    assert render_wf["jobs"]["render-cartoon"]["timeout-minutes"] >= 60


def test_validator_and_v6_engine(tmp_path):
    pytest.importorskip("PIL")
    np = pytest.importorskip("numpy")
    from PIL import Image

    from factory import engine, validator

    assert engine.hex_rgb("#FFFFFF") == (1.0, 1.0, 1.0)
    assert abs(engine.ease_out_back(1.0) - 1.0) < 1e-6

    tone = engine.sfx_bleep(dur=0.2, freq=440)
    env = engine.compute_envelope(tone, fps=engine.FPS)
    assert len(env) >= 1
    assert float(np.max(env)) <= 1.0

    dur_frac = 1.9999999
    master = np.zeros(int(math.ceil(dur_frac * engine.SR)), dtype=np.float32)
    bgm_frac = engine.make_subtle_bgm(dur_frac, [(0.2, 0.5)], n_samples=len(master))
    assert len(bgm_frac) == len(master)
    master += bgm_frac
    assert len(engine.make_quirky_bgm(dur_frac, [(0.2, 0.5)])) == len(master)

    carton = tmp_path / "carton"
    ep = carton / "Ep02_Test"
    (ep / "voice").mkdir(parents=True)
    (ep / "assets").mkdir(parents=True)
    (carton / "Share_SFX_Cartoon" / "vocal_foley").mkdir(parents=True)

    for wname in ("s01a.wav", "s01b.wav", "s02.wav"):
        with wave.open(str(ep / "voice" / wname), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(engine.SR)
            wf.writeframes(b"\x00\x00" * (engine.SR // 5))

    with wave.open(str(carton / "Share_SFX_Cartoon" / "vocal_foley" / "sfx_vo_dui_bop.wav"), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(engine.SR)
        wf.writeframes(b"\x00\x00" * (engine.SR // 10))

    Image.new("RGB", (64, 64), (240, 220, 180)).save(ep / "assets" / "custom_bg.png")
    Image.new("RGBA", (32, 32), (255, 0, 0, 255)).save(ep / "assets" / "custom_prop.png")

    sb = {
        "episode_id": "Ep02_Test",
        "locale": "vi",
        "roles": {
            "custom_hero": {
                "armor": None,
                "hat": None,
                "beard": None,
                "beard_style": "silver",
                "glasses": None,
                "prop": "custom_prop.png",
                "skin": "#F5CBA7",
                "fallback": "#B03A2E",
            }
        },
        "scenes": [
            {
                "id": "SCENE_01",
                "title": "Cold Open v6",
                "audio": ["s01a.wav", "s01b.wav"],
                "foley": [{"file": "vocal_foley/sfx_vo_dui_bop.wav", "at": {"beat": 1, "offset": 0.02}}],
                "screen_shake_at": [0.05],
                "qc_t": 0.1,
                "phases": [
                    {
                        "start": 0.0,
                        "end": {"beat": 1, "offset": 0.0},
                        "bg": "custom_bg.png",
                        "effects": [{"type": "winter_rain", "count": 12}],
                        "sprites": [{"file": "custom_prop.png", "x": 300, "y": 200, "width": 60, "wobble": 3.0}],
                        "characters": [
                            {
                                "role": "custom_hero",
                                "x": 640,
                                "y": 480,
                                "mood": "shout",
                                "seated": True,
                                "talk_windows": [[0.0, 0.2]],
                            }
                        ],
                        "pills": [{"x": 640, "y": 50, "text": "TEST PILL"}],
                        "bubbles": [{"x": 400, "y": 200, "text": "GÁY SỚM!", "start": 0.0}],
                        "stamps": [{"x": 640, "y": 200, "text": "OK!", "start": 0.0}],
                    },
                    {
                        "start": {"beat": 1, "offset": 0.0},
                        "end": "end",
                        "fallback_hex": "#EAD7B7",
                        "effects": [
                            {"type": "tide_stakes", "mode": "ebb", "rise_dur": 2.0},
                            {"type": "arrow", "from": [100, 500], "to": [700, 260], "anim_dur": 0.5, "pulse": True},
                        ],
                    },
                ],
            },
            {
                "id": "SCENE_02",
                "title": "Second Scene",
                "audio": ["s02.wav"],
                "phases": [{"start": 0.0, "end": "end", "bg": "custom_bg.png"}],
            },
        ],
    }
    sb_path = ep / "storyboard.json"
    sb_path.write_text(json.dumps(sb, ensure_ascii=False), encoding="utf-8")

    warns, fails, _ = validator.validate_episode(str(carton), "Ep02_Test", strict=True)
    assert warns == [] and fails == []

    # Duplicate audio triggers warning (and failure in strict mode)
    sb_dup = json.loads(json.dumps(sb))
    sb_dup["scenes"][1]["audio"] = ["s01a.wav"]
    sb_path.write_text(json.dumps(sb_dup, ensure_ascii=False), encoding="utf-8")
    warns_d, fails_d, _ = validator.validate_episode(str(carton), "Ep02_Test", strict=False)
    assert len(warns_d) == 1 and fails_d == []
    _, fails_ds, _ = validator.validate_episode(str(carton), "Ep02_Test", strict=True)
    assert len(fails_ds) == 1

    # Blacklisted asset fails
    sb_bad = json.loads(json.dumps(sb))
    sb_bad["scenes"][0]["phases"][0]["bg"] = "bg_ngo_quyen_strategy.png"
    sb_path.write_text(json.dumps(sb_bad, ensure_ascii=False), encoding="utf-8")
    _, fails_b, _ = validator.validate_episode(str(carton), "Ep02_Test", strict=False)
    assert any("Blacklisted" in msg for msg in fails_b)

    # Restore valid storyboard and test Cairo rendering + FFmpeg + --qc-only
    sb_path.write_text(json.dumps(sb, ensure_ascii=False), encoding="utf-8")
    pytest.importorskip("cairo")
    engine.init_worker(str(carton), str(ep), custom_roles=sb["roles"])
    im0 = engine.render_scene_data_driven(0.08, 0.4, 0.75, [0.0, 0.2], sb["scenes"][0])
    im1 = engine.render_scene_data_driven(0.25, 0.4, 0.75, [0.0, 0.2], sb["scenes"][0])
    assert im0.size == (engine.W, engine.H) and im0.mode == "RGB"
    assert im1.size == (engine.W, engine.H) and im1.mode == "RGB"

    if shutil.which("ffmpeg"):
        clip_path = tmp_path / "smoke_v6.mp4"
        sid, nf, _ = engine.render_scene_worker((sb["scenes"][0], 0.2, [0.5, 0.5, 0.5], [0.0, 0.2], str(clip_path)))
        assert sid == "SCENE_01"
        assert nf >= 1
        assert clip_path.is_file() and clip_path.stat().st_size > 0

    engine.main(["--carton-dir", str(carton), "--ep-name", "Ep02_Test", "--qc-only"])
    assert (ep / "output" / "qc_scenes.png").is_file()
    assert (ep / "output" / "qc_2scenes.png").is_file()


def test_shorts_selection_and_render(tmp_path):
    pytest.importorskip("PIL")
    from factory import shorts as cartoon_shorts

    sb = {
        "episode_id": "Ep01_Test",
        "title_vi": "Test Episode",
        "scenes": [
            {"id": "SCENE_01", "section": "boi_canh", "foley": [{"file": "a.wav", "at": 0.0}], "label_vi": "NĂM 938 — BIỂN ĐÔNG", "stamps": [{"text_vi": "GÁY SỚM!"}]},
            {"id": "SCENE_02", "section": "boi_canh", "foley": [{"file": "b.wav", "at": 1.0}], "label_vi": "931–937: PHẢN BỘI", "stamps": [{"text_vi": "ĐÂM LÉN!"}]},
            {"id": "SCENE_03", "section": "boi_canh", "foley": [{"file": "c.wav", "at": 1.0}], "label_vi": "CẦU CỨU NAM HÁN", "stamps": [{"text_vi": "CÕNG RẮN CẮN GÀ NHÀ!"}]},
            {"id": "SCENE_04", "section": "boi_canh", "foley": [], "label_vi": "THÀNH ĐẠI LA", "stamps": [{"text_vi": "GÕ BAY MÀU!"}]},
            {"id": "SCENE_05", "section": "dien_bien", "foley": [{"file": "d.wav", "at": 1.0}], "bleep_at": [10.8], "label_vi": "CỬA SÔNG BẠCH ĐẰNG", "stamps": [{"text_vi": "[BÍP!]"}]},
            {"id": "SCENE_06", "section": "dien_bien", "foley": [], "label_vi": "BÀN CHIẾN THUẬT", "stamps": [{"text_vi": "CHƠI HỆ VẬT LÝ!"}]},
            {"id": "SCENE_07", "section": "dien_bien", "foley": [{"file": "e.wav", "at": 1.0}], "label_vi": "CẮM CỌC GỖ LIM", "stamps": []},
            {"id": "SCENE_08", "section": "dien_bien", "foley": [{"file": "f.wav", "at": 1.0}], "label_vi": "THẢ THÍNH — NHỬ ĐỊCH VÀO RỌ", "stamps": [{"text_vi": "LÊU LÊU!"}]},
            {"id": "SCENE_09", "section": "dien_bien", "foley": [{"file": "g.wav", "at": 1.0}], "screen_shake_at": [8.5], "label_vi": "NƯỚC RÚT — TỚI CÔNG CHUYỆN!", "stamps": [{"text_vi": "XIÊN NHƯ BÚN CHẢ!"}]},
            {"id": "SCENE_10", "section": "y_nghia", "foley": [], "label_vi": "ĐỘC LẬP TỰ CHỦ", "stamps": [{"text_vi": "ĐỘC LẬP TỰ CHỦ!"}]},
            {"id": "SCENE_11", "section": "bai_hoc_sach", "foley": [], "label_vi": "3 BÀI HỌC SGK", "stamps": []},
            {"id": "SCENE_12", "section": "bai_hoc_tra_da", "foley": [], "label_vi": "GÓC TRÀ ĐÁ", "stamps": [{"text_vi": "ĐĂNG KÝ KÊNH NHÁ!"}]},
        ],
    }
    durs = [25.0, 28.0, 42.0, 30.0, 26.0, 38.0, 30.0, 30.0, 65.0, 25.0, 28.0, 40.0]
    timings = []
    cur = 0.0
    for i, sc in enumerate(sb["scenes"]):
        timings.append({"idx": i, "scene": sc, "start": cur, "dur": durs[i]})
        cur += durs[i]

    picks5 = cartoon_shorts.select_viral_scenes(sb, timings, count=5)
    assert len(picks5) == 5
    assert [p["idx"] for p in picks5] == sorted(p["idx"] for p in picks5)
    assert all(p["dur"] <= cartoon_shorts.MAX_SHORT_DUR for p in picks5)
    picked_ids = {p["scene"]["id"] for p in picks5}
    assert {"SCENE_01", "SCENE_05", "SCENE_08", "SCENE_09"}.issubset(picked_ids)

    picks3 = cartoon_shorts.select_viral_scenes(sb, timings, count=3)
    assert len(picks3) == 3

    sb16 = {
        "episode_id": "Ep01_Bach_Dang_938_v3",
        "scenes": [
            {
                "id": f"SCENE_{i:02d}",
                "title": f"Cảnh {i}",
                "foley": [{"file": "a.wav", "at": 1.0}] if i in (1, 5, 9, 12, 13, 16) else [],
                "sfx": [{"file": "b.mp3", "at": 1.0}] if i in (1, 8, 9, 11, 12) else [],
            }
            for i in range(1, 17)
        ],
    }
    timings16 = [
        {"idx": i, "scene": sc, "start": i * 35.0, "dur": 34.0}
        for i, sc in enumerate(sb16["scenes"])
    ]
    picks16 = cartoon_shorts.select_viral_scenes(sb16, timings16, count=5)
    assert len(picks16) == 5
    assert picks16[0]["hook_title"] == "Cảnh 1"
    picked16_ids = {p["scene"]["id"] for p in picks16}
    assert "SCENE_15" not in picked16_ids and "SCENE_16" not in picked16_ids

    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        src_mp4 = tmp_path / "full_16x9.mp4"
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-f", "lavfi", "-i", "color=c=blue:s=1280x720:r=15:d=1.5",
                "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                "-t", "1.5", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac", str(src_mp4),
            ],
            check=True,
        )
        shorts_dir = tmp_path / "Shorts"
        short_timings = [{"idx": 0, "scene": sb["scenes"][0], "start": 0.0, "dur": 1.4}]
        out_files = cartoon_shorts.generate_shorts(
            full_mp4=str(src_mp4),
            sb=sb,
            scene_timings=short_timings,
            out_shorts_dir=str(shorts_dir),
            count=1,
            tmp_dir=str(tmp_path / "shorts_tmp"),
        )
        assert len(out_files) == 1
        out_short = pathlib.Path(out_files[0])
        assert out_short.is_file() and out_short.stat().st_size > 0
        assert (shorts_dir / "SHORTS_METADATA.txt").is_file()

        probe = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height", "-of", "json", str(out_short),
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
        )
        streams = json.loads(probe.stdout)["streams"]
        assert streams[0]["width"] == 1080
        assert streams[0]["height"] == 1920
