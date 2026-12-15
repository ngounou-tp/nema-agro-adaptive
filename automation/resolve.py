"""Release settings, resolved from the accounts instead of typed by hand.

- Hugging Face user        <- from HF_TOKEN (whoami)
- Kaggle user              <- the account of KAGGLE_API_TOKEN, or the KAGGLE_USERNAME secret with a legacy key
- AutoScientist facts      <- Adaption API (latest succeeded run, or ADAPTION_RUN_ID): base model, win rate,
                              iterations, LoRA settings, training dataset id
- Adapter on Hugging Face  <- copied from Adaption if it is not there yet, then made public
                              so the Kaggle GPU notebook can load it without any secret
- Base model id            <- input > config > AutoScientist > adapter_config.json, checked on the Hub
- Dataset licence          <- strictest licence among configs/project_<p>.json "sources"
Writes configs/project_<p>.json (only fields that are placeholders or derived) and results/release_state.json.

Run: PROJECT=agro python -m automation.resolve
"""
from __future__ import annotations

import glob
import json
import re
import tempfile
from pathlib import Path

from automation.checkpoint_archive import extract_checkpoint
from automation.common import (NAMES, env, fail, gh_output, gh_summary, is_placeholder, load_cfg, project,
                               save_cfg, save_state)
from automation.kaggle_auth import kaggle_api
from automation.training_record import lineage_rows, merge_evidence

# --------------------------------------------------------------------------------------- licences
# rank: higher = stricter. A dataset built from several sources takes the strictest one.
LICENCE_RULES = [  # (regex on the lower-cased licence text, rank, HF id, Kaggle name)
    (r"\bnd\b|no ?deriv", 9, None, None),  # NoDerivatives: you may not publish derived data at all
    (r"nc.?sa|non.?commercial.?share", 5, "cc-by-nc-sa-4.0", "CC-BY-NC-SA-4.0"),
    (r"\bnc\b|non.?commercial", 4, "cc-by-nc-4.0", "CC-BY-NC-4.0"),
    (r"by.?sa|share.?alike|odbl", 3, "cc-by-sa-4.0", "CC-BY-SA-4.0"),
    (r"cc.?by|attribution|odc.?by|apache|mit|bsd|open government|etalab|licence ouverte|open licen", 1,
     "cc-by-4.0", "CC-BY-4.0"),
    (r"cc0|public domain|domaine public|own work|this repo|pddl", 0, "cc-by-4.0", "CC-BY-4.0"),
]


def licence_rank(text: str):
    t = (text or "").lower()
    for rx, rank, hf, kg in LICENCE_RULES:
        if re.search(rx, t):
            return rank, hf, kg
    return None


def dataset_licence(sources):
    """Returns (hf_id, kaggle_name, problems)."""
    worst, problems = (0, "cc-by-4.0", "CC-BY-4.0"), []
    for row in sources:
        name, lic = row[0], row[2] if len(row) > 2 else ""
        if is_placeholder(lic) or is_placeholder(name):
            continue  # reported by check_release as a TODO
        r = licence_rank(lic)
        if r is None:
            problems.append(f"licence not recognised for '{name}': '{lic}' (write e.g. CC BY 4.0, CC BY-SA 4.0, CC0, Apache 2.0)")
        elif r[0] == 9:
            problems.append(f"'{name}' is NoDerivatives ({lic}): its content cannot be republished in a dataset; remove it")
        elif r[0] > worst[0]:
            worst = r
    return worst[1], worst[2], problems


# --------------------------------------------------------------------------------------- Adaption
def adaption_client():
    if not env("ADAPTION_API_KEY"):
        return None
    try:
        from adaption import Adaption
        return Adaption()
    except Exception as e:  # never block the release on this optional source
        print("Adaption client unavailable:", e)
        return None


