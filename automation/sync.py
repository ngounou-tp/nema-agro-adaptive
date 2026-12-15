"""Pick up AutoScientist runs started in the Adaption app, so publishing follows by itself (workflow "Sync from Adaption").

    python -m automation.sync           checks the account's runs; records a new one in configs/project_<p>.json
    python -m automation.sync release   starts the Release workflow for the run recorded (after the record is committed)

Every 30 minutes the workflow looks for the newest AutoScientist run created after the published one:
  * still training: it is noted (status, iterations) and checked again at the next tick;
  * succeeded: it is recorded as the run to publish (id, dataset, settings, win rate), then Release (stage all) is
    started: benchmark on Kaggle, cards, Hugging Face and Kaggle pages, live demo;
  * failed or cancelled: it is noted, nothing is published.
Nothing is released twice: a run that Release has already published, or is publishing now, is left alone, and a run
that ended less than GRACE_MIN minutes ago is left to the Train workflow, which releases the runs it launched itself.
Runs launched with "then_release" unticked are never released by the sync either.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

from automation.common import env, gh_output, gh_summary, load_cfg, load_state, project, save_cfg

GRACE_MIN = 15
ACTIVE = ("pending", "running")


def _time(v) -> datetime:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(str(v).replace("Z", "+00:00")) if v else datetime.min.replace(tzinfo=timezone.utc)


def newest_run(runs, published):
    """The run to look at among those created after the published one: the newest that succeeded (a failed attempt
    after it must not hide it), else the newest of any status, to report on it. None when there is none."""
    after = _time(getattr(published, "created_at", None)) if published is not None else None
    newer = [r for r in runs if r.id != getattr(published, "id", None) and (after is None or _time(r.created_at) > after)]
    done = [r for r in newer if r.status == "succeeded"]
    pool = done or newer
    return max(pool, key=lambda r: _time(r.created_at)) if pool else None


def chosen_run(c, runs, run_id: str, dataset: str):
    """The run named in the workflow form: by id, or the newest succeeded run trained on `dataset` (id or name)."""
    from automation.common import fail
    if run_id:
        run = next((r for r in runs if r.id == run_id), None) or c.autoscientist.get(run_id)
        return run
    names: dict[str, str] = {}
    chains: dict[str, set] = {}
    for r in runs:
        if r.status == "succeeded" and r.dataset_id and r.dataset_id not in chains:
            chains[r.dataset_id] = lineage(c, r.dataset_id, names)
    # a run started in the app trains on an augmented dataset it makes itself: it matches the dataset it came from too
    matches = [r for r in runs if r.status == "succeeded" and dataset in chains.get(r.dataset_id, set())]
    if not matches:
        fail(f"No succeeded AutoScientist run trained on the dataset `{dataset}` or on a dataset made from it. Runs "
             "that succeeded: " + (", ".join(f"`{r.id}` on `{names.get(r.dataset_id) or r.dataset_id}`" for r in runs
                                            if r.status == "succeeded") or "none"))
    return max(matches, key=lambda r: _time(r.created_at))


def lineage(c, dataset_id: str, names: dict, limit: int = 8) -> set:
    """Ids and names of a dataset and of the datasets it was made from (source_dataset_id), up to `limit` steps."""
    out, seen = set(), set()
    while dataset_id and dataset_id not in seen and len(seen) < limit:
        seen.add(dataset_id)
        out.add(dataset_id)
        try:
            d = c.datasets.get(dataset_id)
        except Exception:  # noqa: BLE001 - the id still matches
            break
        name = getattr(d, "name", "") or ""
        names.setdefault(dataset_id, name)
        if name:
            out.add(name)
        dataset_id = getattr(d, "source_dataset_id", None)
    return out


def request_file() -> dict:
    """`run_id:` / `dataset:` lines of configs/sync_request.txt (pushing that file runs the sync at once)."""
    from automation.common import ROOT
    path = ROOT / "configs" / "sync_request.txt"
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition(":")
            if key.strip() in ("run_id", "dataset") and value.strip():
                out[key.strip()] = value.strip()
    return out


def clear_request() -> None:
    """Once its run is recorded, the request is cleared, so later runs are found again as usual."""
    from automation.common import ROOT
    path = ROOT / "configs" / "sync_request.txt"
    if path.exists():
        lines = [l for l in path.read_text(encoding="utf-8").splitlines()
                 if l.partition(":")[0].strip() not in ("run_id", "dataset")]
        path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def release_busy() -> bool:
    """True when a Release run is queued or running (GitHub API): starting another would publish twice."""
    import urllib.request
    repo, token = env("GITHUB_REPOSITORY"), env("GITHUB_TOKEN")
    if not (repo and token):
        return False
    for status in ("queued", "in_progress"):
        req = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/actions/workflows/release.yml/runs?status={status}&per_page=5",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                if json.loads(r.read()).get("total_count", 0):
                    return True
        except Exception as e:  # noqa: BLE001 - unknown means "do not start another"
            print(f"::warning::could not read the Release runs ({e}); not starting Release this time")
            return True
    return False


def record_app_run(p: str, run, dataset) -> None:
    """The run becomes the one to publish; the card says what is known about a run started in the app."""
    from automation import train
    hp = getattr(run, "best_hyperparams", None)
    settings = {"model": run.model, "max_iterations": run.max_iterations,
                "hyperparams": hp.model_dump(exclude_none=True) if hp is not None and hasattr(hp, "model_dump") else {}}
    cfg = load_cfg(p)
    if cfg.get("adaption_training", {}).get("run_id") != run.id:  # a run of the Train workflow keeps its own record
        cfg["adaption_training"] = {"run_id": run.id, "dataset_id": run.dataset_id, "status": run.status,
                                    "settings": settings, "source": "Adaption app"}
        name = getattr(dataset, "name", None) or run.dataset_id
        rows = getattr(dataset, "row_count", None)
        step = [train.COMPOSITION_STEP, "Adaption app (read from the API by automation/sync.py)",
                f"AutoScientist run {run.id[:8]} was started in the Adaption app on the dataset '{name}'"
                + (f" ({rows} rows)" if rows else "") + "; the dataset card's analysis describes what it holds."]
        cfg["training_steps"] = [r for r in cfg.get("training_steps", [])
                                 if r[0] not in (train.COMPOSITION_STEP, train.INVENT_STEP)] + [step]
        cfg["how_made"] = (
            "1. Python generators (src/generators/) produced messages and tables with exact labels in fr/en/pcm.\n"
            "2. A test set was split off and frozen before any upload (15% random + held-out templates, towns, items + "
            "red team).\n"
            f"3. The model was trained in the Adaption app (AutoScientist run {run.id[:8]}) on the dataset '{name}'; "
            "the Analysis section below is measured on that dataset.")
        save_cfg(p, cfg)
    train.finish(p, run.id, run)


def main():
    p = project()
    from automation.train import client
    c = client()
    cfg = load_cfg(p)
    published_id = load_state().get("adaption_run_id") or cfg.get("adaption_run_id", "")
    runs = list(c.autoscientist.list(limit=50))
    published = next((r for r in runs if r.id == published_id), None)
    req = request_file()
    run_id, dataset = env("SYNC_RUN_ID") or req.get("run_id", ""), env("SYNC_DATASET") or req.get("dataset", "")
    named = run_id or dataset
    run = chosen_run(c, runs, run_id, dataset) if named else newest_run(runs, published)
    if run is not None and run.id == published_id:
        gh_summary(f"Run `{run.id}` is the one already published.")
        gh_output(release="false")
        return
    if run is None:
        gh_summary(f"No AutoScientist run newer than the published one (`{published_id or '-'}`).")
        gh_output(release="false")
        return
    seen = cfg.setdefault("synced_runs", {})
    line = f"run `{run.id}` ({run.status}, {run.iterations_completed:g}/{run.max_iterations:g} iterations, " \
           f"best win rate {run.best_win_rate})"
    if run.status in ACTIVE:
        seen[run.id] = run.status
        save_cfg(p, cfg)
        gh_summary(f"AutoScientist {line} is training. Release starts when it succeeds.")
        gh_output(release="false")
        return
    if run.status != "succeeded":
        seen[run.id] = run.status
        save_cfg(p, cfg)
        gh_summary(f"AutoScientist {line} ended without a model: nothing to publish. Open it in the Adaption app for "
                   f"the reason ({run.error or 'no error message'}).")
        gh_output(release="false")
        return
    ended = _time(getattr(run, "completed_at", None) or run.created_at)
    if not named and (datetime.now(timezone.utc) - ended).total_seconds() < GRACE_MIN * 60:
        gh_summary(f"AutoScientist {line} just finished: waiting {GRACE_MIN} minutes so that a Train workflow that "
                   "launched it can release it itself.")
        gh_output(release="false")
        return
    rec = cfg.get("adaption_training", {})
    if rec.get("run_id") == run.id and str(rec.get("then_release", "true")).lower() == "false":
        gh_summary(f"AutoScientist {line} was launched with then_release unticked: not publishing it.")
        gh_output(release="false")
        return
    if seen.get(run.id) == "released":
        gh_summary(f"AutoScientist {line}: Release was already started for it.")
        gh_output(release="false")
        return
    if release_busy():
        gh_summary(f"AutoScientist {line} succeeded; a Release is already queued or running, so none is started now.")
        gh_output(release="false")
        return
    ds = None
    try:
        ds = c.datasets.get(run.dataset_id) if run.dataset_id else None
    except Exception as e:  # noqa: BLE001 - only the dataset's name and size are read
        print("could not read the run's dataset:", e)
    record_app_run(p, run, ds)
    clear_request()
    cfg = load_cfg(p)
    cfg.setdefault("synced_runs", {})[run.id] = "released"
    save_cfg(p, cfg)
    gh_summary(f"AutoScientist {line} succeeded: recorded in `configs/project_{p}.json`; Release starts next.")
    gh_output(release="true", run_id=run.id)


def release():
    from automation.train import release as start_release
    start_release()


if __name__ == "__main__":
    os.environ.setdefault("PROJECT", "agro")
    commands = {"check": main, "release": release}
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd not in commands:
        sys.exit("usage: python -m automation.sync [check|release]")
    commands[cmd]()
