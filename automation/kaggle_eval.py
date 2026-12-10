"""Step 2 of the automated release: run the benchmark on a free Kaggle GPU, without opening Kaggle.

  push   writes a public notebook (settings baked in) and starts it on a T4 GPU   (old Step 11, items 1-7)
  wait   polls until it finishes; on failure prints the cause and the fix. At GitHub's 6-hour job limit it starts
         a new run of the workflow (stage = publish) that keeps waiting, so a long Kaggle GPU queue needs nothing from you
  fetch  downloads results/ from the notebook output into results/

The notebook needs no Kaggle secret: the adapter was made public by automation.resolve and the repo is public.
It first runs 5 examples per task to time the GPU, then picks the largest test size that fits the time budget
(40 -> 25 -> 15 per task), and halves the batch size automatically on "CUDA out of memory".

Run: PROJECT=agro python -m automation.kaggle_eval push|wait|fetch
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from automation.common import ROOT, env, fail, gh_output, gh_summary, human_duration, load_state

INTRO = """# {title}: benchmark (base vs base + 3 examples vs adapted)

This notebook is started automatically by the GitHub workflow `release.yml` of [{repo}]({repo_url}) at commit `{sha}`.
It clones that exact commit, rebuilds the frozen test set, and compares three systems on the same prompts with greedy decoding:

