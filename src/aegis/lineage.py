"""Lineage: dependency records for standardized values, `explain()` and a reviewer sample.

Every standardized value depends on exactly one of: a reported fact, a cited override, or other
standardized values combined by a rule in `line_items.csv`. Those links are stored in
`output_dependency`; `explain()` follows them back to the filing and the raw snapshot.
References use `|` as separator because basis labels contain colons (`as_of:2026-02-17`).
"""

from __future__ import annotations

import hashlib
import random
from decimal import Decimal

import duckdb
import pandas as pd

from aegis import market_calendar
from aegis.standardize import statements as st

DEPENDENCY_COLUMNS = (
    "cik", "basis", "output_ref", "operand_ref", "operand_kind", "sign", "calc_id", "definition_version",
)  # fmt: skip
STRATA = ("fact", "override", "derived")


def definition_version() -> str:
    """Hash of the standardization definitions; a change in either file changes it."""
    digest = hashlib.sha256()
    for name in ("line_items.csv", "concept_map.csv"):
        digest.update((st.HERE / name).read_bytes())
    return digest.hexdigest()[:12]


def std_ref(cik: int, basis: str, fiscal_year: int, line_item: str) -> str:
    return f"std|{cik}|{basis}|{fiscal_year}|{line_item}"


def dependencies(std: pd.DataFrame, items: dict | None = None, cmap: dict | None = None) -> pd.DataFrame:
    """One row per (standardized value, operand)."""
    items = items or st.load_line_items()
    cmap = cmap or st.load_concept_map()
    signs = {(line_item, concept): sign for line_item, pairs in cmap.items() for concept, sign in pairs}
    version = definition_version()
    rows = []
    for r in std.itertuples(index=False):
        out = std_ref(r.cik, r.basis, r.fiscal_year, r.line_item)
        if r.source == "fact":
            operands = [(f"fact|{r.fact_id}", "fact", signs[(r.line_item, r.concept)], f"concept_map:{r.line_item}")]
        elif r.source == "override":
            operands = [(f"override|{r.override_id}", "override", 1, "override")]
        else:
            calc = f"line_items:{r.line_item}"
            operands = [(std_ref(r.cik, r.basis, r.fiscal_year, term), "std_financials", sign, calc)
                        for sign, term in items[r.line_item].formula]  # fmt: skip
        rows += [[r.cik, r.basis, out, ref, kind, sign, calc, version] for ref, kind, sign, calc in operands]
    return pd.DataFrame(rows, columns=DEPENDENCY_COLUMNS)


def _filing(con: duckdb.DuckDBPyConnection, accession: str | None) -> dict | None:
    if accession is None:
        return None
    row = con.execute(
        """SELECT g.cik, g.form, g.filed_date, a.accepted_at FROM filing g
           LEFT JOIN filing_acceptance a ON a.accession = g.accession WHERE g.accession = ?""",
        [accession],
    ).fetchone()
    if row is None:
        return {"accession": accession}
    cik, form, filed, accepted = row
    available, method = market_calendar.available_at(accepted, filed)
    url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/"
    return {"accession": accession, "form": form, "filed_date": filed, "accepted_at": accepted,
            "available_at": available, "availability": method, "url": url}  # fmt: skip


def _filing_line(f: dict) -> str:
    accepted = (
        f"accepted {f['accepted_at']:%Y-%m-%d %H:%M:%S} UTC" if f["accepted_at"] else "acceptance time not loaded"
    )
    usable = f"usable from the {f['available_at'].astimezone(market_calendar.ET):%Y-%m-%d} close"
    fallback = "" if f["availability"] == "acceptance" else " (filing-date fallback)"
    return f"{f['form']} {f['accession']} filed {f['filed_date']}, {accepted}, {usable}{fallback}  {f['url']}"


def _fact(con: duckdb.DuckDBPyConnection, fact_id: str) -> dict:
    row = con.execute(
        """SELECT f.taxonomy, f.concept, f.unit, f.value, f.period_start, f.period_end, f.accession,
                  s.snapshot_id, s.url, s.retrieved_at
           FROM fact f JOIN source_snapshot s ON s.snapshot_id = f.snapshot_id WHERE f.fact_id = ?""",
        [fact_id],
    ).fetchone()
    if row is None:
        raise LookupError(f"fact {fact_id} not in the store")
    keys = ("taxonomy", "concept", "unit", "value", "period_start", "period_end", "accession", "snapshot_id",
            "snapshot_url", "retrieved_at")  # fmt: skip
    return {"fact_id": fact_id, **dict(zip(keys, row, strict=True)), "filing": _filing(con, row[6])}


def _override(con: duckdb.DuckDBPyConnection, override_id: str) -> dict:
    row = con.execute(
        "SELECT kind, value, reason, citation, author, approved_by FROM override WHERE override_id = ?", [override_id]
    ).fetchone()
    keys = ("override_kind", "value", "reason", "citation", "author", "approved_by")
    return {"override_id": override_id, **dict(zip(keys, row, strict=True))}


