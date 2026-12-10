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

Nothing the previous model learned from is dropped: the training file keeps the 2,147 rows run 1 trained on
(scripts/build_all.sh) and every usable row of the augmented Adaptive Data dataset on the Adaption account (31,000+
rows, downloaded here by prepare()). The launch stops if the result is smaller or less varied than that data, in
total, per task, per language or per task + language (src/previous_data.py). Rows are left out only when they are in
the test set, name a held-out town, or carry a damaged label.

The file is uploaded as-is ("raw"), not through Adaptive Data again: rewriting would risk changing the worked numbers.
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


def seed_file(p: str):
    """Built by scripts/build_all.sh: generated rows (with worked steps) + the rows run 1 trained on."""
    return ROOT / "data" / "build" / p / "adaption_seed.jsonl"


def training_file(p: str):
    """What is uploaded: seed_file + every usable row of the augmented Adaptive Data dataset (prepare())."""
    return ROOT / "data" / "build" / p / "train_upload.jsonl"


def list_datasets(c, limit=1000) -> list:
    out = []
    for d in c.datasets.list(limit=100):  # the SDK follows the pages itself
        out.append(d)
        if len(out) >= limit:
            break
    return out


def last_trained_dataset(c, datasets, p: str) -> str:
    """Dataset of the newest succeeded AutoScientist run that did not train on a file this workflow uploaded
    (run 1: 'cameroon_agro_marketplace_ner (augmented)', 31,023 rows)."""
    own = {d.dataset_id for d in datasets if (d.name or "").startswith(f"nema-{p}-train-")}
    try:
        runs = [r for r in c.autoscientist.list(limit=50) if r.status == "succeeded" and r.dataset_id
                and r.dataset_id not in own]
    except Exception as e:
        print("could not list AutoScientist runs:", e)
        return ""
    runs.sort(key=lambda r: str(r.completed_at or r.created_at), reverse=True)
    return trained_version(datasets, runs[0]) if runs else ""


def trained_version(datasets, run) -> str:
    """The API links a run to the dataset it was started from (run 1: the 2,147-row 'cameroon_agro_marketplace_ner'),
    but training used that dataset's newest augmented version existing at the start of the run (the app shows run 1
    under the 31,023-row '... (augmented)' of 12/02, not the 31,919-row one of 12/01)."""
    base = next((d for d in datasets if d.dataset_id == run.dataset_id), None)
    if base is None:
        return run.dataset_id
    end = getattr(run, "completed_at", None) or run.created_at  # run 1 started 12/01, ended after the 12/02 version
    versions = [d for d in datasets if d.name == f"{base.name} (augmented)" and d.status == "succeeded"
                and str(d.created_at) <= str(end)]
    return max(versions, key=lambda d: str(d.created_at)).dataset_id if versions else run.dataset_id


def pick_previous(datasets, p: str, wanted: list[str]) -> list:
    """The augmented dataset(s) to keep: the ids typed in the form (or, from prepare(), the dataset the last
    AutoScientist run trained on), else the largest finished dataset on the account (never one this workflow
    uploaded itself)."""
    if wanted:
        found = [d for d in datasets if d.dataset_id in wanted]
        missing = sorted(set(wanted) - {d.dataset_id for d in found})
        if missing:
            fail("These Adaption datasets were not found on the account: " + ", ".join(f"`{m}`" for m in missing))
        return found
    own = f"nema-{p}-train-"
    usable = [d for d in datasets if d.status == "succeeded" and (d.row_count or 0) > 0
              and not (d.name or "").startswith(own)]
    return [max(usable, key=lambda d: d.row_count)] if usable else []


def datasets_table(datasets, chosen) -> str:
    ids = {d.dataset_id for d in chosen}
    rows = sorted(datasets, key=lambda d: d.row_count or 0, reverse=True)[:15]
    return "\n".join(["| Adaption dataset | Rows | Status | Created | Kept in training |", "|---|---|---|---|---|"]
                     + [f"| {d.name or '-'} (`{d.dataset_id}`) | {d.row_count or 0} | {d.status} | "
                        f"{str(d.created_at)[:10]} | {'**yes**' if d.dataset_id in ids else ''} |" for d in rows])


