"""CamAgriBench on llama.cpp, for a base too big for a T4 in PyTorch (meta-llama/Llama-4-Scout-17B-16E-Instruct, 109B).

The Kaggle notebook (automation/kaggle_eval.py, benchmark = kaggle-gguf) starts `llama-server` with a quantised GGUF of
the base and the LoRA adapter converted to GGUF, loaded once and switched per request:

    scale 0 -> the base model          scale 1 -> the adapted model (the LoRA trained with Adaption AutoScientist)

so base, base + 3 examples and adapted are the same weights, as in src/eval/run_eval.py (PeftModel.disable_adapter()).
The sample, the prompts, the 3-shot baseline, the answer cleaning and the output files are those of run_eval.py; the
prompt goes through the chat template stored in the GGUF, as AutoScientist trained on chat rows. Greedy decoding.

    python -m src.eval.run_eval_gguf --test data/build/agro/test.jsonl --out results/agro --per-bucket 15 \
        --server http://127.0.0.1:8080 --fewshot 3
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.request
from pathlib import Path

from src.common import full_prompt, read_jsonl
from src.eval.run_eval import MAX_NEW, clean, fewshot_prefix, sample

LORA_ID = 0


def ask(server: str, text: str, max_tokens: int, scale: float, timeout: float = 900) -> str:
    """One greedy chat answer, with the adapter at `scale` for this request only."""
    body = {"messages": [{"role": "user", "content": text}], "max_tokens": max_tokens, "temperature": 0,
            "top_k": 1, "seed": 0, "cache_prompt": True, "lora": [{"id": LORA_ID, "scale": scale}]}
    req = urllib.request.Request(f"{server}/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())["choices"][0]["message"]["content"] or ""
        except Exception as e:  # noqa: BLE001 - a busy or restarting server
            if attempt == 2:
                raise
            print(f"retrying after: {e}", flush=True)
            time.sleep(10)
    return ""


def wait_ready(server: str, timeout: float = 3600) -> None:
    """llama-server answers /health with 200 once the model is loaded (503 while loading)."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(f"{server}/health", timeout=10) as r:
                if r.status == 200:
                    return
        except Exception:  # noqa: BLE001 - not up yet
            pass
        time.sleep(10)
    raise TimeoutError(f"llama-server at {server} not ready after {timeout:.0f}s")


def generate(server: str, rows: list[dict], scale: float, shots: dict | None, label: str) -> list[tuple]:
    out = []
    for i, r in enumerate(rows, 1):
        prompt = (shots.get(r["task"], "") if shots else "") + full_prompt(r)
        out.append((r, clean(ask(server, prompt, MAX_NEW.get(r["task"], 300), scale))))
        if i % 5 == 0 or i == len(rows):
            print(f"  {label}: {i}/{len(rows)}", flush=True)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", required=True)
    ap.add_argument("--out", required=True, help="prefix, e.g. results/agro")
    ap.add_argument("--per-bucket", type=int, default=15)
    ap.add_argument("--server", default="http://127.0.0.1:8080")
    ap.add_argument("--fewshot", type=int, default=3)
    ap.add_argument("--train", default=None, help="train.jsonl to draw the few-shot examples from")
    a = ap.parse_args(argv)

    rows = sample(read_jsonl(a.test), a.per_bucket)
    print(f"{len(rows)} test examples", flush=True)
    wait_ready(a.server)
    timing = {"rows": len(rows), "per_bucket": a.per_bucket, "batch_size": 1, "load_s": 0.0, "gen_s": 0.0}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    runs = [("base", 0.0, None), ("adapted", 1.0, None)]
    if a.fewshot:
        train_rows = read_jsonl(a.train or a.test.replace("test.jsonl", "train.jsonl"))
        shots = {t: fewshot_prefix(train_rows, t, a.fewshot) for t in {r["task"] for r in rows}}
        runs.insert(1, (f"base{a.fewshot}shot", 0.0, shots))
    for name, scale, shots in runs:
        t1 = time.time()
        preds = generate(a.server, rows, scale, shots, name)
        timing["gen_s"] = round(timing["gen_s"] + time.time() - t1, 1)
        with open(f"{a.out}_{name}.jsonl", "w", encoding="utf-8") as f:
            for r, text in preds:
                f.write(json.dumps({"id": r["id"], "task": r["task"], "split": r["split"], "lang": r["lang"],
                                    "completion": r["completion"], "output": text, "model": name},
                                   ensure_ascii=False) + "\n")
        print(f"wrote {a.out}_{name}.jsonl", flush=True)
    Path(f"{a.out}_timing.json").write_text(json.dumps(timing, indent=2))


if __name__ == "__main__":
    main()
