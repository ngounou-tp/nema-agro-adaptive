"""Worked steps for the arithmetic tasks, added to the TRAINING answers as a <think>...</think> block.

Measured on the first model (Kaggle benchmark, 2026-12-09): it found the right quantities but got the products and
divisions of 5-7 digit numbers wrong (unit price 20% right, ledger totals 47%). A 4B model cannot multiply
15 x 133250 reliably in one step; written out, it can. Qwen3 models already use <think> blocks for this, and the
benchmark scorer removes them before reading the JSON (src/eval/run_eval.clean), so the answer format is unchanged.

Steps are computed from the gold labels (and, for unit prices, the generator's metadata), so they always agree with
the answer. Only training rows get them: the frozen test set keeps plain JSON gold answers.
"""
from __future__ import annotations

import json
import re
from datetime import date


def _num(x) -> str:
    return f"{x:g}" if isinstance(x, float) else str(x)


def times(a: int, b, result) -> str:
    """'a x b = result', split into tens and units when a has two digits (12 x 4250 = 42500 + 8500 = 51000)."""
    if isinstance(a, int) and a > 10 and a % 10:
        tens, units = a - a % 10, a % 10
        return f"{a} x {_num(b)} = {tens} x {_num(b)} + {units} x {_num(b)} = {_num(tens * b)} + {_num(units * b)} = {_num(result)}"
    return f"{a} x {_num(b)} = {_num(result)}"


def unit_price_steps(gold: dict, meta: dict) -> str | None:
    if not {"qty", "kg_per", "per_unit"} <= meta.keys():
        return None
    qty, kg, pu = meta["qty"], meta["kg_per"], meta["per_unit"]
    total = f"total_price = {times(qty, pu, gold['total_price'])}"
    if gold["quantity_kg"] is None:
        return (f"The conversion table has no '{meta.get('unit', 'unit')}' for this product: quantity_kg, price_per_kg "
                f"and difference_pct are null.\n{total}")
    ppk, ref = gold["price_per_kg"], gold["reference_price_per_kg"]
    lines = [f"quantity_kg = {times(qty, kg, gold['quantity_kg'])}", total]
    if kg == 1:
        lines.append(f"price_per_kg = {pu} / 1 = {ppk}")
    else:
        lines.append(f"price_per_kg = {pu} / {_num(kg)} = {pu / kg:.2f} -> {ppk} "
                     f"(check: {ppk} x {_num(kg)} = {_num(round(ppk * kg, 2))})")
    gap = ppk - ref
    lines.append(f"difference_pct = ({ppk} - {ref}) / {ref} x 100 = {gap} / {ref} x 100 = "
                 f"{gap / ref * 100:.2f} -> {json.dumps(gold['difference_pct'])}")
    return "\n".join(lines)


def ledger_steps(gold: dict, meta: dict) -> str | None:
    entries = gold.get("entries", [])
    if not entries:
        return None
    bags = meta.get("bags") or [None] * len(entries)
    bag_kg = meta.get("bag_kg")
    lines, per_member = [], {}
    for i, (e, b) in enumerate(zip(entries, bags), 1):
        amount = f"{b} x {bag_kg} = {e['quantity_kg']} kg" if b and bag_kg else f"{e['quantity_kg']} kg"
        lines.append(f"{i}. {e['date']} {e['member']}: {amount}")
        per_member.setdefault(e["member"], []).append(e["quantity_kg"])
    lines.append("Totals:")
    for m, kgs in per_member.items():
        lines.append(f"{m}: {' + '.join(map(_num, kgs))} = {_num(gold['totals_kg'][m])} kg" if len(kgs) > 1
                     else f"{m}: {_num(kgs[0])} kg")
    return "\n".join(lines)


