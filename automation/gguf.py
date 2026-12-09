"""Offline build of the model: the LoRA merged into its base, converted to GGUF, published on Hugging Face.

Farmers' phones and extension officers' laptops often have no GPU and a poor connection. A GGUF file runs on a
plain CPU with llama.cpp or Ollama (`ollama run hf.co/<user>/nema-agro-gguf:Q4_K_M`), fully offline.

Run by the "gguf" job of .github/workflows/release.yml (CPU only, no Kaggle GPU), after automation.resolve:
  python -m automation.gguf merge   --work DIR                  # base + LoRA -> DIR/merged (safetensors)
  python -m automation.gguf convert --work DIR --llama LLAMA    # DIR/merged -> DIR/<slug>-<QUANT>.gguf
  python -m automation.gguf smoke   --work DIR --llama LLAMA    # the small file loads and generates text
  python -m automation.gguf publish --work DIR                  # <hf_user>/<slug>-gguf, public, with a README
The model card links the offline build automatically once it exists (automation.resolve sets hf_gguf_repo).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from automation.common import NAMES, env, fail, gh_summary, load_cfg, load_state, project

QUANTS = ("Q4_K_M", "Q8_0")   # Q4_K_M: ~2.5 GB for a 4B model, runs on 8 GB laptops; Q8_0: near-lossless
DISK_FACTOR = 2.3             # peak disk: merged safetensors + bf16 GGUF (the download cache is deleted first)
MEMORY_FACTOR = 1.3           # bf16 weights in RAM while merging, plus headroom
SMOKE_PROMPT = "Task: agro_unit_price.\nA bag of maize of 100 kg costs 25000 FCFA. What is the price per kg?\n"


def gguf_name(slug: str, quant: str) -> str:
    """Ollama picks the file from the tag after the colon, so the quant name must end the file name."""
    return f"{slug}-{quant}.gguf"


def resource_problems(model_bytes: int, free_disk: int, memory: int) -> list[str]:
    """Why this runner cannot build the GGUF of a model this size (empty list = it can)."""
    gb = lambda b: f"{b / 1e9:.0f} GB"  # noqa: E731
    out = []
    if free_disk < DISK_FACTOR * model_bytes:
        out.append(f"needs about {gb(DISK_FACTOR * model_bytes)} of free disk for a {gb(model_bytes)} model, "
                   f"the runner has {gb(free_disk)}")
    if memory < MEMORY_FACTOR * model_bytes:
        out.append(f"needs about {gb(MEMORY_FACTOR * model_bytes)} of RAM + swap, the runner has {gb(memory)}")
    return out


def convert_commands(llama: Path, work: Path, slug: str, python: str) -> list[list[str]]:
    """llama.cpp's own converter (bf16, no precision lost), then one llama-quantize per published size."""
    bf16 = work / f"{slug}-bf16.gguf"
    cmds = [[python, str(llama / "convert_hf_to_gguf.py"), str(work / "merged"), "--outtype", "bf16", "--outfile", str(bf16)]]
    cmds += [[str(llama / "build" / "bin" / "llama-quantize"), str(bf16), str(work / gguf_name(slug, q)), q] for q in QUANTS]
    return cmds


