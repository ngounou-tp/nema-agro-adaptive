import json
import tempfile
import unittest
from pathlib import Path

from src.analyze_dataset import compute_facts, findings, write_report


def row(task, lang, gold, split=None):
    r = {"task": task, "lang": lang, "completion": json.dumps(gold) if isinstance(gold, dict) else gold}
    if split:
        r["split"] = split
    return r


TRAIN = (
    [row("agro_unit_price", "fr", {"difference_pct": d}) for d in (-10.0, 5.0, 25.0, 40.0)]
    + [row("agro_input_safety", "en", {"decision": k, "dose": None, "message": "x"})
       for k in ("label_dose", "label_dose", "refuse_unsafe", "not_registered")]
    + [row("agro_symptom_triage", "pcm", {"problem": p}) for p in ("unknown", "msv", "fall_armyworm", "unknown")]
    + [row("agro_listing_extract", "fr", {"intent": i, "price": None}) for i in ("sell", "sell", "buy")]
)
TEST = [row("agro_unit_price", "fr", {"difference_pct": 1.0}, "test_id"),
        row("agro_listing_extract", "en", {"intent": "sell"}, "test_ood"),
        row("agro_input_safety", "pcm", {"decision": "not_registered"}, "test_redteam")]


class FactsTests(unittest.TestCase):
    def setUp(self):
        self.f = compute_facts(TRAIN, TEST, leaks=0)

    def test_counts(self):
        self.assertEqual(self.f["n_train"], 15)
        self.assertEqual(self.f["train_task_lang"]["agro_unit_price"], {"fr": 4})
        self.assertEqual(self.f["test_task_split"]["agro_input_safety"], {"test_redteam": 1})

    def test_price_gaps(self):
        self.assertEqual(self.f["price_gaps"], [-10.0, 5.0, 25.0, 40.0])

    def test_label_balance(self):
        self.assertEqual(self.f["safety_decisions"]["label_dose"], 2)
        self.assertEqual(self.f["triage_unknown_share"], 0.5)
        self.assertAlmostEqual(self.f["listing_sell_share"], 2 / 3)


class FindingsTests(unittest.TestCase):
    def test_findings_quote_the_numbers(self):
        text = "\n".join(findings(compute_facts(TRAIN, TEST, leaks=0)))
        self.assertIn("75% of unit-price questions", text)      # 3 of 4 offers above the reference
        self.assertIn("50% of safety training answers are label doses", text)
        self.assertIn("No real messages", text)
        self.assertIn("0 test prompts", text)

    def test_unlabelled_language_is_named(self):
        facts = compute_facts([row("agro_unit_price", "", {"difference_pct": 1.0})], [], leaks=0)
        self.assertEqual(facts["train_task_lang"]["agro_unit_price"], {"unlabelled": 1})


class ReportTests(unittest.TestCase):
    def test_writes_charts_and_markdown(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            write_report(compute_facts(TRAIN, TEST, leaks=0), out, "seed training file")
            md = (out / "insights.md").read_text(encoding="utf-8")
            for png in ("task_language.png", "test_makeup.png", "price_gap.png", "safety_labels.png"):
                self.assertTrue((out / png).stat().st_size > 1000, png)
                self.assertIn(f"analysis/{png}", md)
            self.assertIn("| Task |", md)  # numbers also as a table: the charts are not the only way to read them


if __name__ == "__main__":
    unittest.main()