def explain(con: duckdb.DuckDBPyConnection, cik: int, basis: str, fiscal_year: int, line_item: str) -> dict:
    """The full derivation of one standardized value, down to facts, overrides, filings and snapshots."""
    row = con.execute(
        """SELECT value, statement, period_start, period_end, source, accession, fact_id
           FROM std_financials WHERE cik = ? AND basis = ? AND fiscal_year = ? AND line_item = ?""",
        [cik, basis, fiscal_year, line_item],
    ).fetchone()
    if row is None:
        raise KeyError(f"no standardized value for {line_item} FY{fiscal_year} ({basis})")
    value, statement, start, end, source, accession, fact_id = row
    node = {"line_item": line_item, "fiscal_year": fiscal_year, "basis": basis, "value": value,
            "statement": statement, "period_start": start, "period_end": end, "source": source,
            "filing": _filing(con, accession), "operands": []}  # fmt: skip
    deps = con.execute(
        """SELECT operand_ref, operand_kind, sign, calc_id, definition_version FROM output_dependency
           WHERE output_ref = ? ORDER BY operand_ref""",
        [std_ref(cik, basis, fiscal_year, line_item)],
    ).fetchall()
    if not deps:
        raise LookupError(f"no dependency records for {line_item} FY{fiscal_year} ({basis}); run `aegis build`")
    for operand_ref, kind, sign, calc_id, version in deps:
        node["calc_id"], node["definition_version"] = calc_id, version
        if kind == "fact":
            node["operands"].append({"kind": "fact", "sign": sign, **_fact(con, operand_ref.split("|", 1)[1])})
        elif kind == "override":
            node["operands"].append({"kind": "override", "sign": sign, **_override(con, operand_ref.split("|", 1)[1])})
            if fact_id:
                node["replaced_fact"] = _fact(con, fact_id)
        else:
            _, _, _, _, term = operand_ref.split("|")
            node["operands"].append({"kind": "std", "sign": sign, **explain(con, cik, basis, fiscal_year, term)})
    return node


def _money(v: Decimal) -> str:
    return f"{v:,.0f}" if v == v.to_integral_value() else f"{v:,}"


def format_explanation(node: dict, indent: int = 0) -> str:
    pad = "  " * indent
    period = f"{node['period_start']} to {node['period_end']}" if node["period_start"] else f"at {node['period_end']}"
    lines = [f"{pad}{node['line_item']} FY{node['fiscal_year']} [{node['basis']}] = {_money(node['value'])} USD "
             f"({node['source']}; {node['statement']} {period})"]  # fmt: skip
    for op in node["operands"]:
        if op["kind"] == "fact":
            f = op["filing"]
            lines += [
                f"{pad}  reported: {op['taxonomy']}:{op['concept']} = {_money(op['value'])} {op['unit']}, "
                f"sign {op['sign']:+d}",
                f"{pad}  filing: {_filing_line(f)}",
                f"{pad}  snapshot: {op['snapshot_id'][:12]} retrieved {op['retrieved_at'] or 'n/a'} from "
                f"{op['snapshot_url'] or 'local file'}",
            ]  # fmt: skip
        elif op["kind"] == "override":
            approval = op["approved_by"] or "NOT YET APPROVED"
            lines += [f"{pad}  {op['override_kind']} {op['override_id']} by {op['author']} (approval: {approval})",
                      f"{pad}  citation: {op['citation']}", f"{pad}  reason: {op['reason']}"]  # fmt: skip
            if node.get("replaced_fact"):
                rf = node["replaced_fact"]
                lines.append(f"{pad}  replaces reported {rf['concept']} = {_money(rf['value'])} ({rf['accession']})")
            if node["filing"]:
                lines.append(f"{pad}  statement source filing: {_filing_line(node['filing'])}")
        else:
            sign = "+" if op["sign"] > 0 else "-"
            lines.append(f"{pad}  {sign} term ({node['calc_id']}):")
            lines.append(format_explanation(op, indent + 2))
    return "\n".join(lines)


def stratified_sample(
    con: duckdb.DuckDBPyConnection, cik: int, basis: str, per_stratum: int, seed: int
) -> list[tuple[str, int, str]]:
    """Deterministic sample of (source, fiscal_year, line_item), `per_stratum` from each source kind."""
    rng = random.Random(seed)
    picked = []
    for source in STRATA:
        rows = con.execute(
            """SELECT fiscal_year, line_item FROM std_financials WHERE cik = ? AND basis = ? AND source = ?
               ORDER BY fiscal_year, line_item""",
            [cik, basis, source],
        ).fetchall()
        picked += [(source, fy, li) for fy, li in rng.sample(rows, min(per_stratum, len(rows)))]
    return picked


def sample_report(con: duckdb.DuckDBPyConnection, cik: int, basis: str, per_stratum: int, seed: int) -> str:
    sample = stratified_sample(con, cik, basis, per_stratum, seed)
    out = [
        "# G1 review sample: explain() traces",
        "",
        f"Generated by `aegis sample` for CIK {cik}, basis `{basis}`, seed {seed}, up to {per_stratum} values per "
        f"stratum (reported facts, cited overrides, derived lines). Definition version `{definition_version()}`.",
        "",
        "For each value, open the filing link, find the figure for the stated period, and confirm the amount and the "
        "sign convention (docs/METHODOLOGY.md §5). For overrides, also confirm the citation. Tick the box when traced, "
        "and note any discrepancy under the value.",
    ]
    titles = {"fact": "Reported facts", "override": "Cited overrides", "derived": "Derived lines"}
    for source in STRATA:
        chosen = [(fy, li) for s, fy, li in sample if s == source]
        out += ["", f"## {titles[source]} ({len(chosen)})"]
        for n, (fy, li) in enumerate(chosen, 1):
            out += ["", f"### {n}. {li} FY{fy}", "", "- [ ] traced by reviewer", "", "```text",
                    format_explanation(explain(con, cik, basis, fy, li)), "```"]  # fmt: skip
    return "\n".join(out) + "\n"