def find_run(client, run_id: str):
    if not client:
        return None
    try:
        if run_id:
            return client.autoscientist.get(run_id)
        runs = [r for r in client.autoscientist.list(limit=50) if r.status == "succeeded"]
        runs.sort(key=lambda r: r.completed_at or r.created_at, reverse=True)
        if runs:
            print(f"using the latest succeeded AutoScientist run: {runs[0].id} ({runs[0].model})")
        return runs[0] if runs else None
    except Exception as e:
        print("could not read AutoScientist runs:", e)
        return None


def dataset_lineage(client, dataset_id: str, limit=8) -> list[dict]:
    """Facts from the Adaption API: how the training dataset was made, oldest first (uploaded -> adapted -> ...)."""
    records = []
    seen = set()
    while client and dataset_id and dataset_id not in seen and len(records) < limit:
        seen.add(dataset_id)
        try:
            d = client.datasets.get(dataset_id)
        except Exception as e:
            print("could not read dataset", dataset_id, e)
            break
        ev = d.evaluation_summary
        records.append({"kind": d.kind or "dataset", "name": d.name or d.dataset_id, "rows": d.row_count,
                        "grade_before": getattr(ev, "grade_before", None), "grade_after": getattr(ev, "grade_after", None),
                        "improvement": getattr(ev, "improvement_percent", None)})
        dataset_id = d.source_dataset_id
    return list(reversed(records))


def copy_weights_from_adaption(client, run, repo_id: str, api) -> None:
    """Copies the AutoScientist adapter from Adaption to Hugging Face, on the GitHub runner (CPU is enough)."""
    if not (client and run and getattr(run, "download_available", False)):
        fail(f"The adapter `{repo_id}` is not on Hugging Face yet, and it cannot be copied automatically.\n\n"
             "Either add the `ADAPTION_API_KEY` secret (GitHub repo -> Settings -> Secrets and variables -> Actions) "
             "so the workflow copies the weights from your finished AutoScientist run, or upload them yourself "
             "(Adaption app -> your model -> Weights export, then huggingface.co -> New model -> Upload files) "
             f"under the name `{repo_id}`. Then run the workflow again.")
    print("downloading the best checkpoint from Adaption ...")
    with tempfile.TemporaryDirectory() as work_dir:
        tmp = Path(work_dir)
        archive = tmp / "best-checkpoint"
        with client.autoscientist.with_streaming_response.download(run.id) as resp:
            status = getattr(resp, "status_code", None)
            headers = getattr(resp, "headers", {})
            content_type = headers.get("content-type", "unknown")
            resp.stream_to_file(archive)
        if status is not None and status >= 400:
            fail(f"Adaption returned HTTP {status} while downloading run {run.id} "
                 f"(content-type: {content_type}). Check that the run's weights export is available.")
        try:
            extract_checkpoint(archive, tmp / "x")
        except (OSError, EOFError, ValueError) as e:  # ArchiveError is a ValueError
            size = archive.stat().st_size
            fail(f"Adaption's weights download for run {run.id} is not a usable checkpoint archive "
                 f"({size} bytes, content-type: {content_type}; {e}). Check the run's weights export or "
                 "download it from the Adaption app and upload the adapter manually.")
        cfgs = glob.glob(str(tmp / "x" / "**" / "adapter_config.json"), recursive=True)
        if not cfgs:
            fail("The Adaption download has no adapter_config.json (full-weights run?). Upload the adapter to Hugging Face by hand.")
        api.create_repo(repo_id, repo_type="model", exist_ok=True)
        api.upload_folder(folder_path=str(Path(cfgs[0]).parent), repo_id=repo_id,
                          commit_message=f"LoRA adapter from Adaption AutoScientist run {run.id}")
        print("adapter uploaded to", repo_id)


