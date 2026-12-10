import ast
import unittest

from automation.kaggle_eval import notebook, start_batch

STATE = {"kernel_title": "NEMA-Agro eval", "base": "Qwen/Qwen3-4B-Base", "adapter": "me/nema-agro-lora", "project": "agro"}


class NotebookTests(unittest.TestCase):
    def setUp(self):
        self.nb = notebook(STATE, "abc123", 180)

    def test_every_cell_has_a_unique_id(self):
        ids = [c.get("id") for c in self.nb["cells"]]
        self.assertTrue(all(ids))
        self.assertEqual(len(ids), len(set(ids)))

    def test_code_cells_are_valid_python(self):
        for c in self.nb["cells"]:
            if c["cell_type"] == "code":
                ast.parse(c["source"])

    def test_measured_batch_size_and_quiet_install(self):
        src = "\n".join(c["source"] for c in self.nb["cells"])
        self.assertIn("START_BATCH = 2", src)
        self.assertIn("capture_output=True", src)       # pip's conflict list about unused packages stays hidden
        self.assertIn("HF_HUB_VERBOSITY='error'", src)
        self.assertNotIn("*** CUDA out of memory", src)  # a handled retry is one quiet line, not a traceback


class StartBatchTests(unittest.TestCase):
    def test_by_model_size(self):
        self.assertEqual(start_batch("Qwen/Qwen3-4B-Base"), 2)
        self.assertEqual(start_batch("Qwen/Qwen3.5-9B"), 2)
        self.assertEqual(start_batch("Qwen/Qwen3-1.7B"), 4)
        self.assertEqual(start_batch("Qwen/Qwen3-0.6B"), 8)
        self.assertEqual(start_batch("some/model-without-size"), 2)


if __name__ == "__main__":
    unittest.main()
