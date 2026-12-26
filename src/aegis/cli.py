"""Command line.

- `aegis ingest`: download the planned SEC, Bank of Canada, Federal Reserve and Treasury files into immutable raw
  snapshots (D-029, D-236).
- `aegis build`: load a companyfacts snapshot (and optional Bank of Canada, Federal Reserve and Treasury captures),
  standardize statements, run accounting QA, save lineage.
- `aegis explain`: trace one standardized value back to facts, overrides, filings and snapshots.
- `aegis sample`: write a seeded, stratified sample of traces for reviewer sign-off (G1).
- `aegis perimeter`: acquisitions and divestitures, the comparisons they touch, and growth excluding
  the disclosed net M&A effect (D-028).
- `aegis macro`: read-only view of the Canadian and US rates as of a date, point-in-time
  (D-029, D-236).
- `aegis model`: three-statement projection as of a date, from the mechanical set or a TOML assumption
  set, with the identity and roll-forward checks (M2, D-032; drafts are not for reports, H5).
- `aegis workbook`: the same model written as the live-formula workbook, with its formula manifest, run
  record and the engine's values, published together as one run folder behind a current-run pointer (M2, D-049);
  the record pins every effective input, and a run from uncommitted code is an unverified draft (D-053);
  `--reconcile` recalculates it with the pinned LibreOffice and writes the reconciliation report (D-054).
- `aegis runs`: rebuild the run index (DuckDB) from the published run folders (D-053).
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pandas as pd

from aegis import buybacks, debt, lineage, macro, market_calendar, perimeter, release, reproduce, runlog, runrecord
from aegis.credit import adjusted as credit_adjusted
from aegis.credit import cfads as credit_cfads
from aegis.credit import covenants as credit_covenants
from aegis.credit import leases as credit_leases
from aegis.credit import ltm as credit_ltm
from aegis.credit import maturities as credit_maturities
from aegis.credit import metrics as credit_metrics
from aegis.credit import risk as credit_risk
from aegis.deliver import case as deliver_case
from aegis.deliver import committee
from aegis.deliver import core as deliver_core
from aegis.deliver import exposure as deliver_exposure
from aegis.deliver import final as deliver_final
from aegis.deliver import memo as deliver_memo
from aegis.deliver import presentation as deliver_presentation
from aegis.deliver import stress as deliver_stress
from aegis.deliver import stress_report as deliver_stress_report
from aegis.deliver import valuation as deliver_valuation
from aegis.export import excel, native, recalc, reconciliation
from aegis.ingest import boc, frb, sec, snapshot, ust
from aegis.ingest import plan as ingest_plan
from aegis.ingest import taxonomy as taxonomy_ingest
from aegis.model import amortization, assumptions, benchmark, drivers, engine, organic, schedules, sensitivity
from aegis.model import authorization as repurchase
from aegis.model import freeze as freezing
from aegis.model import history as model_history
from aegis.qa import checks, footing
from aegis.standardize import statements as st
from aegis.store import db
from aegis.treasury import coverage as treasury_coverage
from aegis.treasury import headroom as treasury_headroom
from aegis.treasury import liquidity as treasury_liquidity
from aegis.treasury import refinancing as treasury_refinancing
from aegis.treasury import seasonality as treasury_seasonality
from aegis.universe import filings as universe_filings
from aegis.universe import fsds as universe_fsds
from aegis.universe import groups as universe_groups
from aegis.universe import pool as universe_pool
from aegis.universe import rank as universe_rank
from aegis.valuation import bridge as valuation_bridge
from aegis.valuation import comps as valuation_comps
from aegis.valuation import comps_inputs as valuation_comps_inputs
from aegis.valuation import dcf as valuation_dcf
from aegis.valuation import fcff as valuation_fcff
from aegis.valuation import grids as valuation_grids
from aegis.valuation import multiples as valuation_multiples
from aegis.valuation import peers as valuation_peers
from aegis.valuation import price as valuation_price
from aegis.valuation import reverse_dcf as valuation_reverse
from aegis.valuation import solver as valuation_solver
from aegis.valuation import wacc as valuation_wacc
from aegis.xbrl import filing as xbrl_filing
from aegis.xbrl import taxonomy as xbrl_taxonomy

EXIT_QA_FAILED = 2
EXIT_NOT_FOUND = 1
DEFAULT_DB = Path("data/local/aegis.duckdb")
EVENTS = Path("data/curated/perimeter_events.csv")
CONTRIBUTIONS = Path("data/curated/acquisition_contributions.csv")
DEBT_TABLE = Path("data/curated/debt_instruments.csv")
BUYBACK_TABLE = Path("data/curated/buyback_authorizations.csv")
INGEST_CONFIG = Path("configs/ingest.toml")
SOURCE_MODULES = {"sec": sec, "boc": boc, "frb": frb, "ust": ust}
# One `aegis workbook` run (D-049): a folder runs/<run id> under the output folder, and a pointer to the current one.
RUN_HELP = (
    "a kept run folder, outputs/<name>/runs/<run id>, read by name instead of current.json; any approved set, "
    "labelled with its scenario and validation (D-082)"
)
WORKBOOK, MANIFEST, RUN_RECORD, CURRENT = "model.xlsx", "model.manifest.csv", "model.run.json", "current.json"
EXCEL_CHECK = Path("outputs/excel_check")
RUN_INDEX = Path("data/local/aegis_runs.duckdb")  # derived from the run folders (D-053)


def _provenance(path: Path) -> dict[str, str]:
    if (path.parent / "MANIFEST.json").exists():
        provenance = db.manifest_entry(path)  # raises if the raw file changed since download
        print(f"{path.name} verified against MANIFEST.json: {provenance['url']} ({provenance['retrieved_at']})")
        return provenance
    print(f"{path.name}: no MANIFEST.json next to the file, provenance not verified")
    return {"url": "", "retrieved_at": ""}


def build(args: argparse.Namespace) -> int:
    args.db.parent.mkdir(parents=True, exist_ok=True)
    con = db.connect(args.db)
    report = db.load_companyfacts(con, args.companyfacts, **_provenance(args.companyfacts))
    print(f"facts inserted {report.facts_inserted}, conflicts {report.conflicts}, "
          f"value changes {report.value_changes}")  # fmt: skip
    if args.submissions:
        print(f"acceptance times loaded: {db.load_submissions(con, args.submissions, **_provenance(args.submissions))}")
    cik = con.execute("SELECT cik FROM fact WHERE snapshot_id = ? LIMIT 1", [report.snapshot_id]).fetchone()
    cik = cik[0] if cik else con.execute("SELECT max(cik) FROM fact").fetchone()[0]
    if args.overrides:
        print(f"overrides loaded: {db.load_overrides(con, args.overrides)}")
    plan = ingest_plan.load(args.ingest_config) if args.boc or args.frb or args.ust else None
    rates = [(path, partial(macro.load_valet, allowed=plan.series_ids)) for path in args.boc or []]
    rates += [(path, partial(macro.load_h15, series=plan.frb_series, start=plan.frb_start)) for path in args.frb or []]
    rates += [(path, partial(macro.load_hqm, series=plan.ust_series)) for path in args.ust or []]
    for path, load in rates:
        try:
            loaded = load(con, path, **_provenance(path))
        except (ValueError, db.SnapshotIntegrityError) as exc:
            print(f"{path}: {exc}", file=sys.stderr)
            con.close()
            return EXIT_NOT_FOUND
        print(f"{path.name}: {loaded.observations_inserted} observations, "
              f"{loaded.value_changes} changed since an earlier capture")  # fmt: skip
    items, cmap = st.load_line_items(), st.load_concept_map()
    failed = False
    for text in args.basis or ["as_first_reported", "latest"]:
        basis = st.Basis.parse(text)
        std = st.standardize(con, cik, basis, items=items, cmap=cmap)
        if args.from_year:
            std = std[std.fiscal_year >= args.from_year].reset_index(drop=True)
        qa = checks.run_checks(std)
        db.replace_company_rows(con, "std_financials", std, cik, basis.label)
        db.replace_company_rows(con, "output_dependency", lineage.dependencies(std, items, cmap), cik, basis.label)
        db.replace_company_rows(con, "qa_result", qa, cik, basis.label)
        passed = int((qa.status == "pass").sum())
        print(f"\n[{basis.label}] fiscal years {std.fiscal_year.min()}-{std.fiscal_year.max()}: "
              f"{passed}/{len(qa)} checks pass")  # fmt: skip
        for r in qa[qa.status != "pass"].itertuples():
            failed = True
            residual = "" if r.residual is None else f" residual {r.residual:,.0f}"
            print(f"  FY{r.fiscal_year} {r.check_name}: {r.status}{residual} {r.detail}".rstrip())
    con.close()
    return EXIT_QA_FAILED if failed else 0


def ingest(args: argparse.Namespace) -> int:
    """Capture the planned files; --dry-run validates the plan and prints URLs without any request."""
    if args.taxonomy_for is not None:
        return ingest_taxonomy(args)
    day = datetime.now(UTC).date()
    try:
        plan = ingest_plan.load(args.config)
        sources = {s: plan.items(s) for s in ([args.source] if args.source else list(SOURCE_MODULES))}
    except (OSError, ValueError) as exc:  # tomllib.TOMLDecodeError is a ValueError
        print(f"{args.config}: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    sources = {s: groups for s, groups in sources.items() if groups}
    if not args.dry_run and "sec" in sources:  # D-103, D-132: only Hershey and companies Guohuan approved
        try:
            universe_pool.require_approved(plan, args.peers, args.pool)
        except ValueError as exc:
            print(f"{args.config}: {exc}", file=sys.stderr)
            return EXIT_NOT_FOUND
    contact: dict[str, str] = {}
    if not args.dry_run and "sec" in sources:  # checked before the first request of any source
        try:
            contact = sec.headers()
        except sec.MissingUserAgent as exc:
            print(exc.args[0], file=sys.stderr)
            return EXIT_NOT_FOUND
    for source, groups in sources.items():
        module = SOURCE_MODULES[source]
        base = plan.raw_root / source
        name = snapshot.snapshot_name(base, day, args.refresh)
        if args.dry_run:
            for group, items in groups.items():
                for item in items:
                    snapshot.check_url(item.url, module.HOSTS)
                    print(f"[dry run] {item.url} -> {base / name / group / item.name}")
            continue
        for n, (group, items) in enumerate(groups.items()):
            if n:
                time.sleep(module.PACE_SECONDS)
            folder, copy = base / name / group, plan.manifest_root / source / name / f"{group}.json"
            headers = contact if source == "sec" else module.HEADERS
            try:
                captured = snapshot.capture(items, folder, headers=headers, hosts=module.HOSTS,
                                            pace_seconds=module.PACE_SECONDS, manifest_copy=copy)  # fmt: skip
            except (OSError, ValueError, db.SnapshotIntegrityError) as exc:  # URLError, HTTPError: OSErrors
                print(f"{source}/{name}/{group}: refused: {_download_error(exc)}; files fetched before it are "
                      f"kept and listed in {folder / 'MANIFEST.json'}", file=sys.stderr)  # fmt: skip
                return EXIT_NOT_FOUND
            fetched = sum(s.fetched for s in captured)
            print(f"{source}/{name}/{group}: {fetched} fetched, {len(captured) - fetched} already present")
    return 0


def _download_error(exc: Exception) -> str:
    """One short line for a failed download: the status and URL, never the request's headers (the SEC User-Agent
    carries a contact address; open issue 6, D-218)."""
    import urllib.error

    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code} {exc.reason} from {exc.url}"
    if isinstance(exc, urllib.error.URLError):
        return f"network error: {exc.reason}"
    return str(exc)


def ingest_taxonomy(args: argparse.Namespace) -> int:
    """Fetch into staging the taxonomy files the filing zips in --taxonomy-for need (D-128); --dry-run lists."""
    try:
        if args.dry_run:
            from aegis.xbrl import archive

            needed: set[str] = set()
            paths = taxonomy_ingest.zips(args.taxonomy_for)
            for path in paths:
                with archive.extracted(path) as folder:
                    needed |= taxonomy_ingest.missing_urls(xbrl_filing.entry_file(folder), args.cache, args.stage)
            for url in sorted(needed):
                print(f"[dry run] {taxonomy_ingest.https_url(url)} -> {args.stage / taxonomy_ingest.cache_path(url)}")
            print(f"{len(paths)} filings; {len(needed)} taxonomy files missing in round one (their imports follow)")
            return 0
        fetched = taxonomy_ingest.fetch_missing(args.taxonomy_for, args.cache, args.stage, sec_headers=sec.headers())
    except sec.MissingUserAgent as exc:
        print(exc.args[0], file=sys.stderr)
        return EXIT_NOT_FOUND
    except (OSError, ValueError) as exc:  # ArchiveRefused and TaxonomyFetchError are ValueErrors
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    print(
        f"{len(fetched)} taxonomy files fetched into {args.stage}; after review: aegis qa taxonomy --adopt {args.stage}"
    )
    return 0


def macro_report(args: argparse.Namespace) -> int:
    """Read-only: per series, the last value usable at the close of --as-of (or the newest values)."""
    if not args.db.exists():
        print(f"{args.db} not found; run `aegis build` with `--boc`, `--frb` or `--ust` first", file=sys.stderr)
        return EXIT_NOT_FOUND
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        values = macro.latest_values(con, args.as_of, args.series)
    finally:
        con.close()
    if values.empty:
        print(f"no macro observations in {args.db}; run `aegis build` with `--boc`, `--frb` or `--ust` first",
              file=sys.stderr)  # fmt: skip
        return EXIT_NOT_FOUND
    when = f"usable at the close of {args.as_of}" if args.as_of else "newest captures"
    print(f"Macro series, {when}")
    values["note"] = values.series_id.map(macro.NOTES).fillna("")
    columns = ["source", "series_id", "title", "obs_date", "value", "units", "status", "retrieved_at", "note"]
    with pd.option_context("display.width", 240, "display.max_colwidth", 50):
        print(values[columns].to_string(index=False))
    if (values.status == "reconstructed").any():
        print("reconstructed: captured after this date, so the value is history as later published, not what "
              "was known then")  # fmt: skip
    for source, about in macro.SOURCES.items():
        if (values.source == source).any():
            print(f"{about.attribution} ({about.detail}). Values as published, not transformed. "
                  f"Terms: {about.terms_url}")  # fmt: skip
    return 0


def explain(args: argparse.Namespace) -> int:
    con = db.connect(args.db)
    try:
        node = lineage.explain(con, args.cik, st.Basis.parse(args.basis).label, args.year, args.line_item)
    except (KeyError, LookupError) as exc:
        print(exc.args[0], file=sys.stderr)
        return EXIT_NOT_FOUND
    finally:
        con.close()
    print(lineage.format_explanation(node))
    return 0


def sample(args: argparse.Namespace) -> int:
    con = db.connect(args.db)
    report = lineage.sample_report(con, args.cik, st.Basis.parse(args.basis).label, args.per_stratum, args.seed)
    con.close()
    if args.out:
        args.out.write_text(report)
        print(f"wrote {args.out}")
    else:
        print(report, end="")
    return 0


def perimeter_report(args: argparse.Namespace) -> int:
    con = db.connect(args.db)
    basis = st.Basis.parse(args.basis)
    cursor = con.execute("SELECT * FROM std_financials WHERE cik = ? AND basis = ?", [args.cik, basis.label])
    std = pd.DataFrame(cursor.fetchall(), columns=[d[0] for d in cursor.description])
    if std.empty:
        print(f"no standardized values for CIK {args.cik} on {basis.label}; run `aegis build` first", file=sys.stderr)
        return EXIT_NOT_FOUND
    events, contributions = perimeter.read_events(args.events), perimeter.read_contributions(args.contributions)
    try:
        available = perimeter.availability(con, set(events.accession) | set(contributions.accession))
    except LookupError as exc:
        print(exc.args[0], file=sys.stderr)
        return EXIT_NOT_FOUND
    finally:
        con.close()
    chosen = perimeter.select(events[events.cik == args.cik], ["event_id"], basis, available)
    flagged = perimeter.flags(chosen, std)
    bridge = perimeter.growth_bridge(
        flagged, perimeter.select(contributions[contributions.cik == args.cik], ["fiscal_year", "period", "scope"],
                                  basis, available), std)  # fmt: skip
    with pd.option_context("display.width", 200, "display.max_colwidth", 60):
        print(f"[{basis.label}] {len(chosen)} perimeter events (citing filing chosen by the basis)")
        print(chosen[["closed_date", "kind", "nature", "name", "consideration", "allocation", "accession"]]
              .to_string(index=False))  # fmt: skip
        print("\nComparisons touched (tier: consideration / prior year-end total assets, a screen only)")
        print(flagged[["from_year", "to_year", "effect", "event_id", "tier"]].to_string(index=False))
        print("\nNet-sales growth excluding the disclosed net M&A effect (%; contribution in percentage points)")
        columns = ["from_year", "to_year", "reported_growth_pct", "printed_growth_pct", "growth_check",
                   "contribution_pp", "approximate", "growth_ex_disclosed_ma_pct", "status"]  # fmt: skip
        print(bridge[columns].to_string(index=False))
        print("\nAcquisition consideration (Note 2) against the cash-flow line, difference not attributed")
        print(perimeter.acquisition_cash_tieout(chosen, std).drop(columns="events").to_string(index=False))
    return 0


def _usable_accessions(con: duckdb.DuckDBPyConnection, accessions, as_of: date) -> set[str]:
    """The filings accepted by the close of `as_of`. A filing the store does not hold cannot be dated, so it
    is not usable."""
    cutoff, out = market_calendar.cutoff_at(as_of), set()
    for accession in sorted(set(accessions)):
        try:
            if perimeter.availability(con, [accession])[accession] <= cutoff:
                out.add(accession)
        except LookupError:
            continue
    return out


def _print_repurchases(authorized: repurchase.Authorization, result: engine.ModelResult, aset) -> None:
    """The authorization bridge (K4, L5, N1-N3), apart from the debt diagnostics, so a reviewer sees where
    disclosures after the opening balance sheet constrain the annual run."""
    base = ", ".join(f"{p} {a:,.1f}" for p, a in sorted(authorized.base_remaining.items()))
    print(f"\nrepurchase authorization bridge (K4, L5; uses disclosures after the opening balance sheet): remaining at "
          f"{authorized.base_date} {base} $m ({authorized.base_source})")  # fmt: skip
    horizon = len(result.years)
    for p in authorized.programs:
        if p.approved is not None and p.year <= horizon:
            print(f"  added: program {p.name}, {p.amount:,.1f} $m, approved by {p.approved}, counted from FY"
                  f"{result.years[p.year - 1]}; used once the earlier programs are used up, never for purchases "
                  f"before its approval (N2) ({p.accession})")  # fmt: skip
    if not authorized.known:
        print("  known purchases in the forecast years: none disclosed by D")
    plan = result.buybacks
    for k in (k for k in authorized.known if k.year <= horizon):
        y = result.years[k.year - 1]
        print(f"  known FY{y} purchases through {k.through} (floors for FY{y}; {k.source}): program "
              f"{plan.loc['program', y]:,.1f} = {k.program:,.1f} known + {plan.loc['program_implied', y]:,.1f} "
              f"implied after {k.through}; offset {plan.loc['offset', y]:,.1f} = {k.offset:,.1f} known + "
              f"{plan.loc['offset_implied', y]:,.1f} implied (N3)")  # fmt: skip
    if not authorized.reconciliation.empty:
        with pd.option_context("display.width", 200, "display.float_format", "{:,.3f}".format):
            print("  later remaining amounts against the bridge:")
            print(authorized.reconciliation.to_string(index=False))
    mode = ("mechanical: capped and floored visibly" if repurchase.is_mechanical(aset)
            else "explicit set: refused if above the authorization or below known purchases")  # fmt: skip
    with pd.option_context("display.width", 200, "display.float_format", "{:,.1f}".format):
        print(f"  plan ({mode}; remaining: each program's balance at the year end, in sequence):")
        print(plan.to_string(na_rep="-"))
    cut = plan.loc["program_cut"]
    if (cut > repurchase.TOL).any():
        cuts = ", ".join(f"FY{y} {c:,.1f}" for y, c in cut.items() if c > repurchase.TOL)
        print(f"  program purchases cut to the authorization: {cuts} $m (program_cut)")


@dataclass(frozen=True)
class ModelRun:
    """What `aegis model` prints and `aegis workbook` writes, from one loader (Codex T1)."""

    history: model_history.History
    aset: assumptions.AssumptionSet
    schedule: schedules.DebtSchedule
    later: pd.DataFrame
    authorized: repurchase.Authorization
    result: engine.ModelResult
    bench: pd.DataFrame
    bridged: pd.DataFrame | None
    moved: pd.DataFrame | None


def _run_model(args: argparse.Namespace, command: str) -> ModelRun | int:
    """The model as of the date: its inputs, the set's historical bases verified, the projection, the D-006
    benchmark and (on request) the sensitivity table; an exit code, after printing why, when it cannot run."""
    if not args.db.exists():
        print(f"{args.db} not found; run `aegis build` first", file=sys.stderr)
        return EXIT_NOT_FOUND
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        history = model_history.load_history(con, args.cik, args.as_of, args.windows)
        cited = amortization.load(con, history)  # None if the opening 10-K tags no estimate
        growth = organic.load(con, history, args.events, args.contributions)
        rows = buybacks.read_authorizations(args.buybacks)
        mine_bb = rows[rows.cik == history.cik]
        authorized = repurchase.load(rows, history, _usable_accessions(con, mine_bb.accession, history.as_of))
        if args.assumptions:
            aset = assumptions.load_toml(args.assumptions)
        else:
            aset = drivers.mechanical_set(history, args.horizon, cited, growth, authorized)
        problems = assumptions.verify_history_bases(aset, drivers.driver_history(history, cited, growth, authorized))
        if problems:
            print("historical bases that do not match the history:\n  " + "\n  ".join(problems), file=sys.stderr)
            return EXIT_QA_FAILED
        if any(a.basis.startswith("macro_link:") for a in aset.assumptions):  # D-086: only sets that link read macro
            usable = macro.latest_values(con, history.as_of)
            levels = {r.series_id: float(r.value) for r in usable.itertuples() if r.units == "Percent"}
            years = tuple(range(history.base_year + 1, history.base_year + 1 + aset.horizon_years))
            problems = assumptions.verify_macro_links(aset, levels, years)
            if problems:
                print("macro-linked bases that do not match the series:\n  " + "\n  ".join(problems), file=sys.stderr)
                return EXIT_QA_FAILED
        instruments = debt.read_instruments(args.debt)
        schedule = schedules.from_instruments(instruments, history)
        mine = instruments[instruments.cik == history.cik]
        later = schedules.later_snapshots(instruments, history, _usable_accessions(con, mine.accession, history.as_of))
        result = engine.project(history, aset, schedule, authorization=authorized)
        bench, bridged = benchmark.compare_with_bridge(history, aset, schedule, result, authorized)
        wanted = getattr(args, "sensitivity", False)
        moved = sensitivity.table(history, aset, schedule, authorization=authorized) if wanted else None
    except (ValueError, LookupError) as exc:  # LookupError includes KeyError
        print(f"{command}: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    finally:
        con.close()
    return ModelRun(history, aset, schedule, later, authorized, result, bench, bridged, moved)


def _print_identity(args: argparse.Namespace, run: ModelRun) -> None:
    """The set, its date and opening balance sheet, and the draft label (H5)."""
    history, aset = run.history, run.aset
    opening = f"FY{history.base_year} from {history.accession[('BS', history.base_year)]}"
    print(f"{aset.scenario} set {aset.set_id[:12]}, as of {args.as_of} ({history.basis}), "
          f"opening balance sheet {opening}, status {aset.status}")  # fmt: skip
    if aset.label:
        print(f"label: {aset.label}")
    if aset.status != "approved":
        print("DRAFT: not approved under H5; not for any report")
    if aset.pending_judgments():
        print(f"pending judgments (placeholders): {', '.join(aset.pending_judgments())}")


def unbacked_line(schedule: schedules.DebtSchedule) -> str | None:
    """The flag for commercial paper above the revolver's backstop at the base date (Guohuan's O8 B, D-056)."""
    if schedule.unbacked_cp <= 0:
        return None
    return (f"unbacked commercial paper: {schedule.unbacked_cp:,.1f} $m at the base date is above the revolver's "
            "backstop; accepted as cited, with no capacity left to draw (O8)")  # fmt: skip


def model_report(args: argparse.Namespace) -> int:
    """Project the three statements as of a date and print them with the checks (M2)."""
    run = _run_model(args, "model")
    if isinstance(run, int):
        return run
    history, aset, schedule, later, authorized = run.history, run.aset, run.schedule, run.later, run.authorized
    result, bench, bridged, moved = run.result, run.bench, run.bridged, run.moved
    _print_identity(args, run)
    print(f"annual-only forecast: every year from FY{history.base_year + 1} is projected from the "
          f"FY{history.base_year} annual statements; later 10-Q results are not used (J2)")  # fmt: skip
    print("annual model: balances at year ends only, so it cannot establish funding sufficiency within a year "
          "(J9, L53)")  # fmt: skip
    growth_basis = aset.get("revenue_growth")
    print(f"revenue_growth: {growth_basis.basis}; {growth_basis.rationale}")
    print("$ millions; signs as standardized (expenses and outflows negative)")
    tables = {"Income statement": result.income_statement, "Balance sheet": result.balance_sheet,
              "Cash flow": result.cash_flow,
              "Short-term debt and liquidity (revolver draws are the only discretionary source; bank lines are not "
              "committed; J5, J9)": result.valve}  # fmt: skip
    with pd.option_context("display.width", 200, "display.max_rows", 100, "display.float_format", "{:,.1f}".format):
        for title, frame in tables.items():
            print(f"\n{title}\n{frame.to_string()}")
    expiry = schedule.expiry.isoformat() if schedule.expiry else "none"
    print(f"\nrevolver: {schedule.capacity:,.1f} $m committed to {expiry}; at that date its draws are repaid unless "
          "refinanced, and commercial paper unless rolled over (J9)")  # fmt: skip
    if (flag := unbacked_line(schedule)) is not None:
        print(flag)
    share = aset.value("bank_rollover_share", 1)
    print(f"bank borrowings: no disclosed term; {share:.0%} of each year's opening balance assumed rolled over at the "
          "year end, the rest repaid then (bank_rollover_share; J9, L54)")  # fmt: skip
    print("debt measures (L3): principal_due_gross minus refinanced_or_rolled is debt_due; debt_service_shortfall is "
          "the modelled annual debt-service shortfall before distributions, counting only capacity still drawable at "
          "the maturity; funding_gap is the pro forma funding need after distributions (negative cash), not a "
          "missed payment on any date")  # fmt: skip
    if later.empty:
        print("later debt disclosures available at D: none")
    else:
        print("later debt disclosures available at D (diagnostics, not used by the projection; J5, J2)")
        with pd.option_context("display.width", 200, "display.float_format", "{:,.1f}".format):
            print(later.to_string(index=False))
    _print_repurchases(authorized, result, aset)
    failed = result.checks[result.checks.status != "pass"]
    print(f"\nchecks: {len(result.checks) - len(failed)}/{len(result.checks)} pass "
          f"(largest residual {result.checks.residual.abs().max():.2e} $m)")  # fmt: skip
    if not failed.empty:
        print(failed.to_string(index=False))
    unchanged = int((bench.status == "pass").sum())
    revenue = history.require("revenue", history.base_year)
    print(f"\ninterest-convention benchmark (D-006: average balances against the model's opening balances; "
          f"amounts within {benchmark.TOLERANCE_SHARE:.2%} of FY{history.base_year} revenue, "
          f"{benchmark.tolerance(revenue):,.2f} $m): {unchanged}/{len(bench)} pass")  # fmt: skip
    with pd.option_context("display.width", 200, "display.float_format", "{:,.3f}".format):
        print(bench.to_string(index=False))
        if bridged is not None:
            print("\nbenchmark bridge (D-041: benchmark minus model; the year of each minimum under each convention, "
                  "and the cumulative cash-flow moves to the model's year; year_shift moves the benchmark to its own "
                  "year)")  # fmt: skip
            print(bridged.T.to_string(header=False))
    if moved is not None:
        print("\nsensitivity (D-037): one driver moved by a fixed step, sustained in every forecast year; "
              "drafts with that driver pending judgment, not scenarios")  # fmt: skip
        shown = moved.assign(step=moved.step.map("{:+.3f}".format))
        with pd.option_context("display.width", 200, "display.float_format", "{:,.1f}".format):
            print(shown.to_string(index=False))
    return EXIT_QA_FAILED if not failed.empty or unchanged < len(bench) else 0


def credit_metrics_report(args: argparse.Namespace) -> int:
    """Read-only: GAAP credit metrics on the approved history and, from a matching verified run, the forecast
    years, labelled modelled (M3 increment 2, slice 2a; D-068); then the lease-adjusted metrics (slice 2b; D-069)
    and those on Aegis-adjusted operating EBITDA (slice 2c; D-070), history only."""
    if not args.db.exists():
        print(f"{args.db} not found; run `aegis build ...` first", file=sys.stderr)
        return EXIT_NOT_FOUND
    policy = credit_metrics.table_policy(credit_metrics.read_policy(args.policy))
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        result = credit_metrics.history(con, args.cik, args.as_of, policy, args.windows, args.lease_inputs,
                                        args.reconciliation, args.approvals)  # fmt: skip
    finally:
        con.close()
    rows = list(result.metrics)
    run_root = args.run or args.run_root or _default_out(args)
    notes = []
    if run_root is None:
        notes.append(f"forecast not shown: no ticker for CIK {args.cik} in {args.ingest_config}; pass --run-root")
    else:
        try:
            rows += credit_metrics.forecast_metrics(_resolve_run(args, run_root), policy)
        except (OSError, ValueError, KeyError) as exc:
            if args.run:  # a run asked for by name is never dropped silently (D-082)
                print(f"no forecast: {exc}", file=sys.stderr)
                return EXIT_NOT_FOUND
            notes.append(f"forecast not shown: {exc}")
    years = sorted({r.fiscal_year for r in rows})
    cell = {(r.metric_id, r.fiscal_year): r for r in rows}
    print(f"Credit metrics for CIK {args.cik} as of {args.as_of} (GAAP-derived operating EBITDA, reported debt; "
          "coverage on net interest, not the Section 5.03 covenant)")  # fmt: skip
    for basis in dict.fromkeys(r.basis for r in rows):
        ys = sorted({r.fiscal_year for r in rows if r.basis == basis})
        print(f"  FY{ys[0]}-FY{ys[-1]}: {basis}")
    leased = [m for m in policy if m.family.startswith("lease")]
    adjusted = [m for m in policy if m.family == "adjusted"]
    reported = [m for m in policy if m not in leased and m not in adjusted]
    for heading, defs in ((None, reported), (LEASE_HEADING, leased), (ADJUSTED_HEADING, adjusted)):
        if not defs:
            continue
        if heading:
            print(heading)
        table = pd.DataFrame(
            [[m.label] + [_metric_cell(cell.get((m.metric_id, y))) for y in years] for m in defs],
            columns=["metric"] + [f"FY{y}" for y in years],
        )
        with pd.option_context("display.width", 240):
            print(table.to_string(index=False))
    for n in notes:
        print(n)
    if leased:
        for lease in result.leases:
            for n in lease.notes:
                print(f"lease inputs, {n}")
    if adjusted:
        for a in result.adjusted:
            if a.reasons:
                print(f"adjusted EBITDA, FY{a.fiscal_year} not available: " + "; ".join(a.reasons))
    print("n.m.: not meaningful (zero or negative denominator); (net cash): cash exceeds the debt measure")
    if leased or adjusted:
        print("n.a.: not available (an input missing, unapproved or not verified in the filing; forecast years: the "
              "model forecasts neither leases nor adjustments)")  # fmt: skip
    return _evidence(args, "credit metrics", 0, {"metrics": rows, "leases": result.leases, "adjusted": result.adjusted})


ADJUSTED_HEADING = (f"{credit_adjusted.LABEL}, history only (the model's adjustment policy, not a measure Hershey "
                    "publishes; line by line in `aegis credit bridge`):")  # fmt: skip


def credit_bridge_report(args: argparse.Namespace) -> int:
    """Read-only: the bridge from GAAP-derived operating EBITDA to Aegis-adjusted operating EBITDA and, for a fiscal
    year ending on or after the credit agreement's date, to the Section 5.03 numerator (slice 2c; D-070)."""
    if not args.db.exists():
        print(f"{args.db} not found; run `aegis build ...` first", file=sys.stderr)
        return EXIT_NOT_FOUND
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        h = model_history.load_history(con, args.cik, args.as_of, args.windows)
        if args.fiscal_year not in h.years:
            print(f"FY{args.fiscal_year} is not in the approved history as of {args.as_of} "
                  f"(FY{h.years[0]}-FY{h.years[-1]})", file=sys.stderr)  # fmt: skip
            return EXIT_NOT_FOUND
        (a,) = [y for y in credit_adjusted.adjusted_years(h, args.reconciliation, args.approvals)
                if y.fiscal_year == args.fiscal_year]  # fmt: skip
        bridge = credit_adjusted.covenant_bridge(con, h, args.fiscal_year, args.as_of, annual_path=args.windows)
    finally:
        con.close()
    print(f"Bridges for CIK {args.cik}, FY{a.fiscal_year} (ended {h.period_end[a.fiscal_year]}), as of {args.as_of}; "
          "$ millions")  # fmt: skip
    print(f"\n{credit_adjusted.LABEL} (the model's adjustment policy, not a measure Hershey publishes)")
    print(f"  source: the audited segment note in {a.accession}, the income statement's filing")
    print(f"  {'GAAP-derived operating EBITDA (operating income + D&A)':<72}{a.gaap_ebitda:>12,.3f}")
    for it in a.items:
        if it.page is None:
            continue
        status = {"add_back": "added back", "exclude": "excluded"}.get(it.decision, it.decision)
        shown = f"{it.amount:>12,.3f}" if it.decision == "add_back" else f"{'(' + format(it.amount, ',.3f') + ')':>12}"
        print(f"  {'+ ' + it.caption + f' (p. {it.page})':<72}{shown}  {status}")
    absent = [it.item for it in a.items if it.page is None]
    if a.adj_ebitda is None:
        print("  = not available: " + "; ".join(a.reasons))
    else:
        print(f"  {'= ' + credit_adjusted.LABEL.split(',')[0]:<72}{a.adj_ebitda:>12,.3f}")
    if absent:
        print(f"  no line this year: {', '.join(absent)}")
    for tie in a.ties:
        print(f"  tie-out {tie.name}: {tie.status} ({tie.detail})")
    if bridge is None:
        print(f"\nNo Section 5.03 bridge: FY{a.fiscal_year} ends before the credit agreement's date "
              f"({credit_adjusted.AGREEMENT_DATE}).")  # fmt: skip
        return _evidence(args, "credit bridge", 0, {"adjusted": a, "covenant_bridge": None})
    print(f"\nSection 5.03 numerator (PTI) at the test date {bridge.test_date}")
    for name, value in bridge.lines:
        print(f"  {name:<72}{value:>12,.3f}")
    print(f"  the covenant calculator's PTI {bridge.pti:,.3f}; residual {bridge.residual:,.3f}")
    print(f"  status: {bridge.label}; compliance: {bridge.compliance or 'none (not reviewed)'}")
    if abs(bridge.residual) > BRIDGE_TOLERANCE:
        print("the bridge does not reach the covenant calculator's PTI", file=sys.stderr)
        return _evidence(args, "credit bridge", EXIT_QA_FAILED, {"adjusted": a, "covenant_bridge": bridge})
    return _evidence(args, "credit bridge", 0, {"adjusted": a, "covenant_bridge": bridge})


