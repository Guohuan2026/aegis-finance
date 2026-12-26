"""Run records (M2 increment 7a, D-053; Codex X2-X4).

A published run folder is the record of truth: besides the workbook, its manifest and `model.run.json`, it holds
the engine's values (`model.forecast.csv`) and the assumption set (`model.assumptions.csv`) at full precision.
The run record pins every effective input: the code revision and package versions, each history value with the
fact or override it came from and the raw snapshot behind each fact, the concept map, and the curated tables by
content. `input_manifest_sha256` hashes those inputs without machine-local paths or timestamps, so the same inputs
give the same hash on any machine. A run from uncommitted or unknown code is an unverified draft (Codex X3): a
list of changed paths cannot reproduce their contents.

`index` rebuilds the tables `model_run`, `assumption_set`, `assumption` and `forecast_line` from the run folders
into a separate DuckDB file. The index is derived: deleting it loses nothing, and it is never the M1 store.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import platform
import subprocess
import tempfile
from importlib import metadata
from pathlib import Path

import duckdb
import pandas as pd

from aegis.model.assumptions import KEYS, AssumptionSet
from aegis.model.engine import ModelResult
from aegis.model.history import History
from aegis.standardize import statements as st

RECORD_VERSION = 3  # 1: increment 5d (no inputs manifest, no sidecars); 2: 7a (no reconciliation)
INDEXED = 2  # the oldest format the index reads
FORECAST, ASSUMPTIONS = "model.forecast.csv", "model.assumptions.csv"
FORECAST_FIELDS = ("group", "line", "fiscal_year", "value")
ASSUMPTION_FIELDS = ("key", "period_index", "value", "unit", "basis", "source_ref")
DEBT_FIELDS = ("opening", "issued", "repaid", "closing", "interest")
PACKAGES = ("duckdb", "numpy", "openpyxl", "pandas")
CONFIG = tuple(Path(st.__file__).parent / name for name in ("concept_map.csv", "line_items.csv"))
VERIFIED, UNVERIFIED = "verified", "unverified draft"
ROOT = Path(__file__).resolve().parents[2]  # the checkout when run from source (src layout)


def _git(root: Path, *args: str) -> str:
    """One read-only git command in `root` (no index refresh written: GIT_OPTIONAL_LOCKS=0)."""
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    done = subprocess.run(["git", *args], cwd=root, env=env, capture_output=True, text=True, timeout=30, check=True)
    return done.stdout


def committed(path: str | Path, root: Path = ROOT) -> bool:
    """Whether the file is in this project and equals its version in the current commit (Codex BAF4)."""
    try:
        name = Path(path).resolve().relative_to(root.resolve()).as_posix()
        return _git(root, "show", f"HEAD:{name}") == Path(path).read_text()
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def code_version(root: Path = ROOT) -> dict:
    """The commit the code runs from and whether the checkout has uncommitted or untracked files; "unknown" outside
    a checkout of this project (an installed copy, or git missing)."""
    try:
        top = Path(_git(root, "rev-parse", "--show-toplevel").strip()).resolve()
        if top != root.resolve():
            raise ValueError(f"{root} is inside the checkout {top}, not its root")
        commit = _git(root, "rev-parse", "HEAD").strip()
        status = _git(root, "status", "--porcelain=v1", "--untracked-files=all")
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"state": "unknown", "commit": None, "dirty_paths": []}
    paths = sorted(line[3:] for line in status.splitlines() if line.strip())
    return {"state": "dirty" if paths else "clean", "commit": commit, "dirty_paths": paths}


def publication(code: dict) -> str:
    """Verified only from a clean checkout (Codex X3)."""
    return VERIFIED if code["state"] == "clean" else UNVERIFIED


def package_versions() -> dict[str, str]:
    return {"python": platform.python_version(), **{name: metadata.version(name) for name in PACKAGES}}


def history_sources(con: duckdb.DuckDBPyConnection, history: History) -> list[dict]:
    """Each history value with what it came from: the fact (and its raw snapshot), the override or the derivation,
    and the filing, on the model's own basis (`as_of:D`)."""
    std = st.standardize(con, history.cik, st.Basis("as_of", history.as_of))
    rows = std[[(line, int(year)) in history.values for line, year in zip(std.line_item, std.fiscal_year, strict=True)]]
    if len(rows) != len(history.values):
        raise ValueError(f"{len(rows)} standardized rows trace the {len(history.values)} history values")
    ids = sorted({f for f in rows.fact_id if isinstance(f, str)})
    snap = dict(
        con.execute("SELECT fact_id, snapshot_id FROM fact WHERE fact_id IN (SELECT UNNEST(?))", [ids]).fetchall()
    )
    if set(snap) != set(ids):
        raise ValueError(f"{len(set(ids) - set(snap))} facts behind the history are missing from the store")
    out = []
    for r in rows.sort_values(["statement", "fiscal_year", "line_item"]).itertuples():
        fact = r.fact_id if isinstance(r.fact_id, str) else None
        out.append({"statement": r.statement, "fiscal_year": int(r.fiscal_year), "line": r.line_item,
                    "value": history.values[(r.line_item, int(r.fiscal_year))], "source": r.source,
                    "accession": r.accession if isinstance(r.accession, str) else None, "fact_id": fact,
                    "override_id": r.override_id if isinstance(r.override_id, str) else None,
                    "snapshot_id": snap.get(fact)})  # fmt: skip
    return out


