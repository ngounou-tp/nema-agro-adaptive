"""Advisory data generation (automation/advisory.py) and how it reaches the training file (automation/train.py).

No network: the Adaption client is a fake. Run:  python -m unittest tests.test_advisory_automation
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from automation import advisory, train
from tests.test_train import PRICE_INSTR, FakeAdaption, augmented_rows

BRIEF = "Create a training dataset for NEMA-Agro, an agricultural assistant for farmers in Cameroon."
SETTINGS = {"prompt_file": "configs/advisory_prompt_agro.txt", "rows": 100, "domain_keywords": ["agri"], "domains": [],
            "languages": {"fr": {"share": 0.45, "instruction": "French part."},
                          "en": {"share": 0.30, "instruction": "English part."},
                          "pcm": {"share": 0.25, "instruction": "Pidgin part."}},
            "quality": {"min_total_rows": 0, "min_advisory_rows": 0, "max_advisory_share": 0.9}}
ADVICE = {"fr": ("Comment bien sécher mon maïs {i} ?", "Séchez le maïs au soleil sur une bâche, jamais sur le sol."),
          "en": ("How do I store my beans against weevils {i}?", "Dry the beans well and store them in airtight bags."),
          "pcm": ("Abeg, how I go do for my cocoa wey e di rotten {i}?", "Pick the sick pods every week and bury them.")}


class FakeWithInvent(FakeAdaption):
    def __init__(self, statuses=("running", "succeeded"), domains=("agriculture", "medical"), credits=10 ** 6,
                 no_id=False):
        super().__init__()
        self.invented, self.statuses = [], list(statuses)
        outer = self
        datasets = self.datasets
        base_list = datasets.list

        def invent(**kw):
            outer.invented.append(kw)
            if kw["estimate"]:
                return SimpleNamespace(id=None, status=None, estimated_credits=kw["rows"] * 2.0,
                                       available_credits=credits, constraints=None, constraints_status=None)
            lang = kw["name"].split("-")[3]
            return SimpleNamespace(id=None if no_id else f"adv-{lang}-{len(outer.invented)}", status="pending",
                                   estimated_credits=0,
                                   available_credits=0, constraints=SimpleNamespace(language=lang),
                                   constraints_status="applied")

        def invent_domains():
            return SimpleNamespace(domains=[SimpleNamespace(code=d, title=d.title(), subdomains=[]) for d in domains])

        def get_status(dataset_id):
            st = outer.statuses.pop(0) if len(outer.statuses) > 1 else outer.statuses[0]
            return SimpleNamespace(status=st, row_count=3 if st == "succeeded" else None)

        def listing(limit):
            return base_list(limit) + [SimpleNamespace(dataset_id="adv-big", name="nema-agro-advisory-fr-aaaa",
                                                       row_count=10 ** 7, status="succeeded", created_at="2026-12-14")]

        class Download:
            @staticmethod
            def download(dataset_id, file_format):
                class Resp:
                    def __enter__(self):
                        return self

                    def __exit__(self, *a):
                        return False

                    def stream_to_file(self, path):
                        if dataset_id.startswith("adv-"):
                            lang = dataset_id.split("-")[1]
                            p, c = ADVICE[lang]
                            rows = [{"enhanced_prompt": p.format(i=i), "enhanced_completion": c} for i in range(3)]
                        else:
                            rows = outer.augmented
                        Path(path).write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
                return Resp()

        datasets.invent, datasets.invent_domains, datasets.get_status = invent, invent_domains, get_status
        datasets.list, datasets.with_streaming_response = listing, Download


class AdvisoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.root = Path(self.tmp.name)
        (root / "configs").mkdir()
        (root / "data" / "build" / "agro").mkdir(parents=True)
        (root / "configs" / "advisory_prompt_agro.txt").write_text(BRIEF, encoding="utf-8")
        (root / "configs" / "advisory_agro.json").write_text(json.dumps(SETTINGS), encoding="utf-8")
        self.cfg_file = root / "configs" / "project_agro.json"
        self.cfg_file.write_text(json.dumps({"base_model": "REPLACE"}), encoding="utf-8")
        gold = json.loads(augmented_rows(1)[0]["completion"])
        seed = [{"prompt": f"{PRICE_INSTR}\nQuestion: A seller offers 3 bags of maize.", "completion": json.dumps(gold),
                 "task": "agro_unit_price", "lang": "en"}]
        (root / "data" / "build" / "agro" / "adaption_seed.jsonl").write_text(json.dumps(seed[0]), encoding="utf-8")
        (root / "data" / "build" / "agro" / "test.jsonl").write_text("", encoding="utf-8")
        self.fake = FakeWithInvent()
        from src import previous_data
        self.dispatched = []
        self.patches = [mock.patch.object(advisory, "ROOT", root), mock.patch.object(train, "ROOT", root),
                        mock.patch.object(previous_data, "BUILD", root / "data" / "build"),
                        mock.patch.object(previous_data, "ROOT", root),
                        mock.patch("automation.common.cfg_path", lambda p: root / "configs" / f"project_{p}.json"),
                        mock.patch.object(advisory, "client", lambda: self.fake),
                        mock.patch.object(train, "client", lambda: self.fake),
                        mock.patch.object(advisory.time, "sleep", lambda s: None),
                        mock.patch.object(train, "dispatch", lambda wf, inputs: self.dispatched.append(inputs) or "url"),
                        mock.patch.dict(os.environ, {"PROJECT": "agro", "ADAPTION_API_KEY": "x", "GITHUB_OUTPUT": "",
                                                     "GITHUB_STEP_SUMMARY": "", "GITHUB_TOKEN": "", "ADVISORY": "reuse"})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def cfg(self):
        return json.loads(self.cfg_file.read_text(encoding="utf-8"))

    def real(self):
        return [kw for kw in self.fake.invented if not kw["estimate"]]

    def test_estimate_creates_nothing(self):
        advisory.estimate()
        self.assertEqual([kw["estimate"] for kw in self.fake.invented], [True, True, True])
        self.assertFalse(any("idempotency_key" in kw for kw in self.fake.invented))  # never the real request's key
        self.assertEqual({tuple(kw["domains"]) for kw in self.fake.invented}, {("agriculture",)})  # locked, not inferred
        self.assertNotIn("advisory_data", self.cfg())

    def test_generate_makes_one_request_per_language_and_records_it(self):
        parts = advisory.generate()
        sent = {kw["name"].split("-")[3]: kw for kw in self.real()}
        self.assertEqual({k: v["rows"] for k, v in sent.items()}, {"fr": 45, "en": 30, "pcm": 25})
        self.assertIn("French part.", sent["fr"]["dataset_prompt"])
        self.assertTrue(sent["fr"]["dataset_prompt"].startswith(BRIEF))
        self.assertEqual(len({kw["idempotency_key"] for kw in sent.values()}), 3)
        self.assertEqual({p["status"] for p in parts.values()}, {"succeeded"})
        rec = self.cfg()["advisory_data"]
        self.assertEqual(rec["domains"], ["agriculture"])
        self.assertEqual(sorted(rec["parts"]), ["en", "fr", "pcm"])

    def test_running_again_with_the_same_brief_charges_nothing(self):
        advisory.generate()
        n = len(self.fake.invented)
        advisory.generate()
        self.assertEqual(len(self.fake.invented), n)

    def test_a_new_brief_makes_new_requests(self):
        advisory.generate()
        (self.root / "configs" / "advisory_prompt_agro.txt").write_text(BRIEF + " Also cover oil palm.", encoding="utf-8")
        advisory.generate()
        self.assertEqual(len(self.real()), 6)

    def test_not_enough_credits_stops_before_any_request(self):
        self.fake = FakeWithInvent(credits=10)
        with self.assertRaises(SystemExit):
            advisory.generate()
        self.assertEqual(self.real(), [])
        self.assertNotIn("advisory_data", self.cfg())

    def test_the_training_reserve_is_never_spent_on_advisory_data(self):
        # 100 rows cost 200 credits here: 250 available would pay for them, but not with 100 kept for training
        self.fake = FakeWithInvent(credits=250)
        (self.root / "configs" / "advisory_agro.json").write_text(json.dumps({**SETTINGS, "credit_reserve": 100}),
                                                                   encoding="utf-8")
        with self.assertRaises(SystemExit):
            advisory.generate()
        self.assertEqual(self.real(), [])
        self.fake = FakeWithInvent(credits=300)
        advisory.generate()
        self.assertEqual(len(self.real()), 3)

    def test_no_dataset_id_stops(self):
        self.fake = FakeWithInvent(no_id=True)
        with self.assertRaises(SystemExit):
            advisory.generate()

    def test_no_agriculture_domain_stops(self):
        self.fake = FakeWithInvent(domains=("medical", "legal"))
        with self.assertRaises(SystemExit):
            advisory.estimate()

    def test_a_failed_part_stops_and_only_it_is_requested_again(self):
        self.fake.statuses = ["failed"]
        with self.assertRaises(SystemExit):
            advisory.generate()
        first = {kw["idempotency_key"] for kw in self.real()}
        self.fake.statuses = ["succeeded"]
        advisory.generate()
        self.assertEqual(len(self.real()), 6)  # the three parts were failed: all three are requested again...
        self.assertFalse(first & {kw["idempotency_key"] for kw in self.real()[3:]})  # ...under new keys
        self.assertEqual({p["attempt"] for p in self.cfg()["advisory_data"]["parts"].values()}, {1})

    def test_generation_longer_than_the_job_continues_in_a_new_run(self):
        self.fake.statuses = ["running"]
        with mock.patch.dict(os.environ, {"WAIT_MIN": "0", "TRAIN_STAGE": "launch"}):
            self.assertIsNone(advisory.generate())
        self.assertEqual(self.dispatched, [{"stage": "launch", "advisory": "reuse"}])

    def test_reuse_without_a_record_stops(self):
        with self.assertRaises(SystemExit):
            advisory.wait()

    def test_the_training_file_gets_the_advice_and_never_picks_it_as_previous_data(self):
        advisory.generate()
        train.plan()
        rows = [json.loads(l) for l in open(train.training_file("agro"), encoding="utf-8")]
        self.assertEqual(sum(r["task"] == "advisory" for r in rows), 9)  # 3 per language
        picked = train.pick_previous(self.fake.datasets.list(limit=100), "agro", [])
        self.assertEqual([d.dataset_id for d in picked], ["aug"])
        with mock.patch.dict(os.environ, {"ADVISORY": "none"}):
            self.assertEqual(advisory.recorded_ids("agro"), [])

    def test_a_failed_quality_gate_stops_the_launch_before_any_upload(self):
        advisory.generate()
        settings = {**SETTINGS, "quality": {"min_total_rows": 10 ** 6}}
        (self.root / "configs" / "advisory_agro.json").write_text(json.dumps(settings), encoding="utf-8")
        train.plan()  # a plan only shows it
        with self.assertRaises(SystemExit):
            train.launch()
        self.assertFalse(self.fake.uploaded)

    def test_a_successful_run_writes_the_measured_composition_into_the_card_rows(self):
        advisory.generate()
        self.assertEqual(train.launch(), "run-2")
        steps = {r[0]: r for r in self.cfg()["training_steps"]}
        self.assertIn("9 advisory rows", steps[train.COMPOSITION_STEP][2])
        self.assertIn("one request per language", steps[train.INVENT_STEP][2])
        self.assertIn("9 advisory rows", self.cfg()["how_made"])

    def write_profile(self, name="budget"):
        profiles = {"budget": {"warm_start": {"hf_repo": "me/lora", "revision": "abc12345"},
                               "learning_rate": 5e-5, "n_epochs": 1, "max_iterations": 1, "rehearsal_per_task": 1,
                               "min_total_rows": 0},
                    "full": {"warm_start": None, "learning_rate": 1e-4, "n_epochs": 3, "max_iterations": 3,
                             "rehearsal_per_task": None, "min_total_rows": 0}}
        (self.root / "configs" / "train_agro.json").write_text(json.dumps({"profile": name, "profiles": profiles}),
                                                               encoding="utf-8")

    def test_the_budget_profile_continues_from_the_released_adapter_on_a_small_file(self):
        from automation import warm_start
        from tests.test_warm_start import FakeHub
        self.write_profile()
        hub = FakeHub()
        hub.commits["abc12345"] = hub.commits["sha-main-0"]  # the pinned revision of the profile
        advisory.generate()
        with mock.patch.object(warm_start, "hub", lambda: hub),                 mock.patch.object(train, "warm_start_check", lambda s: []):
            self.assertEqual(train.launch(), "run-2")
        sent = self.fake.created[-1]
        # the two fields the API takes; the revision is the clean branch holding only the adapter files
        self.assertEqual(sent["warm_start"], {"hf_repo": "me/lora",
                                              "revision": hub.branches["warm-start-abc12345"][0]})
        self.assertEqual((sent["hyperparams"]["n_epochs"], sent["hyperparams"]["learning_rate"], sent["max_iterations"]),
                         (1.0, 5e-5, 1))
        rows = [json.loads(l) for l in open(train.training_file("agro"), encoding="utf-8")]
        self.assertEqual(sum(r["task"] == "agro_unit_price" for r in rows), 1)  # rehearsal sample of 1 per task
        steps = {r[0]: r for r in self.cfg()["training_steps"]}
        self.assertIn("continued from the released adapter `me/lora`", steps[train.COMPOSITION_STEP][2])

    def test_a_value_typed_in_the_form_wins_over_the_profile(self):
        self.write_profile()
        with mock.patch.dict(os.environ, {"EPOCHS": "2", "MAX_ITERATIONS": "", "LEARNING_RATE": ""}):
            s = train.settings({}, train.train_profile("agro"))
        self.assertEqual((s["hyperparams"]["n_epochs"], s["max_iterations"], s["profile"]), (2.0, 1, "budget"))

    def test_the_full_profile_sends_no_warm_start(self):
        self.write_profile("full")
        s = train.settings({}, train.train_profile("agro"))
        self.assertNotIn("warm_start", s)
        self.assertEqual((s["hyperparams"]["n_epochs"], s["max_iterations"]), (3.0, 3))

    def test_an_unknown_profile_stops(self):
        self.write_profile()
        with mock.patch.dict(os.environ, {"TRAIN_PROFILE": "cheap"}), self.assertRaises(SystemExit):
            train.train_profile("agro")

    def test_waits_end_before_the_job_limit(self):
        from automation.common import deadline
        with mock.patch.dict(os.environ, {"JOB_STARTED": str(advisory.time.time() - 340 * 60)}):
            self.assertLessEqual(deadline(300), advisory.time.time())
        with mock.patch.dict(os.environ, {"JOB_STARTED": ""}):
            self.assertGreater(deadline(1), advisory.time.time())


if __name__ == "__main__":
    unittest.main()
