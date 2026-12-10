import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import automation.promo as promo

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "save_to_repo.sh"
BASH = shutil.which("bash")


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@unittest.skipUnless(BASH and shutil.which("git"), "needs bash and git")
class SaveToRepoTests(unittest.TestCase):
    """The release jobs leave tracked files modified; `git pull --rebase` used to refuse, so nothing was ever pushed."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.remote = self.tmp / "remote.git"
        git(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.work = self.tmp / "work"
        git(self.tmp, "clone", "-q", str(self.remote), str(self.work))
        for k, v in (("user.email", "t@t"), ("user.name", "t"), ("core.autocrlf", "false")):
            git(self.work, "config", k, v)
        (self.work / "tracked.json").write_text("{}\n")
        git(self.work, "add", "tracked.json")
        git(self.work, "commit", "-qm", "init")
        git(self.work, "push", "-q", "-u", "origin", "HEAD:main")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_script(self, *paths):
        env = {**os.environ, "GITHUB_STEP_SUMMARY": ""}
        return subprocess.run([BASH, str(SCRIPT), "release(agro): results", *paths], cwd=self.work,
                              capture_output=True, text=True, env=env)

    def test_pushes_although_other_tracked_files_are_modified_and_remote_moved(self):
        other = self.tmp / "other"  # someone pushed meanwhile (e.g. the user edited the config on github.com)
        git(self.tmp, "clone", "-q", str(self.remote), str(other))
        git(other, "config", "user.email", "o@o"), git(other, "config", "user.name", "o")
        (other / "README.md").write_text("x\n")
        git(other, "add", "README.md"), git(other, "commit", "-qm", "edit"), git(other, "push", "-q")

        (self.work / "tracked.json").write_text('{"changed": true}\n')  # like configs/project_agro.json in CI
        (self.work / "results").mkdir()
        (self.work / "results" / "agro_review.json").write_text("{}\n")
        r = self.run_script("results/agro_*.json", "reports")  # `reports` does not exist: skipped
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("saved in the repo", r.stdout)
        pushed = git(self.remote, "ls-tree", "-r", "--name-only", "main")
        self.assertIn("results/agro_review.json", pushed)
        self.assertNotIn('"changed"', git(self.remote, "show", "main:tracked.json"))  # only the named files go
        self.assertIn('"changed"', (self.work / "tracked.json").read_text())         # and the local edit survives

    def test_nothing_to_save(self):
        r = self.run_script("results/agro_*.json")
        self.assertEqual(r.returncode, 0)
        self.assertIn("nothing new to save", r.stdout)


class PromoRecoveryTests(unittest.TestCase):
    def test_results_are_downloaded_when_missing(self):
        calls = []
        present = {"value": False}

        def fake_fetch():
            calls.append("fetch")
            present["value"] = True

        with mock.patch.object(promo, "missing_results", side_effect=lambda p: [] if present["value"] else ["agro_review.json"]), \
                mock.patch("automation.kaggle_eval.fetch", side_effect=fake_fetch), \
                mock.patch("automation.review.main", side_effect=lambda: calls.append("review")):
            self.assertEqual(promo.recover_results("agro"), [])
        self.assertEqual(calls, ["fetch", "review"])

    def test_unfinished_notebook_reports_what_is_missing(self):
        with mock.patch.object(promo, "missing_results", return_value=["agro_review.json"]), \
                mock.patch("automation.kaggle_eval.fetch", side_effect=SystemExit(1)), \
                mock.patch("automation.review.main") as rv:
            self.assertEqual(promo.recover_results("agro"), ["agro_review.json"])
        rv.assert_not_called()

    def test_nothing_downloaded_when_results_are_there(self):
        with mock.patch.object(promo, "missing_results", return_value=[]), \
                mock.patch("automation.kaggle_eval.fetch") as f:
            self.assertEqual(promo.recover_results("agro"), [])
        f.assert_not_called()


if __name__ == "__main__":
    unittest.main()
