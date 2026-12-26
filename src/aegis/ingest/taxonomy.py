"""Taxonomy files the downloaded filings need, fetched into a staging folder (D-128 EEE2, amended).

For each filing zip in a raw snapshot folder (each verified against its manifest), Arelle loads the filing offline
against the committed taxonomy cache plus the staging folder and reports every taxonomy URL it could not find.
Only those files are fetched, one at a time, over HTTPS to the approved hosts below (an `http://` schema location is
fetched from the same host over HTTPS and kept under its `http` cache path). SEC_USER_AGENT is sent to SEC hosts
only; every other host gets a generic User-Agent with no personal data. Files are written to staging with an
exclusive create and logged in `FETCHED.json`; nothing reaches the committed cache until `aegis qa taxonomy
--adopt` copies a reviewed staging folder in and rewrites the manifest.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.parse
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from aegis.ingest import boc, snapshot

SEC_HOSTS = frozenset({"xbrl.sec.gov"})
HOSTS = frozenset({"xbrl.fasb.org", "www.xbrl.org", "www.w3.org"}) | SEC_HOSTS
GENERIC_HEADERS = dict(boc.HEADERS)  # no contact details
PACE_SECONDS = 0.5
MAX_ROUNDS = 12
MAX_FILES = 3000
STAGING = Path("data/local/taxonomy-staging")
LOG = "FETCHED.json"


class TaxonomyFetchError(ValueError):
    """A needed taxonomy file is outside the approved hosts, or a fetch failed; staging keeps what was fetched."""


def https_url(url: str) -> str:
    """The URL actually requested: `http://` becomes `https://` on the same host; the host must be approved."""
    parts = urllib.parse.urlparse(url)
    if parts.scheme not in ("http", "https") or parts.hostname not in HOSTS:
        raise TaxonomyFetchError(f"{url}: not an approved taxonomy host {sorted(HOSTS)}")
    if parts.query or parts.fragment or ".." in parts.path.split("/"):
        raise TaxonomyFetchError(f"{url}: queries, fragments and '..' are not fetched")
    return urllib.parse.urlunparse(parts._replace(scheme="https"))


def cache_path(url: str) -> Path:
    """Where Arelle looks for `url` inside a cache folder (scheme/host/path), relative."""
    parts = urllib.parse.urlparse(url)
    rel = Path(parts.scheme, parts.hostname or "", *[p for p in parts.path.split("/") if p])
    if any(p in ("", ".", "..") for p in rel.parts):
        raise TaxonomyFetchError(f"{url}: unsafe cache path")
    return rel


def missing_urls(entry: Path, cache: Path, staging: Path) -> set[str]:
    """Load `entry` offline against `cache`, falling back to `staging`; the http(s) URLs found in neither."""
    from arelle import Cntlr

    cntlr = Cntlr.Cntlr(logFileName="logToBuffer", disable_persistent_config=True)
    cntlr.webCache.workOffline = True
    cntlr.webCache.cacheDir = str(cache.resolve())
    found, missing = cntlr.webCache.getfilename, set()

    def lookup(url, *args, **kwargs):
        path = found(url, *args, **kwargs)
        if (
            isinstance(url, str)
            and url.startswith(("http://", "https://"))
            and (path is None or not os.path.exists(path))
        ):
            staged = staging / cache_path(url) if urllib.parse.urlparse(url).hostname else None
            if staged is not None and staged.is_file():
                return str(staged.resolve())
            missing.add(url)
        return path

    cntlr.webCache.getfilename = lookup
    model = cntlr.modelManager.load(str(entry))
    try:
        return missing
    finally:
        if model is not None:
            model.close()
        cntlr.close()


def zips(folder: Path) -> list[Path]:
    """Every XBRL zip in a raw snapshot folder (one level of company folders)."""
    return sorted(folder.glob("*/*-xbrl.zip"))


def fetch_missing(
    folder: Path,
    cache: Path,
    staging: Path,
    *,
    sec_headers: Mapping[str, str],
    fetch: snapshot.Fetch | None = None,
    sleep: Callable[[float], None] | None = None,
    log: Callable[[str], None] = print,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> list[str]:
    """Fetch, round by round, the taxonomy files the zips in `folder` need; returns the URLs fetched."""
    from aegis.xbrl import archive, filing

    fetch, sleep = fetch or snapshot.http_get, sleep or time.sleep
    staging.mkdir(parents=True, exist_ok=True)
    log_path = staging / LOG
    record = json.loads(log_path.read_text()) if log_path.exists() else {"files": {}}
    fetched: list[str] = []
    todo = zips(folder)
    if not todo:
        raise TaxonomyFetchError(f"{folder}: no *-xbrl.zip files")
    for round_ in range(MAX_ROUNDS + 1):  # the last pass only scans (Codex BAB4, D-219)
        needed: set[str] = set()
        for path in todo:
            with archive.extracted(path) as extracted:
                needed |= missing_urls(filing.entry_file(extracted), cache, staging)
        if not needed:
            log(f"taxonomy: every file the {len(todo)} filings import is in the cache or staging")
            return fetched
        if round_ == MAX_ROUNDS:
            break
        for url in sorted(needed):
            target = staging / cache_path(url)
            if target.exists():
                raise TaxonomyFetchError(f"{target} exists but Arelle still cannot use it; review staging")
            request = https_url(url)
            if len(fetched) >= MAX_FILES:
                raise TaxonomyFetchError(f"more than {MAX_FILES} taxonomy files needed; stopped")
            if fetched:
                sleep(PACE_SECONDS)
            host = urllib.parse.urlparse(request).hostname
            headers = sec_headers if host in SEC_HOSTS else GENERIC_HEADERS
            try:
                body, final = fetch(request, headers)
            except OSError as exc:
                raise TaxonomyFetchError(f"{request}: {exc}") from exc
            snapshot.check_url(final, {host})  # a redirect must stay on the same host
            if len(body) > snapshot.MAX_BYTES:
                raise TaxonomyFetchError(f"{request}: larger than {snapshot.MAX_BYTES:,} bytes")
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "xb") as fh:
                fh.write(body)
            record["files"][cache_path(url).as_posix()] = {
                "url": url, "requested": request, "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body),
                "retrieved_at": now().astimezone(UTC).isoformat(timespec="seconds"),
            }  # fmt: skip
            log_path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
            fetched.append(url)
            log(f"fetched {request} ({len(body):,} bytes)")
    raise TaxonomyFetchError(f"still missing taxonomy files after {MAX_ROUNDS} rounds; review staging")


def adopt(staging: Path, cache: Path) -> list[str]:
    """Copy reviewed staged files into the cache (never replacing a file); each must match FETCHED.json."""
    record = json.loads((staging / LOG).read_text())["files"]
    added = []
    for rel, entry in sorted(record.items()):
        src, dst = staging / rel, cache / rel
        data = src.read_bytes()
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise TaxonomyFetchError(f"{src}: changed since it was fetched")
        if dst.exists():
            if dst.read_bytes() != data:
                raise TaxonomyFetchError(f"{dst} already in the cache with different bytes; refusing to replace it")
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        with open(dst, "xb") as fh:
            fh.write(data)
        added.append(rel)
    return added
