"""CamAgriBench through Adaption's inference API, for a model too big for the free Kaggle T4 (Release, benchmark=adaption).

    python -m automation.hosted_eval

The same benchmark as the Kaggle notebook (automation/kaggle_eval.py): the frozen test set, the same sample (per_bucket
examples per task and split, src.eval.run_eval.sample), the same prompts, the same 3-shot baseline and the same scorer
(src.eval.score). Only the generation differs: the base model and the adapted model are called through Adaption's
OpenAI-compatible chat API, greedy (temperature 0), instead of being loaded on a GPU.

    configs/project_<p>.json -> hosted_model       the adapted model as Adaption serves it (from the Adaption app)
                             -> hosted_base_model  the base model as Adaption serves it (empty: found in GET /models)

Writes results/<p>_{base,base3shot,adapted}.jsonl, results/<p>_results.md/.json (src.eval.score) and
results/<p>_meta.json, exactly as the notebook does, so the review and the cards work unchanged.
Uses Adaption inference credits: about 3 calls per test example.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from automation.common import ROOT, env, fail, gh_summary, load_cfg, project
from src.common import BUILD, full_prompt, read_jsonl
from src.eval.run_eval import MAX_NEW, clean, fewshot_prefix, sample

FEWSHOT = 3
WORKERS = 8


def find_base(c, base: str) -> str:
    """The hosted id of the base model: the one in the config, else the hosted model whose id names it."""
    cfg_id = load_cfg(project()).get("hosted_base_model", "")
    if cfg_id:
        return cfg_id
    name = base.split("/")[-1].lower()
    listing = c.models.list(type="hosted")
    models = [m.id for m in (getattr(listing, "data", None) or list(listing))]
    found = [m for m in models if name in m.lower() and not m.lower().startswith("adaption_")]
    if not found:
        fail(f"Adaption does not serve the base model `{base}` (hosted models: "
             + ", ".join(f"`{m}`" for m in models[:40]) + "). Write its hosted id in configs/project_<p>.json -> "
             "`hosted_base_model`.")
    return sorted(found, key=len)[0]


def ask(c, model: str, text: str, max_tokens: int) -> str:
    """One greedy answer, retried on transient errors."""
    for attempt in range(5):
        try:
            r = c.chat.completions.create(model=model, messages=[{"role": "user", "content": text}],
                                          max_tokens=max_tokens, temperature=0)
            return r.choices[0].message.content or ""
        except Exception as e:  # noqa: BLE001 - rate limits and dropped connections
            if attempt == 4:
                raise
            print(f"retrying after: {e}")
            time.sleep(5 * (attempt + 1))
    return ""


def run(c, model: str, name: str, rows: list[dict], shots: dict | None, out: str) -> None:
    def one(r):
        prompt = (shots.get(r["task"], "") if shots else "") + full_prompt(r)
        return r, clean(ask(c, model, prompt, MAX_NEW.get(r["task"], 300)))
    with ThreadPoolExecutor(WORKERS) as pool:
        preds = list(pool.map(one, rows))
    with open(f"{out}_{name}.jsonl", "w", encoding="utf-8") as f:
        for r, text in preds:
            f.write(json.dumps({"id": r["id"], "task": r["task"], "split": r["split"], "lang": r["lang"],
                                "completion": r["completion"], "output": text, "model": name}, ensure_ascii=False) + "\n")
    print(f"{name}: {len(preds)} answers")


def main():
    p = project()
    cfg = load_cfg(p)
    adapted = cfg.get("hosted_model", "")
    if not adapted:
        fail("`hosted_model` is missing in configs/project_<p>.json: the adapted model's id as Adaption serves it "
             "(Adaption app -> the trained model).")
    from automation.train import client
    c = client()
    base = find_base(c, cfg["base_model"])
    per_bucket = int(env("PER_BUCKET") or cfg.get("per_bucket") or 15)
    rows = sample(read_jsonl(BUILD / p / "test.jsonl"), per_bucket)
    train = read_jsonl(BUILD / p / "train.jsonl")
    shots = {t: fewshot_prefix(train, t, FEWSHOT) for t in {r["task"] for r in rows}}
    out = str(ROOT / "results" / p)
    os.makedirs(ROOT / "results", exist_ok=True)
    print(f"{len(rows)} test examples; base `{base}`, adapted `{adapted}`: {3 * len(rows)} calls")
    t0 = time.time()
    run(c, base, "base", rows, None, out)
    run(c, base, f"base{FEWSHOT}shot", rows, shots, out)
    run(c, adapted, "adapted", rows, None, out)
    eval_s = time.time() - t0
    preds = [f"{out}_{m}.jsonl" for m in ("base", f"base{FEWSHOT}shot", "adapted")]
    subprocess.run([sys.executable, "-m", "src.eval.score", "--pred", *preds, "--out", out], check=True, cwd=ROOT)
    mins = max(1, round(eval_s / 60))
    meta = {"per_bucket": per_bucket, "batch_size": WORKERS, "eval_seconds": round(eval_s),
            "eval_time": f"{mins} minutes", "gpu": "Adaption inference API (hosted models)", "gpu_count": 1,
            "base": base, "adapter": adapted, "commit": env("GITHUB_SHA"), "examples": len(rows), "trial": {}}
    (ROOT / "results" / f"{p}_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    gh_summary(f"### Benchmark through Adaption's inference API\n\n{len(rows)} test examples, base `{base}` "
               f"(and with {FEWSHOT} solved examples), adapted `{adapted}`: {mins} minutes.")


if __name__ == "__main__":
    os.environ.setdefault("PROJECT", "agro")
    main()
