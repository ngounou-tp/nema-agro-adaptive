"""Train workflow (automation/train.py) and how Release picks up the new run (automation/resolve.py).

No network: the Adaption client is a fake. Run:  python -m unittest tests.test_train
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from automation import resolve, train


def run(status="succeeded", rid="run-2", win=0.9):
    return SimpleNamespace(id=rid, status=status, model="Qwen/Qwen3-4B-Base", iterations_completed=3, max_iterations=3,
                           best_win_rate=win, error=None)


PRICE_INSTR = "Task: agro_unit_price. Return JSON."


def augmented_rows(n):
    """An augmented dataset as Adaption returns it: prompt/completion only, no task or language columns."""
    return [{"prompt": f"{PRICE_INSTR}\nQuestion: A seller offers 2 buckets of beans at {1000 + i} francs each.",
             "completion": json.dumps({"total_price": 2 * (1000 + i), "quantity_kg": None, "price_per_kg": None,
                                       "reference_price_per_kg": 300, "difference_pct": None})} for i in range(n)]


class FakeAdaption:
    def __init__(self, statuses=("running", "succeeded"), augmented=40):
        self.created = []
        self.uploaded = []
        self._statuses = list(statuses)
        self.augmented = augmented_rows(augmented)
        outer = self

        class Auto:
            def list_models(self):
                return SimpleNamespace(models=[SimpleNamespace(id="Qwen/Qwen3-4B-Base", api_model_size="4B",
                                                               methods=["sft"], train_with_reasoning=False)])

            def recommend_hyperparams(self, **kw):
                return {"learning_rate": 1e-5}

            def create(self, **kw):
                outer.created.append(kw)
                return run("pending")

            def get(self, rid):
                return run(outer._statuses.pop(0) if len(outer._statuses) > 1 else outer._statuses[0], rid)

        class Datasets:
            def upload_file(self, path, **kw):
                outer.uploaded.append((Path(path).name, kw))
                return SimpleNamespace(dataset_id="ds-1")

            def wait_for_completion(self, dataset_id, timeout):
                return SimpleNamespace(status="succeeded")

            def list(self, limit):
                ds = lambda i, name, n: SimpleNamespace(dataset_id=i, name=name, row_count=n, status="succeeded",  # noqa: E731
                                                        created_at="2026-11-20")
                return [ds("small", "cameroon_agro_marketplace_ner", 3), ds("aug", "augmented", len(outer.augmented)),
                        ds("mine", "nema-agro-train-abcd1234", 10 ** 6)] + [
                    ds("ds-1", kw["name"], 10) for _, kw in outer.uploaded]  # files uploaded so far, as the API lists them

            class with_streaming_response:  # noqa: N801 - mirrors the SDK attribute
                @staticmethod
                def download(dataset_id, file_format):
                    class Resp:
                        def __enter__(self):
                            return self

                        def __exit__(self, *a):
                            return False

                        def stream_to_file(self, path):
                            Path(path).write_text("\n".join(json.dumps(r) for r in outer.augmented), encoding="utf-8")
                    return Resp()

        self.autoscientist, self.datasets = Auto(), Datasets()


class TrainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "configs").mkdir()
        (root / "data" / "build" / "agro").mkdir(parents=True)
        self.cfg_file = root / "configs" / "project_agro.json"
        self.cfg_file.write_text(json.dumps({"base_model": "REPLACE (e.g. Qwen/...)"}), encoding="utf-8")
        gold = json.loads(augmented_rows(1)[0]["completion"])
        rows = [{"prompt": f"{PRICE_INSTR}\nQuestion: A seller offers 3 bags of maize.", "completion": "<think>\n1 x 2 = 2\n</think>\n\n" + json.dumps(gold),
                 "task": "agro_unit_price", "lang": "en"},
                {"prompt": "p2", "completion": "{}", "task": "agro_symptom_triage"}]
        (root / "data" / "build" / "agro" / "adaption_seed.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        (root / "data" / "build" / "agro" / "test.jsonl").write_text(json.dumps(
            {"task": "agro_unit_price", "lang": "en", "context": "", "prompt": augmented_rows(1)[0]["prompt"],
             "completion": "{}"}), encoding="utf-8")
        self.fake = FakeAdaption()
        from src import previous_data
        self.patches = [mock.patch.object(train, "ROOT", root),
                        mock.patch.object(previous_data, "BUILD", root / "data" / "build"),
                        mock.patch.object(previous_data, "ROOT", root),  # no advisory settings: default gates
                        mock.patch("automation.common.cfg_path", lambda p: root / "configs" / f"project_{p}.json"),
                        mock.patch.object(train, "client", lambda: self.fake),
                        mock.patch.object(train.time, "sleep", lambda s: None),
                        mock.patch.dict(os.environ, {"PROJECT": "agro", "ADAPTION_API_KEY": "x", "GITHUB_OUTPUT": "",
                                                     "GITHUB_STEP_SUMMARY": "", "GITHUB_TOKEN": ""})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def cfg(self):
        return json.loads(self.cfg_file.read_text(encoding="utf-8"))

    def test_plan_spends_nothing_and_keeps_the_augmented_data(self):
        rep, s, prev = train.plan()
        # 2 new rows + 40 augmented, minus the 1 augmented row that is in the test set
        self.assertEqual(rep["rows"], 41)
        self.assertEqual(s["model"], train.DEFAULT_MODEL)  # placeholder in the config -> default
        self.assertFalse(self.fake.created or self.fake.uploaded)

    def test_the_largest_dataset_is_kept_never_one_this_workflow_uploaded(self):
        picked = train.pick_previous(self.fake.datasets.list(limit=100), "agro", [])
        self.assertEqual([d.dataset_id for d in picked], ["aug"])
        picked = train.pick_previous(self.fake.datasets.list(limit=100), "agro", ["small"])
        self.assertEqual([d.dataset_id for d in picked], ["small"])
        with self.assertRaises(SystemExit):
            train.pick_previous(self.fake.datasets.list(limit=100), "agro", ["gone"])

    def test_the_run_is_followed_to_the_augmented_version_it_trained_on(self):
        ds = lambda i, name, n, day: SimpleNamespace(dataset_id=i, name=name, row_count=n, status="succeeded",  # noqa: E731
                                                     created_at=f"2026-12-0{day} 09:00:00+00:00")
        datasets = [ds("5e8b", "ner (augmented)", 31919, 1), ds("7cd5", "ner (augmented)", 31023, 2),
                    ds("6c41", "ner", 2147, 1), ds("late", "ner (augmented)", 40000, 5)]
        run = SimpleNamespace(dataset_id="6c41", created_at="2026-12-02 12:00:00+00:00")
        self.assertEqual(train.trained_version(datasets, run), "7cd5")

    def test_stops_when_the_augmented_dataset_is_too_small(self):
        with mock.patch.dict(os.environ, {"MIN_PREVIOUS_ROWS": "31000"}), self.assertRaises(SystemExit):
            train.plan()
        self.assertFalse(self.fake.created or self.fake.uploaded)

    def test_stops_when_the_new_file_would_be_less_varied(self):
        # augmented rows whose labels are all damaged: keeping none would shrink the unit-price task
        self.fake.augmented = [{"prompt": r["prompt"], "completion": "not json"} for r in augmented_rows(5)]
        with self.assertRaises(SystemExit):
            train.plan()
        self.assertFalse(self.fake.uploaded)

    def test_launch_uploads_raw_trains_and_records_the_run(self):
        self.assertEqual(train.launch(), "run-2")
        name, kw = self.fake.uploaded[0]
        self.assertEqual((name, kw["processing_mode"]), ("train_upload.jsonl", "raw"))
        sent = self.fake.created[0]
        self.assertEqual(sent["model"], "Qwen/Qwen3-4B-Base")
        self.assertEqual(sent["hyperparams"]["learning_rate"], 1e-4)
        self.assertFalse(sent["hyperparams"]["train_on_inputs"])
        self.assertTrue(sent["idempotency_key"])
        self.assertNotIn("column_mapping", sent)  # Adaption renames a raw upload's columns: naming ours is refused
        cfg = self.cfg()
        self.assertEqual(cfg["adaption_run_id"], "run-2")
        self.assertEqual(cfg["adaption_training"]["status"], "succeeded")

    def test_the_same_file_is_never_trained_twice_by_accident(self):
        train.launch()
        self.fake.created.clear()
        self.assertEqual(train.launch(), "run-2")
        self.assertEqual(self.fake.created, [])

    def test_force_retrain_trains_again(self):
        train.launch()
        with mock.patch.dict(os.environ, {"FORCE_RETRAIN": "true"}):
            train.launch()
        self.assertEqual(len(self.fake.created), 2)

    def test_a_rerun_after_a_failed_run_trains_again_under_a_new_key(self):
        self.fake._statuses = ["failed"]
        with self.assertRaises(SystemExit):
            train.launch()
        self.fake._statuses = ["running", "succeeded"]
        self.assertEqual(train.launch(), "run-2")
        first, second = (kw["idempotency_key"] for kw in self.fake.created)
        self.assertNotEqual(first, second)
        self.assertEqual(second, f"{first}:1")
        self.assertEqual(len(self.fake.uploaded), 1)  # the same training file is not uploaded twice

    def test_epochs_come_from_the_workflow_form(self):
        with mock.patch.dict(os.environ, {"EPOCHS": "1", "MAX_ITERATIONS": "1"}):
            s = train.settings({})
        self.assertEqual((s["hyperparams"]["n_epochs"], s["max_iterations"]), (1.0, 1))

    def test_same_settings_give_the_same_idempotency_key(self):
        s = train.settings({})
        self.assertEqual(train.idempotency_key("abc", s), train.idempotency_key("abc", s))
        self.assertNotEqual(train.idempotency_key("abc", s), train.idempotency_key("abd", s))

    def test_failed_run_stops_with_a_message(self):
        self.fake._statuses = ["failed"]
        with self.assertRaises(SystemExit):
            train.wait("run-9")
        self.assertEqual(self.cfg()["adaption_training"]["status"], "failed")
        self.assertNotIn("adaption_run_id", self.cfg())

    def test_time_limit_hands_over_with_the_run_id(self):
        self.fake._statuses = ["running"]
        sent = []
        with mock.patch.dict(os.environ, {"WAIT_MIN": "0"}), \
                mock.patch.object(train, "dispatch", lambda wf, inputs: sent.append((wf, inputs)) or "url"):
            self.assertIsNone(train.wait("run-7"))
        self.assertEqual(sent[0][0], "train.yml")
        self.assertEqual((sent[0][1]["stage"], sent[0][1]["run_id"]), ("wait", "run-7"))

    def test_unknown_model_is_refused_before_anything_is_spent(self):
        with mock.patch.dict(os.environ, {"TRAIN_MODEL": "Qwen/Nope"}), self.assertRaises(SystemExit):
            train.launch()
        self.assertFalse(self.fake.created or self.fake.uploaded)


class ResolveCopyTests(unittest.TestCase):
    def test_copy_rules(self):
        never = lambda: self.fail("history read without need")  # noqa: E731
        self.assertTrue(resolve.needs_copy(False, "", never))             # adapter not on Hugging Face yet
        self.assertFalse(resolve.needs_copy(True, "", never))             # no run chosen: keep what is published
        self.assertTrue(resolve.needs_copy(True, "run-2", lambda: False))  # new run, not copied yet
        self.assertFalse(resolve.needs_copy(True, "run-2", lambda: True))  # already copied

    def test_adapter_history_names_the_run(self):
        api = SimpleNamespace(list_repo_commits=lambda repo: [SimpleNamespace(title="LoRA adapter from Adaption AutoScientist run run-2"),
                                                               SimpleNamespace(title="initial commit")])
        self.assertTrue(resolve.adapter_has_run(api, "u/r", "run-2"))
        self.assertFalse(resolve.adapter_has_run(api, "u/r", "run-3"))


if __name__ == "__main__":
    unittest.main()
