"""Second AutoScientist training run on the improved training file, from GitHub Actions (workflow "Train").

    python -m automation.train plan     free: checks the training file and the model, shows what would be launched
    python -m automation.train launch   SPENDS ADAPTION CREDITS: uploads the file, starts AutoScientist, waits
    python -m automation.train wait     waits for the run already started (used when GitHub's 6-hour limit is hit)

What changed since the first run (measured on the Kaggle benchmark, see results/agro_results.md):
  * arithmetic answers carry their worked steps in a <think> block (src/generators/reasoning.py): unit prices were
    20% right, ledgers 47%, mostly from multiplying and dividing large numbers in one go;
  * more arithmetic practice and harder pesticide questions, training only (build_dataset "train_only");
  * a learning rate suited to LoRA (1e-4; the first run used 1e-5 and stopped after 1 of 3 iterations) and loss on
    the answers only (the prompts are long reference tables: learning to repeat them is wasted capacity).

The file is uploaded as-is ("raw"), not through Adaptive Data: rewriting would risk changing the worked numbers.
After the run succeeds, its id is saved in configs/project_<p>.json and `release` starts the Release workflow (stage
all): it copies the new adapter to Hugging Face, benchmarks it on Kaggle and republishes everything.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time

from automation.common import ROOT, env, fail, gh_output, gh_summary, is_placeholder, load_cfg, project, save_cfg

DEFAULT_MODEL = "Qwen/Qwen3-4B-Base"
WAIT_MIN = 330


def training_file(p: str):
    return ROOT / "data" / "build" / p / "adaption_seed.jsonl"


def file_report(path) -> dict:
    """Rows, rows with worked steps, per-task counts and the file's sha256 (the launch is keyed on it)."""
    if not path.exists():
        fail(f"`{path.relative_to(ROOT)}` is missing: the workflow builds it with `bash scripts/build_all.sh` first.")
    data = path.read_bytes()
    rows = [json.loads(l) for l in data.decode("utf-8").splitlines() if l.strip()]
    bad = [i for i, r in enumerate(rows, 1) if not (r.get("prompt") and r.get("completion"))]
    if bad:
        fail(f"{len(bad)} rows of the training file have no prompt or completion (first: line {bad[0]}).")
    tasks: dict[str, int] = {}
    for r in rows:
        tasks[r.get("task", "?")] = tasks.get(r.get("task", "?"), 0) + 1
    return {"rows": len(rows), "with_steps": sum(r["completion"].startswith("<think>") for r in rows),
            "tasks": dict(sorted(tasks.items())), "sha256": hashlib.sha256(data).hexdigest()}


def settings(cfg: dict) -> dict:
    """What the launch sends. Every value can be changed from the workflow form."""
    model = env("TRAIN_MODEL") or ("" if is_placeholder(cfg.get("base_model")) else cfg.get("base_model", "")) or DEFAULT_MODEL
    hp = {"learning_rate": float(env("LEARNING_RATE", "1e-4")), "n_epochs": float(env("EPOCHS", "3")),
          "train_on_inputs": False, "lr_scheduler_type": "cosine", "warmup_ratio": 0.05}
    return {"model": model, "hyperparams": hp, "max_iterations": int(env("MAX_ITERATIONS", "3")),
            "target_win_rate": float(env("TARGET_WIN_RATE", "0.95"))}


def idempotency_key(sha: str, s: dict) -> str:
    """Same file + same settings = same key: pressing the button twice never starts (and bills) two runs."""
    return hashlib.sha256((sha + json.dumps(s, sort_keys=True)).encode()).hexdigest()[:40]


def client():
    if not env("ADAPTION_API_KEY"):
        fail("The `ADAPTION_API_KEY` secret is missing: Adaption app -> Settings -> API keys -> create one, then GitHub "
             "repo -> Settings -> Secrets and variables -> Actions -> New repository secret `ADAPTION_API_KEY`.")
    from adaption import Adaption
    return Adaption()


