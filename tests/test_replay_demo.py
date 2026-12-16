"""The demo for a model too big for a free Space (Llama-4-Scout): the Kaggle benchmark's recorded answers.

automation/replay.py builds the replay file from the three prediction files, demo/replay_app.py shows it, and
automation/space.py deploys that app (free CPU, model named in the Space README) instead of the live one.

Run:  python -m unittest tests.test_replay_demo
"""
from __future__ import annotations

import json
import unittest
import unittest.mock

from automation import replay, space
from demo import replay_app

GOLD = json.dumps({"total_price": 1500, "price_per_kg": 30})
TEST = [{"id": "a1", "task": "agro_unit_price", "split": "test_id", "lang": "fr", "context": "",
         "prompt": "Task: agro_unit_price. Un seau de 5 kg a 1500 F", "completion": GOLD},
        {"id": "a2", "task": "agro_unit_price", "split": "test_id", "lang": "en", "context": "",
         "prompt": "Task: agro_unit_price. A bucket", "completion": GOLD}]


def pred(i, model, out):
    return {"id": i, "task": "agro_unit_price", "split": "test_id", "lang": "fr", "completion": GOLD,
            "output": out, "model": model}


PREDS = {"base": [pred("a1", "base", "about 300 F"), pred("a2", "base", "no idea")],
         "base3shot": [pred("a1", "base3shot", json.dumps({"total_price": 1500, "price_per_kg": 25})),
                       pred("a2", "base3shot", "x")],
         # a2 has no adapted answer (the run stopped): it is not shown
         "adapted": [pred("a1", "adapted", GOLD)]}
META = {"engine": "llama.cpp, base quantised as UD-Q2_K_XL", "gpu": "Tesla T4", "gpu_count": 2,
        "base": "meta-llama/Llama-4-Scout-17B-16E-Instruct", "adapter": "me/lora"}


class ReplayTests(unittest.TestCase):
    def test_only_examples_every_system_answered_with_the_benchmark_score(self):
        data = replay.build(TEST, PREDS, META)
        self.assertEqual([e["id"] for e in data["examples"]], ["a1"])
        ex = data["examples"][0]
        self.assertEqual(ex["metric"], "exact_match")
        self.assertEqual(ex["scores"], {"base": 0.0, "base3shot": 0.0, "adapted": 1.0})
        self.assertIn("Un seau de 5 kg", ex["message"])
        self.assertEqual(ex["answers"]["base"], "about 300 F")
        self.assertEqual(data["gpu"], "2 x Tesla T4")

    def test_the_app_shows_each_answer_with_its_verdict(self):
        data = replay.build(TEST, PREDS, META)
        self.assertEqual(replay_app.tasks(data), [("Fair price check (local unit -> price per kg)", "agro_unit_price")])
        self.assertIn("adapted right, base wrong", replay_app.examples(data, "agro_unit_price")[0][0])
        message, reference, *rest = replay_app.show(data, "a1")
        self.assertIn("Un seau", message)
        self.assertEqual(json.loads(reference), json.loads(GOLD))
        self.assertEqual(rest[1], "**Base model**: wrong")
        self.assertEqual(rest[5], "**Adapted (NEMA-Agro LoRA)**: right")
        self.assertIn("**Adapted (NEMA-Agro LoRA)** 100%", replay_app.tally(data, "agro_unit_price"))


class ZeroGpuTests(unittest.TestCase):
    def test_the_app_registers_one_gpu_function_on_zerogpu(self):
        # the first replay deploy stopped with a runtime error: ZeroGPU needs a @spaces.GPU function at startup
        import importlib
        import sys
        import types
        registered = []
        fake = types.ModuleType("spaces")
        fake.GPU = lambda **kw: (lambda f: registered.append(f.__name__) or f)
        with unittest.mock.patch.dict(sys.modules, {"spaces": fake}):
            app = importlib.reload(replay_app)
        importlib.reload(replay_app)  # back to the local (no spaces) module
        self.assertEqual(registered, ["zerogpu_placeholder"])
        self.assertIsNone(app.zerogpu_placeholder())


class SpaceKindTests(unittest.TestCase):
    CFG = {"base_model": "meta-llama/Llama-4-Scout-17B-16E-Instruct"}

    def test_a_too_big_base_gets_the_replay_app_and_the_model_page_links_the_space(self):
        files = space.space_files("agro", self.CFG, {"adapter": "me/lora", "benchmark": "kaggle-gguf"})
        self.assertEqual(files["app.py"].name, "replay_app.py")
        self.assertEqual(files["replay.json"].name, "agro_replay.json")
        self.assertNotIn("requirements.txt", files)  # no torch: the free CPU Space starts in a minute
        readme = files["README.md"]
        self.assertIn("models:\n- me/lora\n", readme)
        self.assertIn("nothing is generated here", readme)

    def test_a_base_that_fits_keeps_the_live_demo(self):
        files = space.space_files("agro", {"base_model": "Qwen/Qwen3-4B-Base"}, {"adapter": "me/lora",
                                                                               "benchmark": "kaggle"})
        self.assertEqual(files["app.py"].name, "app.py")
        self.assertIn("requirements.txt", files)


if __name__ == "__main__":
    unittest.main()
