"""Results chart for the README: base vs base 3-shot vs adapted, per task and overall.

Reads results/<p>_results.json (written by src/eval/score.py) and writes assets/<p>_results.png. Same validated
palette as the dataset-analysis charts (src/analyze_dataset.py). Run:  python scripts/plot_results.py --project agro
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.analyze_dataset import GRID, SERIES, SURFACE, TEXT, TEXT_2  # noqa: E402
from src.eval.score import PRIMARY, headline  # noqa: E402

MODELS = (("base", "Base model"), ("base3shot", "Base + 3 examples"), ("adapted", "NEMA-Agro (adapted)"))
TASK_NAMES = {"agro_listing_extract": "Marketplace offer → JSON", "agro_unit_price": "Unit price",
              "agro_coop_ledger": "Cooperative ledger", "agro_trace_record": "Traceability record",
              "agro_symptom_triage": "Pest & disease triage", "agro_input_safety": "Pesticide safety"}


def scores(res: dict) -> list[tuple[str, list[float]]]:
    rows = []
    for task, (metric, _) in PRIMARY.items():
        if task in res.get("adapted", {}):
            rows.append((TASK_NAMES.get(task, task), [res[m][task]["all"].get(metric, 0.0) for m, _ in MODELS]))
    rows.append(("Overall", [headline(res, m) for m, _ in MODELS]))
    return rows


def plot(rows, out: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(10, 6.2), dpi=160)
    fig.patch.set_facecolor(SURFACE)
    ax.set_facecolor(SURFACE)
    h = 0.26
    for k, (_, label) in enumerate(MODELS):
        ys = [i + (k - 1) * h for i in range(len(rows))]
        xs = [v[k] * 100 for _, v in rows]
        ax.barh(ys, xs, height=h - 0.04, color=SERIES[k], label=label, edgecolor=SURFACE, linewidth=1)
        for y, x in zip(ys, xs):
            if k == 2:  # direct labels on the adapted series only
                ax.text(x + 1, y, f"{x:.0f}%", va="center", fontsize=9, color=TEXT, fontweight="bold")
            elif x == 0:  # an empty bar would read as missing data
                ax.text(1, y, "0%", va="center", fontsize=8, color=TEXT_2)
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels([n for n, _ in rows], fontsize=10, color=TEXT)
    ax.get_yticklabels()[-1].set_fontweight("bold")
    ax.invert_yaxis()
    ax.set_xlim(0, 108)
    ax.set_xticks(range(0, 101, 20))
    ax.set_xticklabels([f"{t}%" for t in range(0, 101, 20)], fontsize=9, color=TEXT_2)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(length=0)
    ax.axhline(len(rows) - 1.5, color=GRID, linewidth=1)
    ax.set_title("Held-out benchmark (CamAgriBench v1): score per task", loc="left", fontsize=13, color=TEXT, pad=26)
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=3, frameon=False, fontsize=9, labelcolor=TEXT)
    fig.tight_layout()
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, facecolor=SURFACE)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default="agro")
    a = ap.parse_args()
    res = json.loads((ROOT / "results" / f"{a.project}_results.json").read_text(encoding="utf-8"))
    out = ROOT / "assets" / f"{a.project}_results.png"
    plot(scores(res), out)
    print(f"wrote {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
