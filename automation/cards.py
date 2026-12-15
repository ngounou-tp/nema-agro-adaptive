"""Model and dataset cards: filled from the results and checked before publishing.

Filled automatically: notebook address, how long the benchmark took, examples per task, AutoScientist win rate
(from automation.resolve), dataset licence, honest "measured weak spots" lines in Limitations, and the training
data actually used by AutoScientist (downloaded from Adaption and cleaned by src/merge_adapted.py when possible),
and the data analysis (charts + findings, src/analyze_dataset.py) shown in the dataset card.

Rows of configs/project_<p>.json -> "training_steps" and "sources" that still contain
REPLACE are claims nobody backed, so they are dropped from the cards (the run summary lists them; write the row
yourself to put it back). The training table is otherwise built from the Adaption API (automation/training_record.py).

Run: PROJECT=agro python -m automation.cards
"""
from __future__ import annotations

import csv
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from automation.common import ROOT, env, fail, gh_summary, is_placeholder, load_cfg, load_state, project, save_cfg
from automation.training_record import drop_unproven, pidgin_limitation
from src.common import BUILD

AUTO_TAG = "(measured on the benchmark)"
NOT_MEASURED_TAG = "(this release)"
ANALYSIS_STEP = "Analyse & visualise"


def adaption_training_data(p: str, dataset_id: str) -> None:
    """Publish what AutoScientist trained on, not just the seed: download it and drop damaged/leaking rows."""
    final = BUILD / p / "final_train.jsonl"
    if final.exists() or not (dataset_id and env("ADAPTION_API_KEY")):
        return
    try:
        from adaption import Adaption
        tmp = Path(tempfile.mkdtemp()) / "adapted.jsonl"
        with Adaption().datasets.with_streaming_response.download(dataset_id, file_format="jsonl") as resp:
            resp.stream_to_file(tmp)
        subprocess.run([sys.executable, "-m", "src.merge_adapted", "--project", p, "--inputs", str(tmp),
                        "--out", str(BUILD / p / "final_train")], check=True, cwd=ROOT)
        n = sum(1 for _ in open(final, encoding="utf-8"))
        if n < 50:  # wrong dataset or unexpected columns: fall back to the seed training file
            final.unlink()
            print(f"Adaption training data gave only {n} usable rows; publishing the seed train.jsonl instead")
    except Exception as e:
        print("could not download the training data from Adaption (publishing the seed train.jsonl):", e)


def run_analysis(p: str) -> None:
    """Charts and findings for the dataset card. A failure only leaves the Analysis section out, it never blocks."""
    stale = BUILD / p / "analysis" / "insights.md"
    stale.unlink(missing_ok=True)  # never publish an analysis of an older file
    r = subprocess.run([sys.executable, "-m", "src.analyze_dataset", "--project", p], cwd=ROOT)
    if r.returncode:
        print(f"::warning::dataset analysis failed (exit {r.returncode}); the dataset card goes out without its Analysis section")


def auto_fill_rows(cfg: dict) -> None:
    """Facts the repo already knows: the number of real messages, and the Forge documents from your licence log."""
    seeds = ROOT / "data" / "seeds" / "manual_listings.csv"
    n_real = 0
    if seeds.exists():
        with open(seeds, encoding="utf-8") as f:
            n_real = sum(1 for r in csv.DictReader(f) if (r.get("message") or "").strip() and not r["message"].startswith("EXAMPLE"))
    for row in cfg.get("training_steps", []):
        if row[0] == "Seed data" and "REPLACE real messages collected" in row[2]:
            row[2] = row[2].replace("REPLACE real messages collected",
                                    f"{n_real} real messages collected and anonymised (test_real split)" if n_real
                                    else "no real messages yet (all marketplace messages are synthetic)")
    log = ROOT / "data" / "build" / "docs" / "sources.csv"   # written by src/pdf_inventory.py, completed by hand
    if log.exists():
        with open(log, encoding="utf-8") as f:
            docs = [r for r in csv.DictReader(f) if (r.get("ok_to_publish") or "").strip().lower() in ("yes", "y", "oui")]
        if docs:
            fixed = [r for r in cfg.get("sources", []) if not any(is_placeholder(x) for x in r)]
            known = {r[0] for r in fixed}
            for d in docs:
                title = d.get("title") or d["file"]
                if title not in known:
                    fixed.append([title, ", ".join(x for x in (d.get("publisher"), d.get("year"), d.get("url")) if x),
                                  d.get("licence") or "REPLACE licence"])
            cfg["sources"] = fixed


