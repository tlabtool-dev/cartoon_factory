# Su Viet Cartoon Factory (v5.0 Data-Driven)

Git-First pipeline for rendering 2D historical cartoon episodes (`1280x720 @ 15fps` Cairo + Pillow upscaled to `1920x1080` MP4 via FFmpeg) plus **3–5 auto-cut viral 9:16 Shorts** (`1080x1920`), pushing all outputs directly to Google Drive without storing any media or artifacts on GitHub.

**Zero-Code Per Episode:** Upgrading an existing episode or launching `Ep02+` requires **NO edits** to `.py` files or `.github/workflows/*.yml`. Everything lives in Google Drive `carton/<EP_NAME>/storyboard.json` (v3.0 declarative schema) + WAV audio + optional episode-specific PNGs.

## Repository Structure

```text
cartoon_factory/
├── .github/workflows/
│   ├── ci_test.yml                  # Push/PR smoke tests (YAML, security, Cairo, FFmpeg, Shorts, Declarative E2E)
│   └── su_viet_cartoon_factory.yml  # Universal workflow_dispatch: Sync -> Validate -> Render (Full or qc_only) -> Drive
├── docs/
│   ├── SKILL.md                     # Canonical Skill ("Sử Việt Trà Đá Vỉa Hè" v5.0)
│   └── GEMINI_WEB_PROMPT.md         # Copy-paste System Prompt / Gem Instruction for Gemini Web
├── schema/
│   └── storyboard.schema.json       # JSON Schema (Draft 2020-12) for storyboard.json v3.0
├── examples/
│   └── Ep_Template_storyboard_v3.json
├── tests/
│   └── test_smoke.py
├── cartoon_declarative.py           # Data-driven shot, character, sprite, effect & tactical map renderer
├── cartoon_validator.py             # Pre-flight validator (schema, roles, assets, audio, blacklist)
├── cartoon_shorts.py                # Viral scene scorer, 9:16 comic overlay builder, FFmpeg vertical renderer
├── su_viet_cartoon_turbo.py         # Parallel 720p->1080p engine + --qc-only fast preview + Shorts trigger
├── requirements.txt
├── requirements-dev.txt
└── .gitignore
```

- **Git** stores only reusable engine code, schemas, docs, workflows, and tests.
- **Google Drive** (`carton/`) stores `Share_Core/pictures/`, `Share_SFX_Cartoon/`, per-episode `storyboard.json`, `.wav` voices, optional `assets/`, and rendered outputs (`*_1080p_turbo.mp4`, `qc_scenes.png`, `Shorts/`). **Zero** output files are stored on GitHub or GitHub Artifacts.

## Local Testing & Validation

```bash
pip install -r requirements-dev.txt
python -m pytest -v
python su_viet_cartoon_turbo.py --test-bench
python cartoon_validator.py --carton-dir /path/to/carton --ep-name Ep02_Example --strict
python su_viet_cartoon_turbo.py --carton-dir /path/to/carton --ep-name Ep02_Example --qc-only
```

## Connecting Google Drive for GitHub Actions

Configure once per repo in **Settings -> Secrets and variables -> Actions**:

1. **Secrets -> New repository secret**: `RCLONE_CONF` (with `[gdrive]` remote)
2. **Variables (or Secrets) -> New**: `CARTON_FOLDER_ID` (`<YOUR_CARTON_DRIVE_FOLDER_ID>`)
3. Open **Actions -> Su Viet Cartoon Factory (1080p Turbo v5 Data-Driven) -> Run workflow**:
   - `episode_name`: e.g. `Ep01_Bach_Dang_938` or `Ep02_Ngo_Quyen`
   - `qc_only`: `true` for a ~30s `qc_scenes.png` visual preview before full render, `false` for full 1080p MP4 + Shorts
   - `shorts_count`: `5` (default), `4`, `3`, or `0` (disable Shorts)