def adapter_has_run(api, repo_id: str, run_id: str) -> bool:
    """True when the adapter repo already holds the weights of AutoScientist run `run_id` (copy_weights_from_adaption
    names the run in its commit message)."""
    try:
        return any(run_id in (c.title or "") for c in api.list_repo_commits(repo_id))
    except Exception as e:
        print("could not read the adapter's history:", e)
        return True  # unknown: keep what is published rather than overwrite it blindly


def needs_copy(repo_exists: bool, chosen_run_id: str, has_run) -> bool:
    """Copy the weights when the adapter is not on Hugging Face, or when a run was chosen explicitly (the Train
    workflow saves its run in the config; ADAPTION_RUN_ID) and the adapter does not hold it yet. `has_run` is only
    called when needed (it reads the repo's history)."""
    if not repo_exists:
        return True
    return bool(chosen_run_id) and not has_run()


def published_gguf(api, repo: str) -> str:
    """`repo` when the release workflow's gguf job has already put GGUF files there, else "" (no link in the card)."""
    try:
        return repo if any(f.endswith(".gguf") for f in api.list_repo_files(repo)) else ""
    except Exception:  # not created yet
        return ""


# --------------------------------------------------------------------------------------- base model
# Adaption trains on its own copies of some bases (togethercomputer/Llama-4-Scout-17B-16E-Instruct_bnb_4bit_t): the
# suffix is dropped to find the official model on the Hub
TRAINING_COPY_SUFFIXES = ("_bnb_4bit_t", "_bnb_4bit", "-bnb-4bit")
# above this size the base does not fit the free Kaggle T4 benchmark (2 x 16 GB), the GGUF build or the Space
MAX_BENCHMARK_PARAMS = 9e9


def official_name(model_id: str) -> str:
    name = (model_id or "").strip()
    for suffix in TRAINING_COPY_SUFFIXES:
        name = name.split(suffix)[0]
    return name


def base_params(api, base: str) -> float | None:
    """Parameter count of the base model from the Hub's safetensors metadata, else read from its name (17B-16E ->
    a mixture of 16 experts of 17B active parameters, counted as more than the limit). None when unknown."""
    try:
        info = api.model_info(base)
        total = getattr(getattr(info, "safetensors", None), "total", None)
        if total:
            return float(total)
    except Exception:  # noqa: BLE001 - gated or offline: fall back to the name
        pass
    m = re.search(r"(\d+(?:\.\d+)?)B(?:-(\d+)E)?", base.split("/")[-1], re.I)
    if not m:
        return None
    return float(m.group(1)) * 1e9 * (int(m.group(2)) if m.group(2) else 1)


def base_gguf(api, base: str, cfg: dict) -> str:
    """A public GGUF repo of the base (configs -> base_gguf_repo, else unsloth's), '' when there is none."""
    from automation.gguf_lora import GGUF_REPO
    for repo in (cfg.get("base_gguf_repo"), GGUF_REPO.get(base), f"unsloth/{base.split('/')[-1]}-GGUF"):
        if not repo:
            continue
        try:
            if any(f.endswith(".gguf") for f in api.list_repo_files(repo)):
                return repo
        except Exception:  # noqa: BLE001 - no such repo
            continue
    return ""


def hosted_gap(client, cfg: dict, base: str) -> str:
    """'' when Adaption's inference API serves both the base and the trained model (configs -> hosted_model,
    hosted_base_model), else what is missing."""
    if not cfg.get("hosted_model"):
        return "no `hosted_model` in the config (the trained model's id on Adaption)"
    if client is None:
        return "no ADAPTION_API_KEY"
    try:
        ids = set()
        for kind in ("hosted", None):
            listing = client.models.list(type=kind) if kind else client.models.list()
            ids |= {m.id for m in (getattr(listing, "data", None) or list(listing))}
    except Exception as e:  # noqa: BLE001
        return f"Adaption's model list could not be read ({e})"
    name = base.split("/")[-1].lower()
    base_ok = cfg.get("hosted_base_model") in ids or any(name in i.lower() and not i.lower().startswith("adaption_")
                                                         for i in ids)
    missing = ([] if base_ok else [f"the base `{base}`"]) + ([] if cfg["hosted_model"] in ids else
                                                              [f"the trained model `{cfg['hosted_model']}`"])
    return ("Adaption's inference API does not serve " + " nor ".join(missing)) if missing else ""


