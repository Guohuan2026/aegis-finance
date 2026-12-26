"""Read-only views for the M4 app page (slice 8a; Codex AAB; D-171, D-172). Exposures in them are SIMULATED.

The page reads only the logged Power BI export (D-170), from its public copy in `data/public/`: the same files byte for
byte and the export's own line of the run log, both in git, so the tabs work in every copy of the project (D-241;
`scripts/make_public_case.py` makes the copy). Before any view is built, the run-log entry is checked
against its pin, the manifest against the logged hash and every file against the manifest, and the folder must hold
exactly the nine tables in both formats (a file that the Mac hides there is no table, and is not read); any mismatch
raises ExportError, and the page shows that error and no data
(AAB2). The views are plain tables, tested without Streamlit (AAB3); the Streamlit page (slice 8b) only renders them.
Every view carries the SIMULATED label, the export's own G4 note and the monitor label.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from aegis.export import powerbi as pb
from aegis.portfolio.book import COUNTS, SUMMED, Pin

# The logged export of each design: v1's from clean e3836c2 (D-170), v2's from clean fca9836 (D-238). The page shows
# v2's; v1's pin and files stay, so its views can be built again (Codex BAO4).
EXPORTS = {
    "v1": Pin("2db79932132938ca0bf630d978f7eadf3c472dde4dfcd3a8318d5267bd99b39b",
              "956fcfdcdefef53d8c239bae9ee01973b7a351c8e87c80cea62573b522851481", "2026-11-28", "export powerbi"),
    "v2": Pin("bf47b543c90ae8f4b5dd1ac5982cf14b4f820a2e45ed51daf9e26bb26f1fffdd",
              "b3f52e678891a94ce5202256f076418c9bfd1fcc374f5be5e79b0766ecdfb16e", "2026-11-28", "export powerbi"),
}  # fmt: skip
EXPORT = EXPORTS["v2"]
FOLDER, LOG = Path("data/public/powerbi_v2"), Path("data/public/powerbi_v2_log.jsonl")
MEASURES = ("Simulated funded exposure (USD)", "Simulated undrawn commitment (USD)", "Simulated commitment (USD)")


class ExportError(ValueError):
    """The export does not match its logged entry: the page shows this message and no data."""


@dataclass(frozen=True)
class Export:
    entry_id: str
    manifest: dict
    tables: dict[str, list[dict]]


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(folder: Path = FOLDER, log: Path = LOG, pin: Pin = EXPORT) -> Export:
    """The verified export: entry, manifest and every file checked before a single row is read. Whatever is wrong with
    them raises ExportError, a file that cannot be read included."""
    import duckdb

    try:
        return _load(folder, log, pin)
    except ExportError:
        raise
    except (OSError, LookupError, TypeError, ValueError, duckdb.Error) as exc:
        raise ExportError(f"the export's files cannot be read: {exc}") from exc


def _load(folder: Path, log: Path, pin: Pin) -> Export:
    import duckdb

    from aegis import runlog

    try:
        e = runlog.evidence_of(pin.entry_id, log)
    except (OSError, ValueError) as exc:
        raise ExportError(f"the export's run-log entry {pin.entry_id[:12]} cannot be read: {exc}") from exc
    if Pin(e["entry_id"], e["result_sha256"], str(e["as_of"]), e["command"]) != pin:
        raise ExportError(f"run-log entry {pin.entry_id[:12]} is not the approved export")
    path = folder / "manifest.json"
    if not path.is_file():
        raise ExportError(f"{path} is missing")
    if _sha(path) != e["result"]["manifest_sha256"]:
        raise ExportError("manifest.json differs from the logged manifest")
    manifest = json.loads(path.read_text())
    expected = {f"{t.name}.{ext}" for t in pb.SCHEMA for ext in ("csv", "parquet")}
    if set(manifest["files"]) != expected:
        raise ExportError("the manifest does not list the nine tables in both formats")
    present = {p.name for p in folder.iterdir() if not p.name.startswith(".")} - {"manifest.json"}
    if present != expected:
        raise ExportError(f"the folder's files differ from the manifest: {sorted(present ^ expected)[:3]}")
    for name, meta in sorted(manifest["files"].items()):
        if _sha(folder / name) != meta["sha256"]:
            raise ExportError(f"{name} differs from the manifest")
    con = duckdb.connect()
    try:
        tables = {}
        for t in pb.SCHEMA:
            cur = con.execute(f"select * from read_parquet('{folder / (t.name + '.parquet')}')")
            cols = [d[0] for d in cur.description]
            if cols != t.names:
                raise ExportError(f"{t.name}: columns {cols} are not the schema's")
            tables[t.name] = [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
    finally:
        con.close()
    return Export(e["entry_id"], manifest, tables)


def banner(ex: Export) -> tuple[str, ...]:
    return pb.SIMULATED, ex.manifest["g4_note"], f"The monitor is a {pb.DISCLAIMER}."


def _order(ex: Export) -> dict[str, int]:
    return {r["watch_state"]: r["sort_order"] for r in ex.tables["dim_watch_state"]}


def watchlist(ex: Export) -> dict:
    """One row per issuer: watch state, why, breadth and coverage, ordered by state, then breadth (more fired
    dimensions first), then frozen position; the reference comes last, flagged, and is left out of the counts."""
    order = _order(ex)
    issuers = {r["issuer_key"]: r for r in ex.tables["dim_issuer"]}
    signals = Counter(r["issuer_key"] for r in ex.tables["fact_signal"])
    assessed = Counter(r["issuer_key"] for r in ex.tables["fact_signal"] if r["state"] != "unavailable")
    rows = []
    for w in ex.tables["fact_watch"]:
        k, i = w["issuer_key"], issuers[w["issuer_key"]]
        rows.append({"issuer_key": k, "name": i["name"], "position": i["position"], "watch_state": w["watch_state"],
                     "why": w["watch_why"], "fired_dimensions": w["fired_dimensions"], "signals_assessed": assessed[k],
                     "signals": signals[k], "monitor_eligible": i["monitor_eligible"], "final_count": i["final_count"],
                     "reference": i["reference"]})  # fmt: skip
    rows.sort(key=lambda r: (r["reference"], order[r["watch_state"]], -r["fired_dimensions"], r["position"] or 0))
    counts = {
        s: sum(1 for r in rows if r["watch_state"] == s and not r["reference"]) for s in sorted(order, key=order.get)
    }
    return {"banner": banner(ex), "rows": rows, "counts": counts}


def issuer(ex: Export, cik) -> dict:
    """One issuer: its watch state, its seven signals with reasons, its treasury figures with availability and its
    simulated facilities (none for the reference)."""
    key = str(int(str(cik).strip())) if str(cik).strip().isdigit() else None
    issuers = {r["issuer_key"]: r for r in ex.tables["dim_issuer"]}
    if key not in issuers:
        raise ValueError(f"issuer {cik} is not in the export")
    dims = {r["signal"]: r["dimension"] for r in ex.tables["dim_signal"]}
    figures = {r["figure_key"]: r for r in ex.tables["dim_figure"]}
    signals = [{"signal": s["signal"], "dimension": dims[s["signal"]], "state": s["state"], "why": s["why"],
                "proxy": s["proxy"], "bound": s["bound"], "accession": s["accession"]}
               for s in ex.tables["fact_signal"] if s["issuer_key"] == key]  # fmt: skip
    treasury = [{"tool": figures[t["figure_key"]]["tool"], "figure": figures[t["figure_key"]]["figure"],
                 "figure_key": t["figure_key"], "unit": figures[t["figure_key"]]["unit"],
                 "fiscal_year_end": t["fiscal_year_end"], "value_text": t["value_text"], "available": t["available"],
                 "source": t["source"], "why": t["why"]}
                for t in ex.tables["fact_treasury"] if t["issuer_key"] == key]  # fmt: skip
    exposures = [x for x in ex.tables["fact_exposure"] if x["issuer_key"] == key]
    (watch,) = [w for w in ex.tables["fact_watch"] if w["issuer_key"] == key]
    return {"banner": banner(ex), "issuer": issuers[key], "watch": watch,
            "signals": sorted(signals, key=lambda r: r["signal"]),
            "treasury": sorted(treasury, key=lambda r: (r["figure_key"], r["fiscal_year_end"])),
            "exposures": sorted(exposures, key=lambda r: r["facility_id"])}  # fmt: skip


def _totals(state: str, rows: list[dict], label: str = "watch_state") -> dict:
    return {label: state, "issuers": len({x["issuer_key"] for x in rows}), "facilities": len(rows),
            "commitment": sum(x["commitment"] for x in rows), "funded": sum(x["funded"] for x in rows),
            "undrawn": sum(x["undrawn"] for x in rows)}  # fmt: skip


def book(ex: Export) -> dict:
    """SIMULATED book totals by watch state, from the exposure fact alone (no join can repeat a facility), and split
    into the issuers counted for G4 and those only admitted (D-237); each 'all' row must equal the export's logged
    measures, and each split must add up to it."""
    x = ex.tables["fact_exposure"]
    rows = [_totals(s, [r for r in x if r["watch_state"] == s]) for s in sorted(_order(ex), key=_order(ex).get)]
    rows.append(_totals("all", x))
    final = {i["issuer_key"]: i["final_count"] for i in ex.tables["dim_issuer"]}
    by_count = [_totals(name, [r for r in x if final[r["issuer_key"]] is yes], "count")
                for name, yes in zip(COUNTS, (True, False), strict=True)]  # fmt: skip
    by_count.append(_totals("all", x, "count"))
    logged = tuple(ex.manifest["measures"][m] for m in MEASURES)
    for *parts, every in (rows, by_count):
        if tuple(str(every[k]) for k in ("funded", "undrawn", "commitment")) != logged:
            raise ExportError("the book's totals differ from the export's measures")
        if any(sum(r[k] for r in parts) != every[k] for k in SUMMED):
            raise ExportError("the book's parts do not add up to its total")
    return {"banner": banner(ex), "rows": rows, "by_count": by_count}


def quality(ex: Export) -> dict:
    """Coverage: treasury values unavailable by tool (null, never zero), admitted, eligible and finally counted
    issuers (the reference left out), the export's sources and that DAX is unverified."""
    tool = {r["figure_key"]: r["tool"] for r in ex.tables["dim_figure"]}
    values, gaps = Counter(), Counter()
    for t in ex.tables["fact_treasury"]:
        values[tool[t["figure_key"]]] += 1
        gaps[tool[t["figure_key"]]] += not t["available"]
    issuers = [i for i in ex.tables["dim_issuer"] if not i["reference"]]
    return {"banner": banner(ex),
            "rows": [{"tool": k, "values": values[k], "unavailable": gaps[k]} for k in sorted(values)],
            "values": sum(values.values()), "unavailable": sum(gaps.values()),
            "admitted": sum(i["admitted"] for i in issuers), "eligible": sum(i["monitor_eligible"] for i in issuers),
            "final_count": sum(i["final_count"] for i in issuers), "export_entry": ex.entry_id,
            "sources": {k: v["entry_id"] for k, v in ex.manifest["sources"].items() if "entry_id" in v},
            "dax_verified": ex.manifest["dax_verified"]}  # fmt: skip
