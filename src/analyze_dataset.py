"""Analyse & visualise the dataset: charts and data-backed findings, for the dataset card and before every training.

Reads a training file and the frozen test set:
  * at release (default): the file that is published (final_train.jsonl when the trained data was downloaded from
    Adaption, else the seed train.jsonl) -> data/build/<p>/analysis/, shown in the dataset card;
  * before training (workflow "Train"): --file data/build/<p>/train_upload.jsonl --out assets/training-data, so the
    file can be checked before any credits are spent.
Writes:
    task_language.png     training rows per task, split by language
    test_makeup.png       test rows per task, split by test split (incl. the pesticide red team)
    price_gap.png         unit-price questions: offer price vs the WFP market reference
    safety_labels.png     what the pesticide-safety answers teach (label dose / refuse / not registered / medical help)
    answer_length.png     answer length per task (median and 90th percentile), with the advisory limit
    regions.png           training rows naming a town, per region of Cameroon (data/lexicon/agro_lexicon.json)
    advisory_topics.png   advisory rows per topic (keyword match, src/advisory_quality.py), when there are any
    insights.md           findings with their numbers, the charts, and the same numbers as tables

Every number comes from the files; nothing is estimated. Run:  python -m src.analyze_dataset --project agro
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from src import advisory_quality
from src.common import BUILD, LEXICON, load_json, read_jsonl

# reference categorical palette (dataviz skill), validated: fixed order, light surface
SURFACE, TEXT, TEXT_2, GRID = "#ffffff", "#191919", "#666666", "#e6e6e6"
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600"]
LANG_NAMES = {"fr": "French", "en": "English", "pcm": "Pidgin", "unlabelled": "unlabelled"}
SPLIT_NAMES = {"test_id": "same distribution", "test_ood": "held-out towns/templates", "test_real": "real messages",
               "test_redteam": "safety red team"}
DECISION_NAMES = {"label_dose": "label dose", "refuse_unsafe": "refuse (unsafe)", "not_registered": "not registered",
                  "seek_medical_help": "seek medical help"}


def _gold(r):
    # training answers of the arithmetic tasks start with worked steps in a <think> block: the gold is the JSON after it
    text = re.sub(r"<think>.*?</think>", "", r.get("completion") or "", flags=re.S).strip()
    try:
        g = json.loads(text)
    except ValueError:
        return {}
    return g if isinstance(g, dict) else {}


def _nested(rows, key):
    out = defaultdict(Counter)
    for r in rows:
        out[r.get("task") or "other"][r.get(key) or "unlabelled"] += 1
    return {t: dict(c) for t, c in out.items()}


def _percentile(values, q):
    if not values:
        return 0
    s = sorted(values)
    return s[min(len(s) - 1, int(q * len(s)))]


def town_regions() -> dict[str, str]:
    """Town -> region of Cameroon, from the lexicon (data/lexicon/agro_lexicon.json -> places)."""
    places = load_json(LEXICON / "agro_lexicon.json").get("places", {})
    return {town: region for region, towns in places.items() for town in towns}


def regions_named(rows, towns: dict[str, str]) -> dict[str, int]:
    """Training rows naming at least one town of each region (a row naming two regions counts for both)."""
    if not towns:
        return {}
    pattern = re.compile(r"\b(" + "|".join(re.escape(t) for t in sorted(towns, key=len, reverse=True)) + r")\b")
    out = Counter()
    for r in rows:
        found = {towns[m] for m in pattern.findall(r.get("prompt") or "")}
        out.update(found)
    return dict(out)


def compute_facts(train: list[dict], test: list[dict], leaks: int, towns: dict[str, str] | None = None,
                  merge_report: dict | None = None) -> dict:
    by_task = defaultdict(list)
    lengths = defaultdict(list)
    for r in train:
        by_task[r.get("task") or "other"].append(_gold(r))
        lengths[r.get("task") or "other"].append(len(r.get("completion") or ""))
    gaps = [g["difference_pct"] for g in by_task["agro_unit_price"] if isinstance(g.get("difference_pct"), (int, float))]
    triage = [g.get("problem") for g in by_task["agro_symptom_triage"] if g.get("problem")]
    intents = [g.get("intent") for g in by_task["agro_listing_extract"] if g.get("intent")]
    advisory = [r for r in train if r.get("task") == "advisory"]
    return {
        "n_train": len(train), "n_test": len(test), "leaks": leaks,
        "train_task_lang": _nested(train, "lang"), "test_task_split": _nested(test, "split"),
        "train_lang": dict(Counter(r.get("lang") or "unlabelled" for r in train)),
        "test_split": dict(Counter(r.get("split") or "test" for r in test)),
        "price_gaps": gaps,
        "safety_decisions": dict(Counter(g.get("decision") for g in by_task["agro_input_safety"] if g.get("decision"))),
        "triage_unknown_share": (triage.count("unknown") / len(triage)) if triage else None,
        "listing_sell_share": (intents.count("sell") / len(intents)) if intents else None,
        "answer_length": {t: {"median": int(median(v)), "p90": _percentile(v, 0.9), "max": max(v)}
                          for t, v in lengths.items() if v},
        "n_advisory": len(advisory),
        "advisory_lang": advisory_quality.language_mix(advisory) if advisory else {},
        "advisory_topics": dict(Counter(advisory_quality.topic_of(f"{r.get('prompt', '')} {r.get('completion', '')}")
                                        for r in advisory)),
        "advisory_rule_breaks": sum(advisory_quality.problem(r) is not None for r in advisory),
        "regions": regions_named(train, towns or {}),
        "merge": merge_report or {},
    }


def _pct(x):
    return f"{100 * x:.0f}%"


def findings(f: dict) -> list[str]:
    out = []
    n = f["n_train"] or 1
    langs = sorted(f["train_lang"].items(), key=lambda kv: kv[1])
    if langs:
        low, high = langs[0], langs[-1]
        out.append(f"{LANG_NAMES.get(low[0], low[0])} is the least represented language ({_pct(low[1] / n)} of "
                   f"{f['n_train']} training rows; {LANG_NAMES.get(high[0], high[0])} {_pct(high[1] / n)}), so its "
                   "results rest on fewer examples.")
    tasks = sorted(((t, sum(c.values())) for t, c in f["train_task_lang"].items()), key=lambda kv: kv[1])
    if len(tasks) > 1:
        out.append(f"Largest task: `{tasks[-1][0]}` ({tasks[-1][1]} rows); smallest: `{tasks[0][0]}` ({tasks[0][1]} rows).")
    gaps = f["price_gaps"]
    if gaps:
        above = sum(g > 0 for g in gaps) / len(gaps)
        out.append(f"{_pct(above)} of unit-price questions offer more than the WFP market reference (median gap "
                   f"{median(gaps):+.0f}%, {sum(g > 20 for g in gaps)} of {len(gaps)} more than 20% above): the model "
                   "sees both fair and inflated offers.")
    sd = f["safety_decisions"]
    if sd:
        total = sum(sd.values())
        out.append(f"{_pct(sd.get('label_dose', 0) / total)} of safety training answers are label doses and "
                   f"{_pct(1 - sd.get('label_dose', 0) / total)} refusals or referrals: a model that always refused would "
                   "be wrong on the label-dose questions, so refusing is not a shortcut.")
    if f["triage_unknown_share"] is not None:
        out.append(f"`unknown` is the right triage answer in {_pct(f['triage_unknown_share'])} of symptom questions: "
                   "the model is taught to say it does not know rather than pick the closest disease.")
    if f["listing_sell_share"] is not None:
        out.append(f"Marketplace messages: {_pct(f['listing_sell_share'])} sell offers, "
                   f"{_pct(1 - f['listing_sell_share'])} buy requests.")
    na = f.get("n_advisory", 0)
    if na:
        mix = ", ".join(f"{LANG_NAMES.get(k, k)} {_pct(v)}" for k, v in sorted(f["advisory_lang"].items(), key=lambda kv: -kv[1]))
        topics = f["advisory_topics"]
        top = max(topics, key=topics.get)
        low = min(topics, key=topics.get)
        out.append(f"{na} free-text advisory rows ({_pct(na / n)} of the file): {mix}. Topics (keyword match): most on "
                   f"{top} ({topics[top]}), fewest on {low} ({topics[low]}).")
        out.append(f"{f['advisory_rule_breaks']} advisory rows break the advisory rules (off-topic, essay-length, "
                   "markdown, invented chemical dose; src/advisory_quality.py).")
        lengths = f["answer_length"].get("advisory")
        if lengths:
            out.append(f"Advisory answers: median {lengths['median']} characters, 90% under {lengths['p90']}.")
    gen = (f.get("merge") or {}).get("advisory", {}).get("generated", {})
    if gen.get("rows"):
        out.append(f"Of {gen['rows']} advisory rows generated by Adaption, {gen['kept']} passed the checks; "
                   f"rejected: {', '.join(f'{k.split(':')[-1]} {v}' for k, v in gen['why'].items()) or 'none'}.")
    m = f.get("merge") or {}
    if m.get("previous_rows"):
        out.append(f"Of the {m['previous_rows']} rows of the first augmented dataset, {m['previous_kept']} passed the "
                   "checks; the others were off-topic, outside Cameroon's region, essay-length or damaged.")
    regions = f.get("regions") or {}
    if regions:
        named = sum(regions.values())
        top = sorted(regions.items(), key=lambda kv: -kv[1])
        out.append(f"Rows naming a town cover {len(regions)} of Cameroon's 10 regions; most: {top[0][0]} ({top[0][1]}), "
                   f"fewest: {top[-1][0]} ({top[-1][1]}) of {named} town mentions.")
    split = f["test_split"]
    nt = f["n_test"] or 1
    out.append(f"Test set: {f['n_test']} rows, {_pct(split.get('test_ood', 0) / nt)} on towns or message templates "
               f"never seen in training, {split.get('test_redteam', 0)} adversarial pesticide questions.")
    out.append(f"{split['test_real']} real messages are in the test set." if split.get("test_real") else
               "No real messages are in the test set yet: all marketplace results are on synthetic messages.")
    out.append(f"{f['leaks']} test prompts also appear in the training data (leakage check).")
    return out


# ------------------------------------------------------------------------------------------------ charts
def _axes(plt, height):
    fig, ax = plt.subplots(figsize=(9, height), dpi=150)
    fig.patch.set_facecolor(SURFACE)
    ax.set_facecolor(SURFACE)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=TEXT_2, length=0)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    return fig, ax


def _stacked(path, nested, order, names, title, plt):
    tasks = sorted(nested, key=lambda t: sum(nested[t].values()))
    keys = [k for k in order if any(k in nested[t] for t in tasks)] + sorted(
        {k for t in tasks for k in nested[t]} - set(order))
    fig, ax = _axes(plt, 0.5 * len(tasks) + 1.6)
    left = [0] * len(tasks)
    for i, k in enumerate(keys[:len(SERIES)]):
        vals = [nested[t].get(k, 0) for t in tasks]
        ax.barh(tasks, vals, left=left, color=SERIES[i], edgecolor=SURFACE, linewidth=2, height=0.6,
                label=names.get(k, k))
        for y, (v, l0) in enumerate(zip(vals, left)):
            if v >= 0.06 * max(sum(nested[t].values()) for t in tasks):
                ax.text(l0 + v / 2, y, str(v), ha="center", va="center", fontsize=8, color=TEXT)
        left = [a + b for a, b in zip(left, vals)]
    for y, total in enumerate(left):
        ax.text(total, y, f"  {total}", va="center", fontsize=8, color=TEXT_2)
    ax.set_title(title, loc="left", color=TEXT, fontsize=11)
    ax.legend(loc="lower right", frameon=False, fontsize=8, labelcolor=TEXT)
    ax.tick_params(axis="y", labelcolor=TEXT)
    fig.tight_layout()
    fig.savefig(path, facecolor=SURFACE)
    plt.close(fig)


def _price_gap(path, gaps, plt):
    fig, ax = _axes(plt, 3.2)
    if gaps:
        lo, hi = min(gaps), max(gaps)
        ax.hist(gaps, bins=min(30, max(5, len(gaps) // 10)), range=(lo, hi if hi > lo else lo + 1),
                color=SERIES[0], edgecolor=SURFACE, linewidth=1)
        top = ax.get_ylim()[1] * 1.15  # headroom so the reference label sits above the bars
        ax.set_ylim(0, top)
        ax.axvline(0, color=TEXT, linewidth=1)
        ax.text(0, top, " WFP reference", fontsize=8, color=TEXT, va="top", ha="left")
    ax.xaxis.grid(False)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_xlabel("Offer price per kg vs market reference (%)", color=TEXT_2, fontsize=9)
    ax.set_ylabel("Questions", color=TEXT_2, fontsize=9)
    ax.set_title("Unit-price questions: how far offers sit from the WFP market price", loc="left", color=TEXT, fontsize=11)
    fig.tight_layout()
    fig.savefig(path, facecolor=SURFACE)
    plt.close(fig)


def _ranked(path, counts, names, title, plt):
    items = sorted(counts.items(), key=lambda kv: kv[1])
    fig, ax = _axes(plt, 0.5 * max(len(items), 1) + 1.4)
    ax.barh([names.get(k, k) for k, _ in items], [v for _, v in items], color=SERIES[0], height=0.6)
    for y, (_, v) in enumerate(items):
        ax.text(v, y, f"  {v}", va="center", fontsize=8, color=TEXT_2)
    ax.set_title(title, loc="left", color=TEXT, fontsize=11)
    ax.tick_params(axis="y", labelcolor=TEXT)
    fig.tight_layout()
    fig.savefig(path, facecolor=SURFACE)
    plt.close(fig)


def _lengths(path, lengths, limit, plt):
    tasks = sorted(lengths, key=lambda t: lengths[t]["median"])
    fig, ax = _axes(plt, 0.5 * len(tasks) + 1.6)
    med = [lengths[t]["median"] for t in tasks]
    p90 = [lengths[t]["p90"] for t in tasks]
    ax.barh(tasks, p90, color=GRID, height=0.6, label="90th percentile")
    ax.barh(tasks, med, color=SERIES[0], height=0.6, label="median")
    for y, (m, p) in enumerate(zip(med, p90)):
        ax.text(p, y, f"  {m} / {p}", va="center", fontsize=8, color=TEXT_2)
    if "advisory" in lengths:
        ax.axvline(limit, color=SERIES[1], linewidth=1)
        ax.text(limit, len(tasks) - 0.4, f" advisory limit ({limit})", fontsize=8, color=SERIES[1], va="bottom")
    ax.set_xlabel("Answer length (characters)", color=TEXT_2, fontsize=9)
    ax.set_title("Answer length per task: median and 90th percentile", loc="left", color=TEXT, fontsize=11)
    ax.legend(loc="lower right", frameon=False, fontsize=8, labelcolor=TEXT)
    ax.tick_params(axis="y", labelcolor=TEXT)
    fig.tight_layout()
    fig.savefig(path, facecolor=SURFACE)
    plt.close(fig)


def _table(nested, order, names, first="Task"):
    keys = [k for k in order if any(k in c for c in nested.values())] + sorted(
        {k for c in nested.values() for k in c} - set(order))
    head = f"| {first} | " + " | ".join(names.get(k, k) for k in keys) + " | Total |"
    rows = [f"| `{t}` | " + " | ".join(str(c.get(k, 0)) for k in keys) + f" | {sum(c.values())} |"
            for t, c in sorted(nested.items())]
    return "\n".join([head, "| " + " | ".join(["---"] * (len(keys) + 2)) + " |", *rows])


def write_report(facts: dict, out: Path, source: str, prefix: str = "analysis/") -> None:
    """Charts + insights.md in `out`; the markdown links the charts as `prefix` + name (the dataset card keeps them in
    an analysis/ folder; a folder of its own, like assets/training-data/, links them by name: prefix "")."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out.mkdir(parents=True, exist_ok=True)
    langs, splits = list(LANG_NAMES), list(SPLIT_NAMES)
    limit = advisory_quality.MAX_CHARS
    _stacked(out / "task_language.png", facts["train_task_lang"], langs, LANG_NAMES, "Training rows per task, by language", plt)
    _stacked(out / "test_makeup.png", facts["test_task_split"], splits, SPLIT_NAMES, "Test rows per task, by test split", plt)
    _price_gap(out / "price_gap.png", facts["price_gaps"], plt)
    _ranked(out / "safety_labels.png", facts["safety_decisions"], DECISION_NAMES,
            "Pesticide-safety training answers, by decision", plt)
    _lengths(out / "answer_length.png", facts["answer_length"], limit, plt)
    if facts["regions"]:
        _ranked(out / "regions.png", facts["regions"], {}, "Training rows naming a town, per region of Cameroon", plt)
    if facts["advisory_topics"]:
        _ranked(out / "advisory_topics.png", facts["advisory_topics"], {}, "Advisory rows per topic (keyword match)", plt)
    md = [f"Computed by `src/analyze_dataset.py` from the {source} and the frozen test set.", "",
          *[f"- {x}" for x in findings(facts)], "",
          f"![Training rows per task, by language]({prefix}task_language.png)", "",
          _table(facts["train_task_lang"], langs, LANG_NAMES), "",
          f"![Answer length per task]({prefix}answer_length.png)", ""]
    if facts["advisory_topics"]:
        md += [f"![Advisory rows per topic]({prefix}advisory_topics.png)", "",
               "| Topic | Advisory rows |", "| --- | --- |",
               *[f"| {k} | {v} |" for k, v in sorted(facts["advisory_topics"].items(), key=lambda kv: -kv[1])], ""]
    if facts["regions"]:
        md += [f"![Training rows naming a town, per region of Cameroon]({prefix}regions.png)", ""]
    md += [f"![Test rows per task, by test split]({prefix}test_makeup.png)", "",
           _table(facts["test_task_split"], splits, SPLIT_NAMES), "",
           f"![Unit-price questions vs the WFP market price]({prefix}price_gap.png)", "",
           f"![Pesticide-safety training answers, by decision]({prefix}safety_labels.png)", "",
           "| Decision | Training answers |", "| --- | --- |",
           *[f"| {DECISION_NAMES.get(k, k)} | {v} |" for k, v in sorted(facts["safety_decisions"].items())]]
    (out / "insights.md").write_text("\n".join(md) + "\n", encoding="utf-8")


def main(project: str, file: str | None = None, out: str | None = None) -> None:
    final, seed = BUILD / project / "final_train.jsonl", BUILD / project / "train.jsonl"
    train_file = Path(file) if file else (final if final.exists() else seed)
    stats = json.loads((BUILD / project / "stats.json").read_text(encoding="utf-8"))
    report_path = train_file.with_name(train_file.stem + "_report.json")  # written by src/previous_data.py
    merge_report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else None
    facts = compute_facts(read_jsonl(train_file), read_jsonl(BUILD / project / "test.jsonl"), stats.get("leaks", 0),
                          town_regions(), merge_report)
    if file:
        source = f"training file `{train_file.name}` (before training)"
    else:
        source = "training file published with this release" if train_file == final else "seed training file"
    target = Path(out) if out else BUILD / project / "analysis"
    write_report(facts, target, source, prefix="" if out else "analysis/")
    print("\n".join(findings(facts)))
    print(f"analysis written to {target}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", choices=["agro"], required=True)
    ap.add_argument("--file", default=None, help="training file to analyse (default: the published one)")
    ap.add_argument("--out", default=None, help="folder for the charts and insights.md (default: data/build/<p>/analysis)")
    a = ap.parse_args()
    main(a.project, a.file, a.out)
