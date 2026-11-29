"""Plots for the documentation, from the run files in eval/runs/. Output: eval/plots/*.png

Run from orchestrator/:  uv run python -m app.plot_eval <answers-run-name> [<answers-run-name> ...]
e.g.                     uv run python -m app.plot_eval gemma4-12b qwen3.5-9b  -> eval/plots/answers_*_gemma4-12b_qwen3.5-9b.png
"""
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # files only, no window
import matplotlib.pyplot as plt

EVAL = Path(__file__).resolve().parents[1] / "eval"
PLOTS = EVAL / "plots"
# categorical slots 1-3 of the dataviz reference palette (validated: CVD-safe on the light surface)
SERIES = ["#2a78d6", "#eb6834", "#1baf7a"]
INK, MUTED, GRID, SURFACE = "#0b0b0b", "#52514e", "#e6e5e0", "#fcfcfb"
METRICS = [("answer_ok", "Right answer"), ("correct", "Right answer\n+ exact routing"), ("routing", "Routing"), ("refusals", "Refusals"),
           ("facts", "Expected facts"), ("citations", "Citations")]


def load(name: str) -> dict:
    return json.load(open(next(EVAL.glob(f"runs/*_answers-{name}.json"))))


def pct(fraction: str) -> float:
    done, total = map(int, fraction.split("/"))
    return 100 * done / total


def style(ax, title: str, ylabel: str) -> None:
    ax.set_title(title, loc="left", color=INK, fontsize=12, pad=12)
    ax.set_ylabel(ylabel, color=MUTED)
    ax.set_facecolor(SURFACE)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(MUTED)
    ax.tick_params(colors=MUTED, length=0)


def bars(ax, groups, series, values, fmt):
    """Grouped bars: one group per label, one bar per series, value written on each bar (relief for light hues)."""
    width = 0.8 / len(series)
    for i, (name, vals) in enumerate(zip(series, values)):
        xs = [g + (i - (len(series) - 1) / 2) * width for g in range(len(groups))]
        rects = ax.bar(xs, vals, width * 0.92, color=SERIES[i], label=name, edgecolor=SURFACE, linewidth=1)
        ax.bar_label(rects, labels=[fmt(v) for v in vals], padding=3, fontsize=8, color=INK)
    ax.set_xticks(range(len(groups)), groups, color=INK)
    if len(series) > 1:
        ax.legend(frameon=False, loc="upper left", bbox_to_anchor=(0, -0.12), ncol=len(series), labelcolor=INK)


def main() -> None:
    names = sys.argv[1:]
    runs = [load(n) for n in names]
    labels = names  # run names, e.g. gemma4-12b, qwen3.5-9b
    out = "_".join(names)  # file name suffix
    PLOTS.mkdir(exist_ok=True)

    fig, ax = plt.subplots(figsize=(9, 4.4), facecolor=SURFACE)
    bars(ax, [m[1] for m in METRICS], labels, [[pct(r["metrics"][k]) for k, _ in METRICS] for r in runs], lambda v: f"{v:.0f}%")
    ax.set_ylim(0, 112)
    style(ax, f"End-to-end evaluation ({runs[0]['metrics']['questions']} questions, eval/answers.json)", "% of questions")
    fig.tight_layout()
    fig.savefig(PLOTS / f"answers_quality_{out}.png", dpi=160)

    fig, ax = plt.subplots(figsize=(6, 4), facecolor=SURFACE)
    keys = [("median_first_token_s", "First token (median)"), ("median_total_s", "Full answer (median)")]
    bars(ax, [k[1] for k in keys], labels, [[r["metrics"][k] for k, _ in keys] for r in runs], lambda v: f"{v:.1f} s")
    style(ax, "Latency per question", "seconds")
    fig.tight_layout()
    fig.savefig(PLOTS / f"answers_latency_{out}.png", dpi=160)
    print("saved", PLOTS / f"answers_quality_{out}.png", PLOTS / f"answers_latency_{out}.png")


if __name__ == "__main__":
    main()
