import unittest
from unittest import mock

import automation.kaggle_eval as ke


class FakeStatus:
    def __init__(self, status, failure_message=""):
        self.status, self.failure_message = status, failure_message


class FakeApi:
    def __init__(self, states):
        self.states = list(states)

    def kernels_status(self, kernel):
        s = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        if isinstance(s, Exception):
            raise s
        return FakeStatus(f"KernelWorkerStatus.{s}")


STATE = {"kernel_id": "me/nema-agro-eval", "notebook_url": "https://www.kaggle.com/code/me/nema-agro-eval", "project": "agro"}


class ContinuationTests(unittest.TestCase):
    def test_workflow_file_from_ref(self):
        self.assertEqual(ke.workflow_file("o/r/.github/workflows/release.yml@refs/heads/main"), "release.yml")
        self.assertEqual(ke.workflow_file(""), "release.yml")

    def test_next_run_keeps_the_choices_and_counts(self):
        env = {"PROJECT": "agro", "WINRATE": " 68% ", "BASE_MODEL": "Qwen/Qwen3-4B-Base", "GPU_BUDGET_MIN": "90",
               "FORCE_PUBLISH": "false"}
        self.assertEqual(ke.continuation_inputs(env, 0),
                         {"stage": "publish", "project": "agro", "winrate": "68%", "base_model": "Qwen/Qwen3-4B-Base",
                          "gpu_budget_min": "90", "force_publish": "false", "attempt": "1"})


class WaitTests(unittest.TestCase):
    def run_wait(self, states, attempt="0", dispatched="https://github.com/o/r/actions/workflows/release.yml", wait_min="0"):
        outputs = {}
        env = {"ATTEMPT": attempt, "WAIT_MIN": wait_min}
        with mock.patch.object(ke, "load_state", return_value=STATE), \
                mock.patch.object(ke, "api", return_value=FakeApi(states)), \
                mock.patch.object(ke, "dispatch_continuation", return_value=dispatched) as d, \
                mock.patch.object(ke, "gh_output", side_effect=lambda **kv: outputs.update(kv)), \
                mock.patch.object(ke, "gh_summary"), \
                mock.patch.object(ke.time, "sleep"), \
                mock.patch.dict(ke.os.environ, env):
            ke.wait()
        return outputs, d

    def test_finished_notebook_is_ready_at_once(self):
        outputs, d = self.run_wait(["COMPLETE"], wait_min="5")
        self.assertEqual(outputs, {"ready": "true"})
        d.assert_not_called()

    def test_time_limit_hands_over_to_a_new_run(self):
        outputs, d = self.run_wait(["RUNNING"])  # WAIT_MIN 0: the limit is reached at once
        self.assertEqual(outputs, {"ready": "false"})
        d.assert_called_once_with(0)

    def test_no_endless_chain(self):
        with self.assertRaises(SystemExit):
            self.run_wait(["RUNNING"], attempt=str(ke.MAX_HANDOFFS))

    def test_missing_notebook_stops_instead_of_waiting_hours(self):
        with self.assertRaises(SystemExit), mock.patch.object(ke, "fail", side_effect=SystemExit) as f:
            self.run_wait([RuntimeError("404 Not Found")], wait_min="60")
        self.assertIn("stage = all", f.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
