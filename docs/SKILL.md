---
name: su-viet-cartoon-factory
description: >-
  Canonical Data-Driven v5.0 workflow and creative standard ("Sử Việt Trà Đá Vỉa Hè" — Phòng Lab Tám Chuyện /
  The Chatty Lab) for 2D historical cartoon episodes. Zero Python/YAML edits per episode: all content lives in
  Google Drive `carton/<EP_NAME>/storyboard.json` + WAVs. Activate for any `Ep*`, `carton`, `cartoon_factory`,
  `storyboard.json`, `Share_Core/pictures`, `Share_SFX_Cartoon`, or historical cartoon production task.
---

# Sử Việt Cartoon Factory — Đậm Chất Trà Đá Vỉa Hè (v5.0 Data-Driven)

## 1. Nguyên tắc Vàng: Git-First Engine, Zero-Drift Content
- **Engine & Workflow nằm cố định trong Git** (`trungyds16-coder/cartoon_factory` & mirror `tlabtool-dev/cartoon_factory`):
  - Engine dựng hình song song & ghép âm: `su_viet_cartoon_turbo.py` + `cartoon_declarative.py`
  - Bộ cắt dọc 9:16 tự động: `cartoon_shorts.py`
  - Pre-Flight Validator: `cartoon_validator.py`
  - Universal CI Workflow: `.github/workflows/su_viet_cartoon_factory.yml` (có sẵn cho **mọi tập**, không bao giờ sửa `.yml` hay `.py` để thêm hoặc chỉnh cảnh một tập cụ thể).
- **Phân vai tuyệt đối:**
  - **Gemini Web / Chat tạo nội dung:** CHỈ xuất **kịch bản + danh sách tạo hình nhân vật + lời thoại + file `storyboard.json` (chuẩn v3.0)** và tạo/sync file `.wav` thoại vào thư mục tập trên Google Drive (`carton/<EP_NAME>/`). **TUYỆT ĐỐI KHÔNG** viết đè `su_viet_cartoon_turbo.py` hay `.github/workflows/su_viet_cartoon_factory.yml`.
  - **Antigravity:** Chỉ bảo trì code engine chung trong Git khi nâng cấp tính năng toàn hệ thống, chạy `pytest`, và sync batch an toàn.
- **Bảo vệ kho tài nguyên dùng chung:**
  - **KHÔNG BAO GIỜ** xóa/ghi đè các file trong `Share_SFX_Cartoon/` (1.100+ CC0 SFX/Foley dùng cho nhiều series).
  - **KHÔNG BAO GIỜ** đưa đường dẫn Drive nội bộ hay Folder ID thật vào Git repo public.

## 2. Cấu trúc Dữ liệu Tập Mới trên Google Drive (`Ep02+`)
```text
carton/
├── Share_Core/
│   ├── pictures/               # armors/, hats/, heads/, props/, backgrounds/, scenery/, stickers/
│   └── vocal_foley/{vi,en}/    # Kho vocal foley chuẩn hóa i18n
├── Share_SFX_Cartoon/          # Kho SFX gốc + vocal_foley/ (CHỈ ĐỌC / BỔ SUNG, KHÔNG XÓA)
└── EpXX_Ten_Tap/
    ├── storyboard.json         # Chuẩn v3.0 (schema/storyboard.schema.json) — ĐỊNH NGHĨA TOÀN BỘ CẢNH!
    ├── voice/                  # Hoặc đặt thẳng *.wav ở thư mục gốc tập đều được hỗ trợ
    │   ├── epXX_s01.wav
    │   └── ...
    ├── assets/                 # (Tùy chọn) Ảnh nền/đạo cụ riêng cho tập này (PNG/JPG)
    └── Shorts/                 # (Output tự động) Short_01..05 + SHORTS_METADATA.txt
```

## 3. DNA Sáng tạo: "Hoạt Hình Lịch Sử Đậm Chất Trà Đá Vỉa Hè"
Kênh **Phòng Lab Tám Chuyện** (VN) / **The Chatty Lab** (EN) biến chính sử khô khan thành cuộc tám chuyện hài hước, sắc sảo, dễ nhớ mà vẫn **chuẩn sử liệu**:

1. **Cấu trúc 4 Phần Kinh Điển (12–16 cảnh, ~12–15 phút, nhịp cắt hình 2–4 giây/beat):**
   - **Phần 1 — Cold Open & Bối cảnh:** Mở đầu bằng một màn *"Gáy sớm"* cực hài của phe phản diện -> cắt tem đỏ `GÁY SỚM!` -> **2–4 câu Lục Bát mở màn kênh** ở quán trà đá -> dẫn vào ván cờ chính trị.
   - **Phần 2 — Âm mưu & Chuẩn bị:** Giải mã sai lầm chiến lược của địch (tự phụ, tắt mic cố vấn, coi thường thời tiết/địa hình) và sự chuẩn bị điềm tĩnh, "out trình" của phe ta (kèm minh họa X-ray / vật lý đời thường).
   - **Phần 3 — Sa bàn & Tổng phản công:** Dùng `map` sa bàn chiến thuật trực quan (mũi tên tiến công, bãi phục kích, đánh dấu địa danh chuẩn sử) -> màn "thả thính / cà khịa" -> cao trào tổng phản công (`screen_shake_at`, `fire_arrows`, `melee_dust`, trống chiêng vang trời).
   - **Phần 4 — Kết cục, 3 Bài học SGK & 3 Bài học Quán Trà Đá:**
     - Kết cục lịch sử & ý nghĩa dân tộc.
     - **3 Bài học chuẩn Sách Giáo Khoa** (rõ ý cho học sinh/sinh viên).
     - **3 Bài học Quán Trà Đá Vỉa Hè** (liên hệ công việc, đầu tư, làm sếp, tâm lý đời thường).
     - **4 câu Lục Bát kết** kèm `sfx_vo_dui_bop.wav` + CTA đăng ký kênh.

