---
name: su-viet-cartoon-factory
description: >-
  Canonical Universal Data-Driven v6.0 workflow and creative standard ("Sử Việt Trà Đá Vỉa Hè" — Phòng Lab Tám Chuyện /
  The Chatty Lab) for 2D historical cartoon episodes. Zero Python/YAML edits per episode: all content lives in
  Google Drive `carton/<EP_NAME>/storyboard.json` + `voice/` + `assets/`. Activate for any `Ep*`, `carton`,
  `cartoon_factory`, `storyboard.json`, `Share_Core/pictures`, `Share_SFX_Cartoon`, or historical cartoon production task.
---

# Sử Việt Cartoon Factory — Công Nghiệp Hóa & Đậm Chất Trà Đá Vỉa Hè (v6.0)

## 1. Kiến trúc Chuẩn Công Nghiệp: Git-First Engine, Drive-Only Content
- **Git (`trungyds16-coder/cartoon_factory` & mirror `tlabtool-dev/cartoon_factory`) CHỈ chứa bộ máy dùng chung vĩnh viễn** (cùng chuẩn cấu trúc với `video_AI_tlabtool`):
  - `.github/workflows/`: chỉ gồm 2 file (`ci_test.yml` và `su_viet_cartoon_factory.yml`).
  - `factory/engine.py`: Engine v6.0 song song 4 luồng, đọc 100% từ `storyboard.json` (`phases`, `beat`/`offset`, `roles`, hiệu ứng vector, nhân vật HQ).
  - `factory/validator.py`: Cổng kiểm tra trước khi render (`0 WARN | 0 FAIL`).
  - `factory/shorts.py`: Bộ cắt tự động 3–5 video dọc 9:16 viral + `SHORTS_METADATA.txt`.
  - `factory/schema/storyboard.schema.json`: Schema chuẩn v6.0.
- **KHÔNG BAO GIỜ sửa `.py` hay `.yml` trên GitHub khi:**
  - Chỉnh sửa nội dung/hình/thoại/timing của một tập đã có (như `Ep01_Bach_Dang_938`);
  - Sản xuất tập mới (`Ep02`, `Ep03`, ...) hoặc **chạy render song song nhiều tập cùng lúc** trên GitHub Actions (`concurrency` được nhóm theo `episode_name`).
- **Phân vai tuyệt đối:**
  - **Gemini Web / Chat sản xuất nội dung:** CHỈ sửa/tạo `storyboard.json` (chuẩn v6.0), các file `.wav` thoại trong `voice/`, và ảnh PNG riêng (nếu cần) trong `assets/` của thư mục tập trên Google Drive. **CẤM** viết lại file `.py`, `.yml`, hay tạo bản sao `Copy of ...` / trùng tên file trên Drive.
  - **Antigravity:** Chỉ nâng cấp engine chung trong `factory/` khi phát triển tính năng toàn hệ thống, chạy `pytest`, và dọn/sync Drive an toàn.
- **Bảo vệ kho dùng chung:** KHÔNG BAO GIỜ xóa hay ghi đè `Share_SFX_Cartoon/` hoặc `Share_Core/pictures/`. Không bao giờ đưa private Drive ID/đường dẫn cá nhân vào Git public.

## 2. Cấu trúc Thư mục Chuẩn 4 Phần trên Google Drive (`carton/`)
```text
carton/
├── Share_Core/
│   ├── pictures/               # armors/, hats/, heads/, props/, backgrounds/, scenery/, stickers/
│   └── vocal_foley/{vi,en}/    # Kho vocal foley chuẩn hóa i18n
├── Share_SFX_Cartoon/          # Kho 1.100+ SFX & vocal_foley gốc (CHỈ ĐỌC / BỔ SUNG, KHÔNG XÓA)
├── _backup/                    # Lưu trữ bản cũ (KHÔNG đưa vào pipeline)
└── EpXX_Ten_Tap/               # Ví dụ: Ep01_Bach_Dang_938, Ep02_Ngo_Quyen...
    ├── storyboard.json         # DUY NHẤT 1 file — định nghĩa toàn bộ cảnh, beat, nhân vật, hiệu ứng
    ├── voice/                  # Toàn bộ file thoại .wav (không trùng lặp giữa các cảnh)
    ├── assets/                 # (Tùy chọn) Ảnh nền/đạo cụ riêng cho tập này (.png/.jpg)
    └── output/                 # Output tự động: *_1080p_turbo.mp4, qc_scenes.png, Shorts/
```
*(Ghi chú kỹ thuật: Luôn giữ duy nhất 1 file `storyboard.json` trên Drive — nếu ghi đè bằng Google Drive API/Colab, phải update in-place theo `fileId` thay vì `create` file trùng tên.)*