def fix_adapter_base(api, repo: str, adapter_cfg: dict, base: str) -> None:
    """An adapter copied from Adaption can name Adaption's training copy as its base, which is not on the Hub: PEFT
    could not load it. Its adapter_config.json is given the official base instead."""
    named = adapter_cfg.get("base_model_name_or_path", "")
    if not named or named == base or official_name(named).split("/")[-1] != base.split("/")[-1]:
        return
    fixed = {**adapter_cfg, "base_model_name_or_path": base}
    api.upload_file(path_or_fileobj=json.dumps(fixed, indent=2).encode(), path_in_repo="adapter_config.json",
                    repo_id=repo, commit_message=f"adapter_config.json: base model {base} (was Adaption's copy {named})")
    print(f"adapter_config.json now names {base} (was {named})")


def resolve_base(api, candidates):
    """First candidate that exists on the Hub. Adaption sometimes records an internal id (togethercomputer/...):
    then the same model name is tried under its official organisation."""
    tried = []
    for c in candidates:
        if not c or is_placeholder(c):
            continue
        c = official_name(c.strip().split()[0])
        options = [c]
        name = c.split("/")[-1]
        if not c.startswith(("Qwen/", "google/", "meta-llama/", "mistralai/", "microsoft/")):
            fam = name.lower()
            org = ("Qwen" if fam.startswith("qwen") else "google" if fam.startswith("gemma") else
                   "meta-llama" if fam.startswith(("llama", "meta-llama")) else "mistralai" if fam.startswith(("mistral", "ministral")) else
                   "microsoft" if fam.startswith("phi") else None)
            if org:
                options.append(f"{org}/{name}")
        for o in options:
            tried.append(o)
            try:
                api.model_info(o)
                return o
            except Exception:
                continue
    fail("Could not find the base model on Hugging Face (tried: " + ", ".join(tried or ["nothing"]) + ").\n\n"
         "Run the workflow again and type the official id in the **base_model** box, e.g. `Qwen/Qwen3.5-9B` "
         "(the model you chose in AutoScientist).")


