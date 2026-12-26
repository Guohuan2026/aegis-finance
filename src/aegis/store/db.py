"""DuckDB store: schema creation and idempotent loading of SEC companyfacts and submissions snapshots.

The database is derived: it can always be rebuilt from the raw snapshots, which are never edited.
"""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import duckdb
import pandas as pd

SCHEMA = Path(__file__).with_name("schema.sql")
TAXONOMIES = ("us-gaap", "dei")
VALUE_SCALE = 6  # fact.value is DECIMAL(38, 6); finer values are refused, never silently rounded
FACT_COLUMNS = (
    "fact_id", "cik", "taxonomy", "concept", "unit", "value", "period_start", "period_end",
    "accession", "form", "filed_date", "fy", "fp", "frame", "snapshot_id",
)  # fmt: skip
_INTEGER_COLUMNS = ("cik", "fy")


@dataclass(frozen=True)
class LoadReport:
    snapshot_id: str
    facts_inserted: int
    duplicates_identical: int  # same filing, period and value repeated in the feed: collapsed to one row
    conflicts: int  # same filing and period with different values: none loaded, exception recorded
    value_changes: int  # fact stored from an earlier snapshot now has another value: old kept, exception


class SnapshotIntegrityError(RuntimeError):
    """A raw file no longer matches the hash recorded when it was downloaded."""


def connect(path: str | Path = ":memory:") -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(str(path))
    con.execute(SCHEMA.read_text())
    return con


def key_hash(*parts: object) -> str:
    text = "|".join("" if p is None else str(p) for p in parts)
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def manifest_entry(path: str | Path) -> dict[str, str]:
    """Provenance for a raw file from its directory's MANIFEST.json, after re-checking its hash."""
    path = Path(path)
    manifest = json.loads((path.parent / "MANIFEST.json").read_text())
    entry = manifest["files"][path.name]
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != entry["sha256"]:
        raise SnapshotIntegrityError(f"{path.name}: sha256 {actual} != manifest {entry['sha256']}")
    return {"url": entry.get("url", ""), "retrieved_at": entry.get("retrieved_at") or manifest.get("retrieved", "")}


def _flatten(doc: dict, snapshot_id: str) -> tuple[int, dict[str, list], dict[str, set[Decimal]], int]:
    cik = int(doc["cik"])
    rows: dict[str, list] = {}
    values: dict[str, set[Decimal]] = {}
    duplicates = 0
    for taxonomy in TAXONOMIES:
        for concept, node in doc.get("facts", {}).get(taxonomy, {}).items():
            for unit, items in node.get("units", {}).items():
                for r in items:
                    val = Decimal(r["val"])  # the JSON is parsed with parse_float=Decimal: digits as filed
                    if val.as_tuple().exponent < -VALUE_SCALE:
                        raise ValueError(f"{concept} {r['end']} {r['accn']}: {val} exceeds {VALUE_SCALE} decimals")
                    fid = key_hash(cik, taxonomy, concept, unit, r.get("start"), r["end"], r["accn"])
                    if fid in values:
                        duplicates += val in values[fid]
                        values[fid].add(val)
                        continue
                    values[fid] = {val}
                    rows[fid] = [
                        fid, cik, taxonomy, concept, unit, format(val, "f"), r.get("start"), r["end"],
                        r["accn"], r.get("form", ""), r["filed"], r.get("fy"), r.get("fp"), r.get("frame"),
                        snapshot_id,
                    ]  # fmt: skip
    return cik, rows, values, duplicates


def _exception(kind: str, exception_id: str, row: list, detail: str) -> tuple:
    # data_exception columns: id, cik, concept, period_end, accession, kind, detail (status defaults 'open')
    return (exception_id, row[1], row[3], row[7], row[8], kind, detail)


