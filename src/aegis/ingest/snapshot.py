"""Immutable raw snapshots: one dated folder per source and group, each with a SHA-256 MANIFEST.json (D-029).

Layout: `<raw_root>/<source>/<snapshot>/<group>/<file>`, where `<snapshot>` is the UTC date of the run
(`2026-11-26`). A file is written once, in exclusive-create mode, and never overwritten:

- a file the manifest lists is skipped only after its SHA-256 matches the manifest;
- a file the manifest does not list, or a listed file that is gone, stops the run, because either
  means something outside ingest changed the folder;
- a same-day refresh (`refresh=True`) goes to a new folder (`2026-11-26-2`, then `-3`, ...), so the
  first capture stays as it was.

Each manifest records the URL, SHA-256, size, retrieval time (UTC), source and licence class of every
file, never a request header. It is also copied to `<manifest_root>/<source>/<snapshot>/<group>.json`,
which is committed; the raw files are not.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from aegis.store.db import SnapshotIntegrityError

MAX_BYTES = 200_000_000  # larger responses are refused rather than truncated
TIMEOUT_SECONDS = 60
Fetch = Callable[[str, Mapping[str, str]], tuple[bytes, str]]  # (url, headers) -> (body, final url)


@dataclass(frozen=True)
class Planned:
    """One file to capture."""

    source: str  # e.g. "sec.companyfacts", "sec.document", "boc.valet"
    group: str  # folder inside the snapshot, e.g. "hsy" or "valet"
    url: str
    name: str  # file name inside the group folder
    license_class: str  # "public_filing" | "attribution_required"


@dataclass(frozen=True)
class Snapshot:
    snapshot_id: str  # sha256 of the bytes
    source: str
    url: str
    retrieved_at: str  # ISO 8601, UTC
    path: Path
    license_class: str
    fetched: bool  # False when an existing, hash-verified file was kept


def check_url(url: str, hosts: Iterable[str]) -> None:
    """Refuse anything but HTTPS to an allowed host (exact host match, so look-alike domains fail)."""
    parts = urllib.parse.urlparse(url)
    if parts.scheme != "https" or parts.hostname not in set(hosts):
        raise ValueError(f"refusing {url}: only https to {sorted(hosts)}")


class SameHostRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to HTTPS on the same host. urllib would otherwise resend the request
    headers, including the SEC contact in the User-Agent, to whatever host a redirect names."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlparse(req.full_url), urllib.parse.urlparse(newurl)
        if new.scheme != "https" or new.hostname != old.hostname:
            raise urllib.error.HTTPError(newurl, code, f"refusing redirect from {old.hostname} to {newurl}",
                                         headers, fp)  # fmt: skip
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(SameHostRedirects)


def http_get(url: str, headers: Mapping[str, str]) -> tuple[bytes, str]:
    """GET a URL; returns the body and the final URL (the caller re-checks its host as well)."""
    request = urllib.request.Request(url, headers=dict(headers))
    with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as response:
        return response.read(MAX_BYTES + 1), response.geturl()


def snapshot_name(base: Path, day: date, refresh: bool) -> str:
    """Today's folder name; with `refresh`, the next free `<date>-N` once today's folder exists."""
    name = day.isoformat()
    if not refresh or not (base / name).exists():
        return name
    n = 2
    while (base / f"{name}-{n}").exists():
        n += 1
    return f"{name}-{n}"


def read_manifest(folder: Path) -> dict:
    path = folder / "MANIFEST.json"
    return json.loads(path.read_text()) if path.exists() else {"files": {}}


def _write_json(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)


def _verified(path: Path, entry: dict) -> None:
    if not path.exists():
        raise SnapshotIntegrityError(f"{path} is listed in MANIFEST.json but missing; use a refresh snapshot")
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != entry["sha256"]:
        raise SnapshotIntegrityError(f"{path}: sha256 {actual} != manifest {entry['sha256']}")


def capture(
    items: list[Planned],
    folder: Path,
    *,
    headers: Mapping[str, str],
    hosts: Iterable[str],
    pace_seconds: float,
    manifest_copy: Path | None = None,
    fetch: Fetch | None = None,
    sleep: Callable[[float], None] | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    log: Callable[[str], None] = print,
) -> list[Snapshot]:
    """Capture `items` (all of one group) into `folder`; returns one Snapshot per item.

    Requests are made one at a time, `pace_seconds` apart. The manifest is rewritten after every new
    file, so an interrupted run leaves a consistent folder that a rerun completes.
    """
    hosts, fetch, sleep = frozenset(hosts), fetch or http_get, sleep or time.sleep
    for item in items:
        check_url(item.url, hosts)
    folder.mkdir(parents=True, exist_ok=True)
    manifest = read_manifest(folder)
    out, requested = [], False
    for item in items:
        path = folder / item.name
        entry = manifest["files"].get(item.name)
        if entry is not None:
            if entry["url"] != item.url:
                raise SnapshotIntegrityError(f"{path}: manifest URL {entry['url']} != planned {item.url}")
            _verified(path, entry)
            log(f"exists, hash verified: {path}")
            out.append(Snapshot(entry["sha256"], item.source, item.url, entry["retrieved_at"], path,
                                item.license_class, fetched=False))  # fmt: skip
            continue
        if path.exists():
            raise SnapshotIntegrityError(f"{path} exists but is not in MANIFEST.json; refusing to adopt or replace it")
        if requested:
            sleep(pace_seconds)
        body, final_url = fetch(item.url, headers)
        requested = True
        check_url(final_url, hosts)  # a redirect must not leave the allowed hosts
        if len(body) > MAX_BYTES:
            raise ValueError(f"{item.url}: response larger than {MAX_BYTES:,} bytes")
        retrieved_at = now().astimezone(UTC).isoformat(timespec="seconds")
        with open(path, "xb") as fh:  # exclusive create: never overwrites
            fh.write(body)
        digest = hashlib.sha256(body).hexdigest()
        manifest["files"][item.name] = {"url": item.url, "sha256": digest, "bytes": len(body),
                                        "retrieved_at": retrieved_at, "source": item.source,
                                        "license_class": item.license_class}  # fmt: skip
        _write_json(folder / "MANIFEST.json", manifest)
        log(f"fetched {path} ({len(body):,} bytes)")
        out.append(Snapshot(digest, item.source, item.url, retrieved_at, path, item.license_class, fetched=True))
    if manifest_copy is not None and manifest["files"]:
        _write_json(manifest_copy, manifest)
    return out