def evidence_only(p: str, cfg: dict) -> list[str]:
    """Analysis row, Pidgin disclosure, then drop every row nobody backed. Returns notes for the run summary."""
    steps = [r for r in cfg.get("training_steps", []) if r[0] != ANALYSIS_STEP]
    insights = BUILD / p / "analysis" / "insights.md"
    if insights.exists():
        n_charts = len(list(insights.parent.glob("*.png")))
        n_findings = sum(1 for line in insights.read_text(encoding="utf-8").splitlines() if line.startswith("- "))
        row = [ANALYSIS_STEP, "this repo (src/analyze_dataset.py), every release",
               f"{n_charts} charts and {n_findings} data-backed findings: task and language balance, label balance, "
               "price gaps to WFP references, test-set make-up (dataset card, Analysis section)"]
        at = next((i for i, r in enumerate(steps) if r[0].lower().startswith("autoscientist")), len(steps))
        steps = steps[:at] + [row] + steps[at:]
    steps, dropped = drop_unproven(steps)
    cfg["training_steps"] = steps
    sources = cfg.get("sources", [])
    cfg["sources"] = [r for r in sources if not any(is_placeholder(x) for x in r)]
    n_src = len(sources) - len(cfg["sources"])

    lexicon = json.loads((ROOT / "data" / "lexicon" / "agro_lexicon.json").read_text(encoding="utf-8"))
    pcm = pidgin_limitation(lexicon.get("_pcm_native_speaker_review", {}))
    lim = [l for l in cfg.get("limitations", "").split("\n") if "Pidgin (pcm) forms were written" not in l]
    cfg["limitations"] = "\n".join(lim + ([pcm] if pcm else []))

    notes = []
    if dropped:
        notes.append("Not on the cards, because nothing proves them: training steps " + ", ".join(f"**{d}**" for d in dropped)
                     + f". If you did use them, write what you did in `configs/project_{p}.json` -> `training_steps`.")
    if n_src:
        notes.append(f"{n_src} unfilled `sources` row(s) left out. If you gave documents to Forge, list them there "
                     "(title, publisher + URL, licence): republishing needs their licence.")
    return notes


def checklist(p: str, cfg: dict, review: dict) -> tuple[list, list]:
    """Returns (items to fill in, automatic failures): the pre-publication checklist."""
    todos, bad = [], []
    if is_placeholder(cfg.get("autoscientist_winrate", "")):
        todos.append("AutoScientist win rate: type it in the workflow form (**winrate**), e.g. 68%, or add the ADAPTION_API_KEY secret")
    todos += load_state().get("licence_problems", [])

    rel = ROOT / "release" / p
    model = (rel / "model" / "README.md").read_text(encoding="utf-8")
    data = (rel / "dataset" / "README.md").read_text(encoding="utf-8")
    head = model.split("---")[1] if model.startswith("---") else ""
    for key in ("base_model:", "library_name: peft", "license:", "language:", "datasets:"):
        if key not in head:
            bad.append(f"model card header lacks `{key}`")
    for key in ("test_id", "test_ood", "src.eval.run_eval", "src.eval.score"):
        if key not in model:
            bad.append(f"model card lacks `{key}` (results by split / reproduce commands)")
    if (BUILD / p / "test.jsonl").exists() and '"test_real"' in (BUILD / p / "test.jsonl").read_text(encoding="utf-8") \
            and "test_real" not in model:
        bad.append("model card lacks the real-message (`test_real`) lines")
    if "Limitations" not in model or "label" not in model.lower() or "diagnos" not in model.lower():
        bad.append("Limitations must say triage is not a diagnosis and doses only come from labels")
    if "synthetic" not in data.lower():
        bad.append("dataset card must say the phone numbers are synthetic")
    if not (rel / "model" / "prompts.md").exists():
        bad.append("prompts.md is missing")
    return todos, bad


