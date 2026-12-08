import pathlib
import py_compile
import shutil
import sys
import wave

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"

FORBIDDEN_TOKENS = [
    "1. CÁ NHÂN",
    "1. CA NHAN",
    "/working_dir/",
    "1OgfnjCn5y" + "obIp61b4yaKBBSGKvxXmEP1",
    "15LugDMDIs" + "fusE0P11JcWM5_qhTW06XC-",
    "1VFtvIRmde" + "IHqBnPZ4FVqR3E2y7-B7lAW",
    "12yora2Wyn" + "X3zah0_gYG7uh31J0zwhTIf",
    "1XZKyjfDWS" + "LBldS5KgZotlDA_xaqXGf7w",
]


def _tracked_text_files():
    files = [
        REPO_ROOT / "su_viet_cartoon_turbo.py",
        REPO_ROOT / "README.md",
        REPO_ROOT / "requirements.txt",
        REPO_ROOT / "requirements-dev.txt",
    ]
    files.extend(sorted(WORKFLOWS_DIR.glob("*.yml")))
    return files


def test_python_syntax_compiles(tmp_path):
    target = REPO_ROOT / "su_viet_cartoon_turbo.py"
    cfile = tmp_path / "su_viet_cartoon_turbo.pyc"
    py_compile.compile(str(target), cfile=str(cfile), doraise=True)
    assert cfile.is_file()


def test_no_private_ids_or_internal_paths():
    for path in _tracked_text_files():
        text = path.read_text(encoding="utf-8")
        for token in FORBIDDEN_TOKENS:
            assert token not in text, f"Forbidden token {token!r} found in {path.name}"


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

    render_wf = yaml.safe_load((WORKFLOWS_DIR / "su_viet_cartoon_factory.yml").read_text(encoding="utf-8"))
    assert "concurrency" in render_wf
    assert render_wf["jobs"]["render-cartoon"]["timeout-minutes"] >= 60


def test_cairo_audio_and_procedural_scenes(tmp_path):
    pytest.importorskip("cairo")
    pytest.importorskip("PIL")
    np = pytest.importorskip("numpy")

    import su_viet_cartoon_turbo as engine

    assert engine.hex_rgb("#FFFFFF") == (1.0, 1.0, 1.0)
    assert abs(engine.ease_out_back(1.0) - 1.0) < 1e-6

    tone = engine.sfx_bleep(dur=0.2, freq=440)
    env = engine.compute_envelope(tone, fps=engine.FPS)
    assert len(env) >= 1
    assert float(np.max(env)) <= 1.0

    bgm = engine.make_quirky_bgm(1.0, [(0.2, 0.5)])
    assert len(bgm) == engine.SR

    for sid, t_val in [("SCENE_02", 1.0), ("SCENE_09", 1.0), ("SCENE_11", 21.0)]:
        im = engine.RENDERERS[sid](t_val, 25.0, 0.5)
        assert im.size == (engine.W, engine.H)
        assert im.mode == "RGB"

    if shutil.which("ffmpeg"):
        clip_path = tmp_path / "smoke_s11.mp4"
        sid, nf, _ = engine.render_scene_worker(("SCENE_11", 0.2, [0.5, 0.5, 0.5], str(clip_path)))
        assert sid == "SCENE_11"
        assert nf >= 1
        assert clip_path.is_file()
        assert clip_path.stat().st_size > 0

    # Ensure validate_episode_inputs fails fast on missing files
    bad_wav = tmp_path / "missing.wav"
    assert not bad_wav.exists()
    with pytest.raises(FileNotFoundError):
        engine.validate_episode_inputs(
            {"scenes": [{"id": "SCENE_11", "audio": ["missing.wav"], "foley": []}]},
            str(tmp_path),
            str(tmp_path),
        )

    # Ensure validate_episode_inputs passes when audio exists
    ok_wav = tmp_path / "ok.wav"
    with wave.open(str(ok_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(engine.SR)
        wf.writeframes(b"\x00\x00" * (engine.SR // 10))
    engine.validate_episode_inputs(
        {"scenes": [{"id": "SCENE_11", "audio": ["ok.wav"], "foley": []}]},
        str(tmp_path),
        str(tmp_path),
    )
