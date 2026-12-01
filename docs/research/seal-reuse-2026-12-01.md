# Seal dùng lại bước đã đạt: vì sao các lần trước hỏng, và làm được chưa (2026-12-01)

Điều tra thuần, không sửa code. Mỗi khẳng định được đánh dấu:

- **[đo]**: đo trực tiếp trong lần điều tra này, hoặc đọc thẳng từ record/ledger/git.
- **[suy]**: suy luận từ code, ADR hoặc từ các phép đo, chưa chạy thử.

File kèm theo nằm trong `/home/loginuserxx/harnesses/autonomous-workshop/docs/research/seal-reuse-2026-12-01/`:

- `dependencies.png`: đồ thị phụ thuộc.
- `probe.py`: build một Component trong tiến trình và in mọi key mà các lần thử trước từng hash.
- `gen_raw.py`: chạy gen với bước chuẩn hoá màu STEP (#400) bị tắt, để có byte kiểu trước #400.
- `modules_of.py`: liệt kê các file repo mà một công cụ thực sự nạp.
- `graph.py`: vẽ đồ thị.
- `measured/`: JSON đầu ra và `hashes.txt`.

## Tóm tắt

1. **Các lần trước hỏng phần lớn không phải vì sai số số thực.** Thủ phạm chính là *thứ tự*, không phải giá trị:
   - thứ tự ghi trong file (NAUO ordinal, khối màu MDGPR, container BinTools);
   - thứ tự Boolean song song;
   - thứ tự map theo địa chỉ bộ nhớ của OCCT offset (#395).

   Sai số số thực thật sự chỉ xuất hiện ở hai chỗ:
   - Boolean song song cho thể tích lệch ≤1.13e-8 mm³ (ADR 0073);
   - `BRepTools.Write` lệch cỡ 1e-17 giữa các tiến trình, cộng với việc chọn đường chéo tam giác khác nhau (#121).

   Cả hai đã được gỡ: serial Booleans (#102) và lượng tử 1 µm (#121). **[đo]** git/ADR, **[đo]** thí nghiệm bên dưới.
2. **Sau #399 và #400, cùng một Component build hai lần cho ra byte và mọi key trùng nhau.** Đã kiểm tra với:
   - shape identity, BinTools, BRepTools;
   - thể tích và bbox ở full precision;
   - STEP đã chuẩn hoá;
   - báo cáo `kit_tree` có press.

   Chỉ STEP *không* chuẩn hoá (kiểu trước #400) là còn khác. **[đo]**
3. **Lý do thật khiến Kyoto không được dùng lại là chính sách, không phải float.**
   - `seal_proof` chỉ dùng lại bước `print-gates` (`reusable_print_gates`).
   - `step_key` của các bước khác không chứa closure thư viện, nên bật dùng lại cho chúng bây giờ sẽ **dùng lại sai**.
   - Ví dụ: key preflight của Kyoto r14→r15 không đổi dù #410 đã đổi code ghi STEP. **[đo]** record, **[suy]** hệ quả.
4. **Đề xuất:** key theo đầu vào khai báo + nội dung closure công cụ thực sự nạp + vân tay môi trường + argv đã chuẩn hoá đường dẫn + env; không bao giờ key theo output hay số đo.
   - Tiết kiệm ước tính cho 7 seal Kyoto: khoảng 15–25 h. **[suy]**
   - Cần sửa ADR 0098 và ADR 0094; đó là quyết định của chủ.

---

## 1. Lịch sử các lần thử

Tác giả mọi commit: `reinSQPR` (GitHub: `reinSPQR`, Rein). **[đo]** `git log`

| Ngày | Commit / PR | Thứ được dùng lại | Key | Hỏng ở đâu | Bản chất |
|---|---|---|---|---|---|
| 2026-09-21 | d30d7eb3d (ADR 0069) | các part không đổi của Correction Run | sha256 byte STEP so với `made.json` | #40 (09-24): 11/24 part khác byte | NAUO ordinal trong STEP (**thứ tự**); Boolean round-off ≤1.13e-8 mm³ (**float**, do Boolean song song) |
| 2026-09-24 | 58b3e2241, a51862be1 (ADR 0073) | carry forward theo B-rep | sha của `BinTools.Write_s` | belt_cell hash khác mỗi lần build (amendment #74, 09-25) | **thứ tự** container từ Boolean song song; đã chuyển sang điểm mẫu sắp theo nội dung (`shape_identity`) |
| 2026-09-24 | c9ae06c2c, 6f3b4a090 (ADR 0070) | verdict quét final của `verify_project` | byte STEP + closure công cụ | gãy mỗi khi byte STEP đổi (đến #400) | **thứ tự** (khối màu, xem #400) |
| 2026-09-24 | d853a3822 (#42) | tessellation assembled-round | B-rep | — | vẫn dùng |
| 2026-10-05 | b2096008b (#102) | — | — | Boolean song song cho *hình học khác thật*: 7 build ra 2f8e11…, 1 build ra 567d16… và rivet bị từ chối | **thứ tự/đa luồng**, không phải sai số nhỏ. Sửa bằng serial Booleans và `reproduce_build` |
| 2026-10-07 | e3c1cfb4d (#110) | staleness | chỉ Geometry Sources | — | thu hẹp phạm vi |
| 2026-10-14 | a7d9b2443 (#121, issue vẫn OPEN) | motion evidence | hash `BRepTools.Write` + lưới tam giác | lệch 1e-17, đường chéo khác giữa các tiến trình | **float thật**. Sửa: đỉnh lượng tử 1 µm + dấu thể tích |
| 2026-11-01 | #170/#178 (#165, #166, #175) | lock | fallback byte STEP | | byte STEP chưa ổn định |
| 2026-11-02 | c0b322bba (ADR 0096) | seal: approved = build | `step_sha256` + identity + carry key; proof_diff làm tròn 3 chữ số | #200 mở cùng ngày (beaver B9): byte STEP khác | **thứ tự** khối màu MDGPR |
| 2026-11-07 | 723b06683 (#234, ADR 0098) | mọi bước batch | `step_key` | seal không truyền `previous`, nên **không bao giờ dùng lại** | thiếu nối dây |
| 2026-11-17 | be10287f2 (#346) | chỉ print-gates | `@sources` + contract + LOCK + make_round + argv + `WORKSHOP_FIT_TABLE` | không thấy hỏng (mục 2) | — |
| 2026-11-18 | #357/#358 | carry key | | carry key cũ vì thứ tự thay ảnh | **thứ tự thao tác**, không phải float |
| 2026-11-28 | #399 (#395) | verdict `kit_tree` | — | cùng key, verdict PASS rồi FAIL | OCCT offset dùng map theo địa chỉ TShape (heap, ASLR, chuỗi argv/env). Sửa: kernel chạy trong child chuẩn (`kit_kernel.py`, `-s -P`, env cố định, tắt ASLR) và góc cửa sổ snap lưới 0.001 mm |
| 2026-11-29 | #400 (#200) | byte STEP | — | khối MDGPR ghi theo địa chỉ shape | **thứ tự**. Sửa: `step_style_order` chuẩn hoá |

**Kết luận [suy]:** cảm giác "hỏng vì sai số số thực" đến từ hai hiện tượng.

- Byte/hash khác dù hình học giống. Nguyên nhân là thứ tự ghi, phụ thuộc địa chỉ bộ nhớ.
- Kết quả khác thật. Nguyên nhân là đa luồng hoặc thứ tự map (#102, #395). Triệu chứng của nó *giống* float (lệch vài e-8, cạnh nhỏ thay đổi), nhưng gốc là tính không tất định của thứ tự.

Đề xuất so sánh có dung sai đã bị bác trong ADR 0073, và bác đúng: dung sai không chữa được thứ tự.

### Thí nghiệm: build một Component thật hai lần (sau #399/#400)

Thiết lập:

- Amsterdam kit, part `house-1`.
- 3 tiến trình tuần tự, khác `PYTHONHASHSEED`, khác env, có biến đệm `PAD` để dời layout heap.
- Serial Booleans, 1 luồng. Build mất 15.9 s.

Kết quả **[đo]** (`measured/p1–p3.json`):

| Key (của lần thử) | Kết quả |
|---|---|
| `shape_identity` (ADR 0073 #74) | GIỐNG: 25e91c01…f17e6f61d |
| sha `BinTools.Write_s` (ADR 0073 gốc) | GIỐNG |
| sha `BRepTools.Write` (#121 trước sửa) | GIỐNG |
| thể tích full precision `repr` | GIỐNG: 8236.2565808941 |
| bbox full precision | GIỐNG |
| làm tròn 3 chữ số (ADR 0096) | GIỐNG |
| số solid, sha thể tích từng solid | GIỐNG (7) |

- `drawbridge` × 2: mọi key GIỐNG. **[đo]** `measured/d4–d5.json`
- `gen --write house-1` (byte STEP):
  - **có #400** × 2: GIỐNG, sha `da816853f932e8c6…`, 1 688 158 byte;
  - **tắt #400** × 2: KHÁC (`e950f2d1…` và `5761e7b3…`, 1 688 214 byte). Khác biệt bắt đầu ở dòng 39 414, ngay sau MDGPR đầu tiên (dòng 39 413), và chỉ nằm trong khối màu (144 dòng);
  - identity giống ở cả 4 lần.

  **[đo]** `measured/gen-*.json`, `hashes.txt`. File approved gốc của Amsterdam hash ra `5b44939e…`, khác do được viết bằng công cụ cũ. **[đo]**
- `kit_tree` có press (Miami, pen-tower), 2 tiến trình song song, khác thư mục và env: báo cáo giống byte, sha `e059a8df84ff1495`, PASS, 14 sequence. **[đo]**
- **Chưa thử:** Boolean song song, vì quy tắc 1 luồng. Theo #102 thì nó vẫn không tất định, nên mọi key phải giả định 1 luồng (`cadthreads.pin`). **[suy]**

**Nguyên nhân nào đã hết:**

- Hết:
  - NAUO/khối màu (#400);
  - container BinTools (#74 dùng điểm mẫu, và serial Boolean);
  - Boolean song song (#102, PR #367 1 luồng);
  - offset theo địa chỉ (#399);
  - float 1e-17 trong motion (#121).
- Còn mở:
  - #121 chưa đóng trên GitHub, dù đã có fix;
  - mọi công cụ *chưa đi qua* child chuẩn của #399 về lý thuyết vẫn có thể gặp thứ tự theo địa chỉ, nếu nó dùng OCCT offset/map. **[suy]** Chỉ `kit_tree` có press được bọc.

---

## 2. Dùng lại print-gates hiện nay

**Key** (`seeded_batch.step_key` cộng `_reusable`) gồm:

- argv;
- sha của `argv[:2]` (python và make_round);
- byte các input khai báo: `@sources` (bao đóng import tĩnh của `batch_sources.source_closure`, và toàn bộ `.py` của project khi có nạp động), CONTRACT, `LOCK.json`;
- `WORKSHOP_FIT_TABLE`.

Điều kiện thêm để dùng lại: byte báo cáo trước còn nguyên và `gates_summary_passed`. **[đo]** code

- **Có tránh float không:** có. Key chỉ gồm byte đầu vào, không chứa số đo hay output nào. **[đo]** code
- **Đã từng dùng lại** 3 lần (`cache_hit: true` trong timing ledger): **[đo]**
  - Kyoto tray, 2026-11-17 19:04, key `ea4eb2ffe6`;
  - Amsterdam kit, 11-17 21:32 và 23:27, key `531704add9`.
- **Dùng lại sai:** không thấy bằng chứng. Các final sau đó đều PASS; lần Amsterdam FAIL ngày 11-18 là do carry key (#357). **[đo]** ledger
- **Từ chối sai (bỏ lỡ):** Kyoto r11→r12 key print-gates đổi `9fbccde8c5 → cb810d9664`. Lý do là #400 đổi `LOCK.json`, và cadgen *thật sự* đổi byte STEP, nên từ chối là đúng. **[đo]** `seeded-batch.json`
- **Lỗ hổng tiềm ẩn [suy]:** `make_round` import `workshop.wish.design_contract`, `workshop.make.proof_diff` và `workshop.wish.fit_tables`. Chúng nằm ngoài `LOCK.json` (LOCK chỉ phủ skills). Nếu sửa các module đó mà không đổi skills, key print-gates không đổi. Chưa thấy xảy ra.
- **Các bước khác chưa bao giờ được dùng lại**, vì `reusable_print_gates` lọc bỏ chúng. Bằng chứng từ Kyoto: **[đo]** `seal/proof/measure/seeded-batch.json`, `seal-preflight.json`, ledger
  - **r8:** key `tree` `a2bd2b8ead` giống hệt preflight r8, nhưng verdict PASS rồi FAIL (#395). Trước #399, verdict *không* là hàm của key, nên dùng lại lúc đó sẽ là may rủi.
  - **r11→r12:** preflight `0403cfef21`, tree `e5b1e8b079`, final `87519d150a` đều **không đổi**, nhưng vẫn chạy lại hết (~6.5 h). Đây là từ chối không cần thiết, nhưng *chỉ nhìn bề ngoài*: #400 đã đổi cadgen, thứ preflight và final có dùng. Vậy key giữ nguyên là *sai*, và nếu bật dùng lại thì đây là dùng lại sai. **[suy]**
  - **r14→r15:** preflight `31543abadc` không đổi dù #410 đã đổi `kit_print`/`step_export` mà preflight có chạy. Đây là ví dụ rõ: `step_key` thiếu closure thư viện. **[đo]** key, **[suy]** hệ quả.
  - `final-verification` cũng thiếu closure trong `step_key`. Nó được bảo vệ nhờ closure ADR 0070 riêng của `verify_project`, thứ dùng lại PASS/FAIL trong khoảng 2 s (Amsterdam final 2.3 s). **[đo]**
- Mỗi lần reseal Kyoto đều trùng với một thay đổi nguồn hoặc công cụ: **[đo]** git + ledger
  - r10: #396/#399 `kit_tree`;
  - r11: sửa nguồn L19;
  - r12: #400 cadgen;
  - r13: cài lại `print_details` (nguồn);
  - r14: #407 và worktree mới (đường dẫn đổi trong argv nên mọi key đổi);
  - r15: #410.

  Vì vậy cache theo nội dung giúp *ít* hơn mức trông có vẻ. Phần lớn tiết kiệm đến từ chỗ phân biệt được bước nào thực sự nạp file đã đổi.

---

## 3. Phụ thuộc giữa các bước seal

![dependencies](seal-reuse-2026-12-01/dependencies.png)

Đã tự xem ảnh: các box không chồng nhau và mũi tên đúng.

Bảng dưới lấy giờ từ Kyoto r14 trong timing ledger, tổng 27 512 s ≈ 7.6 h. **[đo]** giờ, code cho đọc/ghi.

| Bước | Đọc | Ghi | Tiêu thụ output của bước khác | Cache CAD chung | Giờ r14 |
|---|---|---|---|---|---|
| prechecks + identities #1 (`make_round --identities-only`, `check_rules`, `check_final_files`, `check_seed_size`) | sources, contract, freeze có sẵn | thư mục tạm | freeze (chỉ kiểm tra có) | `__cadgen__` | 39 s |
| render ảnh contract | sources, contract | thư mục tạm | — | `__cadgen__` | ~6 phút |
| `project --dry-run` | contract, sources | không | — | — | 2 s |
| `shared-helpers` freeze | `params.py`/`features/` | `shared-helpers-freeze.json` | — | — | 20 s |
| `preflight` (`verify_project --preflight-only`: gen, check_landmarks, kit_tree final, kit_sheets, kit_print, kit_manual) | sources, contract, tree/, print/ | `measure/…`, `part_*.step` | — | có | 3 958 s (landmarks 1 473, sheets 1 371, tree final 679) |
| `tree:<Component>` | sources, contract, tree/ | báo cáo tree | — | có (kernel child) | 13 759 s |
| `print-gates` | sources, contract, LOCK | `measure/print-gates/summary.json` | — | có | 3 307 s (gồm kit_sheets 1 371) |
| `interface:<id>` | sources, contract | báo cáo interface | **freeze** | có | Kyoto: không có |
| `power`/`motion` | sources, contract | báo cáo | — | có | Kyoto: không có |
| `final-verification` | sources, contract, docs | `design-verification.md`, `part_*.step` | **không** đọc summary print-gates (grep không thấy) | có | 5 942 s (landmarks 1 471, sheets 1 372, tree final 675) |
| `package-check` | | | **final report** | — | nhỏ |
| `check_print_gates` | summary, sources | — | **print-gates** | — | nhỏ |
| copy `approved/` + `part_measures` | `part_*.step` do batch build lại | `approved/` | **identities #1** (so `step_sha256`) | — | nhỏ |
| ghi APPROVAL (thay ảnh, identities #2) | render, approved, bìa finished | `APPROVAL.json` | **render + approved** | `__cadgen__` | 40 s |
| wish readiness | APPROVAL | — | **APPROVAL** | — | vài giây |

**Độc lập và tuần tự:**

- Các bước batch **không đọc output của nhau**. Mọi bước đọc sources, contract và công cụ. **[đo]** code
  - Ngoại lệ dữ liệu duy nhất là freeze → interface.
  - Thứ tự `LAYERS` (seed, project, shared-helpers, preflight, components, interfaces, power, motion, assembly, final…) **chỉ là fail-fast**, không có dữ liệu đi qua.
- **Phải tuần tự** (dữ liệu thật):
  - freeze → interface;
  - print-gates → `check_print_gates`;
  - final → package-check;
  - identities #1 + `part_*.step` → copy approved;
  - render + approved → APPROVAL → wish readiness.
- **Có thể song song [suy]:** preflight, các `tree:*`, print-gates và final, với giới hạn 2 tiến trình CAD. Chúng dùng chung `__cadgen__/` (gói gen, inspection-v2, round-brep) và **cùng ghi lại `part_*.step`**. Muốn chạy song song an toàn thì cần một trong hai cách:
  - mỗi bước có thư mục output riêng;
  - build `part_*.step` một lần trước, rồi các bước chỉ đọc.

  Ghi cache bằng rename nguyên tử thì có vẻ an toàn, nhưng chưa kiểm tra.
- **Trùng lặp ngay trong một seal [đo]** (REVIEW.md của Kyoto, khớp ledger):
  - `kit_sheets` × 3 (~22.8 phút mỗi lần);
  - `check_landmarks` × 2 (~24.6 phút);
  - `kit_tree --final` × 2 (~11.3 phút);
  - print gates × 2 (~26–31 phút);
  - kit_print + manual × 2 (~6.2 phút).

  Tổng khoảng **1.9 h mỗi seal** cho cùng đầu vào.

Lưu ý: builder a1a6a923 (worktree `aw-seal-fastfail`, 63ca76962) đang sửa thứ tự seal. Nhánh này:

- đưa tree xuống lớp cuối;
- build mỗi Component hai lần lạnh trong prechecks để so byte STEP;
- chép công cụ vào `$WORKSHOP_HOME/seal-tools/<sha256>`.

Hệ quả **[suy]**: đường dẫn snapshot vào argv, nên mọi thay đổi công cụ đổi mọi key. Như vậy an toàn nhưng thô. Báo cáo này không chồng lên phần đó.

---

## 4. Đề xuất

### Key

```
step_key = sha256(
  step.name, determinism_class,
  argv với gốc công cụ/worktree thay bằng placeholder (<TOOLS>, <PROJECT>),
  byte các input khai báo (sources closure, contract, tree/, print/, freeze khi cần),
  closure công cụ: byte mọi file repo mà bước thực sự nạp
      (module Python + công cụ subprocess như kit_kernel.py, ghi lại sau lần chạy PASS),
  vân tay môi trường: python version, OCP/build123d/OCCT version, uv.lock sha,
  env keys: WORKSHOP_FIT_TABLE, cài đặt thread (1 luồng), cờ kernel child
)
```

- **Phải có để không bao giờ dùng lại sai:**
  - closure công cụ *thực nạp*, không chỉ `argv[:2]` hay LOCK. `modules_of.py` cho thấy `kit_tree` nạp 44 file src của repo (cadgen booleans/color, cadfits, cadfilament, cadthreads, progresslib, workshop.wish/runtime/artifacts/contributors) và 2 334 file `.venv`. **[đo]** Vì vậy môi trường phải nằm trong key, gọn nhất là sha `uv.lock` cộng phiên bản Python/OCP;
  - module workshop mà make_round import, để bịt lỗ hổng ở mục 2;
  - giới hạn seed (#408/#409) và các hằng số đọc từ file.
- **Công cụ hoặc thư viện đổi:** chỉ bước nào *nạp* file đổi mới mất key. Ví dụ `kit_tree` không nạp `step_export`, `step_style_order`, `print_details` hay `kit_print`. **[đo]** Vậy #400 và #410 sẽ không làm chạy lại tree (~3.8 h mỗi lần). **[suy]** Bản snapshot toàn bộ công cụ của a1a6a923 an toàn nhưng làm mất phần lợi này.
- **Float vào ở đâu:**
  - Không vào key: key chỉ là byte đầu vào và byte công cụ.
  - Float chỉ nằm *bên trong* verdict của bước. Verdict tất định khi có đủ 1 luồng, serial Boolean, kernel child (#399), STEP chuẩn hoá (#400) và lượng tử 1 µm (#121).
  - Mỗi bước được dùng lại cần một `determinism_class` đã được chứng minh. Cách chứng minh: chạy hai lần khác tiến trình ra cùng byte, như thí nghiệm ở mục 1. Bước chưa chứng minh thì không dùng lại.
- **Chỉ dùng lại PASS.** Không bao giờ dùng lại UNVERIFIED hoặc FAIL. Phải ghi verdict cùng sha byte report và kiểm tra report còn nguyên, như `_reusable` đang làm cho print-gates.
- **Không key theo output** (byte STEP, identity, số đo). Đó chính là con đường gãy của ADR 0069/0073/0096.

### Ước tính giờ cho 7 seal Kyoto (r9–r15) [suy]

| Nguồn | Giờ |
|---|---|
| Bỏ trùng lặp trong một seal (~1.9 h × 7) | ~13 h |
| Dùng lại preflight → seal (preflight r8 → seal r8) | ~4.2 h |
| Dùng lại tree khi đổi chỉ là công cụ tree không nạp (r12 #400, r15 #410) | ~3.8 h × 2 |
| Dùng lại preflight r12 | ~1.1 h |
| Trừ phần chồng chéo (bỏ trùng và dùng lại cùng bước) | − vài giờ |
| **Tổng** | **~15–25 h** (REVIEW.md ước 20–30 h) |

Chạy song song 2 tiến trình sẽ giảm thêm wall-clock, nhưng không giảm CPU-giờ.

### Cần ADR (quyết định của chủ)

- **ADR 0098:** mở rộng dùng lại ra ngoài print-gates; định nghĩa key mới (closure thực nạp + môi trường + argv chuẩn hoá); cho phép dùng record preflight làm `previous` của seal.
- **ADR 0094:** chủ đã bác dùng lại print-gate xuyên phạm vi ("không đáng") ngày 2026-10-29. Dùng lại preflight → seal là xuyên phạm vi, nên cần chủ đổi ý rõ ràng.
- **ADR 0096 và ADR 0106:** chỉ cần ghi chú (approved = build vẫn giữ; ledger ghi `cache_hit`).
- Phối hợp với nhánh a1a6a923: snapshot công cụ theo sha là nền tốt cho key. Chỉ cần chuẩn hoá đường dẫn snapshot trong argv và thay "sha toàn bộ công cụ" bằng closure thực nạp của từng bước.
