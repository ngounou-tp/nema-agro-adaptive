import tempfile
import unittest
from pathlib import Path

from automation.publish_all import kaggle_description, kaggle_files
from src.make_cards import analysis_section


class AnalysisSectionTests(unittest.TestCase):
    def test_absent_analysis_leaves_no_heading(self):
        self.assertEqual(analysis_section(Path("does/not/exist.md")), "")

    def test_present_analysis_becomes_a_section(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "insights.md"
            f.write_text("- finding\n\n![chart](analysis/a.png)\n", encoding="utf-8")
            section = analysis_section(f)
        self.assertTrue(section.startswith("\n## Analysis\n\n- finding"))


class KaggleTests(unittest.TestCase):
    def test_chart_links_point_to_hugging_face(self):
        card = "---\nlicense: x\n---\n# T\n![c](analysis/task_language.png)\n"
        self.assertEqual(kaggle_description(card, "u/ds"),
                         "# T\n![c](https://huggingface.co/datasets/u/ds/resolve/main/analysis/task_language.png)")

    def test_charts_are_flattened_because_kaggle_skips_folders(self):
        with tempfile.TemporaryDirectory() as s, tempfile.TemporaryDirectory() as d:
            src, dest = Path(s), Path(d)
            (src / "train.jsonl").write_text("{}")
            (src / "analysis").mkdir()
            (src / "analysis" / "price_gap.png").write_bytes(b"png")
            kaggle_files(src, dest)
            self.assertEqual(sorted(p.name for p in dest.iterdir()), ["analysis_price_gap.png", "train.jsonl"])


if __name__ == "__main__":
    unittest.main()
