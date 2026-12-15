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

The training file (prepare(), src/previous_data.py) is:
  * the six structured tasks with exact labels: generators, train-only extras and the 2,147 rows run 1 trained on
    (scripts/build_all.sh);
  * the usable rows of run 1's augmented Adaptive Data dataset (31,000+ rows on the Adaption account);
  * the advisory rows Adaption generated for Cameroon from configs/advisory_prompt_<p>.txt (automation/advisory.py,
    workflow input "advisory").
Rows are left out when they are in the test set, name a held-out town, carry a damaged label, or (advisory rows)
break the advisory rules of src/advisory_quality.py. The launch stops if the result is smaller or less varied than the
earlier data, or fails a quality gate (size, advisory share, rejected rows, languages: configs/advisory_<p>.json).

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

from automation.common import ROOT, deadline as job_deadline, env, fail, gh_output, gh_summary, is_placeholder, load_cfg, project, save_cfg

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
    own = (f"nema-{p}-train-", f"nema-{p}-advisory-")  # files this workflow uploaded, data it generated itself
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


def prepare(p: str, c, strict: bool = False) -> dict:
    """Write training_file(p): the new rows + the usable previous rows + the advisory rows. Blocks when the result
    would be smaller or less varied than the previous data (src/previous_data.coverage) and, when `strict` (launch),
    when it fails a quality gate (src/previous_data.quality_gates)."""
    from automation.advisory import recorded_ids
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
    paths, advisory, columns = [], [], {}
    for d in chosen:
        path = ROOT / "data" / "build" / p / f"previous_{d.dataset_id}.jsonl"
        columns[d.dataset_id] = download_dataset(c, d.dataset_id, path)
        paths.append(str(path))
    for dataset_id in recorded_ids(p):
        path = ROOT / "data" / "build" / p / f"advisory_{dataset_id}.jsonl"
        columns[dataset_id] = download_dataset(c, dataset_id, path)
        advisory.append(str(path))
    from src.previous_data import load_quality
    quality = load_quality(p)
    if env("ADVISORY", "none") == "none":  # no advisory data asked for: its gates do not apply (the size floor does)
        quality = {**quality, "min_advisory_rows": 0, "language_targets": {}}
    prof = train_profile(p)
    if prof.get("min_total_rows") is not None:  # a rehearsal run trains on a sample on purpose
        quality = {**quality, "min_total_rows": prof["min_total_rows"]}
    report = merge_previous(p, paths, str(training_file(p)), advisory, quality, prof.get("rehearsal_per_task"))
    report.update(datasets_md=datasets_table(datasets, chosen), columns=columns)
    allow_smaller = env("ALLOW_SMALLER", "false") == "true"
    if report["coverage_problems"] and not allow_smaller:
        fail("The new training file would be smaller or less varied than the previous data:\n\n- "
             + "\n- ".join(report["coverage_problems"])
             + f"\n\nRows left out of the previous data, and why: {report['dropped'] or 'none'}.\n\n"
             + report["datasets_md"])
    gates = [g for g in report["gate_problems"] if not (allow_smaller and g.startswith("the training file has"))]
    if gates and strict:
        fail("The training file fails the quality checks (configs/advisory_" + p + ".json -> quality):\n\n- "
             + "\n- ".join(gates) + "\n\n" + composition_md(report))
    return report


def composition_md(r: dict) -> str:
    """What the training file is made of, for the run summary page."""
    if "advisory" not in r:
        return ""
    adv = r["advisory"]
    gen = adv["generated"]
    langs = ", ".join(f"{k} {v:.0%}" for k, v in adv["languages"].items()) or "-"
    topics = ", ".join(f"{k} {v}" for k, v in sorted(adv["topics"].items(), key=lambda kv: -kv[1])) or "-"
    lines = ["### Training file composition", "", "| | |", "|---|---|",
             f"| Rows | {r['final_rows']} |",
             "| By source | " + ", ".join(f"{k} {v}" for k, v in r["by_source"].items()) + " |",
             "| By task | " + ", ".join(f"{k.replace('agro_', '')} {v}" for k, v in r["by_task"].items()) + " |",
             f"| Advisory rows | {adv['rows']} ({adv['rows'] / max(r['final_rows'], 1):.0%} of the file; {adv['capped']} "
             f"left out by the share cap) |",
             f"| Advisory languages | {langs} |", f"| Advisory topics (keyword match) | {topics} |",
             f"| Generated advisory rows | {gen['rows']} made, {gen['kept']} kept; rejected: {gen['why'] or 'none'} |",
             f"| Earlier augmented rows | {r['previous_rows']} downloaded, {r['previous_kept']} kept; left out: "
             f"{r['dropped'] or 'none'} |"]
    if r.get("gate_problems"):
        lines += ["", "**Quality checks that stop the launch:**", "", *[f"- {g}" for g in r["gate_problems"]]]
    if r.get("gate_warnings"):
        lines += ["", "Warnings:", "", *[f"- {w}" for w in r["gate_warnings"]]]
    return "\n".join(lines)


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


