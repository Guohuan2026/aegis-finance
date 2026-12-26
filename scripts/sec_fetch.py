"""Download specific SEC EDGAR documents into a raw-snapshot folder, with a SHA-256 manifest.

Usage:
    SEC_USER_AGENT="<name> <contact email>" python -I sec_fetch.py <raw_dir> <url> [<url> ...]

Only www.sec.gov and data.sec.gov URLs are accepted. Requests are paced at 2 per second (SEC's
fair-access ceiling is 10 per second). Existing files are never overwritten: raw snapshots are
immutable. The manifest records each file's URL, SHA-256 and retrieval time, never the User-Agent.
This is a Phase 0 helper, superseded by `aegis ingest` (D-029); kept so the 2026-11-25 snapshots
stay reproducible.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ALLOWED_HOSTS = {"www.sec.gov", "data.sec.gov"}


def _name_for(url: str) -> str:
    parts = urllib.parse.urlparse(url)
    if parts.hostname not in ALLOWED_HOSTS or parts.scheme != "https":
        raise ValueError(f"refusing non-SEC URL: {url}")
    return parts.path.strip("/").replace("/", "__")


def main(raw_dir: Path, urls: list[str]) -> None:
    ua = os.environ.get("SEC_USER_AGENT")
    if not ua:
        sys.exit("Set SEC_USER_AGENT to '<name> <contact email>' (SEC fair-access policy).")
    raw_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = raw_dir / "MANIFEST.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {"files": {}}
    for url in urls:
        out = raw_dir / _name_for(url)
        if out.exists():
            print(f"exists, not refetched: {out.name}")
            continue
        req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "identity"})
        with urllib.request.urlopen(req, timeout=60) as resp:  # host checked by _name_for
            data = resp.read()
        out.write_bytes(data)
        manifest["files"][out.name] = {
            "url": url,
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
            "retrieved_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }
        print(f"{out.name} ({len(data):,} bytes)")
        time.sleep(0.5)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True))


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2:])