def main():
    p = project()
    cfg, st = load_cfg(p), load_state()
    meta_f, review_f = ROOT / "results" / f"{p}_meta.json", ROOT / "results" / f"{p}_review.json"
    measured = env("BENCHMARK", "kaggle") != "none"  # none: a base too big for the free benchmark (automation/resolve)
    if measured and (not meta_f.exists() or not review_f.exists()):
        fail("Benchmark results are missing: run the benchmark first (stage=all).")
    meta, review = (json.loads(meta_f.read_text()), json.loads(review_f.read_text())) if measured else ({}, {})

    if measured:
        cfg["eval_time"] = f"{meta['eval_time']} on {meta['gpu_count']} x {meta['gpu']}"
        cfg["per_bucket"] = meta["per_bucket"]
    cfg["kaggle_notebook_url"] = st.get("notebook_url", cfg.get("kaggle_notebook_url"))
    # honest reporting of weak tasks: replace the previous measured lines with today's
    lim = [l for l in cfg.get("limitations", "").split("\n") if AUTO_TAG not in l and NOT_MEASURED_TAG not in l]
    if not measured:
        lim.append(f"- Not benchmarked {NOT_MEASURED_TAG}: `{cfg['base_model']}` does not fit the free Kaggle T4 that "
                   "runs CamAgriBench, so this release has no benchmark score, offline (GGUF) build or live demo. The "
                   "win rate is AutoScientist's own evaluation against the base model.")
    for t in review.get("regressions", []):
        pt = review["per_task"][t]
        lim.append(f"- `{t}`: the adapted model scores {pt['adapted']:.0%} vs {pt['base']:.0%} for the base model "
                   f"({pt['metric']}) {AUTO_TAG}; do not rely on it for this task yet.")
    cfg["limitations"] = "\n".join(lim)
    # the published training file first, then the analysis of that file, then the evidence rows that cite it
    adaption_training_data(p, st.get("adaption_dataset_id", ""))
    run_analysis(p)
    auto_fill_rows(cfg)
    notes = evidence_only(p, cfg)
    save_cfg(p, cfg)
    if notes:
        gh_summary("### Left out of the cards\n\n" + "\n".join(f"- {n}" for n in notes))

    extra = ["--adapter-dir", env("ADAPTER_DIR")] if env("ADAPTER_DIR") else []  # local tests only
    subprocess.run([sys.executable, "-m", "src.make_cards", "--project", p, *extra], check=True, cwd=ROOT)
    todos, bad = checklist(p, cfg, review)
    leftover = [str(f.relative_to(ROOT)) for f in (ROOT / "release" / p).rglob("*.md")
                if re.search(r"REPLACE|PASTE", f.read_text(encoding="utf-8"))]
    Path(ROOT / "results" / f"{p}_cards_check.json").write_text(json.dumps({"todos": todos, "bad": bad, "leftover": leftover}, indent=2))

    if todos or leftover:
        gh_summary("### Still to fill in before publishing\n\nOpen "
                   f"`configs/project_{p}.json`, fix these lines, commit, then run the workflow again "
                   "with **stage = publish** (about 10 minutes, no GPU):\n\n" + "\n".join(f"- {x}" for x in todos) +
                   ("\n\nStill containing REPLACE/PASTE: " + ", ".join(leftover) if leftover else ""))
    if bad:
        gh_summary("### Card checks failed\n\n" + "\n".join(f"- {x}" for x in bad))
    if todos or leftover or bad:
        sys.exit(1)
    gh_summary("### Cards complete\n\nAll pre-publication checks pass.")


if __name__ == "__main__":
    main()