def load_companyfacts(
    con: duckdb.DuckDBPyConnection, path: str | Path, *, url: str = "", retrieved_at: str = ""
) -> LoadReport:
    """Load one companyfacts JSON in a single transaction. Re-loading the same bytes is a no-op.

    Every vintage is kept: a period reported in several filings gives one row per filing. The same
    filing and period repeated with the same value collapses to one row; with different values, none
    is loaded and a `data_exception` is recorded, so nothing downstream silently picks one.
    """
    raw = Path(path).read_bytes()
    snapshot_id = hashlib.sha256(raw).hexdigest()
    if con.execute("SELECT 1 FROM source_snapshot WHERE snapshot_id = ?", [snapshot_id]).fetchone():
        return LoadReport(snapshot_id, 0, 0, 0, 0)
    cik, rows, values, duplicates = _flatten(json.loads(raw, parse_float=Decimal), snapshot_id)
    conflicts = {fid for fid, vals in values.items() if len(vals) > 1}
    stored = dict(con.execute("SELECT fact_id, value FROM fact WHERE cik = ?", [cik]).fetchall())
    changed = {fid for fid in rows.keys() & stored.keys() - conflicts if Decimal(rows[fid][5]) != stored[fid]}
    exceptions = []
    for fid in sorted(conflicts):
        detail = f"values {sorted(map(str, values[fid]))} in one filing"
        exceptions.append(_exception("conflicting_duplicate", key_hash("conflict", fid), rows[fid], detail))
    for fid in sorted(changed):
        detail = f"stored {stored[fid]}; snapshot {snapshot_id[:12]} has {rows[fid][5]}"
        exceptions.append(_exception("snapshot_value_change", key_hash("change", fid, snapshot_id), rows[fid], detail))
    new = [r for fid, r in rows.items() if fid not in conflicts and fid not in stored]
    filings = {r[8]: (r[8], cik, r[9], r[10], r[11], r[12]) for r in rows.values()}
    frame = pd.DataFrame(new, columns=FACT_COLUMNS).astype(
        {c: ("Int64" if c in _INTEGER_COLUMNS else "string") for c in FACT_COLUMNS}
    )
    con.begin()
    try:
        con.execute(
            "INSERT INTO source_snapshot VALUES (?, 'sec.companyfacts', ?, ?, ?, ?, 'public_filing')",
            [snapshot_id, url, retrieved_at, len(raw), str(path)],
        )
        if exceptions:
            con.executemany("INSERT OR IGNORE INTO data_exception VALUES (?, ?, ?, ?, ?, ?, ?, 'open')", exceptions)
        con.executemany("INSERT OR IGNORE INTO filing VALUES (?, ?, ?, ?, ?, ?)", list(filings.values()))
        con.register("new_facts", frame)
        con.execute(
            """INSERT INTO fact SELECT fact_id, cik, taxonomy, concept, unit, CAST(value AS DECIMAL(38, 6)),
                   CAST(period_start AS DATE), CAST(period_end AS DATE), accession, form,
                   CAST(filed_date AS DATE), fy, fp, frame, snapshot_id
               FROM new_facts"""
        )
        con.unregister("new_facts")
        con.commit()
    except Exception:
        con.rollback()
        raise
    return LoadReport(snapshot_id, len(new), duplicates, len(conflicts), len(changed))


def load_submissions(con: duckdb.DuckDBPyConnection, path: str | Path, *, url: str = "", retrieved_at: str = "") -> int:
    """Load EDGAR acceptance times from a submissions JSON (its `filings.recent` block). Idempotent.

    Returns the number of filings added. An accession already stored keeps its first acceptance time.
    Older filings listed only in the feed's paged `files` are not loaded (docs/LIMITATIONS.md).
    """
    raw = Path(path).read_bytes()
    snapshot_id = hashlib.sha256(raw).hexdigest()
    if con.execute("SELECT 1 FROM source_snapshot WHERE snapshot_id = ?", [snapshot_id]).fetchone():
        return 0
    doc = json.loads(raw)
    cik, recent = int(doc["cik"]), doc["filings"]["recent"]
    columns = (recent["accessionNumber"], recent["form"], recent["filingDate"], recent["acceptanceDateTime"])
    rows = [
        (accn, cik, form, filed, datetime.fromisoformat(stamp).astimezone(UTC).replace(tzinfo=None), snapshot_id)
        for accn, form, filed, stamp in zip(*columns, strict=True)
        if stamp
    ]
    before = con.execute("SELECT count(*) FROM filing_acceptance").fetchone()[0]
    con.begin()
    try:
        con.execute(
            "INSERT INTO source_snapshot VALUES (?, 'sec.submissions', ?, ?, ?, ?, 'public_filing')",
            [snapshot_id, url, retrieved_at, len(raw), str(path)],
        )
        con.executemany("INSERT OR IGNORE INTO filing_acceptance VALUES (?, ?, ?, ?, ?, ?)", rows)
        con.commit()
    except Exception:
        con.rollback()
        raise
    check_filing_dates(con)
    return con.execute("SELECT count(*) FROM filing_acceptance").fetchone()[0] - before


