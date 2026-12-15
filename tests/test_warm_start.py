"""The clean warm-start branch of the adapter repo (automation/warm_start.py). No network: the Hub is a fake.

Run:  python -m unittest tests.test_warm_start
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from automation import warm_start

REPO_FILES = [".gitattributes", "README.md", "adapter_config.json", "adapter_model.safetensors", "config.json",
              "tokenizer.json", "trainer_state.json", "agro_results.md"]


class FakeHub:
    """Branches -> (commit, files); every change makes a new commit, as on the Hub."""

    def __init__(self, files=REPO_FILES):
        self.branches = {"main": ("sha-main-0", list(files))}
        self.commits = {"sha-main-0": list(files)}
        self.calls = []

    def _files(self, revision):
        return self.branches[revision][1] if revision in self.branches else self.commits[revision]

    def list_repo_files(self, repo, revision=None):
        return list(self._files(revision or "main"))

    def list_repo_refs(self, repo):
        return SimpleNamespace(branches=[SimpleNamespace(name=n, target_commit=c) for n, (c, _) in self.branches.items()])

    def create_branch(self, repo, branch, revision):
        self.calls.append(("create_branch", branch, revision))
        self.branches[branch] = (revision, list(self._files(revision)))

    def delete_files(self, repo, delete_patterns, revision, commit_message):
        self.calls.append(("delete_files", revision, tuple(delete_patterns)))
        files = [f for f in self.branches[revision][1] if f not in delete_patterns]
        commit = f"sha-{revision}-{len(self.calls)}"
        self.commits[commit] = files
        self.branches[revision] = (commit, files)


class WarmStartTests(unittest.TestCase):
    def test_the_branch_holds_only_the_adapter_and_main_is_untouched(self):
        hub = FakeHub()
        commit = warm_start.clean_revision(hub, "me/lora", "sha-main-0")
        self.assertEqual(sorted(hub.commits[commit]), [".gitattributes", "adapter_config.json",
                                                       "adapter_model.safetensors"])
        self.assertEqual(hub.branches["main"], ("sha-main-0", REPO_FILES))
        self.assertIn("warm-start-sha-main", hub.branches)

    def test_running_twice_reuses_the_branch(self):
        hub = FakeHub()
        first = warm_start.clean_revision(hub, "me/lora", "sha-main-0")
        n = len(hub.calls)
        self.assertEqual(warm_start.clean_revision(hub, "me/lora", "sha-main-0"), first)
        self.assertEqual(len(hub.calls), n)  # nothing created or deleted again

    def test_a_revision_without_the_adapter_stops(self):
        hub = FakeHub(files=["README.md", "config.json", "model.safetensors"])
        self.assertEqual(len(warm_start.check(hub, "me/lora", "sha-main-0")), 2)
        with self.assertRaises(SystemExit):
            warm_start.clean_revision(hub, "me/lora", "sha-main-0")
        self.assertEqual(hub.calls, [])


if __name__ == "__main__":
    unittest.main()
