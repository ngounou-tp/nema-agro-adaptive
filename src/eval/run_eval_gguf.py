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


def layer_bytes(paths: list[str]) -> tuple[list[int], list[int], int]:
    """From the GGUF file(s): per layer, the bytes of its routed experts (*_exps) and of everything else, and the
    bytes outside the layers that go on the GPU (the output head; token_embd stays on the CPU)."""
    import re
    from gguf import GGUFReader
    exp, rest, other = {}, {}, 0
    for path in paths:
        for t in GGUFReader(path).tensors:
            m = re.match(r"blk\.(\d+)\.", t.name)
            if not m:
                other += 0 if t.name.startswith("token_embd") else int(t.n_bytes)
                continue
            i = int(m.group(1))
            target = exp if "_exps" in t.name else rest
            target[i] = target.get(i, 0) + int(t.n_bytes)
    n = max(list(exp) + list(rest)) + 1
    return [exp.get(i, 0) for i in range(n)], [rest.get(i, 0) for i in range(n)], other


def plan_offload(exp: list[int], rest: list[int], other: int, budgets: list[float]) -> tuple[int, list[int]]:
    """(n_cpu_moe, layers per GPU) with the fewest layers whose experts stay on the CPU (fastest) such that every
    GPU holds at most its budget in bytes. llama.cpp keeps the experts of the FIRST n_cpu_moe layers on the CPU and
    gives each GPU a consecutive block of layers (-ts), the last GPU also the output head: so the split is chosen by
    bytes, not by layer count (an even split put all the heavy layers on the second T4: out of memory)."""
    n_layers = len(exp)
    for n_cpu in range(n_layers + 1):
        cost = [rest[i] + (exp[i] if i >= n_cpu else 0) for i in range(n_layers)]
        split, start, ok = [], 0, True
        for g, budget in enumerate(budgets):
            last = g == len(budgets) - 1
            used, end = (other if last else 0), start
            while end < n_layers and used + cost[end] <= budget:
                used += cost[end]
                end += 1
            if last and end < n_layers:
                ok = False
                break
            split.append(end - start)
            start = end
        if ok and start == n_layers:
            return n_cpu, split
    return n_layers, [n_layers // len(budgets)] * len(budgets)


def start_server(cmd_base: list[str], exp, rest, other, gpu_bytes: list[float], log: str,
                 url: str = "http://127.0.0.1:8080", margin_gb: float = 3.0, tries: int = 4):
    """Start llama-server with the offload plan; if it dies (out of memory), plan again with a larger margin. Returns
    (process, n_cpu_moe, split). Stops waiting as soon as the process exits, instead of waiting for a timeout."""
    import subprocess
    for attempt in range(tries):
        budgets = [b - (margin_gb + 1.5 * attempt) * 1e9 for b in gpu_bytes]
        n_cpu, split = plan_offload(exp, rest, other, budgets)
        cmd = cmd_base + ["-ngl", "999", "--n-cpu-moe", str(n_cpu), "-ts", ",".join(map(str, split))]
        print(f"attempt {attempt + 1}: experts of {n_cpu} of {len(exp)} layers on the CPU; layers per GPU {split}",
              flush=True)
        proc = subprocess.Popen(cmd, stdout=open(log, "w"), stderr=subprocess.STDOUT)
        try:
            wait_ready(url, timeout=3600, proc=proc)
            return proc, n_cpu, split
        except RuntimeError:
            tail = open(log, errors="replace").read()[-3000:]
            print(tail, flush=True)
            if "out of memory" not in tail and "unable to allocate" not in tail:
                raise
    raise RuntimeError("llama-server ran out of GPU memory with every offload plan tried")


def wait_ready(server: str, timeout: float = 3600, proc=None) -> None:
    """llama-server answers /health with 200 once the model is loaded (503 while loading). RuntimeError as soon as
    `proc` (the server process) exits."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"llama-server exited with code {proc.returncode} while loading")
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
