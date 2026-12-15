"""Runs started in the Adaption app are picked up and published (automation/sync.py). No network: fakes everywhere.

Run:  python -m unittest tests.test_sync
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from automation import sync, train

NOW = datetime.now(timezone.utc)


def run(rid, status="succeeded", hours_ago=1.0, ended_min_ago=60, win=0.92):
    return SimpleNamespace(id=rid, status=status, model="Qwen/Qwen3-4B-Base", dataset_id=f"ds-{rid}",
                           created_at=NOW - timedelta(hours=hours_ago), completed_at=NOW - timedelta(minutes=ended_min_ago),
                           iterations_completed=1, max_iterations=1, best_win_rate=win, error=None,
                           best_hyperparams=SimpleNamespace(model_dump=lambda **kw: {"n_epochs": 1.0}))


class FakeClient:
    def __init__(self, runs):
        self.runs = runs
        self.autoscientist = SimpleNamespace(list=lambda limit: list(self.runs))
        names = {"ds-app-38k": ("nema-agro-train-38k", 38000, None),
                 "ds-minted": ("my dataset (augmented by AutoScientist)", 38412, "f8b9009c")}
        self.datasets = SimpleNamespace(get=lambda i: SimpleNamespace(
            name=names.get(i, ("my app dataset", 5000, None))[0], row_count=names.get(i, ("", 5000, None))[1],
            source_dataset_id=names.get(i, ("", 0, None))[2]))
        self.autoscientist.get = lambda rid: next(r for r in self.runs if r.id == rid)


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "configs").mkdir()
        self.root = root
        self.cfg_file = root / "configs" / "project_agro.json"
        self.cfg_file.write_text(json.dumps({"adaption_run_id": "old", "training_steps": [["Seed data", "x", "y"]],
                                             "how_made": "run 2 text"}), encoding="utf-8")
        self.state = {"adaption_run_id": "old"}
        self.busy = False
        self.client = FakeClient([run("old", hours_ago=100), run("older", hours_ago=200)])
        self.out = root / "out.txt"
        self.patches = [mock.patch("automation.common.cfg_path", lambda p: root / "configs" / f"project_{p}.json"),
                        mock.patch("automation.common.ROOT", root),
                        mock.patch.object(sync, "load_state", lambda: self.state),
                        mock.patch.object(sync, "release_busy", lambda: self.busy),
                        mock.patch.object(train, "client", lambda: self.client),
                        mock.patch.dict(os.environ, {"PROJECT": "agro", "GITHUB_OUTPUT": str(self.out),
                                                     "GITHUB_STEP_SUMMARY": ""})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def cfg(self):
        return json.loads(self.cfg_file.read_text(encoding="utf-8"))

    def release(self):
        lines = self.out.read_text().splitlines() if self.out.exists() else []
        return [l for l in lines if l.startswith("release=")][-1] == "release=true"

    def test_a_new_app_run_is_recorded_and_released(self):
        self.client.runs.append(run("app-1"))
        sync.main()
        self.assertTrue(self.release())
        cfg = self.cfg()
        self.assertEqual(cfg["adaption_run_id"], "app-1")
        self.assertEqual((cfg["adaption_training"]["source"], cfg["adaption_training"]["status"]), ("Adaption app", "succeeded"))
        steps = {r[0]: r for r in cfg["training_steps"]}
        self.assertIn("started in the Adaption app on the dataset 'my app dataset' (5000 rows)", steps[train.COMPOSITION_STEP][2])
        self.assertIn("trained in the Adaption app", cfg["how_made"])
        self.assertEqual(cfg["synced_runs"]["app-1"], "released")

    def test_a_failed_attempt_after_the_good_run_does_not_hide_it(self):
        self.client.runs += [run("app-38k", hours_ago=5), run("later-try", status="failed", hours_ago=1)]
        sync.main()
        self.assertTrue(self.release())
        self.assertEqual(self.cfg()["adaption_run_id"], "app-38k")

    def test_the_run_can_be_named_by_its_dataset(self):
        good = run("app-38k", hours_ago=5)
        good.dataset_id = "ds-app-38k"
        self.client.runs += [run("app-small", hours_ago=2), good]
        with mock.patch.dict(os.environ, {"SYNC_DATASET": "nema-agro-train-38k"}):
            sync.main()
        self.assertTrue(self.release())
        self.assertEqual(self.cfg()["adaption_run_id"], "app-38k")
        self.assertIn("'nema-agro-train-38k' (38000 rows)", {r[0]: r for r in self.cfg()["training_steps"]}
                      [train.COMPOSITION_STEP][2])

    def test_the_run_can_be_named_by_id_even_right_after_it_ended(self):
        self.client.runs += [run("app-1", ended_min_ago=2), run("app-2", hours_ago=0.5)]
        with mock.patch.dict(os.environ, {"SYNC_RUN_ID": "app-1"}):
            sync.main()
        self.assertTrue(self.release())
        self.assertEqual(self.cfg()["adaption_run_id"], "app-1")

    def test_a_run_on_the_dataset_autoscientist_made_matches_the_dataset_it_came_from(self):
        good = run("app-run", hours_ago=3)
        good.dataset_id = "ds-minted"  # augmented by the run itself, from f8b9009c
        self.client.runs += [good, run("other", hours_ago=1)]
        with mock.patch.dict(os.environ, {"SYNC_DATASET": "f8b9009c"}):
            sync.main()
        self.assertTrue(self.release())
        self.assertEqual(self.cfg()["adaption_run_id"], "app-run")

    def test_the_request_file_names_the_run_once_then_is_cleared(self):
        good = run("app-run", hours_ago=3)
        good.dataset_id = "ds-minted"
        self.client.runs += [good, run("newer", hours_ago=1)]
        req = self.root / "configs" / "sync_request.txt"
        req.write_text("Why: publish the app run\ndataset: f8b9009c\n", encoding="utf-8")
        sync.main()
        self.assertEqual(self.cfg()["adaption_run_id"], "app-run")  # not "newer": the request named the dataset
        self.assertEqual(req.read_text(encoding="utf-8"), "Why: publish the app run\n")

    def test_an_unknown_dataset_stops_with_the_runs_that_exist(self):
        self.client.runs.append(run("app-1"))
        with mock.patch.dict(os.environ, {"SYNC_DATASET": "nope"}), self.assertRaises(SystemExit):
            sync.main()

    def test_running_twice_releases_once(self):
        self.client.runs.append(run("app-1"))
        sync.main()
        self.out.unlink()
        sync.main()
        self.assertFalse(self.release())

    def test_a_run_still_training_is_only_noted(self):
        self.client.runs.append(run("app-1", status="running"))
        sync.main()
        self.assertFalse(self.release())
        self.assertEqual(self.cfg()["synced_runs"], {"app-1": "running"})
        self.assertEqual(self.cfg()["adaption_run_id"], "old")

    def test_a_failed_run_is_not_published(self):
        self.client.runs.append(run("app-1", status="failed"))
        sync.main()
        self.assertFalse(self.release())
        self.assertEqual(self.cfg()["adaption_run_id"], "old")

    def test_nothing_newer_than_the_published_run(self):
        sync.main()
        self.assertFalse(self.release())
        self.assertNotIn("synced_runs", self.cfg())

    def test_a_run_that_just_ended_is_left_to_the_train_workflow(self):
        self.client.runs.append(run("app-1", ended_min_ago=3))
        sync.main()
        self.assertFalse(self.release())

    def test_no_second_release_while_one_is_running(self):
        self.client.runs.append(run("app-1"))
        self.busy = True
        sync.main()
        self.assertFalse(self.release())
        self.assertEqual(self.cfg()["adaption_run_id"], "old")  # recorded at the next tick, when Release is free

    def test_a_run_launched_without_then_release_stays_unpublished(self):
        self.client.runs.append(run("wf-1"))
        cfg = self.cfg()
        cfg["adaption_training"] = {"run_id": "wf-1", "status": "succeeded", "then_release": False}
        self.cfg_file.write_text(json.dumps(cfg), encoding="utf-8")
        sync.main()
        self.assertFalse(self.release())

    def test_the_train_workflows_own_record_is_kept(self):
        self.client.runs.append(run("wf-1"))
        cfg = self.cfg()
        cfg["adaption_training"] = {"run_id": "wf-1", "status": "running", "composition": {}, "source": "workflow"}
        self.cfg_file.write_text(json.dumps(cfg), encoding="utf-8")
        sync.main()
        self.assertTrue(self.release())
        self.assertEqual(self.cfg()["adaption_training"]["source"], "workflow")  # not overwritten by the app record


if __name__ == "__main__":
    unittest.main()