2. **Luật Giọng đọc & Âm thanh (Audio Laws):**
   - **100% nhất quán giọng Miền Bắc** cho Narrator chính (Puck) xuyên suốt tập; quan văn/vua lớn tuổi nói chậm rãi, uy nghiêm hoặc khệnh khạng đúng vai.
   - Tối đa 1–2 câu cameo giọng miền Trung/Nam ngắn có chủ đích tạo duyên.
   - **ZERO lặp thoại:** Tuyệt đối không dùng trùng 1 file `.wav` cho 2 cảnh khác nhau.
   - **100% Foley/SFX gốc:** Lấy từ `Share_SFX_Cartoon/` và `vocal_foley/` (không dùng âm thanh tổng hợp thô). Chèn `[BÍP!]` (`bleep_at`) đúng giây cho thoại chế hài hước.
   - Dùng `mute_bgm_tail` hoặc `mute_bgm` để hạ nhạc nền khi vào đoạn cao trào nghiêm túc hoặc Lục Bát chốt.

3. **Luật Tạo hình Puppet & Bảng màu 3 Phe (Visual Laws):**
   - Dựng nhân vật bằng khối `"roles"` trong `storyboard.json` kết hợp PNG từ `Share_Core/pictures/` (`armors/`, `hats/`, `heads/`, `props/`).
   - **Phân màu rạch ròi:** Phe Đại Việt (đỏ son / vàng đồng / nâu sồng) vs Nội phản (tím than / đen) vs Địch phương Bắc (xanh thép / xanh xám / long bào vàng-xanh).
   - **Cấm tuyệt đối:** Không dùng ảnh sai niên đại (đã khóa cứng `bg_ngo_quyen_strategy.png` trong `cartoon_validator.py`), không để nhân vật đứng đơ quá 4 giây mà không đổi `mood`, `bubbles`, `stamps` hoặc cắt `shots`.

## 4. Quy trình 4 Cổng Sản xuất (Dừng chờ duyệt tại Cổng 1–3)
| Cổng | Sản phẩm đầu ra | Điều kiện qua cổng |
| :--- | :--- | :--- |
| **Gate 1 — Kịch bản** | Kịch bản 4 phần + Bảng tạo hình `roles` + Lục Bát mở/kết + Hook 3–5 Shorts. | **DỪNG** chờ người dùng duyệt. |
| **Gate 2 — Voice & Asset** | File `.wav` cho từng cảnh trong `carton/<EP>/` (+ ảnh riêng nếu có trong `assets/`). | 0 thoại trùng, 0 lệch giọng. |
| **Gate 3 — Storyboard & QC Nhanh** | Xuất `storyboard.json` v3.0 -> chạy `cartoon_validator.py` (**0 FAIL**) -> chạy GitHub Actions với `qc_only = true` (~30 giây) để xuất `qc_scenes.png`. | Xem ảnh `qc_scenes.png` -> **DỪNG** chờ duyệt. |
| **Gate 4 — Render 1080p & Shorts** | Chạy GitHub Actions với `qc_only = false`, `shorts_count = 5`. Output tự đẩy về Drive (`*_1080p_turbo.mp4` + `Shorts/`). | Render xanh, Shorts đủ metadata. |

## 5. Tra cứu nhanh `storyboard.json` v3.0 (Không cần đụng Python)
- **`roles`**: Khai báo nhân vật riêng của tập (`armor`, `hat`, `beard`, `glasses`, `prop`, `skin`, `fallback`).
- **`scenes[].shots[]`**: Chia nhiều góc máy trong 1 cảnh theo mốc thời gian `from` (giây tính từ đầu cảnh):
  - `bg` (hoặc `map` với `water_polygons`, `water_paths`, `zones`, `arrows`, `markers`)
  - `sprites[]` (`file`, `x`, `y`, `width`, `at`, `until`, `bob`, `slide`, `layer`)
  - `characters[]` (`role`, `x`, `y`, `scale`, `mood` [`smug`/`pointing`/`shout`/`panic`/`sad`/`thumbsup`], `talk` [`true`/`false`/`[t0,t1]`], `facing` [`1`/`-1`], `dead` [`false`/`true`/giây])
  - `effects[]` (`rain`, `fire_arrows`, `melee_dust`, `screen_shake`, `arrow`)
  - `bubbles[]`, `pills[]`, `stamps[]` (`x`, `y`, `text`, `at`, `until`, `bg`, `color`, `angle`)
- **`shorts[]`**: Chỉ định trước 3–5 cảnh cắt dọc 9:16 kèm `hook_vi` giật tít (nếu bỏ trống engine sẽ tự chấm điểm chọn).

## 6. Self-Audit Sign-Off (In trước khi sync Drive hoặc bấm Run workflow)
```text
[SU VIET CARTOON v5.0 DATA-DRIVEN SIGN-OFF]
- Episode: <EpXX_Name> | Layout: v3.0 Declarative (Zero .py/.yml changes)
- Gates: [G1: PASS] [G2: PASS] [G3 QC-Only: PASS]
- Validator: python3 cartoon_validator.py --carton-dir <dir> --ep-name <EpXX_Name> -> 0 WARN | 0 FAIL
```
