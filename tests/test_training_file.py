"""The merged training file (src/previous_data.py): advisory rows checked, capped and measured; the quality gates.

Run:  python -m unittest tests.test_training_file
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import previous_data as pd

GOOD = {"fr": ("Comment bien sécher mon maïs pour éviter les moisissures {i} ?",
               "Séchez le maïs au soleil sur une bâche, jamais à même le sol, et couvrez-le la nuit."),
        "en": ("How do I store my beans against weevils, batch {i}?",
               "Dry the beans well, then store them in clean airtight bags on pallets."),
        "pcm": ("Abeg, how I go do for my cocoa wey e di rotten {i}?",
                "Pick all the sick pods every week and bury them away from the trees.")}


def advisory(lang, i):
    p, c = GOOD[lang]
    return {"enhanced_prompt": p.format(i=i), "enhanced_completion": c}


def structured(i):
    return {"prompt": f"Task: agro_unit_price. Return JSON.\nQuestion: {i} bags of maize at 9000 francs.",
            "completion": json.dumps({"a": i}), "task": "agro_unit_price", "lang": "en"}


class CapTests(unittest.TestCase):
    def test_cap_keeps_the_share_and_the_language_mix(self):
        rows = [{"prompt": f"s{i}", "task": "agro_unit_price"} for i in range(10)]
        rows += [{"prompt": f"f{i}", "task": "advisory", "lang": "fr"} for i in range(20)]
        rows += [{"prompt": f"e{i}", "task": "advisory", "lang": "en"} for i in range(10)]
        out, removed = pd.cap_advisory(rows, 0.5)
        adv = [r for r in out if r["task"] == "advisory"]
        self.assertEqual((len(adv), removed), (10, 20))
        self.assertEqual(sum(r["lang"] == "fr" for r in adv), 7)  # 2/3 of the advisory rows stay French
        self.assertEqual(pd.cap_advisory(rows, 0.9)[1], 0)

    def test_the_cap_is_never_exceeded_whatever_the_language_mix(self):
        import random
        rng = random.Random(7)
        for _ in range(200):
            structured = rng.randint(50, 400)
            rows = [{"prompt": f"s{i}", "task": "agro_unit_price"} for i in range(structured)]
            for lang in ("fr", "en", "pcm"):
                rows += [{"prompt": f"{lang}{i}", "task": "advisory", "lang": lang} for i in range(rng.randint(1, 400))]
            out, _ = pd.cap_advisory(rows, 0.5)
            self.assertLessEqual(sum(r["task"] == "advisory" for r in out), structured)


class RehearsalTests(unittest.TestCase):
    def test_every_advisory_row_and_a_sample_per_task_keeping_the_languages(self):
        rows = [{"prompt": f"{t}{l}{i}", "task": t, "lang": l} for t in ("agro_unit_price", "agro_coop_ledger")
                for l, n in (("fr", 60), ("en", 30), ("pcm", 10)) for i in range(n)]
        rows += [{"prompt": f"a{i}", "task": "advisory", "lang": "fr"} for i in range(25)]
        out, left = pd.rehearse(rows, 20)
        by = lambda t, l=None: sum(r["task"] == t and (l is None or r["lang"] == l) for r in out)  # noqa: E731
        self.assertEqual((by("agro_unit_price"), by("agro_coop_ledger"), by("advisory"), left), (20, 20, 25, 160))
        self.assertEqual((by("agro_unit_price", "fr"), by("agro_unit_price", "en"), by("agro_unit_price", "pcm")),
                         (12, 6, 2))
        self.assertEqual(pd.rehearse(rows, 20)[0], out)  # the same sample every time


class GateTests(unittest.TestCase):
    def report(self, total=100, adv=40, langs=None, gen=(50, 5)):
        return {"final_rows": total, "advisory": {"rows": adv, "languages": langs or {"fr": 0.45, "en": 0.30, "pcm": 0.25},
                                                  "generated": {"rows": gen[0], "dropped": gen[1], "why": {}}}}

    def test_a_good_file_passes(self):
        self.assertEqual(pd.quality_gates(self.report(), {**pd.QUALITY, "min_total_rows": 100}), ([], []))

    def test_each_gate(self):
        q = {**pd.QUALITY, "min_total_rows": 120, "min_advisory_rows": 50}
        problems, _ = pd.quality_gates(self.report(adv=60, gen=(50, 30), langs={"fr": 0.9, "en": 0.1}), q)
        text = " | ".join(problems)
        for part in ("fewer than the 120", "advisory rows are 60%", "30 of the 50 generated", "pcm is 0%"):
            self.assertIn(part, text)

    def test_a_language_off_target_but_present_is_a_warning(self):
        problems, warnings = pd.quality_gates(self.report(langs={"fr": 0.6, "en": 0.25, "pcm": 0.15}), pd.QUALITY)
        self.assertEqual(problems, [])
        self.assertTrue(any(w.startswith("fr is 60%") for w in warnings))


class MainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        build = Path(self.tmp.name) / "build"
        (build / "agro").mkdir(parents=True)
        (build / "agro" / "adaption_seed.jsonl").write_text("\n".join(json.dumps(structured(i)) for i in range(6)),
                                                            encoding="utf-8")
        (build / "agro" / "test.jsonl").write_text("", encoding="utf-8")
        self.build = build
        self.patch = mock.patch.object(pd, "BUILD", build)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def write(self, name, rows):
        path = self.build / name
        path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
        return str(path)

    def test_generated_advice_is_checked_merged_and_reported(self):
        gen = [advisory("fr", i) for i in range(3)] + [advisory("en", 1), advisory("pcm", 1)]
        gen += [{"enhanced_prompt": "Fill in my Indian GST invoice for the farm", "enhanced_completion": "Done."},
                {"enhanced_prompt": "How to dry maize?", "enhanced_completion": "x " * 900}]
        prev = [{"prompt": "Agricultural evidence task - JO|Middle Badia - bean sowing window",
                 "completion": "No, 15 August is outside the sowing window for beans in Middle Badia."}]
        out = str(self.build / "agro" / "train_upload.jsonl")
        rep = pd.main("agro", [self.write("prev.jsonl", prev)], out, [self.write("adv.jsonl", gen)],
                      quality={"min_total_rows": 11})
        self.assertEqual(rep["final_rows"], 11)  # 6 structured + 5 advice
        self.assertEqual(rep["advisory"]["generated"], {"rows": 7, "kept": 5, "dropped": 2,
                                                        "why": {"advisory:off_topic": 1, "advisory:too_long": 1}})
        self.assertEqual(rep["dropped"], {"advisory:not_about_cameroon": 1})  # pooled row from outside the region
        self.assertEqual(rep["advisory"]["languages"], {"en": 0.2, "fr": 0.6, "pcm": 0.2})
        self.assertEqual(rep["coverage_problems"], [])
        self.assertEqual(rep["gate_problems"], [])
        self.assertTrue(Path(out).with_name("train_upload_report.json").exists())
        rows = [json.loads(l) for l in open(out, encoding="utf-8")]
        # the same four columns on every row: Adaption refused the file when some rows had an extra column
        self.assertEqual({tuple(sorted(r)) for r in rows}, {("completion", "lang", "prompt", "task")})
        self.assertEqual(rep["by_source"], {"generated with exact labels": 6, "advisory_generated": 5})

    def test_a_rehearsal_file_is_small_but_checked_on_the_complete_file(self):
        gen = [advisory("fr", i) for i in range(3)] + [advisory("en", 1), advisory("pcm", 1)]
        out = str(self.build / "agro" / "train_upload.jsonl")
        rep = pd.main("agro", [], out, [self.write("adv.jsonl", gen)], quality={"max_advisory_share": 0.9},
                      rehearsal_per_task=2)  # tiny file: the 50% cap would trim the advice (3,076 vs 3,600 for real)
        self.assertEqual(rep["by_task"], {"agro_unit_price": 2, "advisory": 5})
        self.assertEqual(rep["rehearsal"], {"per_task": 2, "complete_file_rows": 11, "left_out": 4})
        self.assertEqual(rep["coverage_problems"], [])
        self.assertGreater(rep["tokens_estimate"], 0)

    def test_too_many_rejected_rows_stop_the_launch(self):
        gen = [advisory("fr", 1)] + [{"enhanced_prompt": "What is cobalt perchlorate?", "enhanced_completion": "A salt."}] * 3
        rep = pd.main("agro", [], str(self.build / "agro" / "t.jsonl"), [self.write("adv.jsonl", gen)], quality={})
        self.assertTrue(any("3 of the 4 generated advisory rows" in p for p in rep["gate_problems"]))


if __name__ == "__main__":
    unittest.main()
