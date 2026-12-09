import json
import tempfile
import unittest
from pathlib import Path

from automation.publish_all import kaggle_description, kaggle_files, kaggle_model_licence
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
    def test_model_licence_uses_kaggle_models_name(self):
        self.assertEqual(kaggle_model_licence({"license": "apache-2.0"}), "Apache 2.0")
        self.assertEqual(kaggle_model_licence({"license": "MIT"}), "MIT")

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


class FakeKaggle:
    """create_new 'fails' with a 499 although the dataset was made, like the run of 2026-12-08."""

    def __init__(self, existing=(), mine=(), create_error="499 Client Error: unknown"):
        self.existing, self.mine, self.create_error = set(existing), list(mine), create_error
        self.calls = []

    def dataset_status(self, handle):
        if handle not in self.existing:
            raise RuntimeError("404")
        return "ready"

    def dataset_list(self, mine=False, search=None):
        return [type("D", (), {"ref": r, "title": t})() for r, t in self.mine]

    def dataset_create_new(self, folder, public, quiet):
        self.calls.append("create")
        meta = json.loads((Path(folder) / "dataset-metadata.json").read_text())
        self.existing.add(meta["id"])  # done server-side...
        raise RuntimeError(self.create_error)  # ...but the answer is an error

    def dataset_create_version(self, folder, notes, quiet):
        self.calls.append("version")
        return {}

    def dataset_metadata_update(self, handle, folder):
        self.calls.append("metadata")


class KagglePublishTests(unittest.TestCase):
    def setUp(self):
        import automation.publish_all as pa
        self.pa = pa
        self.cfg = {"kaggle_dataset_handle": "me/nema-agro-dataset", "hf_dataset_repo": "me/ds",
                    "one_line": "A multi-task agricultural model for Cameroon.", "data_license_kaggle": "CC-BY-4.0"}
        self.tmp = tempfile.TemporaryDirectory()
        rel = Path(self.tmp.name)
        (rel / "dataset").mkdir()
        (rel / "dataset" / "README.md").write_text("---\nx: 1\n---\n# card\n", encoding="utf-8")
        self.rel = rel
        self._sleep, pa.time.sleep = pa.time.sleep, lambda s: None

    def tearDown(self):
        self.pa.time.sleep = self._sleep
        self.tmp.cleanup()

    def test_create_that_timed_out_but_worked_is_not_retried(self):
        a = FakeKaggle()
        url = self.pa.publish_kaggle_dataset(a, "agro", self.cfg, self.rel)
        self.assertEqual(url, "https://www.kaggle.com/datasets/me/nema-agro-dataset")
        self.assertEqual(a.calls, ["create", "metadata"])  # no second create, so no "title already in use"

    def test_same_title_at_another_address_is_updated(self):
        title = "NEMA-Agro dataset (fr / en / Pidgin)"
        a = FakeKaggle(existing={"me/old-slug"}, mine=[("me/old-slug", title)])
        url = self.pa.publish_kaggle_dataset(a, "agro", self.cfg, self.rel)
        self.assertEqual(url, "https://www.kaggle.com/datasets/me/old-slug")
        self.assertEqual(a.calls, ["version", "metadata"])

    def test_real_licence_refusal_still_retries_as_other(self):
        class Refuses(FakeKaggle):
            def dataset_create_new(self, folder, public, quiet):
                meta = json.loads((Path(folder) / "dataset-metadata.json").read_text())
                self.calls.append(meta["licenses"][0]["name"])
                if meta["licenses"][0]["name"] != "other":
                    raise RuntimeError("Invalid license CC-BY-4.0")
                self.existing.add(meta["id"])
                return {}
        a = Refuses()
        self.pa.publish_kaggle_dataset(a, "agro", self.cfg, self.rel)
        self.assertEqual(a.calls[:2], ["CC-BY-4.0", "other"])

    def test_system_exit_for_invalid_licence_retries_as_other(self):
        class Refuses(FakeKaggle):
            def dataset_create_new(self, folder, public, quiet):
                meta = json.loads((Path(folder) / "dataset-metadata.json").read_text())
                self.calls.append(meta["licenses"][0]["name"])
                if meta["licenses"][0]["name"] != "other":
                    raise SystemExit("You've specified an invalid license")
                self.existing.add(meta["id"])
                return {}
        a = Refuses()
        self.pa.publish_kaggle_dataset(a, "agro", self.cfg, self.rel)
        self.assertEqual(a.calls[:2], ["CC-BY-4.0", "other"])


if __name__ == "__main__":
    unittest.main()
