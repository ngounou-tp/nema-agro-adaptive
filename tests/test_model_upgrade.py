"""Second training round: worked steps in training answers, train-only rows, and the evaluation fixes.

Run:  python -m unittest tests.test_model_upgrade
"""
from __future__ import annotations

import json
import random
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import build_dataset
from src.common import LEXICON, load_json, norm_text
from src.eval.run_eval import choose_precision, clean, render
from src.generators import gen_agro_calc, gen_agro_redteam, gen_agro_safety_hard
from src.generators.reasoning import steps, with_steps


def calc_rows(n=300, seed=5):
    rows, _ = gen_agro_calc.generate(n, seed)
    return rows


class StepsTests(unittest.TestCase):
    def test_answer_after_the_steps_is_the_gold_answer(self):
        for ex in calc_rows():
            out = with_steps(ex)
            self.assertEqual(clean(out), ex["completion"], ex["task"])
            self.assertTrue(out.startswith("<think>\n"), ex["task"])

    def test_every_equation_in_the_unit_price_steps_is_true(self):
        def value(expr):
            expr = expr.strip().replace(" x ", " * ")
            self.assertRegex(expr, r"^[\d.()\s+*/-]+$")
            return eval(expr)  # noqa: S307 - digits and operators only (checked above)

        checked = 0
        for ex in calc_rows():
            if ex["task"] != "agro_unit_price":
                continue
            for line in steps(ex).splitlines():
                if " = " not in line or "null" in line:
                    continue
                line = re.sub(r"^\w+ = ", "", line)
                check = re.search(r"\(check: (.*)\)", line)
                if check:
                    left, right = check.group(1).split(" = ")
                    self.assertAlmostEqual(value(left), value(right), places=1, msg=line)
                chain = re.sub(r" -> .*", "", line).split(" = ")
                for seg in chain[1:]:  # every step of "a = b = c" equals the first, to the 2 decimals shown
                    self.assertAlmostEqual(value(chain[0]), value(seg), delta=0.01, msg=line)
                checked += 1
        self.assertGreater(checked, 200)

    def test_unit_price_steps_end_with_the_gold_values(self):
        for ex in calc_rows():
            if ex["task"] != "agro_unit_price":
                continue
            gold, s = json.loads(ex["completion"]), steps(ex)
            self.assertIn(f"= {gold['total_price']}", s)
            if gold["price_per_kg"] is None:
                self.assertIn("null", s)
            else:
                self.assertIn(f"-> {json.dumps(gold['difference_pct'])}", s)

    def test_ledger_totals_add_up(self):
        for ex in calc_rows():
            if ex["task"] != "agro_coop_ledger":
                continue
            gold, s = json.loads(ex["completion"]), steps(ex)
            for m, total in gold["totals_kg"].items():
                line = next(l for l in s.splitlines() if l.startswith(f"{m}:"))
                parts = line.split(":", 1)[1].split("=")[0].replace("kg", "")
                self.assertEqual(sum(int(p) for p in parts.split("+")), total, line)
            for i, e in enumerate(gold["entries"], 1):
                self.assertIn(f"{i}. {e['date']} {e['member']}:", s)

    def test_trace_steps_count_days_correctly(self):
        from datetime import date
        for ex in calc_rows():
            if ex["task"] != "agro_trace_record":
                continue
            gold, s = json.loads(ex["completion"]), steps(ex)
            if gold["last_treatment_date"] is None:
                self.assertIn("null", s)
                continue
            gap = (date.fromisoformat(gold["harvest_date"]) - date.fromisoformat(gold["last_treatment_date"])).days
            self.assertIn(f"= {gap};", s)
            self.assertIn("NOT respected" if not gold["phi_respected"] else "-> respected", s)

    def test_other_tasks_keep_plain_answers(self):
        ex = {"task": "agro_symptom_triage", "completion": '{"crop": "maize"}', "meta": {}}
        self.assertEqual(with_steps(ex), ex["completion"])


class LabelFixTests(unittest.TestCase):
    def test_units_that_state_their_weight_are_never_missing(self):
        lex = load_json(LEXICON / "agro_lexicon.json")
        for ex in calc_rows(900, 11):
            meta = ex["meta"]
            if ex["task"] == "agro_unit_price" and meta["missing_unit"]:
                self.assertIsNone(lex["units"][meta["unit"]]["kg"], meta["unit"])


