"""Benchmark-Diagramme für BENCHMARKS.md (hell + dunkel).

Aufruf: python3 charts.py vega-monitor-2026-11-30.log <ausgabeordner>
Braucht matplotlib. Die Zeitfenster der Läufe stehen in RUNS."""
import os
import sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

LOG = sys.argv[1]
OUT = sys.argv[2]

THEMES = {
    "light": dict(surface="#ffffff", ink="#191919", ink2="#666666", grid="#e7e7e7", axis="#c2c2c2",
                  series=["#257de0", "#f47230", "#00b894"]),
    "dark": dict(surface="#191919", ink="#efefef", ink2="#9c9c9c", grid="#303030", axis="#474747",
                 series=["#338ced", "#e76624", "#00a888"]),
}
RUNS = [  # Name, Start, Ende, Absturz (s ab Lastbeginn laut Kernel-Log) oder None
    ("Ohne Limit (220 W)", "12:07:58", "12:08:30", 18),
    ("Ohne Limit + egpu-alive", "12:35:05", "12:36:09", 51),
    ("VegaPPT 135 W", "13:03:31", "13:14:59", None),
]


def secs(t):
    h, m, s = t.split(".")[0].split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)


rows = []
for line in open(LOG):
    if line.startswith("#"):
        continue
    p = line.split()
    try:
        rows.append((secs(p[0]), [None if x == "-" else int(x) for x in p[1:]]))
    except (ValueError, IndexError):
        pass


def run_series(start, end):
    a, b = secs(start), secs(end)
    load = [(t, v) for t, v in rows if a <= t <= b and v[2] and v[2] > 300]
    t0 = load[0][0]
    return [(t - t0, v) for t, v in load]


def style(ax, th):
    ax.set_facecolor(th["surface"])
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(th["axis"])
    ax.tick_params(colors=th["ink2"], labelsize=9, length=0, pad=6)
    ax.grid(axis="y", color=th["grid"], linewidth=0.8)
    ax.set_axisbelow(True)


plt.rcParams["font.family"] = ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"]

for mode, th in THEMES.items():
    # 1) GPU-Takt ab Lastbeginn
    fig, ax = plt.subplots(figsize=(8, 4.2), dpi=200, facecolor=th["surface"])
    style(ax, th)
    xmax = 90
    for (name, s, e, crashed), color in zip(RUNS, th["series"]):
        data = [(t, v[2]) for t, v in run_series(s, e) if t <= xmax]
        xs, ys = zip(*data)
        ax.plot(xs, ys, color=color, linewidth=2, label=name, solid_capstyle="round")
        if crashed:
            ax.plot(xs[-1], ys[-1], marker="X", markersize=11, color=color,
                    markeredgecolor=th["surface"], markeredgewidth=1.5, zorder=5)
            ax.annotate(f"Absturz nach {crashed} s", (xs[-1], ys[-1]), xytext=(6, 12),
                        textcoords="offset points", color=th["ink"], fontsize=9)
        else:
            ax.annotate("läuft weiter – 11,4 Min. ohne Ausfall →", (xs[-1], ys[-1]), xytext=(-4, -16),
                        textcoords="offset points", ha="right", color=th["ink"], fontsize=9)
    ax.set_xlim(0, xmax)
    ax.set_ylim(0, 1700)
    ax.set_xlabel("Sekunden ab Lastbeginn", color=th["ink2"], fontsize=9)
    ax.set_ylabel("GPU-Takt (MHz)", color=th["ink2"], fontsize=9)
    ax.set_title("GPU-Takt unter LLM-Volllast (llama-bench pp2048)", loc="left",
                 color=th["ink"], fontsize=12, fontweight="bold", pad=24)
    leg = ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=3, frameon=False,
                    fontsize=9, labelcolor=th["ink2"], handlelength=1.6, borderaxespad=0.2)
    fig.tight_layout()
    fig.savefig(os.path.join(OUT, f"takt-{mode}.png"), facecolor=th["surface"])
    plt.close(fig)

    # 2) Echte Leistung mit VegaPPT (SMU) über den ganzen Lauf
    fig, ax = plt.subplots(figsize=(8, 3.6), dpi=200, facecolor=th["surface"])
    style(ax, th)
    data = [(t / 60, v[6]) for t, v in run_series(*RUNS[2][1:3]) if len(v) > 6 and v[6] is not None]
    while data and data[-1][1] < 50:      # Benchmark-Ende abschneiden
        data.pop()
    xs, ys = zip(*data)
    split = 10 * 2048 / 46.0 / 60         # 10 × pp2048 bei 46 Token/s ≈ 7,4 Min.
    ax.axvline(split, color=th["axis"], linewidth=1, linestyle=(0, (2, 3)))
    ax.annotate("Prompt-Verarbeitung (pp2048)", (split, 20), xytext=(-6, 0), textcoords="offset points",
                ha="right", color=th["ink2"], fontsize=9)
    ax.annotate("Generierung (tg512)", (split, 20), xytext=(6, 0), textcoords="offset points",
                ha="left", color=th["ink2"], fontsize=9)
    ax.plot(xs, ys, color=th["series"][0], linewidth=1.2)
    ax.axhline(135, color=th["ink2"], linewidth=1, linestyle=(0, (4, 3)))
    ax.annotate("Limit 135 W", (xs[-1], 135), xytext=(0, 6), textcoords="offset points",
                ha="right", color=th["ink"], fontsize=9)
    ax.set_xlim(0, xs[-1])
    ax.set_ylim(0, 170)
    ax.set_xlabel("Minuten ab Lastbeginn", color=th["ink2"], fontsize=9)
    ax.set_ylabel("Leistung (W, SMU)", color=th["ink2"], fontsize=9)
    ax.set_title("Echte Leistung mit VegaPPT – Ø 133 W, max. 140 W", loc="left",
                 color=th["ink"], fontsize=12, fontweight="bold", pad=10)
    fig.tight_layout()
    fig.savefig(os.path.join(OUT, f"leistung-{mode}.png"), facecolor=th["surface"])
    plt.close(fig)
print("ok")