BRIDGE_TOLERANCE = 0.0005  # $ millions: both sides come from the same filings in whole thousands


LEASE_HEADING = ("Lease-adjusted, history only (operating leases added to debt and EBITDA as reported; "
                 "finance leases are already in reported debt, D&A and net interest; "
                 "CFO is after operating lease payments):")  # fmt: skip


CFADS_ROWS = (
    ("CFO", "cfo"), ("+ cash interest included in CFO", "interest"), ("+ capex", "capex"),
    ("= corporate CFADS", "cfads"), ("cash interest", "interest"), ("+ gross scheduled principal", "principal"),
    ("= debt service", "debt_service"),
)  # fmt: skip
CFADS_MEMO = (
    ("long-term debt issued", "ltd_issued"), ("long-term debt repaid", "ltd_repaid"),
    ("opening short-term debt (history; rolls)", "opening_short_term_debt"),
    ("refinanced or rolled (modelled)", "refinanced_or_rolled"),
    ("principal not refinanced (modelled)", "not_refinanced"),
)  # fmt: skip


def credit_cfads_report(args: argparse.Namespace) -> int:
    """Read-only: corporate CFADS, debt service and DSCR on the approved history and, from a matching verified run,
    the forecast years, labelled modelled (M3 increment 2, slice 2d-i; D-071)."""
    if not args.db.exists():
        print(f"{args.db} not found; run `aegis build ...` first", file=sys.stderr)
        return EXIT_NOT_FOUND
    policy = credit_metrics.read_policy(args.policy)
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        h = model_history.load_history(con, args.cik, args.as_of, args.windows)
        rows = list(credit_cfads.history_years(con, h, policy))
    finally:
        con.close()
    run_root = args.run or args.run_root or _default_out(args)
    notes = []
    if run_root is None:
        notes.append(f"forecast not shown: no ticker for CIK {args.cik} in {args.ingest_config}; pass --run-root")
    else:
        try:
            rows += credit_cfads.forecast_years(_resolve_run(args, run_root), policy)
        except (OSError, ValueError, KeyError) as exc:
            if args.run:  # a run asked for by name is never dropped silently (D-082)
                print(f"no forecast: {exc}", file=sys.stderr)
                return EXIT_NOT_FOUND
            notes.append(f"forecast not shown: {exc}")
    (dscr,) = credit_cfads.cfads_policy(policy)
    num = lambda v: "n.a." if v is None else f"{v:,.1f}"  # noqa: E731
    print(f"Corporate CFADS and debt service for CIK {args.cik} as of {args.as_of}, $ millions "
          f"({credit_cfads.LABEL}; DSCR is gross, before refinancing)")  # fmt: skip
    for basis in dict.fromkeys(r.basis for r in rows):
        ys = [r.fiscal_year for r in rows if r.basis == basis]
        print(f"  FY{ys[0]}-FY{ys[-1]}: {basis}")
    cols = [f"FY{r.fiscal_year}" for r in rows]
    body = [[label] + [num(getattr(r, key)) for r in rows] for label, key in CFADS_ROWS]
    body.append([dscr.label] + [_metric_cell(r.dscr) for r in rows])
    body.append(["memo (not in the ratio):"] + [""] * len(rows))
    body += [[f"  {label}", *(num(r.memo[key]) if key in r.memo else "" for r in rows)] for label, key in CFADS_MEMO]
    with pd.option_context("display.width", 260):
        print(pd.DataFrame(body, columns=["line", *cols]).to_string(index=False))
    for r in rows:
        if r.basis == credit_metrics.HISTORY:
            print(f"FY{r.fiscal_year} principal: {r.source}")
    for r in rows:
        for n in r.notes:
            print(n)
    for n in notes:
        print(n)
    print("history: cash interest is interest paid (supplemental, net of capitalized interest); principal is the "
          "long-term debt the prior 10-K's maturity schedule shows as due within twelve months (finance leases and "
          "short-term borrowings are outside it)")  # fmt: skip
    if any(r.basis != credit_metrics.HISTORY for r in rows):
        print(f"modelled: cash interest is {credit_cfads.INTEREST_PROXY}; principal is the engine's gross principal "
              "due, which also counts bank borrowings, commercial paper and revolver amounts when due (a broader "
              "scope than history)")  # fmt: skip
    print("n.m.: not meaningful (zero or negative denominator); n.a.: not available (an input not reported)")
    return _evidence(args, "credit cfads", 0, {"years": rows})


