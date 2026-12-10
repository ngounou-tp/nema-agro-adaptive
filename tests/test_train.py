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


class FakeAdaption:
    def __init__(self, statuses=("running", "succeeded")):
        self.created = []
        self.uploaded = []
        self._statuses = list(statuses)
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

        self.autoscientist, self.datasets = Auto(), Datasets()


class TrainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "configs").mkdir()
        (root / "data" / "build" / "agro").mkdir(parents=True)
        self.cfg_file = root / "configs" / "project_agro.json"
        self.cfg_file.write_text(json.dumps({"base_model": "REPLACE (e.g. Qwen/...)"}), encoding="utf-8")
        rows = [{"prompt": "p1", "completion": "<think>\n1 x 2 = 2\n</think>\n\n{}", "task": "agro_unit_price"},
                {"prompt": "p2", "completion": "{}", "task": "agro_symptom_triage"}]
        (root / "data" / "build" / "agro" / "adaption_seed.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        self.fake = FakeAdaption()
        self.patches = [mock.patch.object(train, "ROOT", root),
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

    def test_plan_spends_nothing(self):
        rep, s, prev = train.plan()
        self.assertEqual((rep["rows"], rep["with_steps"]), (2, 1))
        self.assertEqual(s["model"], train.DEFAULT_MODEL)  # placeholder in the config -> default
        self.assertFalse(self.fake.created or self.fake.uploaded)

    def test_launch_uploads_raw_trains_and_records_the_run(self):
        self.assertEqual(train.launch(), "run-2")
        name, kw = self.fake.uploaded[0]
        self.assertEqual((name, kw["processing_mode"]), ("adaption_seed.jsonl", "raw"))
        sent = self.fake.created[0]
        self.assertEqual(sent["model"], "Qwen/Qwen3-4B-Base")
        self.assertEqual(sent["hyperparams"]["learning_rate"], 1e-4)
        self.assertFalse(sent["hyperparams"]["train_on_inputs"])
        self.assertTrue(sent["idempotency_key"])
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
