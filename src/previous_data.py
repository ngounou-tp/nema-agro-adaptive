"""Earlier training data, kept in every new training file: nothing the previous model learned from is thrown away.

Two sources:
  * data/seeds/agro_previous_training.jsonl: the 2,147 rows AutoScientist run 1 trained on (frozen copy of the
    train.jsonl published on Hugging Face), added by src/build_dataset.py;
  * the augmented Adaptive Data dataset on the Adaption account (31,000+ rows), downloaded by automation/train.py.

A previous row is dropped ONLY when it would make the benchmark unfair or teach a wrong format:
  * its full prompt is in the frozen test set, or it names a held-out (OOD) town outside the reference-price line;
  * a structured task's answer is not JSON with exactly the task's keys (Adaptive Data can damage labels);
  * it repeats a prompt already in the file (the newest version wins: it has worked steps and the label fixes).
Everything else is kept, and coverage() proves the new file is at least as large and varied as the previous one.

Run (merge a downloaded dataset into the training file):
    python -m src.previous_data --project agro --previous data/build/agro/previous_augmented.jsonl
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from src.common import BUILD, dumps_gold, full_prompt, norm_text, read_jsonl, stable_id, write_jsonl
from src.generators.reasoning import with_steps
from src.merge_adapted import COMPLETION_COLUMNS, PROMPT_COLUMNS, pick, read_any

LANG_HINTS = {"pcm": re.compile(r"\b(dey|wey|wetin|pikin|abeg|una|fit|na)\b", re.I),
              "fr": re.compile(r"\b(je|vous|le|la|les|des|pour|combien|avec)\b", re.I)}


def guess_lang(text: str) -> str:
    """Language of the user's part of the prompt, for rows that do not say (Adaptive Data downloads)."""
    tail = re.split(r"(?:Question|Message|Notes|Story|Farmer):", text)[-1]
    if LANG_HINTS["pcm"].search(tail):
        return "pcm"
    return "fr" if len(LANG_HINTS["fr"].findall(tail)) >= 2 else "en"


def task_of(prompt: str) -> str:
    m = re.search(r"Task: ([a-z_]+)\.", prompt)
    return m.group(1) if m else "advisory"


def mentions_ood_town(prompt: str, towns) -> bool:
    """A held-out town anywhere except the reference-price line (unit-price questions cite markets as reference)."""
    text = "\n".join(l for l in prompt.splitlines() if not l.startswith("Reference prices"))
    return any(re.search(rf"\b{re.escape(t)}\b", text) for t in towns)


def expected_keys(rows) -> dict:
    keys = {}
    for r in rows:
        c = re.sub(r"<think>.*?</think>", "", r["completion"], flags=re.S).strip()
        if c.startswith("{"):
            keys.setdefault(r["task"], set(json.loads(c)))
    return keys


def as_records(raw_rows, source: str) -> list[dict]:
    """Any downloaded format (prompt/completion or instruction/output columns) -> rows like the generators'."""
    out = []
    for row in raw_rows:
        prompt = pick(row, *PROMPT_COLUMNS)
        completion = pick(row, *COMPLETION_COLUMNS)
        if not (prompt and completion):
            out.append({"prompt": "", "completion": ""})  # counted as dropped ("empty")
            continue
        task = row.get("task") or task_of(prompt)
        out.append({"id": f"{source}-{stable_id(task, prompt)}", "task": task,
                    "lang": row.get("lang") or guess_lang(prompt), "template_id": source, "context": "",
                    "prompt": prompt, "completion": completion, "meta": {"source": source}})
    return out


def repair_json(completion: str, keys: set):
    """Adaptive Data sometimes wraps a structured answer in ```json fences or adds an explanation around it (the
    first model then answered the same way). Returns the bare JSON answer when exactly one object with the task's
    keys is in the text, else None."""
    text = re.sub(r"<think>.*?</think>", "", completion, flags=re.S)
    found, dec = [], json.JSONDecoder()
    for m in re.finditer(r"\{", text):
        try:
            obj, _ = dec.raw_decode(text[m.start():])
        except ValueError:
            continue
        if isinstance(obj, dict) and set(obj) == keys:
            found.append(obj)
    return found[0] if len(found) == 1 else None