def readme(repo: str, adapter: str, base: str, slug: str, title: str, licence: str, sizes: dict, llama_tag: str) -> str:
    """Model card of the GGUF repo: what it is, which file to pick, and copy-paste commands."""
    rows = "\n".join(f"| `{gguf_name(slug, q)}` | {q} | {sizes[q] / 1e9:.1f} GB | "
                     f"{'laptops and phones with 8 GB of RAM' if q.startswith('Q4') else 'best quality, 16 GB of RAM'} |"
                     for q in QUANTS if q in sizes)
    first = next(q for q in QUANTS if q in sizes)
    return f"""---
license: {licence}
base_model: {base}
base_model_relation: finetune
library_name: gguf
pipeline_tag: text-generation
language:
- fr
- en
tags:
- gguf
- llama.cpp
- ollama
- agriculture
- cameroon
- offline
---

# {title} (GGUF, offline)

The [{adapter}](https://huggingface.co/{adapter}) LoRA merged into `{base}` and converted to GGUF, so it runs on a
plain CPU with no internet: a laptop at a cooperative, an extension officer's PC, a recent phone.
Built and checked automatically by the project's release workflow (llama.cpp `{llama_tag}`).

| File | Quantization | Size | For |
| --- | --- | --- | --- |
{rows}

## Run it

Ollama:
```bash
ollama run hf.co/{repo}:{first}
```

llama.cpp:
```bash
llama-cli -hf {repo}:{first}
```

Start every request with `Task: <task_name>.` and the exact instruction used in training, with the reference data in
a `Context:` block: copy them from [prompts.md](https://huggingface.co/{adapter}/blob/main/prompts.md).
Benchmark results, limitations and the safety scorecard are in the [main model card](https://huggingface.co/{adapter}):
quantization can lower scores slightly; the Q8_0 file is the closest to the evaluated model.
"""


def portable_tokenizer_config(conf: dict) -> dict:
    """tokenizer_config.json readable by the older transformers that llama.cpp's converter installs.

    transformers 5 writes `extra_special_tokens` as a list (4.x expects a name -> token dict and crashes with
    "'list' object has no attribute 'keys'") and may name the class `TokenizersBackend` (unknown to 4.x).
    The tokens themselves are unchanged: the list becomes 4.x's `additional_special_tokens`.
    """
    out = dict(conf)
    extra = out.get("extra_special_tokens")
    if isinstance(extra, list):
        known = list(out.get("additional_special_tokens") or [])
        out["additional_special_tokens"] = known + [t for t in extra if t not in known]
        del out["extra_special_tokens"]
    if out.get("tokenizer_class") == "TokenizersBackend":
        out["tokenizer_class"] = "PreTrainedTokenizerFast"
    return out


def _fix_tokenizer_config(folder: Path) -> None:
    f = folder / "tokenizer_config.json"
    if f.exists():
        conf = json.loads(f.read_text(encoding="utf-8"))
        fixed = portable_tokenizer_config(conf)
        if fixed != conf:
            f.write_text(json.dumps(fixed, indent=2, ensure_ascii=False), encoding="utf-8")
            print("tokenizer_config.json rewritten in the transformers 4 format for llama.cpp's converter")


def _free_disk(path: Path) -> int:
    return shutil.disk_usage(path).free


def _memory() -> int:
    """RAM + swap in bytes (Linux)."""
    total = 0
    with open("/proc/meminfo") as f:
        for line in f:
            if line.startswith(("MemTotal:", "SwapTotal:")):
                total += int(line.split()[1]) * 1024
    return total


def _model_bytes(api, repo: str) -> int:
    info = api.model_info(repo, files_metadata=True)
    return sum(s.size or 0 for s in info.siblings if s.rfilename.endswith((".safetensors", ".bin")))


def merge(work: Path) -> None:
    import torch
    from huggingface_hub import HfApi
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    st = load_state()
    adapter, base, token = st["adapter"], st["base"], env("HF_TOKEN") or None
    work.mkdir(parents=True, exist_ok=True)
    problems = resource_problems(_model_bytes(HfApi(token=token), base), _free_disk(work), _memory())
    if problems:
        fail(f"The offline (GGUF) build of `{base}` does not fit on this GitHub runner: " + "; ".join(problems)
             + ". The rest of the release is not affected.")
    model = AutoModelForCausalLM.from_pretrained(base, torch_dtype=torch.bfloat16, low_cpu_mem_usage=True, token=token)
    model = PeftModel.from_pretrained(model, adapter, token=token).merge_and_unload()
    model.save_pretrained(work / "merged", safe_serialization=True, max_shard_size="2GB")
    try:  # the adapter repo carries the tokenizer (and chat template) used in training
        tok = AutoTokenizer.from_pretrained(adapter, token=token)
    except Exception:
        tok = AutoTokenizer.from_pretrained(base, token=token)
    tok.save_pretrained(work / "merged")
    _fix_tokenizer_config(work / "merged")
    del model
    cache = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub"
    shutil.rmtree(cache, ignore_errors=True)  # the downloaded base is no longer needed: frees its size on disk
    print(f"merged model written to {work / 'merged'}")


