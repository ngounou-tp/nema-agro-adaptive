import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

from automation.resolve import extract_checkpoint


class ExtractCheckpointTests(unittest.TestCase):
    def test_extracts_tar_archive(self):
        with tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            source = root / "adapter_config.json"
            source.write_text('{"r": 8}', encoding="utf-8")
            archive = root / "checkpoint.tgz"
            with tarfile.open(archive, "w:gz") as tar:
                tar.add(source, arcname="adapter/adapter_config.json")

            destination = root / "out"
            extract_checkpoint(archive, destination)

            self.assertEqual((destination / "adapter" / "adapter_config.json").read_text(encoding="utf-8"), '{"r": 8}')

    def test_extracts_zip_archive(self):
        with tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            archive = root / "checkpoint.zip"
            with zipfile.ZipFile(archive, "w") as zipped:
                zipped.writestr("adapter/adapter_config.json", '{"r": 8}')

            destination = root / "out"
            extract_checkpoint(archive, destination)

            self.assertEqual((destination / "adapter" / "adapter_config.json").read_text(encoding="utf-8"), '{"r": 8}')

    def test_rejects_non_archive_download(self):
        with tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            archive = root / "checkpoint"
            archive.write_text('{"detail": "weights unavailable"}', encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "not a tar or ZIP archive"):
                extract_checkpoint(archive, root / "out")


if __name__ == "__main__":
    unittest.main()
