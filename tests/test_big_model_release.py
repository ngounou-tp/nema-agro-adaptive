"""A model too big for the free Kaggle T4 (e.g. Llama-4-Scout, trained in the Adaption app): base resolution, the size
gate, the adapter-config fix, the benchmark through Adaption's inference API and the licence guard. No network.

Run:  python -m unittest tests.test_big_model_release
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from automation import hosted_eval, publish_all, resolve

SCOUT = "meta-llama/Llama-4-Scout-17B-16E-Instruct"


class Hub:
    def __init__(self, params=None):
        self.params, self.uploads = params or {}, []

    def model_info(self, name, **kw):
        if name not in self.params:
            raise KeyError(name)
        return SimpleNamespace(safetensors=SimpleNamespace(total=self.params[name]))

    def upload_file(self, **kw):
        self.uploads.append(kw)


class ResolveTests(unittest.TestCase):
    def test_adaptions_training_copy_resolves_to_the_official_base(self):
        hub = Hub({SCOUT: 108.6e9})
        self.assertEqual(resolve.resolve_base(hub, ["togethercomputer/Llama-4-Scout-17B-16E-Instruct_bnb_4bit_t"]), SCOUT)

    def test_the_size_gate(self):
        hub = Hub({SCOUT: 108.6e9, "Qwen/Qwen3-4B-Base": 4.02e9})
        self.assertGreater(resolve.base_params(hub, SCOUT), resolve.MAX_BENCHMARK_PARAMS)
        self.assertLess(resolve.base_params(hub, "Qwen/Qwen3-4B-Base"), resolve.MAX_BENCHMARK_PARAMS)
        self.assertGreater(resolve.base_params(Hub(), SCOUT), resolve.MAX_BENCHMARK_PARAMS)  # from the name: 17B x 16E

    def test_the_adapter_config_names_the_official_base(self):
        hub = Hub()
        cfg = {"base_model_name_or_path": "togethercomputer/Llama-4-Scout-17B-16E-Instruct_bnb_4bit_t", "r": 64}
        resolve.fix_adapter_base(hub, "me/lora", cfg, SCOUT)
        sent = json.loads(hub.uploads[0]["path_or_fileobj"])
        self.assertEqual((sent["base_model_name_or_path"], sent["r"]), (SCOUT, 64))
        resolve.fix_adapter_base(hub, "me/lora", {"base_model_name_or_path": SCOUT}, SCOUT)
        resolve.fix_adapter_base(hub, "me/lora", {"base_model_name_or_path": "Qwen/Qwen3-4B-Base"}, SCOUT)
        self.assertEqual(len(hub.uploads), 1)  # already right, or another model entirely: left alone


class GgufPathTests(unittest.TestCase):
    def test_a_base_with_a_public_gguf_is_benchmarked_on_llama_cpp(self):
        class Api:
            def list_repo_files(self, repo):
                if repo == "unsloth/Llama-4-Scout-17B-16E-Instruct-GGUF":
                    return ["Q2_K/x-00001-of-00002.gguf"]
                raise KeyError(repo)
        self.assertEqual(resolve.base_gguf(Api(), SCOUT, {}), "unsloth/Llama-4-Scout-17B-16E-Instruct-GGUF")
        self.assertEqual(resolve.base_gguf(Api(), "org/Unknown-70B", {}), "")

    def test_the_llama_cpp_notebook(self):
        from automation import kaggle_eval
        st = {"kernel_title": "NEMA-Agro eval", "base": SCOUT, "adapter": "me/lora", "project": "agro",
              "benchmark": "kaggle-gguf", "base_gguf_repo": "unsloth/Llama-4-Scout-17B-16E-Instruct-GGUF"}
        nb = kaggle_eval.notebook(st, "abc123", 600)
        text = "\n".join(c["source"] for c in nb["cells"])
        for part in ("GGUF_REPO = 'unsloth/Llama-4-Scout-17B-16E-Instruct-GGUF'", "--lora-init-without-apply",
                     "src.eval.run_eval_gguf", "src.eval.score", "'engine':", "COMMIT = 'abc123'"):
            self.assertIn(part, text)
        # no trial run (at ~1 token/s it alone took hours): one run that stops at the notebook's deadline
        self.assertIn("'--deadline'", text)
        self.assertNotIn("results/trial", text)
        # the fastest good quantisation first: fewer experts left on the CPU
        self.assertIn("QUANTS = ('UD-Q2_K_XL'", text)
        for c in nb["cells"]:  # every code cell compiles (the notebook is generated as text)
            if c["cell_type"] == "code":
                compile(c["source"], "cell", "exec")
        plain = kaggle_eval.notebook({**st, "benchmark": "kaggle", "base": "Qwen/Qwen3-4B-Base"}, "abc", 180)
        self.assertNotIn("llama.cpp", "\n".join(c["source"] for c in plain["cells"] if c["cell_type"] == "code"))


class HostedGapTests(unittest.TestCase):
    """The API benchmark is chosen only when Adaption serves both models (the release check compares them)."""

    def client(self, hosted, others=()):
        def listing(type=None):
            ids = list(hosted) if type == "hosted" else list(hosted) + list(others)
            return SimpleNamespace(data=[SimpleNamespace(id=i) for i in ids])
        return SimpleNamespace(models=SimpleNamespace(list=listing))

    def test_the_list_seen_on_15_december_means_not_benchmarked(self):
        seen = ["gemma-4-26b-a4b-it", "gemma-4-31b-it", "glm-5.3-flash", "glm-5.2", "qwen3.5-397b", "qwen3.8-27b",
                "nemotron-SEA-LION-v4.8-120b-a12b", "qwen-SEA-LION-v5-397b-a17b-plus", "deepseek-v4.1-flash-1017"]
        why = resolve.hosted_gap(self.client(seen), {"hosted_model": "adaption_scout_run"}, SCOUT)
        self.assertIn("the base `meta-llama/Llama-4-Scout-17B-16E-Instruct`", why)
        self.assertIn("the trained model `adaption_scout_run`", why)

    def test_both_served_means_benchmarked(self):
        c = self.client(["llama-4-scout-17b-16e-instruct"], others=["adaption_scout_run"])
        self.assertEqual(resolve.hosted_gap(c, {"hosted_model": "adaption_scout_run"}, SCOUT), "")

    def test_no_hosted_model_in_the_config(self):
        self.assertIn("no `hosted_model`", resolve.hosted_gap(self.client([]), {}, SCOUT))


class NothingFromThePreviousReleaseTests(unittest.TestCase):
    def test_old_benchmark_files_are_removed_and_the_old_demo_paused(self):
        calls = []

        class FakeHf:
            def __init__(self, token=None):
                pass

            def create_repo(self, *a, **kw):
                pass

            def update_repo_settings(self, *a, **kw):
                pass

            def upload_folder(self, **kw):
                calls.append(("upload", kw.get("repo_type", "model"), kw.get("delete_patterns")))

            def pause_space(self, space):
                calls.append(("pause", space))

        cfg = {"hf_dataset_repo": "me/data", "hf_model_repo": "me/lora", "hf_user": "me"}
        with mock.patch("huggingface_hub.HfApi", FakeHf), mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": ""}):
            publish_all.publish_hf("agro", cfg, Path("."), "t")
            publish_all.pause_space("agro", cfg, "t")
        self.assertIn(("upload", "model", ["agro_*"]), calls)       # agro_results.md etc. of an older model go
        self.assertIn(("upload", "dataset", ["analysis/*"]), calls)  # charts of an older file go
        self.assertIn(("pause", "me/nema-agro-demo"), calls)


class LicenceTests(unittest.TestCase):
    def test_a_licence_kaggle_does_not_name_is_never_published_as_apache(self):
        self.assertEqual(publish_all.kaggle_model_licence({"license": "apache-2.0"}), "Apache 2.0")
        other = "Other (specified in description)"
        self.assertEqual(publish_all.kaggle_model_licence({"license": "other", "kaggle_license": other}), other)
        with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": ""}), self.assertRaises(SystemExit):
            publish_all.kaggle_model_licence({"license": "other"})

    def test_a_name_kaggle_does_not_list_stops_before_anything_is_published(self):
        # Kaggle answered "Specify an existing license" to "Llama 4", after Hugging Face was already updated
        with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": ""}), self.assertRaises(SystemExit):
            publish_all.kaggle_model_licence({"license": "other", "kaggle_license": "Llama 4"})

    def test_the_kaggle_description_states_the_real_licence(self):
        cfg = json.loads((Path(__file__).parents[1] / "configs" / "project_agro.json").read_text(encoding="utf-8"))
        self.assertEqual(publish_all.kaggle_model_licence(cfg), "Other (specified in description)")
        text = publish_all.model_description("---\nlicense: other\n---\n# Card\n", cfg)
        self.assertTrue(text.startswith("## Licence\n"))
        self.assertIn("Llama 4 Community License", text)
        self.assertIn(cfg["license_link"], text)
        self.assertIn("Built with Llama", text)
        self.assertTrue(text.endswith("# Card"))
        # a licence Kaggle names needs no extra section
        self.assertEqual(publish_all.model_description("# Card", {"license": "apache-2.0"}), "# Card")


class HostedEvalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "configs").mkdir()
        (root / "results").mkdir()
        build = root / "build"
        (build / "agro").mkdir(parents=True)
        rows = [{"id": f"t{i}", "task": "agro_unit_price", "split": "test_id", "lang": "en", "context": "",
                 "prompt": f"Task: agro_unit_price. Q{i}", "completion": json.dumps({"total_price": i})} for i in range(4)]
        (build / "agro" / "test.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        (build / "agro" / "train.jsonl").write_text("\n".join(json.dumps({**r, "id": f"x{i}"}) for i, r in enumerate(rows)),
                                                     encoding="utf-8")
        self.cfg = root / "configs" / "project_agro.json"
        self.cfg.write_text(json.dumps({"base_model": SCOUT, "hosted_model": "adaption_scout_run", "per_bucket": 2}),
                            encoding="utf-8")
        self.calls = []

        def create(model, messages, max_tokens, temperature):
            self.calls.append((model, messages[0]["content"], temperature))
            n = messages[0]["content"].rsplit("Q", 1)[-1]
            answer = json.dumps({"total_price": int(n)}) if model == "adaption_scout_run" else "I think 42"
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=answer))])

        self.client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
            models=SimpleNamespace(list=lambda type: SimpleNamespace(data=[
                SimpleNamespace(id="adaption_scout_run"), SimpleNamespace(id="meta-llama/Llama-4-Scout-17B-16E-Instruct"),
                SimpleNamespace(id="other/model")])))
        self.scored = []
        self.patches = [mock.patch("automation.common.cfg_path", lambda p: root / "configs" / f"project_{p}.json"),
                        mock.patch.object(hosted_eval, "ROOT", root), mock.patch.object(hosted_eval, "BUILD", build),
                        mock.patch("automation.train.client", lambda: self.client),
                        mock.patch.object(hosted_eval.subprocess, "run", lambda cmd, **kw: self.scored.append(cmd)),
                        mock.patch.dict(os.environ, {"PROJECT": "agro", "GITHUB_STEP_SUMMARY": "", "PER_BUCKET": ""})]
        for p in self.patches:
            p.start()
        self.root = root

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def test_the_notebooks_files_from_three_runs_through_the_api(self):
        hosted_eval.main()
        res = self.root / "results"
        for name in ("base", "base3shot", "adapted"):
            rows = [json.loads(l) for l in open(res / f"agro_{name}.jsonl", encoding="utf-8")]
            self.assertEqual(len(rows), 2)  # per_bucket 2 of the 4 test rows
        adapted = [json.loads(l) for l in open(res / "agro_adapted.jsonl", encoding="utf-8")]
        self.assertTrue(all(json.loads(r["output"]) == json.loads(r["completion"]) for r in adapted))
        self.assertEqual({m for m, _, _ in self.calls}, {SCOUT, "adaption_scout_run"})  # the base found in /models
        self.assertEqual({t for _, _, t in self.calls}, {0})  # greedy, as on the GPU
        self.assertTrue(any("Example 1:" in text for m, text, _ in self.calls if m == SCOUT))  # the 3-shot baseline
        meta = json.loads((res / "agro_meta.json").read_text(encoding="utf-8"))
        self.assertEqual((meta["examples"], meta["adapter"], meta["base"]), (2, "adaption_scout_run", SCOUT))
        self.assertIn("src.eval.score", self.scored[0])

    def test_a_base_adaption_does_not_serve_stops(self):
        self.client.models = SimpleNamespace(list=lambda type: SimpleNamespace(data=[SimpleNamespace(id="other/model")]))
        with self.assertRaises(SystemExit):
            hosted_eval.main()


if __name__ == "__main__":
    unittest.main()
