"""The llama.cpp benchmark client (src/eval/run_eval_gguf.py) against a fake llama-server: the adapter is switched per
request (scale 0 = base, 1 = adapted), the 3-shot baseline gets solved examples, and the files match run_eval.py.

Run:  python -m unittest tests.test_run_eval_gguf
"""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from src.eval import run_eval_gguf

SEEN = []


class FakeLlamaServer(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):  # /health
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append(body)
        scale = body["lora"][0]["scale"]
        n = body["messages"][0]["content"].rsplit("Q", 1)[-1]
        answer = json.dumps({"total_price": int(n)}) if scale == 1.0 else "the base model rambles"
        out = json.dumps({"choices": [{"message": {"content": answer}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(out)


class RunEvalGgufTests(unittest.TestCase):
    def test_three_runs_from_one_server(self):
        SEEN.clear()
        server = HTTPServer(("127.0.0.1", 0), FakeLlamaServer)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}"
        with tempfile.TemporaryDirectory() as d:
            rows = [{"id": f"t{i}", "task": "agro_unit_price", "split": "test_id", "lang": "en", "context": "",
                     "prompt": f"Task: agro_unit_price. Q{i}", "completion": json.dumps({"total_price": i})}
                    for i in range(4)]
            test, train = Path(d) / "test.jsonl", Path(d) / "train.jsonl"
            test.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            train.write_text("\n".join(json.dumps({**r, "id": f"x{r['id']}"}) for r in rows), encoding="utf-8")
            run_eval_gguf.main(["--test", str(test), "--train", str(train), "--out", f"{d}/agro", "--per-bucket", "2",
                                "--server", url])
            files = {m: [json.loads(l) for l in open(f"{d}/agro_{m}.jsonl", encoding="utf-8")]
                     for m in ("base", "base3shot", "adapted")}
            self.assertTrue(Path(f"{d}/agro_timing.json").exists())
        server.shutdown()
        self.assertEqual({m: len(v) for m, v in files.items()}, {"base": 2, "base3shot": 2, "adapted": 2})
        self.assertTrue(all(json.loads(r["output"]) == json.loads(r["completion"]) for r in files["adapted"]))
        self.assertEqual({r["output"] for r in files["base"]}, {"the base model rambles"})
        scales = [b["lora"] for b in SEEN]
        self.assertEqual(scales.count([{"id": 0, "scale": 0.0}]), 4)  # base and base 3-shot: adapter off
        self.assertEqual(scales.count([{"id": 0, "scale": 1.0}]), 2)  # adapted: adapter on
        self.assertTrue(all(b["temperature"] == 0 for b in SEEN))
        self.assertTrue(any("Example 1:" in b["messages"][0]["content"] for b in SEEN if b["lora"][0]["scale"] == 0.0))


class SlowServer(FakeLlamaServer):
    DELAY = 0.2

    def do_POST(self):
        import time
        time.sleep(self.DELAY)
        super().do_POST()


def write_set(d, tasks, n):
    rows = [{"id": f"{t}{i}", "task": t, "split": "test_id", "lang": "en", "context": "",
             "prompt": f"Task: {t}. Q{i}", "completion": json.dumps({"total_price": i})}
            for t in tasks for i in range(n)]
    test, train = Path(d) / "test.jsonl", Path(d) / "train.jsonl"
    test.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    train.write_text("\n".join(json.dumps({**r, "id": f"x{r['id']}"}) for r in rows), encoding="utf-8")
    return test, train


class DeadlineTests(unittest.TestCase):
    """At ~1 token/s on Kaggle's T4s, the run stops at a deadline instead of being sized by a trial run: every row
    goes through the three systems before the next row, so the three files always hold the same examples."""

    def test_rows_alternate_between_tasks(self):
        rows = [{"task": t, "split": "s", "id": f"{t}{i}"} for t in ("a", "b") for i in range(3)]
        self.assertEqual([r["task"] for r in run_eval_gguf.interleave(rows)], ["a", "b", "a", "b", "a", "b"])

    def test_the_run_stops_at_the_deadline_with_the_same_rows_in_every_file(self):
        import time
        server = HTTPServer(("127.0.0.1", 0), SlowServer)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}"
        with tempfile.TemporaryDirectory() as d:
            test, train = write_set(d, ["agro_unit_price"], 5)
            # one row = 3 requests of 0.2 s; the second row would end after the deadline
            run_eval_gguf.main(["--test", str(test), "--train", str(train), "--out", f"{d}/agro", "--per-bucket", "5",
                                "--server", url, "--deadline", str(time.time() + 0.9)])
            files = {m: [json.loads(l)["id"] for l in open(f"{d}/agro_{m}.jsonl", encoding="utf-8")]
                     for m in ("base", "base3shot", "adapted")}
            timing = json.loads(Path(f"{d}/agro_timing.json").read_text())
        server.shutdown()
        self.assertEqual(len(files["base"]), 1)
        self.assertTrue(files["base"] == files["base3shot"] == files["adapted"])
        self.assertTrue(timing["stopped_at_deadline"])
        self.assertEqual((timing["rows"], timing["planned_rows"], timing["per_bucket"]), (1, 5, 1))

    def test_a_slow_answer_is_not_asked_again(self):
        from unittest import mock
        calls = []

        def slow(*a, **k):
            calls.append(1)
            raise TimeoutError("timed out")
        with mock.patch("urllib.request.urlopen", slow), self.assertRaises(TimeoutError):
            run_eval_gguf.ask("http://x", "hi", 10, 1.0)
        self.assertEqual(len(calls), 1)


class PlanOffloadTests(unittest.TestCase):
    GB = 1e9

    def test_the_split_balances_bytes_and_respects_every_gpu(self):
        # 48 layers like Llama-4-Scout UD-Q3_K_XL: ~0.9 GB of experts and ~0.1 GB of the rest per layer
        exp, rest, other = [0.9 * self.GB] * 48, [0.1 * self.GB] * 48, 0.4 * self.GB
        budgets = [12 * self.GB, 12 * self.GB]
        n_cpu, split = run_eval_gguf.plan_offload(exp, rest, other, budgets)
        self.assertEqual(sum(split), 48)
        cost = [rest[i] + (exp[i] if i >= n_cpu else 0) for i in range(48)]
        gpu0, gpu1 = sum(cost[:split[0]]), sum(cost[split[0]:]) + other
        self.assertLessEqual(max(gpu0, gpu1), 12 * self.GB)
        # the run that failed: experts of the first 27 layers on the CPU, layers split evenly -> GPU 1 overflowed
        bad1 = sum(rest[i] + (exp[i] if i >= 27 else 0) for i in range(24, 48)) + other
        self.assertGreater(bad1, 15 * self.GB)
        # and the plan keeps as many experts on the GPUs as fit (fewest on the CPU)
        n_more, _ = run_eval_gguf.plan_offload(exp, rest, other, [13 * self.GB, 13 * self.GB])
        self.assertLessEqual(n_more, n_cpu)

    def test_a_server_that_dies_is_seen_at_once(self):
        import sys
        import subprocess
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        with self.assertRaises(RuntimeError):
            run_eval_gguf.wait_ready("http://127.0.0.1:9", timeout=60, proc=proc)


if __name__ == "__main__":
    unittest.main()