def snapshots(con: duckdb.DuckDBPyConnection, sources: list[dict]) -> list[dict]:
    """The raw snapshots behind the history's facts (the id is the SHA-256 of the raw bytes)."""
    ids = sorted({s["snapshot_id"] for s in sources if s["snapshot_id"]})
    rows = con.execute("SELECT snapshot_id, source, path, bytes FROM source_snapshot WHERE snapshot_id IN "
                       "(SELECT UNNEST(?)) ORDER BY snapshot_id", [ids]).fetchall()  # fmt: skip
    if len(rows) != len(ids):
        raise ValueError(f"{len(ids) - len(rows)} snapshots behind the history are missing from source_snapshot")
    return [{"snapshot_id": i, "source": s, "path": p, "bytes": b} for i, s, p, b in rows]


def overrides(con: duckdb.DuckDBPyConnection, sources: list[dict]) -> list[dict]:
    """The cited overrides the history uses, as the store holds them."""
    ids = sorted({s["override_id"] for s in sources if s["override_id"]})
    query = ("SELECT override_id, kind, line_item, fiscal_year, accession, value, citation, approved_by "
             "FROM override WHERE override_id IN (SELECT UNNEST(?)) ORDER BY override_id")  # fmt: skip
    rows = con.execute(query, [ids]).fetchall()
    keys = ("override_id", "kind", "line", "fiscal_year", "accession", "value", "citation", "approved_by")
    return [{k: (float(v) if k == "value" else v) for k, v in zip(keys, row, strict=True)} for row in rows]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _local(entry: dict) -> dict:
    """An entry without its machine-local fields (paths), for the hash (Codex X4)."""
    return {k: v for k, v in entry.items() if k not in ("path", "dirty_paths")}


def inputs_manifest(*, code: dict, history: History, aset: AssumptionSet, result: ModelResult, sources: list[dict],
                    snaps: list[dict], used_overrides: list[dict], tables: dict[str, Path], interest_basis: str,
                    fingerprints: dict[str, str]) -> dict:  # fmt: skip
    """Every effective input of a run, as recorded (paths included); `manifest_hash` drops the local fields."""
    return {
        "code": code,
        "packages": package_versions(),
        "engine_input_hash": result.input_hash,
        "cik": history.cik, "as_of": history.as_of.isoformat(), "basis": history.basis,
        "assumption_set_id": aset.set_id, "interest_basis": interest_basis,
        "fingerprints": fingerprints,
        "config": {p.name: _sha256(p) for p in CONFIG},
        "tables": {k: {"path": str(v), "sha256": _sha256(v) if v.exists() else None}
                   for k, v in sorted(tables.items())},
        "history": sources,
        "snapshots": snaps,
        "overrides": used_overrides,
    }  # fmt: skip


def manifest_hash(manifest: dict) -> str:
    """SHA-256 of the canonical JSON of the inputs, without paths (Codex X4); timestamps are never in it."""
    clean = {k: v for k, v in manifest.items() if k != "db"}  # the store's path is local; its facts are pinned
    clean |= {
        "code": _local(manifest["code"]),
        "snapshots": [_local(s) for s in manifest["snapshots"]],
        "tables": {k: _local(v) for k, v in manifest["tables"].items()},
    }
    text = json.dumps(clean, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode()).hexdigest()


def _number(x: object) -> str:
    """Full precision: repr of the float reads back to the same double; NaN as an empty field."""
    x = float(x)
    return "" if math.isnan(x) else repr(x)


def forecast_rows(result: ModelResult) -> list[tuple[str, str, int, str]]:
    """The engine's values: the three statements and the valve by line and year, and the debt table by instrument
    and field, every year the engine publishes."""
    out = []
    for group, frame in (("IS", result.income_statement), ("BS", result.balance_sheet), ("CF", result.cash_flow),
                         ("VALVE", result.valve)):  # fmt: skip
        for line in frame.index:
            for year in frame.columns:
                out.append((group, str(line), int(year), _number(frame.at[line, year])))
    for r in result.debt.itertuples():
        for field in DEBT_FIELDS:
            out.append(("DEBT", f"{r.instrument_id}.{field}", int(r.fiscal_year), _number(getattr(r, field))))
    return out


def assumption_rows(aset: AssumptionSet) -> list[tuple]:
    return [(a.key, i, _number(v), KEYS[a.key].unit, a.basis, a.source_ref)
            for a in aset.assumptions for i, v in enumerate(a.values)]  # fmt: skip


