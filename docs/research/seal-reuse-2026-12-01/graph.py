"""Seal step dependency graph (design_plan + seal_proof's own work), for docs/research/seal-reuse-2026-12-01.md."""
import sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

OUT = sys.argv[1]
INK, MUTED = "#1f2328", "#57606a"
FILL = {"input": "#eef1f4", "seal": "#dbe9f6", "batch": "#e3f1e0", "after": "#f6e8d8", "cache": "#f3e3f3"}
EDGE = {"input": "#8c959f", "seal": "#3b6ea5", "batch": "#3f7d3a", "after": "#a5662a", "cache": "#8a4d8a"}

fig, ax = plt.subplots(figsize=(17, 10.5), dpi=130)
ax.set_xlim(0, 17.4)
ax.set_ylim(0, 10.8)
ax.axis("off")

nodes = {}


def box(key, x, y, text, kind, w=2.55, h=0.78, sub=None):
    patch = FancyBboxPatch((x - w / 2, y - h / 2), w, h, boxstyle="round,pad=0.02,rounding_size=0.08",
                           fc=FILL[kind], ec=EDGE[kind], lw=1.4)
    ax.add_patch(patch)
    ax.text(x, y + (0.12 if sub else 0), text, ha="center", va="center", fontsize=9.2, color=INK, weight="bold")
    if sub:
        ax.text(x, y - 0.2, sub, ha="center", va="center", fontsize=7.6, color=MUTED)
    nodes[key] = (x, y, w, h)


def arrow(a, b, style="solid", color=INK, label=None, rad=0.0):
    xa, ya, wa, ha = nodes[a]
    xb, yb, wb, hb = nodes[b]
    start = (xa + wa / 2, ya) if xb > xa + 0.5 else ((xa, ya - ha / 2) if yb < ya else (xa, ya + ha / 2))
    end = (xb - wb / 2, yb) if xb > xa + 0.5 else ((xb, yb + hb / 2) if yb < ya else (xb, yb - hb / 2))
    ax.add_patch(FancyArrowPatch(start, end, arrowstyle="-|>", mutation_scale=11, lw=1.3, color=color,
                                 linestyle=style, connectionstyle="arc3,rad=%g" % rad))
    if label:
        ax.text((start[0] + end[0]) / 2, (start[1] + end[1]) / 2 + 0.12, label, fontsize=7.2, color=color,
                ha="center")


ax.text(0.2, 10.55, "Seal: các bước và phụ thuộc dữ liệu thật (Kyoto r14, giờ đo từ timing ledger)", fontsize=13,
        weight="bold", color=INK)
ax.text(0.2, 10.25, "Mũi tên liền = bước sau đọc file bước trước ghi.  Mũi tên chấm = chỉ là thứ tự fail-fast "
        "(LAYERS), không có dữ liệu đi qua.", fontsize=9, color=MUTED)

# inputs
box("src", 1.5, 9.0, "Proof sources", "input", sub="@sources: part_*.py, kit/*.py, data")
box("con", 1.5, 7.9, "CONTRACT.md + tree/ + print/", "input", w=2.8)
box("tools", 1.5, 6.8, "Công cụ", "input", sub="skills + src/workshop + .venv")
box("fz0", 1.5, 5.7, "freeze có sẵn", "input", sub="shared-helpers-freeze.json")
box("cov", 1.5, 4.6, "bìa finished (kit có print)", "input", w=2.8, sub="đọc khi ghi APPROVAL")

# seal's own work before the batch
box("pre", 4.75, 9.0, "prechecks + identities #1", "seal", w=2.9, sub="build mọi Component, 39 s")
box("ren", 4.75, 7.9, "render ảnh contract", "seal", w=2.9, sub="~6 phút, vào thư mục tạm")

# batch (independent column)
X = 8.6
box("proj", X, 8.45, "project --dry-run", "batch", w=3.2, sub="2 s")
box("fz", X, 7.5, "shared-helpers freeze", "batch", w=3.2, sub="20 s, ghi freeze")
box("pf", X, 6.55, "preflight", "batch", w=3.2, sub="verify --preflight-only, 3 958 s")
box("tree", X, 5.6, "tree:<Component>", "batch", w=3.2, sub="13 759 s (gion-canal)")
box("pg", X, 4.65, "print-gates", "batch", w=3.2, sub="3 307 s, ghi summary.json")
box("if", X, 3.7, "interface:<id>", "batch", w=3.2, sub="đọc freeze (Kyoto: không có)")
box("pw", X, 2.75, "power / motion", "batch", w=3.2, sub="bought-model, check_*  (Kyoto: không)")
box("fv", X, 1.8, "final-verification", "batch", w=3.2, sub="5 942 s, KHÔNG đọc summary")
box("pk", 12.4, 1.8, "package-check", "batch", w=2.9, sub="đọc design-verification.md")

