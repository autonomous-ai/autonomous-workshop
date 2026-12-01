# Vì sao kit tree (3,8 h) và print gates (~1 h) của Kyoto chậm — 2026-12-01

Điều tra profiling, **không sửa code**. Mọi phép đo đều chạy trên bản sao của Proof
(`/tmp/ktprof/proof`, chép từ
`/home/loginuserxx/harnesses/autonomous-workshop/toys-spec/mini-city-organizer/kyoto-kit/seal/proof`, gồm cả
`__cadgen__`). Reseal Kyoto đang chạy và worktree của nó không bị chạm vào.
Quy ước: **[đo]** là số đo được trong cuộc điều tra này hoặc lấy từ ledger/log seal. **[suy]** là suy luận hoặc
ước tính, chưa đo trực tiếp.

Kit Kyoto có 1 Component (`gion-canal`) với 168 Part in, 145 bước, 188 lượt lắp và 128 lần ép [đo, từ tree].

![Thời gian theo hạng mục](kit-tree-print-gates-speed-2026-12-01.png)

Biểu đồ: `/home/loginuserxx/harnesses/autonomous-workshop/docs/research/kit-tree-print-gates-speed-2026-12-01.png`.

## Tóm tắt

- **Kit tree** [đo]: seal r14 mất 13.758 s; bản sao có gắn đo đạc mất 14.679 s, verdict PASS như seal. 94% thời gian
  (13.703 s) nằm ở **101 bước có ép (press)**, 47 bước thường chỉ tốn 855 s. Toàn bộ chạy nối tiếp trong một luồng.
  Bốn khoản chiếm phần lớn:
  - 4.041 tiến trình con kernel, tổng 4.578 s. Riêng phần khởi động (`import OCP`) đã khoảng 0,73 s mỗi con,
    tức ~2.950 s;
  - `bounding_box` 3.856 s;
  - Boolean trong sweep 2.261 s;
  - `Solid.volume` 914 s.
- **Print gates** [đo]: 3.307 s, bằng đúng tổng tuần tự của các phần:
  - kit_sheets 1.373 s, trong đó 88% là `distance_to`;
  - 504 tiến trình gate (168 Part × 3 gate), 1.602 s;
  - posed 209 s, describe 68 s, phần còn lại 54 s.

  Seal chạy với `MAKE_ROUND_JOBS=1` và `KIT_SHEET_JOBS=1`, nên mọi job đều nối tiếp.
- **Pin 1 luồng của cadthreads không phải nguyên nhân chính** [suy]. Thời gian nằm ở số lượng lời gọi nối tiếp do
  Python điều phối và ở chi phí khởi động tiến trình, không nằm ở một phép OCCT lớn nào cần đa luồng.
- **Top 3 cách tăng tốc** (giữ nguyên verdict, chi tiết ở §5):
  1. Chạy các bước của tree song song trên nhiều tiến trình. Các bước độc lập với nhau, đã kiểm trên S62. Tiết kiệm
     khoảng **1,9 h với 2 tiến trình, 2,8 h với 4 tiến trình** mỗi seal [suy, dựa trên thời gian bước đã đo].
  2. Cache kết quả tree theo từng bước, dùng lại giữa các seal. Một reseal mà bước không đổi sẽ gần như không tốn
     gì: tiết kiệm **tới ~3,8 h mỗi reseal**, trừ các bước thực sự đổi [suy].
  3. Print gates:
     - chạy 3 gate trong một tiến trình mỗi Part: 1.725 → 354 s, đầu ra giống hệt từng byte [đo];
     - chạy các Sheet song song;
     - kit_sheets đang lặp 3 lần mỗi seal.

     Tổng tiết kiệm khoảng **0,6–0,9 h mỗi seal** [suy].

## 1. Kit tree làm những gì

Nguồn đọc:
`/home/loginuserxx/harnesses/autonomous-workshop/src/workshop/make/skills/make-round/scripts/kit_tree.py`,
`/home/loginuserxx/harnesses/autonomous-workshop/src/workshop/make/skills/make-round/scripts/kit_kernel.py` và
`/home/loginuserxx/harnesses/autonomous-workshop/src/workshop/make/skills/cad/scripts/check_motion`.