def check_filing_dates(con: duckdb.DuckDBPyConnection) -> int:
    """Record a `filing_date_mismatch` exception wherever the two SEC feeds disagree on a filing date."""
    rows = con.execute(
        """SELECT a.accession, a.cik, a.filing_date, g.filed_date FROM filing_acceptance a
           JOIN filing g ON g.accession = a.accession WHERE a.filing_date <> g.filed_date ORDER BY a.accession"""
    ).fetchall()
    exceptions = [
        (key_hash("filing_date", accn), cik, "filing_date", None, accn, "filing_date_mismatch",
         f"submissions feed {sub}; companyfacts {facts}")
        for accn, cik, sub, facts in rows
    ]  # fmt: skip
    if exceptions:
        con.executemany("INSERT OR IGNORE INTO data_exception VALUES (?, ?, ?, ?, ?, ?, ?, 'open')", exceptions)
    return len(exceptions)


def load_overrides(con: duckdb.DuckDBPyConnection, path: str | Path) -> int:
    """Load cited corrections/supplements from a CSV whose columns match the `override` table."""
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        if not r["citation"].strip() or not r["reason"].strip():
            raise ValueError(f"override {r['override_id']} lacks a citation or reason")
        if r["kind"] not in ("correction", "supplement"):
            raise ValueError(f"override {r['override_id']}: unknown kind {r['kind']!r}")
    con.executemany(
        "INSERT OR REPLACE INTO override VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                r["override_id"], int(r["cik"]), r["kind"], r["line_item"], int(r["fiscal_year"]), r["accession"],
                Decimal(r["value"]), r["reason"], r["citation"], r["author"], r.get("approved_by") or None,
            )
            for r in rows
        ],
    )  # fmt: skip
    return len(rows)


def table_checksums(con: duckdb.DuckDBPyConnection) -> dict[str, str]:
    """Order-independent checksums of table contents, for the logical-reproducibility check (G1)."""
    out = {}
    tables = ("filing", "filing_acceptance", "fact", "data_exception", "override", "std_financials", "qa_result",
              "output_dependency")  # fmt: skip
    for table in tables:
        digest = hashlib.sha256()
        for line in sorted(json.dumps(r, default=str) for r in con.execute(f"SELECT * FROM {table}").fetchall()):
            digest.update(line.encode())
        out[table] = digest.hexdigest()
    return out


def replace_company_rows(con: duckdb.DuckDBPyConnection, table: str, frame: pd.DataFrame, cik: int, basis: str) -> None:
    """Replace one company's rows for one basis in a derived table, casting to the table's declared types."""
    if table not in ("std_financials", "qa_result", "output_dependency"):
        raise ValueError(f"not a derived table: {table}")
    columns = [(name, ctype) for name, ctype, *_ in con.execute(f"DESCRIBE {table}").fetchall()]
    if list(frame.columns) != [name for name, _ in columns]:
        raise ValueError(
            f"{table}: frame columns {list(frame.columns)} do not match the table {[n for n, _ in columns]}. "
            "If the database was created by an older version, build into a new --db file: "
            "the database is derived and is rebuilt from the raw snapshots."
        )
    text = frame.apply(lambda col: col.map(lambda v: None if pd.isna(v) else str(v))).astype("string")
    casts = ", ".join(f"CAST({name} AS {ctype})" for name, ctype in columns)
    con.begin()
    try:
        con.execute(f"DELETE FROM {table} WHERE cik = ? AND basis = ?", [cik, basis])
        con.register("rows_to_save", text)
        con.execute(f"INSERT INTO {table} SELECT {casts} FROM rows_to_save")
        con.unregister("rows_to_save")
        con.commit()
    except Exception:
        con.rollback()
        raise