# after the batch
box("cpg", 12.4, 4.65, "check_print_gates", "after", w=2.9, sub="đọc summary + sources")
box("app", 12.4, 6.9, "copy approved/ + part_measures", "after", w=3.2, sub="so step_sha256 (#200)")
box("id2", 15.9, 6.9, "ghi APPROVAL", "after", w=2.5, sub="thay ảnh + identities #2")
box("wr", 15.9, 4.65, "wish readiness", "after", w=2.5, sub="vài giây")

# shared cache band
ax.add_patch(FancyBboxPatch((5.6, 0.35), 6.0, 0.75, boxstyle="round,pad=0.02,rounding_size=0.08",
                            fc=FILL["cache"], ec=EDGE["cache"], lw=1.2, linestyle="--"))
ax.text(X, 0.83, "cache CAD chung: __cadgen__/ (gói gen, inspection-v2, round-brep)", fontsize=8,
        ha="center", color=EDGE["cache"], weight="bold")
ax.text(X, 0.55, "preflight, tree, print-gates, final cùng đọc/ghi; part_*.step bị ghi lại nhiều lần",
        fontsize=7.4, ha="center", color=EDGE["cache"])


def path(points, color=INK, style="solid"):
    xs, ys = zip(*points)
    ax.plot(xs[:-1], ys[:-1], color=color, lw=1.3, linestyle=style)
    ax.add_patch(FancyArrowPatch(points[-2], points[-1], arrowstyle="-|>", mutation_scale=11, lw=1.3,
                                 color=color, linestyle=style))


# real data edges
for a, b in [("src", "pre"), ("con", "pre"), ("src", "ren"), ("con", "ren"), ("app", "id2"), ("pg", "cpg"),
             ("fv", "pk"), ("cpg", "app")]:
    arrow(a, b, color=INK)
path([(15.9, 6.9 - 0.39), (15.9, 4.65 + 0.39)])
path([(1.5 + 1.4, 5.7), (3.0, 5.7), (3.0, 8.75), (4.75 - 1.45, 8.75)])
# over the batch column: prechecks -> approved, renders -> APPROVAL
path([(6.2, 9.0), (6.5, 9.0), (6.5, 9.55), (12.4, 9.55), (12.4, 6.9 + 0.39)])
path([(6.2, 7.9), (6.35, 7.9), (6.35, 9.75), (15.6, 9.75), (15.6, 6.9 + 0.39)])
path([(1.5 + 1.4, 4.6), (3.3, 4.6), (3.3, 9.95), (16.3, 9.95), (16.3, 6.9 + 0.39)], color=MUTED,
     style=(0, (2, 2)))
# freeze -> interface, on the right of the column
path([(X + 1.6, 7.5), (10.6, 7.5), (10.6, 3.7), (X + 1.6, 3.7)], color=EDGE["batch"])
ax.text(10.7, 5.2, "freeze", fontsize=7.6, color=EDGE["batch"], rotation=90, va="center")
ax.text(4.75, 6.6, "mọi bước batch đọc\nsources + contract + công cụ\n(không đọc output của nhau)",
        fontsize=8, color=MUTED, ha="center")

# order-only (fail-fast) chain
order = ["proj", "fz", "pf", "tree", "pg", "if", "pw", "fv"]
for a, b in zip(order, order[1:]):
    xa, ya, wa, ha = nodes[a]
    xb, yb, wb, hb = nodes[b]
    ax.add_patch(FancyArrowPatch((xa - wa / 2 - 0.1, ya - 0.2), (xb - wb / 2 - 0.1, yb + 0.2),
                                 arrowstyle="-|>", mutation_scale=8, lw=1.0, color=MUTED, linestyle=(0, (2, 2)),
                                 connectionstyle="arc3,rad=0.4"))

# legend
ly = 3.2
for i, (kind, label) in enumerate([("input", "đầu vào"), ("seal", "seal_proof trước batch"),
                                    ("batch", "bước design_plan (độc lập với nhau)"),
                                    ("after", "seal_proof sau batch")]):
    ax.add_patch(FancyBboxPatch((13.9, ly - i * 0.38), 0.32, 0.24, boxstyle="round,pad=0.01",
                                fc=FILL[kind], ec=EDGE[kind]))
    ax.text(14.35, ly - i * 0.38 + 0.12, label, fontsize=8.2, va="center", color=INK)

fig.savefig(OUT, bbox_inches="tight", facecolor="white")
print(OUT)
