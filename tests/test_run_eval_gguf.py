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


if __name__ == "__main__":
    unittest.main()
