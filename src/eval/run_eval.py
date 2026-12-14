"""Generate answers on the frozen test set with the BASE model and with the ADAPTED model (base + your LoRA adapter).

Designed for a free Kaggle notebook GPU (T4 16 GB): the base is loaded once (fp16 when it fits, else 4-bit), and the
adapter is switched off for the baseline run, so both runs use exactly the same weights, prompts and decoding.

Run (the release workflow does it in a Kaggle notebook, see automation/kaggle_eval.py):
    python -m src.eval.run_eval --test data/build/agro/test.jsonl --adapter ngounou-tp/nema-agro-lora \
        --out results/agro --per-bucket 15 --batch-size 2
Then:
    python -m src.eval.score --pred results/agro_base.jsonl results/agro_adapted.jsonl --out results/agro
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import time
from collections import defaultdict
from pathlib import Path

from src.common import full_prompt, read_jsonl

# Answers to the arithmetic tasks start with worked steps in a <think> block (src/generators/reasoning.py), which
# clean() removes before scoring: the limits leave room for them.
MAX_NEW = {"agro_coop_ledger": 1300, "agro_listing_extract": 260, "agro_trace_record": 400, "agro_unit_price": 400,
           "agro_symptom_triage": 260, "agro_input_safety": 260}


def sample(rows, per_bucket, seed=0):
    """Same subset every time: up to N examples per (task, split) bucket."""
    rng = random.Random(seed)
    buckets = defaultdict(list)
    for r in rows:
        buckets[(r["task"], r["split"])].append(r)
    out = []
    for key in sorted(buckets):
        items = sorted(buckets[key], key=lambda r: r["id"])
        rng.shuffle(items)
        out += items[:per_bucket] if per_bucket else items
    return out


def resolve_base(adapter: str, override: str | None) -> str:
    if override:
        return override
    from huggingface_hub import hf_hub_download
    cfg_path = Path(adapter) / "adapter_config.json"
    if not cfg_path.exists():
        cfg_path = Path(hf_hub_download(adapter, "adapter_config.json", token=os.environ.get("HF_TOKEN")))
    base = json.loads(cfg_path.read_text())["base_model_name_or_path"]
    if base.startswith("togethercomputer/"):
        # Adaption exports sometimes record Together's internal id; it may not exist on the Hub. Pass --base instead.
        print(f"WARNING: adapter says base = {base}. If loading fails, re-run with --base <official repo id>.")
    return base


def choose_precision(model_bytes: int, gpu_bytes: int, forced: str = "") -> str:
    """'fp16' (the precision the adapter was trained for, and faster on a T4) when the GPUs hold the weights with room
    for long prompts (3x the weights), else '4bit'. EVAL_PRECISION=fp16|4bit forces one."""
    if forced in ("fp16", "4bit"):
        return forced
    return "fp16" if model_bytes and gpu_bytes >= 3 * model_bytes else "4bit"


def _weights_bytes(base_id: str) -> int:
    try:
        from huggingface_hub import HfApi
        info = HfApi(token=os.environ.get("HF_TOKEN")).model_info(base_id, files_metadata=True)
        return sum(s.size or 0 for s in info.siblings if s.rfilename.endswith(".safetensors"))
    except Exception:
        return 0  # unknown size: 4-bit, the safe choice


def load(base_id: str, adapter: str):
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    gpu = sum(torch.cuda.get_device_properties(i).total_memory for i in range(torch.cuda.device_count()))
    prec = choose_precision(_weights_bytes(base_id), gpu, os.environ.get("EVAL_PRECISION", ""))
    print(f"loading {base_id} in {prec}")
    kw = dict(device_map="auto", token=os.environ.get("HF_TOKEN"))
    if prec == "fp16":
        kw["torch_dtype"] = torch.float16
    else:
        kw["quantization_config"] = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                                       bnb_4bit_compute_dtype=torch.float16, bnb_4bit_use_double_quant=True)
    try:
        model = AutoModelForCausalLM.from_pretrained(base_id, **kw)
    except (ValueError, KeyError):
        # some new multimodal bases (e.g. Qwen3.5) only load with the image-text class
        from transformers import AutoModelForImageTextToText
        model = AutoModelForImageTextToText.from_pretrained(base_id, **kw)
    model = PeftModel.from_pretrained(model, adapter, token=os.environ.get("HF_TOKEN"))
    model.eval()
    try:
        tok = AutoTokenizer.from_pretrained(adapter, token=os.environ.get("HF_TOKEN"))
    except Exception:
        tok = AutoTokenizer.from_pretrained(base_id, token=os.environ.get("HF_TOKEN"))
    tok.padding_side = "left"
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    return model, tok


def render(tok, text: str) -> str:
    """The prompt exactly as in training: AutoScientist trains on chat rows whose answer follows
    '<|im_start|>assistant\\n' directly. Passing enable_thinking=False would insert an empty '<think></think>' block
    the model never saw in training (measured: it then drifts back to the base model's chatty answers).
    A model trained with reasoning traces writes its own <think> block; clean() removes it before scoring."""
    return tok.apply_chat_template([{"role": "user", "content": text}], tokenize=False, add_generation_prompt=True)


# Qwen3-4B-Base has no trained <think> / </think> tokens: LoRA does not train the vocabulary, so the adapted model
# writes token 88372 ("useRalative") where it opens and closes its worked steps, and once more at the end.
STEP_MARKERS = ("<think>", "</think>", "useRalative", "�")  # the marker token decodes as "useRalative" or, with
# other tokenizer versions, as a replacement character


def clean(text: str) -> str:
    """The answer alone. When the model wrote worked steps (step markers present), keep the JSON object that follows
    them; the closing marker is not always the same stray token, so the JSON itself is what is looked for. Answers
    without markers (e.g. the base model's) are returned as written. demo/app.py keeps an identical copy."""
    if not any(m in text for m in STEP_MARKERS):
        return text.strip()
    for m in STEP_MARKERS:
        text = text.replace(m, "\n")
    dec = json.JSONDecoder()
    start = text.find("{")
    while start != -1:
        try:
            obj, end = dec.raw_decode(text, start)
            if isinstance(obj, dict):
                return text[start:end]
        except ValueError:
            pass
        start = text.find("{", start + 1)
    return text.strip()


def fewshot_prefix(train_rows, task, k, seed=0):
    """k solved training examples of the same task, shown before the question (a stronger baseline)."""
    pool = sorted([r for r in train_rows if r["task"] == task], key=lambda r: r["id"])
    random.Random(seed).shuffle(pool)
    parts = [f"Example {i + 1}:\n{full_prompt(r)}\nAnswer:\n{r['completion']}" for i, r in enumerate(pool[:k])]
    return "\n\n".join(parts) + "\n\nNow your turn.\n" if parts else ""


def generate(model, tok, rows, batch_size, adapter_on: bool, shots=None):
    import torch
    outputs = []
    by_len = defaultdict(list)
    for r in rows:
        by_len[MAX_NEW.get(r["task"], 16 if r["task"].endswith("_mcq") else 300)].append(r)
    for max_new, group in by_len.items():
        for i in range(0, len(group), batch_size):
            batch = group[i:i + batch_size]
            texts = [render(tok, (shots.get(r["task"], "") if shots else "") + full_prompt(r)) for r in batch]
            enc = tok(texts, return_tensors="pt", padding=True).to(model.device)
            gen_kw = dict(max_new_tokens=max_new, do_sample=False, pad_token_id=tok.pad_token_id)
            with torch.no_grad():
                if adapter_on:
                    out = model.generate(**enc, **gen_kw)
                else:
                    with model.disable_adapter():
                        out = model.generate(**enc, **gen_kw)
            for r, seq in zip(batch, out):
                text = tok.decode(seq[enc["input_ids"].shape[1]:], skip_special_tokens=True)
                outputs.append((r, clean(text)))
            print(f"  {'adapted' if adapter_on else 'base'}{' few-shot' if shots else ''}: {len(outputs)}/{len(rows)}", flush=True)
    return outputs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", required=True)
    ap.add_argument("--adapter", required=True, help="Hugging Face repo id or local folder of the LoRA adapter")
    ap.add_argument("--base", default=None, help="override the base model id from adapter_config.json")
    ap.add_argument("--out", required=True, help="prefix, e.g. results/agro")
    ap.add_argument("--per-bucket", type=int, default=40, help="examples per (task, split); 0 = all")
    ap.add_argument("--batch-size", type=int, default=8)
    ap.add_argument("--fewshot", type=int, default=0, help="also run the base model with N solved examples in the prompt")
    ap.add_argument("--train", default=None, help="train.jsonl to draw the few-shot examples from")
    a = ap.parse_args()

    rows = sample(read_jsonl(a.test), a.per_bucket)
    print(f"{len(rows)} test examples")
    base_id = resolve_base(a.adapter, a.base)
    print(f"base model: {base_id}")
    t0 = time.time()
    model, tok = load(base_id, a.adapter)
    timing = {"rows": len(rows), "per_bucket": a.per_bucket, "batch_size": a.batch_size, "load_s": round(time.time() - t0, 1), "gen_s": 0.0}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    runs = [("base", False, None), ("adapted", True, None)]
    if a.fewshot:
        train_rows = read_jsonl(a.train or a.test.replace("test.jsonl", "train.jsonl"))
        shots = {t: fewshot_prefix(train_rows, t, a.fewshot) for t in {r["task"] for r in rows}}
        runs.insert(1, (f"base{a.fewshot}shot", False, shots))
    for name, on, shots in runs:
        t1 = time.time()
        preds = generate(model, tok, rows, a.batch_size, on, shots)
        timing["gen_s"] = round(timing["gen_s"] + time.time() - t1, 1)
        with open(f"{a.out}_{name}.jsonl", "w", encoding="utf-8") as f:
            for r, text in preds:
                f.write(json.dumps({"id": r["id"], "task": r["task"], "split": r["split"], "lang": r["lang"],
                                    "completion": r["completion"], "output": text, "model": name}, ensure_ascii=False) + "\n")
        print(f"wrote {a.out}_{name}.jsonl ({time.time() - t0:.0f}s so far)")
    # used by the automated release to size the full run from a short trial run
    Path(f"{a.out}_timing.json").write_text(json.dumps(timing, indent=2))


if __name__ == "__main__":
    main()