def train_profile(p: str) -> dict:
    """The training profile of configs/train_<p>.json ("budget" or "full"; TRAIN_PROFILE overrides), {} without it."""
    path = ROOT / "configs" / f"train_{p}.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    name = env("TRAIN_PROFILE") or data.get("profile", "")
    if name not in data.get("profiles", {}):
        fail(f"Training profile `{name}` is not in `configs/train_{p}.json` (profiles: "
             + ", ".join(f"`{k}`" for k in data.get("profiles", {})) + ").")
    return {"name": name, **data["profiles"][name]}


def settings(cfg: dict, prof: dict | None = None) -> dict:
    """What the launch sends: the training profile (configs/train_<p>.json), and any value typed in the workflow
    form wins over it."""
    prof = prof or {}
    model = env("TRAIN_MODEL") or ("" if is_placeholder(cfg.get("base_model")) else cfg.get("base_model", "")) or DEFAULT_MODEL
    hp = {"learning_rate": float(env("LEARNING_RATE") or prof.get("learning_rate") or 1e-4),
          "n_epochs": float(env("EPOCHS") or prof.get("n_epochs") or 3),
          "train_on_inputs": False, "lr_scheduler_type": "cosine", "warmup_ratio": 0.05}
    s = {"model": model, "hyperparams": hp, "max_iterations": int(env("MAX_ITERATIONS") or prof.get("max_iterations") or 3),
         "target_win_rate": float(env("TARGET_WIN_RATE", "0.95"))}
    if prof.get("warm_start"):  # the API takes hf_repo and revision; the adapter's own LoRA shape is kept, so no lora_r
        s["warm_start"] = {k: prof["warm_start"][k] for k in ("hf_repo", "revision") if prof["warm_start"].get(k)}
    if prof.get("name"):
        s["profile"] = prof["name"]
    return s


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
    if s.get("profile"):
        ws = s.get("warm_start")
        lines.append(f"| Profile | `{s['profile']}` (configs/train_{p}.json)"
                     + (f"; continues from `{ws['hf_repo']}` at `{ws['revision'][:8]}`" if ws else "; from the base model")
                     + " |")
    if rep.get("tokens"):
        volume = rep["tokens"] * s["hyperparams"]["n_epochs"] * s["max_iterations"]
        lines.append(f"| Training volume | about {rep['tokens'] / 1e6:.1f} million tokens x {s['hyperparams']['n_epochs']:g} "
                     f"epochs x up to {s['max_iterations']} iterations = up to {volume / 1e6:.0f} million tokens (the run "
                     "that failed on credits: up to 190 million) |")
    for problem in rep.get("warm_start_problems") or []:
        lines.append(f"| **Warm start problem** | {problem} |")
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


def plan(strict: bool = False):
    p = project()
    cfg = load_cfg(p)
    s = settings(cfg, train_profile(p))
    file_report(seed_file(p))  # clear message if the build step did not run
    c = client()
    m = check_model(c, s["model"])
    print(f"model ok: {m.id} ({m.api_model_size or '?'}; methods {m.methods}; trains on reasoning traces: {m.train_with_reasoning})")
    pr = prepare(p, c, strict)
    rep = file_report(training_file(p))
    rep["composition"] = composition_record(pr)
    rep["tokens"] = pr.get("tokens_estimate")
    rep["warm_start_problems"] = warm_start_check(s)
    chart_training_file(p)
    prev = cfg.get("adaption_training") if cfg.get("adaption_training", {}).get("sha256") == rep["sha256"] else None
    gh_summary(plan_table(p, rep, s, prev) + "\n\n" + composition_md(pr) + previous_md(pr)
               + "\n\nNothing was spent. To train, run the **Train** workflow again with stage **launch**. It uses "
               "Adaption credits, roughly in proportion to the number of rows above times the iterations; the Adaption "
               "app shows the cost." + ("" if not pr.get("gate_problems") else
                                       " **The launch would stop now: see the quality checks above.**"))
    return rep, s, prev


def warm_start_check(s: dict) -> list[str]:
    """Read-only check of the warm-start checkpoint, for the plan (the launch prepares it)."""
    if not s.get("warm_start"):
        return []
    from huggingface_hub import HfApi
    from automation import warm_start
    ws = s["warm_start"]
    return warm_start.check(HfApi(token=env("HF_TOKEN") or None), ws["hf_repo"], ws["revision"])