* **Base**: `{base}`, adapter switched off
* **Base 3-shot**: the same model with 3 solved training examples in the prompt (a stronger baseline)
* **Adapted**: the same weights with the LoRA adapter [`{adapter}`](https://huggingface.co/{adapter}) trained with Adaption AutoScientist

A 5-examples-per-task trial run times the GPU first; the full run then uses the largest size that fits the time budget.
Outputs (predictions, scores, timing) are in `results/` in the Output tab."""

PARAMS = """PROJECT = {project!r}
BASE = {base!r}
ADAPTER = {adapter!r}
REPO = {repo_url!r}
COMMIT = {sha!r}
BUDGET_MIN = {budget}          # minutes of GPU time this notebook may use in total
CANDIDATES = (40, 25, 15)      # examples per (task, split), largest that fits the budget
FEWSHOT = 3
START_BATCH = {start_batch}    # halved automatically if the GPU runs out of memory"""

SETUP = """import json, os, shutil, subprocess, sys, time
from pathlib import Path
T0 = time.time()
# quiet logs: no download bars, no "unauthenticated requests" notice (the repos are public), less GPU fragmentation
os.environ.update(HF_HUB_DISABLE_PROGRESS_BARS='1', HF_HUB_VERBOSITY='error', TRANSFORMERS_VERBOSITY='error',
                  PYTORCH_CUDA_ALLOC_CONF='expandable_segments:True')
os.chdir('/kaggle/working')
if Path('kit').exists():
    shutil.rmtree('kit')
subprocess.run(['git', 'clone', '-q', REPO, 'kit'], check=True)
os.chdir('kit')
subprocess.run(['git', 'checkout', '-q', COMMIT], check=True)
# pip lists conflicts with Kaggle's preinstalled packages (litellm, gradio...) that this notebook does not use:
# show its output only if the install itself fails
pip = subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', '-U', 'transformers', 'peft', 'bitsandbytes',
                      'accelerate', 'huggingface_hub'], capture_output=True, text=True)
if pip.returncode:
    print(pip.stdout[-3000:], pip.stderr[-3000:])
    raise SystemExit('pip install failed')
print('libraries installed')
subprocess.run(['bash', 'scripts/build_all.sh'], check=True, stdout=subprocess.DEVNULL)
import torch
assert torch.cuda.is_available(), 'No GPU in this session: Kaggle GPU quota used up for the week, or the accelerator was not granted.'
print('GPU:', ', '.join(torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())))
test_file = f'data/build/{PROJECT}/test.jsonl'
tracked = subprocess.run(['git', 'ls-files', '--error-unmatch', test_file], capture_output=True).returncode == 0
if tracked:
    assert subprocess.run(['git', 'diff', '--quiet', '--', test_file]).returncode == 0, (
        f'the rebuilt {test_file} differs from the committed frozen copy')
    print('test set matches the committed frozen copy')
else:
    print('test set rebuilt from the seeded generators at this commit')"""

EVAL = """sys.path.insert(0, '.')
from src.common import read_jsonl
from src.eval.run_eval import sample

ALL = read_jsonl(test_file)
def n_rows(per_bucket):
    return len(sample(ALL, per_bucket))

def run_eval(per_bucket, out, batch):
    \"\"\"Runs src.eval.run_eval; on CUDA out-of-memory retries with half the batch size.
    Progress lines are shown live; an error traceback is held back and shown only if it is not a handled retry.\"\"\"
    while True:
        cmd = [sys.executable, '-m', 'src.eval.run_eval', '--test', test_file, '--adapter', ADAPTER, '--base', BASE,
               '--out', out, '--per-bucket', str(per_bucket), '--batch-size', str(batch), '--fewshot', str(FEWSHOT)]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        tail, in_error = [], False
        for line in p.stdout:
            in_error = in_error or line.startswith('Traceback')
            if not in_error:
                print(line, end='')
            tail = (tail + [line])[-200:]
        if p.wait() == 0:
            return batch
        text = ''.join(tail).lower()
        if 'out of memory' in text and batch > 1:
            batch //= 2
            print(f'(GPU memory full with this batch size: continuing with batch size {batch})')
            continue
        print(''.join(tail[-60:]))
        raise RuntimeError('run_eval failed (log above)')

os.makedirs('results/trial', exist_ok=True)
# batch 2 fits a 4B model on a 16 GB T4 with the long 3-shot prompts (batch 8 and 4 ran out of memory on 2026-12-09)
batch = run_eval(5, f'results/trial/{PROJECT}', START_BATCH)
trial = json.load(open(f'results/trial/{PROJECT}_timing.json'))
left = BUDGET_MIN * 60 - (time.time() - T0)
per_row = trial['gen_s'] / max(trial['rows'], 1)
choice = None
for n in CANDIDATES:
    est = trial['load_s'] + per_row * n_rows(n) * 1.15  # 15% margin
    print(f'{n} per task -> {n_rows(n)} examples, about {est / 60:.0f} min (budget left {left / 60:.0f} min)')
    if est <= left:
        choice = n
        break
choice = choice or CANDIDATES[-1]
print(f'\\nfull run: {choice} examples per task and split, batch size {batch}')
t_full = time.time()
batch = run_eval(choice, f'results/{PROJECT}', batch)
eval_s = time.time() - t_full
preds = [f'results/{PROJECT}_{m}.jsonl' for m in ('base', f'base{FEWSHOT}shot', 'adapted')]
subprocess.run([sys.executable, '-m', 'src.eval.score', '--pred', *preds, '--out', f'results/{PROJECT}'], check=True)
mins = round(eval_s / 60)
meta = {'per_bucket': choice, 'batch_size': batch, 'eval_seconds': round(eval_s),
        'eval_time': f'{mins} minutes' if mins < 90 else f'{mins // 60} h {mins % 60:02d} min',
        'gpu': torch.cuda.get_device_name(0), 'gpu_count': torch.cuda.device_count(), 'base': BASE, 'adapter': ADAPTER,
        'commit': COMMIT, 'examples': n_rows(choice), 'trial': trial}
json.dump(meta, open(f'results/{PROJECT}_meta.json', 'w'), indent=2)
print(json.dumps(meta, indent=2))"""

SHOW = """from IPython.display import Markdown
Markdown(open(f'results/{PROJECT}_results.md').read())"""

SAVE = """shutil.copytree('results', '/kaggle/working/results', dirs_exist_ok=True)
shutil.rmtree('/kaggle/working/kit', ignore_errors=True)   # keep the Output tab small: results only
print(sorted(os.listdir('/kaggle/working/results')))"""


def md(s):
    return {"cell_type": "markdown", "metadata": {}, "source": s}


def code(s):
    return {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [], "source": s}


def start_batch(base: str) -> int:
    """First batch size to try on a 16 GB T4 (the 3-shot prompts are long): measured, 8 and 4 ran out of memory
    with a 4B model. Smaller models start higher; out-of-memory still halves it automatically."""
    import re
    m = re.search(r"(\d+(?:\.\d+)?)\s*[bB]\b", base.split("/")[-1].replace("-", " "))
    size = float(m.group(1)) if m else 4.0
    return 8 if size <= 1.5 else 4 if size < 4 else 2


def notebook(st: dict, sha: str, budget: int) -> dict:
    repo = env("GITHUB_REPOSITORY", "ngounou-tp/nema-agro-adaptive")
    v = dict(title=st["kernel_title"], repo=repo, repo_url=f"https://github.com/{repo}", sha=sha, base=st["base"],
             adapter=st["adapter"], project=st["project"], budget=budget, start_batch=start_batch(st["base"]))
    cells = [md(INTRO.format(**v)), code(PARAMS.format(**v)), md("## Setup: exact commit, GPU check, test set"),
             code(SETUP), md("## Benchmark (trial run to size the full run, then full run and scoring)"), code(EVAL),
             md("## Results"), code(SHOW), code(SAVE)]
    for i, c in enumerate(cells):  # nbformat 4.5 wants an id on every cell (Kaggle warns otherwise)
        c["id"] = f"cell-{i}"
    return {"cells": cells, "nbformat": 4, "nbformat_minor": 5,
            "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                         "language_info": {"name": "python"}}}


def api():
    from automation.kaggle_auth import kaggle_api
    return kaggle_api()


PHONE_FIX = ("Phone verification: Kaggle allows GPU and Internet in notebooks only on phone-verified accounts. "
             "kaggle.com -> Settings -> Phone verification, then run the workflow again.")


def push_refused_message(kernel_id: str, account: str, status, said: str) -> str:
    """What to tell the user when Kaggle refuses to save the benchmark notebook."""
    owner = kernel_id.split("/", 1)[0]
    fixes = [PHONE_FIX,
             f"Owner: the notebook `{kernel_id}` must belong to the account of the credentials (`{account}`).",
             "Token rights: create a new token at kaggle.com -> Settings -> API -> Create New Token and store it in the "
             "`KAGGLE_API_TOKEN` secret."]
    if account and owner.lower() != account.lower():
        fixes.insert(0, f"The notebook id belongs to '{owner}', but the credentials are for '{account}'. Run the "
                        "workflow again from the start (stage = all) so automation.resolve rewrites the id.")
    lines = "\n".join(f"- {f}" for f in fixes)
    return (f"Kaggle refused to save the notebook `{kernel_id}` (HTTP {status}). "
            f"Kaggle says: {said or '(no explanation in the response)'}\n\n**Fix:** {fixes[0]}\n\nAll usual causes:\n{lines}")


def push():
    st = load_state()
    sha = env("GITHUB_SHA") or os.popen("git rev-parse HEAD").read().strip()
    budget = int(env("GPU_BUDGET_MIN", "180") or 180)
    folder = Path(tempfile.mkdtemp())
    (folder / "eval.ipynb").write_text(json.dumps(notebook(st, sha, budget), indent=1, ensure_ascii=False))
    (folder / "kernel-metadata.json").write_text(json.dumps({
        "id": st["kernel_id"], "title": st["kernel_title"], "code_file": "eval.ipynb", "language": "python",
        "kernel_type": "notebook", "is_private": False, "enable_gpu": True, "enable_tpu": False,
        "enable_internet": True, "machine_shape": "NvidiaTeslaT4", "dataset_sources": [], "competition_sources": [],
        "kernel_sources": [], "model_sources": [], "keywords": []}, indent=2))
    a = api()
    try:
        r = a.kernels_push(str(folder), None, "NvidiaTeslaT4")
    except Exception as e:
        from automation.kaggle_auth import http_details
        status, said = http_details(e)
        if status is None:
            raise
        print(f"Kaggle response body: {said}")
        fail(push_refused_message(st["kernel_id"], str(a.config_values.get("username", "")), status, said))
    err = getattr(r, "error", None)
    if err:
        hint = ""
        if "phone" in err.lower() or "verif" in err.lower():
            hint = "\n\n" + PHONE_FIX
        fail(f"Kaggle refused the notebook: {err}{hint}")
    gh_summary(f"### Benchmark started on Kaggle\n\nPublic notebook: {st['notebook_url']} (version {getattr(r, 'version_number', '?')}). "
               f"GPU budget {budget} minutes.")


def status(a, kernel):
    r = a.kernels_status(kernel)
    return str(r.status).split(".")[-1].lower().replace("_", ""), (r.failure_message or "")


HINTS = [
    ("out of memory", "Even batch size 1 ran out of GPU memory: choose a smaller base model, or retrain with a smaller one."),
    ("no gpu in this session", "Your weekly Kaggle GPU quota is used up (kaggle.com -> Settings shows the reset date). "
                               "Re-run later with a smaller gpu_budget_min, e.g. 90."),
    ("model type", "transformers does not know this base model yet. Check base_model is the official Hub id."),
    ("not a valid model identifier", "The base model or adapter id is wrong or private."),
    ("401", "A Hugging Face repo is private or gated: the adapter must be public and the base model not gated."),
]


def wait():
    st = load_state()
    a = api()
    deadline = time.time() + int(env("WAIT_MIN", "345")) * 60
    t0, last, errors = time.time(), "", 0
    while time.time() < deadline:
        try:
            s, msg = status(a, st["kernel_id"])
            errors = 0
        except Exception as e:  # transient API error, or no such notebook
            s, msg, errors = "unknown", str(e), errors + 1
            if errors >= 10:
                fail(f"Kaggle has not answered about the notebook `{st['kernel_id']}` for 10 minutes ({msg}). If it was "
                     "never started, run the workflow with **stage = all**.")
        if s != last:
            print(f"[{human_duration(time.time() - t0)}] notebook status: {s} {msg}", flush=True)
            last = s
        if s == "complete":
            gh_output(ready="true")
            gh_summary(f"Benchmark finished ({'already done' if time.time() - t0 < 120 else 'after ' + human_duration(time.time() - t0)}).")
            return
        if s in ("error", "cancelrequested", "cancelacknowledged"):
            log = ""
            try:
                log = a.kernels_logs(st["kernel_id"])[-6000:]
            except Exception:
                pass
            low = (log + msg).lower()
            hint = next((h for k, h in HINTS if k in low), "Open the notebook on Kaggle, read the last error, fix, and run the workflow again.")
            print(log)
            fail(f"The Kaggle benchmark notebook failed ({s}). {msg}\n\n**Likely fix:** {hint}\n\nNotebook: {st['notebook_url']}")
        time.sleep(60)
    # GitHub stops a job after 6 hours, Kaggle can queue a GPU notebook for hours: hand over to a new run
    attempt = int(env("ATTEMPT", "0") or 0)
    url = dispatch_continuation(attempt) if attempt < MAX_HANDOFFS else None
    if url:
        gh_output(ready="false")
        gh_summary(f"### Benchmark still {last or 'running'} on Kaggle: nothing to do\n\nThis run has reached GitHub's "
                   f"time limit, so it started a new run of this workflow (**stage = publish**, continuation "
                   f"{attempt + 1} of {MAX_HANDOFFS}). It keeps waiting for the notebook, then publishes: {url}\n\n"
                   f"Notebook: {st['notebook_url']}")
        return
    fail("Still running after the wait limit. Nothing is lost: when the notebook has finished on Kaggle, "
         "run the workflow again with **stage = publish** (it reuses this notebook's results).")


MAX_HANDOFFS = 3  # about 17 more hours of waiting; Kaggle stops a notebook after 12 hours of running anyway


def workflow_file(workflow_ref: str) -> str:
    """'owner/repo/.github/workflows/release.yml@refs/heads/main' -> 'release.yml'."""
    return workflow_ref.split("@", 1)[0].rsplit("/", 1)[-1] or "release.yml"


def continuation_inputs(environ, attempt: int) -> dict:
    """Same choices as this run, but stage = publish (the notebook is already started) and the next attempt number."""
    get = lambda k, d="": (environ.get(k) or d).strip()  # noqa: E731
    return {"stage": "publish", "project": get("PROJECT", "agro"), "winrate": get("WINRATE"),
            "base_model": get("BASE_MODEL"), "gpu_budget_min": get("GPU_BUDGET_MIN", "180"),
            "force_publish": get("FORCE_PUBLISH", "false") or "false", "attempt": str(attempt + 1)}


def dispatch_continuation(attempt: int) -> str | None:
    """Start the next run through the GitHub API; returns its Actions page, or None if GitHub refused."""
    import urllib.request
    repo, token = env("GITHUB_REPOSITORY"), env("GITHUB_TOKEN")
    if not (repo and token):
        return None
    wf = workflow_file(env("GITHUB_WORKFLOW_REF"))
    body = json.dumps({"ref": env("GITHUB_REF_NAME", "main"), "inputs": continuation_inputs(os.environ, attempt)}).encode()
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/actions/workflows/{wf}/dispatches", data=body,
                                 method="POST", headers={"Authorization": f"Bearer {token}",
                                                         "Accept": "application/vnd.github+json",
                                                         "X-GitHub-Api-Version": "2022-11-28"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            if r.status not in (200, 201, 204):
                return None
    except Exception as e:
        print(f"::warning::could not start the continuation run: {e}")
        return None
    return f"https://github.com/{repo}/actions/workflows/{wf}"


def fetch():
    st = load_state()
    a = api()
    s, msg = status(a, st["kernel_id"])
    if s != "complete":
        fail(f"The Kaggle notebook is not finished (status: {s} {msg}). Wait for it, or run stage=all to start it.")
    tmp = Path(tempfile.mkdtemp())
    a.kernels_output(st["kernel_id"], str(tmp), force=True, quiet=True)
    found = list(tmp.rglob(f"{st['project']}_results.md"))
    if not found:
        fail("The notebook finished but produced no results file. Open it on Kaggle and read the log: " + st["notebook_url"])
    src = found[0].parent
    dst = ROOT / "results"
    dst.mkdir(exist_ok=True)
    for f in src.glob(f"{st['project']}_*"):
        shutil.copy(f, dst / f.name)
    print("results:", sorted(p.name for p in dst.glob(f"{st['project']}_*")))


if __name__ == "__main__":
    {"push": push, "wait": wait, "fetch": fetch}[sys.argv[1]]()
