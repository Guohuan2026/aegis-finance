"""A filing's XBRL zip from a raw snapshot, opened safely (D-128 EEE1).

The zip must be listed in its snapshot folder's MANIFEST.json with the same SHA-256 and size. Its entries must be
plain file names (no folder, no `..`, no drive or absolute path) and unique even ignoring case, with a bounded
count and size; sizes are checked while reading, not only from the zip's own header. The files are written to a
temporary folder that is removed when the caller is done: nothing extracted is kept.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

MAX_ENTRIES = 500
MAX_ENTRY_BYTES = 64_000_000
MAX_TOTAL_BYTES = 256_000_000
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-]*")


class ArchiveRefused(ValueError):
    """The zip is not the recorded snapshot file, or one of its entries is unsafe; nothing was extracted."""


def verified_bytes(path: Path) -> bytes:
    """The zip's bytes, after matching them to the snapshot manifest beside it."""
    manifest = path.parent / "MANIFEST.json"
    if not manifest.is_file():
        raise ArchiveRefused(f"{path}: no MANIFEST.json beside it, so it is not a recorded snapshot file")
    entry = json.loads(manifest.read_text())["files"].get(path.name)
    if entry is None:
        raise ArchiveRefused(f"{path.name} is not listed in {manifest}")
    data = path.read_bytes()
    size = entry.get("bytes", len(data))  # the earliest manifests record no size; the hash always decides
    if len(data) != size or hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise ArchiveRefused(f"{path}: bytes do not match the snapshot manifest (changed since download)")
    return data


def _check_names(infos: list[zipfile.ZipInfo]) -> None:
    if len(infos) > MAX_ENTRIES:
        raise ArchiveRefused(f"{len(infos)} entries, more than {MAX_ENTRIES}")
    seen: set[str] = set()
    for info in infos:
        name = info.filename
        if info.is_dir() or not SAFE_NAME.fullmatch(name) or ".." in name:
            raise ArchiveRefused(f"unsafe entry name {name!r} (only plain file names are accepted)")
        if name.lower() in seen:
            raise ArchiveRefused(f"duplicate entry name {name!r}")
        seen.add(name.lower())
        if info.file_size > MAX_ENTRY_BYTES:
            raise ArchiveRefused(f"{name}: {info.file_size:,} bytes, more than {MAX_ENTRY_BYTES:,}")


@contextmanager
def extracted(path: Path) -> Iterator[Path]:
    """Yield a temporary folder holding the verified zip's files; the folder is deleted afterwards."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(verified_bytes(path)))
    except zipfile.BadZipFile as exc:
        raise ArchiveRefused(f"{path}: not a zip file ({exc})") from exc
    infos = archive.infolist()
    _check_names(infos)
    with tempfile.TemporaryDirectory(prefix="aegis-xbrl-") as tmp:
        folder, total = Path(tmp), 0
        for info in infos:
            with archive.open(info) as src:
                data = src.read(MAX_ENTRY_BYTES + 1)  # the header's size is not trusted
            total += len(data)
            if len(data) > MAX_ENTRY_BYTES or total > MAX_TOTAL_BYTES:
                raise ArchiveRefused(f"{path.name}: extracted size over the limit at {info.filename}")
            (folder / info.filename).write_bytes(data)
        yield folder