def write_csv(path: Path, fields: tuple[str, ...], rows: list[tuple]) -> None:
    with open(path, "w", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows(rows)


INDEX_SCHEMA = """
CREATE TABLE model_run (run_id VARCHAR PRIMARY KEY, folder VARCHAR, cik INTEGER, as_of DATE, scenario VARCHAR,
  assumption_set_id VARCHAR, engine_version VARCHAR, input_hash VARCHAR, input_manifest_sha256 VARCHAR,
  code_commit VARCHAR, code_state VARCHAR, publication VARCHAR, validation VARCHAR, workbook_sha256 VARCHAR,
  created_at VARCHAR, reconciliation VARCHAR, reconciliation_compared INTEGER, reconciliation_eligible INTEGER,
  reconciliation_largest_residual DOUBLE);
CREATE TABLE assumption_set (assumption_set_id VARCHAR PRIMARY KEY, cik INTEGER, scenario VARCHAR, as_of DATE,
  status VARCHAR, label VARCHAR);
CREATE TABLE assumption (assumption_set_id VARCHAR, key VARCHAR, period_index INTEGER, value DOUBLE, unit VARCHAR,
  basis VARCHAR, source_ref VARCHAR, PRIMARY KEY (assumption_set_id, key, period_index));
CREATE TABLE forecast_line (run_id VARCHAR, "group" VARCHAR, line VARCHAR, fiscal_year INTEGER, value DOUBLE,
  PRIMARY KEY (run_id, "group", line, fiscal_year));
"""


def run_folders(outputs: Path) -> list[Path]:
    return sorted(p.parent for p in outputs.glob("*/runs/*/model.run.json"))


def _check_folder(folder: Path, record: dict) -> list[str]:
    """Files whose SHA-256 differs from the record's (a published run is never edited)."""
    named = {record["workbook"]["file"]: record["workbook"]["sha256"],
             record["manifest"]["file"]: record["manifest"]["sha256"],
             **{s["file"]: s["sha256"] for s in record["sidecars"].values()},
             **{s["file"]: s["sha256"] for k, s in record.get("reconciliation", {}).items()
                if k in ("recalculated", "report")}}  # fmt: skip
    return [
        f"{folder / f}: missing" if not (folder / f).exists() else f"{folder / f}: SHA-256 differs"
        for f, h in sorted(named.items())
        if not (folder / f).exists() or _sha256(folder / f) != h
    ]


def index(outputs: Path, target: Path) -> dict[str, int | list[str]]:
    """Rebuild the run index at `target` from every run folder under `outputs`: refused, with nothing written, if
    `target` is the M1 store or any run's files differ from its record; runs recorded before format 2 are skipped."""
    if target.exists():
        con = duckdb.connect(str(target), read_only=True)
        try:
            tables = {t for (t,) in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
        finally:
            con.close()
        if tables - {"model_run", "assumption_set", "assumption", "forecast_line"}:
            raise ValueError(f"{target} holds other tables ({', '.join(sorted(tables)[:3])}, ...): not a run index")
    records, skipped, problems = [], [], []
    for folder in run_folders(outputs):
        record = json.loads((folder / "model.run.json").read_text())
        if record.get("record_version", 1) < INDEXED:
            skipped.append(str(folder))
            continue
        problems += _check_folder(folder, record)
        records.append((folder, record))
    if problems:
        raise ValueError("run folders differ from their records: " + "; ".join(problems))
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    os.close(fd)
    os.unlink(temporary)  # DuckDB creates the file itself
    try:
        con = duckdb.connect(temporary)
        con.execute(INDEX_SCHEMA)
        sets, lines = {}, 0
        for folder, r in records:
            rec = r.get("reconciliation", {"status": "not run"})  # format 2 predates it
            con.execute("INSERT INTO model_run VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        [r["run_id"], str(folder), r["cik"], r["as_of"], r["scenario"], r["assumption_set_id"],
                         r["engine_version"], r["input_hash"], r["input_manifest_sha256"],
                         r["inputs"]["code"]["commit"], r["inputs"]["code"]["state"], r["publication"],
                         r["validation"]["status"], r["workbook"]["sha256"], r["created_at"], rec["status"],
                         rec.get("compared"), rec.get("eligible"), rec.get("largest_residual")])  # fmt: skip
            if r["assumption_set_id"] not in sets:
                sets[r["assumption_set_id"]] = folder
                con.execute(
                    "INSERT INTO assumption_set VALUES (?, ?, ?, ?, ?, ?)",
                    [r["assumption_set_id"], r["cik"], r["scenario"], r["as_of"], r["status"], r["label"]],
                )
                a = pd.read_csv(folder / ASSUMPTIONS, keep_default_na=False, dtype=str)
                a.insert(0, "assumption_set_id", r["assumption_set_id"])
                a["value"] = pd.to_numeric(a["value"])
                con.execute("INSERT INTO assumption SELECT * FROM a")
            f = pd.read_csv(folder / FORECAST, keep_default_na=False, dtype={"value": str})
            f["value"] = [float(v) if v else None for v in f["value"]]
            f.insert(0, "run_id", r["run_id"])
            con.execute('INSERT INTO forecast_line SELECT run_id, "group", line, fiscal_year, value FROM f')
            lines += len(f)
        con.close()
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return {"runs": len(records), "assumption_sets": len(sets), "forecast_lines": lines, "skipped": skipped}