def check_model(c, model: str):
    models = c.autoscientist.list_models().models
    found = next((m for m in models if m.id == model), None)
    if not found:
        fail(f"AutoScientist does not offer `{model}`. Available: " + ", ".join(f"`{m.id}`" for m in models)
             + ".\n\nRun the workflow again and type one of them in the **model** box.")
    return found


def plan_table(p: str, rep: dict, s: dict, previous: dict | None) -> str:
    hp = ", ".join(f"{k}={v}" for k, v in s["hyperparams"].items())
    lines = [f"### Training plan ({p})", "", "| | |", "|---|---|",
             f"| Training file | `data/build/{p}/adaption_seed.jsonl`: {rep['rows']} rows, {rep['with_steps']} with worked steps |",
             "| Rows per task | " + ", ".join(f"{t.replace('agro_', '')} {n}" for t, n in rep["tasks"].items()) + " |",
             f"| Base model | `{s['model']}` |", f"| Hyperparameters | {hp} |",
             f"| Iterations | up to {s['max_iterations']}, stop early at a {s['target_win_rate']:.0%} win rate |"]
    if previous:
        lines.append(f"| Already launched with this file | run `{previous.get('run_id')}` ({previous.get('status')}) |")
    return "\n".join(lines)


def record(p: str, **kv) -> dict:
    cfg = load_cfg(p)
    cfg["adaption_training"] = {**cfg.get("adaption_training", {}), **kv}
    if kv.get("status") == "succeeded":
        cfg["adaption_run_id"] = kv.get("run_id") or cfg["adaption_training"].get("run_id")
    save_cfg(p, cfg)
    return cfg["adaption_training"]


def plan():
    p = project()
    cfg = load_cfg(p)
    rep, s = file_report(training_file(p)), settings(cfg)
    prev = cfg.get("adaption_training") if cfg.get("adaption_training", {}).get("sha256") == rep["sha256"] else None
    if env("ADAPTION_API_KEY"):
        m = check_model(client(), s["model"])
        print(f"model ok: {m.id} ({m.api_model_size or '?'}; methods {m.methods}; trains on reasoning traces: {m.train_with_reasoning})")
    gh_summary(plan_table(p, rep, s, prev) + "\n\nNothing was spent. To train, run the **Train** workflow again with "
               "stage **launch** (it uses Adaption credits; the cost is shown in the Adaption app).")
    return rep, s, prev


def launch():
    p = project()
    rep, s, prev = plan()
    if prev and prev.get("status") in ("pending", "running", "succeeded") and env("FORCE_RETRAIN", "false") != "true":
        if prev["status"] == "succeeded":
            gh_summary(f"This exact training file was already trained: run `{prev['run_id']}`. Nothing launched. "
                       "(Tick **force_retrain** to train it again anyway.)")
            gh_output(state="already", run_id=prev["run_id"])
            return prev["run_id"]
        return wait(prev["run_id"])
    c = client()
    print("uploading the training file (raw: prompt -> completion) ...")
    up = c.datasets.upload_file(training_file(p), name=f"nema-{p}-train-{rep['sha256'][:8]}", processing_mode="raw",
                                column_mapping={"prompt": "prompt", "completion": "completion"})
    dataset_id = up.dataset_id
    status = c.datasets.wait_for_completion(dataset_id, timeout=1800)
    if getattr(status, "status", "") != "succeeded":
        fail(f"Adaption could not ingest the training file (dataset `{dataset_id}`, status `{getattr(status, 'status', '?')}`).")
    try:
        rec = c.autoscientist.recommend_hyperparams(dataset_id=dataset_id, model=s["model"])
        print("AutoScientist would have chosen:", rec)
    except Exception as e:  # information only
        print("could not read the recommended hyperparameters:", e)
    run = c.autoscientist.create(dataset_id=dataset_id, model=s["model"], training_method="instruction",
                                 data_format="chat", column_mapping={"prompt": "prompt", "completion": "completion"},
                                 hyperparams=s["hyperparams"], max_iterations=s["max_iterations"],
                                 target_win_rate=s["target_win_rate"],
                                 idempotency_key=idempotency_key(rep["sha256"], s))
    record(p, run_id=run.id, dataset_id=dataset_id, sha256=rep["sha256"], status=run.status, settings=s)
    gh_output(run_id=run.id)
    gh_summary(f"AutoScientist run `{run.id}` started on `{run.model}` (dataset `{dataset_id}`).")
    return wait(run.id)