def chart_training_file(p: str) -> None:
    """Charts and findings of the file about to be trained on (assets/training-data/), drawn before anything is
    uploaded. Turned on by the workflow (TRAINING_CHARTS=true); a failure only leaves the charts out."""
    if env("TRAINING_CHARTS", "false") != "true":
        return
    import subprocess
    r = subprocess.run([sys.executable, "-m", "src.analyze_dataset", "--project", p, "--file", str(training_file(p)),
                        "--out", str(ROOT / "assets" / "training-data")], cwd=ROOT)
    if r.returncode:
        print(f"::warning::the training-file charts failed (exit {r.returncode}); training goes on without them")


def composition_record(pr: dict) -> dict:
    """The measured make-up of the training file, kept with the run (the model card is written from it)."""
    if "advisory" not in pr:
        return {}
    adv = pr["advisory"]
    return {"rows": pr["final_rows"], "by_task": pr["by_task"], "by_source": pr["by_source"],
            "advisory_rows": adv["rows"], "advisory_languages": {k: round(v, 3) for k, v in adv["languages"].items()},
            "advisory_generated": adv["generated"]["rows"], "advisory_generated_kept": adv["generated"]["kept"],
            "earlier_augmented": pr["previous_rows"], "earlier_augmented_kept": pr["previous_kept"],
            "rehearsal": pr.get("rehearsal")}


def launch():
    p = project()
    rep, s, prev = plan(strict=True)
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
        err = getattr(status, "error_data", None)
        why = f": {err.message} (code {err.code or '-'})" if err is not None and err.message else ""
        fail(f"Adaption could not ingest the training file (dataset `{dataset_id}`, status "
             f"`{getattr(status, 'status', '?')}`){why}. Nothing was trained; the advisory data is kept, so a rerun with "
             "advisory = **reuse** does not pay for it again.")
    try:
        rec = c.autoscientist.recommend_hyperparams(dataset_id=dataset_id, model=s["model"])
        print("AutoScientist would have chosen:", rec)
    except Exception as e:  # information only
        print("could not read the recommended hyperparameters:", e)
    # a new attempt after a failed or cancelled run (or a forced retrain) needs a new key: the same key would hand back
    # the run that already ended instead of training again
    attempt = int(prev.get("attempt", 0)) + 1 if prev else 0
    key = idempotency_key(rep["sha256"], s) + (f":{attempt}" if attempt else "")
    # no column_mapping: a raw upload is stored under Adaption's own column names (the upload's mapping already said
    # which column is the prompt and which the completion); naming ours again is refused with a 400
    extra = {}
    if s.get("warm_start"):  # a branch of the adapter repo holding only the adapter files (automation/warm_start.py)
        from automation import warm_start
        ws = s["warm_start"]
        commit = warm_start.clean_revision(warm_start.hub(), ws["hf_repo"], ws["revision"])
        extra["warm_start"] = {"hf_repo": ws["hf_repo"], "revision": commit}
        print(f"warm start from {ws['hf_repo']} at {commit[:8]} (branch {warm_start.branch_name(ws['revision'])})")
    run = c.autoscientist.create(dataset_id=dataset_id, model=s["model"], training_method="instruction",
                                 data_format="chat", hyperparams=s["hyperparams"], max_iterations=s["max_iterations"],
                                 target_win_rate=s["target_win_rate"], idempotency_key=key, **extra)
    record(p, run_id=run.id, dataset_id=dataset_id, sha256=rep["sha256"], status=run.status, settings=s,
           composition=rep.get("composition", {}), attempt=attempt,
           then_release=env("THEN_RELEASE", "true").lower() != "false")  # automation/sync.py respects it
    gh_output(run_id=run.id)
    gh_summary(f"AutoScientist run `{run.id}` started on `{run.model}` (dataset `{dataset_id}`).")
    return wait(run.id)


def wait(run_id: str = ""):
    p = project()
    run_id = run_id or env("RUN_ID") or load_cfg(p).get("adaption_training", {}).get("run_id", "")
    if not run_id:
        fail("No AutoScientist run to wait for: run the Train workflow with stage **launch** first.")
    c = client()
    deadline = job_deadline(float(env("WAIT_MIN", str(WAIT_MIN))))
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
        s = load_cfg(p).get("adaption_training", {}).get("settings", {})
        hp = s.get("hyperparams", {})
        fail(f"AutoScientist run `{run_id}` ended `{run.status}` after {run.iterations_completed:g} of "
             f"{run.max_iterations:g} iterations: {run.error or 'no error message'}. The previous model stays published."
             "\n\nOpen the run in the Adaption app for the reason. If the account ran out of credits, add credits or "
             f"train cheaper: the cost grows with rows x epochs x iterations (this run: "
             f"{hp.get('n_epochs', '?')} epochs, up to {s.get('max_iterations', '?')} iterations); lower **epochs** and "
             "**max_iterations** in the workflow form. Run again with advisory = **reuse**: the advisory data and the "
             "uploaded training file are reused, and the new attempt gets a new key.")
    return finish(p, run_id, run)


