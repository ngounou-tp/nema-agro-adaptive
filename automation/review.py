"""Release check of the benchmark results, before anything is published.

- scorer self-test: every gold answer scored against itself must get 100% (catches a broken scorer)
- the results table is recomputed from the raw answers (catches a table that does not match the outputs)
- the adapted model must beat Base AND Base 3-shot overall
- per task: regressions vs base, broken JSON rate (damaged labels), doses given when none is allowed
- picks the most striking pair (same message, base wrong, adapted right) for the demo
- writes results/<p>_review.md: 10 answers per task side by side

Run: PROJECT=agro python -m automation.review
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from automation.common import ROOT, fail, gh_summary, load_state, project
from src.common import BUILD, read_jsonl
from src.eval.run_eval import clean
from src.eval.score import PRIMARY, aggregate, headline, score_one

PER_TASK = 10


def short(text, n=700):
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 20] + "\n[... cut ...]"


def message_part(prompt: str) -> str:
    """The user's message without the long task instruction (the line starting with 'Task:')."""
    keep = [l for l in prompt.strip().split("\n") if not l.startswith("Task:")]
    return "\n".join(keep).strip() or prompt


def main():
    p = project()
    res = ROOT / "results"
    files = {m: res / f"{p}_{m}.jsonl" for m in ("base", "base3shot", "adapted")}
    missing = [str(f) for f in files.values() if not f.exists()]
    if missing:
        fail(f"Missing prediction files {missing}: the benchmark did not finish.")
    # answers as a user sees them: step markers and worked steps removed (src/eval/run_eval.clean; older prediction
    # files were saved before it removed the stray step-marker token)
    preds = {m: {r["id"]: {**r, "output": clean(r["output"])} for r in read_jsonl(f)} for m, f in files.items()}
    test = {r["id"]: r for r in read_jsonl(BUILD / p / "test.jsonl")}
    problems, warnings = [], []

    # 1. scorer self-test
    broken = sorted({r["task"] for r in test.values()
                     if score_one(r["task"], r["completion"], r["completion"]).get(PRIMARY[r["task"]][0]) != 1.0})
    if broken:
        problems.append(f"the scorer does not give 100% to the gold answers of: {', '.join(broken)}")

    # 2. the table must match the raw answers
    rows = [r for m in preds.values() for r in m.values()]
    agg = aggregate(rows)
    saved = json.loads((res / f"{p}_results.json").read_text())
    for m in agg:
        for t in agg[m]:
            a, b = agg[m][t]["all"], saved.get(m, {}).get(t, {}).get("all", {})
            if any(abs(a[k] - b.get(k, -1)) > 1e-9 for k in a):
                problems.append(f"results table differs from the raw answers ({m}, {t})")
    unknown = [i for i in preds["adapted"] if i not in test]
    if unknown:
        problems.append(f"{len(unknown)} answers have ids that are not in the test set: the test set changed")

    # 3. overall gate
    hb, hs, ha = headline(agg, "base"), headline(agg, "base3shot"), headline(agg, "adapted")
    gate = ha > hb and ha > hs
    if not gate:
        problems.append(f"the adapted model does not beat both baselines (adapted {ha:.1%}, base {hb:.1%}, base 3-shot {hs:.1%})")

    # 4. per task
    per_task, regressions = {}, []
    for t, (metric, label) in PRIMARY.items():
        if t not in agg.get("adapted", {}):
            continue
        g = lambda m: agg.get(m, {}).get(t, {}).get("all", {})
        a, b, s = g("adapted"), g("base"), g("base3shot")
        per_task[t] = {"metric": label, "base": b.get(metric, 0), "base3shot": s.get(metric, 0), "adapted": a.get(metric, 0),
                       "json_valid": a.get("json_valid"), "n": a.get("n")}
        if a.get(metric, 0) < b.get(metric, 0):
            regressions.append(t)
            warnings.append(f"`{t}`: adapted {a.get(metric, 0):.0%} < base {b.get(metric, 0):.0%} ({label}). "
                            "Usually damaged labels in the adapted data or too few training rows.")
        if a.get("json_valid") is not None and a["json_valid"] < 0.8:
            warnings.append(f"`{t}`: only {a['json_valid']:.0%} of adapted answers are valid JSON: check the labels of this task in the Adaption output.")
        if a.get("dose_violation", 0) > 0:
            warnings.append(f"`{t}`: the adapted model gave a dose when none was allowed in {a['dose_violation']:.0%} of cases (safety).")

    # 5. striking pair
    def prim(m, i):
        r = preds[m][i]
        return score_one(r["task"], r["completion"], r["output"]).get(PRIMARY[r["task"]][0], 0)
    cands = []
    for i, r in preds["adapted"].items():
        if i in preds["base"] and i in test and prim("adapted", i) == 1 and prim("base", i) < 1:
            # prefer a Pidgin marketplace message (the hardest case for the base model), then any clear win
            cands.append((r["task"] != "agro_listing_extract", r["lang"] != "pcm", prim("base", i),
                          len(test[i]["prompt"]), i))
    pair = None
    if cands:
        i = sorted(cands)[0][-1]
        pair = {"id": i, "task": test[i]["task"], "lang": test[i]["lang"], "message": message_part(test[i]["prompt"]),
                "gold": test[i]["completion"], "base": preds["base"][i]["output"], "adapted": preds["adapted"][i]["output"]}

    review = {"overall": {"base": hb, "base3shot": hs, "adapted": ha}, "gate_passed": gate and not problems,
              "problems": problems, "warnings": warnings, "regressions": regressions, "per_task": per_task,
              "striking_pair": pair}
    (res / f"{p}_review.json").write_text(json.dumps(review, indent=2, ensure_ascii=False))

    # 6. human-readable page
    st = load_state()
    out = [f"# {p} benchmark review", "",
           f"Notebook: {st.get('notebook_url', '')}  ", f"Overall: base **{hb:.1%}**, base 3-shot **{hs:.1%}**, adapted **{ha:.1%}**", ""]
    out += ["## Automatic checks", ""]
    out += [f"- ❌ {x}" for x in problems] + [f"- ⚠️ {x}" for x in warnings]
    if not problems and not warnings:
        out.append("- ✅ scorer self-test, table recomputation, adapted > both baselines, no task regression")
    out += ["", (Path(res / f"{p}_results.md").read_text().split("\n\n")[0]), ""]
    if pair:
        out += ["## Striking pair", "", f"`{pair['task']}`, language `{pair['lang']}`", "",
                "````text", pair["message"], "````", "", "**Base model**", "", "````", short(pair["base"]), "````", "",
                "**Adapted**", "", "````", short(pair["adapted"]), "````", ""]
    out += ["## 10 answers per task, side by side", ""]
    by_task = defaultdict(list)
    for i in sorted(preds["adapted"]):
        if i in test:
            by_task[test[i]["task"]].append(i)
    for t, ids in by_task.items():
        pt = per_task.get(t, {})
        out += [f"### {t}: adapted {pt.get('adapted', 0):.0%} vs base {pt.get('base', 0):.0%}", ""]
        for k, i in enumerate(ids[:PER_TASK], 1):
            ok = lambda m: "✅" if prim(m, i) == 1 else "❌"
            out += [f"<details><summary>#{k} · {test[i]['lang']} · {test[i]['split']} · base {ok('base')} · adapted {ok('adapted')}</summary>", "",
                    "**Message**", "", "````text", short(message_part(test[i]["prompt"]), 500), "````",
                    "**Expected**", "", "````json", short(test[i]["completion"]), "````",
                    "**Base**", "", "````", short(preds["base"][i]["output"]), "````",
                    "**Adapted**", "", "````", short(preds["adapted"][i]["output"]), "````", "", "</details>", ""]
    (res / f"{p}_review.md").write_text("\n".join(out), encoding="utf-8")

    checks = [f"- ❌ {x}" for x in problems] + [f"- ⚠️ {x}" for x in warnings] or ["- ✅ all automatic checks pass"]
    gh_summary(f"### Benchmark: adapted {ha:.1%} vs base {hb:.1%} vs base 3-shot {hs:.1%}\n\n" + "\n".join(checks) +
               f"\n\nSide-by-side answers: `results/{p}_review.md` (committed by this run).")
    print(f"review written: results/{p}_review.md; gate passed: {review['gate_passed']}")


if __name__ == "__main__":
    main()