## 3. DNA Sáng tạo: "Hoạt Hình Lịch Sử Đậm Chất Trà Đá Vỉa Hè"
Kênh **Phòng Lab Tám Chuyện** (VN) / **The Chatty Lab** (EN) biến chính sử thành cuộc tám chuyện hài hước, xéo xắt, dễ nhớ mà **chuẩn sử liệu từng mốc thời gian và địa danh**:

1. **Cấu trúc 4 Phần Kinh Điển (12–16 cảnh, ~12–15 phút, nhịp chuyển hình/cảm xúc 2–4 giây/beat):**
   - **Phần 1 — Cold Open & Bối cảnh:** Mở đầu bằng màn *"Gáy sớm"* của phe phản diện -> cắt tem đỏ `GÁY SỚM!` -> **2–4 câu Lục Bát mở màn kênh** ở quán trà đá -> dẫn vào ván cờ chính trị.
   - **Phần 2 — Âm mưu & Chuẩn bị:** Giải mã sai lầm của địch (tự phụ, tắt mic cố vấn, coi thường thời tiết/địa hình; có thể xếp `seated: true` cho vua ngồi ngai) và sự chuẩn bị điềm tĩnh của phe ta (minh họa X-ray/vật lý đời thường).
   - **Phần 3 — Sa bàn & Tổng phản công:** Sa bàn minh họa chuẩn xác (`map_*.png` + `arrow` + `curve_bracket` + `stake_x_line`) -> màn "thả thính / cà khịa" -> cao trào tổng phản công (`fire_arrows`, `melee_dust`, `screen_shake`, trống chiêng vang trời).
   - **Phần 4 — Kết cục, 3 Bài học SGK & 3 Bài học Quán Trà Đá:**
     - Kết cục lịch sử & ý nghĩa dân tộc.
     - **3 Bài học chuẩn Sách Giáo Khoa** (rõ ý cho học sinh/sinh viên).
     - **3 Bài học Quán Trà Đá Vỉa Hè** (liên hệ công việc, đầu tư, làm sếp, tâm lý đời thường).
     - **4 câu Lục Bát kết** kèm `sfx_vo_dui_bop.wav` + CTA đăng ký kênh.

2. **Luật Giọng đọc & Âm thanh (Audio Laws):**
   - **100% nhất quán giọng Miền Bắc** cho Narrator chính (`Puck`); quan văn/vua lớn tuổi nói chậm rãi, uy nghiêm hoặc khệnh khạng đúng vai.
   - Tối đa 1–2 câu cameo miền Trung/Nam ngắn có chủ đích.
   - **ZERO lặp thoại:** Tuyệt đối không dùng trùng 1 file `.wav` cho 2 cảnh; khi chia nhiều đoạn thoại trong 1 cảnh (`audio: ["s07a.wav", "s07b.wav", ...]`), dùng **`{"beat": i, "offset": s}`** để khớp chính xác từng mili-giây theo độ dài thực tế của mỗi file WAV!
   - **100% Foley/SFX gốc:** Lấy từ `Share_SFX_Cartoon/` và `vocal_foley/`. Chèn `bleep_at` (`[BÍP!]`) đúng nhịp và `bgm_mute` để hạ nhạc nền khi cần nhấn mạnh.