COMPOSITION_STEP = "Training file"
INVENT_STEP = "Invent (advisory data)"


def warm_start_text(comp: dict, s: dict | None) -> str:
    ws, reh = (s or {}).get("warm_start"), comp.get("rehearsal")
    if not ws:
        return ""
    return (f" Training continued from the released adapter `{ws['hf_repo']}` (revision {ws['revision'][:8]}) for "
            f"{(s or {}).get('hyperparams', {}).get('n_epochs', '?'):g} epoch(s): the new advisory rows plus "
            + (f"{reh['per_task']} rehearsal rows per structured task, sampled from the complete {reh['complete_file_rows']}"
               "-row file." if reh else "the structured rows."))


def training_steps_rows(comp: dict, advisory: dict, s: dict | None = None) -> list[list[str]]:
    """The model card's rows for the training file of the run that succeeded, from what was measured at launch."""
    if not comp:
        return []
    six = sum(v for k, v in comp["by_task"].items() if k != "advisory")
    langs = ", ".join(f"{k} {v:.0%}" for k, v in comp.get("advisory_languages", {}).items())
    rows = [[COMPOSITION_STEP, "this repo (src/previous_data.py, measured at launch)",
             f"{comp['rows']} rows: {six} structured rows with exact labels and {comp['advisory_rows']} advisory rows "
             f"({langs or 'no language data'}). Of run 1's {comp['earlier_augmented']} augmented rows, "
             f"{comp['earlier_augmented_kept']} passed the checks (test-set overlap, held-out towns, damaged labels, "
             "advisory rules in src/advisory_quality.py)." + warm_start_text(comp, s)]]
    if comp.get("advisory_generated"):
        parts = advisory.get("parts", {})
        rows.append([INVENT_STEP, "Adaptive Data",
                     f"Farm advice for Cameroon generated from {advisory.get('prompt_file', 'the advisory brief')}, one "
                     f"request per language ({', '.join(f'{k} {v.get('rows_requested')}' for k, v in parts.items())} rows "
                     f"requested, domain {', '.join(advisory.get('domains', []))}): {comp['advisory_generated']} rows "
                     f"made, {comp['advisory_generated_kept']} passed the advisory checks."])
    return rows


def how_made_text(comp: dict, advisory: dict, s: dict | None = None) -> str:
    """The dataset card's "how it was made", for the training file of the run that succeeded (measured at launch)."""
    six = sum(v for k, v in comp["by_task"].items() if k != "advisory")
    steps = [
        "Python generators (src/generators/) produced messages and tables with exact labels in fr/en/pcm.",
        "A test set was split off and frozen before any upload (15% random + held-out templates, towns, items + red "
        "team); extra training-only rows were generated with new seeds afterwards, so the test set never changed."]
    if comp.get("advisory_generated"):
        steps.append(f"Free-text advice for Cameroon was generated by Adaption Adaptive Data from "
                     f"{advisory.get('prompt_file', 'a written brief')}, one request per language (French, English, "
                     "Pidgin).")
    steps += [
        "Every row was checked before training (src/previous_data.py, src/advisory_quality.py): rows overlapping the "
        "test set, naming a held-out town or carrying a damaged label were removed, and advisory rows had to be "
        f"on-topic, short, plain text and free of invented chemical doses. Of run 1's {comp['earlier_augmented']} "
        f"augmented rows, {comp['earlier_augmented_kept']} passed.",
        f"The training file: {comp['rows']} rows, {six} structured rows with exact labels and {comp['advisory_rows']} "
        "advisory rows." + warm_start_text(comp, s)]
    return "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))


def finish(p: str, run_id: str, run=None):
    rec = record(p, run_id=run_id, status="succeeded")
    cfg = load_cfg(p)
    comp = rec.get("composition", {})
    new_rows = training_steps_rows(comp, cfg.get("advisory_data", {}), rec.get("settings"))
    if new_rows:
        names = {r[0] for r in new_rows}
        cfg["training_steps"] = [r for r in cfg.get("training_steps", []) if r[0] not in names] + new_rows
        cfg["how_made"] = how_made_text(comp, cfg.get("advisory_data", {}), rec.get("settings"))
        save_cfg(p, cfg)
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
