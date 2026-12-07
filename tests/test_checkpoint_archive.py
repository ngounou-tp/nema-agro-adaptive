import gzip
import io
import os
import struct
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

from automation.checkpoint_archive import ArchiveError, extract_checkpoint

CONFIG = '{"r": 8}'


def tar_bytes(files: dict[str, bytes], mode: str = "w") -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=mode) as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def zip_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def zstd_bytes(data: bytes, frames: int = 1) -> bytes:
    """zstd-compress `data`, split over `frames` concatenated frames (as some streaming writers produce)."""
    import zstandard
    step = -(-len(data) // frames)
    return b"".join(zstandard.ZstdCompressor().compress(data[i:i + step]) for i in range(0, len(data), step))


def gzip_bytes(data: bytes, filename: str = "") -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(filename=filename, mode="wb", fileobj=buf) as g:
        g.write(data)
    return buf.getvalue()


class CheckpointArchiveTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.archive = self.root / "best-checkpoint"
        self.out = self.root / "out"

    def tearDown(self):
        self._tmp.cleanup()

    def assert_config_extracted(self):
        self.assertEqual((self.out / "adapter" / "adapter_config.json").read_text(encoding="utf-8"), CONFIG)

    def test_plain_tar(self):
        self.archive.write_bytes(tar_bytes({"adapter/adapter_config.json": CONFIG.encode()}))
        extract_checkpoint(self.archive, self.out)
        self.assert_config_extracted()

    def test_tar_gz(self):
        self.archive.write_bytes(tar_bytes({"adapter/adapter_config.json": CONFIG.encode()}, "w:gz"))
        extract_checkpoint(self.archive, self.out)
        self.assert_config_extracted()

    def test_double_gzipped_tar(self):
        inner = tar_bytes({"adapter/adapter_config.json": CONFIG.encode()}, "w:gz")
        self.archive.write_bytes(gzip_bytes(inner, "best.tar.gz"))
        extract_checkpoint(self.archive, self.out)
        self.assert_config_extracted()

    def test_gzipped_zip(self):
        self.archive.write_bytes(gzip_bytes(zip_bytes({"adapter/adapter_config.json": CONFIG.encode()}), "best.zip"))
        extract_checkpoint(self.archive, self.out)
        self.assert_config_extracted()

    def test_zstd_tar(self):  # what Adaption's AutoScientist download really is, despite content-type application/gzip
        self.archive.write_bytes(zstd_bytes(tar_bytes({"adapter/adapter_config.json": CONFIG.encode()})))
        extract_checkpoint(self.archive, self.out)
        self.assert_config_extracted()

    def test_multi_frame_zstd_tar(self):
        files = {"adapter/adapter_config.json": CONFIG.encode(), "adapter/adapter_model.safetensors": os.urandom(50_000)}
        self.archive.write_bytes(zstd_bytes(tar_bytes(files), frames=4))
        extract_checkpoint(self.archive, self.out)
        self.assert_config_extracted()

    def test_zstd_tar_with_python_stdlib_backend(self):
        try:
            from compression import zstd  # noqa: F401  (Python 3.14+)
        except ImportError:
            self.skipTest("compression.zstd needs Python 3.14")
        from automation import checkpoint_archive
        self.archive.write_bytes(zstd_bytes(tar_bytes({"adapter/adapter_config.json": CONFIG.encode()})))
        original = checkpoint_archive._zstandard_module
        checkpoint_archive._zstandard_module = lambda: None  # force the stdlib path
        try:
            extract_checkpoint(self.archive, self.out)
        finally:
            checkpoint_archive._zstandard_module = original
        self.assert_config_extracted()

    def test_truncated_zstd_is_reported(self):
        full = zstd_bytes(tar_bytes({"adapter/adapter_model.safetensors": os.urandom(200_000)}))
        self.archive.write_bytes(full[: len(full) // 2])
        with self.assertRaisesRegex(ArchiveError, "truncated|corrupt"):
            extract_checkpoint(self.archive, self.out)

    def test_gzipped_single_file_names_what_is_inside(self):
        header = b'{"__metadata__":{}}'
        safetensors = struct.pack("<Q", len(header)) + header + b"\0" * 64
        self.archive.write_bytes(gzip_bytes(safetensors, "adapter_model.safetensors"))
        with self.assertRaises(ArchiveError) as ctx:
            extract_checkpoint(self.archive, self.out)
        msg = str(ctx.exception)
        self.assertIn("not a tar or ZIP archive", msg)
        self.assertIn("adapter_model.safetensors", msg)
        self.assertIn("safetensors", msg.replace("adapter_model.safetensors", ""))

    def test_truncated_gzip_is_reported(self):
        full = tar_bytes({"adapter/adapter_model.safetensors": os.urandom(200_000)}, "w:gz")
        self.archive.write_bytes(full[: len(full) // 2])
        with self.assertRaisesRegex(ArchiveError, "truncated or corrupt"):
            extract_checkpoint(self.archive, self.out)

    def test_unsafe_zip_path_rejected(self):
        self.archive.write_bytes(zip_bytes({"../evil.txt": b"x"}))
        with self.assertRaisesRegex(ArchiveError, "unsafe path"):
            extract_checkpoint(self.archive, self.out)
        self.assertFalse((self.root / "evil.txt").exists())

    def test_json_error_body_is_quoted(self):
        self.archive.write_text('{"detail": "weights unavailable"}', encoding="utf-8")
        with self.assertRaisesRegex(ArchiveError, "weights unavailable"):
            extract_checkpoint(self.archive, self.out)


if __name__ == "__main__":
    unittest.main()