def trace_steps(gold: dict) -> str | None:
    lines = [f"lot_id = {gold['lot_id']}"]
    if gold.get("last_treatment_date") and gold.get("phi_days") is not None:
        gap = (date.fromisoformat(gold["harvest_date"]) - date.fromisoformat(gold["last_treatment_date"])).days
        verdict = "respected" if gold["phi_respected"] else "NOT respected"
        lines.append(f"days from last treatment ({gold['last_treatment_date']}) to harvest ({gold['harvest_date']}) "
                     f"= {gap}; pre-harvest interval of {gold['last_treatment']} = {gold['phi_days']} -> {verdict}")
    else:
        lines.append("no treatment: phi fields are null")
    return "\n".join(lines)


def _question(ex: dict) -> str:
    return (ex.get("prompt") or "").rsplit("Question:", 1)[-1]


def unit_price_meta_from_text(ex: dict, gold: dict) -> dict:
    """Rows without generator metadata (previous training files, Adaptive Data rows): quantity, unit price and unit
    weight recovered from the question and the gold answer, and kept only if they reproduce the gold numbers."""
    m = re.search(r"\d+", _question(ex))
    qty = int(m.group()) if m else 0
    total = gold.get("total_price")
    if not qty or not isinstance(total, (int, float)) or total % qty:
        return {}
    per_unit = total // qty
    if gold.get("quantity_kg") is None:
        return {"qty": qty, "per_unit": per_unit, "kg_per": None, "unit": "unit"}
    kg = round(gold["quantity_kg"] / qty, 4)
    kg = int(kg) if kg == int(kg) else kg
    if not kg or round(per_unit / kg) != gold.get("price_per_kg") or abs(qty * kg - gold["quantity_kg"]) > 1e-6:
        return {}
    return {"qty": qty, "per_unit": per_unit, "kg_per": kg}


def ledger_meta_from_text(ex: dict, gold: dict) -> dict:
    """Bag counts and bag weight read from the delivery notes, when every note line maps onto a gold entry."""
    text = ex.get("prompt") or ""
    head = re.search(r"(?:1 sac|1 bag|One bag) = (\d+) kg", text)
    lines = [l for l in text.splitlines() if l.startswith("- ")]
    entries = gold.get("entries") or []
    if not head or len(lines) != len(entries):
        return {}
    bag_kg, bags = int(head.group(1)), []
    for line, e in zip(lines, entries):
        b = re.search(r"(\d+) (?:sac\(s\)|bag\(s\)|bag)\s*$", line)
        if b and int(b.group(1)) * bag_kg != e.get("quantity_kg"):
            return {}
        bags.append(int(b.group(1)) if b else None)
    return {"bag_kg": bag_kg, "bags": bags}


def steps(ex: dict) -> str | None:
    """Worked steps for one example, or None for tasks that do not need them (or rows whose numbers do not allow
    steps that agree with the answer: those keep their plain answer)."""
    try:
        return _steps(ex)
    except (KeyError, ValueError, TypeError, ZeroDivisionError, AttributeError):
        return None


def _steps(ex: dict) -> str | None:
    try:
        gold = json.loads(ex["completion"])
    except (ValueError, TypeError):
        return None
    if not isinstance(gold, dict):
        return None
    task, meta = ex.get("task"), ex.get("meta") or {}
    if task == "agro_unit_price":
        meta = meta if "qty" in meta else unit_price_meta_from_text(ex, gold)
        return unit_price_steps(gold, meta) if {"quantity_kg", "total_price"} <= gold.keys() else None
    if task == "agro_coop_ledger":
        meta = meta if "bags" in meta else ledger_meta_from_text(ex, gold)
        return ledger_steps(gold, meta) if "totals_kg" in gold else None
    if task == "agro_trace_record" and "lot_id" in gold:
        return trace_steps(gold)
    return None


def with_steps(ex: dict) -> str:
    """The training answer: the worked steps in a <think> block, then the unchanged JSON."""
    s = steps(ex)
    return f"<think>\n{s}\n</think>\n\n{ex['completion']}" if s else ex["completion"]
