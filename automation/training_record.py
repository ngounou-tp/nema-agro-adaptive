"""The "Training" table of the model card, built from evidence instead of hand-written claims.

Rows come from three places:
  - the Adaption API: each dataset in the training data's lineage (uploaded -> adapted -> translated ...) becomes a
    row with its row count and Adaption's quality grade (tool column = API_TOOL, so later runs can refresh them)
  - facts the pipeline measures itself (seed data, dataset analysis, AutoScientist run)
  - rows you wrote in configs/project_<p>.json -> "training_steps"
A row that still contains REPLACE is a claim nobody backed: it is dropped at card time (and reported), instead of
blocking the release or ending up on the card unverified.
"""
from __future__ import annotations

from automation.common import is_placeholder

API_TOOL = "Adaptive Data (read from the Adaption API)"
ADAPTIVE_DATA = "Adaptive Data"
KIND_STEP = {"uploaded": "Upload", "adapted": "Adapt", "invented": "Invent", "translated": "Expand (translate)",
             "localized": "Expand (localize)", "augmented": "Augment", "extended": "Extend", "combined": "Combine"}
VERB = {"uploaded": "uploaded", "adapted": "adapted", "invented": "invented", "translated": "translated copies added",
        "localized": "localized copies added", "augmented": "rows added from the curated pool",
        "extended": "next user turn added", "combined": "several datasets combined"}


def lineage_rows(records: list[dict]) -> list[list[str]]:
    """records: oldest first, as resolve.dataset_lineage returns them."""
    rows = []
    for r in records:
        kind = r.get("kind") or "dataset"
        text = f"'{r.get('name') or '?'}': {VERB.get(kind, kind)} ({r.get('rows') or '?'} rows)"
        if r.get("grade_before") or r.get("grade_after"):
            text += f", quality {r.get('grade_before') or '?'} -> {r.get('grade_after') or '?'}"
            if r.get("improvement") is not None:
                text += f" ({r['improvement']:+.0f}%)"
        rows.append([KIND_STEP.get(kind, kind), API_TOOL, text])
    return rows


def merge_evidence(steps: list[list[str]], evidence: list[list[str]]) -> list[list[str]]:
    """New list: previous API rows removed, placeholder rows the evidence now covers removed, fresh evidence inserted
    before the AutoScientist row (training comes last)."""
    covered = {e[0].split(" ")[0].lower() for e in evidence}
    kept = [list(r) for r in steps
            if r[1] != API_TOOL and not (any(is_placeholder(x) for x in r) and r[0].split(" ")[0].lower() in covered)]
    at = next((i for i, r in enumerate(kept) if r[0].lower().startswith("autoscientist")), len(kept))
    return kept[:at] + [list(e) for e in evidence] + kept[at:]


def drop_unproven(steps: list[list[str]]) -> tuple[list[list[str]], list[str]]:
    """(rows without placeholders, names of the rows dropped)."""
    kept = [list(r) for r in steps if not any(is_placeholder(x) for x in r)]
    dropped = [r[0] for r in steps if any(is_placeholder(x) for x in r)]
    return kept, dropped


def tools_used(steps: list[list[str]]) -> str:
    """'Adaptive Data (Upload, Adapt) and AutoScientist': only what the table shows."""
    features = [r[0] for r in steps if r[1].startswith(ADAPTIVE_DATA)]
    parts = [f"{ADAPTIVE_DATA} ({', '.join(dict.fromkeys(features))})"] if features else []
    if any(r[1].startswith("AutoScientist") for r in steps):
        parts.append("AutoScientist")
    return " and ".join(parts)


def pidgin_limitation(review: dict) -> str:
    """Card line for data/lexicon/agro_lexicon.json -> _pcm_native_speaker_review."""
    if review.get("completed"):
        return ""
    return ("- Cameroonian Pidgin (pcm) forms were written by the authors and have not yet been reviewed by a native "
            "speaker; treat Pidgin quality as unverified.")
