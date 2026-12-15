"""The LoRA adapter in llama.cpp's format, for a base too big for PyTorch on the free Kaggle T4 (Llama-4-Scout, 109B).

    python -m automation.gguf_lora check --llama <llama.cpp dir> --out <dir>

Downloads the adapter (adapter_config.json + adapter_model.safetensors) from the Hub, converts it with llama.cpp's
convert_lora_to_gguf.py against the base model's config (read from an ungated mirror, no weights), reads the result back
with gguf-py, and lists the quantised GGUFs of the base with their sizes. Writes results/gguf_check.json: whether the
conversion worked, how many LoRA tensors it holds, which base GGUFs fit the Kaggle notebook (2 x T4 + RAM, disk).
Runs on GitHub Actions (workflow "Check Scout GGUF"): nothing large is downloaded on your computer.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from automation.common import ROOT, env, gh_summary, load_cfg, project

# The base's config only (architecture, tensor names): an ungated copy, no weights downloaded
CONFIG_MIRROR = {"meta-llama/Llama-4-Scout-17B-16E-Instruct": "unsloth/Llama-4-Scout-17B-16E-Instruct"}
GGUF_REPO = {"meta-llama/Llama-4-Scout-17B-16E-Instruct": "unsloth/Llama-4-Scout-17B-16E-Instruct-GGUF"}
KAGGLE_GPU_GB, KAGGLE_RAM_GB = 30.0, 29.0  # 2 x T4 (16 GB, minus the CUDA context) and the notebook's RAM


def quant_sizes(api, repo: str) -> dict[str, float]:
    """GB per quantisation of a GGUF repo (shards added up; the vision projector mmproj-* left out)."""
    sizes: dict[str, float] = {}
    for s in api.model_info(repo, files_metadata=True).siblings:
        f = s.rfilename
        if not f.endswith(".gguf") or "mmproj" in f:
            continue
        q = f.split("/")[0] if "/" in f else re.sub(r"^.*?Instruct-|(-\d{5}-of-\d{5})?\.gguf$", "", f)
        sizes[q] = sizes.get(q, 0.0) + (s.size or 0) / 1e9
    return dict(sorted(sizes.items(), key=lambda kv: kv[1]))


def convert(llama: str, adapter: str, base: str, out: str, token: str | None = None) -> tuple[Path, str, int]:
    """The adapter of `adapter` (Hub repo) as an f16 llama.cpp LoRA in `out`/lora.gguf, converted against the base's
    config only. Returns (path, converter log, exit code). Used here and by the Kaggle notebook (kaggle-gguf)."""
    from huggingface_hub import snapshot_download
    work = Path(out)
    work.mkdir(parents=True, exist_ok=True)
    adir = snapshot_download(adapter, allow_patterns=["adapter_config.json", "adapter_model.safetensors"],
                             local_dir=str(work / "adapter"), token=token)
    bdir = snapshot_download(CONFIG_MIRROR.get(base, base), allow_patterns=["config.json", "tokenizer_config.json",
                                                                           "generation_config.json"],
                             local_dir=str(work / "base"))
    gguf = work / "lora.gguf"
    r = subprocess.run([sys.executable, f"{llama}/convert_lora_to_gguf.py", adir, "--base", bdir, "--outfile",
                        str(gguf), "--outtype", "f16"], capture_output=True, text=True)
    return gguf, r.stdout + r.stderr, r.returncode


def check(llama: str, out: str) -> dict:
    from huggingface_hub import HfApi
    p = project()
    cfg = load_cfg(p)
    base, adapter = cfg["base_model"], cfg["hf_model_repo"]
    api = HfApi(token=env("HF_TOKEN") or None)
    gguf, log, code = convert(llama, adapter, base, out, env("HF_TOKEN") or None)
    report = {"base": base, "adapter": adapter, "converted": code == 0 and gguf.exists(),
              "convert_log_tail": log[-3000:]}
    if report["converted"]:
        sys.path.insert(0, f"{llama}/gguf-py")
        from gguf import GGUFReader
        reader = GGUFReader(str(gguf))
        names = [t.name for t in reader.tensors]
        report.update(lora_tensors=len(names), lora_gguf_mb=round(gguf.stat().st_size / 1e6, 1),
                      lora_tensor_kinds=sorted({re.sub(r"^blk\.\d+\.", "blk.N.", n) for n in names})[:20])
    if base in GGUF_REPO:
        sizes = quant_sizes(api, GGUF_REPO[base])
        report["base_gguf_repo"] = GGUF_REPO[base]
        report["base_gguf_sizes_gb"] = {q: round(v, 1) for q, v in sizes.items()}
        report["fits_kaggle"] = [q for q, v in sizes.items() if v <= KAGGLE_GPU_GB + KAGGLE_RAM_GB - 8]
    path = ROOT / "results" / "gguf_check.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    gh_summary("### LoRA in llama.cpp format\n\n```json\n" + json.dumps({k: v for k, v in report.items()
                                                                       if k != "convert_log_tail"}, indent=2) + "\n```")
    return report


if __name__ == "__main__":
    os.environ.setdefault("PROJECT", "agro")
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check"])
    ap.add_argument("--llama", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rep = check(a.llama, a.out)
    sys.exit(0 if rep["converted"] else 1)