def main():
    p = project()
    cfg = load_cfg(p)
    names = NAMES[p]
    token = env("HF_TOKEN")
    if not token:
        fail("The `HF_TOKEN` secret is missing. huggingface.co -> Settings -> Access Tokens -> New token (type **Write**), "
             "then GitHub repo -> Settings -> Secrets and variables -> Actions -> New repository secret `HF_TOKEN`.")
    if not (env("KAGGLE_API_TOKEN") or (env("KAGGLE_USERNAME") and env("KAGGLE_KEY"))):
        fail("Kaggle secrets are missing. Set either `KAGGLE_API_TOKEN` (kaggle.com -> Settings -> API -> Create New "
             "Token; starts with KGAT_) or `KAGGLE_USERNAME` + `KAGGLE_KEY` (the username and key of an older kaggle.json).")
    kaggle_api()  # fail now, with the fix, rather than as a bare 401 later in the run
    kaggle_user = env("KAGGLE_USERNAME")  # with a token, kaggle_api() has set it to the token's account

    from huggingface_hub import HfApi, hf_hub_download
    api = HfApi(token=token)
    hf_user = api.whoami()["name"]

    client = adaption_client()
    chosen = env("ADAPTION_RUN_ID") or (cfg.get("adaption_run_id") or "")  # the Train workflow saves its run there
    run = find_run(client, chosen)

    # repos: keep a name you set yourself in the config, otherwise use the standard names
    adapter = cfg.get("hf_model_repo", "")
    adapter = f"{hf_user}/{names['slug']}-lora" if is_placeholder(adapter) else adapter
    if needs_copy(api.repo_exists(adapter), getattr(run, "id", "") if chosen else "",
                  lambda: adapter_has_run(api, adapter, run.id)):
        copy_weights_from_adaption(client, run, adapter, api)
    api.update_repo_settings(adapter, private=False)  # the GPU notebook loads it without a token; it is published anyway

    adapter_cfg = {}
    try:
        adapter_cfg = json.loads(Path(hf_hub_download(adapter, "adapter_config.json", token=token)).read_text())
    except Exception as e:
        fail(f"`{adapter}` has no adapter_config.json ({e}). It must contain the LoRA adapter files from Adaption's export.")

    # the chosen run's own model first: its adapter only works on the base it was trained on
    run_model = getattr(run, "model", None) if chosen else None
    base = resolve_base(api, [env("BASE_MODEL"), run_model, cfg.get("base_model"), getattr(run, "model", None),
                              adapter_cfg.get("base_model_name_or_path")])
    fix_adapter_base(api, adapter, adapter_cfg, base)
    params = base_params(api, base)
    # too big for the free T4: measured through Adaption's inference API when it serves both the base and the trained
    # model (the release check compares them), else published as not benchmarked
    # too big for PyTorch on the free T4: on llama.cpp in the Kaggle notebook when a public GGUF of the base exists,
    # else through Adaption's inference API when it serves both models, else published as not benchmarked
    benchmark, why_none, gguf_repo = "kaggle", "", ""
    if params is not None and params > MAX_BENCHMARK_PARAMS:
        gguf_repo = base_gguf(api, base, cfg)
        if gguf_repo:
            benchmark = "kaggle-gguf"
        else:
            why_none = hosted_gap(client, cfg, base)
            benchmark = "none" if why_none else "adaption"
        if why_none:
            print(f"::warning::not benchmarked: {why_none}")

    # the run's own figure first: a value saved in the config may belong to an earlier run
    winrate = env("WINRATE")
    if not winrate and run is not None and run.best_win_rate is not None:
        w = run.best_win_rate * 100 if run.best_win_rate <= 1 else run.best_win_rate
        winrate = f"{w:.0f}%"
    # the config's figure only when no run was read: it may be an earlier run's (another model's) win rate
    if not winrate and run is None and not is_placeholder(cfg.get("autoscientist_winrate")):
        winrate = cfg["autoscientist_winrate"]
    if not winrate and run is not None:
        cfg["autoscientist_winrate"] = "REPLACE: the win rate of run " + run.id  # the cards ask for it, never reuse

    hf_lic, kaggle_lic, lic_problems = dataset_licence(cfg.get("sources", []))
    kernel_slug = f"{names['slug']}-eval"
    cfg.update({
        "hf_user": hf_user, "kaggle_user": kaggle_user, "base_model": base, "hf_model_repo": adapter,
        "hf_dataset_repo": cfg["hf_dataset_repo"] if not is_placeholder(cfg.get("hf_dataset_repo")) else f"{hf_user}/{names['slug']}-dataset",
        "kaggle_model_handle": f"{kaggle_user}/{names['slug']}/transformers/lora-v1",
        "kaggle_dataset_handle": f"{kaggle_user}/{names['slug']}-dataset",
        "kaggle_notebook_url": f"https://www.kaggle.com/code/{kaggle_user}/{kernel_slug}",
        "github_repo": f"https://github.com/{env('GITHUB_REPOSITORY', 'ngounou-tp/nema-agro-adaptive')}",
        "data_license": hf_lic,
        "data_license_kaggle": kaggle_lic,
    })
    if winrate:
        cfg["autoscientist_winrate"] = winrate
    # the offline build is only linked when this release builds one (a base that fits the free hardware)
    cfg["hf_gguf_repo"] = published_gguf(api, f"{hf_user}/{names['gguf']}") if benchmark == "kaggle" else ""

    # AutoScientist row of the training table: facts from the API when you have not written it yourself
    if run is not None:
        hp = run.best_hyperparams
        bits = [f"base `{base}`", f"{run.iterations_completed:g} of {run.max_iterations:g} training iterations"]
        if run.best_win_rate is not None:
            bits.append(f"best checkpoint won {winrate} of head-to-head comparisons against the base")
        if hp:
            hpb = [f"{k}={getattr(hp, k)}" for k in ("training_type", "lora_r", "lora_alpha", "learning_rate", "n_epochs")
                   if getattr(hp, k, None) is not None]
            bits.append("best hyperparameters: " + ", ".join(hpb))
        auto_row = "; ".join(bits) + f" (run {run.id})"
        steps = [r for r in cfg.get("training_steps", []) if r[0] != "Adaptive Data log"]  # old single-row format
        # replace a placeholder, or a row this script wrote for an earlier run ("... (run <id>)"); keep your own text
        steps = [[r[0], r[1], auto_row] if r[0].lower().startswith("autoscientist")
                 and (is_placeholder(r[2]) or re.search(r"\(run [^)\s]+\)$", str(r[2]))) else r
                 for r in steps]
        cfg["training_steps"] = merge_evidence(steps, lineage_rows(dataset_lineage(client, run.dataset_id)))

    save_cfg(p, cfg)
    state = {"project": p, "hf_user": hf_user, "kaggle_user": kaggle_user, "adapter": adapter, "base": base,
             "kernel_id": f"{kaggle_user}/{kernel_slug}", "kernel_title": f"{names['title']} eval",
             "notebook_url": cfg["kaggle_notebook_url"], "adaption_run_id": getattr(run, "id", ""),
             "adaption_dataset_id": getattr(run, "dataset_id", "") or "", "winrate": winrate,
             "licence_problems": lic_problems, "benchmark": benchmark, "base_params": params, "base_gguf_repo": gguf_repo}
    save_state(state)
    gh_output(kernel_id=state["kernel_id"], adapter=adapter, base=base, hf_user=hf_user, benchmark=benchmark)
    gh_summary("### Settings resolved automatically\n\n"
               f"| | |\n|---|---|\n| Hugging Face user | `{hf_user}` |\n| Kaggle user | `{kaggle_user}` |\n"
               f"| Adapter (now public) | [{adapter}](https://huggingface.co/{adapter}) |\n| Base model | `{base}` |\n"
               f"| AutoScientist run | `{state['adaption_run_id'] or 'not read (no ADAPTION_API_KEY)'}` |\n"
               f"| AutoScientist win rate | {winrate or '**missing**: type it in the workflow form, or add ADAPTION_API_KEY'} |\n"
               f"| Dataset licence | `{hf_lic}` (strictest of your sources) |\n"
               f"| Kaggle notebook | {cfg['kaggle_notebook_url']} |\n"
               "| Benchmark | " + ("Kaggle T4" if benchmark == "kaggle" else
                                   f"Kaggle T4 on llama.cpp (base GGUF from `{gguf_repo}`): the base of about "
                                   f"{params / 1e9:.0f}B parameters does not fit the T4 in PyTorch; no GGUF build or Space"
                                   if benchmark == "kaggle-gguf" else
                                   f"Adaption's inference API (`{cfg['hosted_model']}`): the base of about "
                                   f"{params / 1e9:.0f}B parameters does not fit the free Kaggle T4; no GGUF or Space"
                                   if benchmark == "adaption" else
                                   f"**none**: a base of about {params / 1e9:.0f}B parameters does not fit the free "
                                   f"Kaggle T4, the GGUF build or the Space, and {why_none}; the cards say the model is "
                                   "not benchmarked")
               + " |")
    for prob in lic_problems:
        print("::warning::" + prob)


if __name__ == "__main__":
    main()