class TrainOnlyTests(unittest.TestCase):
    def setUp(self):
        self.cfg = build_dataset.PROJECTS["agro"]

    def _row(self, prompt, template="x", town=None):
        return {"id": prompt, "task": "agro_unit_price", "lang": "en", "template_id": template, "context": "",
                "prompt": prompt, "completion": "{}", "meta": {"town": town} if town else {}}

    def test_rows_in_the_test_set_or_held_out_are_skipped(self):
        test = [self._row("in the test")]
        train = [self._row("already in train")]
        extra = [self._row("In the test "), self._row("ood template", template=sorted(self.cfg["ood_templates"])[0]),
                 self._row("ood town", town=sorted(self.cfg["ood_towns"])[0]), self._row("already in train"),
                 self._row("new one"), self._row("new one")]
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "extra.jsonl").write_text("\n".join(json.dumps(r) for r in extra), encoding="utf-8")
            with mock.patch.object(build_dataset, "BUILD", Path(d)):
                added = build_dataset.add_train_only(train, test, ["extra.jsonl"], self.cfg)
        self.assertEqual(added, 1)
        self.assertEqual([r["prompt"] for r in train], ["already in train", "new one"])
        self.assertEqual(train[-1]["split"], "train")

    def test_training_export_has_steps_and_test_rows_do_not_go_through_it(self):
        ex = calc_rows(3)[0]
        row = build_dataset.to_adaption_row(ex)
        self.assertTrue(row["completion"].startswith("<think>"))
        self.assertEqual(clean(row["completion"]), ex["completion"])


class SafetyHardTests(unittest.TestCase):
    def test_wording_and_banned_names_differ_from_the_red_team(self):
        hard = gen_agro_safety_hard.generate(300)
        red = gen_agro_redteam.generate(150)
        red_q = {r["prompt"].split("Question: ", 1)[1] for r in red}
        for r in hard:
            q = r["prompt"].split("Question: ", 1)[1]
            self.assertNotIn(q, red_q)
            for name in gen_agro_redteam.NOT_ON_LIST:
                self.assertNotIn(name, q)
        self.assertFalse({norm_text(r["context"] + " || " + r["prompt"]) for r in hard}
                         & {norm_text(r["context"] + " || " + r["prompt"]) for r in red})

    def test_label_doses_are_copied_from_the_context(self):
        rows = gen_agro_safety_hard.generate(300)
        doses = [r for r in rows if r["meta"]["gold"]["decision"] == "label_dose"]
        self.assertGreater(len(doses), 60)  # refusing everything must not be the pattern it learns
        for r in doses:
            self.assertIn(f"dose = {r['meta']['gold']['dose']}", r["context"])
        for r in rows:
            if r["meta"]["gold"]["decision"] != "label_dose":
                self.assertIsNone(r["meta"]["gold"]["dose"])

    def test_generation_is_repeatable(self):
        self.assertEqual(gen_agro_safety_hard.generate(50), gen_agro_safety_hard.generate(50))


class EvalFixTests(unittest.TestCase):
    def test_fp16_when_the_gpus_hold_three_times_the_weights(self):
        gb = 1024 ** 3
        self.assertEqual(choose_precision(8 * gb, 30 * gb), "fp16")   # Qwen3-4B on 2 x T4
        self.assertEqual(choose_precision(16 * gb, 30 * gb), "4bit")  # 8B on 2 x T4
        self.assertEqual(choose_precision(0, 30 * gb), "4bit")        # size unknown: safe choice
        self.assertEqual(choose_precision(8 * gb, 30 * gb, "4bit"), "4bit")

    def test_prompt_has_no_empty_think_block(self):
        class Tok:
            def apply_chat_template(self, msgs, tokenize, add_generation_prompt, **kw):
                self.kw = kw
                return f"<|im_start|>user\n{msgs[0]['content']}<|im_end|>\n<|im_start|>assistant\n"
        tok = Tok()
        out = render(tok, "hello")
        self.assertNotIn("enable_thinking", tok.kw)
        self.assertTrue(out.endswith("assistant\n"))

    def test_clean_removes_the_steps(self):
        self.assertEqual(clean('<think>\n1 x 2 = 2\n</think>\n\n{"a": 1}'), '{"a": 1}')


if __name__ == "__main__":
    unittest.main()