def download_dataset(c, dataset_id: str, path) -> list[str]:
    """jsonl download; returns the column names, shown on the summary page so you can check what was read."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with c.datasets.with_streaming_response.download(dataset_id, file_format="jsonl") as resp:
        resp.stream_to_file(path)
    with open(path, encoding="utf-8") as f:
        first = next((l for l in f if l.strip()), "{}")
    try:
        return sorted(json.loads(first))
    except ValueError:
        fail(f"The download of dataset `{dataset_id}` is not JSON lines (first line: {first[:200]!r}).")


def prepare(p: str, c) -> dict:
    """Write training_file(p): the new rows + every usable previous row. Blocks when the result would be smaller or
    less varied than the previous data (src/previous_data.coverage)."""
    from src.previous_data import main as merge_previous
    datasets = list_datasets(c)
    wanted = [x.strip() for x in env("PREVIOUS_DATASET_ID").split(",") if x.strip()]
    if not wanted:
        trained = last_trained_dataset(c, datasets, p)
        wanted = [trained] if trained and any(d.dataset_id == trained for d in datasets) else []
    chosen = pick_previous(datasets, p, wanted)
    minimum = int(env("MIN_PREVIOUS_ROWS", "0") or 0)
    if sum(d.row_count or 0 for d in chosen) < minimum:
        fail(f"No augmented dataset with at least {minimum} rows on the Adaption account.\n\n{datasets_table(datasets, chosen)}"
             "\n\nType its id in the **previous_dataset_id** box (several: comma-separated) and run again.")
    paths, columns = [], {}
    for d in chosen:
        path = ROOT / "data" / "build" / p / f"previous_{d.dataset_id}.jsonl"
        columns[d.dataset_id] = download_dataset(c, d.dataset_id, path)
        paths.append(str(path))
    if paths:
        report = merge_previous(p, paths, str(training_file(p)))
    else:
        training_file(p).write_bytes(seed_file(p).read_bytes())
        report = {"previous_rows": 0, "previous_kept": 0, "dropped": {}, "coverage_problems": []}
    report.update(datasets_md=datasets_table(datasets, chosen), columns=columns)
    if report["coverage_problems"] and env("ALLOW_SMALLER", "false") != "true":
        fail("The new training file would be smaller or less varied than the previous data:\n\n- "
             + "\n- ".join(report["coverage_problems"])
             + f"\n\nRows left out of the previous data, and why: {report['dropped'] or 'none'}.\n\n"
             + report["datasets_md"])
    return report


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


def previous_md(pr: dict) -> str:
    if not pr:
        return ""
    cols = "; ".join(f"`{k}`: {', '.join(v)}" for k, v in pr.get("columns", {}).items())
    return ("\n\n### Previous data kept\n\n" + pr.get("datasets_md", "") + "\n\n"
            f"Augmented rows downloaded: {pr['previous_rows']}; kept {pr['previous_kept']} "
            f"(already in the file: {pr.get('already_in_file', 0)}; left out: {pr['dropped'] or 'none'}). "
            f"Columns read: {cols or '-'}. Size and variety check against the previous data: "
            + ("**passed**" if not pr["coverage_problems"] else "failed: " + "; ".join(pr["coverage_problems"])))


def plan_table(p: str, rep: dict, s: dict, previous: dict | None) -> str:
    hp = ", ".join(f"{k}={v}" for k, v in s["hyperparams"].items())
    lines = [f"### Training plan ({p})", "", "| | |", "|---|---|",
             f"| Training file | `data/build/{p}/train_upload.jsonl`: {rep['rows']} rows, {rep['with_steps']} with worked steps |",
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
    s = settings(cfg)
    file_report(seed_file(p))  # clear message if the build step did not run
    c = client()
    m = check_model(c, s["model"])
    print(f"model ok: {m.id} ({m.api_model_size or '?'}; methods {m.methods}; trains on reasoning traces: {m.train_with_reasoning})")
    pr = prepare(p, c)
    rep = file_report(training_file(p))
    prev = cfg.get("adaption_training") if cfg.get("adaption_training", {}).get("sha256") == rep["sha256"] else None
    gh_summary(plan_table(p, rep, s, prev) + previous_md(pr) + "\n\nNothing was spent. To train, run the **Train** "
               "workflow again with stage **launch**. It uses Adaption credits, roughly in proportion to the number of "
               "rows above times the iterations; the Adaption app shows the cost.")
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
    name = f"nema-{p}-train-{rep['sha256'][:8]}"
    # same file already uploaded (e.g. a launch that stopped after the upload): reuse it, do not upload twice
    dataset_id = next((d.dataset_id for d in list_datasets(c) if d.name == name and d.status == "succeeded"), "")
    if dataset_id:
        print(f"reusing the training file already uploaded: dataset {dataset_id}")
    else:
        print("uploading the training file (raw: prompt -> completion) ...")
        dataset_id = c.datasets.upload_file(training_file(p), name=name, processing_mode="raw",
                                            column_mapping={"prompt": "prompt", "completion": "completion"}).dataset_id
    status = c.datasets.wait_for_completion(dataset_id, timeout=1800)
    if getattr(status, "status", "") != "succeeded":
        fail(f"Adaption could not ingest the training file (dataset `{dataset_id}`, status `{getattr(status, 'status', '?')}`).")
    try:
        rec = c.autoscientist.recommend_hyperparams(dataset_id=dataset_id, model=s["model"])
        print("AutoScientist would have chosen:", rec)
    except Exception as e:  # information only
        print("could not read the recommended hyperparameters:", e)
    # no column_mapping: a raw upload is stored under Adaption's own column names (the upload's mapping already said
    # which column is the prompt and which the completion); naming ours again is refused with a 400
    run = c.autoscientist.create(dataset_id=dataset_id, model=s["model"], training_method="instruction",
                                 data_format="chat", hyperparams=s["hyperparams"], max_iterations=s["max_iterations"],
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
            url = dispatch("train.yml", {"stage": "wait", "run_id": run_id, "then_release": env("THEN_RELEASE", "true")})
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