3. **Luật Tạo hình Puppet & Bảng màu 3 Phe (Visual Laws):**
   - Dùng `ROLE_SPEC` có sẵn (`ngoquyen`, `ngoquyen_king`, `tuong_viet`, `hoangthao`, `luucung`, `tieuich`, `kieu`, `duong`, `linh_vn`, `linh_han`, `danlang`, `host`) hoặc khai báo thêm nhân vật mới ngay trong `"roles": {...}` của `storyboard.json`!
   - Nhân vật cao tuổi hỗ trợ `beard_style: "silver"` (râu bạc vẽ nét dưới miệng để lip-sync rõ nét), nhân vật ngồi ngai dùng `seated: true`, kiếm tự xoay 180 độ hướng mũi lên trời.
   - **Phân màu rạch ròi:** Phe ta (đỏ son / vàng đồng / nâu sồng) vs Nội phản (tím than / đen) vs Địch (xanh thép / xanh xám / long bào vàng-xanh).
   - **Cấm tuyệt đối:** Không dùng ảnh sai niên đại (`bg_ngo_quyen_strategy.png` bị `factory.validator` chặn cứng).

## 4. Quy trình 4 Cổng Sản xuất Công nghiệp (Zero Git Edits)
| Cổng | Ai làm & Làm ở đâu | Điều kiện qua cổng |
| :--- | :--- | :--- |
| **Gate 1 — Kịch bản** | Gemini Web xuất kịch bản 4 phần + tạo hình `roles` + Lục Bát + Hook Shorts. | **DỪNG** chờ duyệt. |
| **Gate 2 — Voice & Assets** | Đặt `.wav` vào `carton/<EP>/voice/` và ảnh riêng (nếu có) vào `assets/`. | 0 trùng thoại, 0 file `Copy of`. |
| **Gate 3 — Storyboard & QC Nhanh** | Ghi đè (update in-place) 1 file `storyboard.json` v6.0 -> bấm GitHub Actions `qc_only = true` (~20–30s). | Kiểm tra `output/qc_scenes.png` trên Drive -> **DỪNG** chờ duyệt. |
| **Gate 4 — Render Full & Shorts** | Khi muốn sửa cảnh, **chỉ sửa `storyboard.json` trên Drive** rồi chạy lại `qc_only = true`. Khi ưng ý, chạy `qc_only = false`, `shorts_count = 5`. | Video 1080p + `Shorts/` tự đẩy vào `carton/<EP>/output/`. |

## 5. Tra cứu nhanh `storyboard.json` v6.0
- **`roles`**: `{ "ten_vai": { "armor", "hat", "beard", "beard_style", "glasses", "prop", "skin", "fallback" } }`
- **`scenes[].audio`**: Mảng file WAV trong `voice/` (ví dụ `["ep02_s01a.wav", "ep02_s01b.wav"]`). Mỗi phần tử tương ứng `beat: 0`, `beat: 1`,...
- **`scenes[].phases[]`**: Mỗi phase có `start`, `end` (số giây, `"end"`, hoặc `{"beat": 1, "offset": -0.3}`), `bg`, `fallback_hex`:
  - `effects[]`: `panel`, `winter_rain`, `melee_dust`, `fire_arrows`, `tide_stakes`, `stake_x_line`, `curve_bracket`, `arrow`, `screen_shake`.
  - `sprites[]`: `file`, `x`/`y` (hoặc `x0`/`y0` -> `x1`/`y1`, `move_dur`), `width`, `wobble`, `angle_amp`, `start`, `end`.
  - `characters[]`: `role`, `x`, `y`, `scale`, `facing`, `mood` (`chill`/`smug`/`pointing`/`shout`/`panic`/`sad`/`thumbsup`), `mood_timeline`, `talk_windows` (`"always"` hoặc `[[start, end]]`), `seated`, `dead_after`, `shake`, `prop_override`, `show_prop`.
  - `pills[]`, `bubbles[]`, `stamps[]`: Hỗ trợ `start`, `end` theo giây hoặc `beat`.
- **`bgm_mute`**, **`bleep_at`**, **`screen_shake_at`**, **`qc_t`**, **`shorts`**.

## 6. Self-Audit Sign-Off (In trước khi báo người dùng bấm Run workflow)
```text
[SU VIET CARTOON v6.0 DATA-DRIVEN SIGN-OFF]
- Episode: <EpXX_Name> | Layout: 4-Part Drive (storyboard.json + voice/ + assets/ + output/)
- Drive Hygiene: Single storyboard.json | Zero "Copy of" | Zero duplicate WAVs
- Action: Run workflow `Su Viet Cartoon Factory (1080p Turbo v6 Universal)` with qc_only=<true|false> (ZERO GitHub edits needed)
```
