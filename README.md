# Su Viet Cartoon Factory

Git-First pipeline for rendering 2D historical cartoon episodes (`1280x720 @ 15fps` Cairo + Pillow upscaled to `1920x1080` MP4 via FFmpeg) plus **3–5 auto-cut viral 9:16 Shorts** (`1080x1920`), pushing all outputs directly to Google Drive without storing any media or artifacts on GitHub.

## Repository Structure

```text
cartoon_factory/
├── .github/workflows/
│   ├── ci_test.yml                  # Push/PR smoke tests (YAML, security, Cairo, FFmpeg, Shorts E2E)
│   └── su_viet_cartoon_factory.yml  # Manual workflow_dispatch: Sync Drive -> Render Full + Shorts -> Upload to Drive
├── tests/
│   └── test_smoke.py
├── su_viet_cartoon_turbo.py         # Parallel 12-scene cartoon engine + QC sheet + Shorts trigger
├── cartoon_shorts.py                # Viral scene scorer, 9:16 comic overlay builder, FFmpeg vertical renderer
├── requirements.txt
├── requirements-dev.txt
└── .gitignore
```

- **Git** stores only Python code, workflows, and tests.
- **Google Drive** (`carton/`) stores `.wav`, `.png`, `storyboard.json`, shared SFX/foley, and all rendered outputs (`<EP>_1080p_turbo.mp4`, `qc_12scenes.png`, `Shorts/Short_01_*.mp4`..`Short_05_*.mp4`, `Shorts/SHORTS_METADATA.txt`). **Zero** output files are stored on GitHub or GitHub Artifacts.

## Local Testing

```bash
pip install -r requirements-dev.txt
python -m pytest -v
python su_viet_cartoon_turbo.py --test-bench
```

## Connecting Google Drive for GitHub Actions

The public repo contains **no** Drive credentials or private folder IDs. Configure once per repo in **Settings -> Secrets and variables -> Actions**:

1. **Secrets -> New repository secret**:
   - Name: `RCLONE_CONF`
   - Value: your `rclone.conf` contents (with a `[gdrive]` Google Drive remote).
2. **Variables** (or **Secrets**) **-> New repository variable/secret**:
   - Name: `CARTON_FOLDER_ID`
   - Value: `<YOUR_CARTON_DRIVE_FOLDER_ID>`
3. Open **Actions -> Su Viet Cartoon Factory (1080p Turbo) -> Run workflow**:
   - `episode_name`: e.g. `Ep01_Bach_Dang_938`
   - `carton_folder_id`: leave blank to use `CARTON_FOLDER_ID`, or paste a folder ID override
   - `shorts_count`: `5` (default), `4`, `3`, or `0` (disable Shorts)

All rendered Full 16:9 MP4, `qc_12scenes.png`, and `Shorts/` files are uploaded directly back to your Google Drive episode folder.
