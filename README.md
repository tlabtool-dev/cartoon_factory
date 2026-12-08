# Su Viet Cartoon Factory

Git-First pipeline for rendering 2D historical cartoon episodes (`1280x720 @ 15fps` Cairo + Pillow upscaled to `1920x1080` MP4 via FFmpeg) without storing heavy media files in Git.

## Repository Structure

```text
cartoon_factory/
├── .github/workflows/
│   ├── ci_test.yml                  # Push/PR smoke tests (YAML, security, Cairo, FFmpeg)
│   └── su_viet_cartoon_factory.yml  # Manual workflow_dispatch to sync Drive -> Render -> Upload
├── tests/
│   └── test_smoke.py
├── su_viet_cartoon_turbo.py         # Parallel 12-scene cartoon engine
├── requirements.txt
├── requirements-dev.txt
└── .gitignore
```

- **Git** stores only Python code, workflows, and tests.
- **Google Drive** (`carton/`) stores `.wav`, `.png`, `storyboard.json`, shared SFX/foley, and rendered `.mp4` outputs.

## Local Testing

```bash
pip install -r requirements-dev.txt
pytest -v
python su_viet_cartoon_turbo.py --test-bench
```

## Connecting Google Drive for GitHub Actions (When Ready)

The public repo contains **no** Drive credentials or private folder IDs. When you are ready to run `Su Viet Cartoon Factory (1080p Turbo)` in GitHub Actions:

1. Open **Settings -> Secrets and variables -> Actions** in the GitHub repository:
   - **Secrets -> New repository secret**:
     - Name: `RCLONE_CONF`
     - Value: your `rclone.conf` contents (containing a Google Drive remote, e.g. `[gdrive]`).
   - **Variables** (or **Secrets**) -> **New repository variable/secret**:
     - Name: `CARTON_FOLDER_ID`
     - Value: `<YOUR_CARTON_DRIVE_FOLDER_ID>`
2. Open **Actions -> Su Viet Cartoon Factory (1080p Turbo) -> Run workflow**:
   - `episode_name`: e.g. `Ep01_Bach_Dang_938`
   - `carton_folder_id`: leave blank to use `CARTON_FOLDER_ID`, or paste a folder ID override
   - `upload_qc_artifact`: keep `false` on public repos if you do not want QC images downloadable from GitHub Actions Artifacts.
