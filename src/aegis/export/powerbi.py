"""The Power BI star schema (M4 slice 7a; Codex ZZZ; D-168). Exposures in it are SIMULATED.

One schema definition (tables, columns, keys, relationships, measures) drives the files and the data dictionary.
Facts come only from three logged results (the treasury table, the monitor watchlist and the simulated exposures),
passed in already read back against their hashes (slice 7b pins and reads them); dimension metadata comes from the
ranked list and the rules file whose hashes the watchlist entry logged. Nothing is recomputed.

* The treasury fact is keyed by issuer, figure key (tool, figure, stress, bucket, scope) and fiscal year end; each
  value keeps the exact source text beside a typed number, and an unavailable value stays null, never zero.
* dim_watch_state relates directly to fact_watch and fact_exposure; there is no fact-to-fact relationship. Every
  relationship is single-direction, many facts to one dimension row.
* Admission, monitor eligibility and the final count are separate columns of dim_issuer.
* Every exposure row says it is simulated, with its basis; every watch and exposure row carries the monitor disclaimer
  and the G4 note the logged book was written with, so the labels survive any filter.
* The schema serves both designs of the universe (D-237): v1's three pinned results, and design v2's one recount with
  the one table and the one book logged on it. The manifest names the entries and the G4 note.
* CIK is text. CSV (header first) and Parquet are written by DuckDB from the same typed table, staged in a temporary
  folder with the manifest and published together. DAX measures are text, unverified (no Power BI on macOS); the
  same measures are checked in SQL.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

DISCLAIMER = "rule-based monitor: not a rating, a recommendation or a probability of default"
SIMULATED = "SIMULATED exposures: not real positions, not a loss estimate"
WATCH_STATES = (("on", 0, "on the watchlist: S2 or S4 fired, or two risk dimensions fired"),
                ("indeterminate", 1, "not on the watchlist, but unavailable signals could put it there"),
                ("off", 2, "not on the watchlist, and every signal that could put it there is cleared"),
                ("not assessed", 3, "under two assessable dimensions or neither S2 nor S4: not eligible"))  # fmt: skip
FACILITY_TYPES = (("term_loan", "funded = principal; no undrawn amount"),
                  ("revolver", "funded = drawn; undrawn = commitment - drawn"),
                  ("bond", "funded = face held; no undrawn amount"))  # fmt: skip
TYPES = {"text": "VARCHAR", "integer": "BIGINT", "number": "DOUBLE", "date": "DATE", "boolean": "BOOLEAN"}
FIGURE_PARTS = ("tool", "figure", "stress", "bucket", "scope")


@dataclass(frozen=True)
class Column:
    name: str
    type: str  # a key of TYPES
    description: str
    nullable: bool = True


@dataclass(frozen=True)
class Table:
    name: str
    kind: str  # dimension or fact
    key: tuple[str, ...]
    columns: tuple[Column, ...]
    description: str

    @property
    def names(self) -> list[str]:
        return [c.name for c in self.columns]


@dataclass(frozen=True)
class Relationship:
    fact: str
    column: str
    dimension: str
    key: str  # one dimension row for many fact rows, filtering from the dimension to the fact only


@dataclass(frozen=True)
class Measure:
    name: str
    table: str
    dax: str  # unverified: Power BI cannot run here
    sql: str  # the same measure in DuckDB SQL over the written tables, checked by the tests and the export
    description: str


def _c(name, type_, description, nullable=True):
    return Column(name, type_, description, nullable)


SCHEMA = (
    Table("dim_issuer", "dimension", ("issuer_key",), (
        _c("issuer_key", "text", "CIK as text", False),
        _c("name", "text", "issuer name as ranked", False),
        _c("position", "integer", "frozen rank position (null for the reference)"),
        _c("tier", "text", "release tier"),
        _c("sic_group", "text", "SIC division group used by the one-third cap"),
        _c("admitted", "boolean", "admitted or cleared by the universe gate", False),
        _c("monitor_eligible", "boolean", "assessed by the monitor (watch state other than not assessed)", False),
        _c("final_count", "boolean", "counted after the monitor's input QA (G4's count applied again)", False),
        _c("reference", "boolean", "Hershey, the reference: never counted, never in the book", False),
    ), "One row per issuer in the watchlist: every admitted issuer and the reference."),
    Table("dim_signal", "dimension", ("signal",), (
        _c("signal", "text", "S1 to S7", False),
        _c("dimension", "text", "risk dimension", False),
        _c("anchor", "text", "yes when it anchors eligibility (S2, S4)", False),
        _c("test", "text", "frozen test", False),
        _c("threshold", "text", "frozen threshold as written", False),
        _c("unit", "text", "threshold unit", False),
        _c("meaning", "text", "what firing means", False),
    ), "The seven frozen monitor signals (data/curated/monitor_rules.csv)."),
    Table("dim_watch_state", "dimension", ("watch_state",), (
        _c("watch_state", "text", "on, indeterminate, off or not assessed", False),
        _c("sort_order", "integer", "display order", False),
        _c("meaning", "text", "what the state means", False),
        _c("disclaimer", "text", DISCLAIMER, False),
    ), "The four mutually exclusive watch states."),
    Table("dim_facility_type", "dimension", ("facility_type",), (
        _c("facility_type", "text", "term_loan, revolver or bond", False),
        _c("funded_definition", "text", "how funded and undrawn are defined", False),
        _c("simulated", "boolean", "always true", False),
        _c("label", "text", SIMULATED, False),
    ), "The simulated facility types."),
    Table("dim_figure", "dimension", ("figure_key",), (
        _c("figure_key", "text", "tool|figure|stress|bucket|scope", False),
        *(_c(p, "text", f"the treasury table's {p}", p not in ("tool", "figure")) for p in FIGURE_PARTS),
        _c("unit", "text", "the figure's unit; never sum across units", False),
        _c("label", "text", "the treasury table's label"),
    ), "One row per treasury figure; unit and label are the same for every issuer and year."),
    Table("fact_treasury", "fact", ("issuer_key", "figure_key", "fiscal_year_end"), (
        _c("issuer_key", "text", "CIK", False),
        _c("figure_key", "text", "dim_figure key", False),
        _c("fiscal_year_end", "date", "the filing's fiscal year end", False),
        _c("accession", "text", "the 10-K read", False),
        _c("value", "number", "typed value; null when unavailable, never zero"),
        _c("value_text", "text", "the exact unrounded source value; null when unavailable"),
        _c("available", "boolean", "the figure was available", False),
        _c("proxy", "text", "proxy flag as logged"),
        _c("overlap", "text", "overlap note as logged"),
        _c("source", "text", "where the figure came from"),
        _c("why", "text", "why it is unavailable"),
    ), "The treasury table, one row per issuer, figure and fiscal year end."),
    Table("fact_signal", "fact", ("issuer_key", "signal"), (
        _c("issuer_key", "text", "CIK", False),
        _c("signal", "text", "dim_signal key", False),
        _c("state", "text", "fired, cleared or unavailable (never cleared when unavailable)", False),
        _c("accession", "text", "latest 10-K"),
        _c("prior_accession", "text", "previous 10-K"),
        _c("proxy", "text", "proxy flag"),
        _c("bound", "text", "inputs that are only a bound"),
        _c("why", "text", "why the state"),
        _c("disclaimer", "text", DISCLAIMER, False),
    ), "The monitor's signals, one row per issuer and signal."),
    Table("fact_watch", "fact", ("issuer_key",), (
        _c("issuer_key", "text", "CIK", False),
        _c("watch_state", "text", "dim_watch_state key", False),
        _c("watch_why", "text", "why the state; null when off (nothing fired or could fire)"),
        _c("fired_dimensions", "integer", "distinct risk dimensions with a fired signal", False),
        _c("disclaimer", "text", DISCLAIMER, False),
        _c("g4_note", "text", "where G4 stood for this universe's design", False),
    ), "One watch state per issuer."),
    Table("fact_exposure", "fact", ("facility_id",), (
        _c("facility_id", "text", "CIK-facility", False),
        _c("issuer_key", "text", "CIK", False),
        _c("facility_type", "text", "dim_facility_type key", False),
        _c("watch_state", "text", "dim_watch_state key: the issuer's state", False),
        _c("commitment", "integer", "USD; the revolver's commitment, else the funded amount", False),
        _c("funded", "integer", "USD", False),
        _c("undrawn", "integer", "USD", False),
        _c("maturity_bucket", "text", "simulated maturity bucket", False),
        _c("currency", "text", "USD", False),
        _c("simulated", "boolean", "always true", False),
        _c("basis", "text", "seed and method", False),
        _c("g4_note", "text", "where G4 stood for this universe's design", False),
        _c("disclaimer", "text", DISCLAIMER, False),
    ), "The SIMULATED book, one row per facility."),
)  # fmt: skip
TABLES = {t.name: t for t in SCHEMA}
RELATIONSHIPS = (
    Relationship("fact_treasury", "issuer_key", "dim_issuer", "issuer_key"),
    Relationship("fact_treasury", "figure_key", "dim_figure", "figure_key"),
    Relationship("fact_signal", "issuer_key", "dim_issuer", "issuer_key"),
    Relationship("fact_signal", "signal", "dim_signal", "signal"),
    Relationship("fact_watch", "issuer_key", "dim_issuer", "issuer_key"),
    Relationship("fact_watch", "watch_state", "dim_watch_state", "watch_state"),
    Relationship("fact_exposure", "issuer_key", "dim_issuer", "issuer_key"),
    Relationship("fact_exposure", "facility_type", "dim_facility_type", "facility_type"),
    Relationship("fact_exposure", "watch_state", "dim_watch_state", "watch_state"),
)
MEASURES = (
    Measure("Simulated funded exposure (USD)", "fact_exposure", "SUM(fact_exposure[funded])",
            "select sum(funded) from fact_exposure", "SIMULATED: term principal + revolver drawn + bond face held"),
    Measure("Simulated undrawn commitment (USD)", "fact_exposure", "SUM(fact_exposure[undrawn])",
            "select sum(undrawn) from fact_exposure", "SIMULATED: revolver commitment not drawn"),
    Measure("Simulated commitment (USD)", "fact_exposure", "SUM(fact_exposure[commitment])",
            "select sum(commitment) from fact_exposure", "SIMULATED: funded + undrawn"),
    Measure("Issuers on the watchlist", "fact_watch",
            'CALCULATE(DISTINCTCOUNT(fact_watch[issuer_key]), fact_watch[watch_state] = "on", '
            "RELATED(dim_issuer[reference]) = FALSE())",
            "select count(distinct w.issuer_key) from fact_watch w join dim_issuer i using (issuer_key) "
            "where w.watch_state = 'on' and not i.reference", "rule-based monitor, not a rating or PD"),
    Measure("Monitor-eligible issuers", "dim_issuer",
            "CALCULATE(COUNTROWS(dim_issuer), dim_issuer[monitor_eligible] = TRUE(), dim_issuer[reference] = FALSE())",
            "select count(*) from dim_issuer where monitor_eligible and not reference",
            "admitted issuers the monitor could assess; G4 needs 20"),
    Measure("Unavailable treasury values", "fact_treasury",
            "CALCULATE(COUNTROWS(fact_treasury), fact_treasury[available] = FALSE())",
            "select count(*) from fact_treasury where not available", "unavailable stays null, never zero"),
)  # fmt: skip


def figure_key(row: dict) -> str:
    return "|".join(row[p] for p in FIGURE_PARTS)


def _cik(v) -> str:
    """CIK as text, without leading zeros: the logs hold it as text or as a number (ZZZ3)."""
    text = str(v).strip()
    if not text.isdigit():
        raise ValueError(f"not a CIK: {v!r}")
    return str(int(text))


def _yes(v: str) -> bool:
    if v not in ("yes", "no"):
        raise ValueError(f"expected yes or no, got {v!r}")
    return v == "yes"


def build(treasury: dict, watch: dict, exposures: dict, ranked: list[dict], rules: list[dict]) -> dict[str, list]:
    """The nine tables from the three logged results and the two metadata files (rows as dicts, typed values)."""
    w_rows, t_rows, x_rows = watch["rows"], treasury["rows"], exposures["rows"]
    by_issuer: dict[str, list[dict]] = {}
    for r in w_rows:
        by_issuer.setdefault(_cik(r["cik"]), []).append(r)
    rank = {_cik(r["cik"]): r for r in ranked}
    counted = {_cik(c) for c in watch["count"].get("counted", [])}
    notes = {r["g4_note"] for r in x_rows}
    if len(notes) != 1:
        raise ValueError(f"the simulated book carries {len(notes)} different G4 notes")
    (note,) = notes
    dim_issuer, fact_watch = [], []
    for cik, rows in sorted(by_issuer.items()):
        first = rows[0]
        for f in ("name", "position", "tier", "counted", "reference", "watch", "watch_why"):
            if len({r[f] for r in rows}) != 1:
                raise ValueError(f"issuer {cik}: its signal rows disagree on {f}")
        reference = _yes(first["reference"])
        if not reference and cik not in rank:
            raise ValueError(f"issuer {cik} is not in the ranked list")
        dim_issuer.append({"issuer_key": cik, "name": first["name"],
                           "position": None if reference else int(first["position"]),
                           "tier": None if reference else first["tier"],
                           "sic_group": rank[cik]["sic_group"] if cik in rank else None, "admitted": not reference,
                           "monitor_eligible": first["watch"] != "not assessed", "final_count": cik in counted,
                           "reference": reference})  # fmt: skip
        fired = {r["dimension"] for r in rows if r["state"] == "fired"}
        fact_watch.append({"issuer_key": cik, "watch_state": first["watch"], "watch_why": first["watch_why"],
                           "fired_dimensions": len(fired), "disclaimer": DISCLAIMER, "g4_note": note})  # fmt: skip
    fact_signal = [{"issuer_key": _cik(r["cik"]), "signal": r["signal"], "state": r["state"],
                    "accession": r["accession"],
                    "prior_accession": r["prior_accession"], "proxy": r["proxy"], "bound": r["bound"],
                    "why": r["why"], "disclaimer": DISCLAIMER} for r in w_rows]  # fmt: skip
    dim_signal = [{k: r[k] for k in TABLES["dim_signal"].names} for r in rules]
    figures: dict[str, dict] = {}
    fact_treasury = []
    for r in t_rows:
        key = figure_key(r)
        meta = {"figure_key": key, **{p: r[p] or None for p in FIGURE_PARTS}, "unit": r["unit"],
                "label": r["label"] or None}  # fmt: skip
        if figures.setdefault(key, meta) != meta:
            raise ValueError(f"figure {key}: unit or label differ between rows")
        available = _yes(r["available"])
        exact = r["value_unrounded"] or None
        if available != (exact is not None):
            raise ValueError(f"issuer {r['cik']} figure {key} {r['fiscal_year_end']}: availability and value disagree")
        fact_treasury.append({"issuer_key": _cik(r["cik"]), "figure_key": key,
                              "fiscal_year_end": date.fromisoformat(r["fiscal_year_end"]),
                              "accession": r["accession"], "value": float(Decimal(exact)) if exact else None,
                              "value_text": exact, "available": available, "proxy": r["proxy"] or None,
                              "overlap": r["overlap"] or None, "source": r["source"] or None,
                              "why": r["why"] or None})  # fmt: skip
    states = {w["issuer_key"]: w["watch_state"] for w in fact_watch}
    fact_exposure = []
    for r in x_rows:
        if r["simulated"] != "true":
            raise ValueError(f"exposure {r['facility_id']} is not flagged simulated")
        if r["watch"] != states.get(_cik(r["cik"])):
            raise ValueError(f"exposure {r['facility_id']}: watch state {r['watch']!r} differs from the watchlist")
        fact_exposure.append({"facility_id": r["facility_id"], "issuer_key": _cik(r["cik"]),
                              "facility_type": r["facility"], "watch_state": r["watch"],
                              "commitment": int(Decimal(r["commitment"])), "funded": int(Decimal(r["funded"])),
                              "undrawn": int(Decimal(r["undrawn"])), "maturity_bucket": r["maturity_bucket"],
                              "currency": r["currency"], "simulated": True, "basis": r["basis"],
                              "g4_note": r["g4_note"], "disclaimer": DISCLAIMER})  # fmt: skip
    tables = {
        "dim_issuer": dim_issuer, "dim_signal": dim_signal,
        "dim_watch_state": [{"watch_state": s, "sort_order": o, "meaning": m, "disclaimer": DISCLAIMER}
                            for s, o, m in WATCH_STATES],
        "dim_facility_type": [{"facility_type": f, "funded_definition": d, "simulated": True, "label": SIMULATED}
                              for f, d in FACILITY_TYPES],
        "dim_figure": sorted(figures.values(), key=lambda r: r["figure_key"]),
        "fact_treasury": fact_treasury, "fact_signal": fact_signal, "fact_watch": fact_watch,
        "fact_exposure": fact_exposure,
    }  # fmt: skip
    # empty text is null in both formats (a CSV cannot tell an empty string from a missing value)
    return {name: [{k: None if v == "" else v for k, v in r.items()} for r in rows] for name, rows in tables.items()}


def problems(tables: dict[str, list]) -> list[str]:
    """Keys unique and non-null, required columns filled, every foreign key found (many to one), the columns as
    defined, one watch state per issuer across watch and exposure facts, the book within its own arithmetic."""
    out = []
    if set(tables) != set(TABLES):
        return [f"tables {sorted(tables)} are not {sorted(TABLES)}"]
    for t in SCHEMA:
        rows = tables[t.name]
        for r in rows:
            if list(r) != t.names:
                out.append(f"{t.name}: columns {list(r)} are not {t.names}")
                break
        keys = [tuple(r.get(k) for k in t.key) for r in rows]
        if any(None in k for k in keys):
            out.append(f"{t.name}: a key is null")
        dup = [k for k, n in Counter(keys).items() if n > 1]
        if dup:
            out.append(f"{t.name}: {len(dup)} duplicate keys, first {dup[0]}")
        for c in t.columns:
            if not c.nullable and any(r.get(c.name) is None for r in rows):
                out.append(f"{t.name}.{c.name}: null in a required column")
    for rel in RELATIONSHIPS:
        known = {r[rel.key] for r in tables[rel.dimension]}
        missing = {r[rel.column] for r in tables[rel.fact]} - known
        if missing:
            out.append(
                f"{rel.fact}.{rel.column}: {len(missing)} values not in {rel.dimension}, first {sorted(missing)[0]}"
            )
    states = {r["issuer_key"]: r["watch_state"] for r in tables["fact_watch"]}
    for r in tables["fact_exposure"]:
        if states.get(r["issuer_key"]) != r["watch_state"]:
            out.append(f"fact_exposure {r['facility_id']}: watch state differs from fact_watch")
        if r["funded"] + r["undrawn"] != r["commitment"] or r["simulated"] is not True:
            out.append(f"fact_exposure {r['facility_id']}: funded + undrawn != commitment or not simulated")
    reference = {r["issuer_key"] for r in tables["dim_issuer"] if r["reference"]}
    if reference & {r["issuer_key"] for r in tables["fact_exposure"]}:
        out.append("fact_exposure: the reference issuer has a book")
    admitted = {r["issuer_key"] for r in tables["dim_issuer"] if r["admitted"]}
    for fact in ("fact_treasury", "fact_exposure"):
        if missing := admitted - {r["issuer_key"] for r in tables[fact]}:
            out.append(f"{fact}: {len(missing)} admitted issuers have no row, first {min(missing)}")
    if len(notes := {r["g4_note"] for name in ("fact_watch", "fact_exposure") for r in tables[name]}) != 1:
        out.append(f"the watch and exposure rows carry {len(notes)} different G4 notes")
    for m in MEASURES:
        if "fact_treasury[value]" in m.dax:
            out.append(f"measure {m.name}: sums treasury values across units")
    return out


def _connect(tables: dict[str, list]):
    import duckdb

    con = duckdb.connect()
    for t in SCHEMA:
        cols = ", ".join(f'"{c.name}" {TYPES[c.type]}' for c in t.columns)
        con.execute(f"create table {t.name} ({cols})")
        if tables[t.name]:
            marks = ", ".join("?" for _ in t.columns)
            con.executemany(f"insert into {t.name} values ({marks})", [[r[c] for c in t.names] for r in tables[t.name]])
    return con


def measure_values(tables: dict[str, list]) -> dict[str, object]:
    """Each measure computed in DuckDB SQL over the tables (the DAX stays unverified)."""
    con = _connect(tables)
    try:
        return {m.name: con.execute(m.sql).fetchone()[0] for m in MEASURES}
    finally:
        con.close()


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _bytes(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in folder.iterdir()}


def write(tables: dict[str, list], folder: Path, sources: dict, design: str = "v1",
          logged: str | None = None) -> dict:  # fmt: skip
    """CSV and Parquet for every table plus manifest.json, staged in a temporary folder beside the target and published
    together by a rename; refused when the tables have problems or the folder exists. Design v2's folder, left by a run
    that stopped before its log line, is kept when every byte is the same (Codex BAN3), and an export made again must
    have the manifest that was `logged` (its SHA-256; Codex BAO3). Returns the manifest."""
    found = problems(tables)
    if found:
        raise ValueError("the star schema has problems: " + "; ".join(found[:5]))
    if folder.exists() and design == "v1":
        raise ValueError(f"{folder} exists; the export never overwrites")
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{folder.name}.", dir=folder.parent) as own:  # no other run's (BAO1)
        stage = Path(own) / folder.name
        stage.mkdir()
        manifest = _stage(tables, stage, sources, design)
        if logged and _sha(stage / "manifest.json") != logged:
            raise ValueError("this export is not the logged one (its manifest differs), so it is not written")
        if not folder.exists():
            os.replace(stage, folder)
        elif _bytes(stage) != _bytes(folder):
            raise ValueError(f"{folder} exists with other content; the export never overwrites")
    return manifest


def _stage(tables: dict[str, list], stage: Path, sources: dict, design: str) -> dict:
    """The files of one export and its manifest, in an empty folder."""
    con = _connect(tables)
    try:
        files = {}
        for t in SCHEMA:
            for ext, fmt in (
                ("csv", "(HEADER, DELIMITER ',', DATEFORMAT '%Y-%m-%d')"),
                ("parquet", "(FORMAT PARQUET)"),
            ):
                path = stage / f"{t.name}.{ext}"
                con.execute(f"copy (select * from {t.name} order by {', '.join(t.key)}) to '{path}' {fmt}")
                files[path.name] = {"sha256": _sha(path), "rows": len(tables[t.name])}
        values = {m.name: con.execute(m.sql).fetchone()[0] for m in MEASURES}
    finally:
        con.close()
    manifest = {"schema": "aegis M4 star schema (D-168)", "simulated_exposures": True,
                "g4_note": tables["fact_watch"][0]["g4_note"], **({"design": design} if design != "v1" else {}),
                "disclaimer": DISCLAIMER, "dax_verified": False, "sources": sources, "files": files,
                "tables": {t.name: {"kind": t.kind, "key": list(t.key),
                                    "columns": {c.name: TYPES[c.type] for c in t.columns}} for t in SCHEMA},
                "relationships": [r.__dict__ for r in RELATIONSHIPS],
                "measures": {m.name: str(v) for m, v in zip(MEASURES, values.values(), strict=True)}}  # fmt: skip
    (stage / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True, default=str) + "\n")
    return manifest


def dictionary() -> str:
    """The data dictionary, generated from the schema (docs/POWERBI.md in slice 7b)."""
    lines = ["# Power BI star schema: data dictionary", "",
             f"Generated from `aegis.export.powerbi` (D-168). {SIMULATED}.",
             f"The monitor is a {DISCLAIMER}.",
             "Two exports follow it: design v1 in `outputs/powerbi` and design v2 in `outputs/powerbi_v2` (D-237).",
             "Each one's `manifest.json` names the run log entries it was built from and where G4 stood for its",
             "design; that G4 note is on every watch and exposure row.",
             "DAX measures are unverified: Power BI cannot run on macOS; each is checked in DuckDB SQL.",
             ""]  # fmt: skip
    for t in SCHEMA:
        lines += [f"## {t.name} ({t.kind})", "", t.description, "", f"Key: {', '.join(t.key)}", "",
                  "| Column | Type | Required | Description |", "|---|---|---|---|"]  # fmt: skip
        for c in t.columns:  # a bar inside a cell would end the cell on GitHub (D-252)
            said = c.description.replace("|", "\\|")
            lines.append(f"| {c.name} | {TYPES[c.type]} | {'no' if c.nullable else 'yes'} | {said} |")
        lines.append("")
    lines += ["## Relationships", "", "Every relationship is many-to-one, filtering from dimension to fact.", "",
              "| Fact column | Dimension key |", "|---|---|"]  # fmt: skip
    lines += [f"| {r.fact}.{r.column} | {r.dimension}.{r.key} |" for r in RELATIONSHIPS]
    lines += ["", "## Measures (DAX unverified)", "", "| Measure | DAX | Meaning |", "|---|---|---|"]
    lines += [f"| {m.name} | `{m.dax}` | {m.description} |" for m in MEASURES]
    return "\n".join(lines) + "\n"


# --- the pinned sources (slice 7b; D-170) -------------------------------------------------------------------------

RANKED = Path("data/curated/universe_ranked.csv")
RANKED_OF = {"v1": RANKED, "v2": Path("data/curated/universe_ranked_v2.csv")}
FOLDERS = {"v1": Path("outputs/powerbi"), "v2": Path("outputs/powerbi_v2")}
RULES = Path("data/curated/monitor_rules.csv")
DICTIONARY = Path("docs/POWERBI.md")


def pinned_sources():
    """The three logged results the export reads: the treasury table and watchlist logged with the map revision
    (D-162, D-163) and the simulated exposures (D-167)."""
    from aegis.portfolio.book import APPROVED_WATCHLIST, Pin

    return {
        "treasury": Pin("367792fa40438af578d32bcdaa3ac008304ab887b0129f46ffc3b1c93bf11cd9",
                        "2e9645ae2535aead1dc52d51212f23d4618b34248903c4ccbe768bc2a591e69b", "2026-11-28",
                        "treasury table"),
        "watchlist": APPROVED_WATCHLIST,
        "exposures": Pin("af6e1196fb3056bafc1f8837dc6cd933219f7ceb92a849a951afe1fd65c670be",
                         "08804a389e33c82f2591c33d1441a19c3d11cb9e4dfa1ce41e958592e9340a5d", "2026-11-28",
                         "portfolio exposures"),
    }  # fmt: skip


def rebuilt_sources(log: Path) -> dict:
    """Design v2's three results (D-237, Codex BAN3): the pinned recount, and the one treasury table and the one book
    logged on it; ValueError until both are logged."""
    from aegis.portfolio.book import RECOUNT_V2, Pin
    from aegis.universe import rebuild

    done = rebuild.logged(log)
    if missing := [name for name in (rebuild.TABLE, rebuild.BOOK) if name not in done]:
        raise ValueError(f"design v2's {' and '.join(missing)} must be logged first")
    table, book = (Pin(e["entry_id"], e["result_sha256"], e["as_of"], e["command"])
                   for e in (done[rebuild.TABLE], done[rebuild.BOOK]))  # fmt: skip
    return {"treasury": table, "watchlist": RECOUNT_V2, "exposures": book}


def read_sources(log: Path, ranked: Path = RANKED, rules: Path = RULES, pins: dict | None = None):
    """The three pinned results, each read back against its hash, cross-checked (ZZZ1): one as-of date; the
    exposures built from this watchlist entry and result; the ranked list and rules files equal to the hashes the
    watchlist and treasury entries logged. Returns (treasury, watchlist, exposures, ranked rows, rule rows, sources)."""
    import csv

    from aegis import runlog
    from aegis.portfolio.book import Pin

    pins = pins or pinned_sources()
    entries = {}
    for name, pin in pins.items():
        e = runlog.evidence_of(pin.entry_id, log)
        got = Pin(e["entry_id"], e["result_sha256"], str(e["as_of"]), e["command"])
        if got != pin:
            raise ValueError(f"the {name} entry {pin.entry_id[:12]} is not the approved one")
        entries[name] = e
    t, w, x = entries["treasury"], entries["watchlist"], entries["exposures"]
    if len({e["as_of"] for e in entries.values()}) != 1:
        raise ValueError("the pinned entries have different as-of dates")
    if (x["result"]["watchlist_entry"], x["result"]["watchlist_result_sha256"]) != (w["entry_id"], w["result_sha256"]):
        raise ValueError("the exposures were not built from the pinned watchlist entry")
    for label, path, logged in (("ranked list", ranked, [w["inputs"]["ranked"], t["inputs"]["ranked"]]),
                                ("rules file", rules, [w["inputs"]["monitor rules"]])):  # fmt: skip
        digest = _sha(path)
        if any(i["sha256"] != digest for i in logged):
            raise ValueError(f"the {label} {path} (sha256 {digest[:12]}) is not the file the pinned entries read")
    with open(ranked, newline="") as fh:
        ranked_rows = list(csv.DictReader(fh))
    with open(rules, newline="") as fh:
        rule_rows = list(csv.DictReader(fh))
    sources = {name: {"entry_id": e["entry_id"], "result_sha256": e["result_sha256"], "command": e["command"],
                      "as_of": e["as_of"], "commit": (e.get("code") or {}).get("commit")}
               for name, e in entries.items()}  # fmt: skip
    sources |= {
        "ranked": {"path": str(ranked), "sha256": _sha(ranked)},
        "rules": {"path": str(rules), "sha256": _sha(rules)},
    }
    return t["result"], w["result"], x["result"], ranked_rows, rule_rows, sources
