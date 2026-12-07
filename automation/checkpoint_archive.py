"""Unpack the weights download of an Adaption AutoScientist run, whatever its wrapping.

The download is served with content-type `application/gzip`, but the bytes do not always match: run
eab49e27-313a-4753-b179-96d3ace045c3 returned a zstd-compressed tar (.tar.zst). So the format is detected from
the bytes, never from the HTTP header: gzip and zstd layers are peeled off, then the tar or ZIP inside is
extracted. Anything else raises ArchiveError with a description of what was actually found.

zstd needs the `zstandard` package (in requirements.txt) or Python 3.14+ (`compression.zstd`). It is detected
before tar on purpose: Python 3.14's tarfile reads .tar.zst by itself and 3.12 does not, and one code path for
every version is what the tests check.
"""
from __future__ import annotations

import gzip
import re
import shutil
import struct
import tarfile
import zipfile
import zlib
from pathlib import Path, PurePosixPath

MAX_LAYERS = 3
GZIP_MAGIC = b"\x1f\x8b"
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
_SIGNATURES = [  # (leading bytes, what they are) for a clear error message
    (b"BZh", "bzip2-compressed data"),
    (b"\xfd7zXZ\x00", "xz-compressed data"),
    (b"7z\xbc\xaf\x27\x1c", "a 7-Zip archive"),
    (b"Rar!", "a RAR archive"),
    (b"PAR1", "a Parquet file"),
    (b"\x80", "a Python pickle (e.g. a PyTorch .bin/.pt checkpoint)"),
]


class ArchiveError(ValueError):
    """The download cannot be turned into a folder of checkpoint files."""


def _head(path: Path, n: int = 512) -> bytes:
    with open(path, "rb") as f:
        return f.read(n)


def _kind(path: Path) -> str:
    head = _head(path)
    if head.startswith(GZIP_MAGIC):
        return "gzip"
    if head.startswith(ZSTD_MAGIC):
        return "zstd"
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06")) or zipfile.is_zipfile(path):
        return "zip"
    if head[257:262] == b"ustar" or tarfile.is_tarfile(path):
        return "tar"
    return "unknown"


def _gzip_original_name(path: Path) -> str:
    """The FNAME field of a gzip header (RFC 1952), or '' when the writer did not record one."""
    head = _head(path, 4096)
    flags, pos = head[3], 10
    if flags & 0x04:  # FEXTRA
        pos += 2 + struct.unpack("<H", head[pos:pos + 2])[0]
    if not flags & 0x08:  # FNAME
        return ""
    end = head.find(b"\0", pos)
    return head[pos:end].decode("latin-1") if end != -1 else ""


def _gunzip(src: Path, dst: Path) -> None:
    try:
        with gzip.open(src, "rb") as fin, open(dst, "wb") as fout:
            shutil.copyfileobj(fin, fout, 1 << 20)
    except (EOFError, OSError, zlib.error) as e:
        dst.unlink(missing_ok=True)
        raise ArchiveError(f"gzip stream is truncated or corrupt ({e}); the download may have been cut off") from e


def _zstandard_module():
    try:
        import zstandard
        return zstandard
    except ImportError:
        return None


def _unzstd(src: Path, dst: Path) -> None:
    """Decompress every frame of a zstd file (streaming writers often emit several)."""
    zstandard = _zstandard_module()
    try:
        if zstandard is not None:
            with open(src, "rb") as fin, open(dst, "wb") as fout:
                reader = zstandard.ZstdDecompressor().stream_reader(fin, read_across_frames=True)
                shutil.copyfileobj(reader, fout, 1 << 20)
            return
        try:
            from compression import zstd  # Python 3.14+
        except ImportError:
            raise ArchiveError("the download is zstd-compressed and this Python cannot read zstd: "
                               "run `pip install zstandard` (it is in requirements.txt)") from None
        with zstd.open(src, "rb") as fin, open(dst, "wb") as fout:
            shutil.copyfileobj(fin, fout, 1 << 20)
    except ArchiveError:
        dst.unlink(missing_ok=True)
        raise
    except Exception as e:  # zstandard.ZstdError, compression.zstd.ZstdError, EOFError, OSError
        dst.unlink(missing_ok=True)
        raise ArchiveError(f"zstd stream is truncated or corrupt ({e}); the download may have been cut off") from e


def _describe(path: Path) -> str:
    head = _head(path, 64)
    if len(head) >= 10:
        (n,) = struct.unpack("<Q", head[:8])
        if 0 < n < 100_000_000 and head[8:9] == b"{":
            return "a single .safetensors weights file (no adapter_config.json next to it)"
    for magic, what in _SIGNATURES:
        if head.startswith(magic):
            return what
    text = head.decode("utf-8", errors="replace").strip()
    if text and all(c.isprintable() or c.isspace() for c in text):
        return f"text starting with {text[:60]!r}"
    return "unknown binary data starting with " + head[:16].hex(" ")


def _extract_tar(path: Path, destination: Path) -> None:
    try:
        with tarfile.open(path, "r:*") as t:
            t.extractall(destination, filter="data")
    except EOFError as e:
        raise ArchiveError(f"tar archive is truncated ({e}); the download may have been cut off") from e
    except tarfile.ReadError as e:
        if "unexpected end of data" in str(e):  # a decompressor that stops quietly on a cut-off stream (zstandard)
            raise ArchiveError(f"tar archive is truncated ({e}); the download may have been cut off") from e
        raise ArchiveError(f"tar archive could not be extracted ({e})") from e
    except tarfile.TarError as e:
        raise ArchiveError(f"tar archive could not be extracted ({e})") from e


def _extract_zip(path: Path, destination: Path) -> None:
    try:
        with zipfile.ZipFile(path) as z:
            for item in z.infolist():
                name = item.filename.replace("\\", "/")
                if name.startswith("/") or re.match(r"^[A-Za-z]:", name) or ".." in PurePosixPath(name).parts:
                    raise ArchiveError(f"archive contains an unsafe path: {item.filename!r}")
            z.extractall(destination)
    except zipfile.BadZipFile as e:
        raise ArchiveError(f"ZIP archive is corrupt ({e})") from e


def extract_checkpoint(archive: Path, destination: Path) -> None:
    """Extract `archive` into `destination`, peeling off up to MAX_LAYERS gzip/zstd layers first.
    Intermediate files are written next to `archive` and removed once used."""
    destination.mkdir(parents=True, exist_ok=True)
    current, layers, inner_name = archive, [], ""
    try:
        while (kind := _kind(current)) in ("gzip", "zstd"):
            if len(layers) == MAX_LAYERS:
                raise ArchiveError(f"more than {MAX_LAYERS} nested compression layers ({' > '.join(layers)})")
            layers.append(kind)
            unpacked = archive.with_name(f"{archive.name}.layer{len(layers)}")
            if kind == "gzip":
                inner_name = _gzip_original_name(current) or inner_name
                _gunzip(current, unpacked)
            else:
                _unzstd(current, unpacked)
            if current is not archive:
                current.unlink()
            current = unpacked
        if kind == "tar":
            _extract_tar(current, destination)
        elif kind == "zip":
            _extract_zip(current, destination)
        else:
            wrap = f" (inside {' > '.join(layers)} compression" + (f", original file name '{inner_name}'" if inner_name else "") + ")"
            raise ArchiveError(f"download is not a tar or ZIP archive{wrap if layers else ''}: it is {_describe(current)}")
    finally:
        if current is not archive and current.exists():
            current.unlink()