### Các check và cách chúng tăng theo kích thước bài toán

| Check | Làm gì | Tăng theo | Thời gian Kyoto |
|---|---|---|---|
| Dựng Component | build 1 lần, lấy B-rep mọi Part đặt | 1 lần/lần chạy | 5,3 s [đo] |
| Sweep lắp (`linear_motion_collision`) | Mỗi pose dời Part một đoạn ≤ 0,8 mm (`PRINT_LINES`=2 × 0,4 mm; số bước = ceil(hành trình/0,8), thường 85–86 với hành trình ~68 mm). Với mỗi vật cản: so bbox trước, chỉ khi bbox chạm mới làm Boolean Common + Fuse. Vật cản > 200 mặt được cắt gọn (`crop_to_sweep`). | số pose × số vật cản (bbox), Boolean chỉ cho cặp gần | 316 sweep, 5.153 s [đo] |
| ↳ lọc bbox | 931.535 lần gọi `overlap_volume`, chỉ 5.458 lần (0,6%) cần Boolean | | [đo] |
| ↳ Boolean | Fuse 9.148 lần, 1.671 s; Common 5.458 lần, 590 s | | [đo] |
| Ép (press, #392) — `pressed` | offset toàn khối của Part trong một tiến trình con kernel | mỗi input có ép | xem kernel |
| ↳ `pressed_local` | khi offset toàn khối bị từ chối: tìm cửa sổ ép bằng intersect theo từng pose, rồi mỗi cửa sổ cut + offset (erode làm dự phòng) trong kernel con | pose × vật cản gần, rồi số cửa sổ | 711 lần gọi, 6.557 s gộp [đo] |
| ↳ `shrunk_obstacles` | phía ngược lại: vật cản được crop + offset sắc (timeout 120 s), không được thì dùng `pressed_local` đảo chiều | vật cản gần | 128 lần, 4.104 s gộp [đo] |
| ↳ 2 sweep cho mỗi lần ép | sweep Part đã co và sweep vật cản đã co | | sweep `local` 100 lần, 3.089 s; `obstacles-local` 96 lần, 1.301 s [đo] |
| `nonparallel` | các cặp mặt không song song chạm nhau (`distance_to` + `_faces_each_other`) | mặt Part × mặt vật cản gần | 188 lần, 956 s [đo] |
| `_wall_order` (touching) | thứ tự tường, xét chéo giữa các bước, chạy cuối | số placement | 255 lần, 87 s [đo] |
| snaps, holds nghiêng | holds chỉ chạy với `--final` | | ≈0 s ở `--component` [đo] |

### Tiến trình con kernel (#395)

Mỗi phép offset, cut, crop hoặc erode chạy trong một `python -s -P -c <kit_kernel>` mới, với ASLR tắt và env cố
định, để kết quả chỉ phụ thuộc vào job.

| op | số lần | tổng | trung bình |
|---|---|---|---|
| offset | 1.974 | 2.553 s | 1,29 s |
| cut | 1.387 | 1.206 s | 0,87 s |
| erode | 450 | 533 s | 1,18 s |
| crop | 230 | 285 s | 1,24 s |
| **cộng** | **4.041** | **4.578 s** | min 0,733 s, trung vị 0,853 s |

Số liệu bảng là [đo]. Ghi chú thêm:

- Chi phí cố định của mỗi con khoảng 0,73 s: `python` trần tốn 0,014 s, còn một con offset một hộp trivial tốn
  0,71–0,80 s, trong đó `import OCP` khoảng 0,65 s [đo]. Như vậy **~2.950 s (20% tổng) chỉ là khởi động
  tiến trình** [suy, = 4.041 × 0,73].
- Chỉ 12 lời gọi kernel dài hơn 10 s, tổng 604 s [đo].

### Thời gian tập trung ở đâu

| | |
|---|---|
| Bước nặng nhất | S100-pagoda-tray 1.546 s, S123-teahouse-floor-10 1.438 s, S145-second-capped 1.041 s, S40-shrine-hall 860 s, S103-stone-lanterns-2 594 s [đo] |
| 5 bước đầu | 38% thời gian |
| 10 bước đầu | 51% |
| 20 bước đầu | 65% |
| 40 bước đầu | 81% [đo] |
| Bước > 60 s | 58 bước [đo] |
| Sweep lớn nhất | S100 `local` 386 s: 85 pose, 83 vật cản, 4.233 lần crop [đo] |

### Lời gọi build123d "nóng" (gắn bộ bọc perf_counter)

- `bounding_box`: 1.880.075 lần, 3.856 s [đo]. Phân theo nơi gọi:

  | Nơi gọi | Số lần | Thời gian |
  |---|---|---|
  | `pressed_local` | 535k | 1.969 s |
  | `check_motion:prepare` | 32k | 705 s |
  | `check_motion:sweep` | 20k | 669 s |
  | `shrunk_obstacles` | | 150 s |
  | `crop_to_sweep` | | 101 s |

- `Solid.volume`: 122k lần, 914 s, gần hết ở `check_motion:solid_volume`. `intersect`: 2.850 lần, 387 s.
  `is_valid`: 193 s. `distance_to`: 240k lần, 161 s [đo].
- **Đính chính**: trong profile, cột "repeats" từng cho thấy 94% số lần gọi `bounding_box` là trên cùng một hình.
  Đó là đếm sai, vì hash `TopoDS_Shape` bỏ qua Location nên các bản đã dời vị trí cũng bị tính là lặp. Bản thử cache
  đúng (khóa bằng `IsEqual` + Orientation) chỉ trúng [đo]:
  - 48.736/60.331 lần trên 6 bước đầu;
  - 5.617/30.448 lần trên S62.

  Thời gian chỉ giảm 527,9 → 517,7 s và 414,4 → 400,4 s (~2–3%), đầu ra giống hệt (`cmp`) [đo]. Phần lớn thời gian
  `bounding_box` là trên các hình đã dời đến pose mới, nên cache không giúp được.

### Dựng lại và tessellate lại

- Component được dựng **1 lần** cho cả lần chạy (5,3 s) [đo].
- Tree không tessellate: mọi phép đều chạy trên B-rep [đo, đọc code + profile].
- Các bước có nhiều bản sao (k=2) rất ít: S18, S101, S102. Bản thứ hai tốn gần như bằng bản đầu (S102: 64,0 / 64,8 s),
  tức là không dùng lại kết quả giữa các bản sao [đo].
- Kernel: 219 job chụp từ 7 bước có 218 job khác nhau, nên cache trong cùng lần chạy (theo brep digest) gần như đã
  đủ [đo].

## 2. Print gates làm những gì

Nguồn đọc:
`/home/loginuserxx/harnesses/autonomous-workshop/src/workshop/make/skills/make-round/scripts/make_round`
(`_print_gates_only`, `print_gate_jobs`, `round_jobs`), `check_thickness`, `check_overhang`, `check_mesh`,
`printlib.py`, `brepbundle.py`, `kit_sheets.py`.

| Phần | Đơn vị | Phương pháp | r14 [đo] |
|---|---|---|---|
| kit_sheets `check_project` | 13 Sheet, nối tiếp | dựng print_parts 1 lần, `describe` từng Sheet; 88% là `Shape.distance_to` (BRepExtrema), 921 lần, 1.239 s | 1.373 s |
| check_thickness | **mỗi Part** 1 tiến trình | voxel hóa lưới, ray-march (`march` 84 s) + `exact_exit` 19 s | 641 s |
| check_overhang | mỗi Part 1 tiến trình | lưới 0,4 mm, EDT (25 s) | 490 s |
| check_mesh | mỗi Part 1 tiến trình | kiểm lưới kín, khớp bàn in 256³ | 471 s |
| posed / describe / gen / interference | Component | | 209 / 68 / 38,5 / 15,5 s |

- **Mật độ tessellation** [đo, đọc code]: `printlib.printed_mesh` với deviation 0,02 mm và góc 0,2 rad; nếu lưới
  không kín thì thử lại mịn hơn (/4, rồi /2).
- **Lặp việc** [đo]:
  - Mỗi Part được đọc bundle B-rep **3 lần** và tessellate **3 lần**, mỗi gate một lần (504 lời gọi `mesh()`, tổng
    40 s khi chạy chung tiến trình).
  - 504 tiến trình có trung vị 2,6 s/job và tối thiểu 2,4 s: phần lớn là chi phí khởi động (import OCP/numpy, nạp
    module).
- Trong một seal, **kit_sheets chạy 3 lần** (~1.370 s mỗi lần), check_landmarks 2 lần (1.471 s) và kit_tree
  `--final` 2 lần (677 s) [đo, ledger].

## 3. Pin 1 luồng, tính độc lập, song song

- **Pin cadthreads** [suy]:
  - Tree: chưa tới 20% thời gian nằm trong các phép OCCT lớn có thể đa luồng (Boolean 15%). Phần còn lại là hàng
    triệu lời gọi nhỏ (bbox, volume, intersect) và tiến trình con. Bỏ pin thì tối đa chỉ rút được một phần của 15%,
    và Boolean chạy song song có thể đổi kết quả, nên không an toàn cho verdict.
  - Gates: numpy, nên pin cũng không đáng kể.
- **Độc lập**:
  - Tree: `_check` duyệt từng bước trên cùng tập `bodies` cố định. Không bước nào đọc kết quả của bước khác, trừ
    `_wall_order` chạy ở cuối trên các placement [đo, đọc code]. Kiểm chứng: chạy riêng S62 cho entry `conditions` và
    `presses` giống hệt từng byte với entry của S62 trong lần chạy đầy đủ [đo].
  - Kernel con là hàm thuần của job (#395).
  - Print gates độc lập theo Part, Sheets độc lập theo Sheet [đo, đọc code].
- **Đo song song** (đo có đánh dấu, tối đa 4 tiến trình, chạy ngắn) [đo]: replay 219 job kernel chụp được với 3
  worker giảm 271 → 92 s (2,95×), mọi đầu ra giống hệt từng byte.
- **Phân lịch LPT** theo thời gian bước đã đo [suy, tính từ số đo]. Trần là bước lớn nhất (1.546 s); muốn dưới mức
  đó phải song song thêm bên trong bước (các kernel con, các vật cản).

  | Số tiến trình | Thời gian tree |
  |---|---|
  | 2 | 7.279 s (2,0 h) |
  | 3 | 4.853 s |
  | 4 | 3.639 s (1,0 h) |
  | 8 | 1.820 s |
  | 16 | 1.546 s (trần) |

## 4. Các thử nghiệm đã làm

| Thử | Kết quả |
|---|---|
| Gates chạy chung tiến trình (nạp 3 module 1 lần, gọi `main()` cho từng Part) | 1.725 → 354 s (4,9×). Đủ 840 file đầu ra (stdout + report) giống hệt sau khi chuẩn hóa thư mục, mã thoát giống hệt [đo] |
| Kernel kiểu fork-zygote (nạp OCP 1 lần rồi fork) | **Không an toàn**: 55/112 offset đổi thành từ chối "Null TopoDS_Shape"; cut, crop và erode giống hệt. Lịch sử tiến trình ảnh hưởng tới offset, khớp với #395 [đo] |
| Kernel song song 3 worker (vẫn spawn mới) | 271 → 92 s, đầu ra giống hệt [đo] |
| Cache `bounding_box` chính xác | Đầu ra giống hệt, chỉ nhanh hơn 2–3% [đo] |
| D3: nạp khung vào BRepExtrema 1 lần (LoadS2) | Kết quả giống hệt từng bit nhưng không nhanh hơn (372 → 368 s) [đo] |
| D3: chỉ đo khoảng cách tới các mặt khung có hộp bao có thể chứa cực tiểu | 36/36 khoảng cách bằng hệt (`==`), 385 → 253 s (1,5×), trung bình 7/2.303 mặt [đo] |

Sheet D3 chiếm 531 s trong 1.408 s của kit_sheets: khung 2.303 mặt, 36 bản, 75 gate [đo].

## 5. Xếp hạng cách tăng tốc (giờ tiết kiệm trên Kyoto)

Ràng buộc chung: verdict phải giống hệt. Chứng minh bằng cách so JSON kết quả từng byte với lần chạy nối tiếp.

| # | Cách | Tiết kiệm/seal | Bằng chứng verdict giữ nguyên |
|---|---|---|---|
| 1 | **Tree: chia các bước cho N tiến trình** (mỗi tiến trình dựng Component 1 lần, 5 s), gộp report theo thứ tự bước, `_wall_order` chạy cuối trên placement gộp | N=2: ~1,9 h; N=4: ~2,8 h [suy] | Bước độc lập (đọc code). S62 chạy riêng ra entry giống hệt [đo]. Cần chạy đủ để so trước khi merge |
| 2 | **Cache tree theo bước giữa các seal**, khóa bằng hash của (nguồn kit_tree, check_motion, kit_kernel + toolchain, brep digest các body liên quan, mục plan, nozzle) | tới ~3,8 h mỗi reseal khi phần lớn bước không đổi [suy] | Kết quả bước là hàm thuần của input (#395 làm kernel tất định). Cần một lần reseal so cache với chạy lại |
| 3 | **Print gates**: (a) 3 gate chung một tiến trình; (b) Sheets/gates song song (`KIT_SHEET_JOBS`/`MAKE_ROUND_JOBS` > 1); (c) không chạy lại kit_sheets 3 lần trên cùng bytes | (a) ~21 phút [đo 1.725 → 354 s]; (b) sheets 23 → ~9 phút (trần D3) mỗi lần [suy]; (c) tới ~46 phút [suy, 2 × 1.370 s] | (a) 840 file giống hệt [đo]; (b) Sheet/Part độc lập; (c) cùng input, cùng code |
| 4 | Kernel con song song trong một bước (cửa sổ ép, vật cản) | giảm thêm trần của #1, như S100 1.546 s [suy] | replay 219 job, 3 worker giống hệt [đo] |
| 5 | D3: lọc mặt khung theo hộp bao | ~2 phút mỗi lần chạy kit_sheets [đo 385 → 253 s] | 36/36 bằng hệt [đo]. Cần kiểm thêm với các Sheet khác |
| — | Không nên làm | | Fork-zygote cho kernel (đổi verdict) [đo]. Cache bbox (lợi 2–3%) [đo]. Bỏ pin luồng (lợi nhỏ, rủi ro) [suy] |

## 6. Dữ liệu và công cụ (trong /tmp, không vào repo)

- Bản sao Proof: `/tmp/ktprof/proof`. Identity của bundle, khớp r14: `/tmp/ktprof/identities.json`.
- Profile tree đầy đủ:
  - `/tmp/ktprof/full/events.jsonl`
  - `/tmp/ktprof/full/ktime.json`
  - `/tmp/ktprof/full/profile.pstats`
  - `/tmp/ktprof/full/analysis.json`
  - `/tmp/ktprof/full/stdout.txt`
- Script:
  - `/tmp/ktprof/tools/drive_tree.py`
  - `/tmp/ktprof/tools/analyse_tree.py`
  - `/tmp/ktprof/tools/drive_cache.py`
  - `/tmp/ktprof/tools/gates_ab.py`
  - `/tmp/ktprof/tools/drive_sheets.py`
  - `/tmp/ktprof/tools/sheet_d3.py`
  - `/tmp/ktprof/tools/sheet_prune.py`
  - `/tmp/ktprof/tools/capture_jobs.py`
  - `/tmp/ktprof/tools/replay_jobs.py`
  - `/tmp/ktprof/tools/replay_parallel.py`
  - `/tmp/ktprof/tools/chart.py`
- Kết quả thử:
  - cache bbox: `/tmp/ktprof/c_plain`, `/tmp/ktprof/c_memo`, `/tmp/ktprof/s62_plain`, `/tmp/ktprof/s62_memo`
  - D3: `/tmp/ktprof/sheet_prune_D3.txt`
- Sai số: profile có gắn đo đạc chậm hơn seal khoảng 7% (14.679 so với 13.758 s), và máy đang chạy reseal Kyoto
  cùng lúc. S62 lần lượt mất 326 s (trong lần chạy đầy đủ) và 414 s (chạy riêng, song song với một tiến trình khác)
  [đo].