def convert(work: Path, llama: Path, python: str) -> None:
    slug = NAMES[project()]["slug"]
    _fix_tokenizer_config(work / "merged")  # also for a merged folder made by an older version of this script
    for cmd in convert_commands(llama, work, slug, python):
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL if "llama-quantize" in cmd[0] else None)
        if cmd[0] == python:
            shutil.rmtree(work / "merged")  # converted: free the disk before quantizing
    (work / f"{slug}-bf16.gguf").unlink()
    for q in QUANTS:
        print(f"{gguf_name(slug, q)}: {(work / gguf_name(slug, q)).stat().st_size / 1e9:.1f} GB")


def smoke(work: Path, llama: Path) -> None:
    """The smallest file must load and produce text: a broken conversion fails here, before anything is published."""
    slug = NAMES[project()]["slug"]
    f = work / gguf_name(slug, QUANTS[0])
    r = subprocess.run([str(llama / "build" / "bin" / "llama-simple"), "-m", str(f), "-n", "24", SMOKE_PROMPT],
                       capture_output=True, text=True, timeout=900)
    generated = r.stdout.split(SMOKE_PROMPT.strip(), 1)[-1].strip()
    if r.returncode or not generated:
        fail(f"The offline build {f.name} did not generate text (exit {r.returncode}):\n{r.stderr[-1500:]}")
    print(f"{f.name} answers: {generated[:200]!r}")


def publish(work: Path) -> None:
    from huggingface_hub import HfApi

    p = project()
    cfg, st, names = load_cfg(p), load_state(), NAMES[p]
    api = HfApi(token=env("HF_TOKEN"))
    repo = f"{st['hf_user']}/{names['gguf']}"
    sizes = {q: (work / gguf_name(names["slug"], q)).stat().st_size for q in QUANTS if (work / gguf_name(names["slug"], q)).exists()}
    if not sizes:
        fail(f"No GGUF file in {work}: run `convert` first.")
    (work / "README.md").write_text(readme(repo, st["adapter"], st["base"], names["slug"], names["title"],
                                           cfg.get("license", "apache-2.0"), sizes, env("LLAMA_TAG", "latest")), encoding="utf-8")
    api.create_repo(repo, exist_ok=True, private=False)
    api.upload_folder(folder_path=str(work), repo_id=repo, allow_patterns=["*.gguf", "README.md"],
                      commit_message="Offline build (GGUF) from the release workflow")
    api.update_repo_settings(repo, private=False)
    gh_summary(f"### Offline build published\n\n[{repo}](https://huggingface.co/{repo}): "
               + ", ".join(f"{q} {s / 1e9:.1f} GB" for q, s in sizes.items())
               + f"\n\nTry it: `ollama run hf.co/{repo}:{QUANTS[0]}`. The model card links it from the next publish.")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["merge", "convert", "smoke", "publish"])
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--llama", type=Path, help="llama.cpp checkout with build/bin (convert, smoke)")
    ap.add_argument("--convert-python", default=sys.executable, help="python with llama.cpp's converter requirements")
    a = ap.parse_args(argv)
    if a.step in ("convert", "smoke") and not a.llama:
        ap.error("--llama is required for convert and smoke")
    {"merge": lambda: merge(a.work), "convert": lambda: convert(a.work, a.llama, a.convert_python),
     "smoke": lambda: smoke(a.work, a.llama), "publish": lambda: publish(a.work)}[a.step]()


if __name__ == "__main__":
    main()