def clean(rows, test_rows, keys: dict, ood_towns) -> tuple[list[dict], Counter]:
    test_keys = {norm_text(full_prompt(r)) for r in test_rows}
    kept, dropped = [], Counter()
    for r in rows:
        if not (r.get("prompt") and r.get("completion")):
            dropped["empty"] += 1
            continue
        if norm_text(full_prompt(r)) in test_keys:
            dropped["in_test_set"] += 1
            continue
        if mentions_ood_town(r["prompt"], ood_towns):
            dropped["held_out_town"] += 1
            continue
        if r["task"] in keys:
            try:
                obj = json.loads(re.sub(r"<think>.*?</think>", "", r["completion"], flags=re.S).strip())
                ok = isinstance(obj, dict) and set(obj) == keys[r["task"]]
            except ValueError:
                ok = False
            if not ok:
                fixed = repair_json(r["completion"], keys[r["task"]])
                if fixed is None:
                    dropped[f"{r['task']}:no_usable_json"] += 1
                    continue
                r = {**r, "completion": dumps_gold(fixed)}  # the answer alone, as the benchmark expects it
                dropped["repaired (kept)"] += 1
        kept.append(r)
    return kept, dropped


def merge(current: list[dict], previous: list[dict]) -> tuple[list[dict], int]:
    """current (training-file rows: prompt, completion, task, lang) + previous rows whose prompt is new.
    Previous arithmetic rows get worked steps too, when their numbers allow steps that agree with the answer."""
    # only a newer version replaces a previous row; previous rows repeating each other all stay, as they were trained
    newer = {norm_text(r["prompt"]) for r in current}
    out, repeats = list(current), 0
    for r in previous:
        if norm_text(full_prompt(r)) in newer:
            repeats += 1
            continue
        out.append({"prompt": full_prompt(r), "completion": with_steps(r), "task": r["task"], "lang": r["lang"]})
    return out, repeats


def profile(rows) -> dict:
    """What 'as large and as varied' is measured on. Task and language are read from the prompt text on both sides
    (downloads carry no language column), so old and new rows are counted the same way."""
    tl = [(task_of(r["prompt"]), guess_lang(r["prompt"])) for r in rows]
    return {"rows": len(rows), "distinct_prompts": len({norm_text(r["prompt"]) for r in rows}),
            "by_task": Counter(t for t, _ in tl), "by_lang": Counter(l for _, l in tl),
            "by_task_lang": Counter(f"{t}|{l}" for t, l in tl)}


def coverage(previous_rows, new_rows) -> list[str]:
    """Every way the new training file is smaller or less varied than the previous one; [] when it is not."""
    old, new = profile(previous_rows), profile(new_rows)
    problems = [f"{k.replace('_', ' ')}: {new[k]} now, {old[k]} before" for k in ("rows", "distinct_prompts")
                if new[k] < old[k]]
    for group in ("by_task", "by_lang", "by_task_lang"):
        for k, n in sorted(old[group].items()):
            if new[group].get(k, 0) < n:
                problems.append(f"{k} ({group[3:].replace('_', ' + ')}): {new[group].get(k, 0)} rows now, {n} before")
    return problems


def main(project: str, previous: list[str], out: str) -> dict:
    from src.build_dataset import PROJECTS
    cfg = PROJECTS[project]
    current = read_jsonl(BUILD / project / "adaption_seed.jsonl")
    test = read_jsonl(BUILD / project / "test.jsonl")
    raw = []
    for p in previous:
        raw += as_records(read_any(Path(p)), "previous_augmented")
    kept, dropped = clean(raw, test, expected_keys(current), cfg.get("ood_towns", set()))
    merged, repeats = merge(current, kept)
    write_jsonl(merged, out)
    report = {"previous_rows": len(raw), "previous_kept": len(kept), "dropped": dict(dropped),
              "already_in_file": repeats, "final_rows": len(merged), "with_steps": sum(r["completion"].startswith("<think>") for r in merged),
              "coverage_problems": coverage([r for r in raw if r.get("prompt")], merged)}
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return report


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default="agro")
    ap.add_argument("--previous", nargs="+", required=True)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    main(a.project, a.previous, a.out or str(BUILD / a.project / "train_upload.jsonl"))