def credit_ladder_report(args: argparse.Namespace) -> int:
    """Read-only: the debt maturity ladder and dated liquidity at the latest balance-sheet date available at the
    cutoff (M3 increment 2, slice 2d-ii; D-072). Exits as a QA failure if a tie-out fails."""
    if not args.db.exists():
        print(f"{args.db} not found; run `aegis build ...` first", file=sys.stderr)
        return EXIT_NOT_FOUND
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        h = model_history.load_history(con, args.cik, args.as_of, args.windows)
        lad = credit_maturities.ladder(con, args.cik, args.as_of, h.period_end[h.years[-1]], str(args.instruments))
    except ValueError as exc:
        print(f"no ladder: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    finally:
        con.close()
    m = lambda usd: "n.a." if usd is None else f"{float(usd / credit_maturities.MILLION):,.1f}"  # noqa: E731
    print(f"Debt maturity ladder for CIK {args.cik} at {lad.as_of} ({lad.form} {lad.accession}, the latest "
          f"balance-sheet date available at {args.as_of}); principal, $ millions")  # fmt: skip
    for b in lad.buckets:
        print(f"  {b.label:<24}{m(b.principal):>12}  {', '.join(b.instruments) or '-'}")
    print(f"  {'notes and debentures':<24}{m(lad.funded):>12}")
    print("  short-term borrowings (no dated maturity; they roll):")
    for description, amount in lad.short_term:
        print(f"    {description[:60]:<60}{m(amount):>12}")
    print("  memo (not in the ladder):")
    for description, amount in lad.memo:
        print(f"    {description[:60]:<60}{m(amount):>12}")
    print(f"Liquidity at {lad.as_of}, $ millions")
    for label, value in (
        ("cash and cash equivalents (balance sheet)", lad.cash),
        (f"revolver gross commitment (expires {lad.expiry or 'n.a.'})", lad.commitment),
        ("less commercial paper outstanding (uses the revolver's backstop)", lad.cp),
        (f"less revolver draws ({lad.draws_label})", lad.draws),
        (f"= {credit_maturities.HEADROOM}", lad.headroom),
    ):
        print(f"  {label:<84}{m(value):>10}")
    print("Checks")
    for c in lad.ties:
        print(f"  {lad.as_of} {c.name}: {c.status} ({c.detail})")
    if lad.year_end:
        d, accession, checks = lad.year_end
        print(f"  {d} instruments against the tagged maturity schedule in {accession}:")
        for c in checks:
            print(f"    {c.name}: {c.status} ({c.detail})")
    else:
        print("  no 10-K snapshot available at the cutoff to compare with a tagged maturity schedule")
    print("No cumulative funding coverage here: `aegis liquidity quarterly` places the rest of the fiscal year and the "
          "facility's expiry on dates (D-077)")  # fmt: skip
    return _evidence(args, "credit ladder", 0 if lad.passed else EXIT_QA_FAILED, {"ladder": lad})


def credit_ltm_report(args: argparse.Namespace) -> int:
    """Read-only: the six reported credit ratios over the last twelve months at an approved quarter end, and the
    bridge from LTM EBITDA to the Section 5.03 PTI (M3 increment 2, slice 2e; D-073). Exits as a QA failure, with
    the ratios withheld, if a check fails."""
    if not args.db.exists():
        print(f"{args.db} not found; run `aegis build ...` first", file=sys.stderr)
        return EXIT_NOT_FOUND
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        end = args.test_date or credit_ltm.latest_quarter(con, args.cik, args.as_of)
        r = credit_ltm.ltm(con, args.cik, end, args.as_of, args.inputs, annual_path=args.windows,
                           policy=credit_metrics.read_policy(args.policy))  # fmt: skip
    except ValueError as exc:
        print(f"no LTM figures: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    finally:
        con.close()
    print(f"{r.label} for CIK {args.cik}, from filings available at {args.as_of}; $ millions")
    for c in r.four_quarters.columns:
        print(f"  {c.label:<16}{c.accession}  {c.start} to {c.end}")
    print("  LTM = the fiscal year + the year to date - the comparative year to date" if len(
        r.four_quarters.columns) == 3 else "  LTM = the fiscal year (the test date is a fiscal year end)")  # fmt: skip
    print("Components")
    for name in credit_metrics.REPORTED:
        print(f"  {name:<14}{r.components[name]:>12,.3f}")
    paid = r.amounts.get("interest_paid")
    print(f"  memo: interest paid {'n.a.' if paid is None else format(float(paid / credit_ltm.MILLION), ',.3f')} "
          f"(cash); debt and cash from the balance sheet at {r.test_date}")  # fmt: skip
    print(f"Ratios ({r.label})")
    for m, v in zip(credit_metrics.read_policy(args.policy), r.ratios, strict=True):
        cell = "withheld" if v.note == credit_ltm.WITHHELD else _metric_cell(v)
        print(f"  {m.label:<44}{cell:>14}")
    print("  n.a.: no approved quarterly lease, segment or maturity-schedule inputs (lease-adjusted, Aegis-adjusted, "
          "CFADS)")  # fmt: skip
    print(f"Bridge to the Section 5.03 numerator (PTI) at {r.test_date}")
    for name, value in r.bridge:
        print(f"  {name:<72}{float(value / credit_ltm.MILLION):>12,.3f}")
    cov = r.covenant
    print(f"  the covenant calculator's PTI {float(cov.pti_usd / credit_ltm.MILLION):,.3f}; status: {cov.label}; "
          f"ratio {'n.a.' if cov.ratio is None else format(float(cov.ratio), '.2f') + 'x'}; compliance: "
          f"{cov.compliance or 'none (not reviewed)'}")  # fmt: skip
    print("Checks")
    for c in r.checks:
        residual = "" if c.residual is None else f" residual {c.residual:,.3f}"
        print(f"  {c.name} ({c.column}): {c.status}{residual}{' - ' + c.detail if c.detail else ''}")
    if r.failed:
        print("a check fails, so the LTM ratios are withheld", file=sys.stderr)
        return EXIT_QA_FAILED
    return _evidence(args, "credit ltm", 0, {"ltm": r})


def liquidity_seasonality_report(args: argparse.Namespace) -> int:
    """Read-only: each allocated line's quarterly shares over the latest complete fiscal years, the basis checks, the
    proposed mean shares and the curated table's approval (M3 increment 3, slice 3a; D-074). Exits as a QA failure if
    the curated table differs from what the filings give."""
    if not args.db.exists():
        print(f"{args.db} not found; run `aegis build ...` first", file=sys.stderr)
        return EXIT_NOT_FOUND
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        s = treasury_seasonality.seasonality(con, args.cik, args.as_of, args.years)
    except ValueError as exc:
        print(f"no seasonality: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    finally:
        con.close()
    m = treasury_seasonality.MILLION
    first, last = s.fiscal_years[0][0], s.fiscal_years[-1][0]
    print(f"Quarterly shares for CIK {args.cik} from filings available at {args.as_of}: FY{first}-FY{last}, "
          "first-reported year-to-date differences (Q4 = the 10-K year - nine months)")  # fmt: skip
    for p in s.proposals:
        print(f"\n{p.line:<21}" + "".join(f"{q:>9}" for q in ("Q1", "Q2", "Q3", "Q4")))
        for ly in (ly for ly in s.line_years if ly.line == p.line):
            unchecked = sorted({f"{r.line} {r.column}" for r in ly.readings if r.status == "unchecked"})
            note = ("  excluded: " + ly.excluded) if ly.shares is None else (
                "  unchecked: " + ", ".join(unchecked) if unchecked else "")  # fmt: skip
            cells = "".join(f"{x:>9.3f}" for x in ly.shares) if ly.shares else " " * 36
            print(f"  FY{ly.fiscal_year:<17}{cells}{note}")
        print(f"  {'mean (proposed)':<19}" + "".join(f"{x:>9.3f}" for x in p.shares))
        print(f"  {'low':<19}" + "".join(f"{x:>9.3f}" for x in p.low))
        print(f"  {'high':<19}" + "".join(f"{x:>9.3f}" for x in p.high))
    if args.detail is not None:
        print(f"\nHand-check detail, FY{args.detail} ($ millions, first report, concept-map sign)")
        for ly in (ly for ly in s.line_years if ly.fiscal_year == args.detail):
            for r in ly.readings:
                print(f"  {ly.line:<20}{r.line:<14}{r.column:<4}{r.start} to {r.end}  {r.accession}"
                      f"{float(r.value / m) + 0.0:>12,.3f}  basis {r.status}")  # fmt: skip
            if ly.quarters:
                print(f"  {ly.line:<20}quarters" + "".join(f"{float(x / m) + 0.0:>12,.3f}" for x in ly.quarters))
    readings = [r for ly in s.line_years for r in ly.readings]
    counts = {k: sum(r.status == k for r in readings) for k in ("pass", "unchecked", "fail")}
    print(f"\nBasis checks (first report against the latest available): {counts['pass']} pass, "
          f"{counts['unchecked']} unchecked (no later report), {counts['fail']} restated")  # fmt: skip
    try:
        table = [r for r in treasury_seasonality.read_table(args.table) if r.cik == args.cik]
    except (OSError, ValueError) as exc:
        print(f"the curated table cannot be read: {exc}", file=sys.stderr)
        return EXIT_QA_FAILED
    proposed = {r["line"]: r for r in treasury_seasonality.proposal_rows(s)}
    differ = [r.line for r in table if r.line not in treasury_seasonality.JUDGMENT and (r.line not in proposed
              or tuple(str(x) for x in r.shares) != tuple(proposed[r.line][f"q{i}"] for i in range(1, 5)))]  # fmt: skip
    absent = [line for line in proposed if line not in {r.line for r in table}]
    used = [r for r in table if r.line in treasury_seasonality.ALLOCATED]
    approved = [r.line for r in used if r.approved]
    pending = [r.line for r in used if not r.approved]
    replaced = [f"{old} (replaced by {' and '.join(new)})" for old, new in treasury_seasonality.SUPERSEDED.items()
                if all(n in {r.line for r in table} for n in new)]  # fmt: skip
    status = "; ".join(x for x in (f"approved: {', '.join(approved)}" if approved else "",
                                   f"awaiting Guohuan's approval (H9, LL7): {', '.join(pending)}" if pending else "")
                       if x)  # fmt: skip
    print(f"Curated table {args.table}: " + ("matches the filings" if not differ and not absent
          else f"differs for {', '.join(differ + absent)}") + f"; {status}")  # fmt: skip
    if replaced:
        print(f"  not used: {'; '.join(replaced)}; judgment rows: {treasury_seasonality.JUDGMENT_SOURCE}")
    return EXIT_QA_FAILED if differ or absent else 0


def liquidity_quarterly_report(args: argparse.Namespace) -> int:
    """Read-only: the verified base run's annual cash flows allocated to quarters from the latest verified position,
    with interest and the revolver recomputed through dated checkpoints; the first funding gap, the peak draw and the
    refinancing need (M3 increment 3, slice 3b-i; D-077). A gap is a finding (exit 0); failed checks or an unapproved
    seasonality table exit as a QA failure."""
    if not args.db.exists():
        print(f"{args.db} not found; run `aegis build ...` first", file=sys.stderr)
        return EXIT_NOT_FOUND
    try:
        treasury_seasonality.require_approved(treasury_seasonality.read_table(args.table), args.cik)
    except (OSError, ValueError) as exc:
        print(f"no schedule: the seasonality table cannot be used: {exc}", file=sys.stderr)
        return EXIT_QA_FAILED
    run_root = args.run or args.run_root or _default_out(args)
    if run_root is None:
        print(f"no ticker for CIK {args.cik} in {args.ingest_config}; pass --run-root", file=sys.stderr)
        return EXIT_NOT_FOUND
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        s = treasury_liquidity.schedule(con, args.cik, args.as_of, _resolve_run(args, run_root), args.table,
                                        str(args.instruments))  # fmt: skip
    except (OSError, ValueError, KeyError) as exc:
        print(f"no schedule: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    finally:
        con.close()
    print(f"Quarterly liquidity for CIK {args.cik} at {args.as_of}: {s.label}")
    print(f"  opens from the {s.as_of} position ({s.accession}); {treasury_liquidity.QUARTER_DATES}; flows accrue "
          f"evenly by day within each quarter; minimum cash {s.min_cash:,.1f}; $ millions")  # fmt: skip
    heads = ("CFO bi", "capex", "divs", "buyb prog", "buyb offs", "interest", "cash", "revolver", "CP", "bank")
    print(f"\n  {'quarter':<18}" + "".join(f"{h:>10}" for h in heads))
    for q in s.quarters:
        cells = [*(q.flows[k] for k in treasury_liquidity.LINES), -q.interest, q.cash_end, q.draws_end, q.cp_end,
                 q.bank_end]  # fmt: skip
        print(f"  {q.label:<18}" + "".join(f"{x + 0.0:>10,.1f}" for x in cells))
    print("  (the stub's repurchases are the year's remainder, shown under program purchases)")
    print(f"\nCheckpoints\n  {'date':<12}{'event':<42}{'cash pre':>10}{'draw':>10}{'drawn':>10}{'undrawn':>10}"
          f"{'cash':>10}")  # fmt: skip
    for c in s.checkpoints:
        print(f"  {c.when!s:<12}{c.event:<42}" + "".join(f"{round(x, 6) + 0.0:>10,.1f}" for x in (
            c.cash_before, c.draw, c.draws, c.capacity_left, c.cash_after)))  # fmt: skip
    print("\nPrincipal due (refinancing need = the part not refinanced, less cash above the minimum and undrawn "
          "capacity, floored at zero)")  # fmt: skip
    for p in s.payments:
        print(f"  {p.when!s:<12}{p.instrument:<42}gross {p.gross:>9,.1f}  refinanced {p.refinanced:>9,.1f}  "
              f"need {p.residual_need:>9,.1f}")  # fmt: skip
    gap = s.first_gap
    peak = s.peak_draw
    short = next((c for c in s.checkpoints if c.shortfall > 0), None)
    print("\nFirst funding gap: " + (f"{gap.gap:,.1f} at {gap.when} ({gap.event})" if gap else "none"))
    print(f"Peak revolver draw: {peak.draws:,.1f} at {peak.when} ({peak.event})")
    print("Refinancing need: " + ("; ".join(f"{p.residual_need:,.1f} at {p.when} ({p.instrument})" for p in s.payments
                                           if p.residual_need > 0) or "none"))  # fmt: skip
    print("Minimum-cash shortfall (apart from the gap): " + (f"first {short.shortfall:,.1f} at {short.when}"
                                                              if short else "none"))  # fmt: skip
    if s.flags:
        print("Flags")
        for f in s.flags:
            print(f"  {f.line}: {f.detail}")
    cmp_ = treasury_liquidity.compare(s)
    print("\nYear ends against the annual run (explained, not forced; D-078)")
    names = {"cash": "cash", "revolver": "revolver draws", "cp": "commercial paper", "bank": "bank borrowings",
             "notes": "notes (principal)", "net": "net position (cash less principal)"}  # fmt: skip
    interest_names = {"notes": "interest on notes", "short_term": "interest, short-term",
                      "cash_income": "interest income on cash", "total": "interest paid"}  # fmt: skip
    for y in cmp_.years:
        print(f"  FY{y.fiscal_year:<38}{'quarterly':>12}{'annual':>12}{'difference':>12}")
        rows = [(names[k], *y.balances[k]) for k in names]
        rows += [(interest_names[k], *y.interest[k]) for k in interest_names]
        for name, q, a in rows:
            cells = f"{'n.s.':>12}{a:>12,.1f}{'':>12}" if q is None else f"{q:>12,.1f}{a:>12,.1f}{q - a + 0.0:>12,.1f}"
            print(f"    {name:<36}{cells}")
        diff = y.balances["net"][0] - y.balances["net"][1]
        print(f"    net-position difference {diff:,.1f} = {y.bridge[0][0]} {y.bridge[0][1]:,.1f} + {y.bridge[1][0]} "
              f"{y.bridge[1][1]:,.1f}; residual {round(y.residual, 6) + 0.0:,.4f}")  # fmt: skip
    print("  FY2026's quarterly interest is the year-to-date interest paid (not split by class, n.s.) plus the stub. "
          "Notes, CP and bank differences are the debt mix at the snapshot carried by the run's own refinancing "
          "rules; the revolver and cash absorb the rest (the valve).")  # fmt: skip
    print("Checks")
    for c in (*s.checks, *cmp_.checks):
        print(f"  {c.name}: {c.status} - {c.detail}")
    print("Modelled estimate, not a forecast of Hershey's treasury.")
    return _evidence(
        args, "liquidity quarterly", 0 if s.passed and cmp_.passed else EXIT_QA_FAILED, {"schedule": s, "compare": cmp_}
    )


def liquidity_covenant_report(args: argparse.Namespace) -> int:
    """Read-only: Section 5.03 over the four quarters to each forecast quarter end of the quarterly schedule, a
    modelled estimate (M3 increment 3, slice 3c; D-079). A modelled breach is a finding (exit 0); failed schedule
    checks or an unapproved seasonality table exit as a QA failure."""
    if not args.db.exists():
        print(f"{args.db} not found; run `aegis build ...` first", file=sys.stderr)
        return EXIT_NOT_FOUND
    try:
        treasury_seasonality.require_approved(treasury_seasonality.read_table(args.table), args.cik)
    except (OSError, ValueError) as exc:
        print(f"no coverage: the seasonality table cannot be used: {exc}", file=sys.stderr)
        return EXIT_QA_FAILED
    run_root = args.run or args.run_root or _default_out(args)
    if run_root is None:
        print(f"no ticker for CIK {args.cik} in {args.ingest_config}; pass --run-root", file=sys.stderr)
        return EXIT_NOT_FOUND
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        s = treasury_liquidity.schedule(con, args.cik, args.as_of, _resolve_run(args, run_root), args.table,
                                        str(args.instruments))  # fmt: skip
        c = treasury_coverage.coverage(con, args.cik, s, args.adjustments)
    except (OSError, ValueError, KeyError) as exc:
        print(f"no coverage: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    finally:
        con.close()
    a = c.actual
    m = treasury_liquidity.MILLION
    print(f"Section 5.03 over rolling four quarters for CIK {args.cik} at {args.as_of}: {c.label}")
    print(f"  PTI >= {treasury_coverage.THRESHOLD:.1f} x CIE ({credit_covenants.SOURCE}); $ millions")
    print(f"  four quarters to {a.test_date} (actual, covenant calculator): PTI {float(a.pti_usd / m):,.1f}, CIE "
          f"{float(a.cie_usd / m):,.1f}, ratio {float(a.ratio):.2f}; {a.label}"
          + (f", {a.compliance}" if a.compliance else ""))  # fmt: skip
    print(f"\n  {'quarter':<22}{'end':<12}{'basis':<10}{'PTI':>10}{'CIE':>10}")
    for b in c.blocks:
        print(f"  {b.label:<22}{b.end!s:<12}{b.kind:<10}{b.pti:>10,.1f}{b.cie:>10,.1f}")
    heads = f"{'PTI':>10}{'CIE':>10}{'ratio':>8}{'headroom':>11}{'PTI could fall':>16}  outcome"
    print(f"\n  {'four quarters to':<18}{heads}")
    for w in c.windows:
        ratio = "n.a." if w.ratio is None else f"{w.ratio:.2f}"
        head = "n.a." if w.headroom is None else f"{w.headroom:,.1f}"
        fall = "" if w.decline is None else f"{w.decline:.1%}"
        print(f"  {w.end!s:<18}{w.pti:>10,.1f}{w.cie:>10,.1f}{ratio:>8}{head:>11}{fall:>16}  {w.outcome} (modelled)")
    t = c.tightest
    print(f"\nTightest window: four quarters to {t.end}, ratio "
          + ("n.a." if t.ratio is None else f"{t.ratio:.2f}") + f" ({t.outcome}, modelled)")  # fmt: skip
    stub = next(b for b in c.blocks if b.kind == "stub")
    fy_pti = sum(b.pti for b in c.blocks if b.kind in ("actual", "stub"))
    print(f"  the stub's PTI {stub.pti:,.1f} is {stub.pti / fy_pti:.1%} of the run's FY{stub.end.year} PTI "
          f"{fy_pti:,.1f} (the run's year less the actual nine months); later years split evenly by quarter "
          f"(D-079); capitalized interest {c.capitalized_per_quarter:,.2f} a quarter, held at the last four "
          "quarters")  # fmt: skip
    print("Modelled estimate, not a compliance conclusion and not the lenders' view.")
    return _evidence(args, "liquidity covenant", 0 if s.passed else EXIT_QA_FAILED, {"coverage": c})


def liquidity_headroom_report(args: argparse.Namespace) -> int:
    """Read-only: the verified base run beside one or more named kept runs, one row per headroom measure, each
    through the tools already built (M3 increment 4, slice 4b-ii; D-083). Failed schedule checks in any column or an
    unapproved seasonality table exit as a QA failure; a refused run is an error."""
    if not args.db.exists():
        print(f"{args.db} not found; run `aegis build ...` first", file=sys.stderr)
        return EXIT_NOT_FOUND
    try:
        treasury_seasonality.require_approved(treasury_seasonality.read_table(args.table), args.cik)
    except (OSError, ValueError) as exc:
        print(f"no headroom table: the seasonality table cannot be used: {exc}", file=sys.stderr)
        return EXIT_QA_FAILED
    run_root = args.run_root or _default_out(args)
    if run_root is None:
        print(f"no ticker for CIK {args.cik} in {args.ingest_config}; pass --run-root", file=sys.stderr)
        return EXIT_NOT_FOUND
    policy = credit_metrics.read_policy(args.policy)
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        bundles = [_used(args, credit_metrics.resolve_run(run_root, args.cik, args.as_of))]
        bundles += [_used(args, credit_metrics.resolve_named_run(f, args.cik, args.as_of)) for f in args.run]
        cols = [treasury_headroom.column(con, args.cik, args.as_of, b, args.table, str(args.instruments),
                                         args.adjustments, policy) for b in bundles]  # fmt: skip
    except (OSError, ValueError, KeyError) as exc:
        print(f"no headroom table: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    finally:
        con.close()
    base, others = cols[0], cols[1:]
    print(f"Headroom for CIK {args.cik} at {args.as_of}: the verified base run beside named kept runs (D-083); "
          "modelled estimates, not forecasts or compliance conclusions")  # fmt: skip
    for c in cols:
        print(f"  {c.scenario}: {c.basis}")

    def num(key: str, v: float | None, sign: str = "") -> str:
        return "none" if v is None else f"{v:{sign},.2f}" if key in treasury_headroom.RATIOS else f"{v:{sign},.1f}"

    heads = [base.scenario] + [x for c in others for x in (c.scenario, f"change ({c.scenario})")]
    widths = [max(20, len(h) + 2) for h in heads]  # a long run name never runs into the next column (D-084)
    print(f"\n  {'measure':<48}" + "".join(f"{h:>{w}}" for h, w in zip(heads, widths, strict=True)))
    for key, label in treasury_headroom.ROWS:
        cells = [num(key, base.get(key).value)]
        for c in others:
            d = treasury_headroom.change(base.get(key), c.get(key))
            gone = "see dates" if key in treasury_headroom.NO_CHANGE else "n.a."
            cells += [num(key, c.get(key).value), gone if d is None else num(key, d, "+")]
        print(f"  {label:<48}" + "".join(f"{x:>{w}}" for x, w in zip(cells, widths, strict=True)))
    print("\nWhere each falls")
    for key, label in treasury_headroom.ROWS:
        print(f"  {label}")
        for c in cols:
            print(f"    {c.scenario}: {c.get(key).at or 'none'}")
    print("Liquidity is cash plus undrawn committed revolver capacity. DSCR is gross, before refinancing. A year in "
          "which the revolver expires and is repaid into negative cash shows lower debt, so read leverage beside the "
          "funding gap.")  # fmt: skip
    if any(c.validation != "passed" for c in cols):
        print("A run whose validation failed is review evidence, never validated (D-061).")
    failed = [c.scenario for c in cols if not c.passed]
    if failed:
        print("Schedule checks failed for: " + ", ".join(failed) + "; see `aegis liquidity quarterly`")
    changes = [
        {"scenario": c.scenario, "key": key, "change": treasury_headroom.change(base.get(key), c.get(key))}
        for c in others
        for key, _ in treasury_headroom.ROWS
    ]  # the change columns, for the stress demo (D-121)
    return _evidence(args, "liquidity headroom", 0 if not failed else EXIT_QA_FAILED,
                     {"columns": cols, "changes": changes})  # fmt: skip


def liquidity_refinancing_report(args: argparse.Namespace) -> int:
    """Read-only: the run's refinanced notes at stressed coupons, the added interest and the four-quarter covenant
    ratio at each December 31, and the breakeven spread (M3 increment 4, slice 4d-ii; D-087)."""
    if not args.db.exists():
        print(f"{args.db} not found; run `aegis build ...` first", file=sys.stderr)
        return EXIT_NOT_FOUND
    try:
        treasury_seasonality.require_approved(treasury_seasonality.read_table(args.table), args.cik)
    except (OSError, ValueError) as exc:
        print(f"no refinancing table: the seasonality table cannot be used: {exc}", file=sys.stderr)
        return EXIT_QA_FAILED
    run_root = args.run or args.run_root or _default_out(args)
    if run_root is None:
        print(f"no ticker for CIK {args.cik} in {args.ingest_config}; pass --run-root", file=sys.stderr)
        return EXIT_NOT_FOUND
    spreads = tuple(args.add_bp or treasury_refinancing.SPREADS_BP)
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        s = treasury_liquidity.schedule(con, args.cik, args.as_of, _resolve_run(args, run_root), args.table,
                                        str(args.instruments))  # fmt: skip
        c = treasury_coverage.coverage(con, args.cik, s, args.adjustments)
        notes = treasury_refinancing.refinanced(s)
        years = treasury_refinancing.table(s, c, spreads)
    except (OSError, ValueError, KeyError) as exc:
        print(f"no refinancing table: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    finally:
        con.close()
    print(f"Refinancing at stressed coupons for CIK {args.cik} at {args.as_of}: {c.label}")
    print("  the run refinances (principal $m at the run's coupon):")
    for r in notes:
        print(f"    {r.when}  {r.instrument:<28}{r.principal:>9,.1f} at {r.coupon:.2%}")
    heads = ["exposure", "run int.", "PTI", "CIE", "ratio"] + [
        x for bp in spreads for x in (f"+{bp}bp int.", f"+{bp}bp ratio")
    ]
    print(f"\n  {'year':<8}" + "".join(f"{h:>14}" for h in heads) + f"{'breakeven':>14}")
    for y in years:
        ratio = lambda v: "n.a." if v is None else f"{v:.2f}"  # noqa: E731
        cells = [f"{y.exposure:,.1f}", f"{y.run_interest:,.1f}", f"{y.pti:,.1f}", f"{y.cie:,.1f}", ratio(y.ratio())]
        cells += [x for bp in spreads for x in (f"{y.added[bp]:,.1f}", ratio(y.ratio(bp)))]
        be = y.breakeven_bp
        cells.append("none" if be is None else f"+{be / 100:,.1f} pts" if be > 0 else "fails already")
        print(f"  FY{y.fiscal_year:<6}" + "".join(f"{x:>14}" for x in cells))
    print("Exposure is refinanced principal times the part of the year outstanding ($m-years). The covenant's PTI "
          "adds net interest back, so a dearer coupon raises only CIE. Breakeven: the spread over the run's coupon, "
          "in percentage points, at which refinancing alone brings the year's ratio to 2.0. Modelled estimate, not a "
          "compliance conclusion.")  # fmt: skip
    return _evidence(
        args,
        "liquidity refinancing",
        0 if s.passed else EXIT_QA_FAILED,
        {"years": years, "refinanced": notes, "spreads_bp": list(spreads)},
    )


def assumptions_freeze(args: argparse.Namespace) -> int:
    """Freeze an approved assumption set: append its content hash to the committed ledger (slice 5a; D-089)."""
    try:
        aset = assumptions.load_toml(args.assumptions)
        row = freezing.freeze(aset, str(args.assumptions), args.frozen_by, args.reason, args.ledger)
    except (OSError, KeyError, ValueError) as exc:
        print(f"not frozen: {exc}", file=sys.stderr)
        return EXIT_QA_FAILED
    print(f"Frozen {row.set_id[:12]} ({row.scenario}, CIK {row.cik}, as of {row.as_of}) at {row.frozen_at} by "
          f"{row.frozen_by}; approved by {row.approved_by}")  # fmt: skip
    print(f"  ledger: {args.ledger}; full hash {row.set_id}")
    print("  editing the file changes its hash: the edited set is not frozen until it is frozen again")
    return 0


def assumptions_status(args: argparse.Namespace) -> int:
    """Read-only: each set file's hash, approval and whether its current content is frozen."""
    try:
        rows = freezing.read_ledger(args.ledger)
    except (OSError, ValueError) as exc:
        print(f"no ledger: {exc}", file=sys.stderr)
        return EXIT_QA_FAILED
    by_id = {r.set_id: r for r in rows}
    print(f"Assumption sets ({len(rows)} frozen in {args.ledger})")
    failed = False
    for path in args.assumptions:
        try:
            aset = assumptions.load_toml(path)
        except (OSError, KeyError, ValueError) as exc:
            print(f"  {path}: does not load: {exc}")
            failed = True
            continue
        r = by_id.get(aset.set_id)
        state = f"frozen {r.frozen_at} by {r.frozen_by}" if r else "not frozen"
        print(f"  {path}: {aset.set_id[:12]} {aset.scenario}, {aset.status}; {state}")
    return EXIT_QA_FAILED if failed else 0


def _money(v) -> str:
    return "" if v is None else f"{v / 1_000_000:,.1f}"


def _write_treasury_inputs(path: Path, rows: list[dict[str, str]]) -> None:
    from aegis.treasury import inputs as tin

    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=tin.CSV_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _rows(args: argparse.Namespace, measures) -> list:
    """The approved issuer-scoped treasury rows (slice 5d-ii; D-161); a ValueError, reported as a refusal, when the
    file is not the approved one."""
    from aegis.treasury import inputs as tin

    path = getattr(args, "issuer_rows", tin.ISSUER_ROWS)
    digest = tin.issuer_rows_sha256(path)
    if digest != tin.APPROVED_ISSUER_ROWS_SHA256:
        raise ValueError(f"the issuer rows {path} (sha256 {digest[:12]}) are not the approved ones "
                         f"({tin.APPROVED_ISSUER_ROWS_SHA256[:12]}); a change needs a new decision")  # fmt: skip
    return tin.read_issuer_rows(path, measures)


def _treasury_universe(args: argparse.Namespace, measures, digest: str, approved: bool, also=None, earlier=None,
                       read=None):  # fmt: skip
    """Judge the universe gate again and extract each counted issuer's latest usable 10-K (LLL1), or an exit code. For
    design v2 nothing is judged: the issuers admitted, and their filings, are the pinned recount's (D-237)."""
    from aegis.treasury import inputs as tin
    from aegis.universe import admit

    v2 = getattr(args, "design", "v1") == "v2"

    if not approved:
        print(f"refused: the concept map {args.map} (sha256 {digest[:12]}) is not the approved map "
              f"({tin.APPROVED_MAP_SHA256[:12]}, LLL4)", file=sys.stderr)  # fmt: skip
        return EXIT_QA_FAILED, None
    if args.as_of > universe_rank.CUTOFF:
        print(f"refused: {args.as_of} is after the universe cutoff {universe_rank.CUTOFF}; later filings are not in "
              "the snapshot", file=sys.stderr)  # fmt: skip
        return EXIT_NOT_FOUND, None
    try:
        if v2:
            outcome = _v2_issuers(args)
        else:
            universe_filings.require_approved(args.ranked, args.approvals)
            ranked = universe_filings.read_ranked(args.ranked)
        if problems := xbrl_taxonomy.verify(args.cache, args.manifest):
            print(f"taxonomy snapshot does not match its manifest ({len(problems)} problems)", file=sys.stderr)
            return EXIT_QA_FAILED, None
        if v2:
            places = [(a.position, a.cik, a.name, list(a.zips)) for a in outcome[1]]
        else:
            outcome = admit.judge(ranked, args.raw, args.cache, args.manifest, admit.read_defects(args.defects),
                                  reviews=admit.read_reviews(args.reviews))  # fmt: skip
            if outcome.status != "met":
                print(f"refused: the universe condition is not met ({outcome.message})", file=sys.stderr)
                return EXIT_QA_FAILED, None
            judged = {int(j.place["cik"]): j for j in outcome.judged}
            places = [(r.position, r.candidate.cik, " ".join(judged[r.candidate.cik].place["name"].split()),
                       [y.zip for y in judged[r.candidate.cik].issuer.years])
                      for r in sorted(outcome.counted, key=lambda r: r.position)]  # fmt: skip
        results = []
        for position, cik, name, zips in places:
            ten_ks = universe_filings.issuer_ten_ks(cik, args.raw)
            choice = tin.choose(cik, name, zips, ten_ks, args.as_of)
            if choice.zip is None:
                results.append((position, choice, None))
                continue
            filing = xbrl_filing.load_zip(choice.zip, args.cache, args.manifest)
            if read is not None:
                read.append(choice)
            got = tin.extract(
                filing,
                measures,
                cik=cik,
                accession=choice.accession,
                map_digest=digest,
                issuer_rows=_rows(args, measures),
            )
            if also is not None:
                also(cik, filing, got)
            if earlier is not None:  # the gate's other 10-Ks usable at the as-of date, newest first (PPP1)
                earlier[cik], rest = [], [z for z in zips if z != choice.zip]
                while rest and (before := tin.choose(cik, name, rest, ten_ks, args.as_of)).zip is not None:
                    earlier[cik].append(tin.extract(xbrl_filing.load_zip(before.zip, args.cache, args.manifest),
                                                    measures, cik=cik, accession=before.accession,
                                                    map_digest=digest, issuer_rows=_rows(args, measures)))  # fmt: skip
                    if read is not None:
                        read.append(before)
                    rest = [z for z in rest if z != before.zip]
            results.append((position, choice, got))
    except (OSError, ValueError, xbrl_filing.FilingRefused) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND, None
    return outcome, results


def treasury_inputs_report(args: argparse.Namespace) -> int:
    """Treasury inputs from each counted issuer's latest usable 10-K, or from one zip (slice 4a; KKK, LLL; D-149)."""
    from aegis.treasury import inputs as tin
    from aegis.universe import admit

    try:
        measures = tin.read_map(args.map)
    except (OSError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    digest = tin.map_sha256(args.map)
    approved = digest == tin.APPROVED_MAP_SHA256
    said = "approved" if approved else "NOT the approved map"
    if args.zip:
        try:
            got = tin.extract(xbrl_filing.load_zip(args.zip, args.cache, args.manifest), measures, cik=args.cik,
                              accession=admit.accession_of(args.zip), map_digest=digest,
                              issuer_rows=_rows(args, measures))  # fmt: skip
        except (OSError, ValueError, xbrl_filing.FilingRefused) as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return EXIT_NOT_FOUND
        print(f"{args.zip.name}: entity {got.entity}, fiscal year end {got.fiscal_year_end}; map {digest[:12]} "
              f"({said}{'' if approved else ': a reference check only'})")  # fmt: skip
        for problem in got.problems:
            print(f"  problem: {problem}")
        for v in got.values:
            if v.offset == 0 or (v.offset == -1 and v.start is None):
                print(f"  {v.measure:<37} {v.end} {v.status:<15} {_money(v.value):>10}  {v.concept[8:]:<45} "
                      f"{v.caption[:40]}")  # fmt: skip
        code = 0
        if args.reconcile:
            checked = tin.reconcile(got, args.reconcile, int(got.entity))
            differs = [(v, s) for v, s in checked if s.startswith("differs")]
            absent = [(v, s) for v, s in checked if s == "not in M1"]
            print(f"M1 reconciliation: {len(checked) - len(differs) - len(absent)} of {len(checked)} usable values "
                  f"match; {len(differs)} differ; {len(absent)} not in M1")  # fmt: skip
            for v, s in differs + absent:
                print(f"  {v.measure} {v.end}: {s}")
            code = EXIT_QA_FAILED if differs else 0
        if args.write:
            choice = tin.Choice(int(got.entity or 0), args.zip.name, args.zip, got.accession)
            _write_treasury_inputs(args.write, tin.csv_rows(choice, got, args.as_of))
        return code
    outcome, results = _treasury_universe(args, measures, digest, approved)
    if results is None:
        return outcome
    deadline = market_calendar.cutoff_at(args.as_of)
    print(f"treasury inputs as of {args.as_of} (the last close on or before it: {deadline:%Y-%m-%d %H:%M} UTC); "
          f"map {digest[:12]} ({said})")  # fmt: skip
    if args.as_of < universe_rank.CUTOFF:
        print(
            f"  note: the issuers are those the gate counts at the cutoff {universe_rank.CUTOFF}, not at {args.as_of}"
        )
    print(f"the universe gate, judged again: {len(outcome.counted)} issuers count\n")
    print(f"{'pos':>3}  {'CIK':>8}  {'issuer':<32} {'FY end':<10}  {'10-K':<20}  {'usable from (UTC)':<16}  stale")
    for pos, choice, got in results:
        if got is None:
            print(f"{pos:>3}  {choice.cik:>8}  {choice.name[:32]:<32} no 10-K: {choice.why}")
            continue
        stale = tin.staleness_days(got.fiscal_year_end, args.as_of)
        print(f"{pos:>3}  {choice.cik:>8}  {choice.name[:32]:<32} {got.fiscal_year_end}  {choice.accession}  "
              f"{choice.usable_from:%Y-%m-%d %H:%M}  {stale}d")  # fmt: skip
        for problem in got.problems:
            print(f"       problem: {problem}")
    extracts = [got for _, _, got in results if got is not None]
    print(f"\ncoverage at each issuer's latest fiscal year ({len(extracts)} issuers):")
    print(f"  {'measure':<37}" + "".join(f"{s[:9]:>10}" for s in tin.STATUSES))
    for name, counts in tin.coverage(extracts, measures).items():
        print(f"  {name:<37}" + "".join(f"{counts.get(s, 0):>10}" for s in tin.STATUSES))
    if args.write:
        rows = [row for _, c, got in results if got for row in tin.csv_rows(c, got, args.as_of)]
        _write_treasury_inputs(args.write, rows)
        print(f"\nwritten: {args.write}")
    return 0


def treasury_funding_report(args: argparse.Namespace) -> int:
    """Cash conversion cycle and the fiscal-year-end no-rollover funding stress (slice 4b; Codex MMM; D-150)."""
    from aegis.treasury import funding as tfu
    from aegis.treasury import inputs as tin
    from aegis.universe import admit

    try:
        measures = tin.read_map(args.map)
    except (OSError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    digest = tin.map_sha256(args.map)
    approved = digest == tin.APPROVED_MAP_SHA256
    if args.zip:
        try:
            got = tin.extract(xbrl_filing.load_zip(args.zip, args.cache, args.manifest), measures, cik=args.cik,
                              accession=admit.accession_of(args.zip), map_digest=digest,
                              issuer_rows=_rows(args, measures))  # fmt: skip
        except (OSError, ValueError, xbrl_filing.FilingRefused) as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return EXIT_NOT_FOUND
        rows = [(None, int(got.entity or 0), f"reference CIK {int(got.entity or 0)}", got)]
        print(f"{args.zip.name}: a reference outside the counted universe; map {digest[:12]} "
              f"({'approved' if approved else 'NOT the approved map'})")  # fmt: skip
    else:
        outcome, results = _treasury_universe(args, measures, digest, approved)
        if results is None:
            return outcome
        rows = [(pos, c.cik, c.name, got) for pos, c, got in results]
        print(f"treasury funding as of {args.as_of}; map {digest[:12]} (approved); "
              f"{len(outcome.counted)} counted issuers")  # fmt: skip
    print(f"a {tfu.STRESS}: each issuer's latest fiscal year as a run rate; $m; modelled estimates from filed "
          "figures, not a rating or advice\n")  # fmt: skip

    def show(x, digits=1, money=True):
        if x.value is None:
            return "n/a"
        mark = "*" if x.proxy else ""
        return (f"{x.value / 1_000_000:,.{digits}f}" if money else f"{x.value:,.{digits}f}") + mark

    print(f"{'pos':>3}  {'issuer':<26} {'FY end':<10} {'days':>5} {'DSO':>6} {'DIO':>6} {'DPO':>6} {'CCC':>7} "
          f"{'DSO-DPO':>8}")  # fmt: skip
    found = []
    for pos, cik, name, got in rows:
        if got is None:
            print(f"{pos or '':>3}  {name[:26]:<26} no 10-K")
            continue
        f = tfu.funding(got)
        found.append((pos, cik, name, got, f))
        print(f"{pos or '':>3}  {name[:26]:<26} {got.fiscal_year_end!s:<10} {tfu.fiscal_days(got) or 'n/a':>5} "
              + " ".join(f"{show(f[k], 1, False):>{w}}" for k, w in
                         (("dso", 6), ("dio", 6), ("dpo", 6), ("ccc", 7), ("dso_less_dpo", 8))))  # fmt: skip
    print(f"\n{'pos':>3}  {'issuer':<26} {'debt 12m':>10} {'capex':>9} {'CFO':>10} {'need pre':>10} "
          f"{'dividends':>10} {'need post':>10} {'cash':>9} {'gap pre':>8} {'gap post':>9} {'cover':>6} "
          f"{'gap post, upper':>15}")  # fmt: skip
    for pos, _, name, _, f in found:
        cover = f["coverage_after"]
        cov = (f"{cover.value:.2f}x" if cover.available else
               ("self" if tfu.self_funded(f, "after") else "n/a"))  # fmt: skip
        print(f"{pos or '':>3}  {name[:26]:<26} {show(f['debt_due_12m']):>10} {show(f['capex']):>9} "
              f"{show(f['cfo']):>10} {show(f['need_before_dividends']):>10} {show(f['dividends']):>10} "
              f"{show(f['need_after_dividends']):>10} {show(f['usable_cash']):>9} {show(f['shortfall_before']):>8} "
              f"{show(f['shortfall_after']):>9} {cov:>6} {show(f['shortfall_after_upper_bound']):>15}")  # fmt: skip
    print("\n* a labelled proxy (DebtCurrent line, common dividends only, or cash including restricted cash); "
          "'self' = run-rate self-funded; the upper-bound gap uses cash including restricted cash and cannot show "
          "that there is no gap; n/a reasons are in the CSV")  # fmt: skip
    if args.write:
        with open(args.write, "w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=tfu.CSV_FIELDS, lineterminator="\n")
            writer.writeheader()
            for _, cik, name, got, f in found:
                writer.writerows(tfu.csv_rows(cik, name, got, f))
        print(f"written: {args.write}")
    return 0


def treasury_rates_report(args: argparse.Namespace) -> int:
    """Interest-rate shocks on debt that reprices or is refinanced within a year (slice 4c; Codex NNN; D-151)."""
    from aegis.treasury import inputs as tin
    from aegis.treasury import rates as tra
    from aegis.universe import admit

    try:
        measures = tin.read_map(args.map)
    except (OSError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    digest = tin.map_sha256(args.map)
    approved = digest == tin.APPROVED_MAP_SHA256
    shares: dict[int, list] = {}
    if args.zip:
        try:
            filing = xbrl_filing.load_zip(args.zip, args.cache, args.manifest)
            got = tin.extract(filing, measures, cik=args.cik, accession=admit.accession_of(args.zip),
                              map_digest=digest, issuer_rows=_rows(args, measures))  # fmt: skip
        except (OSError, ValueError, xbrl_filing.FilingRefused) as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return EXIT_NOT_FOUND
        shares[int(got.entity or 0)] = tra.percentages(filing, got)
        rows = [(None, int(got.entity or 0), f"reference CIK {int(got.entity or 0)}", got)]
        print(f"{args.zip.name}: a reference outside the counted universe; map {digest[:12]} "
              f"({'approved' if approved else 'NOT the approved map'})")  # fmt: skip
    else:

        def keep(cik, filing, got):
            shares[cik] = tra.percentages(filing, got)

        outcome, results = _treasury_universe(args, measures, digest, approved, also=keep)
        if results is None:
            return outcome
        rows = [(pos, c.cik, c.name, got) for pos, c, got in results]
        print(f"treasury rate shocks as of {args.as_of}; map {digest[:12]} (approved); "
              f"{len(outcome.counted)} counted issuers")  # fmt: skip
    print(f"{tra.LABEL}; $m; modelled estimates from filed figures, not a rating or advice")
    print(f"for every issuer: {tra.NOT_MEASURED}\n")

    def show(x, digits=1, money=True, unit=""):
        if x.value is None:
            return "n/a"
        mark = "*" if x.proxy else ""
        return (f"{x.value / 1_000_000:,.{digits}f}" if money else f"{x.value:,.{digits}f}{unit}") + mark

    print(f"{'pos':>3}  {'issuer':<26} {'rollover':>9} {'maturing':>9} {'refinance':>10} {'interest':>9} "
          f"{'+100bp':>7} {'+200bp':>7} {'+300bp':>7} {'-100bp':>7} {'cover':>7} {'@+300':>7} {'cash +300':>9}  "
          "tagged variable-rate share")  # fmt: skip
    found = []
    for pos, cik, name, got in rows:
        if got is None:
            print(f"{pos or '':>3}  {name[:26]:<26} no 10-K")
            continue
        r = tra.rates(got)
        found.append((cik, name, got, r))
        pct = ", ".join(f"{local.replace('PercentageBearingVariableInterestRate', '')} {v:.1%}"
                        for local, v in shares.get(cik, []))  # fmt: skip
        print(f"{pos or '':>3}  {name[:26]:<26} {show(r['rollover']):>9} {show(r['current_maturities']):>9} "
              f"{show(r['refinancing']):>10} {show(r['interest_expense']):>9} "
              + " ".join(f"{show(r[f'change_{b}']):>7}" for b in ("+100bp", "+200bp", "+300bp", "-100bp"))
              + f" {show(r['cover_base'], 1, False, 'x'):>7} {show(r['cover_+300bp'], 1, False, 'x'):>7} "
              f"{show(r['cash_offset_+300bp']):>9}  {pct}")  # fmt: skip
    print(f"\nshock columns: change in annual interest on debt due within twelve months, $m ({tra.PARTIAL}); "
          "cover = operating income / interest; cash +300 = interest income on usable cash at +300bp, full "
          "pass-through, shown apart and not netted; * a labelled proxy (DebtCurrent not split, or interest on debt "
          "only); the tagged shares are information only; n/a reasons are in the CSV")  # fmt: skip
    if args.write:
        with open(args.write, "w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=tra.CSV_FIELDS, lineterminator="\n")
            writer.writeheader()
            for cik, name, got, r in found:
                writer.writerows(tra.csv_rows(cik, name, got, r, shares.get(cik)))
        print(f"written: {args.write}")
    return 0


def treasury_fx_report(args: argparse.Namespace) -> int:
    """Currency translation sensitivity on revenue (slice 4d; Codex OOO; D-152)."""
    from aegis.treasury import fx as tfx
    from aegis.treasury import inputs as tin
    from aegis.universe import admit

    try:
        measures = tin.read_map(args.map)
    except (OSError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    digest = tin.map_sha256(args.map)
    approved = digest == tin.APPROVED_MAP_SHA256
    geos: dict[int, object] = {}
    if args.zip:
        try:
            filing = xbrl_filing.load_zip(args.zip, args.cache, args.manifest)
            got = tin.extract(filing, measures, cik=args.cik, accession=admit.accession_of(args.zip),
                              map_digest=digest, issuer_rows=_rows(args, measures))  # fmt: skip
        except (OSError, ValueError, xbrl_filing.FilingRefused) as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return EXIT_NOT_FOUND
        geos[int(got.entity or 0)] = tfx.geography(filing, got)
        rows = [(None, int(got.entity or 0), f"reference CIK {int(got.entity or 0)}", got)]
        print(f"{args.zip.name}: a reference outside the counted universe; map {digest[:12]} "
              f"({'approved' if approved else 'NOT the approved map'})")  # fmt: skip
    else:

        def keep(cik, filing, got):
            geos[cik] = tfx.geography(filing, got)

        outcome, results = _treasury_universe(args, measures, digest, approved, also=keep)
        if results is None:
            return outcome
        rows = [(pos, c.cik, c.name, got) for pos, c, got in results]
        print(f"treasury FX on revenue as of {args.as_of}; map {digest[:12]} (approved); "
              f"{len(outcome.counted)} counted issuers")  # fmt: skip
    print(f"{tfx.LABEL}; $m; modelled estimates from filed figures, not a rating or advice\n")

    def show(x, kind="money"):
        if x.value is None:
            return "n/a"
        if kind == "pct":
            return f"{x.value:.1%}"
        return f"{x.value / 1_000_000:,.1f}"

    print(f"{'pos':>3}  {'issuer':<26} {'revenue':>10} {'foreign':>10} {'share':>6} {'-10%':>9} {'-20%':>9} "
          f"{'+10%':>9} {'-10% of rev':>11}  source or reason")  # fmt: skip
    found = []
    for pos, cik, name, got in rows:
        if got is None:
            print(f"{pos or '':>3}  {name[:26]:<26} no 10-K")
            continue
        r = tfx.fx(got, geos.get(cik))
        found.append((cik, name, got, r))
        f = r["foreign_revenue"]
        print(f"{pos or '':>3}  {name[:26]:<26} {show(r['revenue']):>10} {show(f):>10} "
              f"{show(r['foreign_share'], 'pct'):>6} {show(r['revenue_change_-10pct']):>9} "
              f"{show(r['revenue_change_-20pct']):>9} {show(r['revenue_change_+10pct']):>9} "
              f"{show(r['revenue_change_share_-10pct'], 'pct'):>11}  {(f.source or f.why)[:90]}")  # fmt: skip
    print("\nmoves are in USD per unit of foreign currency (-10% = the dollar buys 10% more of it); columns -10% to "
          "+10% are the change in revenue, $m, an illustrative proxy; full sources and reasons are in the "
          "CSV")  # fmt: skip
    if args.write:
        with open(args.write, "w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=tfx.CSV_FIELDS, lineterminator="\n")
            writer.writeheader()
            for cik, name, got, r in found:
                writer.writerows(tfx.csv_rows(cik, name, got, r))
        print(f"written: {args.write}")
    return 0


def treasury_leverage_report(args: argparse.Namespace) -> int:
    """Own-history target leverage and debt headroom (slice 4e; Codex PPP; D-153)."""
    from aegis.treasury import inputs as tin
    from aegis.treasury import leverage as tle
    from aegis.universe import admit

    try:
        measures = tin.read_map(args.map)
    except (OSError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    digest = tin.map_sha256(args.map)
    approved = digest == tin.APPROVED_MAP_SHA256
    earlier: dict[int, list] = {}
    if args.zip:
        try:
            got = tin.extract(xbrl_filing.load_zip(args.zip, args.cache, args.manifest), measures, cik=args.cik,
                              accession=admit.accession_of(args.zip), map_digest=digest,
                              issuer_rows=_rows(args, measures))  # fmt: skip
        except (OSError, ValueError, xbrl_filing.FilingRefused) as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return EXIT_NOT_FOUND
        rows = [(None, int(got.entity or 0), f"reference CIK {int(got.entity or 0)}", got)]
        print(f"{args.zip.name}: a reference outside the counted universe; one 10-K verifies one year only, so the "
              "median and grid are suppressed; map "
              f"{digest[:12]} ({'approved' if approved else 'NOT the approved map'})")  # fmt: skip
    else:
        outcome, results = _treasury_universe(args, measures, digest, approved, earlier=earlier)
        if results is None:
            return outcome
        rows = [(pos, c.cik, c.name, got) for pos, c, got in results]
        print(f"treasury target leverage as of {args.as_of}; map {digest[:12]} (approved); "
              f"{len(outcome.counted)} counted issuers")  # fmt: skip
    print(f"{tle.LABEL}; $m\n")

    def show(x, kind="money"):
        if x is None or x.value is None:
            return "n/a"
        mark = "*" if x.proxy else ""
        return (f"{x.value:,.2f}x" if kind == "x" else f"{x.value / 1_000_000:,.1f}") + mark

    print(f"{'pos':>3}  {'issuer':<26} {'ND/EBITDA by year (newest first)':<34} {'median':>8} {'EBITDA':>10} "
          f"{'net debt':>10} {'room -1.0x':>11} {'room +0':>10} {'room +1.0x':>11} {'FCF-div':>10}")  # fmt: skip
    found = []
    for pos, cik, name, got in rows:
        if got is None:
            print(f"{pos or '':>3}  {name[:26]:<26} no 10-K")
            continue
        extracts = [got, *earlier.get(cik, [])]
        lev = tle.leverage(extracts, one_filing=bool(args.zip))
        found.append((cik, name, extracts, lev))
        latest = lev.years[0][1]
        by_year = " ".join(show(y["ratio"], "x") for _, y in lev.years)
        print(f"{pos or '':>3}  {name[:26]:<26} {by_year:<34} {show(lev['median_ratio'], 'x'):>8} "
              f"{show(latest['ebitda']):>10} {show(latest['net_debt']):>10} "
              f"{show(lev['net_debt_headroom_-1.0x']):>11} {show(lev['net_debt_headroom_+0.0x']):>10} "
              f"{show(lev['net_debt_headroom_+1.0x']):>11} "
              f"{show(lev.figures.get('fcf_less_dividends')):>10}")  # fmt: skip
    print("\nroom = signed net-debt headroom = target x latest EBITDA - latest net debt (positive: net debt could rise "
          "that much; negative: it would have to fall; not borrowing capacity) "
          "at the own median -1.0x, +0 and +1.0x (the CSV has -0.5x and +0.5x too); FCF-div = CFO - capex - "
          "dividends, shown apart and never added; * a labelled proxy; n/a reasons are in the CSV")  # fmt: skip
    if args.write:
        with open(args.write, "w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=tle.CSV_FIELDS, lineterminator="\n")
            writer.writeheader()
            for cik, name, extracts, lev in found:
                writer.writerows(tle.csv_rows(cik, name, extracts, lev))
        print(f"written: {args.write}")
    return 0


def _hershey_check(args: argparse.Namespace):
    """Hershey's 10-K treasury inputs against M1's same-accession history and M3's components (QQQ3-4): returns
    (comparisons, fiscal year, files read) or an exit code."""
    from aegis.treasury import inputs as tin
    from aegis.treasury import table as ttb
    from aegis.universe import admit

    if not args.db.exists():
        print(f"{args.db} not found", file=sys.stderr)
        return EXIT_NOT_FOUND
    try:
        got = tin.extract(xbrl_filing.load_zip(args.hsy_zip, args.cache, args.manifest), tin.read_map(args.map),
                          cik=47111, accession=admit.accession_of(args.hsy_zip),
                          map_digest=tin.map_sha256(args.map))  # fmt: skip
    except (OSError, ValueError, xbrl_filing.FilingRefused) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    year = got.fiscal_year_end.year
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        h = model_history.load_history(con, 47111, args.history_as_of)
    finally:
        con.close()
    if year not in h.years:
        print(f"refused: FY{year} is not in M3's approved history as of {args.history_as_of}", file=sys.stderr)
        return EXIT_NOT_FOUND
    parts = credit_metrics.history_components(h, year)
    accessions = {s: a for (s, y), a in h.accession.items() if y == year}
    found = ttb.cross_check(got, lambda line: h.value(line, year, None), parts.get, accessions)
    print(f"Hershey cross-check: {args.hsy_zip.name} (FY{year}) against M1's approved history (same accession) and "
          f"M3's credit components, as of {args.history_as_of}; unrounded, $m shown")  # fmt: skip
    for c in found:
        show = lambda v: "n/a" if v is None else f"{v / 1_000_000:,.3f}"  # noqa: E731
        print(f"  {c.name:<38} {show(c.treasury):>12} {show(c.m3):>12}  {'equal' if c.passed else 'FAILS'}"
              f"{': ' + c.note if c.note else ''}")  # fmt: skip
    failed = [c for c in found if not c.passed]
    print(f"  {len(found) - len(failed)} of {len(found)} equations hold" + (f"; {len(failed)} fail" if failed else ""))
    return found, year, {"hsy_zip": args.hsy_zip, "db": args.db}


def _check_files() -> dict[str, Path]:
    from aegis.qa import footing

    return {"qa member_sum_pairs": footing.PAIRS, "qa nil_captions": footing.NIL_CAPTIONS}


def _v2_defaults(args: argparse.Namespace) -> None:
    """Design v2's own list and approvals, unless the command names others."""
    if (args.ranked, args.approvals) == (universe_filings.RANKED, universe_filings.APPROVALS):  # v1's defaults
        args.ranked, args.approvals = universe_filings.RANKED_V2, universe_filings.APPROVALS_V2


def _v2_issuers(args: argparse.Namespace) -> tuple[dict, list]:
    """The pinned recount and its admitted issuers, with this command's own files held to the recount's (BAN2)."""
    from aegis.universe import rebuild

    if args.as_of != universe_rank.CUTOFF:
        raise ValueError(f"design v2 is built at the cutoff {universe_rank.CUTOFF} only")
    _v2_defaults(args)
    own = ("approvals", "defects", "hsy_zip", "issuer_rows", "manifest", "map", "ranked", "reviews")
    entry, issuers = rebuild.universe(args.log or runlog.LOG, {name: getattr(args, name) for name in own})
    if str(args.history_as_of) != entry["config"]["history_as_of"]:  # Hershey's side of its check (Codex BAO2)
        raise ValueError(f"Hershey's history must be as of {entry['config']['history_as_of']}, as in the recount")
    return entry, issuers


def _v2_output(args: argparse.Namespace, command: str, run) -> int:
    """One output rebuilt on design v2 (D-237, Codex BAN3). With --log it is logged once, from a clean commit, and one
    already logged is named and not made again. Without --log nothing is logged: a trial, or its files again."""
    from aegis.universe import rebuild

    try:
        if args.log is None:
            return run(args)
        if getattr(args, "watchlist_log", args.log).resolve() != args.log.resolve():
            raise ValueError("design v2's outputs are read from and logged in one run log")
        with rebuild.once(args.log, command) as (entry, code):
            if entry is None:
                return run(args, code)
    except (OSError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    print(f"design v2's {command} is already logged and stands: run log entry {entry['entry_id'][:12]}, result "
          f"{entry['result_sha256'][:12]}; nothing was run")  # fmt: skip
    return 0


def _save(args: argparse.Namespace, path: Path, text: str) -> None:
    """Write an output file; design v2 never writes over another (D-237)."""
    from aegis.universe import rebuild

    if args.design == "v2":
        rebuild.write_new(path, text)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    print(f"written: {path}")


def treasury_table_report(args: argparse.Namespace) -> int:
    """The universe treasury table (slice 4f; D-154); design v2's is logged once, on the recount (D-237)."""
    return _v2_output(args, "treasury table", _treasury_table) if args.design == "v2" else _treasury_table(args)


def _treasury_table(args: argparse.Namespace, started_from: dict | None = None) -> int:
    """Slices 4b to 4e together, headline figures shown, every row in the CSV, with --check (always for design v2) the
    Hershey cross-check and with --log one evidence line pinning everything read (slice 4f; D-154)."""
    from aegis.portfolio import book as pbook
    from aegis.treasury import inputs as tin
    from aegis.treasury import table as ttb
    from aegis.universe import rebuild

    try:
        measures = tin.read_map(args.map)
    except (OSError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    digest = tin.map_sha256(args.map)
    filings: dict[int, object] = {}
    earlier: dict[int, list] = {}
    read: list = []

    def keep(cik, filing, got):
        filings[cik] = filing

    outcome, results = _treasury_universe(args, measures, digest, digest == tin.APPROVED_MAP_SHA256, also=keep,
                                          earlier=earlier, read=read)  # fmt: skip
    if results is None:
        return outcome
    result = {"filings": [{"cik": c.cik, "accession": c.accession, "zip": c.zip.name, "accepted": c.accepted,
                           "filed": c.filed, "usable_from": c.usable_from} for c in read]}  # fmt: skip
    if v2 := args.design == "v2":
        recount, issuers = outcome
        rebuild.require_filings(issuers, runlog.plain(result["filings"]))
        counts = {a.cik for a in issuers if a.counted}
        result |= rebuild.bound(recount) | {"issuers": [
            {"position": a.position, "cik": a.cik, "name": a.name, "counted": a.counted} for a in issuers]}  # fmt: skip
        scope = (f"{len(issuers)} admitted issuers of design v2's recount {recount['entry_id'][:12]}, {len(counts)} of "
                 "them counted for G4 (marked +)")  # fmt: skip
    else:
        counts, scope = set(), f"{len(outcome.counted)} counted issuers"
    print(f"treasury table as of {args.as_of}; map {digest[:12]} (approved); {scope}; "
          "slices 4b-4e, no new arithmetic; modelled estimates from filed figures, not a rating or advice; "
          "$m\n")  # fmt: skip
    rows, shown = [], []
    for position, c, got in results:
        pos = f"{position:>3}{'+' if c.cik in counts else ' '}"
        if got is None:
            shown.append((pos, c.name, None))
            continue
        mine = ttb.issuer_rows(c.cik, c.name, got, filings[c.cik], earlier.get(c.cik, []))
        rows += mine
        shown.append((pos, c.name, ttb.headline(mine)))

    def cell(r, kind):
        if r is None or r["available"] != "yes" or r["value"] == "":
            return "n/a"
        v, mark = Decimal(r["value"]), "*" if r["proxy"] == "yes" else ""
        if kind == "money":
            return f"{v / 1_000_000:,.1f}{mark}"
        if kind == "share":
            return f"{v * 100:.1f}%{mark}"
        if kind == "days":
            return f"{v:.1f}{mark}"
        return f"{v:.2f}x{mark}"

    print(f"{'pos':>3}  {'issuer':<22} " + " ".join(f"{h:>13}" for _, _, h, _ in ttb.HEADLINE))
    for pos, name, h in shown:
        if h is None:
            print(f"{pos} {name[:22]:<22} no 10-K")
            continue
        print(f"{pos} {name[:22]:<22} " + " ".join(f"{cell(h.get((t, f)), k):>13}" for t, f, _, k in ttb.HEADLINE))
    print("\n* a labelled proxy; n/a reasons, sources, units, unrounded values and every other figure are in the CSV")
    if args.write and not v2:
        _save(args, args.write, pbook.csv_text(ttb.CSV_FIELDS, rows))
    code = 0
    result["rows"] = rows
    files = {f"zip {i + 1:02d} {c.zip.name}": c.zip for i, c in enumerate(read)} | _check_files()
    if args.check or v2:
        print()
        checked = _hershey_check(args)
        if isinstance(checked, int):
            return checked
        found, year, more = checked
        files |= more
        result["hershey_check"] = {"fiscal_year": year, "checks": found}
        code = EXIT_QA_FAILED if any(not c.passed for c in found) else 0
    if v2:  # no file and no line before Hershey's check gives the recount's results again (Codex BAO1, BAO2)
        if code or runlog.plain(result["hershey_check"]) != recount["result"]["hershey_check"]:
            print("Hershey's check does not give the recount's results: nothing is written or logged", file=sys.stderr)
            return EXIT_QA_FAILED
        same = rebuild.require_same(args.log or runlog.LOG, "treasury table", result)
        if args.write:  # once logged, the logged rows: a lost file comes back byte for byte (Codex BAR2)
            _save(args, args.write, pbook.csv_text(ttb.CSV_FIELDS, same["rows"]))
    return _evidence(args, "treasury table", code, result, extra=files, started_from=started_from)


def treasury_check_report(args: argparse.Namespace) -> int:
    """The Hershey cross-check alone (slice 4f; Codex QQQ3-4; D-154); any equation that fails exits QA_FAILED."""
    checked = _hershey_check(args)
    if isinstance(checked, int):
        return checked
    found, year, more = checked
    return _evidence(args, "treasury check", EXIT_QA_FAILED if any(not c.passed for c in found) else 0,
                     {"fiscal_year": year, "checks": found}, extra=_check_files() | more)  # fmt: skip


def _monitor_rules(args: argparse.Namespace):
    """The rules file and policy, refused unless both are the approved ones: (rules, rules sha, policy sha) or an
    exit code."""
    from aegis.monitor import rules as mrules

    try:
        rules = mrules.read_rules(args.rules)
    except (OSError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    digest = mrules.rules_sha256(args.rules)
    if digest != mrules.APPROVED_RULES_SHA256:
        print(f"refused: {args.rules} (SHA-256 {digest[:12]}) is not the approved rules file "
              f"({mrules.APPROVED_RULES_SHA256[:12]}); a change needs a new decision", file=sys.stderr)  # fmt: skip
        return EXIT_QA_FAILED
    policy = mrules.policy_sha256(args.rules)
    if policy != mrules.APPROVED_POLICY_SHA256:
        print(f"refused: the monitor policy (SHA-256 {policy[:12]}) is not the approved one "
              f"({mrules.APPROVED_POLICY_SHA256[:12]}); a change needs a new decision", file=sys.stderr)  # fmt: skip
        return EXIT_QA_FAILED
    return rules, digest, policy


def _hershey_s7(args: argparse.Namespace, s):
    """Hershey's S7 inputs, latest and prior year, against M1's approved history, and S7 worked by hand (UUU4): this
    checks the prior-year filing choice independently. A dict, or an exit code."""
    from aegis.monitor import engine as me
    from aegis.monitor import rules as mrules
    from aegis.treasury import table as ttb

    if not args.db.exists():
        print(f"{args.db} not found", file=sys.stderr)
        return EXIT_NOT_FOUND
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        h = model_history.load_history(con, 47111, args.history_as_of)
    finally:
        con.close()
    checks = []
    for year_key in ("latest", "prior"):
        fig = s.values.get(("fx", "revenue", year_key))
        fy = (s.fiscal_years or {}).get(year_key)
        got_m1 = h.value("revenue", fy) if fy is not None else None
        m1 = None if got_m1 is None else Decimal(str(got_m1)) * 1_000_000  # M1 stores $m to three decimals
        ours = fig.value if fig is not None and fig.available else None
        equal = ours is not None and m1 is not None and abs(m1 - ours) <= ttb.M3_HALF_UNIT
        checks.append({"year": year_key, "fiscal_year": fy, "monitor": None if ours is None else str(ours),
                       "m1": None if m1 is None else str(m1), "equal": equal})  # fmt: skip
    latest, prior = (Decimal(c["monitor"]) if c["monitor"] else None for c in checks)
    rule = next(r for r in mrules.read_rules(args.rules) if r.signal == "S7")
    by_hand = mrules.UNAVAILABLE
    if latest is not None and prior is not None and prior > 0 and "S7" not in s.not_comparable:
        by_hand = mrules.FIRED if (prior - latest) / prior >= rule.thresholds[0] else mrules.CLEARED
    return {"checks": checks, "by_hand": by_hand, "engine": me.evaluate(rule, s).state}


def _design_list(args: argparse.Namespace, *, judging: bool = True) -> tuple[list[dict[str, str]], list, dict | None]:
    """The approved list of the design named by --design, and to judge v2 the pairs of the approved register of groups
    (D-221, D-224) and the clean commit it runs from (terms, item 4). ValueError when anything is missing, or when
    --write names a file that exists (Codex BAF4)."""
    from aegis import runrecord

    if args.design == "v1":
        universe_filings.require_approved(args.ranked, args.approvals)
        return universe_filings.read_ranked(args.ranked), [], None
    _v2_defaults(args)
    universe_filings.require_approved(args.ranked, args.approvals)
    ranked = universe_filings.read_ranked(args.ranked)
    if not judging:
        return ranked, [], None
    if not args.groups.is_file():
        raise ValueError(f"design v2 needs the register of groups {args.groups}, approved before the gate runs")
    universe_filings.require_approved(args.groups, args.approvals)
    if (code := runrecord.code_version())["state"] != "clean":
        raise ValueError(f"design v2 is judged from a clean commit only; the checkout is {code['state']}")
    _new_file(args.write)
    return ranked, universe_groups.read(args.groups), code


def _new_file(path: Path | None) -> None:
    """Design v2 never writes over a file: not the run log, nor a frozen record of v1 (Codex BAF4)."""
    for p in (path, path.with_suffix(".manifest.json")) if path else ():
        if p.exists():
            raise ValueError(f"--write {p} exists; design v2 writes new files only")


def _v2_recount(args: argparse.Namespace) -> int:
    """Design v2's one recount (terms, item 8; Codex BAF3): computed with nothing shown, logged, then shown from the
    log. A run that fails before the log line spends nothing; once logged, the same command shows that entry."""
    from aegis.monitor import engine as me
    from aegis.universe import recount

    try:
        if args.as_of != universe_rank.CUTOFF:
            raise ValueError(f"design v2 is counted at the cutoff {universe_rank.CUTOFF} only")
        with recount.only_one(args.log):
            _new_file(args.write)
            entry, shown = recount.logged(args.log), io.StringIO()
            if entry is None:
                write, args.write = args.write, None
                with contextlib.redirect_stdout(shown):
                    code = _watchlist(args)
                args.write = write
                if (entry := recount.logged(args.log)) is None:
                    print("no recount was logged, so no count is shown; the one recount is not spent", file=sys.stderr)
                    return code or EXIT_QA_FAILED
    except (OSError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    result = entry["result"]
    print(shown.getvalue() or "design v2's one recount is already logged and stands; this is that entry, not a new run")
    print(f"run log entry {entry['entry_id'][:12]}: {result['count']['message']}")
    if args.write:
        with open(args.write, "w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=me.CSV_FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(result["rows"])
        print(f"written: {args.write}")
    return result["exit"]


def monitor_watchlist_report(args: argparse.Namespace) -> int:
    """The monitor over the admitted universe and the count applied again; design v2's is the one logged recount."""
    return _v2_recount(args) if args.design == "v2" else _watchlist(args)


def _watchlist(args: argparse.Namespace) -> int:
    """The monitor over every admitted issuer in every judged tier, the watchlist, Hershey as a reference, and the G4
    count applied again after the monitor's exclusions (slice 5c; Codex UUU; D-158). Never downloads: below 20 it
    names the next reserve tier and exits QA_FAILED."""
    from aegis import runrecord
    from aegis.monitor import engine as me
    from aegis.monitor import rules as mrules
    from aegis.treasury import inputs as tin
    from aegis.universe import admit, recount

    checked = _monitor_rules(args)
    if isinstance(checked, int):
        return checked
    rules, rules_digest, policy = checked
    try:
        measures = tin.read_map(args.map)
    except (OSError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    digest = tin.map_sha256(args.map)
    if digest != tin.APPROVED_MAP_SHA256:
        print(f"refused: the concept map {args.map} (sha256 {digest[:12]}) is not the approved map "
              f"({tin.APPROVED_MAP_SHA256[:12]}, LLL4)", file=sys.stderr)  # fmt: skip
        return EXIT_QA_FAILED
    if args.as_of > universe_rank.CUTOFF:
        print(f"refused: {args.as_of} is after the universe cutoff {universe_rank.CUTOFF}; later filings are not in "
              "the snapshot", file=sys.stderr)  # fmt: skip
        return EXIT_NOT_FOUND
    read: list = []

    def extract(choice):
        read.append(choice)
        filing = xbrl_filing.load_zip(choice.zip, args.cache, args.manifest)
        return tin.extract(
            filing,
            measures,
            cik=choice.cik,
            accession=choice.accession,
            map_digest=digest,
            issuer_rows=_rows(args, measures),
        )

    try:
        ranked, pairs, started_from = _design_list(args)
        if problems := xbrl_taxonomy.verify(args.cache, args.manifest):
            print(f"taxonomy snapshot does not match its manifest ({len(problems)} problems)", file=sys.stderr)
            return EXIT_QA_FAILED
        reviews = admit.read_reviews(args.reviews)
        outcome = admit.judge(ranked, args.raw, args.cache, args.manifest, admit.read_defects(args.defects),
                              reviews=reviews, through=args.through, design=args.design)  # fmt: skip
        if outcome.status not in ("met", "spent"):
            print(f"refused: the gate stopped before the monitor could run ({outcome.message})", file=sys.stderr)
            return EXIT_QA_FAILED
        if args.design == "v2":
            admit.require_all_judged(outcome, ranked)
            if waiting := admit.undecided(outcome, reviews):
                raise ValueError(f"held issuers whose review is not decided yet: CIK {', '.join(waiting)}")
            if not runrecord.committed(args.round):
                raise ValueError(f"the gate round's record {args.round} is not committed")
            files = {"ranked": args.ranked, "defects": args.defects, "taxonomy_manifest": args.manifest}
            if problems := recount.round_problems(json.loads(args.round.read_text()), outcome, pairs, files):
                raise ValueError("; ".join(problems))
        counted = {r.candidate.cik for r in outcome.counted}
        issuers = []  # (ranked, latest, prior, snapshot, assessment, why)
        for j in outcome.admitted:
            r = j.ranked()
            cik, name = r.candidate.cik, " ".join(j.place["name"].split())
            zips, ten_ks = [y.zip for y in j.issuer.years], universe_filings.issuer_ten_ks(cik, args.raw)
            latest, prior = me.choose_pair(cik, name, zips, ten_ks, args.as_of)
            if latest.zip is None:
                issuers.append((r, latest, None, None, None, f"no 10-K usable at {args.as_of}: {latest.why}"))
                continue
            got = extract(latest)
            earlier = extract(prior) if prior is not None else None
            s = me.snapshot(got, earlier)
            issuers.append((r, latest, prior, s, me.assess(rules, s), ""))
        hsy = [
            tin.Choice(47111, "Hershey", zip=z, accession=admit.accession_of(z))
            for z in (args.hsy_zip, args.hsy_prior_zip)
        ]
        hsy_s = me.snapshot(extract(hsy[0]), extract(hsy[1]))
        hsy_a = me.assess(rules, hsy_s)
        hsy_s7 = _hershey_s7(args, hsy_s)
        if isinstance(hsy_s7, int):
            return hsy_s7
    except (OSError, ValueError, xbrl_filing.FilingRefused) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    released = [t for t in admit.TIERS_OF[args.design] if any(j.place["tier"] == t for j in outcome.judged)]
    not_assessed = {r.candidate.cik for r, *_, a, _ in issuers if me.watch_of(a) == me.NOT_ASSESSED}
    s7_ok = all(c["equal"] for c in hsy_s7["checks"]) and hsy_s7["by_hand"] == hsy_s7["engine"]
    checked = None
    if args.design == "v2":  # the Hershey checks come before the count, so a failed one cannot spend it (BAF3)
        checked = _hershey_check(args)
        if isinstance(checked, int):
            return checked
        if not s7_ok or not all(c.passed for c in checked[0]):
            print("refused: a Hershey check fails; investigate before the one recount", file=sys.stderr)
            return EXIT_QA_FAILED
        count = me.recount_v2([r for r, *_ in issuers], not_assessed, pairs)
        counted = {r.candidate.cik for r in count.counted}  # v2 has one count; v1 also shows the gate's
    else:
        count = me.recount([r for r, *_ in issuers], not_assessed, released)
    issuers.sort(key=lambda i: me.order_key(i[0].position, i[4]))

    if args.as_of < universe_rank.CUTOFF:
        print(f"a fixed-universe historical diagnostic: the universe is the one frozen at {universe_rank.CUTOFF}; "
              f"only the filings are chosen at {args.as_of} (UUU1)\n")  # fmt: skip
    print(f"monitor watchlist as of {args.as_of}; rules {rules_digest[:12]}, policy {policy[:12]}, map {digest[:12]} "
          f"(all approved); tiers judged: {', '.join(released)}; {len(issuers)} admitted issuers; rule-based screens "
          "on filed figures, not a rating, a forecast or advice\n")  # fmt: skip
    sigs = [r.signal for r in rules]
    print(f"{'pos':>3}  {'issuer':<24} {'cnt':<3} {'watch':<14} " + " ".join(f"{s:<3}" for s in sigs) + "  why")
    mark = {mrules.FIRED: "F", mrules.CLEARED: ".", mrules.UNAVAILABLE: "?"}

    def line(pos, name, cnt, a, why):
        states = " ".join(f"{mark[x.state]:<3}" for x in a.signals) if a is not None else " ".join("-  " for _ in sigs)
        return f"{pos:>3}  {name[:24]:<24} {cnt:<3} {me.watch_of(a):<14} {states}  {(a.why if a else why)[:70]}"

    for r, _l, _p, _s, a, why in issuers:
        print(line(r.position, r.candidate.name, "yes" if r.candidate.cik in counted else "no", a, why))
    print(line(0, "Hershey (reference)", "-", hsy_a, ""))
    tally = {w: sum(1 for i in issuers if me.watch_of(i[4]) == w) for w in me.WATCH_ORDER}
    print("\nF fired, . cleared, ? unavailable (never cleared); coverage: " +
          ", ".join(f"{n} {w}" for w, n in tally.items()))  # fmt: skip
    print(f"count applied again: {count.message}")
    print("  (meeting the count satisfies only G4's universe criterion, not G4)")
    print()
    checked = checked or _hershey_check(args)
    if isinstance(checked, int):
        return checked
    found, year, more = checked
    said = [f"FY{c['fiscal_year']} revenue {c['monitor']} vs {c['m1']} {'equal' if c['equal'] else 'DIFFERS'}"
            for c in hsy_s7["checks"]]  # fmt: skip
    print("Hershey S7 prior-year check against M1's approved history: " + "; ".join(said)
          + f"; S7 by hand {hsy_s7['by_hand']}, engine {hsy_s7['engine']}")  # fmt: skip
    rows = []
    for r, last, p, s, a, why in issuers:
        base = {"position": str(r.position), "tier": r.tier, "cik": str(r.candidate.cik), "name": r.candidate.name,
                "counted": "yes" if r.candidate.cik in counted else "no", "reference": "no",
                "accession": last.accession, "prior_accession": p.accession if p is not None else ""}  # fmt: skip
        rows += me.csv_rows(base, rules, s, a, why)
    rows += me.csv_rows({"position": "", "tier": "", "cik": "47111", "name": "Hershey", "counted": "no",
                         "reference": "yes", "accession": hsy[0].accession, "prior_accession": hsy[1].accession},
                        rules, hsy_s, hsy_a)  # fmt: skip
    if args.write:
        with open(args.write, "w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=me.CSV_FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        print(f"written: {args.write}")
    result = {"rules_sha256": rules_digest, "policy_sha256": policy, "map_sha256": digest, "tiers_judged": released,
              "gate": outcome.status, "count": {"status": count.status, "next_tier": count.next_tier,
                                                "counted": [r.candidate.cik for r in count.counted],
                                                "message": count.message},
              "not_assessed": sorted(not_assessed), "rows": rows,
              "hershey_check": {"fiscal_year": year, "checks": found}, "hershey_s7": hsy_s7,
              "filings": [{"cik": c.cik, "accession": c.accession, "zip": c.zip.name, "accepted": c.accepted,
                           "filed": c.filed, "usable_from": c.usable_from} for c in read]}  # fmt: skip
    if args.design == "v2":
        result |= {"design": "v2", "count_figures": count.figures, "groups": pairs}
    files = {f"zip {i + 1:02d} {c.zip.name}": c.zip for i, c in enumerate(read)} | _check_files()
    files |= {"monitor rules": args.rules, "treasury map": args.map} | more
    ok = count.status == "met" and s7_ok and all(c.passed for c in found)
    return _evidence(args, "monitor watchlist", 0 if ok else EXIT_QA_FAILED, result, files, started_from)


def monitor_rules_report(args: argparse.Namespace) -> int:
    """The monitor's frozen rules, risk dimensions and eligibility rule (slice 5a; Codex RRR, SSS; D-156); refused
    unless the rules file is the approved one."""
    from aegis.monitor import rules as mrules

    checked = _monitor_rules(args)
    if isinstance(checked, int):
        return checked
    rules, digest, policy = checked
    print(f"monitor rules {args.rules} (SHA-256 {digest[:12]}); policy SHA-256 {policy[:12]} (approved); "
          f"{mrules.LABEL}\n")  # fmt: skip
    for dim in mrules.DIMENSIONS:
        print(f"{dim}:")
        for r in (r for r in rules if r.dimension == dim):
            limits = " / ".join(str(x) for x in r.thresholds)
            inputs = ", ".join(f"{i.tool} {i.figure} ({i.year})" for i in r.inputs)
            print(f"  {r.signal}{' (anchor)' if r.anchor else ''}: {r.meaning}")
            print(f"      test {r.test} {limits} {r.unit}; inputs {inputs}")
            print(f"      cleared when {r.clears_when}")
    print(
        f"\neligible: at least {mrules.MIN_DIMENSIONS} assessable dimensions, one of them anchored by "
        f"{' or '.join(f'{s} ({d})' for s, d in mrules.ANCHORS.items())}; otherwise the issuer leaves the G4 count"
    )
    print(f"changes compare consecutive fiscal years ({mrules.YEAR_GAP_DAYS[0]}-{mrules.YEAR_GAP_DAYS[1]} days apart), "
          "each 10-K as filed; each change checks only its own inputs for a comparability break "
          f"({'; '.join(f'{s}: {len(m)} inputs' for s, m in mrules.COMPARE.items())}); S7 needs a positive prior "
          "revenue; unavailable never counts as cleared")  # fmt: skip
    print(f"watchlist: {' or '.join(mrules.WATCH_ALONE)} fired alone, otherwise fired signals in at least "
          f"{mrules.WATCH_MIN_DIMENSIONS} distinct dimensions; indeterminate when unavailable signals could change a "
          "negative result")  # fmt: skip
    print("boundaries: " + ", ".join(f"{k} {'fires' if v else 'does not fire'} at equality"
                                     for k, v in mrules.FIRES_AT_EQUALITY.items()))  # fmt: skip
    return 0


def portfolio_hold_report(args: argparse.Namespace) -> int:
    """`aegis portfolio hold` (M5 slice 2a-ii; D-181, D-183): one issuer's SIMULATED exposure from the pinned
    generator, as a standalone hold case for the committee; the M4 book, the watchlist and the G4 count are untouched.
    The cutoff only dates the case: the amounts depend on no filing and no date."""
    from aegis.portfolio import exposures as pexp

    try:
        config = pexp.read_config(args.config)
        if config.sha256 != pexp.APPROVED_CONFIG_SHA256:
            approved = pexp.APPROVED_CONFIG_SHA256[:12]
            raise ValueError(f"the exposure configuration {args.config} (sha256 {config.sha256[:12]}) is not the "
                             f"approved one ({approved}); a change needs a new decision")  # fmt: skip
        case = pexp.hold(config, args.cik)
    except (OSError, ValueError) as exc:
        print(f"aegis portfolio hold: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    print(pexp.BANNER)
    print(f"CIK {args.cik}: a standalone hold case dated {args.as_of}, outside the M4 book; {config.basis}; "
          f"configuration {config.sha256[:12]}")  # fmt: skip
    print()
    print(f"{'facility':10} {'held':>5} {'commitment $m':>14} {'funded $m':>10} {'undrawn $m':>11}  maturity")
    for f in case["facilities"]:
        amounts = [f"{Decimal(f[k]) / 10**6:,.1f}" if f["held"] else "-" for k in ("commitment", "funded", "undrawn")]
        print(f"{f['facility']:10} {'yes' if f['held'] else 'no':>5} {amounts[0]:>14} {amounts[1]:>10} {amounts[2]:>11}"
              f"  {f['maturity_bucket'] or '-'}")  # fmt: skip
    t = case["totals"]
    print(f"{'total':10} {'':>5} {Decimal(t['commitment']) / 10**6:>14,.1f} {Decimal(t['funded']) / 10**6:>10,.1f} "
          f"{Decimal(t['undrawn']) / 10**6:>11,.1f}")  # fmt: skip
    return _evidence(args, "portfolio hold", 0, case)


def portfolio_exposures_report(args: argparse.Namespace) -> int:
    """`aegis portfolio exposures` (slice 6b; Codex YYY; D-165); design v2's book is logged once (D-237)."""
    if args.design == "v2":
        return _v2_output(args, "portfolio exposures", _portfolio_exposures)
    return _portfolio_exposures(args)


def _portfolio_exposures(args: argparse.Namespace, started_from: dict | None = None) -> int:
    """The SIMULATED book of every admitted issuer joined to the design's pinned watchlist entry, with totals by watch
    state, and for design v2 by who counts for G4, reconciled with the detail. Never a real position."""
    from aegis.portfolio import book as pbook
    from aegis.portfolio import exposures as pexp
    from aegis.universe import rebuild

    v2, note = args.design == "v2", pexp.G4_NOTES[args.design]
    try:
        config = pexp.read_config(args.config)
        if config.sha256 != pexp.APPROVED_CONFIG_SHA256:
            approved = pexp.APPROVED_CONFIG_SHA256[:12]
            raise ValueError(f"the exposure configuration {args.config} (sha256 {config.sha256[:12]}) is not the "
                             f"approved one ({approved}); a change needs a new decision")  # fmt: skip
        entry = pbook.pinned_watchlist(args.watchlist_log, pbook.RECOUNT_V2 if v2 else None)
        states = pbook.watch_states(entry["result"])
        book = pexp.generate(config, states)
        detail = pbook.join(config, states, book, note)
        totals = pbook.totals(config, states, book, note)
        counted = {int(c) for c in entry["result"]["count"]["counted"]} if v2 else set()
        by_count = pbook.totals(config, states, book, note, counted) if v2 else []
    except (OSError, ValueError) as exc:
        print(f"aegis portfolio exposures: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    args.as_of = date.fromisoformat(entry["as_of"])
    detail_csv = pbook.csv_text(pbook.DETAIL_FIELDS, detail)
    totals_csv = pbook.csv_text(pbook.TOTAL_FIELDS, totals)
    detail_sha = hashlib.sha256(detail_csv.encode()).hexdigest()
    totals_sha = hashlib.sha256(totals_csv.encode()).hexdigest()
    print(pexp.banner(note))
    print(f"as of {entry['as_of']}; watchlist entry {entry['entry_id'][:12]} (result {entry['result_sha256'][:12]}); "
          f"configuration {config.sha256[:12]}; {config.basis}")  # fmt: skip
    print()
    for field, width, split in (("watch", 14, totals), ("count", 21, by_count)):
        if not split:
            continue
        print(f"{field:{width}} {'issuers':>7} {'facilities':>10} {'commitment $m':>14} {'funded $m':>11} "
              f"{'undrawn $m':>11}")  # fmt: skip
        for r in split:
            amounts = [Decimal(r[k]) / 10**6 for k in ("commitment", "funded", "undrawn")]
            print(f"{r[field]:{width}} {r['issuers']:>7} {r['facilities']:>10} {amounts[0]:>14,.1f} "
                  f"{amounts[1]:>11,.1f} {amounts[2]:>11,.1f}")  # fmt: skip
        print()
    print(f"{'pos':>3}  {'issuer':28} {'watch':14} {'facilities':24} {'funded $m':>10} {'undrawn $m':>11}")
    for cik in sorted(states, key=lambda c: (pbook.WATCHES.index(states[c].watch), int(states[c].position))):
        s, mine = states[cik], [e for e in book if e.cik == cik]
        funded, undrawn = sum(e.funded for e in mine) / 10**6, sum(e.undrawn for e in mine) / 10**6
        print(f"{s.position:>3}  {s.name[:28]:28} {s.watch:14} {', '.join(e.facility for e in mine):24} "
              f"{funded:>10,.1f} {undrawn:>11,.1f}")  # fmt: skip
    print()
    print("not assessed issuers keep their exposure: their signals are unavailable, never cleared")
    result = {"watchlist_entry": entry["entry_id"], "watchlist_result_sha256": entry["result_sha256"],
              "config_sha256": config.sha256, "detail_sha256": detail_sha, "totals_sha256": totals_sha,
              "simulated": True, "g4_note": note, "totals": totals, "rows": detail}  # fmt: skip
    if v2:
        result |= {"design": "v2", "totals_by_count": by_count}
        rebuild.require_same(args.watchlist_log, "portfolio exposures", result)
    for path, text in ((args.write, detail_csv), (args.totals_write, totals_csv)):
        if path is not None:
            _save(args, path, text)
    return _evidence(args, "portfolio exposures", 0, result, started_from=started_from)


def export_powerbi_report(args: argparse.Namespace) -> int:
    """`aegis export powerbi` (slice 7b; Codex ZZZ; D-168, D-170); design v2's is logged once (D-237)."""
    from aegis.export import powerbi as pbi

    args.out, args.ranked = args.out or pbi.FOLDERS[args.design], args.ranked or pbi.RANKED_OF[args.design]
    return _v2_output(args, "export powerbi", _export_powerbi) if args.design == "v2" else _export_powerbi(args)


def _export_powerbi(args: argparse.Namespace, started_from: dict | None = None) -> int:
    """The star schema from the design's three logged results, as CSV and Parquet with a manifest, published together.
    Exposures in it are SIMULATED."""
    from aegis.export import powerbi as pbi
    from aegis.universe import rebuild

    v2 = args.design == "v2"
    try:
        pins = pbi.rebuilt_sources(args.watchlist_log) if v2 else None
        done = rebuild.logged(args.watchlist_log).get("export powerbi") if v2 else None
        t, w, x, ranked, rules, sources = pbi.read_sources(args.watchlist_log, args.ranked, args.rules, pins)
        tables = pbi.build(t, w, x, ranked, rules)
        manifest = pbi.write(tables, args.out, sources, args.design, done and done["result"]["manifest_sha256"])
    except (OSError, ValueError) as exc:
        print(f"aegis export powerbi: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    args.as_of = date.fromisoformat(sources["watchlist"]["as_of"])
    print(f"{pbi.SIMULATED}. {manifest['g4_note']}. The monitor is a {pbi.DISCLAIMER}.")
    print(f"as of {args.as_of}; sources: " + ", ".join(f"{k} {v['entry_id'][:12]}" for k, v in sources.items()
                                                       if "entry_id" in v))  # fmt: skip
    for t_ in pbi.SCHEMA:
        print(f"  {t_.name:18} {len(tables[t_.name]):>6} rows  ({t_.kind})")
    for name, value in manifest["measures"].items():
        print(f"  measure {name}: {value}")
    print(f"written: {args.out} (CSV and Parquet for {len(pbi.SCHEMA)} tables, manifest.json); DAX unverified")
    manifest_sha = hashlib.sha256((args.out / "manifest.json").read_bytes()).hexdigest()
    result = {"sources": sources, "manifest_sha256": manifest_sha, "files": manifest["files"],
              "measures": manifest["measures"], "simulated_exposures": True, "dax_verified": False}  # fmt: skip
    if v2:
        result |= rebuild.bound(sources["watchlist"])
    return _evidence(args, "export powerbi", 0, result, started_from=started_from)


def runlog_report(args: argparse.Namespace) -> int:
    """Read-only: the run log, one line per valuation entry with its inputs and outcome (slice 5b; D-090)."""
    try:
        entries = runlog.read_log(args.log)
    except (OSError, ValueError) as exc:
        print(f"no run log: {exc}", file=sys.stderr)
        return EXIT_QA_FAILED
    started = [e for e in entries if e["event"] == runlog.STARTED]
    finished = {e["entry_id"]: e for e in entries if e["event"] == runlog.FINISHED}
    evidence = [e for e in entries if e["event"] == runlog.EVIDENCE]
    print(f"Run log {args.log}: {len(started)} valuation entries, {len(evidence)} evidence entries")
    for e in started:
        end = finished.get(e["entry_id"])
        outcome = f"{end['outcome']} {end['finished_at']}" if end else "not finished"
        if end and "result_sha256" in end:
            outcome += f", result {end['result_sha256'][:12]}"
        print(f"  {e['started_at']}  {e['command']}  CIK {e['cik']} at {e['as_of']}  entry {e['entry_id'][:12]}: "
              f"{outcome}")  # fmt: skip
        print(f"      run {e['run_id']}, inputs {e['input_manifest_sha256'][:12]}, "
              f"set {e['approved_assumption_hash'][:12]} (frozen {e['frozen_at']}), "
              f"settings {e['config_hash'][:12]}, code {e['code']['commit']}")  # fmt: skip
        if e["revision"]:
            print(f"      revision: {e['revision_reason']}")
    for e in evidence:
        print(f"  {e['recorded_at']}  {e['command']}  CIK {e['cik']} at {e['as_of']}  evidence {e['entry_id'][:12]}: "
              f"{len(e['inputs'])} inputs, result {e['result_sha256'][:12]}, code {e['code']['commit']}")  # fmt: skip
    return 0


def value_fcff_report(args: argparse.Namespace) -> int:
    """Read-only: FCFF by forecast year from the verified base run or a named kept run (slice 6a; D-091)."""
    run_root = args.run or args.run_root or _default_out(args)
    if run_root is None:
        print(f"no run folder: CIK {args.cik} is not in {args.ingest_config}; pass --run-root", file=sys.stderr)
        return EXIT_NOT_FOUND
    try:
        b = _resolve_run(args, run_root)
        rows = valuation_fcff.years(b)
    except (OSError, KeyError, ValueError) as exc:
        print(f"no FCFF: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    print(f"FCFF for CIK {args.cik} at {args.as_of}: {b.basis} ($m; a cash flow, not a value)")
    heads = ("EBIT", "tax rate", "NOPAT", "D&A", "impairment", "capex", "work. cap.", "FCFF")
    print(f"  {'year':<8}" + "".join(f"{h:>12}" for h in heads))
    for r in rows:
        cells = (f"{r.ebit:,.1f}", f"{r.tax_rate:.2%}", f"{r.nopat:,.1f}", f"{r.depreciation + r.amortization:,.1f}",
                 f"{r.impairments:,.1f}", f"{r.capex:,.1f}", f"{r.working_capital:,.1f}", f"{r.fcff:,.1f}")  # fmt: skip
        print(f"  FY{r.fiscal_year:<6}" + "".join(f"{c:>12}" for c in cells))
    print("FCFF = EBIT x (1 - effective tax rate) + D&A + impairments - capex + change in working capital; operating "
          "leases stay operating; stock-based compensation is a cost (METHODOLOGY §21.1).")  # fmt: skip
    return 0


def _dcf_from(b, s, wacc: float, growth: float, ronic: float, cap: float):
    """The DCF of slice 6c from a run and its quarterly schedule: (Dcf, FCFF years, stub end)."""
    years = valuation_fcff.years(b)
    first = years[0].fiscal_year
    stub = [q for q in s.quarters if q.fiscal_year == first]
    if not stub:
        raise ValueError(f"the quarterly schedule has no quarter in FY{first}")
    flows = {k: sum(q.flows.get(k, 0.0) for q in stub) for k in ("cfo_before_interest", "capex")}
    stub_flow = valuation_dcf.stub_cash_flow(flows, sum(q.interest for q in stub), years[0].tax_rate)
    stub_end = max(q.end for q in stub)
    return valuation_dcf.value(s.as_of, stub_end, stub_flow, years[1:], wacc, growth, ronic, cap), years, stub_end


def _bridge_from(b, d, years, stub_end, bal, sh, tax: float, ke: float, cutoff: date):
    """The bridge of slice 6d for a DCF of run `b`."""
    other = {y.fiscal_year: b.forecast[("IS", "other_nonoperating", y.fiscal_year)] for y in years}
    pv = valuation_bridge.nonoperating_value(d, stub_end, years[1:], other)
    return valuation_bridge.bridge(d, bal, sh, pv, tax, ke, cutoff)


def _bridge_inputs(args: argparse.Namespace, loaded: dict):
    """The `extra` hook of `_gated_dcf` for commands that bridge: the balances and shares, logged in the settings."""

    def extra(con, s):
        bal = valuation_bridge.balances(con, s.accession, s.as_of)
        sh = valuation_bridge.read_shares(args.cik, s.as_of, s.accession, args.shares)
        loaded.update(bal=bal, sh=sh)
        return {"bridge": {"method": "D-096", "accession": s.accession, "cash": bal.cash, "debt": bal.debt,
                           "pension": bal.pension, "nci": bal.nci, "common_outstanding": sh.common_outstanding,
                           "class_b": sh.class_b, "dilutive": sh.dilutive}}  # fmt: skip

    return extra


def _gated_dcf(args: argparse.Namespace, command: str, label: str, extra=None, settings_more=None):
    """Shared by `value dcf` and `value bridge` (slices 6c, 6d): load the inputs, pass the valuation gate, value the
    firm. `extra(con, s)` loads more inputs and returns settings to log with them. Returns an exit code on a refusal,
    else a namespace with the open ticket, which the caller checks and finishes after its own work."""
    run_root = args.run_root or _default_out(args)
    if run_root is None:
        print(f"no run folder: CIK {args.cik} is not in {args.ingest_config}; pass --run-root", file=sys.stderr)
        return EXIT_NOT_FOUND
    con = db.connect(args.db)
    try:
        aset = assumptions.load_toml(args.assumptions)
        b = credit_metrics.resolve_run(run_root, args.cik, args.as_of)
        inputs = valuation_wacc.read_inputs(args.as_of, args.inputs)
        rates = valuation_wacc.market_rates(
            macro.latest_values(con, args.as_of, (valuation_wacc.RF, valuation_wacc.KD))
        )
        treasury_seasonality.require_approved(treasury_seasonality.read_table(args.table), args.cik)
        s = treasury_liquidity.schedule(con, args.cik, args.as_of, b, args.table, args.instruments)
        more = extra(con, s) if extra else {}
    except (OSError, KeyError, ValueError) as exc:
        print(f"no {label}: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    finally:
        con.close()
    v = {k: x.value for k, x in inputs.items()}
    (rf, rf_on), (kd, kd_on) = rates[valuation_wacc.RF], rates[valuation_wacc.KD]
    w = valuation_wacc.compute(
        rf, v["erp"], v["beta_unlevered"], v["target_debt_to_equity"], v["marginal_tax_rate"], kd
    )
    settings = {"method": "fcff dcf, mid-year, Gordon terminal (D-095)", "valuation_date": s.as_of.isoformat(),
                "terminal_growth": args.terminal_growth, "ronic": args.ronic, "wacc": w.wacc,
                "rf": [rf, rf_on.isoformat()], "kd_proxy": [kd, kd_on.isoformat()], "inputs": v, **more,
                **(settings_more or {})}  # fmt: skip
    try:
        ticket = runlog.valuation_gate(aset, b.folder, args.cik, args.as_of, command, settings,
                                       revision_reason=args.revision_reason, log=args.log,
                                       ledger=args.ledger)  # fmt: skip
    except (OSError, KeyError, ValueError) as exc:
        print(f"refused by the valuation gate: {exc}", file=sys.stderr)
        return EXIT_QA_FAILED
    try:
        d, years, stub_end = _dcf_from(b, s, w.wacc, args.terminal_growth, args.ronic, rf)
    except (KeyError, ValueError) as exc:
        runlog.finish(ticket, "failed", str(exc), log=args.log)
        print(f"no {label}: {exc}", file=sys.stderr)
        return EXIT_QA_FAILED
    return SimpleNamespace(aset=aset, b=b, s=s, w=w, v=v, rf=rf, rf_on=rf_on, years=years, stub_end=stub_end, d=d,
                           ticket=ticket)  # fmt: skip


def _checked(args: argparse.Namespace, g, label: str, work):
    """Run `work()` and check the ticket; on an error log the run as failed. Returns (result, entry) or None."""
    try:
        result = work()
        return result, runlog.check_ticket(g.ticket, args.log)
    except (KeyError, ValueError) as exc:
        runlog.finish(g.ticket, "failed", str(exc), log=args.log)
        print(f"no {label}: {exc}", file=sys.stderr)
        return None


def _gate_lines(args: argparse.Namespace, g, entry: dict, what: str, valued: str) -> None:
    print(f"{what} for CIK {args.cik} at {args.as_of}: {valued} {g.d.valuation_date}, {g.b.basis}")
    print(f"  set {g.aset.set_id[:12]} frozen {entry['frozen_at']}; run log entry {g.ticket.entry_id[:12]}"
          + (f" (revision: {entry['revision_reason']})" if entry["revision"] else ""))  # fmt: skip


def value_dcf_report(args: argparse.Namespace) -> int:
    """The DCF to enterprise value at the latest verified balance sheet, through the valuation gate: the set must be
    frozen and the run verified and unchanged, and the run log entry is written before any value (slice 6c; D-095)."""
    g = _gated_dcf(args, "value dcf", "DCF")
    if isinstance(g, int):
        return g
    done = _checked(args, g, "DCF", lambda: None)
    if done is None:
        return EXIT_QA_FAILED
    d, years, rf = g.d, g.years, g.rf
    _gate_lines(args, g, done[1], "DCF", "enterprise value at")
    print(f"  WACC {d.wacc:.2%} (§21.2); terminal growth {d.growth:.2%} (cap {rf:.2%}, DGS10 {g.rf_on}); "
          f"RONIC {d.ronic:.2%}, reinvestment {d.growth / d.ronic:.1%} of NOPAT")  # fmt: skip
    print(f"  {'cash flow':<34}{'$m':>10}{'years':>8}{'factor':>9}{'PV $m':>10}")
    for f in d.flows:
        print(f"  {f.label:<34}{f.cash_flow:>10,.1f}{f.years:>8.3f}{f.factor:>9.4f}{f.present_value:>10,.1f}")
    print(f"  {'terminal value, end FY' + str(years[-1].fiscal_year):<34}{d.terminal_value:>10,.1f}"
          f"{'':>17}{d.terminal_present_value:>10,.1f}")  # fmt: skip
    print(f"    next year's FCFF {d.terminal_cash_flow:,.1f} = NOPAT x (1 + g) x (1 - g / RONIC); implied "
          f"{d.implied_ebitda_multiple:.1f}x FY{years[-1].fiscal_year} EBITDA; "
          f"{d.terminal_share:.0%} of the value")  # fmt: skip
    print(f"  enterprise value {d.enterprise_value:,.1f} $m at {d.valuation_date}")
    print("Enterprise value only: the bridge to equity and value per share is slice 6d. Not investment advice.")
    runlog.finish(g.ticket, "shown", log=args.log, result={"dcf": d})
    return 0


def value_bridge_report(args: argparse.Namespace) -> int:
    """Enterprise value to equity and value per share, through the valuation gate (slice 6d; D-096)."""
    loaded = {}
    extra = _bridge_inputs(args, loaded)
    g = _gated_dcf(args, "value bridge", "bridge", extra)
    if isinstance(g, int):
        return g
    bal, sh = loaded["bal"], loaded["sh"]

    def work():
        return _bridge_from(g.b, g.d, g.years, g.stub_end, bal, sh, g.v["marginal_tax_rate"], g.w.ke, args.as_of)

    done = _checked(args, g, "bridge", work)
    if done is None:
        return EXIT_QA_FAILED
    r, entry = done
    _gate_lines(args, g, entry, "Value per share", "valued at")
    print(f"  from 10-Q {bal.accession}; WACC {g.d.wacc:.2%}, g {g.d.growth:.2%}, RONIC {g.d.ronic:.2%}")
    print(f"  {'enterprise value (§21.4)':<52}{r.enterprise_value:>12,.1f}")
    print(f"  {'+ cash':<52}{r.cash:>12,.1f}")
    for name, amount in bal.debt.items():
        print(f"  {'- ' + name.replace('_', ' ') + ' (carrying value)':<52}{-amount:>12,.1f}")
    tax = g.v["marginal_tax_rate"]
    print(
        f"  {f'- pensions and OPEB, net {bal.pension:,.1f} after tax at {tax:.0%}':<52}{-r.pension_after_tax:>12,.1f}"
    )
    print(f"  {'- noncontrolling interests' + ('' if bal.nci else ' (none reported)'):<52}{-r.nci:>12,.1f}")
    print(f"  {'+ other_nonoperating, PV after tax (D-096)':<52}{r.other_nonoperating:>12,.1f}")
    print(f"  {'equity value':<52}{r.equity:>12,.1f}")
    print(f"  diluted shares {r.shares:,}: common {sh.common_outstanding:,} + Class B {sh.class_b:,} "
          f"+ dilutive {sh.dilutive:,}")  # fmt: skip
    print(f"  value per share ${r.per_share:,.2f} at {g.d.valuation_date}, the same for both classes")
    print(f"  rolled to {args.as_of} at the cost of equity {g.w.ke:.2%}: ${r.per_share_at_cutoff:,.2f} "
          "(dividends in between ignored)")  # fmt: skip
    print("Model output under Claude's and Guohuan's recorded judgments; not a price target. Not investment advice.")
    runlog.finish(g.ticket, "shown", log=args.log, result={"dcf": g.d, "bridge": r})
    return 0


def value_grid_report(args: argparse.Namespace) -> int:
    """Value per share across WACC x g or gross margin x revenue growth, through the valuation gate, one run log
    entry per grid (slice 6e; D-097)."""
    if args.assumptions is None:
        print("value grid: --assumptions is required (the frozen set)", file=sys.stderr)
        return EXIT_NOT_FOUND
    name = args.grid
    if name == "wacc-growth":
        steps = {"wacc_steps": list(valuation_grids.WACC_STEPS), "growths": list(valuation_grids.GROWTHS)}
    else:
        steps = {"gross_margin_steps": list(valuation_grids.MARGIN_STEPS),
                 "revenue_growth_steps": list(valuation_grids.REVENUE_STEPS)}  # fmt: skip
        m = _run_model(args, "value grid")
        if isinstance(m, int):
            return m
    loaded = {}
    g = _gated_dcf(args, f"value grid {name}", "grid", _bridge_inputs(args, loaded),
                   {"grid": {"name": name, "method": "D-097", **steps}})  # fmt: skip
    if isinstance(g, int):
        return g
    bal, sh, tax = loaded["bal"], loaded["sh"], g.v["marginal_tax_rate"]

    def per_share(b, s, wacc: float, growth: float) -> float:
        d, years, stub_end = _dcf_from(b, s, wacc, growth, g.d.ronic, g.rf)
        return _bridge_from(b, d, years, stub_end, bal, sh, tax, g.w.ke, args.as_of).per_share

    def work():
        if name == "wacc-growth":
            return valuation_grids.build(name, "WACC", "g", tuple(g.d.wacc + x for x in valuation_grids.WACC_STEPS),
                                         valuation_grids.GROWTHS, lambda w, gr: per_share(g.b, g.s, w, gr))  # fmt: skip
        valuation_grids.require_reproduces(valuation_grids.forecast_of(m.result), g.b.forecast)
        con = db.connect(args.db)
        try:

            def cell(dm: float, dg: float) -> float:
                moved = valuation_grids.shocked_set(m.aset, dm, dg)
                result = engine.project(m.history, moved, m.schedule, authorization=m.authorized)
                b = credit_metrics.RunBundle(g.b.run_id, g.b.input_hash, g.b.as_of, g.b.folder,
                                             valuation_grids.forecast_of(result))  # fmt: skip
                s = treasury_liquidity.schedule(con, args.cik, args.as_of, b, args.table, args.instruments)
                return per_share(b, s, g.d.wacc, g.d.growth)

            return valuation_grids.build(name, "gross margin", "revenue growth",
                                         valuation_grids.MARGIN_STEPS, valuation_grids.REVENUE_STEPS, cell)  # fmt: skip
        finally:
            con.close()

    done = _checked(args, g, "grid", work)
    if done is None:
        return EXIT_QA_FAILED
    grid, entry = done
    _gate_lines(args, g, entry, f"Value per share grid ({name})", "valued at")
    pct = lambda x, signed: f"{x:+.1%}" if signed else f"{x:.2%}"  # noqa: E731
    signed = name == "margin-growth"
    print(f"  base: WACC {g.d.wacc:.2%}, g {g.d.growth:.2%}, RONIC {g.d.ronic:.2%}; $ a share at {g.d.valuation_date}"
          + ("; steps sustained in every forecast year, drafts not scenarios" if signed else ""))  # fmt: skip
    corner = "WACC / g" if name == "wacc-growth" else "margin / growth"
    print(f"  {corner:<24}" + "".join(f"{pct(c, signed):>10}" for c in grid.cols))
    for r, row in zip(grid.rows, grid.cells, strict=True):
        print(f"  {pct(r, signed):<24}" + "".join(f"{'-' if x.value is None else f'{x.value:,.2f}':>10}" for x in row))
    for r, c, note in grid.refused:
        print(f"  - at {grid.row_label} {pct(r, signed)}, {grid.col_label} {pct(c, signed)}: {note}")
    print("Model output under recorded judgments; not a price target. Not investment advice.")
    runlog.finish(g.ticket, "shown", log=args.log, result={"grid": grid})
    return 0


def value_reverse_report(args: argparse.Namespace) -> int:
    """The sustained shift to revenue growth or gross margin at which the value per share equals the analyst's dated
    close, through the valuation gate, one run log entry with the price row in its settings (slice 7c; D-101)."""
    if args.assumptions is None:
        print("value reverse: --assumptions is required (the frozen set)", file=sys.stderr)
        return EXIT_NOT_FOUND
    driver = valuation_reverse.DRIVERS[args.solve_for]
    try:
        u = valuation_price.usable(args.cik, args.as_of, args.prices)
    except (OSError, ValueError) as exc:
        print(f"no price: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    p = u.price
    try:
        dividends = valuation_reverse.read_dividends(args.cik, p, args.dividends)
    except (OSError, ValueError) as exc:
        print(f"no dividends: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    m = _run_model(args, "value reverse")
    if isinstance(m, int):
        return m
    price_row = {"cik": p.cik, "price_date": p.price_date.isoformat(), "close": p.close, "currency": p.currency,
                 "shares_basis": p.shares_basis, "source_name": p.source_name, "source_url_or_ref": p.source_ref,
                 "recorded_by": p.recorded_by, "recorded_at": p.recorded_at.isoformat()}  # fmt: skip
    solving = {"method": "D-101", "solve_for": driver, "low": valuation_solver.LOW, "high": valuation_solver.HIGH,
               "step": valuation_solver.STEP, "tol": valuation_solver.TOL, "ftol": valuation_solver.FTOL,
               "dividends": [{"ex_date": d.ex_date.isoformat(), "amount": d.amount, "source": d.source}
                             for d in dividends]}  # fmt: skip
    loaded = {}
    g = _gated_dcf(args, f"value reverse {args.solve_for}", "reverse DCF", _bridge_inputs(args, loaded),
                   {"price": price_row, "reverse": solving})  # fmt: skip
    if isinstance(g, int):
        return g
    bal, sh, tax = loaded["bal"], loaded["sh"], g.v["marginal_tax_rate"]

    def work():
        valuation_reverse.require_price_date(p, g.d.valuation_date, args.as_of)
        valuation_grids.require_reproduces(valuation_grids.forecast_of(m.result), g.b.forecast)
        con = db.connect(args.db)
        try:

            def value_at(x: float) -> float:
                moved = valuation_reverse.shift(m.aset, driver, x)
                result = engine.project(m.history, moved, m.schedule, authorization=m.authorized)
                b = credit_metrics.RunBundle(g.b.run_id, g.b.input_hash, g.b.as_of, g.b.folder,
                                             valuation_grids.forecast_of(result))  # fmt: skip
                s = treasury_liquidity.schedule(con, args.cik, args.as_of, b, args.table, args.instruments)
                d, years, stub_end = _dcf_from(b, s, g.d.wacc, g.d.growth, g.d.ronic, g.rf)
                per_share = _bridge_from(b, d, years, stub_end, bal, sh, tax, g.w.ke, args.as_of).per_share
                return valuation_reverse.rolled(per_share, d.valuation_date, p.price_date, g.w.ke, dividends)

            return valuation_reverse.solve(driver, p, value_at)
        finally:
            con.close()

    done = _checked(args, g, "reverse DCF", work)
    if done is None:
        return EXIT_QA_FAILED
    r, entry = done
    sol = r.solution
    _gate_lines(args, g, entry, f"Reverse DCF ({args.solve_for})", "valued at")
    print(f"  close {p.close:,.2f} {p.currency} on {p.price_date} ({p.source_name}; recorded by {p.recorded_by}); "
          f"value rolled to that date at the cost of equity {g.w.ke:.2%}")  # fmt: skip
    paid = valuation_reverse.between(dividends, g.d.valuation_date, p.price_date)
    listed = "; ".join(f"${x.amount:,.3f} ex {x.ex_date} ({x.source})" for x in paid)
    print(
        f"  dividends ex between the valuation date and the close: {listed or f'none cited in {args.dividends} (L101)'}"
    )
    print(f"  base: WACC {g.d.wacc:.2%}, g {g.d.growth:.2%}, RONIC {g.d.ronic:.2%}; base value ${r.base_value:,.2f} "
          f"a share, {r.base_value / p.close - 1:+.1%} against the close")  # fmt: skip
    years = range(g.years[0].fiscal_year, g.years[0].fiscal_year + m.aset.horizon_years)  # the set's forecast years
    base_path = valuation_reverse.implied_path(m.aset, driver, 0.0)
    lo, hi, step, tol = (x * 100 for x in (valuation_solver.LOW, valuation_solver.HIGH, valuation_solver.STEP,
                                           valuation_solver.TOL))  # fmt: skip
    print(f"  one shift to {driver.replace('_', ' ')} in every forecast year, {lo:+.0f} to {hi:+.0f} points every "
          f"{step:.1f}, roots to {tol:.4f} point ({sol.trials} trials): {sol.status.replace('_', ' ')}")  # fmt: skip
    print(f"  {'year':<30}" + "".join(f"{'FY' + str(y):>9}" for y in years))
    print(f"  {'base':<30}" + "".join(f"{v:>9.2%}" for v in base_path))
    for root in sol.roots:
        path = valuation_reverse.implied_path(m.aset, driver, root.x)
        touch = ", touch" if root.kind == valuation_solver.TOUCH else ""
        print(f"  {f'implied, shift {root.x * 100:+.4f} points{touch}':<30}" + "".join(f"{v:>9.2%}" for v in path))
        print(f"    value there ${p.close + root.residual:,.2f} against the close {p.close:,.2f} "
              f"(residual {root.residual:+.4f})")  # fmt: skip
    for gap in sol.gaps:
        print(f"  - refused at a shift of {gap.x * 100:+.1f} points: {gap.reason}")
    for un in sol.unresolved:
        print(f"  - unresolved between {un.low * 100:+.1f} and {un.high * 100:+.1f} points: {un.reason}")
    if not sol.complete:
        print("  The search is not complete: a root could lie where trials were refused or unresolved.")
    print("What the model would need to match the price, every other judgment at base; a draft, not a forecast or a "
          "view on the market. Not investment advice.")  # fmt: skip
    paths = {f"{root.x:.10f}": valuation_reverse.implied_path(m.aset, driver, root.x) for root in sol.roots}
    runlog.finish(g.ticket, "shown", log=args.log, result={"reverse": r, "implied_paths": paths,
                                                           "years": list(years)})  # fmt: skip
    return 0


def value_comps_inputs_report(args: argparse.Namespace) -> int:
    """Read-only: each approved peer's comps inputs at the cutoff and whether it passes the comps QA (8c-ii; D-108)."""
    if not args.db.exists():
        print(f"{args.db} not found; build the peers with `aegis build` first", file=sys.stderr)
        return EXIT_NOT_FOUND
    try:
        peers = [p for p in valuation_peers.read_peers(args.peers) if p.status == valuation_peers.APPROVED]
        sources = valuation_comps_inputs.read_map(args.map)
    except (OSError, ValueError) as exc:
        print(f"no comps inputs: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        results = valuation_comps_inputs.for_peers(con, peers, sources, args.as_of)
    finally:
        con.close()
    print(f"Comps inputs at cutoff {args.as_of} ($m; EPS $ a share; shares in millions; last twelve months; D-107)")
    heads = ("revenue", "op. income", "D&A", "EPS", "cash", "debt", "NCI", "shares")
    print(f"  {'peer':<6}{'filing used':<22}" + "".join(f"{h:>11}" for h in heads) + "  QA")
    for p, r, why in results:
        if r is None:
            print(f"  {p.ticker:<6}{'-':<22}" + "".join(f"{'-':>11}" for _ in heads) + f"  dropped: {why}")
            continue
        cells = []
        for k in valuation_comps_inputs.DURATIONS + valuation_comps_inputs.INSTANTS:
            v = r.values.get(k)
            cells.append("-" if v is None else f"{v:,.2f}" if k == "diluted_eps" else f"{v / 1_000_000:,.1f}")
        failed = [c.name for c in r.checks if not c.passed]
        used = f"{r.filing.form} to {r.filing.period_end}"
        qa = "  pass" if not failed else f"  dropped: {', '.join(failed)}"
        print(f"  {p.ticker:<6}{used:<22}" + "".join(f"{c:>11}" for c in cells) + qa)
    kept = sum(r is not None and r.passed for _, r, _ in results)
    print(
        f"  {kept} of {len(results)} approved peers pass the comps QA (D-106); dropped peers are recorded, not patched"
    )
    if kept < valuation_peers.MIN_PEERS:
        print(f"  fewer than {valuation_peers.MIN_PEERS} peers pass: comps are not shown at this cutoff (CC7)")
    print("Reported figures, point in time; no prices and no multiples yet (8d). Not investment advice.")
    return 0 if kept >= valuation_peers.MIN_PEERS else EXIT_QA_FAILED


def value_multiples_report(args: argparse.Namespace) -> int:
    """Read-only: each passing peer's trading multiples at its close on the price date (8d; D-109)."""
    if not args.db.exists():
        print(f"{args.db} not found; build the peers with `aegis build` first", file=sys.stderr)
        return EXIT_NOT_FOUND
    try:
        peers = [p for p in valuation_peers.read_peers(args.peers) if p.status == valuation_peers.APPROVED]
        sources = valuation_comps_inputs.read_map(args.map)
        valuation_price.read_prices(args.prices)
    except (OSError, ValueError) as exc:
        print(f"no multiples: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        results = valuation_comps_inputs.for_peers(con, peers, sources, args.as_of)
    finally:
        con.close()
    print(f"Peer multiples at the {args.as_of} close (last twelve months; $m; D-102, D-109)")
    heads = ("close", "mkt value", "EV", "EV/rev", "EV/EBITDA", "P/E")
    print(f"  {'peer':<6}" + "".join(f"{h:>11}" for h in heads) + "  note")
    shown = 0
    for p, m, why, by in valuation_multiples.for_peers(results, args.prices, args.as_of):
        if m is None:
            print(f"  {p.ticker:<6}" + "".join(f"{'-':>11}" for _ in heads) + f"  {why}")
            continue
        cells = [f"{m.close:,.2f}", f"{m.market_value / 1_000_000:,.1f}", f"{m.ev / 1_000_000:,.1f}"]
        cells += ["n/m" if m.values[k] is None else f"{m.values[k]:,.1f}x" for k in valuation_multiples.MULTIPLES]
        print(f"  {p.ticker:<6}" + "".join(f"{c:>11}" for c in cells) + f"  close by {by}")
        shown += 1
    print(
        f"  {shown} of {len(results)} approved peers have multiples; n/m = not meaningful (a loss or EV not positive)"
    )
    if shown < valuation_peers.MIN_PEERS:
        print(f"  fewer than {valuation_peers.MIN_PEERS} peers: comps are not shown at this date (CC7)")
    print("Closes are typed locally, never fetched (D-003). A cross-check, not a valuation. Not investment advice.")
    return 0 if shown >= valuation_peers.MIN_PEERS else EXIT_QA_FAILED


def value_comps_report(args: argparse.Namespace) -> int:
    """Read-only: the peer quartiles and the Hershey value per share they imply, beside its close (8e-ii; D-111)."""
    for path in (args.db, args.subject_db):
        if not path.exists():
            print(f"{path} not found; build it with `aegis build` first", file=sys.stderr)
            return EXIT_NOT_FOUND
    try:
        peers = [p for p in valuation_peers.read_peers(args.peers) if p.status == valuation_peers.APPROVED]
        sources = valuation_comps_inputs.read_map(args.map)
        close = valuation_price.usable(valuation_peers.SUBJECT, args.as_of, args.prices).price
        if close.price_date != args.as_of:
            raise ValueError(f"Hershey's latest close is {close.price_date}, not {args.as_of}")
        con = duckdb.connect(str(args.subject_db), read_only=True)
        try:
            subject, used = valuation_comps.subject(con, sources, args.as_of, args.shares, args.subject_eps)
        finally:
            con.close()
    except (OSError, ValueError) as exc:
        print(f"no comps: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    con = duckdb.connect(str(args.db), read_only=True)
    try:
        results = valuation_comps_inputs.for_peers(con, peers, sources, args.as_of)
    finally:
        con.close()
    rows = valuation_multiples.for_peers(results, args.prices, args.as_of)
    have = [m for _, m, _, _ in rows if m is not None]
    print(f"Comps cross-check at the {args.as_of} close (last twelve months; D-102, D-110, D-111, D-114)")
    print(
        f"  Hershey: close ${close.close:,.2f} ({close.recorded_by}); inputs from its {used.form} to {used.period_end};"
    )
    print(f"  shares {subject.shares:,.0f} (basic: common outstanding + Class B, from {args.shares})")
    names = ", ".join(p.ticker for p, m, _, _ in rows if m is not None) or "none"
    print(f"  peers with multiples: {names} ({len(have)} of {len(rows)} approved)")
    for p, m, why, _ in rows:
        if m is None:
            print(f"    {p.ticker}: {why}")
    own = valuation_multiples.multiples_of(subject, Decimal(str(close.close)))
    widths = (9, 8, 9, 9, 9, 10, 9, 9)
    heads = ("Hershey", "usable", "Q1", "median", "Q3", "$/sh Q1", "median", "Q3")
    print(f"  {'multiple':<11}" + "".join(f"{h:>{w}}" for h, w in zip(heads, widths, strict=True)))
    labels = {"ev_revenue": "EV/revenue", "ev_ebitda": "EV/EBITDA", "pe": "P/E"}
    for r in valuation_comps.ranges(have, subject):
        mine = own[r.multiple]
        cells = [f"{mine:,.1f}x" if mine is not None else "n/a", str(r.usable)]
        cells += [f"{q:,.1f}x" for q in r.quartiles] if r.quartiles else ["-"] * 3
        cells += [f"{v:,.2f}" for v in r.per_share] if r.per_share else ["-"] * 3
        note = "" if r.quartiles else f"  fewer than {valuation_comps.QUARTILE_MIN} meaningful peers"
        if r.indicative:
            note = f"  indicative: {r.usable} meaningful peers, below {valuation_peers.MIN_PEERS}"
        if r.quartiles and not r.per_share:
            note += "  (Hershey's basis is not available)"
        print(f"  {labels[r.multiple]:<11}" + "".join(f"{c:>{w}}" for c, w in zip(cells, widths, strict=True)) + note)
    if len(have) < valuation_peers.MIN_PEERS:
        print(f"  fewer than {valuation_peers.MIN_PEERS} peers with multiples: no comps at this date (CC7)")
    print("A cross-check beside the DCF, never blended into it.")
    if subject.diluted_eps is None:
        print("Hershey's P/E is n/a: its diluted EPS is reported per share class only (D-111).")
    else:
        eps = f"${subject.diluted_eps:,.2f}"
        print(
            f"Hershey's P/E uses its listed Common stock's LTM diluted EPS, {eps} (cited, {args.subject_eps}; D-114)."
        )
    print("Closes are typed locally, never fetched (D-003). Not investment advice.")
    return _evidence(
        args,
        "value comps",
        0 if len(have) >= valuation_peers.MIN_PEERS else EXIT_QA_FAILED,
        {
            "subject": subject,
            "multiples": own,
            "peers": [(p.ticker, m) for p, m, _, _ in rows],
            "ranges": valuation_comps.ranges(have, subject),
            "close": close,
        },
    )


def value_peers_report(args: argparse.Namespace) -> int:
    """Read-only: the comps peer list, each peer's status, and whether the peer download plan matches it (8a; D-103)."""
    try:
        peers = valuation_peers.read_peers(args.peers)
        valuation_peers.require_plan_matches(peers, ingest_plan.load(args.plan))
    except (OSError, ValueError) as exc:
        print(f"no peer list: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    print(f"Comps peers in {args.peers} (proposed by Claude, D-102; Guohuan approves; CIKs confirmed at 8b)")
    print(f"  {'ticker':<7}{'CIK':>9}  {'fiscal year ends':<17}{'status':<36}name")
    for p in peers:
        who = f" by {p.approved_by} on {p.approved_on}" if p.approved_on else ""
        print(f"  {p.ticker:<7}{p.cik:>9}  {p.fiscal_year_end:<17}{p.status + who:<36}{p.name}")
    counts = {s: sum(p.status == s for p in peers) for s in (valuation_peers.APPROVED, valuation_peers.PENDING,
                                                             valuation_peers.REJECTED)}  # fmt: skip
    print(f"  {counts['approved']} approved, {counts['pending']} pending, {counts['rejected']} rejected; "
          f"{args.plan} downloads exactly the peers not rejected")  # fmt: skip
    if counts["pending"]:
        print("  Nothing is downloaded for a peer until Guohuan approves it (`aegis ingest` refuses).")
    return 0


def value_price_report(args: argparse.Namespace) -> int:
    """Read-only: the analyst's close usable at the cutoff, from the local price input (slice 7a; D-099)."""
    try:
        u = valuation_price.usable(args.cik, args.as_of, args.prices)
    except (OSError, ValueError) as exc:
        print(f"no price: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    p = u.price
    print(f"Price for CIK {args.cik} at cutoff {args.as_of}: close {p.close:,.2f} {p.currency} on {p.price_date} "
          f"({p.shares_basis} stock)")  # fmt: skip
    print(f"  source: {p.source_name}, {p.source_ref}")
    print(
        f"  recorded by {p.recorded_by} at {p.recorded_at.isoformat()} in {args.prices} (local, not committed; D-003)"
    )
    if u.later:
        print(f"  {u.later} later row(s) dated after the cutoff ignored (point in time)")
    print("Analyst-supplied input; the platform does not fetch prices. Not investment advice.")
    return 0


def value_wacc_report(args: argparse.Namespace) -> int:
    """Read-only: WACC at the cutoff from the market rates usable then and the cited inputs (slice 6b-i; D-093)."""
    try:
        inputs = valuation_wacc.read_inputs(args.as_of, args.inputs)
    except (OSError, ValueError) as exc:
        print(f"no WACC: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    con = db.connect(args.db)
    try:
        rates = valuation_wacc.market_rates(
            macro.latest_values(con, args.as_of, (valuation_wacc.RF, valuation_wacc.KD))
        )
        instruments = debt.read_instruments(args.debt)
        mine = instruments[instruments.cik == args.cik]
        coupon = valuation_wacc.weighted_coupon(mine, args.cik, _usable_accessions(con, mine.accession, args.as_of))
    except (OSError, ValueError) as exc:
        print(f"no WACC: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    finally:
        con.close()
    (rf, rf_on), (kd, kd_on) = rates[valuation_wacc.RF], rates[valuation_wacc.KD]
    v = {k: x.value for k, x in inputs.items()}
    w = valuation_wacc.compute(
        rf, v["erp"], v["beta_unlevered"], v["target_debt_to_equity"], v["marginal_tax_rate"], kd
    )
    print(f"WACC for CIK {args.cik} at {args.as_of} (an input to valuation, not a value)")
    print(f"  risk-free rate      {w.rf:7.2%}  DGS10 observed {rf_on}, usable at the cutoff")
    labels = (("erp", "equity risk premium"), ("beta_unlevered", "unlevered beta"),
              ("target_debt_to_equity", "target D/E"), ("marginal_tax_rate", "marginal tax rate"))  # fmt: skip
    for key, label in labels:
        x = inputs[key]
        shown = f"{x.value:7.2%}" if x.unit == "ratio" else f"{x.value:7.2f}"
        print(f"  {label:<20}{shown}  {x.source}, published {x.published}; approved by {x.approved_by}")
    print(f"  relevered beta      {w.beta_levered:7.2f}  beta_U x (1 + (1 - t) x D/E)")
    print(f"  cost of equity      {w.ke:7.2%}  rf + beta x ERP")
    print(f"  cost of debt        {w.kd:7.2%}  HQMCB10YR observed {kd_on}: a proxy, not Hershey's own yield")
    print(f"  after tax           {w.kd_after_tax:7.2%}")
    print(f"  weights             E/V {w.equity_weight:.1%}, D/V {w.debt_weight:.1%} (from the target D/E)")
    print(f"  WACC                {w.wacc:7.2%}")
    if coupon:
        print(f"  comparison: the cited notes at {coupon[1]} ({coupon[2]:,.1f} $m) carry a weighted coupon of "
              f"{coupon[0]:.2%} (historical, not an input)")  # fmt: skip
    return _evidence(args, "value wacc", 0, {"wacc": w, "inputs": v, "rf": [rf, rf_on], "kd_proxy": [kd, kd_on]})


def credit_risk_report(args: argparse.Namespace) -> int:
    """Read-only: the qualitative risk template, the latest assessment dated on or before the cutoff, each factor's
    score, reason and evidence, and the unweighted family means (M3 increment 4, slice 4e; D-088)."""
    try:
        a = credit_risk.assessment(args.cik, args.as_of, credit_risk.read_rubric(args.rubric),
                                   credit_risk.read_scores(args.scores))  # fmt: skip
    except (OSError, ValueError) as exc:
        print(f"no risk assessment: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    (_, first), *_ = a.rows
    print(f"Risk template for CIK {args.cik} at {args.as_of}: the assessment dated {a.as_of} ({credit_risk.LABEL})")
    print(f"  scored by {first.scored_by}, {first.scored_in}")
    for family in credit_risk.FAMILIES:
        print(f"\n{family.capitalize()} risk (unweighted mean {a.mean(family):.1f})")
        for f, s in a.rows:
            if f.family == family:
                print(f"  {f.factor_id} {f.factor}: {s.score}")
                print(f"      reason: {s.reason}")
                print(f"      evidence: {s.evidence}")
                print(f"      rubric: 1 = {f.anchors[0]}; 3 = {f.anchors[1]}; 5 = {f.anchors[2]}")
    print("Qualitative judgment on figures Aegis computed at the cutoff; not a credit rating and not a forecast.")
    means = {f: a.mean(f) for f in dict.fromkeys(fac.family for fac, _ in a.rows)}
    return _evidence(args, "credit risk", 0, {"assessment": a, "family_means": means})


def _metric_cell(v: credit_metrics.MetricValue | None) -> str:
    if v is None:
        return ""
    if v.value is None:
        return "n.a." if v.note == credit_metrics.NOT_AVAILABLE else "n.m."
    return f"{v.value:.2f}" + (" (net cash)" if v.note == credit_metrics.NET_CASH else "")


def _resolve_run(args: argparse.Namespace, run_root: Path) -> credit_metrics.RunBundle:
    """The named kept run with --run (slice 4b; D-082), else the verified base run current.json names."""
    if args.run:
        b = credit_metrics.resolve_named_run(args.run, args.cik, args.as_of)
    else:
        b = credit_metrics.resolve_run(run_root, args.cik, args.as_of)
    return _used(args, b)


def _used(args: argparse.Namespace, b: credit_metrics.RunBundle) -> credit_metrics.RunBundle:
    """Note a run a command read, for its evidence line (slice 10a-ii; D-118)."""
    args.__dict__.setdefault("_runs", []).append(b)
    return b


HSY_REFERENCE_ZIP = Path("data/raw/sec/2026-12-14-2/hsy") / (
    "Archives__edgar__data__47111__000162828026008586__0001628280-26-008586-xbrl.zip"
)
HSY_PRIOR_ZIP = HSY_REFERENCE_ZIP.parent / (
    "Archives__edgar__data__47111__000004711125000014__0000047111-25-000014-xbrl.zip"
)
EVIDENCE_SKIP = {"func", "log", "_runs", "command", "group", "sub"}


def _evidence(args: argparse.Namespace, command: str, code: int, result: dict, extra: dict | None = None,
              started_from: dict | None = None) -> int:  # fmt: skip
    """With --log, one evidence line for this read-only command (slice 10a-ii; D-118): every file argument's SHA-256,
    each run read (its record file, run id and input hash), the other settings, the exit code and the figures. A
    command that cannot be recorded fails rather than pass unlogged. Returns the exit code."""
    log = getattr(args, "log", None)
    if log is None:
        return code
    files, settings = {}, {}
    for name, value in sorted(vars(args).items()):
        if name in EVIDENCE_SKIP or callable(value):
            continue
        if isinstance(value, Path | str) and Path(value).is_file():
            files[name] = Path(value)
        elif isinstance(value, Path):
            settings[name] = str(value)
        else:
            settings[name] = value
    runs = []
    for b in getattr(args, "_runs", []):
        files[f"run {b.run_id}"] = Path(b.folder) / "model.run.json"
        runs.append({"run_id": b.run_id, "input_hash": b.input_hash, "folder": str(b.folder)})
    settings["runs"] = runs
    files |= extra or {}  # further files the command read, such as filing zips (slice 4f)
    try:
        entry = runlog.evidence(command, args.cik if hasattr(args, "cik") else valuation_peers.SUBJECT, args.as_of,
                                files, settings, {"exit": code, **result}, log=log,
                                started_from=started_from)  # fmt: skip
    except (OSError, ValueError) as exc:
        print(f"no evidence line: {exc}", file=sys.stderr)
        return EXIT_QA_FAILED
    print(f"evidence: run log entry {entry[:12]} in {log}")
    return code


def _default_out(args: argparse.Namespace) -> Path | None:
    """outputs/<ticker>, the ticker named for the CIK in the ingest plan (Codex T2); None without one."""
    try:
        companies = ingest_plan.load(args.ingest_config).companies
    except (OSError, ValueError):  # a missing or invalid plan (tomllib's errors are ValueErrors)
        return None
    ticker = next((c.ticker for c in companies if c.cik == args.cik), None)
    return Path("outputs") / ticker.lower() if ticker else None


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _plain(x: object) -> object:
    """A table value as JSON: numpy scalars as Python numbers, NaN as null, anything else as text."""
    x = x.item() if hasattr(x, "item") else x
    if isinstance(x, float) and math.isnan(x):
        return None
    return x if x is None or isinstance(x, bool | int | float | str) else str(x)


def _validation(run: ModelRun) -> tuple[bool, str, dict]:
    """The engine's checks and the D-006 benchmark (K1): passed or not, the text the workbook shows, and the run
    record's account of them (Codex T4)."""
    checks, bench = run.result.checks, run.bench
    bad_checks, bad_bench = checks[checks.status != "pass"], bench[bench.status != "pass"]
    passed = bad_checks.empty and bad_bench.empty
    counts = (f"engine checks {len(checks) - len(bad_checks)}/{len(checks)}, D-006 benchmark "
              f"{len(bench) - len(bad_bench)}/{len(bench)}")  # fmt: skip
    names = [f"{r.check} FY{r.fiscal_year}" for r in bad_checks.itertuples()]
    names += [f"benchmark {r.conclusion}" for r in bad_bench.itertuples()]
    shown = ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")
    text = f"passed: {counts} ({RUN_RECORD})" if passed else f"FAILED: {counts}; {shown}; see {RUN_RECORD}"
    record = {
        "status": "passed" if passed else "failed",
        "checks": {"passed": len(checks) - len(bad_checks), "total": len(checks),
                   "failed": [{k: _plain(getattr(r, k)) for k in ("fiscal_year", "check", "residual", "tolerance")}
                              for r in bad_checks.itertuples()]},
        "benchmark": {"passed": len(bench) - len(bad_bench), "total": len(bench),
                      "failed": [{k: _plain(getattr(r, k)) for k in benchmark.COLUMNS}
                                 for r in bad_bench.itertuples()]},
    }  # fmt: skip
    return passed, text, record


def _publish(out: Path, run_id: str, write) -> tuple[Path, dict]:
    """Write one run into a staging folder, publish it whole as runs/<run id>, then point current.json at it
    (Codex T3): an interrupted run leaves the previous run current and complete. A run whose reconciliation (Y4) or
    validation (AA4, D-060) failed is kept at runs/<run id> but never made current."""
    runs = out / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=runs))
    try:
        record = write(staging)
        staging.chmod(0o755)  # mkdtemp makes it private to its owner
        final = runs / run_id
        os.rename(staging, final)  # one step: the folder appears complete or not at all
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)  # only the staging folder this run made
        raise
    pointer, temporary = out / CURRENT, out / f".{CURRENT}.{run_id}"
    files = {"workbook": WORKBOOK, "manifest": MANIFEST, "run_record": RUN_RECORD,
             "forecast": runrecord.FORECAST, "assumptions": runrecord.ASSUMPTIONS}  # fmt: skip
    reconciled = record["reconciliation"]
    if reconciled["status"] == reconciliation.FAILED or record["validation"]["status"] != "passed":
        return final, record  # Codex Y4, and AA4 for validation (D-060): kept; the pointer stays as it was
    if reconciled["status"] != reconciliation.NOT_RUN:
        files |= {"recalculated": reconciliation.RECALCULATED, "reconciliation": reconciliation.REPORT}
    current = {
        "run_id": run_id,
        "run": f"runs/{run_id}",
        **{k: f"runs/{run_id}/{v}" for k, v in files.items()},
        "workbook_sha256": record["workbook"]["sha256"],
        "validation": record["validation"]["status"],
        "publication": record["publication"],
        "reconciliation": reconciled["status"],
    }
    try:
        temporary.write_text(json.dumps(current, indent=2) + "\n")
        os.replace(temporary, pointer)  # atomic: the pointer names the old run or the new one
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise OSError(f"{final} was written, but {pointer} could not be updated ({exc})") from exc
    return final, record


def workbook_report(args: argparse.Namespace) -> int:
    """Write the model as the live-formula workbook, with its formula manifest, run record and the engine's values
    (M2, D-049, D-053)."""
    out = args.out or _default_out(args)
    if out is None:
        print(f"workbook: no ticker for CIK {args.cik} in {args.ingest_config}; pass --out", file=sys.stderr)
        return EXIT_NOT_FOUND
    code = runrecord.code_version()
    if code["state"] != "clean" and not args.allow_dirty:  # Codex X3: verified runs come from a clean checkout
        changed = ", ".join(code["dirty_paths"][:3]) + (" ..." if len(code["dirty_paths"]) > 3 else "")
        print(f"workbook: the code is {code['state']}{f' ({changed})' if changed else ''}; commit first, or pass "
              "--allow-dirty to publish an unverified draft (D-053)", file=sys.stderr)  # fmt: skip
        return EXIT_NOT_FOUND
    if not args.reconcile:
        return _workbook(args, Path(out), code, None, None)
    scratch = Path(tempfile.mkdtemp(prefix="aegis-libreoffice-"))
    try:
        try:  # Codex Y4: no pinned LibreOffice, nothing published
            lo = recalc.pinned(scratch / "profile")
        except (LookupError, ValueError, OSError, subprocess.SubprocessError) as exc:
            print(f"workbook: {exc}; nothing was published (--reconcile, D-054)", file=sys.stderr)
            return EXIT_NOT_FOUND
        return _workbook(args, Path(out), code, lo, scratch)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)  # the disposable profile and the conversion folder


def _workbook(args: argparse.Namespace, out: Path, code: dict, lo: recalc.LibreOffice | None,
              scratch: Path | None) -> int:  # fmt: skip
    """Build, record and publish one run; with `lo`, recalculate and reconcile it before publishing (D-054)."""
    run = _run_model(args, "workbook")
    if isinstance(run, int):
        return run
    passed, validation, checked = _validation(run)
    publication = runrecord.publication(code)
    created = datetime.now(UTC)
    run_id = f"{created:%Y%m%dT%H%M%S.%fZ}-{run.result.input_hash[:12]}"
    history, aset = run.history, run.aset
    tables = {"debt": args.debt, "buybacks": args.buybacks, "events": args.events,
              "contributions": args.contributions, "windows": args.windows,
              **({"assumptions": args.assumptions} if args.assumptions else {})}  # fmt: skip
    con = duckdb.connect(str(args.db), read_only=True)
    try:  # J1, Codex X3: each history value back to its fact or override and raw snapshot
        sources = runrecord.history_sources(con, history)
        snaps, used = runrecord.snapshots(con, sources), runrecord.overrides(con, sources)
    except (ValueError, duckdb.Error) as exc:
        print(f"workbook: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    finally:
        con.close()
    fingerprints = {"history": history.fingerprint(), "schedule": run.schedule.fingerprint(),
                    "authorization": run.authorized.fingerprint()}  # fmt: skip
    inputs = runrecord.inputs_manifest(code=code, history=history, aset=aset, result=run.result, sources=sources,
                                       snaps=snaps, used_overrides=used, tables=tables, interest_basis="opening",
                                       fingerprints=fingerprints)  # fmt: skip
    inputs["db"] = str(args.db)

    def write(folder: Path) -> dict:
        built = excel.build_workbook(history, aset, run.schedule, folder / WORKBOOK, authorization=run.authorized,
                                     run_id=run_id, validation=validation, publication=publication)  # fmt: skip
        if built.input_hash != run.result.input_hash:
            raise ValueError("the workbook was built beside a different engine run")
        forecast, assumed = runrecord.forecast_rows(run.result), runrecord.assumption_rows(aset)
        runrecord.write_csv(folder / runrecord.FORECAST, runrecord.FORECAST_FIELDS, forecast)
        runrecord.write_csv(folder / runrecord.ASSUMPTIONS, runrecord.ASSUMPTION_FIELDS, assumed)
        reconciled = {"status": reconciliation.NOT_RUN}
        if lo is not None:
            reconciled = _reconcile(lo, scratch / run_id, folder, built, forecast, inputs["history"], history.base_year)
        with open(folder / MANIFEST, "w", newline="") as fh:
            rows = csv.writer(fh, lineterminator="\n")
            rows.writerow(["run_id", "sheet", "cell", "line", "fiscal_year"])
            for m in built.manifest:
                rows.writerow([run_id, m.sheet, m.cell, m.line, "" if m.fiscal_year is None else m.fiscal_year])
        record = {
            "record_version": runrecord.RECORD_VERSION, "publication": publication,
            "run_id": run_id, "created_at": created.isoformat(timespec="seconds"), "command": ["aegis", *args.argv],
            "cik": history.cik, "as_of": args.as_of.isoformat(), "scenario": aset.scenario,
            "assumption_set_id": aset.set_id, "status": aset.status, "label": aset.label,
            "draft": aset.status != "approved", "pending_judgments": list(aset.pending_judgments()),
            "opening_balance_sheet": history.accession[("BS", history.base_year)],
            "engine_version": engine.ENGINE_VERSION, "input_hash": built.input_hash, "workbook_slice": excel.SLICE,
            "workbook": {"file": WORKBOOK, "sha256": _sha256(folder / WORKBOOK),
                         "content_sha256": excel.content_hash(folder / WORKBOOK),
                         "formula_cells": len(built.manifest)},
            "manifest": {"file": MANIFEST, "sha256": _sha256(folder / MANIFEST), "rows": len(built.manifest)},
            "sidecars": {name: {"file": file, "sha256": _sha256(folder / file), "rows": len(rows)}
                         for name, file, rows in (("forecast", runrecord.FORECAST, forecast),
                                                  ("assumptions", runrecord.ASSUMPTIONS, assumed))},
            "input_manifest_sha256": runrecord.manifest_hash(inputs),
            "inputs": inputs,
            "validation": checked,
            "reconciliation": reconciled,
        }  # fmt: skip
        (folder / RUN_RECORD).write_text(json.dumps(record, indent=2) + "\n")
        return record

    _print_identity(args, run)
    try:
        folder, record = _publish(out, run_id, write)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"workbook: {exc}; the current run is unchanged", file=sys.stderr)
        return EXIT_NOT_FOUND
    print(f"validation: {validation}")
    reconciled = record["reconciliation"]
    if reconciled["status"] != reconciliation.NOT_RUN:
        largest = reconciled["largest_residual"]
        print(f"reconciliation: {reconciled['status']}: {reconciled['compared']} of {reconciled['eligible']} formula "
              f"cells compared (the statements and the valve), largest residual "
              f"{'none' if largest is None else f'{largest:.1e}'} $m, {reconciled['problems']} problems; workbook "
              f"health {reconciled['health']['status']}; LibreOffice {lo.version}")  # fmt: skip
    print(f"publication: {publication} (code {code['state']}{', ' + code['commit'][:12] if code['commit'] else ''})")
    for name, file in (("workbook", WORKBOOK), ("manifest", MANIFEST), ("run record", RUN_RECORD),
                       ("forecast", runrecord.FORECAST), ("assumptions", runrecord.ASSUMPTIONS)):  # fmt: skip
        print(f"{name}: {folder / file}")
    if reconciled["status"] != reconciliation.NOT_RUN:
        for name, file in (("recalculated", reconciliation.RECALCULATED), ("reconciliation", reconciliation.REPORT)):
            print(f"{name}: {folder / file}")
    failed = [why for why, bad in (("reconciliation failed", reconciled["status"] == reconciliation.FAILED),
                                   ("validation failed", not passed)) if bad]  # fmt: skip
    if failed:  # kept, never current (Codex Y4; AA4, D-060)
        state = "still names the previous run" if (out / CURRENT).exists() else "is not written: no run here passed"
        print(f"current run unchanged: {out / CURRENT} {state} ({', '.join(failed)})")
        return EXIT_QA_FAILED
    print(f"current run: {out / CURRENT} -> runs/{run_id}")
    return 0


def _reconcile(lo: recalc.LibreOffice, work: Path, folder: Path, built: excel.Built, forecast: list[tuple],
               history: list[dict], base_year: int) -> dict:  # fmt: skip
    """Recalculate the staged workbook with the pinned LibreOffice, keep the copy beside it (Codex Y1), check its
    health and reconcile its values with the engine's (Y2, Y6): the run record's account."""
    work.mkdir(parents=True)
    shutil.copyfile(folder / WORKBOOK, work / WORKBOOK)
    shutil.move(lo.recalculate(work / WORKBOOK, work / "out"), folder / reconciliation.RECALCULATED)
    copy = folder / reconciliation.RECALCULATED
    health = reconciliation.health_summary(recalc.health(built.manifest, folder / WORKBOOK, copy))
    cells = [reconciliation.Cell(m.sheet, m.cell, m.line, m.fiscal_year) for m in built.manifest]
    engine_values = [dict(zip(runrecord.FORECAST_FIELDS, r, strict=True)) for r in forecast]
    rows, summary = reconciliation.reconcile(cells, engine_values, history, base_year, recalc.cached(copy).value)
    reconciliation.write(folder / reconciliation.REPORT, rows)
    passed = summary["numbers"] == reconciliation.PASSED and health["status"] == "clean"
    return {
        "status": reconciliation.PASSED if passed else reconciliation.FAILED,
        "libreoffice": {"version": lo.version, "build": lo.build},
        "recalculated": {"file": reconciliation.RECALCULATED, "sha256": _sha256(copy)},
        "report": {"file": reconciliation.REPORT, "sha256": _sha256(folder / reconciliation.REPORT),
                   "rows": len(rows)},
        "tolerance": {"abs_floor": reconciliation.ABS_FLOOR, "rel": reconciliation.REL},
        "health": health,
        **summary,
    }  # fmt: skip


def excel_prepare_report(args: argparse.Namespace) -> int:
    """Two copies of the verified base run's workbook for native Excel, what must come out, and the steps (D-243)."""
    root = args.run_root or _default_out(args)
    if root is None:
        print(f"no ticker for CIK {args.cik} in {args.ingest_config}; pass --run-root", file=sys.stderr)
        return EXIT_NOT_FOUND
    if args.out.exists():
        print(f"excel prepare: {args.out} is there already; name a new folder with --out", file=sys.stderr)
        return EXIT_NOT_FOUND
    run = _run_model(args, "excel prepare")
    if isinstance(run, int):
        return run

    def project(aset: assumptions.AssumptionSet) -> engine.ModelResult:
        return engine.project(run.history, aset, run.schedule, authorization=run.authorized)

    try:
        change = native.Change.parse(args.change)
        folder = credit_metrics.resolve_run(root, args.cik, args.as_of).folder
        expected = native.prepare(folder, run.aset, project, change, args.out)
    except (OSError, ValueError) as exc:
        print(f"excel prepare: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    where, opened, changed = expected["change"], args.out / native.OPENED, args.out / native.CHANGED
    sheet, cell = where["cell"].split("!")
    print(f"run {expected['run_id']}: two copies of its workbook and the engine's values are in {args.out}")
    print(f"\n1. Open {opened} in Excel. Compare these cells, save the file, and close it.")
    _print_look(expected["look"], "opened")
    print(f"\n2. Open {changed} in Excel. On the sheet {sheet}, type {where['to']:g} in the cell {cell} "
          f"({where['input']}, FY{where['fiscal_year']}; it is {where['from']:.4f} now) and press Enter.\n"
          "   Compare these cells, save the file, and close it.")  # fmt: skip
    _print_look(expected["look"], "changed")
    print(f"\n3. Run: aegis excel check --folder {args.out}")
    return 0


def _print_look(look: list[dict], name: str) -> None:
    names = excel.labels() | {native.FLAGS: excel.COUNTS[native.FLAGS]}
    for r in look:
        what = names[r["line"]] + (f", FY{r['fiscal_year']}" if r["fiscal_year"] else "")
        print(f"   {r['sheet']:<7} {r['cell']:<4} {r[name]:>10}  {what}")


def excel_check_report(args: argparse.Namespace) -> int:
    """What Excel stored in the two saved files, against the engine and the pinned LibreOffice (E5, D-243)."""
    with tempfile.TemporaryDirectory(prefix="aegis-excel-") as scratch:
        lo, missing = None, ""
        try:
            lo = recalc.pinned(Path(scratch) / "profile")
        except (LookupError, ValueError, OSError, subprocess.SubprocessError) as exc:
            missing = str(exc)
        try:
            expected = json.loads((args.folder / native.EXPECTED).read_text())
            run = credit_metrics.resolve_named_run(expected["run"], expected["cik"],
                                                   date.fromisoformat(expected["as_of"]))  # fmt: skip
            record = native.check(args.folder, run.folder, lo, Path(scratch) / "copies")
        except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            print(f"excel check: {exc}", file=sys.stderr)
            return EXIT_NOT_FOUND
    for name, f in record["files"].items():
        by, typed = f["saved_by"], ", ".join(f"{t['cell']} from {t['from']} to {t['to']}" for t in f["typed"])
        print(f"{native.FILES[name]}: saved by {by['application']} {by['version']} at {by['saved_at']}")
        print(f"  {f['formulas']:,} formulas; typed: {typed or 'nothing'}")
        for other, r in (("the engine", f["engine"]), ("LibreOffice", f.get("libreoffice"))):
            if r:
                largest = "none" if r["largest_difference"] is None else f"{r['largest_difference']:.1e}"
                print(f"  against {other}: {r['compared']:,} cells, largest difference {largest}")
    if missing:
        print(f"not compared with LibreOffice: {missing}")
    for problem in record["problems"]:
        print(f"PROBLEM {problem}")
    if args.record:
        args.record.write_text(json.dumps(record, indent=2) + "\n")
        print(f"record: {args.record}")
    print(f"native Excel check: {record['status']}, {len(record['problems'])} problems")
    return {native.PASSED: 0, native.FAILED: EXIT_QA_FAILED, native.INCOMPLETE: EXIT_NOT_FOUND}[record["status"]]


def runs_report(args: argparse.Namespace) -> int:
    """Rebuild the run index from the run folders (Codex X2): refused, with nothing written, when a folder differs
    from its record or the target is not a run index."""
    try:
        made = runrecord.index(args.outputs, args.index)
    except (ValueError, OSError, duckdb.Error) as exc:
        print(f"runs: {exc}; the index is unchanged", file=sys.stderr)
        return EXIT_QA_FAILED
    print(f"run index: {args.index}: {made['runs']} runs, {made['assumption_sets']} assumption sets, "
          f"{made['forecast_lines']} forecast lines")  # fmt: skip
    for folder in made["skipped"]:
        print(f"  skipped (recorded before format {runrecord.INDEXED}): {folder}")
    return 0


def _model_arguments(p: argparse.ArgumentParser) -> None:
    """The inputs `aegis model` and `aegis workbook` share (Codex T1)."""
    p.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file written by `aegis build`")
    p.add_argument("--cik", type=int, required=True)
    p.add_argument("--as-of", type=date.fromisoformat, required=True, help="YYYY-MM-DD: the model's date")
    p.add_argument("--assumptions", type=Path, help="assumption set (TOML); default: the mechanical set")
    p.add_argument("--horizon", type=int, default=5, help="forecast years for the mechanical set")
    p.add_argument("--debt", type=Path, default=DEBT_TABLE, help="cited debt instruments CSV")
    p.add_argument("--buybacks", type=Path, default=BUYBACK_TABLE, help="cited repurchase authorizations CSV")
    p.add_argument("--events", type=Path, default=EVENTS, help="cited perimeter events CSV")
    p.add_argument("--contributions", type=Path, default=CONTRIBUTIONS, help="cited MD&A contributions CSV")
    p.add_argument("--windows", type=Path, default=model_history.WINDOWS, help="cited approved history windows CSV")


DELIVERABLES = {
    "memo": ("credit_memo.md", deliver_memo),
    "valuation": ("valuation_report.md", deliver_valuation),
    "stress": ("stress_demo.md", deliver_stress),
    "exposure": ("exposure_note.md", deliver_exposure),
    **{f.kind: (f.file, deliver_final) for f in deliver_final.FINALS.values()},
    deliver_case.KIND: (deliver_case.FILE, deliver_case),
    deliver_presentation.KIND: (deliver_presentation.FILE, deliver_presentation),
    deliver_stress_report.KIND: (deliver_stress_report.FILE, deliver_stress_report),
}


def deliver_build_report(args: argparse.Namespace) -> int:
    """Build a draft deliverable from the run log into a timestamped folder with its manifest (slice 10b; D-119)."""
    name, module = DELIVERABLES[args.kind]
    try:
        if args.kind == deliver_case.KIND:  # issuer-generic: its template is fixed by the issuer's entries (D-195)
            built = deliver_case.build(args.log, args.cik, args.as_of.isoformat(), args.allow_dirty)
        else:
            built = deliver_core.build(module.TEMPLATE, module.FIGS, args.log, args.cik, args.as_of.isoformat(),
                                       args.allow_dirty)  # fmt: skip
    except (OSError, ValueError) as exc:
        print(f"no {args.kind}: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    root = args.out_root or (_default_out(args) or Path("outputs")) / "deliverables"
    folder = root / datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    folder.mkdir(parents=True)
    (folder / name).write_text(built.text)
    manifest = {"kind": args.kind, "file": name, "code": runrecord.code_version(), **built.manifest}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(f"Draft {args.kind} for CIK {args.cik} at {args.as_of}: {folder / name}")
    print(f"  {len(built.manifest['figures'])} figures from {len(built.manifest['entries'])} run log entries; "
          f"manifest {folder / 'manifest.json'}")  # fmt: skip
    if args.allow_dirty:
        print("  built with --allow-dirty: a trial, not a deliverable")
    print("A draft for Guohuan's review; kept local (git-ignored) until reviewed (D-116).")
    return 0


def deliver_final_report(args: argparse.Namespace) -> int:
    """Build a final of a signed committee pack, the memo or the valuation report, from the entries its approved draft
    pins and its logged decision (M5 slices 2a-iii-a and 2a-iii-b; D-181, D-184, D-185)."""
    kind = deliver_final.FINALS[args.kind]
    try:
        built = deliver_final.build(args.pack, args.log, lambda f: _deliverable(f, args.log)[2], committee.known(),
                                    allow_dirty=args.allow_dirty, kind=kind)  # fmt: skip
    except committee.Refused as exc:
        print(f"No {kind.title}: {exc}")
        return EXIT_QA_FAILED
    except (OSError, KeyError, TypeError, ValueError) as exc:
        print(f"no {kind.title}: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    args.cik = built.manifest["cik"]
    root = args.out_root or (_default_out(args) or Path("outputs")) / "deliverables"
    folder = root / datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    folder.mkdir(parents=True)
    (folder / kind.file).write_text(built.text)
    manifest = {"kind": kind.kind, "file": kind.file, "code": runrecord.code_version(), **built.manifest}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(f"{kind.title.capitalize()} for CIK {args.cik} at {built.manifest['as_of']}: {folder / kind.file}")
    print(f"  {len(built.manifest['figures'])} figures from {len(built.manifest['entries'])} run log entries; the "
          f"decision {built.manifest['decision_entry'][:12]} of pack {built.manifest['pack_sha256'][:12]}")  # fmt: skip
    if args.allow_dirty:
        print("  built with --allow-dirty: a trial, not a deliverable")
    return 0


def deliver_stress_report_report(args: argparse.Namespace) -> int:
    """Build the stress report: the approved stress demo, stamped and labelled (M5 slice 5a; D-209, D-210)."""
    try:
        built = deliver_stress_report.build(args.log, committee.known())
    except (OSError, KeyError, TypeError, ValueError) as exc:
        print(f"no stress report: {exc}", file=sys.stderr)
        return EXIT_QA_FAILED
    folder = (args.out_root or Path("outputs") / "deliverables") / datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    folder.mkdir(parents=True)
    (folder / deliver_stress_report.FILE).write_text(built.text)
    manifest = {"kind": deliver_stress_report.KIND, "file": deliver_stress_report.FILE,
                "code": runrecord.code_version(), **built.manifest}  # fmt: skip
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(f"Draft stress report at {built.manifest['as_of']}: {folder / deliver_stress_report.FILE}")
    print(f"  {len(built.manifest['figures'])} figures from the entries the approved stress demo pins")
    print("A draft for Guohuan's review; kept local (git-ignored) until reviewed (D-116).")
    return 0


def deliver_presentation_report(args: argparse.Namespace) -> int:
    """Build the M5 executive presentation from the approved deliverables it binds (M5 slice 4b; D-205, D-206)."""
    if args.as_of.isoformat() != deliver_presentation.CUTOFF:
        print(f"no presentation: the deck is fixed at {deliver_presentation.CUTOFF}", file=sys.stderr)
        return EXIT_NOT_FOUND
    ids = committee.known()

    def verify(f: Path) -> list[str]:
        return _deliverable(f, args.log)[2]

    try:
        built = deliver_presentation.build(deliver_presentation.M5, deliver_presentation.CUTOFF, verify, ids,
                                           lambda f: committee.check(f, verify, ids, log=args.log),
                                           deliver_core.today_utc())  # fmt: skip
    except (OSError, KeyError, ValueError) as exc:
        print(f"no presentation: {exc}", file=sys.stderr)
        return EXIT_QA_FAILED
    folder = (args.out_root or Path("outputs") / "deliverables") / datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    folder.mkdir(parents=True)
    (folder / deliver_presentation.FILE).write_text(built.text)
    manifest = {"kind": deliver_presentation.KIND, "file": deliver_presentation.FILE, "code": runrecord.code_version(),
                "log": str(args.log), **built.manifest}  # fmt: skip
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(f"Draft presentation at {deliver_presentation.CUTOFF}: {folder / deliver_presentation.FILE}")
    print(f"  {len(built.manifest['figures'])} figures from {len(built.manifest['sources'])} approved deliverables")
    print("A draft for Guohuan's review; kept local (git-ignored) until reviewed (D-116).")
    return 0


def _deliverable(folder: Path, log: Path | None) -> tuple[dict, str, list[str]]:
    """A built draft's manifest, its file name and the problems of its exact check (M5 1a, D-178)."""
    manifest = json.loads((folder / "manifest.json").read_text())
    name, module = DELIVERABLES[manifest["kind"]]
    text = (folder / name).read_text()
    if manifest["kind"] in deliver_final.FINALS:  # a final proves its chain to the signed pack as well (D-184)
        return manifest, name, deliver_final.check(manifest, text, log or manifest["log"],
                                                   lambda f: _deliverable(f, log)[2], committee.known())  # fmt: skip
    if manifest["kind"] == deliver_case.KIND:
        return manifest, name, deliver_case.check(manifest, text, log or manifest["log"])
    if manifest["kind"] == deliver_stress_report.KIND:  # bound to the approved stress demo's pins (D-210)
        return manifest, name, deliver_stress_report.check(manifest, text, log or manifest["log"], committee.known())
    if manifest["kind"] == deliver_presentation.KIND:  # its sources are approved deliverables, checked in turn (D-206)
        ids = committee.known()

        def verify(f: Path) -> list[str]:
            return _deliverable(f, log)[2]

        found = deliver_presentation.check(manifest, text, deliver_presentation.M5, verify, ids,
                                           lambda f: committee.check(f, verify, ids, log=log))  # fmt: skip
        return manifest, name, found
    return manifest, name, deliver_core.check(manifest, text, module.TEMPLATE, module.FIGS, log or manifest["log"])


def report_problems(folder: Path, log: Path) -> list[str]:
    """Every problem of one committed report or committee pack, checked against this log (D-239)."""
    if (folder / "record.json").is_file():
        return committee.check(folder, lambda f: _deliverable(f, log)[2], committee.known(), log=log).problems
    return _deliverable(folder, log)[2]


def deliver_check_report(args: argparse.Namespace) -> int:
    """Re-read every figure of a built draft from the run log and render it again (slice 10b, D-119; M5 1a, D-178)."""
    try:
        manifest, name, problems = _deliverable(args.folder, args.log)
        notes = deliver_core.newer(manifest, args.log or manifest["log"])
        if "stamp" not in manifest and deliver_core.manifest_sha256(manifest) in deliver_core.UNSTAMPED:
            notes.insert(0, "no stamp: one of the three approved M3 drafts (D-122), pinned by its manifest hash")
    except (OSError, KeyError, ValueError) as exc:
        print(f"no check: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    print(f"Check of {args.folder / name}: {len(manifest['figures'])} figures, {len(problems)} problems")
    for p in problems:
        print(f"  - {p}")
    for n in notes:  # a later run of a quoted command: the draft still checks, as approved (Codex AAF1 C)
        print(f"  note: {n}")
    return 0 if not problems else EXIT_QA_FAILED


def committee_check_report(args: argparse.Namespace) -> int:
    """Check a committee pack: its sources, stamp, opinions, labels, dissent and approval (M5 1b; D-179, D-180)."""
    try:
        result = committee.check(args.folder, lambda f: _deliverable(f, args.log)[2], committee.known(), log=args.log)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        print(f"no check: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    print(f"Check of committee pack {args.folder}: {len(result.problems)} problems")
    for p in result.problems:
        print(f"  - {p}")
    for n in result.notes:
        print(f"  note: {n}")
    if result.finals is not None:  # what the pack can produce (D-188, Codex AAO2)
        print(f"  note: finals: {', '.join(result.finals) or 'none'}")
    return 0 if not result.problems else EXIT_QA_FAILED


def committee_approve_report(args: argparse.Namespace) -> int:
    """Guohuan's sign-off of the exact pack reviewed: checked afresh, written only for its full SHA-256 (M5 2a-i;
    D-181, D-182). Only Guohuan runs it."""
    try:
        refusals = committee.approve(args.folder, args.pack, lambda f: _deliverable(f, args.log)[2], committee.known(),
                                     log=args.log)  # fmt: skip
    except (OSError, KeyError, TypeError, ValueError) as exc:
        print(f"no approval: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    if refusals:
        print(f"Not approved: committee pack {args.folder}; nothing written")
        for r in refusals:
            print(f"  - {r}")
        return EXIT_QA_FAILED
    print(f"Approved by {committee.APPROVER}: committee pack {args.folder} (pack {args.pack[:12]}); wrote "
          f"{committee.APPROVAL}")  # fmt: skip
    return 0


def committee_log_report(args: argparse.Namespace) -> int:
    """Record a final pack's decision once in the run log, for the final memo and valuation report to quote (M5 2a-i;
    D-181, D-182)."""
    try:
        entry = committee.log_decision(args.folder, lambda f: _deliverable(f, args.log)[2], committee.known(),
                                       log=args.log)  # fmt: skip
    except committee.Refused as exc:
        print(f"Not logged: {exc}")
        return EXIT_QA_FAILED
    except (OSError, KeyError, TypeError, ValueError) as exc:
        print(f"no log: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    print(f"Logged the decision of committee pack {args.folder}: entry {entry[:12]}")
    return 0


def qa_taxonomy_report(args: argparse.Namespace) -> int:
    """Check the taxonomy cache against its committed manifest; --record writes the manifest from the cache;
    --adopt copies a reviewed staging folder into the cache (never replacing a file) and then records."""
    if args.adopt is not None:
        problems = xbrl_taxonomy.verify(args.cache, args.manifest)
        if problems:
            print(f"the cache does not match its manifest ({len(problems)} problems); nothing adopted", file=sys.stderr)
            return EXIT_QA_FAILED
        try:
            added = taxonomy_ingest.adopt(args.adopt, args.cache)
        except (OSError, ValueError) as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return EXIT_NOT_FOUND
        for rel in added:
            print(f"added {rel}")
        args.record = True
    if args.record:
        try:
            files = xbrl_taxonomy.record(args.cache, args.manifest)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return EXIT_NOT_FOUND
        print(
            f"recorded {len(files)} files ({sum(int(f['bytes']) for f in files.values()):,} bytes) in {args.manifest}"
        )
        return 0
    problems = xbrl_taxonomy.verify(args.cache, args.manifest)
    for p in problems:
        print(f"{p.kind}: {p.path} {p.detail}".rstrip())
    if problems:
        print(f"taxonomy snapshot: {len(problems)} problems; no filing will be read", file=sys.stderr)
        return EXIT_QA_FAILED
    files = json.loads(args.manifest.read_text())["files"]
    print(f"taxonomy snapshot intact: {len(files)} files match {args.manifest}")
    return 0


def _universe(args: argparse.Namespace) -> tuple[list, list, dict, list]:
    """(as-filed candidates, pool rows, verified pool candidates, final ranking) for the universe commands."""
    candidates = universe_fsds.load(args.fsds)
    rows = universe_pool.read_pool(args.pool)
    if args.design == "v1":  # blocks added for design v2 do not reach v1's list or its exclusions (BAE3)
        rows = [r for r in rows if r.block <= universe_rank.V1_BLOCKS]
    checked = universe_pool.verified(rows, candidates, args.raw)
    return candidates, rows, checked, universe_pool.final(candidates, checked, universe_rank.DESIGNS[args.design])


def universe_pool_report(args: argparse.Namespace) -> int:
    """Add the next block of 50 candidates to the verification pool and write its download plan (D-132); for design v2,
    every block its 170 places need (D-221)."""
    try:
        candidates, rows, checked, ranked = _universe(args)
        if not_downloaded := [c for c in checked.values() if c.pending == "submissions not downloaded"]:
            waiting = {c.cik for c in not_downloaded}
            blocks = " and ".join(str(b) for b in sorted({r.block for r in rows if r.cik in waiting}))
            print(f"{len(not_downloaded)} pool candidates not downloaded yet: download block {blocks} first",
                  file=sys.stderr)  # fmt: skip
            return EXIT_NOT_FOUND
        needed = {c.cik: (c.name, c.pending.split(": ", 1)[1].split(", ")) for c in checked.values()
                  if c.pending.startswith("older submissions pages needed")}  # fmt: skip
        if needed:
            path = args.plans / f"ingest_universe_b{rows[-1].block}_pages.toml"
            path.write_text(universe_pool.pages_text(rows[-1].block, needed))
            print(f"{len(needed)} candidates need older submissions pages before they can be judged: plan {path}")
            return 0
        if universe_pool.complete(ranked):
            if len(ranked) < (total := universe_rank.DESIGNS[args.design]):
                print(f"only {len(ranked)} of {total} places can be filled", file=sys.stderr)
                return EXIT_QA_FAILED
            print(f"the first {len(ranked)} places are all verified: the pool is not widened")
            return 0
        had, order = len(rows), universe_pool.prelim_order(candidates)
        if args.design == "v1":
            if rows and rows[-1].block >= universe_rank.V1_BLOCKS:
                raise ValueError(f"design v1's pool is closed at block {universe_rank.V1_BLOCKS} (D-221)")
            rows = universe_pool.add_block(order, rows)
        else:
            rows = universe_pool.add_needed_blocks(order, rows, ranked)
    except (OSError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    universe_pool.write_pool(rows, args.pool)
    for block in sorted({r.block for r in rows[had:]}):
        plan_path = args.plans / f"ingest_universe_b{block}.toml"
        plan_path.write_text(universe_pool.plan_text(rows, block))
        new = [r for r in rows if r.block == block]
        print(f"block {block}: preliminary ranks {new[0].prelim_rank}-{new[-1].prelim_rank} added to {args.pool} as "
              "pending")  # fmt: skip
        print(f"download plan: {plan_path} ({len(new)} requests once Guohuan approves the block)")
    return 0


def universe_xbrl_plan(args: argparse.Namespace) -> int:
    """Write one release's 10-K XBRL download plan from the approved ranked list (D-131, D-136)."""
    try:
        universe_filings.require_approved(args.ranked, args.approvals)
        text = universe_filings.plan_text(args.tier, universe_filings.read_ranked(args.ranked), args.raw, args.ranked)
    except (OSError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    path = args.plans / f"ingest_universe_xbrl_{args.tier}.toml"
    path.write_text(text)
    print(
        f"{args.tier}: {text.count('[[sec.company]]')} issuers, {text.count('-xbrl.zip",')} 10-K XBRL zips: plan {path}"
    )
    return 0


def universe_gate_report(args: argparse.Namespace) -> int:
    """The universe gate: the frozen issuer gate over every released issuer, those that count, the next step (3e)."""
    from aegis import runrecord
    from aegis.universe import admit

    code = runrecord.code_version()  # before anything is written, so a record inside the checkout does not mark it
    try:
        ranked, _, _ = _design_list(args)
        if problems := xbrl_taxonomy.verify(args.cache, args.manifest):
            print(f"taxonomy snapshot does not match its manifest ({len(problems)} problems)", file=sys.stderr)
            return EXIT_QA_FAILED
        log = (lambda m: print(m, file=sys.stderr)) if args.verbose else (lambda _: None)
        outcome = admit.judge(ranked, args.raw, args.cache, args.manifest, admit.read_defects(args.defects), log,
                              admit.read_reviews(args.reviews), through=args.through, design=args.design)  # fmt: skip
        if args.design == "v2" and outcome.status in ("met", "spent"):
            admit.require_all_judged(outcome, ranked)
    except (OSError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    table = admit.rows(outcome)
    for r in table:
        first = f"  [{r['first_blocking'][:90]}]" if r["first_blocking"] else ""
        print(f"{r['position']:>3} {r['tier']:<10} {r['name'][:32]:<32} {r['sic_group'][:16]:<16} {r['verdict']:<8} "
              f"years {len(r['passing_years'].split())}/3  blocking {r['blocking_inputs']:>3}  counted {r['counted']}"
              f"{first}")  # fmt: skip
    if args.write:
        with open(args.write, "w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=admit.FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(table)
        record = admit.round_manifest(outcome, ranked=args.ranked, approvals=args.approvals, defects=args.defects,
                                      taxonomy_manifest=args.manifest, code=code, reviews=args.reviews,
                                      through=args.through,
                                      groups=args.groups if args.design == "v2" else None)  # fmt: skip
        args.write.with_suffix(".manifest.json").write_text(json.dumps(record, indent=2) + "\n")
    for j in outcome.judged:
        if j.issuer.status == "review":
            said = f"cleared by its approved review ({j.clearance['decision']})" if j.clearance else "held for review"
            print(f"review: CIK {j.place['cik']} {len(j.conflict_set)} conflicts, set {j.conflict_set_sha256}: {said}")
    for note in outcome.notes:
        print(f"note: {note}")
    print(f"\n{len(outcome.admitted)} of {len(outcome.judged)} released issuers admitted; {outcome.message}")
    return 0 if outcome.status == "met" else EXIT_QA_FAILED


def universe_review_report(args: argparse.Namespace) -> int:
    """One held issuer's conflict set: each conflict, the set's SHA-256 a review must bind to (Codex JJJ)."""
    from aegis.universe import admit

    try:
        ranked, _, _ = _design_list(args, judging=False)
        place = next((r for r in ranked if int(r["cik"]) == args.cik), None)
        if place is None:
            raise ValueError(f"CIK {args.cik} is not on the approved list")
        if (zips := admit.zips_of(place, args.raw)) is None:
            raise ValueError(f"CIK {args.cik}: its zips are not all downloaded")
        if problems := xbrl_taxonomy.verify(args.cache, args.manifest):
            print(f"taxonomy snapshot does not match its manifest ({len(problems)} problems)", file=sys.stderr)
            return EXIT_QA_FAILED
        j = admit.judge_one(place, zips, args.cache, args.manifest, admit.read_defects(args.defects))
    except (OSError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    print(f"CIK {args.cik} {' '.join(place['name'].split())}: gate status {j.issuer.status}")
    if not j.conflict_set:
        print("no conflicting comparatives: nothing to review")
        return EXIT_QA_FAILED
    for key, c in zip(j.conflict_keys, j.conflict_set, strict=True):
        print(f"  {key}: " + "; ".join(f"{a['amount']} in {', '.join(a['filings'])}" for a in c["amounts"]))
    print(f"{len(j.conflict_set)} conflicts; conflict set SHA-256 {j.conflict_set_sha256}")
    if args.write:
        args.write.write_text(j.conflict_set_json + "\n")
        print(f"conflict set written to {args.write}")
    return 0


def universe_rank_report(args: argparse.Namespace) -> int:
    """The universe ranking by the frozen rule: verified and unverified places, and exclusions (D-131, D-132)."""
    try:
        candidates, rows, checked, ranked = _universe(args)
    except (OSError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    top, total = ranked, universe_rank.DESIGNS[args.design]
    screened = Counter(universe_rank.category(c.excluded) for c in candidates if c.excluded)
    dropped = [c for c in checked.values() if c.excluded]
    print(f"{len(candidates)} 10-K filers in the data sets: {len(candidates) - sum(screened.values())} pass the "
          f"as-filed checks; {len(rows)} in the pool, {len(dropped)} of them excluded on verification")  # fmt: skip
    print("as-filed exclusions: " + ", ".join(f"{k} {v}" for k, v in sorted(screened.items())))
    for r in top:
        c = r.candidate
        state = "verified" if not c.pending else c.pending
        print(f"{r.position:3d} {r.tier:11s} {c.cik:>8d} {c.name[:32]:32s} {c.group[:16]:16s} "
              f"{c.revenue.value / 1e6:>10,.0f} $m FY {c.revenue.year_end}  {state}")  # fmt: skip
    groups = Counter(r.candidate.group for r in top)
    print("by group: " + ", ".join(f"{g} {n}" for g, n in sorted(groups.items())))
    for c in dropped if args.verbose else dropped[:10]:
        print(f"excluded on verification: {c.cik} {c.name[:40]}: {c.excluded}")
    if len(dropped) > 10 and not args.verbose:
        print(f"... {len(dropped) - 10} more (--verbose)")
    if args.write is not None:
        with open(args.write, "w", newline="") as fh:
            w = csv.writer(fh, lineterminator="\n")
            w.writerow(["position", "tier", "cik", "name", "sic_group", "revenue", "concept", "year_end",
                        "accession", "status"])  # fmt: skip
            for r in top:
                c, v = r.candidate, r.candidate.revenue
                w.writerow([r.position, r.tier, c.cik, c.name, c.group, v.value, v.concept, v.year_end, v.accn,
                            c.pending or "verified"])  # fmt: skip
            for c in dropped:
                w.writerow(["", "", c.cik, c.name, c.group, "", "", "", "", f"excluded: {c.excluded}"])
        print(f"wrote {args.write}")
    if not universe_pool.complete(top) or len(top) < total:
        why = "unverified places remain" if not universe_pool.complete(top) else f"fewer than {total} can be ranked"
        print(f"not final: {why}", file=sys.stderr)
        return EXIT_QA_FAILED
    return 0


def qa_gate_report(args: argparse.Namespace) -> int:
    """The issuer gate over a raw snapshot folder of filing zips (slice 1c; FFF4)."""
    from aegis.qa import gate as qa_gate

    if not args.folder.is_dir():
        print(f"{args.folder} is not a folder", file=sys.stderr)
        return EXIT_NOT_FOUND
    problems = xbrl_taxonomy.verify(args.cache, args.manifest)
    if problems:
        print(f"taxonomy snapshot does not match its manifest ({len(problems)} problems)", file=sys.stderr)
        return EXIT_QA_FAILED
    issuers = qa_gate.gate(args.folder, args.cache, args.manifest)
    for issuer in issuers:
        years = ", ".join(str(d) for d in issuer.passing_years) or "none"
        print(
            f"\n{issuer.name}: {issuer.status} "
            f"({len(issuer.passing_years)} of {qa_gate.YEARS_TO_ADMIT} years pass: {years})"
        )
        for y in sorted(issuer.years, key=lambda y: str(y.fiscal_year_end)):
            print(f"  FY ending {y.fiscal_year_end or '?'} ({y.entry or y.zip.name}): {y.status}")
            shown = y.blocking if args.verbose else y.blocking[:3]
            for b in shown:
                print(f"    {b}")
            if len(y.blocking) > len(shown):
                print(f"    ... {len(y.blocking) - len(shown)} more (--verbose)")
        if issuer.conflicts:
            print(f"  {len(issuer.conflicts)} conflicting comparatives (held for review):")
            for c in issuer.conflicts if args.verbose else issuer.conflicts[:3]:
                print(f"    {c}")
    admitted = [i.name for i in issuers if i.status == "pass"]
    print(f"\n{len(admitted)} of {len(issuers)} issuers admitted: {', '.join(admitted) or 'none'}")
    return 0 if len(admitted) == len(issuers) else EXIT_QA_FAILED


def qa_filing_report(args: argparse.Namespace) -> int:
    """Foot one filing's three primary statements by its own calculation relationships (D-127)."""
    try:
        if args.zip is not None:
            filing = xbrl_filing.load_zip(args.zip, args.cache, args.manifest)
        else:
            filing = xbrl_filing.load(args.folder, args.cache, args.manifest)
    except xbrl_filing.FilingRefused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    result = footing.foot(filing)
    print(f"{filing.entry}: {len(filing.facts)} numeric facts, {len(filing.messages)} load warnings")
    for kind in footing.STATEMENTS:
        part = result[result.statement == kind]
        counts = ", ".join(f"{n} {s}" for s, n in part.status.value_counts().sort_index().items())
        roles = sorted(r for r in part.role.unique() if r)
        print(f"\n{kind}: {counts} ({roles[0] if len(roles) == 1 else 'no single role'})")
        for r in part[part.status != "pass"].itertuples():
            if r.status == "not_presented" and not args.verbose:
                continue
            when = f"{r.start}..{r.end}" if r.start is not None else f"{r.end}"
            amounts = "" if r.residual is None else f" residual {r.residual:,} tolerance {r.tolerance:,}"
            print(f"  {r.status} {r.total} {when}{amounts} {r.detail}".rstrip())
        for r in part[(part.status == "pass") & (part.detail != "")].itertuples():
            print(f"  pass {r.total} {r.end}: {r.detail}")
    gating = result.status.isin(["fail", "missing_input"])
    return EXIT_QA_FAILED if gating.any() else 0


def reproduce_report(args: argparse.Namespace) -> int:
    """Rebuild Hershey's case from the public files and compare it with the approved results (D-239)."""
    code = runrecord.code_version()
    if code["state"] != "clean" or Path.cwd().resolve() != runrecord.ROOT:
        why = f"the checkout is {code['state']}" if code["state"] != "clean" else f"this is not {runrecord.ROOT}"
        print(f"no reproduction: {why}; run it in a clean clone, whose commit then names the code", file=sys.stderr)
        return EXIT_NOT_FOUND
    out = args.out or Path("outputs") / datetime.now(UTC).strftime("reproduce-%Y%m%dT%H%M%SZ")
    if out.exists():
        print(f"no reproduction: {out} is there already; name a new folder", file=sys.stderr)
        return EXIT_NOT_FOUND

    def check(folder: Path) -> list[str]:
        try:
            return report_problems(folder, reproduce.EXTRACT)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            return [f"no check: {exc}"]

    print("Rebuilding Hershey's case from the public files (no key, no network) ...")
    report = reproduce.run(out, main, check)
    print("\n".join(report.lines))
    path = report.save(code)
    for p in report.problems:
        print(f"  - {p}")
    print(f"{'NOT THE SAME' if report.problems else 'The same'}: {len(report.problems)} problems; record {path}")
    return EXIT_QA_FAILED if report.problems else 0


def release_check(args: argparse.Namespace) -> int:
    """Read-only: the release rules against every file git tracks or would add (D-233)."""
    try:
        rules = release.read_rules(args.rules)
        names = release.files(args.root)
        closes = release.typed_closes(args.prices, release.reviewed_prices(args.rules) if args.final else "")
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        print(f"no release check: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    got = release.check(args.root, rules, names, closes, final=args.final)
    counts = got.counts()
    print(f"release rules {args.rules}: {len(names)} files; " + ", ".join(
        f"{counts[d]} {d}" for d in release.DECISIONS))  # fmt: skip
    for decision in (release.HOLD, release.PRIVATE):
        for name, rule in sorted(got.decided.items()):
            if rule.decision == decision:
                print(f"  {decision:<8} {name}: {rule.why}")
    print("typed closing prices: " + ("checked" if got.prices_checked else "not checked (no local price input)"))
    for problem in got.problems:
        print(f"  problem  {problem}")
    print(f"{len(got.problems)} problems")
    return EXIT_QA_FAILED if got.problems else 0


def release_export(args: argparse.Namespace) -> int:
    """Copy the files that may be published, from a clean checkout, into a new folder and check that copy (D-245)."""
    code = runrecord.code_version()
    if code["state"] != "clean" or Path.cwd().resolve() != runrecord.ROOT:
        why = f"the checkout is {code['state']}" if code["state"] != "clean" else f"this is not {runrecord.ROOT}"
        print(f"no export: {why}; a release is made of one saved version", file=sys.stderr)
        return EXIT_NOT_FOUND
    try:
        rules, root = release.read_rules(), runrecord.ROOT
        closes = release.typed_closes(args.prices, release.reviewed_prices())
        got = release.check(root, rules, release.files(root), closes, final=True)
        problems, copied = got.problems, []
        if not problems:
            copied = release.export(root, got, args.out)
            problems = release.differences(args.out, release.shipped(got), release.saved_version(root, code["commit"]))
            problems += release.check(args.out, rules, release.in_folder(args.out), closes, final=True).problems
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        print(f"no export: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    for problem in problems:
        print(f"  problem  {problem}")
    if not copied:
        print(f"no export: {len(problems)} problems in the final check; no file was copied")
    else:
        print(f"{args.out}: {len(copied)} files of version {code['commit']}, "
              f"{got.counts()[release.PRIVATE]} left out as private")  # fmt: skip
        print(f"the copy compared with that version and checked again: {len(problems)} problems")
    return EXIT_QA_FAILED if problems else 0


def build_parser() -> argparse.ArgumentParser:
    """The `aegis` command line; a committee condition's test must parse by it (D-182)."""
    parser = argparse.ArgumentParser(prog="aegis", description="Aegis Finance data pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    b = sub.add_parser("build", help="load a companyfacts snapshot, standardize statements, run accounting QA")
    b.add_argument("--companyfacts", type=Path, required=True, help="companyfacts JSON (raw snapshot or fixture)")
    b.add_argument("--submissions", type=Path, help="EDGAR submissions JSON (acceptance times for as_of cutoffs)")
    b.add_argument("--overrides", type=Path, help="cited corrections/supplements CSV")
    b.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file (derived, rebuildable)")
    b.add_argument("--basis", action="append", help="as_first_reported | latest | as_of:YYYY-MM-DD (repeatable)")
    b.add_argument("--from-year", type=int, help="first fiscal year to keep")
    b.add_argument("--boc", type=Path, action="append", help="Bank of Canada Valet snapshot JSON (repeatable)")
    b.add_argument("--frb", type=Path, action="append", help="Federal Reserve Board H.15 package, FRB_h15_xml.zip")
    b.add_argument("--ust", type=Path, action="append", help="US Treasury HQM spot-rate file, hqm_<yy>_<yy>.xls")
    b.add_argument("--ingest-config", type=Path, default=INGEST_CONFIG,
                   help="plan whose [boc], [frb] and [ust] series are loaded")  # fmt: skip
    b.set_defaults(func=build)

    i = sub.add_parser("ingest", help="download the planned SEC, Bank of Canada, Federal Reserve and Treasury files")
    i.add_argument("--config", type=Path, default=INGEST_CONFIG, help="download plan (TOML)")
    i.add_argument("--source", choices=list(SOURCE_MODULES), help="one source only (default: all)")
    i.add_argument("--dry-run", action="store_true", help="validate the plan and print URLs; make no request")
    i.add_argument("--peers", type=Path, default=valuation_peers.PEERS, help="the comps peer list (D-103)")
    i.add_argument("--pool", type=Path, default=universe_pool.POOL, help="the universe candidate pool (D-132)")
    i.add_argument("--refresh", action="store_true", help="new same-day snapshot folder instead of completing today's")
    i.add_argument(
        "--taxonomy-for", type=Path, help="a raw snapshot folder of filing zips: fetch the taxonomy files they need"
    )
    i.add_argument("--stage", type=Path, default=taxonomy_ingest.STAGING, help="where --taxonomy-for writes")
    i.add_argument("--cache", type=Path, default=xbrl_taxonomy.CACHE, help="the committed taxonomy cache")
    i.set_defaults(func=ingest)

    for name, func, text in (("explain", explain, "trace one standardized value to its sources"),
                             ("sample", sample, "write a stratified sample of traces for review")):  # fmt: skip
        p = sub.add_parser(name, help=text)
        p.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file written by `aegis build`")
        p.add_argument("--cik", type=int, required=True)
        p.add_argument("--basis", required=True, help="as_first_reported | latest | as_of:YYYY-MM-DD")
        p.set_defaults(func=func)
        if name == "explain":
            p.add_argument("--year", type=int, required=True, help="fiscal year")
            p.add_argument("--line-item", required=True, help="standardized line item, e.g. total_debt")
        else:
            p.add_argument("--per-stratum", type=int, default=5, help="values per stratum (fact, override, derived)")
            p.add_argument("--seed", type=int, default=2026)
            p.add_argument("--out", type=Path, help="markdown file to write (default: print)")
    p = sub.add_parser("perimeter", help="acquisitions, divestitures and growth excluding the disclosed M&A effect")
    p.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file written by `aegis build`")
    p.add_argument("--cik", type=int, required=True)
    p.add_argument("--basis", required=True, help="as_first_reported | latest | as_of:YYYY-MM-DD")
    p.add_argument("--events", type=Path, default=EVENTS, help="cited perimeter events CSV")
    p.add_argument("--contributions", type=Path, default=CONTRIBUTIONS, help="cited MD&A contributions CSV")
    p.set_defaults(func=perimeter_report)

    m = sub.add_parser("macro", help="Canadian and US rates as of a date (read-only, point-in-time)")
    m.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file written by `aegis build`")
    m.add_argument("--as-of", type=date.fromisoformat, help="YYYY-MM-DD; default: newest captures")
    m.add_argument("--series", action="append", help="series id (repeatable; default: all)")
    m.set_defaults(func=macro_report)

    p = sub.add_parser("model", help="three-statement projection as of a date (read-only; M2, draft)")
    _model_arguments(p)
    p.add_argument("--sensitivity", action="store_true", help="also print the one-driver sensitivity table")
    p.set_defaults(func=model_report)

    w = sub.add_parser("workbook", help="write the model as a live-formula workbook with its manifest (M2, draft)")
    _model_arguments(w)
    w.add_argument(
        "--out", type=Path, help="output folder (default: outputs/<ticker>, the ticker from --ingest-config)"
    )
    w.add_argument("--ingest-config", type=Path, default=INGEST_CONFIG, help="plan naming each company's ticker")
    w.add_argument("--allow-dirty", action="store_true",
                   help="publish from uncommitted or unknown code, labelled an unverified draft (D-053)")  # fmt: skip
    w.add_argument("--reconcile", action="store_true",
                   help="recalculate with the pinned LibreOffice; write the reconciliation report (D-054)")  # fmt: skip
    w.set_defaults(func=workbook_report)

    x = sub.add_parser("excel", help="the model workbook in native Excel: opened, changed and compared (E5)")
    xsub = x.add_subparsers(dest="excel_command", required=True)
    xp = xsub.add_parser("prepare", help="two copies of the verified base run's workbook, and what they must show")
    _model_arguments(xp)
    xp.add_argument("--run-root", type=Path, help="folder holding current.json (default: outputs/<ticker>)")
    xp.add_argument("--ingest-config", type=Path, default=INGEST_CONFIG, help="plan naming each company's ticker")
    xp.add_argument("--change", default="revenue_growth:2026=0.05", metavar="INPUT:YEAR=VALUE",
                    help="the one input to change in the second copy (default: %(default)s)")  # fmt: skip
    xp.add_argument("--out", type=Path, default=EXCEL_CHECK, help="a new folder (default: %(default)s)")
    xp.set_defaults(func=excel_prepare_report)
    xc = xsub.add_parser("check", help="compare what Excel stored in the saved copies with the engine and LibreOffice")
    xc.add_argument("--folder", type=Path, default=EXCEL_CHECK, help="the folder `prepare` made (default: %(default)s)")
    xc.add_argument("--record", type=Path, help="write the result to this JSON file")
    xc.set_defaults(func=excel_check_report)

    c = sub.add_parser("credit", help="credit analytics (M3)")
    csub = c.add_subparsers(dest="credit_command", required=True)
    cm = csub.add_parser("metrics", help="GAAP credit metrics: history and the verified run's forecast (read-only)")
    cm.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file written by `aegis build`")
    cm.add_argument("--cik", type=int, required=True)
    cm.add_argument("--as-of", type=date.fromisoformat, required=True, help="YYYY-MM-DD cutoff (the run's too)")
    cm.add_argument("--windows", type=Path, default=model_history.WINDOWS, help="cited approved history windows CSV")
    cm.add_argument("--policy", type=Path, default=credit_metrics.POLICY, help="the metric policy CSV")
    cm.add_argument("--lease-inputs", type=Path, default=credit_leases.INPUTS, help="cited lease input map CSV")
    cm.add_argument("--reconciliation", type=Path, default=credit_adjusted.RECONCILIATION,
                    help="cited segment reconciliation CSV")  # fmt: skip
    cm.add_argument("--approvals", type=Path, default=credit_adjusted.APPROVALS, help="adjustment decisions CSV")
    cm_run = cm.add_mutually_exclusive_group()
    cm_run.add_argument("--run-root", type=Path, help="folder holding current.json (default: outputs/<ticker>)")
    cm_run.add_argument("--run", type=Path, help=RUN_HELP)
    cm.add_argument("--ingest-config", type=Path, default=INGEST_CONFIG, help="plan naming each company's ticker")
    cm.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")
    cm.set_defaults(func=credit_metrics_report)
    cb = csub.add_parser("bridge", help="GAAP EBITDA to Aegis-adjusted EBITDA and to the Section 5.03 PTI (read-only)")
    cb.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file written by `aegis build`")
    cb.add_argument("--cik", type=int, required=True)
    cb.add_argument("--as-of", type=date.fromisoformat, required=True, help="YYYY-MM-DD cutoff")
    cb.add_argument("--fiscal-year", type=int, required=True)
    cb.add_argument("--windows", type=Path, default=model_history.WINDOWS, help="cited approved history windows CSV")
    cb.add_argument("--reconciliation", type=Path, default=credit_adjusted.RECONCILIATION,
                    help="cited segment reconciliation CSV")  # fmt: skip
    cb.add_argument("--approvals", type=Path, default=credit_adjusted.APPROVALS, help="adjustment decisions CSV")
    cb.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")
    cb.set_defaults(func=credit_bridge_report)
    cc = csub.add_parser("cfads", help="corporate CFADS, debt service and DSCR: history and the verified forecast")
    cc.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file written by `aegis build`")
    cc.add_argument("--cik", type=int, required=True)
    cc.add_argument("--as-of", type=date.fromisoformat, required=True, help="YYYY-MM-DD cutoff (the run's too)")
    cc.add_argument("--windows", type=Path, default=model_history.WINDOWS, help="cited approved history windows CSV")
    cc.add_argument("--policy", type=Path, default=credit_metrics.POLICY, help="the metric policy CSV")
    cc_run = cc.add_mutually_exclusive_group()
    cc_run.add_argument("--run-root", type=Path, help="folder holding current.json (default: outputs/<ticker>)")
    cc_run.add_argument("--run", type=Path, help=RUN_HELP)
    cc.add_argument("--ingest-config", type=Path, default=INGEST_CONFIG, help="plan naming each company's ticker")
    cc.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")
    cc.set_defaults(func=credit_cfads_report)
    cl = csub.add_parser("ladder", help="debt maturity ladder and dated liquidity at the latest balance-sheet date")
    cl.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file written by `aegis build`")
    cl.add_argument("--cik", type=int, required=True)
    cl.add_argument("--as-of", type=date.fromisoformat, required=True, help="YYYY-MM-DD cutoff")
    cl.add_argument("--windows", type=Path, default=model_history.WINDOWS, help="cited approved history windows CSV")
    cl.add_argument("--instruments", type=Path, default=DEBT_TABLE, help="the cited debt instruments CSV")
    cl.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")
    cl.set_defaults(func=credit_ladder_report)
    ct = csub.add_parser("ltm", help="credit ratios over the last twelve months at an approved quarter end")
    ct.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file written by `aegis build`")
    ct.add_argument("--cik", type=int, required=True)
    ct.add_argument("--as-of", type=date.fromisoformat, required=True, help="YYYY-MM-DD cutoff")
    ct.add_argument("--test-date", type=date.fromisoformat,
                    help="approved quarter end (default: the latest with a 10-Q available at the cutoff)")  # fmt: skip
    ct.add_argument("--windows", type=Path, default=model_history.WINDOWS, help="cited approved history windows CSV")
    ct.add_argument("--inputs", type=Path, default=credit_ltm.INPUTS, help="cited LTM input map CSV")
    ct.add_argument("--policy", type=Path, default=credit_metrics.POLICY, help="the metric policy CSV")
    ct.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")
    ct.set_defaults(func=credit_ltm_report)

    crk = csub.add_parser("risk", help="the qualitative risk template: scores, reasons and evidence (read-only)")
    crk.add_argument("--cik", type=int, required=True)
    crk.add_argument("--as-of", type=date.fromisoformat, required=True, help="YYYY-MM-DD cutoff")
    crk.add_argument("--rubric", type=Path, default=credit_risk.RUBRIC, help="the curated risk rubric CSV")
    crk.add_argument("--scores", type=Path, default=credit_risk.SCORES, help="the curated risk scores CSV")
    crk.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")
    crk.set_defaults(func=credit_risk_report)

    lq = sub.add_parser("liquidity", help="treasury liquidity (M3 increment 3)")
    lsub = lq.add_subparsers(dest="liquidity_command", required=True)
    ls_ = lsub.add_parser("seasonality", help="historical quarterly shares and the proposed seasonality table")
    ls_.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file written by `aegis build`")
    ls_.add_argument("--cik", type=int, required=True)
    ls_.add_argument("--as-of", type=date.fromisoformat, required=True, help="YYYY-MM-DD cutoff")
    ls_.add_argument("--years", type=int, default=treasury_seasonality.YEARS, help="complete fiscal years to use")
    ls_.add_argument("--table", type=Path, default=treasury_seasonality.TABLE, help="the curated seasonality CSV")
    ls_.add_argument("--detail", type=int, metavar="FY", help="print one fiscal year's columns for a hand check")
    ls_.set_defaults(func=liquidity_seasonality_report)
    lqq = lsub.add_parser("quarterly", help="the quarterly liquidity schedule from the latest verified position")
    lqq.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file written by `aegis build`")
    lqq.add_argument("--cik", type=int, required=True)
    lqq.add_argument("--as-of", type=date.fromisoformat, required=True, help="YYYY-MM-DD cutoff")
    lqq_run = lqq.add_mutually_exclusive_group()
    lqq_run.add_argument("--run-root", type=Path, help="folder holding current.json (default: outputs/<ticker>)")
    lqq_run.add_argument("--run", type=Path, help=RUN_HELP)
    lqq.add_argument("--ingest-config", type=Path, default=INGEST_CONFIG, help="ingest plan naming the ticker")
    lqq.add_argument("--table", type=Path, default=treasury_seasonality.TABLE, help="the curated seasonality CSV")
    lqq.add_argument("--instruments", type=Path, default=Path(credit_maturities.INSTRUMENTS),
                     help="the curated debt instruments CSV")  # fmt: skip
    lqq.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")
    lqq.set_defaults(func=liquidity_quarterly_report)
    lqc = lsub.add_parser("covenant", help="Section 5.03 over rolling four quarters at each forecast quarter end")
    lqc.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file written by `aegis build`")
    lqc.add_argument("--cik", type=int, required=True)
    lqc.add_argument("--as-of", type=date.fromisoformat, required=True, help="YYYY-MM-DD cutoff")
    lqc_run = lqc.add_mutually_exclusive_group()
    lqc_run.add_argument("--run-root", type=Path, help="folder holding current.json (default: outputs/<ticker>)")
    lqc_run.add_argument("--run", type=Path, help=RUN_HELP)
    lqc.add_argument("--ingest-config", type=Path, default=INGEST_CONFIG, help="ingest plan naming the ticker")
    lqc.add_argument("--table", type=Path, default=treasury_seasonality.TABLE, help="the curated seasonality CSV")
    lqc.add_argument("--instruments", type=Path, default=Path(credit_maturities.INSTRUMENTS),
                     help="the curated debt instruments CSV")  # fmt: skip
    lqc.add_argument("--adjustments", type=Path, default=credit_covenants.ADJUSTMENTS, help="covenant adjustments CSV")
    lqc.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")
    lqc.set_defaults(func=liquidity_covenant_report)

    lqh = lsub.add_parser("headroom", help="the verified base run beside named kept runs, one row per headroom measure")
    lqh.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file written by `aegis build`")
    lqh.add_argument("--cik", type=int, required=True)
    lqh.add_argument("--as-of", type=date.fromisoformat, required=True, help="YYYY-MM-DD cutoff")
    lqh.add_argument("--run", type=Path, action="append", required=True, help=RUN_HELP + "; repeat for more runs")
    lqh.add_argument(
        "--run-root", type=Path, help="folder holding the base run's current.json (default: outputs/<ticker>)"
    )
    lqh.add_argument("--ingest-config", type=Path, default=INGEST_CONFIG, help="ingest plan naming the ticker")
    lqh.add_argument("--table", type=Path, default=treasury_seasonality.TABLE, help="the curated seasonality CSV")
    lqh.add_argument("--instruments", type=Path, default=Path(credit_maturities.INSTRUMENTS),
                     help="the curated debt instruments CSV")  # fmt: skip
    lqh.add_argument("--adjustments", type=Path, default=credit_covenants.ADJUSTMENTS, help="covenant adjustments CSV")
    lqh.add_argument("--policy", type=Path, default=credit_metrics.POLICY, help="the metric policy CSV")
    lqh.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")
    lqh.set_defaults(func=liquidity_headroom_report)

    lqr = lsub.add_parser("refinancing", help="the run's refinanced notes at stressed coupons and the covenant effect")
    lqr.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file written by `aegis build`")
    lqr.add_argument("--cik", type=int, required=True)
    lqr.add_argument("--as-of", type=date.fromisoformat, required=True, help="YYYY-MM-DD cutoff")
    lqr_run = lqr.add_mutually_exclusive_group()
    lqr_run.add_argument("--run-root", type=Path, help="folder holding current.json (default: outputs/<ticker>)")
    lqr_run.add_argument("--run", type=Path, help=RUN_HELP)
    lqr.add_argument("--add-bp", type=int, action="append", help="spread over the run's coupon (repeatable; "
                     "default 100, 200, 300)")  # fmt: skip
    lqr.add_argument("--ingest-config", type=Path, default=INGEST_CONFIG, help="ingest plan naming the ticker")
    lqr.add_argument("--table", type=Path, default=treasury_seasonality.TABLE, help="the curated seasonality CSV")
    lqr.add_argument("--instruments", type=Path, default=Path(credit_maturities.INSTRUMENTS),
                     help="the curated debt instruments CSV")  # fmt: skip
    lqr.add_argument("--adjustments", type=Path, default=credit_covenants.ADJUSTMENTS, help="covenant adjustments CSV")
    lqr.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")
    lqr.set_defaults(func=liquidity_refinancing_report)

    va = sub.add_parser("value", help="valuation (M3 increment 6)")
    vsub = va.add_subparsers(dest="value_command", required=True)
    vw = vsub.add_parser("wacc", help="WACC at the cutoff from usable market rates and cited inputs (read-only)")
    vw.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file written by `aegis build`")
    vw.add_argument("--cik", type=int, required=True)
    vw.add_argument("--as-of", type=date.fromisoformat, required=True, help="YYYY-MM-DD cutoff")
    vw.add_argument("--inputs", type=Path, default=valuation_wacc.INPUTS, help="the cited valuation inputs CSV")
    vw.add_argument("--debt", type=Path, default=DEBT_TABLE, help="cited debt instruments CSV (the comparison)")
    vw.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")
    vw.set_defaults(func=value_wacc_report)
    for name, func, text in (
        ("dcf", value_dcf_report, "DCF to enterprise value, through the valuation gate (writes the run log)"),
        ("bridge", value_bridge_report, "enterprise value to value per share, through the valuation gate"),
    ):
        vd = vsub.add_parser(name, help=text)
        vd.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file written by `aegis build`")
        vd.add_argument("--cik", type=int, required=True)
        vd.add_argument("--as-of", type=date.fromisoformat, required=True, help="YYYY-MM-DD cutoff (the run's too)")
        vd.add_argument("--assumptions", type=Path, required=True, help="the frozen set the run was made from")
        vd.add_argument("--run-root", type=Path, help="folder holding current.json (default: outputs/<ticker>)")
        vd.add_argument("--terminal-growth", type=float, default=valuation_dcf.TERMINAL_GROWTH, help="g, a decimal")
        vd.add_argument("--ronic", type=float, default=valuation_dcf.RONIC, help="return on new invested capital")
        vd.add_argument("--revision-reason", default="", help="why, when the inputs differ from a logged valuation")
        vd.add_argument("--inputs", type=Path, default=valuation_wacc.INPUTS, help="the cited valuation inputs CSV")
        vd.add_argument("--table", type=Path, default=treasury_seasonality.TABLE, help="the approved seasonality table")
        vd.add_argument("--instruments", default=credit_maturities.INSTRUMENTS, help="the cited debt instruments CSV")
        vd.add_argument("--log", type=Path, default=runlog.LOG, help="the run log (JSON lines)")
        vd.add_argument("--ledger", type=Path, default=freezing.LEDGER, help="the frozen-set ledger CSV")
        vd.add_argument("--ingest-config", type=Path, default=INGEST_CONFIG, help="plan naming each company's ticker")
        vd.set_defaults(func=func)
        if name == "bridge":
            vd.add_argument("--shares", type=Path, default=valuation_bridge.SHARES, help="the cited share counts CSV")
    vp = vsub.add_parser("price", help="the analyst's close usable at the cutoff, from the local price input")
    vp.add_argument("--cik", type=int, required=True)
    vp.add_argument("--as-of", type=date.fromisoformat, required=True, help="YYYY-MM-DD cutoff")
    vp.add_argument("--prices", type=Path, default=valuation_price.PRICES, help="the local price input CSV")
    vp.set_defaults(func=value_price_report)
    vpe = vsub.add_parser("peers", help="the comps peer list and its status (read-only)")
    vpe.add_argument("--peers", type=Path, default=valuation_peers.PEERS, help="the comps peer list CSV")
    vpe.add_argument("--plan", type=Path, default=valuation_peers.PLAN, help="the peer download plan")
    vpe.set_defaults(func=value_peers_report)
    vci = vsub.add_parser("comps-inputs", help="each peer's comps inputs and comps QA at the cutoff (read-only)")
    vci.add_argument("--db", type=Path, default=valuation_comps_inputs.PEERS_DB, help="the peers' DuckDB (aegis build)")
    vci.add_argument("--as-of", type=date.fromisoformat, required=True, help="cutoff date YYYY-MM-DD")
    vci.add_argument("--peers", type=Path, default=valuation_peers.PEERS, help="the comps peer list CSV")
    vci.add_argument("--map", type=Path, default=valuation_comps_inputs.INPUTS, help="the cited comps inputs map")
    vci.set_defaults(func=value_comps_inputs_report)
    vmu = vsub.add_parser("multiples", help="each passing peer's trading multiples at the price date (read-only)")
    vmu.add_argument("--db", type=Path, default=valuation_comps_inputs.PEERS_DB, help="the peers' DuckDB (aegis build)")
    vmu.add_argument("--as-of", type=date.fromisoformat, required=True, help="the price date YYYY-MM-DD")
    vmu.add_argument("--peers", type=Path, default=valuation_peers.PEERS, help="the comps peer list CSV")
    vmu.add_argument("--map", type=Path, default=valuation_comps_inputs.INPUTS, help="the cited comps inputs map")
    vmu.add_argument("--prices", type=Path, default=valuation_price.PRICES, help="the local price input CSV")
    vmu.set_defaults(func=value_multiples_report)
    vco = vsub.add_parser("comps", help="peer quartiles and the Hershey value per share they imply (read-only)")
    vco.add_argument("--db", type=Path, default=valuation_comps_inputs.PEERS_DB, help="the peers' DuckDB (aegis build)")
    vco.add_argument("--subject-db", type=Path, default=Path("data/local/aegis_m1.duckdb"), help="Hershey's DuckDB")
    vco.add_argument("--as-of", type=date.fromisoformat, required=True, help="the price date YYYY-MM-DD")
    vco.add_argument("--peers", type=Path, default=valuation_peers.PEERS, help="the comps peer list CSV")
    vco.add_argument("--map", type=Path, default=valuation_comps_inputs.INPUTS, help="the cited comps inputs map")
    vco.add_argument("--prices", type=Path, default=valuation_price.PRICES, help="the local price input CSV")
    vco.add_argument("--shares", type=Path, default=valuation_bridge.SHARES, help="Hershey's cited share counts")
    vco.add_argument("--subject-eps", type=Path, default=valuation_comps.SUBJECT_EPS, help="Hershey's cited EPS rows")
    vco.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")
    vco.set_defaults(func=value_comps_report)
    vg = vsub.add_parser("grid", help="value per share grid, through the valuation gate (writes the run log)")
    _model_arguments(vg)
    vg.add_argument("--grid", choices=valuation_grids.NAMES, required=True, help="which grid")
    vg.add_argument("--run-root", type=Path, help="folder holding current.json (default: outputs/<ticker>)")
    vg.add_argument("--terminal-growth", type=float, default=valuation_dcf.TERMINAL_GROWTH, help="base g, a decimal")
    vg.add_argument("--ronic", type=float, default=valuation_dcf.RONIC, help="return on new invested capital")
    vg.add_argument("--revision-reason", default="", help="why, when the inputs differ from a logged valuation")
    vg.add_argument("--inputs", type=Path, default=valuation_wacc.INPUTS, help="the cited valuation inputs CSV")
    vg.add_argument("--table", type=Path, default=treasury_seasonality.TABLE, help="the approved seasonality table")
    vg.add_argument("--instruments", default=credit_maturities.INSTRUMENTS, help="the cited debt instruments CSV")
    vg.add_argument("--shares", type=Path, default=valuation_bridge.SHARES, help="the cited share counts CSV")
    vg.add_argument("--log", type=Path, default=runlog.LOG, help="the run log (JSON lines)")
    vg.add_argument("--ledger", type=Path, default=freezing.LEDGER, help="the frozen-set ledger CSV")
    vg.add_argument("--ingest-config", type=Path, default=INGEST_CONFIG, help="plan naming each company's ticker")
    vg.set_defaults(func=value_grid_report)
    vr = vsub.add_parser(
        "reverse", help="reverse DCF against the dated close, through the valuation gate (writes the run log)"
    )
    _model_arguments(vr)
    vr.add_argument(
        "--solve-for", choices=tuple(valuation_reverse.DRIVERS), required=True, help="which driver to solve for"
    )
    vr.add_argument("--prices", type=Path, default=valuation_price.PRICES, help="the local price input CSV")
    vr.add_argument("--dividends", type=Path, default=valuation_reverse.DIVIDENDS, help="cited dividends per share")
    vr.add_argument("--run-root", type=Path, help="folder holding current.json (default: outputs/<ticker>)")
    vr.add_argument("--terminal-growth", type=float, default=valuation_dcf.TERMINAL_GROWTH, help="base g, a decimal")
    vr.add_argument("--ronic", type=float, default=valuation_dcf.RONIC, help="return on new invested capital")
    vr.add_argument("--revision-reason", default="", help="why, when the inputs differ from a logged valuation")
    vr.add_argument("--inputs", type=Path, default=valuation_wacc.INPUTS, help="the cited valuation inputs CSV")
    vr.add_argument("--table", type=Path, default=treasury_seasonality.TABLE, help="the approved seasonality table")
    vr.add_argument("--instruments", default=credit_maturities.INSTRUMENTS, help="the cited debt instruments CSV")
    vr.add_argument("--shares", type=Path, default=valuation_bridge.SHARES, help="the cited share counts CSV")
    vr.add_argument("--log", type=Path, default=runlog.LOG, help="the run log (JSON lines)")
    vr.add_argument("--ledger", type=Path, default=freezing.LEDGER, help="the frozen-set ledger CSV")
    vr.add_argument("--ingest-config", type=Path, default=INGEST_CONFIG, help="plan naming each company's ticker")
    vr.set_defaults(func=value_reverse_report)
    vf = vsub.add_parser("fcff", help="free cash flow to the firm by forecast year from a verified run (read-only)")
    vf.add_argument("--cik", type=int, required=True)
    vf.add_argument("--as-of", type=date.fromisoformat, required=True, help="YYYY-MM-DD cutoff (the run's too)")
    vf_run = vf.add_mutually_exclusive_group()
    vf_run.add_argument("--run-root", type=Path, help="folder holding current.json (default: outputs/<ticker>)")
    vf_run.add_argument("--run", type=Path, help=RUN_HELP)
    vf.add_argument("--ingest-config", type=Path, default=INGEST_CONFIG, help="plan naming each company's ticker")
    vf.set_defaults(func=value_fcff_report)

    asp = sub.add_parser("assumptions", help="assumption sets: freezing before valuation (M3 increment 5)")
    asub = asp.add_subparsers(dest="assumptions_command", required=True)
    af = asub.add_parser("freeze", help="freeze an approved set: record its content hash in the committed ledger")
    af.add_argument("--assumptions", type=Path, required=True, help="the approved set's TOML file")
    af.add_argument("--frozen-by", required=True, help="who freezes it")
    af.add_argument("--reason", required=True, help="why it is frozen now (one line)")
    af.add_argument("--ledger", type=Path, default=freezing.LEDGER, help="the frozen-set ledger CSV")
    af.set_defaults(func=assumptions_freeze)
    ast = asub.add_parser("status", help="each set's hash, approval and whether it is frozen (read-only)")
    ast.add_argument("assumptions", type=Path, nargs="+", help="set TOML files")
    ast.add_argument("--ledger", type=Path, default=freezing.LEDGER, help="the frozen-set ledger CSV")
    ast.set_defaults(func=assumptions_status)

    dl = sub.add_parser("deliver", help="draft deliverables built only from the run log (M3 increment 10)")
    dsub = dl.add_subparsers(dest="deliver_command", required=True)
    for kind, text in (("memo", "the draft credit committee memo (D-119)"),
                       ("valuation", "the draft valuation report (D-120)"),
                       ("stress", "the draft stress demo (D-121)"),
                       ("exposure", "the simulated exposure note the committee decides on (D-183)"),
                       (deliver_case.KIND, "a case study at M4's depth, Fluor or Apple (D-194, D-195)")):  # fmt: skip
        dm = dsub.add_parser(kind, help=text)
        dm.add_argument("--cik", type=int, required=True)
        dm.add_argument(
            "--as-of", type=date.fromisoformat, required=True, help="the cutoff the logged results were made at"
        )
        dm.add_argument("--log", type=Path, default=runlog.LOG, help="the run log (JSON lines)")
        dm.add_argument("--out-root", type=Path, help="folder for the drafts (default: outputs/<ticker>/deliverables)")
        dm.add_argument("--ingest-config", type=Path, default=INGEST_CONFIG, help="plan naming each company's ticker")
        dm.add_argument("--allow-dirty", action="store_true", help="a trial from uncommitted code (marked as such)")
        dm.set_defaults(func=deliver_build_report, kind=kind)
    for final in deliver_final.FINALS.values():  # the finals of a signed pack (D-184, D-185)
        df = dsub.add_parser(final.kind, help=f"the {final.title} of a signed committee pack")
        df.add_argument("--pack", type=Path, required=True, help="the signed committee pack's folder")
        df.add_argument("--log", type=Path, default=runlog.LOG, help="the run log (JSON lines)")
        df.add_argument("--out-root", type=Path, help="folder for the final (default: outputs/<ticker>/deliverables)")
        df.add_argument("--ingest-config", type=Path, default=INGEST_CONFIG, help="plan naming each company's ticker")
        df.add_argument("--allow-dirty", action="store_true", help="a trial from uncommitted code (marked as such)")
        df.set_defaults(func=deliver_final_report, kind=final.kind)
    dp = dsub.add_parser(deliver_presentation.KIND, help="the M5 executive presentation (D-205, D-206)")
    dp.add_argument("--as-of", type=date.fromisoformat, required=True, help="the deck's cutoff")
    dp.add_argument("--log", type=Path, default=runlog.LOG, help="the run log (JSON lines)")
    dp.add_argument("--out-root", type=Path, help="folder for the draft (default: outputs/deliverables)")
    dp.set_defaults(func=deliver_presentation_report)
    ds = dsub.add_parser(deliver_stress_report.KIND, help="the approved stress demo, stamped and labelled (D-210)")
    ds.add_argument("--log", type=Path, default=runlog.LOG, help="the run log (JSON lines)")
    ds.add_argument("--out-root", type=Path, help="folder for the draft (default: outputs/deliverables)")
    ds.set_defaults(func=deliver_stress_report_report)
    dc = dsub.add_parser("check", help="re-read every figure of a built draft from the run log (D-119)")
    dc.add_argument("--folder", type=Path, required=True, help="the draft's folder (with manifest.json)")
    dc.add_argument("--log", type=Path, help="the run log (default: the one the manifest names)")
    dc.set_defaults(func=deliver_check_report)

    cm = sub.add_parser("committee", help="the decision committee's record (M5)")
    cmsub = cm.add_subparsers(dest="committee_command", required=True)
    cc = cmsub.add_parser("check", help="check a committee pack: sources, labels, record, dissent, approval (D-179)")
    cc.add_argument("--folder", type=Path, required=True, help="the pack's folder (with record.json)")
    cc.add_argument("--log", type=Path, help="the run log for the sources' checks (default: each manifest's own)")
    cc.set_defaults(func=committee_check_report)
    ca = cmsub.add_parser("approve", help="Guohuan's sign-off of the exact pack reviewed; only Guohuan runs it (D-182)")
    ca.add_argument("--folder", type=Path, required=True, help="the pack's folder (with record.json)")
    ca.add_argument("--pack", required=True, help="the full SHA-256 of the pack reviewed (64 hex digits)")
    ca.add_argument("--log", type=Path, help="the run log for the sources' checks (default: each manifest's own)")
    ca.set_defaults(func=committee_approve_report)
    cg = cmsub.add_parser("log", help="record a final pack's decision once in the run log, for the finals (D-182)")
    cg.add_argument("--folder", type=Path, required=True, help="the pack's folder (with record.json)")
    cg.add_argument("--log", type=Path,
                    help="the run log to write, and for the sources' checks (default: the project's)")  # fmt: skip
    cg.set_defaults(func=committee_log_report)

    qa = sub.add_parser("qa", help="issuer-neutral data QA from each filing's own XBRL (M4 increment 1)")
    qsub = qa.add_subparsers(dest="qa_command", required=True)
    qt = qsub.add_parser("taxonomy", help="check the taxonomy cache against its committed manifest (read-only)")
    qf = qsub.add_parser("filing", help="foot a filing's three primary statements by its own calculations (read-only)")
    qg = qsub.add_parser("gate", help="the issuer gate over a raw snapshot folder of filing zips (read-only)")
    for q in (qt, qf, qg):
        q.add_argument("--cache", type=Path, default=xbrl_taxonomy.CACHE, help="Arelle's taxonomy cache folder")
        q.add_argument("--manifest", type=Path, default=xbrl_taxonomy.MANIFEST, help="the cache's hash manifest")
    qt.add_argument("--record", action="store_true", help="write the manifest from the cache as it stands")
    qt.add_argument("--adopt", type=Path, help="copy a reviewed taxonomy staging folder into the cache, then record")
    qt.set_defaults(func=qa_taxonomy_report)
    where = qf.add_mutually_exclusive_group(required=True)
    where.add_argument("--folder", type=Path, help="the filing's XBRL files (instance, schema, linkbases)")
    where.add_argument("--zip", type=Path, help="a filing's -xbrl.zip in a raw snapshot (verified, read, not kept)")
    qf.add_argument("--verbose", action="store_true", help="also list totals the statement does not present")
    qf.set_defaults(func=qa_filing_report)
    qg.add_argument(
        "--folder", type=Path, required=True, help="raw snapshot folder: one folder of -xbrl.zip per issuer"
    )
    qg.add_argument("--verbose", action="store_true", help="every blocking total and conflict")
    qg.set_defaults(func=qa_gate_report)

    un = sub.add_parser("universe", help="the M4 issuer universe: candidate pool and frozen ranking (D-131, D-132)")
    usub = un.add_subparsers(dest="universe_command", required=True)
    up = usub.add_parser("pool", help="add the next block of 50 candidates to the verification pool, and its plan")
    ur = usub.add_parser("rank", help="the ranking by the frozen rule, verified so far (read-only unless --write)")
    for q in (up, ur):
        q.add_argument("--fsds", type=Path, required=True, help="the data sets folder (data/raw/sec/<date>/fsds)")
        q.add_argument("--pool", type=Path, default=universe_pool.POOL, help="the verification pool list")
        q.add_argument("--raw", type=Path, default=Path("data/raw/sec"), help="the SEC raw snapshots")
        q.add_argument("--design", choices=sorted(universe_rank.DESIGNS), default="v1",
                       help="v1: the 70 places as pre-registered; v2: 170, Guohuan's amendment (D-221)")  # fmt: skip
    up.add_argument("--plans", type=Path, default=Path("configs"), help="where download plans are written")
    up.set_defaults(func=universe_pool_report)
    ur.add_argument("--write", type=Path, help="save the ranked list and exclusions as CSV")
    ur.add_argument("--verbose", action="store_true", help="list every exclusion")
    ur.set_defaults(func=universe_rank_report)
    ux = usub.add_parser("xbrl-plan", help="write one release's 10-K XBRL download plan from the approved list")
    ux.add_argument("--tier", required=True, choices=sorted(universe_filings.TIERS), help="the release to plan")
    ux.add_argument("--ranked", type=Path, default=universe_filings.RANKED, help="the frozen ranked list")
    ux.add_argument("--approvals", type=Path, default=universe_filings.APPROVALS, help="Guohuan's list approvals")
    ux.add_argument("--raw", type=Path, default=Path("data/raw/sec"), help="the SEC raw snapshots")
    ux.add_argument("--plans", type=Path, default=Path("configs"), help="where the plan is written")
    ux.set_defaults(func=universe_xbrl_plan)
    ug = usub.add_parser("gate", help="the frozen issuer gate over the released issuers, and the next step (3e)")
    ug.add_argument("--ranked", type=Path, default=universe_filings.RANKED, help="the frozen ranked list")
    ug.add_argument("--approvals", type=Path, default=universe_filings.APPROVALS, help="Guohuan's list approvals")
    ug.add_argument("--raw", type=Path, default=Path("data/raw/sec"), help="the SEC raw snapshots")
    ug.add_argument("--cache", type=Path, default=xbrl_taxonomy.CACHE, help="Arelle's taxonomy cache folder")
    ug.add_argument("--manifest", type=Path, default=xbrl_taxonomy.MANIFEST, help="the cache's hash manifest")
    ug.add_argument(
        "--defects",
        type=Path,
        default=Path("data/curated/universe_defects.csv"),
        help="confirmed filing defects (III3)",
    )
    ug.add_argument("--reviews", type=Path, default=Path("data/curated/universe_reviews.csv"),
                    help="review clearances bound to conflict sets (Codex JJJ)")  # fmt: skip
    ug.add_argument("--through", help="judge the tiers through this one even when the count is met (TTT4; D-215)")
    ug.add_argument("--write", type=Path, help="save the table as CSV, with <name>.manifest.json (a record)")
    ug.add_argument("--verbose", action="store_true", help="name each issuer as it is judged")
    ug.add_argument("--groups", type=Path, default=universe_groups.REGISTER, help="design v2's register of groups")
    ug.set_defaults(func=universe_gate_report)
    uv = usub.add_parser("review", help="one held issuer's conflicting comparatives and the set's SHA-256 (JJJ)")
    uv.add_argument("--cik", type=int, required=True, help="the issuer's CIK")
    uv.add_argument("--ranked", type=Path, default=universe_filings.RANKED, help="the frozen ranked list")
    uv.add_argument("--approvals", type=Path, default=universe_filings.APPROVALS, help="Guohuan's list approvals")
    uv.add_argument("--raw", type=Path, default=Path("data/raw/sec"), help="the SEC raw snapshots")
    uv.add_argument("--cache", type=Path, default=xbrl_taxonomy.CACHE, help="Arelle's taxonomy cache folder")
    uv.add_argument("--manifest", type=Path, default=xbrl_taxonomy.MANIFEST, help="the cache's hash manifest")
    uv.add_argument("--defects", type=Path, default=Path("data/curated/universe_defects.csv"), help="defects (III3)")
    uv.add_argument("--write", type=Path, help="save the conflict set as the canonical JSON that is hashed")
    uv.set_defaults(func=universe_review_report)
    for q in (ug, uv):
        q.add_argument("--design", choices=sorted(universe_rank.DESIGNS), default="v1",
                       help="v1: the 70 places as pre-registered; v2: all 170, judged whole (D-221)")  # fmt: skip

    mo = sub.add_parser("monitor", help="M4 issuer monitor and watchlist (increment 5; D-155)")
    msub = mo.add_subparsers(dest="monitor_command", required=True)
    mr = msub.add_parser("rules", help="the frozen signal rules, dimensions and eligibility rule (5a; D-156)")
    mr.add_argument("--rules", type=Path, default=Path("data/curated/monitor_rules.csv"), help="the rules file")
    mr.set_defaults(func=monitor_rules_report)
    tr = sub.add_parser("treasury", help="M4 treasury module over the counted universe (increment 4; D-148)")
    tsub = tr.add_subparsers(dest="treasury_command", required=True)
    ti = tsub.add_parser("inputs", help="treasury inputs from each counted issuer's latest usable 10-K (4a; D-149)")
    ti.add_argument("--as-of", type=date.fromisoformat, default=universe_rank.CUTOFF,
                    help="the date whose last close bounds the filings used (default: the cutoff)")  # fmt: skip
    ti.add_argument("--zip", type=Path, help="read one filing zip instead (a reference check, e.g. Hershey)")
    ti.add_argument("--cik", type=int, help="with --zip: the filer's CIK (default: the entity of total assets)")
    ti.add_argument("--reconcile", type=Path, help="with --zip: compare usable values with M1's facts in this DuckDB")
    ti.add_argument("--map", type=Path, default=Path("data/curated/treasury_concepts.csv"), help="the concept map")
    ti.add_argument("--issuer-rows", type=Path, default=Path("data/curated/treasury_issuer_rows.csv"),
                    help="the approved issuer-scoped rows (D-161)")  # fmt: skip
    ti.add_argument("--ranked", type=Path, default=universe_filings.RANKED, help="the frozen ranked list")
    ti.add_argument("--approvals", type=Path, default=universe_filings.APPROVALS, help="Guohuan's list approvals")
    ti.add_argument("--raw", type=Path, default=Path("data/raw/sec"), help="the SEC raw snapshots")
    ti.add_argument("--cache", type=Path, default=xbrl_taxonomy.CACHE, help="Arelle's taxonomy cache folder")
    ti.add_argument("--manifest", type=Path, default=xbrl_taxonomy.MANIFEST, help="the cache's hash manifest")
    ti.add_argument("--defects", type=Path, default=Path("data/curated/universe_defects.csv"), help="defects (III3)")
    ti.add_argument("--reviews", type=Path, default=Path("data/curated/universe_reviews.csv"),
                    help="review clearances (Codex JJJ)")  # fmt: skip
    ti.add_argument("--write", type=Path, help="save every value as CSV (one row per issuer, measure and period)")
    ti.set_defaults(func=treasury_inputs_report)
    tf = tsub.add_parser("funding", help="cash conversion cycle and the no-rollover funding stress (4b; D-150)")
    for action in ti._actions:
        if action.dest in ("help", "reconcile", "write"):
            continue
        tf._add_action(action)
    tf.add_argument("--write", type=Path, help="save every figure as CSV, with its source and any reason")
    tf.set_defaults(func=treasury_funding_report)
    tr4c = tsub.add_parser(
        "rates", help="interest-rate shocks on debt repricing or refinanced within a year (4c; D-151)"
    )
    for action in tf._actions:
        if action.dest != "help":
            tr4c._add_action(action)
    tr4c.set_defaults(func=treasury_rates_report)
    tr4d = tsub.add_parser("fx", help="currency translation sensitivity on revenue (4d; D-152)")
    for action in tf._actions:
        if action.dest != "help":
            tr4d._add_action(action)
    tr4d.set_defaults(func=treasury_fx_report)
    tr4e = tsub.add_parser("leverage", help="own-history target leverage and debt headroom (4e; D-153)")
    for action in tf._actions:
        if action.dest != "help":
            tr4e._add_action(action)
    tr4e.set_defaults(func=treasury_leverage_report)

    def hershey_args(sub):
        sub.add_argument("--hsy-zip", type=Path, default=HSY_REFERENCE_ZIP, help="Hershey's FY2025 10-K -xbrl.zip")
        sub.add_argument("--db", type=Path, default=Path("data/local/aegis_m1.duckdb"), help="M1's DuckDB")
        sub.add_argument("--history-as-of", type=date.fromisoformat, default=date(2026, 11, 28),
                         help="the approved history's as-of date (default: 2026-11-28)")  # fmt: skip
        sub.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")

    tr4f = tsub.add_parser("table", help="the universe treasury table, slices 4b-4e together (4f; D-154)")
    for action in tf._actions:
        if action.dest not in ("help", "zip", "cik"):
            tr4f._add_action(action)
    tr4f.add_argument("--check", action="store_true", help="also run the Hershey cross-check against M3 (design v2 "
                                                           "always does)")  # fmt: skip
    rebuilt = "v2: the one logged {} on design v2's recount (D-237)"
    tr4f.add_argument("--design", choices=("v1", "v2"), default="v1", help=rebuilt.format("table"))
    hershey_args(tr4f)
    tr4f.set_defaults(func=treasury_table_report)
    tck = tsub.add_parser("check", help="Hershey's 10-K treasury inputs against M3's approved history (4f; D-154)")
    for action in ti._actions:
        if action.dest in ("map", "cache", "manifest", "as_of"):
            tck._add_action(action)
    hershey_args(tck)
    tck.set_defaults(func=treasury_check_report)

    mw = msub.add_parser("watchlist", help="the monitor over the admitted universe, the watchlist and the count "
                         "applied again (5c; D-158)")  # fmt: skip
    for action in tf._actions:
        if action.dest not in ("help", "zip", "cik"):
            mw._add_action(action)
    mw.add_argument("--rules", type=Path, default=Path("data/curated/monitor_rules.csv"), help="the rules file")
    mw.add_argument("--through", help="judge the gate's tiers through this one even when the count is met (TTT4)")
    mw.add_argument("--design", choices=sorted(universe_rank.DESIGNS), default="v1",
                    help="v2: the one logged recount over all 170 places (D-221)")  # fmt: skip
    mw.add_argument("--groups", type=Path, default=universe_groups.REGISTER, help="design v2's register of groups")
    mw.add_argument("--round", type=Path, default=Path("data/curated/universe_gate/round7_design_v2.manifest.json"),
                    help="design v2's committed gate round, which the recount must repeat")  # fmt: skip
    mw.add_argument("--hsy-zip", type=Path, default=HSY_REFERENCE_ZIP, help="Hershey's FY2025 10-K (reference)")
    mw.add_argument("--hsy-prior-zip", type=Path, default=HSY_PRIOR_ZIP, help="Hershey's FY2024 10-K (reference)")
    mw.add_argument("--db", type=Path, default=Path("data/local/aegis_m1.duckdb"), help="M1's DuckDB")
    mw.add_argument("--history-as-of", type=date.fromisoformat, default=date(2026, 11, 28),
                    help="the approved history's as-of date (default: 2026-11-28)")  # fmt: skip
    mw.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")
    mw.set_defaults(func=monitor_watchlist_report)

    ex = sub.add_parser("export", help="M4 exports (increment 7; D-168)")
    exsub = ex.add_subparsers(dest="sub", required=True)
    xp = exsub.add_parser("powerbi", help="the Power BI star schema from the pinned logged results (7b; D-170)")
    xp.add_argument("--design", choices=("v1", "v2"), default="v1", help=rebuilt.format("export"))
    xp.add_argument("--out", type=Path, help="a new folder, never overwritten (default: outputs/powerbi, for design v2 "
                                             "outputs/powerbi_v2)")  # fmt: skip
    xp.add_argument("--watchlist-log", type=Path, default=runlog.LOG, help="the run log holding the pinned entries")
    xp.add_argument("--ranked", type=Path, help="the ranked list (default: the design's)")
    xp.add_argument("--rules", type=Path, default=Path("data/curated/monitor_rules.csv"), help="the monitor rules")
    xp.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")
    xp.set_defaults(func=export_powerbi_report)

    po = sub.add_parser("portfolio", help="M4 portfolio views over SIMULATED exposures (increment 6; D-165)")
    psub = po.add_subparsers(dest="sub", required=True)
    ph = psub.add_parser("hold", help="one issuer's simulated exposure as a standalone hold case for the committee "
                         "(M5; D-183)")  # fmt: skip
    ph.add_argument("--cik", type=int, required=True)
    ph.add_argument("--as-of", type=date.fromisoformat, required=True, help="the committee's cutoff: it dates the case")
    ph.add_argument("--config", type=Path, default=Path("configs/exposures.toml"), help="the exposure configuration")
    ph.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")
    ph.set_defaults(func=portfolio_hold_report)
    pe = psub.add_parser("exposures", help="the simulated book joined to the pinned watchlist, totals by watch state "
                         "(6b; D-165)")  # fmt: skip
    pe.add_argument("--design", choices=("v1", "v2"), default="v1", help=rebuilt.format("book"))
    pe.add_argument("--config", type=Path, default=Path("configs/exposures.toml"), help="the exposure configuration")
    pe.add_argument("--watchlist-log", type=Path, default=runlog.LOG,
                    help="the run log holding the pinned watchlist entry")  # fmt: skip
    pe.add_argument("--write", type=Path, help="write the detail CSV (one row per simulated facility)")
    pe.add_argument("--totals-write", type=Path, help="write the totals CSV (one row per watch state, then all)")
    pe.add_argument("--log", type=Path, help="write an evidence line to this run log (D-118)")
    pe.set_defaults(func=portfolio_exposures_report)

    rl = sub.add_parser("runlog", help="the valuation run log: entries, inputs and outcomes (read-only; D-090)")
    rl.add_argument("--log", type=Path, default=runlog.LOG, help="the run log (JSON lines)")
    rl.set_defaults(func=runlog_report)

    rep = sub.add_parser("reproduce", help="M6: rebuild Hershey's case from the public files, without a key, and "
                                           "compare it with the approved results (D-239)")  # fmt: skip
    rep.add_argument("--out", type=Path, help="a new folder (default: outputs/reproduce-<time>)")
    rep.set_defaults(func=reproduce_report)

    rel = sub.add_parser("release", help="M6: which files may be published (D-233)")
    relsub = rel.add_subparsers(dest="group", required=True)
    rc = relsub.add_parser("check", help="every file has a decision, and no shipped file holds a private "
                                         "detail or a typed closing price (read-only)")  # fmt: skip
    rc.add_argument("--root", type=Path, default=Path("."), help="the checkout to read")
    rc.add_argument("--rules", type=Path, default=release.RULES, help="the release rules")
    rc.add_argument("--prices", type=Path, default=release.PRICES, help="the local price input (git-ignored)")
    rc.add_argument("--final", action="store_true", help="before an export: no file may be on hold, and the typed "
                                                         "prices must be there to check against")  # fmt: skip
    rc.set_defaults(func=release_check)
    rx = relsub.add_parser("export", help="copy the files that may be published from a clean checkout into a new "
                                          "folder, and check the copy (D-245)")  # fmt: skip
    rx.add_argument("--out", type=Path, required=True, help="a new folder outside the checkout")
    rx.add_argument("--prices", type=Path, default=release.PRICES, help="the local price input (git-ignored)")
    rx.set_defaults(func=release_export)

    r = sub.add_parser("runs", help="rebuild the run index (DuckDB) from the published run folders (D-053)")
    r.add_argument("--outputs", type=Path, default=Path("outputs"), help="folder holding <ticker>/runs/<run id>")
    r.add_argument("--index", type=Path, default=RUN_INDEX, help="the index file to rebuild (never the M1 store)")
    r.set_defaults(func=runs_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    args.argv = list(sys.argv[1:] if argv is None else argv)  # the run record's command line
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
