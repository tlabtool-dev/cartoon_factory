# Su Viet Cartoon Factory (v6.0 Universal Data-Driven)

Git-First pipeline for rendering 2D historical cartoon episodes (`1280x720 @ 15fps` Cairo + Pillow upscaled to `1920x1080` MP4 via FFmpeg) plus **3–5 auto-cut viral 9:16 Shorts** (`1080x1920`), pushing all outputs directly to Google Drive without storing any media or artifacts on GitHub.

**Zero GitHub Edits Per Episode:** Upgrading `Ep01`, editing scenes, or running `Ep02`, `Ep03`, ... in parallel requires **NO changes** to `.py` files or `.github/workflows/*.yml`. Everything for each episode lives on Google Drive under `carton/<EP_NAME>/`.

## Repository Structure (Git)

```text
cartoon_factory/
├── .github/workflows/
│   ├── ci_test.yml                  # Push/PR smoke tests (YAML, security, Cairo, FFmpeg, Shorts, Validator)
│   └── su_viet_cartoon_factory.yml  # Universal workflow_dispatch: Sync -> Validate -> Render (Full or qc_only) -> Drive
├── docs/
│   ├── SKILL.md                     # Canonical Skill ("Sử Việt Trà Đá Vỉa Hè" v6.0)
│   └── GEMINI_WEB_PROMPT.md         # Copy-paste System Prompt / Gem Instruction for Gemini Web
├── factory/
│   ├── __init__.py
│   ├── engine.py                    # Parallel v6.0 universal data-driven engine + --qc-only + --test-bench
│   ├── shorts.py                    # Viral scene scorer, 9:16 comic overlay builder, FFmpeg vertical renderer
│   ├── validator.py                 # Pre-flight validator (0 WARN | 0 FAIL)
│   └── schema/
│       └── storyboard.schema.json   # JSON Schema (Draft 2020-12) for storyboard.json v6.0
├── tests/
│   └── test_smoke.py
├── requirements.txt
├── requirements-dev.txt
└── .gitignore
```

## Google Drive Episode Structure (`carton/`)

```text
carton/
├── Share_Core/pictures/             # Shared HQ armors, hats, heads, props, backgrounds, scenery, stickers
├── Share_SFX_Cartoon/               # Protected shared CC0 SFX + vocal_foley library
└── <EP_NAME>/
    ├── storyboard.json              # Single source of episode data (v6.0 phases/beats/roles)
    ├── voice/                       # Episode voice WAVs
    ├── assets/                      # Optional episode-specific PNG/JPG plates
    └── output/                      # Auto-uploaded *_1080p_turbo.mp4, qc_scenes.png, Shorts/
```

## Local Testing & Validation

```bash
pip install -r requirements-dev.txt
python -m pytest -v
python -m factory.engine --test-bench
python -m factory.validator --carton-dir /path/to/carton --ep-name Ep01_Bach_Dang_938 --strict
python -m factory.engine --carton-dir /path/to/carton --ep-name Ep01_Bach_Dang_938 --qc-only
```

## Running on GitHub Actions

Configure once per repo in **Settings -> Secrets and variables -> Actions**:
1. **Secrets -> `RCLONE_CONF`** (with `[gdrive]` remote)
2. **Variables (or Secrets) -> `CARTON_FOLDER_ID`** (`<YOUR_CARTON_DRIVE_FOLDER_ID>`)
3. Open **Actions -> Su Viet Cartoon Factory (1080p Turbo v6 Universal) -> Run workflow**:
   - `episode_name`: e.g. `Ep01_Bach_Dang_938` (multiple episodes can run in parallel)
   - `qc_only`: `true` for a ~20–30s `output/qc_scenes.png` preview, `false` for full 1080p MP4 + Shorts
   - `shorts_count`: `5` (default), `4`, `3`, or `0` (disable Shorts)