def wait(run_id: str = ""):
    p = project()
    run_id = run_id or env("RUN_ID") or load_cfg(p).get("adaption_training", {}).get("run_id", "")
    if not run_id:
        fail("No AutoScientist run to wait for: run the Train workflow with stage **launch** first.")
    c = client()
    deadline = time.time() + float(env("WAIT_MIN", str(WAIT_MIN))) * 60
    last = None
    while True:
        run = c.autoscientist.get(run_id)
        line = f"{run.status}: {run.iterations_completed:g}/{run.max_iterations:g} iterations, best win rate {run.best_win_rate}"
        if line != last:
            print(time.strftime("%H:%M"), line)
            last = line
        if run.status in ("succeeded", "failed", "cancelled"):
            break
        if time.time() > deadline:
            record(p, status=run.status)
            gh_output(state="running")
            # the run id travels as an input: the new run checks out the repo as it is NOW, before this job saves it
            url = dispatch("train.yml", {"stage": "wait", "project": p, "run_id": run_id,
                                         "then_release": env("THEN_RELEASE", "true")})
            gh_summary(f"Run `{run_id}` is still training ({line}). "
                       + (f"A new run of this workflow continues waiting: {url}" if url else
                          "Run the **Train** workflow again with stage **wait** to keep waiting."))
            return None
        time.sleep(120)
    record(p, run_id=run_id, status=run.status)
    if run.status != "succeeded":
        fail(f"AutoScientist run `{run_id}` ended `{run.status}`: {run.error or 'no error message'}. "
             "Open it in the Adaption app for details; the previous model stays published.")
    return finish(p, run_id, run)


def finish(p: str, run_id: str, run=None):
    record(p, run_id=run_id, status="succeeded")
    gh_output(state="succeeded", run_id=run_id)
    won = f", best win rate {run.best_win_rate:.0%}" if run is not None and run.best_win_rate is not None else ""
    gh_summary(f"### Training finished\n\nAutoScientist run `{run_id}` succeeded{won}. "
               f"Its id is saved in `configs/project_{p}.json`.")
    return run_id


def release():
    """Start Release (stage all). A separate step, run after the run id is committed: Release checks out the repo
    as it is when it starts, and must see the id to copy the new adapter."""
    p = project()
    url = dispatch("release.yml", {"stage": "all", "project": p})
    gh_summary(f"The **Release** workflow has been started: it copies the new adapter to Hugging Face, benchmarks it "
               f"on Kaggle and republishes the pages ({url})." if url else
               "Now run the **Release** workflow with stage **all**: it copies the new adapter and benchmarks it.")


def dispatch(workflow: str, inputs: dict) -> str | None:
    """Start a workflow through the GitHub API (needs `actions: write`); its Actions page, or None."""
    import urllib.request
    repo, token = env("GITHUB_REPOSITORY"), env("GITHUB_TOKEN")
    if not (repo and token):
        return None
    body = json.dumps({"ref": env("GITHUB_REF_NAME", "main"), "inputs": inputs}).encode()
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/dispatches",
                                 data=body, method="POST",
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                          "X-GitHub-Api-Version": "2022-11-28"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            if r.status not in (200, 201, 204):
                return None
    except Exception as e:
        print(f"::warning::could not start {workflow}: {e}")
        return None
    return f"https://github.com/{repo}/actions/workflows/{workflow}"


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "plan"
    commands = {"plan": plan, "launch": launch, "wait": wait, "release": release}
    if cmd not in commands:
        sys.exit("usage: python -m automation.train " + "|".join(commands))
    os.environ.setdefault("PROJECT", "agro")
    commands[cmd]()
