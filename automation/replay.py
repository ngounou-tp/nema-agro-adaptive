"""The demo for a model too big for a free Space (Llama-4-Scout, 109B): the answers recorded by the Kaggle benchmark.

Reads the three prediction files of the benchmark (results/<p>_{base,base3shot,adapted}.jsonl) and the frozen test set
(data/build/<p>/test.jsonl, for the message each model was given), scores every answer with the benchmark's own
metric (src/eval/score.py, PRIMARY) and writes results/<p>_replay.json, which demo/replay_app.py shows. Nothing is
generated here: every answer is the one the model wrote during the benchmark run.

Run: PROJECT=agro python -m automation.replay
"""
from __future__ import annotations

import json
from pathlib import Path

from automation.common import ROOT, gh_summary, project
from src.common import full_prompt, read_jsonl
from src.eval.score import PRIMARY, score_one

SYSTEMS = ("base", "base3shot", "adapted")


def build(test_rows: list[dict], preds: dict[str, list[dict]], meta: dict | None = None) -> dict:
    """Examples answered by every system, in the order of the adapted run, with each answer's primary score."""
    by_id = {r["id"]: r for r in test_rows}
    answers = {name: {r["id"]: r for r in rows} for name, rows in preds.items()}
    examples = []
    for r in preds.get("adapted", []):
        if r["id"] not in by_id or any(r["id"] not in answers.get(s, {}) for s in SYSTEMS):
            continue
        metric = PRIMARY.get(r["task"], ("exact_match", ""))[0]
        ex = {"id": r["id"], "task": r["task"], "split": r["split"], "lang": r["lang"],
              "message": full_prompt(by_id[r["id"]]), "reference": r["completion"], "metric": metric,
              "answers": {}, "scores": {}}
        for s in SYSTEMS:
            out = answers[s][r["id"]]["output"]
            ex["answers"][s] = out
            ex["scores"][s] = score_one(r["task"], r["completion"], out).get(metric, 0.0)
        examples.append(ex)
    meta = meta or {}
    return {"engine": meta.get("engine", ""), "gpu": f"{meta.get('gpu_count', '')} x {meta.get('gpu', '')}".strip(" x"),
            "base": meta.get("base", ""), "adapter": meta.get("adapter", ""), "commit": meta.get("commit", ""),
            "examples": examples}


def main():
    p = project()
    res = ROOT / "results"
    files = {s: res / f"{p}_{s}.jsonl" for s in SYSTEMS}
    missing = [str(f.relative_to(ROOT)) for f in files.values() if not f.exists()]
    if missing:
        raise SystemExit(f"no benchmark answers to replay: {', '.join(missing)} missing")
    meta_file = res / f"{p}_meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.exists() else {}
    data = build(read_jsonl(ROOT / "data" / "build" / p / "test.jsonl"),
                 {s: read_jsonl(f) for s, f in files.items()}, meta)
    out = res / f"{p}_replay.json"
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    gh_summary(f"Demo replay: {len(data['examples'])} recorded benchmark examples -> `{out.relative_to(ROOT)}`")
    print(f"wrote {out} ({len(data['examples'])} examples)")


if __name__ == "__main__":
    main()
