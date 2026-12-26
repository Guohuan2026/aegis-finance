"""Trim an EDGAR submissions JSON to the annual filings, for a small committed test fixture.

Usage: python -I scripts/make_submissions_fixture.py <submissions.json> <out.json>

Keeps the 10-K and 10-K/A rows of `filings.recent` and the columns the loader reads, unchanged. The
output records the source file's sha256, URL and retrieval time from the raw snapshot's MANIFEST.json.
SEC EDGAR data are public filings.
"""

import hashlib
import json
import sys
from pathlib import Path

FORMS = {"10-K", "10-K/A"}
COLUMNS = ("accessionNumber", "form", "filingDate", "acceptanceDateTime", "reportDate")


def main(src: Path, out: Path) -> None:
    raw = src.read_bytes()
    manifest = json.loads((src.parent / "MANIFEST.json").read_text())
    entry = manifest["files"][src.name]
    digest = hashlib.sha256(raw).hexdigest()
    if digest != entry["sha256"]:
        sys.exit(f"{src.name}: sha256 does not match MANIFEST.json")
    doc = json.loads(raw)
    recent = doc["filings"]["recent"]
    keep = [i for i, form in enumerate(recent["form"]) if form in FORMS]
    trimmed = {
        "cik": doc["cik"],
        "name": doc["name"],
        "fixture_provenance": {
            "source_url": entry.get("url"),
            "source_sha256": digest,
            "retrieved_at": entry.get("retrieved_at"),
            "rule": "10-K and 10-K/A rows of filings.recent; columns used by the loader; values unchanged",
        },
        "filings": {"recent": {c: [recent[c][i] for i in keep] for c in COLUMNS}},
    }
    out.write_text(json.dumps(trimmed, indent=1, sort_keys=True) + "\n")
    print(f"{out}: {len(keep)} filings, {out.stat().st_size} bytes")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
