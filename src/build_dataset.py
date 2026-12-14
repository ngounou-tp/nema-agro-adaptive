"""Merge generated + hand-written examples, remove duplicates, freeze a test set, and export files for Adaption.

Outputs in data/build/<project>/:
    train.jsonl            full records used for training (goes to Adaptive Data)
    test.jsonl             frozen benchmark (NEVER upload this to Adaption, never train on it)
    adaption_seed.jsonl    the training file for Adaption: prompt (context included), completion, task, lang
    adaption_seed.csv      same, as CSV (for the web upload form)
    test_view.csv          the same test set as a spreadsheet, to read (never upload it to Adaption)
    stats.json             counts per task / language / split, and the leakage check result

The test set has three parts:
    test_id   a random 15% of every task (same distribution as training)
    test_ood  whole templates / towns held out of training (shows the model generalises)
    test_real half of the real messages you collected by hand (data/seeds/manual_listings.csv, manual_agro.jsonl)
and test-only files are appended afterwards (never in train): test_redteam = adversarial pesticide questions.

Run:  python -m src.build_dataset --project agro
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict

from src.common import BUILD, ROOT, full_prompt, norm_text, read_jsonl, write_jsonl
from src.generators.reasoning import with_steps

PROJECTS = {
    "agro": {
        "inputs": ["gen_marketplace.jsonl", "gen_agro_calc.jsonl", "gen_agro_knowledge.jsonl"],
        "manual": ROOT / "data" / "seeds" / "manual_agro.jsonl",
        # held out of training entirely -> test_ood
        "ood_templates": {"fr_s4", "en_s4", "pcm_s3", "fr_b3", "pcm_b2"},
        "ood_towns": {"Kumbo", "Batouri", "Kousséri", "Akonolinga"},
        "cap_per_task": 1200,
        # test-only files: added to test.jsonl AFTER the split, so the training files never change because of them
        "test_only": {"gen_agro_redteam.jsonl": "test_redteam"},
        # train-only files: added to train.jsonl AFTER the split (never to the test set). Optional: skipped if absent.
        "train_only": ["gen_agro_calc_extra.jsonl", "gen_agro_safety_hard.jsonl", "gen_marketplace_extra.jsonl",
                       "gen_agro_calc_extra2.jsonl", "gen_agro_knowledge_extra.jsonl",
                       "gen_agro_safety_hard_extra.jsonl", "gen_agro_calc_extra3.jsonl",
                       "gen_agro_knowledge_extra2.jsonl"],
        # the rows AutoScientist run 1 trained on: always kept, so a new training file is never smaller or less varied
        "previous_training": ROOT / "data" / "seeds" / "agro_previous_training.jsonl",
    },
}


def bucket(example_id: str, seed: int) -> float:
    """A number in [0, 1) fixed for each example id: the split never depends on the order or number of rows."""
    return int(hashlib.sha1(f"{seed}:{example_id}".encode()).hexdigest()[:8], 16) / 0x100000000


def is_ood(ex, cfg) -> bool:
    if ex["template_id"] in cfg.get("ood_templates", set()):
        return True
    gold = ex.get("meta", {}).get("gold") or {}
    if isinstance(gold, dict) and gold.get("location") in cfg.get("ood_towns", set()):
        return True
    return ex.get("meta", {}).get("town") in cfg.get("ood_towns", set())


def load_manual_listings(path):
    """Real marketplace messages you labelled in a spreadsheet (data/seeds/manual_listings.csv, one row per message).
    Easy to edit in the GitHub web editor or Google Sheets; converted here into agro_listing_extract examples."""
    if not path.exists():
        return []
    from src.common import dumps_gold, load_json, LEXICON, make_example
    from src.generators.gen_marketplace import INSTRUCTION, reference_list
    lex = load_json(LEXICON / "agro_lexicon.json")
    out = []
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if not (r.get("message") or "").strip() or r["message"].startswith("EXAMPLE"):
                continue
            num = lambda v, cast=float: (cast(v) if str(v).strip() not in ("", "null") else None)  # noqa: E731
            unit = r["unit"].strip()
            qty = num(r["quantity"])
            qty = int(qty) if qty is not None and qty == int(qty) else qty
            kg = lex["units"].get(unit, {}).get("kg")
            price = num(r["price"], lambda v: int(float(v)))
            gold = {
                "intent": r["intent"].strip(), "product": r["product"].strip(), "quantity": qty, "unit": unit,
                "quantity_kg": qty * kg if (kg and qty is not None) else None,
                "price": price, "price_basis": (r["price_basis"].strip() or None) if price is not None else None,
                "currency": "XAF" if price is not None else None, "location": r["location"].strip() or None,
                "available_from": r["available_from"].strip() or None, "quality": r["quality"].strip() or None,
                "contact": (r["contact"].replace(" ", "").strip() or None),
            }
            prompt = f"{INSTRUCTION}\nMessage date: {r['message_date'].strip()}\nMessage: {r['message'].strip()}"
            ex = make_example("agro_listing_extract", r["lang"].strip(), "manual", prompt, dumps_gold(gold),
                              context=reference_list(lex), meta={"gold": gold, "manual": True})
            out.append(ex)
    return out


def to_adaption_row(ex):
    # "prompt" already contains the context (see common.full_prompt), so map only prompt -> completion in Adaption.
    # Training answers for the arithmetic tasks carry their worked steps in a <think> block (src/generators/reasoning.py);
    # the JSON after it is the gold answer unchanged. Only training rows pass through here: the test set stays plain.
    return {"prompt": full_prompt(ex), "completion": with_steps(ex), "task": ex["task"], "lang": ex["lang"]}


def prompt_key(r) -> str:
    """The text the model sees, normalised: the same for a generated row (context + prompt) and a previous training
    row (context already inside the prompt)."""
    return norm_text(full_prompt(r))


def add_rows(train, test, rows, cfg):
    """Append rows AFTER the split, so the frozen test set never changes because of them. A row is skipped if its
    prompt is already in train or test, or it belongs to a held-out (OOD) template or town."""
    blocked = {prompt_key(r) for r in test + train}
    added = 0
    for r in rows:
        key = prompt_key(r)
        if key in blocked or is_ood(r, cfg):
            continue
        blocked.add(key)
        r["split"] = "train"
        train.append(r)
        added += 1
    return added


def add_train_only(train, test, files, cfg):
    """Extra generated training rows (more arithmetic, harder safety questions)."""
    rows = []
    for name in files:
        path = BUILD / name
        if not path.exists():
            raise SystemExit(f"missing {path}: run the generators first (scripts/build_all.sh)")
        rows += read_jsonl(path)
    return add_rows(train, test, rows, cfg)


def add_previous_training(train, test, cfg):
    """Every row the previous model trained on, unless it is in the test set, names a held-out town, has a damaged
    label or repeats a prompt (src/previous_data.py). Returns (added, dropped)."""
    from src.previous_data import as_records, clean, expected_keys
    rows = as_records(read_jsonl(cfg["previous_training"]), "previous_training")
    kept, dropped = clean(rows, test, expected_keys(train), cfg.get("ood_towns", set()))
    return add_rows(train, test, kept, cfg), dropped


def main(project: str, test_share: float, seed: int):
    cfg = PROJECTS[project]
    rows = []
    for name in cfg["inputs"]:
        path = BUILD / name
        if not path.exists():
            raise SystemExit(f"missing {path}: run the generators first (bash scripts/build_all.sh)")
        rows += read_jsonl(path)
    if cfg["manual"].exists():
        manual = read_jsonl(cfg["manual"])
        for m in manual:
            m.setdefault("template_id", "manual")
            m.setdefault("meta", {})["manual"] = True
            m.setdefault("context", "")
        rows += manual
        print(f"added {len(manual)} hand-written examples from {cfg['manual'].name}")
    if project == "agro":
        listings = load_manual_listings(ROOT / "data" / "seeds" / "manual_listings.csv")
        if listings:
            rows += listings
            print(f"added {len(listings)} real labelled messages from manual_listings.csv")

    # de-duplicate on normalised prompt + context
    seen, uniq = set(), []
    for r in rows:
        key = norm_text(r["context"] + " || " + r["prompt"])
        if key not in seen:
            seen.add(key)
            uniq.append(r)

    # cap per task so no task drowns the others
    by_task = defaultdict(list)
    for r in uniq:
        by_task[r["task"]].append(r)
    capped = []
    for task, items in by_task.items():
        # deterministic: order by a hash of the id, so adding your own rows never changes which generated rows are kept
        gen = sorted([r for r in items if not r.get("meta", {}).get("manual")], key=lambda r: bucket(r["id"], seed))
        capped += gen[: cfg["cap_per_task"]] + [r for r in items if r.get("meta", {}).get("manual")]

    train, test = [], []
    for r in capped:
        if r["task"].endswith("_mcq"):
            r["split"] = "test_id"  # MCQs only measure knowledge learned from the documents: never train on them
            test.append(r)
        elif is_ood(r, cfg):
            r["split"] = "test_ood"
            test.append(r)
        elif r.get("meta", {}).get("manual") and bucket(r["id"], seed) < 0.5:
            r["split"] = "test_real"  # half of your real, hand-written examples go to the test set
            test.append(r)
        elif bucket(r["id"], seed) < test_share:
            r["split"] = "test_id"
            test.append(r)
        else:
            r["split"] = "train"
            train.append(r)

    test_keys = {norm_text(r["context"] + " || " + r["prompt"]) for r in test}
    for name, split in cfg.get("test_only", {}).items():
        path = BUILD / name
        if not path.exists():
            raise SystemExit(f"missing {path}: run the generators first (scripts/build_all.sh)")
        for r in read_jsonl(path):
            if norm_text(r["context"] + " || " + r["prompt"]) not in test_keys:
                r["split"] = split
                test.append(r)

    extra = [n for n in cfg.get("train_only", []) if (BUILD / n).exists()]
    if extra:
        print(f"added {add_train_only(train, test, extra, cfg)} train-only rows from {', '.join(extra)}")
    previous = {}
    if cfg.get("previous_training") and cfg["previous_training"].exists():
        added, dropped = add_previous_training(train, test, cfg)
        previous = {"added": added, "dropped": dict(dropped)}
        print(f"added {added} rows of the previous training file {cfg['previous_training'].name}"
              + (f" (left out: {dict(dropped)})" if dropped else ""))

    # leakage check: no test prompt may also appear in train (compared on the full text the model sees)
    train_keys = {prompt_key(r) for r in train}
    leaks = sum(1 for r in test if prompt_key(r) in train_keys)

    out = BUILD / project
    write_jsonl(train, out / "train.jsonl")
    write_jsonl(test, out / "test.jsonl")
    write_jsonl([to_adaption_row(r) for r in train], out / "adaption_seed.jsonl")
    with open(out / "adaption_seed.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["prompt", "completion", "task", "lang"])
        w.writeheader()
        for r in train:
            w.writerow(to_adaption_row(r))

    stats = {
        "project": project,
        "train": len(train), "test": len(test), "leaks": leaks, "previous_training": previous,
        "train_by_task": Counter(r["task"] for r in train),
        "test_by_task_split": Counter(f"{r['task']}|{r['split']}" for r in test),
        "train_by_lang": Counter(r["lang"] for r in train),
        "test_by_lang": Counter(r["lang"] for r in test),
    }
    with open(out / "test_view.csv", "w", encoding="utf-8", newline="") as f:  # read-only view of the benchmark
        w = csv.DictWriter(f, fieldnames=["task", "split", "lang", "prompt", "completion"])
        w.writeheader()
        for r in test:
            w.writerow({"task": r["task"], "split": r["split"], "lang": r["lang"], "prompt": full_prompt(r), "completion": r["completion"]})
    with open(out / "stats.json", "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    if leaks:
        raise SystemExit(f"LEAKAGE: {leaks} test prompts also in train. Fix before uploading.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", choices=list(PROJECTS), required=True)
    ap.add_argument("--test-share", type=float, default=0.15)
    ap.add_argument("--seed", type=int, default=2026)
    a = ap.parse_args()
    main(a.project, a.test_share, a.seed)
