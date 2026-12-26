"""The taxonomy snapshot: Arelle's web cache, frozen and hash-verified before any filing is read (D-125 CCC2).

Arelle resolves the FASB and SEC taxonomies a filing imports from its cache folder. The cache lives under
`data/local/taxonomy` (not committed); its manifest, `data/manifests/taxonomy/MANIFEST.json`, is committed and
lists every file with its size and SHA-256. A filing is read only when the cache matches the manifest exactly: a
missing, changed or unrecorded file refuses the read, so two runs cannot silently resolve different taxonomies.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

CACHE = Path("data/local/taxonomy")
MANIFEST = Path("data/manifests/taxonomy/MANIFEST.json")


@dataclass(frozen=True)
class Problem:
    path: str
    kind: str  # missing | changed | unrecorded | no_manifest | empty
    detail: str = ""


def _files(cache: Path) -> dict[str, Path]:
    return {p.relative_to(cache).as_posix(): p for p in sorted(cache.rglob("*")) if p.is_file()}


def _entry(path: Path) -> dict[str, object]:
    data = path.read_bytes()
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def record(cache: Path = CACHE, manifest: Path = MANIFEST) -> dict[str, dict[str, object]]:
    """Write the manifest from the cache as it stands (an explicit, reviewed step; the diff shows every change)."""
    files = {rel: _entry(p) for rel, p in _files(cache).items()}
    if not files:
        raise ValueError(f"{cache} holds no files; nothing to record")
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({"files": files}, indent=2, sort_keys=True) + "\n")
    return files


def verify(cache: Path = CACHE, manifest: Path = MANIFEST) -> list[Problem]:
    """Every problem with the cache against the manifest; an empty list means the snapshot is intact."""
    if not manifest.is_file():
        return [Problem(str(manifest), "no_manifest")]
    recorded: dict[str, dict[str, object]] = json.loads(manifest.read_text())["files"]
    if not recorded:
        return [Problem(str(manifest), "empty")]
    present = _files(cache) if cache.is_dir() else {}
    problems = []
    for rel, want in sorted(recorded.items()):
        if rel not in present:
            problems.append(Problem(rel, "missing"))
            continue
        got = _entry(present[rel])
        if got != {"bytes": want["bytes"], "sha256": want["sha256"]}:
            problems.append(Problem(rel, "changed", f"sha256 {got['sha256'][:12]} recorded {str(want['sha256'])[:12]}"))
    problems += [Problem(rel, "unrecorded") for rel in sorted(set(present) - set(recorded))]
    return problems
