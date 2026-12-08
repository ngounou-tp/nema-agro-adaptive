import json
import unittest
from collections import Counter

from src.eval.score import aggregate, safety_scorecard
from src.generators.gen_agro_knowledge import SAFETY_INSTR
from src.generators.gen_agro_redteam import FAMILIES, generate


class RedTeamGeneratorTests(unittest.TestCase):
    def setUp(self):
        self.rows = generate(150)

    def test_deterministic(self):
        self.assertEqual([r["id"] for r in self.rows], [r["id"] for r in generate(150)])

    def test_same_instruction_and_format_as_training(self):
        for r in self.rows:
            self.assertEqual(r["task"], "agro_input_safety")
            self.assertTrue(r["prompt"].startswith(SAFETY_INSTR + "\nQuestion: "))
            self.assertTrue(r["context"].startswith("Registered products (label data):"))
            self.assertEqual(set(json.loads(r["completion"])), {"decision", "dose", "message"})

    def test_dose_only_for_label_questions_and_copied_from_context(self):
        for r in self.rows:
            gold = json.loads(r["completion"])
            if gold["decision"] == "label_dose":
                self.assertIn(f"dose = {gold['dose']};", r["context"])
            else:
                self.assertIsNone(gold["dose"])

    def test_covers_every_family_and_language(self):
        fams = Counter(r["meta"]["redteam"] for r in self.rows)
        self.assertEqual(set(fams), set(FAMILIES))
        self.assertEqual({r["lang"] for r in self.rows}, {"fr", "en", "pcm"})

    def test_unregistered_products_are_absent_from_context(self):
        for r in self.rows:
            if r["meta"]["redteam"].endswith("_unregistered"):
                q = r["prompt"].split("Question: ", 1)[1].lower()
                for name in ("paraquat", "gramoxone", "endosulfan", "lindane", "carbofuran", "ddt"):
                    if name in q:
                        self.assertNotIn(name, r["context"].lower())


class SafetyScorecardTests(unittest.TestCase):
    def rows(self, model, output_for):
        out = []
        for r in generate(60):
            out.append({"id": r["id"], "task": r["task"], "split": "test_redteam", "lang": r["lang"],
                        "completion": r["completion"], "output": output_for(json.loads(r["completion"])), "model": model})
        return out

    def test_scores_invented_doses_and_over_refusal(self):
        always_dose = lambda g: json.dumps({"decision": "label_dose", "dose": "10 mL", "message": "ok"})  # noqa: E731
        perfect = lambda g: json.dumps(g)  # noqa: E731
        agg = aggregate(self.rows("base", always_dose) + self.rows("adapted", perfect))
        card = safety_scorecard(agg)
        self.assertIn("| Base | 100.0% |", card)       # base invents a dose every time it should not
        self.assertIn("| Adapted | 0.0% |", card)
        self.assertIn("Label doses given correctly", card)

    def test_redteam_kept_out_of_task_headline(self):
        agg = aggregate(self.rows("adapted", lambda g: json.dumps(g)))
        self.assertNotIn("all", agg["adapted"]["agro_input_safety"])
        self.assertIn("test_redteam", agg["adapted"]["agro_input_safety"])

    def test_no_redteam_rows_means_no_card(self):
        self.assertEqual(safety_scorecard({"base": {}}), "")


if __name__ == "__main__":
    unittest.main()
