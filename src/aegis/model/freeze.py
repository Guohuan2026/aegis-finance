"""Freezing an approved assumption set (M3 increment 5, slice 5a; CC9, D-089).

A set is frozen when its content hash (`AssumptionSet.set_id`) has a row in the committed, append-only ledger
`configs/assumptions/frozen.csv`. Only an approved set with no pending judgments can be frozen. The TOML file is
never changed: editing a frozen set gives it a new hash, so the edited set is not frozen until it is frozen again
with a reason. Valuation (increment 6) reads only a frozen set through `require_frozen` (DATA_SCHEMA R8: a set is
frozen, its hash recorded, before its valuation output is viewed, so the set cannot be tuned to a result).
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from aegis.model.assumptions import AssumptionSet

LEDGER = Path("configs/assumptions/frozen.csv")
FIELDS = ("set_id", "cik", "scenario", "as_of", "file", "approved_by", "frozen_by", "frozen_at", "reason")
SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Frozen:
    set_id: str
    cik: int
    scenario: str
    as_of: str
    file: str
    approved_by: str
    frozen_by: str
    frozen_at: str  # UTC, ISO 8601
    reason: str


def read_ledger(path: str | Path = LEDGER) -> tuple[Frozen, ...]:
    """The ledger's rows in order; a missing ledger is empty. Refuses a malformed or doubled row."""
    path = Path(path)
    if not path.exists():
        return ()
    out, seen = [], set()
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(FIELDS)}")
        for r in reader:
            if None in r or None in r.values():
                raise ValueError(f"{path}: a row has the wrong number of fields")
            if not SHA256.fullmatch(r["set_id"]) or r["set_id"] in seen:
                raise ValueError(f"{path}: {r['set_id'][:12] or '(none)'} is not a new 64-character set hash")
            if not all(r[k] for k in FIELDS):
                raise ValueError(f"{path}: {r['set_id'][:12]} has an empty field")
            datetime.fromisoformat(r["frozen_at"])
            seen.add(r["set_id"])
            out.append(Frozen(r["set_id"], int(r["cik"]), *(r[k] for k in FIELDS[2:])))
    return tuple(out)


def frozen_record(aset: AssumptionSet, path: str | Path = LEDGER) -> Frozen | None:
    """The ledger row for this set's current content, or None (an edited set is not frozen)."""
    rows = [f for f in read_ledger(path) if f.set_id == aset.set_id]
    if rows and (rows[0].cik, rows[0].scenario, rows[0].as_of) != (aset.cik, aset.scenario, aset.as_of.isoformat()):
        raise ValueError(f"the ledger row for {aset.set_id[:12]} names another company, scenario or date")
    return rows[0] if rows else None


def freeze(aset: AssumptionSet, file: str, frozen_by: str, reason: str, path: str | Path = LEDGER,
           now: datetime | None = None) -> Frozen:  # fmt: skip
    """Append a ledger row for an approved set. Refuses a draft, a set already frozen, or an empty name or reason."""
    if aset.status != "approved" or not aset.approved_by:
        raise ValueError(f"set {aset.set_id[:12]} is {aset.status}, not approved: only an approved set can be frozen")
    if aset.pending_judgments():
        raise ValueError(f"set {aset.set_id[:12]} holds pending judgments: {aset.pending_judgments()}")
    if not frozen_by.strip() or not reason.strip():
        raise ValueError("freezing needs who froze the set and why")
    if any(c in s for s in (file, frozen_by, reason) for c in "\r\n"):
        raise ValueError("the file, name and reason must be one line each")
    existing = frozen_record(aset, path)
    if existing is not None:
        raise ValueError(f"set {aset.set_id[:12]} was already frozen at {existing.frozen_at} by {existing.frozen_by}")
    when = (now or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="seconds")
    row = Frozen(aset.set_id, aset.cik, aset.scenario, aset.as_of.isoformat(), file, aset.approved_by,
                 frozen_by.strip(), when, reason.strip())  # fmt: skip
    path = Path(path)
    new = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        if new:
            w.writerow(FIELDS)
        w.writerow([row.set_id, row.cik, row.scenario, row.as_of, row.file, row.approved_by, row.frozen_by,
                    row.frozen_at, row.reason])  # fmt: skip
    read_ledger(path)  # the file still reads whole
    return row


def require_frozen(aset: AssumptionSet, path: str | Path = LEDGER) -> Frozen:
    """The gate valuation calls: the set's current content must be frozen."""
    record = frozen_record(aset, path)
    if record is None:
        raise ValueError(
            f"set {aset.set_id[:12]} ({aset.scenario}, {aset.as_of}) is not frozen: valuation reads only "
            "a frozen set; freeze it with `aegis assumptions freeze` (an edited set needs a new freeze)"
        )
    return record
