"""Credit metrics over the last twelve months and the bridge to the Section 5.03 PTI (slice 2e; Codex KK1-KK5,
D-073)."""

from __future__ import annotations

import csv
import dataclasses
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from test_credit_maturities import load_hsy as load_ladder_store

from aegis import cli
from aegis.credit import covenants as cov
from aegis.credit import ltm, metrics
from aegis.credit import quarterly as q
from aegis.model import history as hist
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
INPUTS = ROOT / ltm.INPUTS
NOV = date(2026, 11, 28)
SEP = date(2026, 9, 27)
PATHS = {
    "inputs_path": INPUTS,
    "covenant_inputs": ROOT / q.INPUTS,
    "adjustments_path": ROOT / cov.ADJUSTMENTS,
    "windows_path": ROOT / q.QUARTER_WINDOWS,
    "annual_path": ROOT / hist.WINDOWS,
    "reviews_path": ROOT / cov.REVIEWS,
    "policy": metrics.read_policy(ROOT / metrics.POLICY),
}
M = Decimal(1_000_000)


def load_hsy(con):
    """The ladder test's store (companyfacts, filings, acceptance times, covenant facts, 10-Q cash) and the LTM-only
    duration facts (operating profit, D&A, CFO, capex, other non-operating, interest paid)."""
    load_ladder_store(con)
    facts = json.loads((ROOT / "tests/fixtures/hsy_ltm_facts.json").read_text())["facts"]
    con.executemany("INSERT OR IGNORE INTO fact VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", facts)
    return con


@pytest.fixture(scope="module")
def hsy():
    con = load_hsy(db.connect())
    yield con
    con.close()


def edited_map(tmp_path: Path, change) -> Path:
    """A copy of the LTM input map with `change(row)` applied to every row."""
    with open(INPUTS, newline="") as fh:
        reader = csv.DictReader(fh)
        fields, rows = reader.fieldnames, [change(dict(r)) for r in reader]
    path = tmp_path / "ltm_inputs.csv"
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    return path


def test_the_ltm_map_repeats_the_covenant_rows_it_reuses():
    """KK1: the anchor and tie-out rows are the covenant map's, word for word; the covenant map is not changed."""
    with open(ROOT / q.INPUTS, newline="") as fh:
        covenant = {r["input"]: r for r in csv.DictReader(fh)}
    with open(INPUTS, newline="") as fh:
        mine = {r["input"]: r for r in csv.DictReader(fh)}
    reused = set(covenant) - {"restructuring_charges"}
    assert all(mine[name] == covenant[name] for name in reused)
    assert set(mine) - reused == {"operating_income", "d_and_a", "cfo", "capex", "other_nonoperating", "interest_paid"}
    assert q.ANCHOR in q.load_inputs(INPUTS)


def test_hersheys_ltm_ratios_at_the_latest_quarter(hsy):
    assert ltm.latest_quarter(hsy, 47111, NOV, ROOT / q.QUARTER_WINDOWS) == SEP
    r = ltm.ltm(hsy, 47111, SEP, NOV, **PATHS)
    assert [(c.label, c.accession) for c in r.four_quarters.columns] == [
        ("fy", "0001628280-26-008586"), ("ytd", "0001628280-26-068136"),
        ("ytd_comparative", "0001628280-26-068136")]  # fmt: skip
    # $ thousands, FY2025 10-K + nine months 2026 - nine months 2025 (printed): operating profit
    # 1,441,528 + 2,100,987 - 996,615; D&A 503,701 + 405,371 - 371,180.
    assert r.amounts["operating_income"] == 2_545_900_000 and r.amounts["d_and_a"] == 537_892_000
    assert r.amounts["cfo"] == 2_565_356_000 and r.amounts["capex"] == -443_071_000
    # The Q3 2026 10-Q's balance sheet: debt 5,126,489 (short-term + current + long-term), cash 676,688.
    assert sum(r.balance[k] for k in ("short_term_debt", "current_ltd", "long_term_debt")) == 5_126_489_000
    assert r.balance["cash"] == 676_688_000
    assert not r.failed and r.label == "LTM to 2026-09-27"
    got = {v.metric_id: v for v in r.ratios}
    assert round(got["debt_to_ebitda"].value, 4) == round(5_126.489 / 3_083.792, 4)
    assert round(got["ebit_to_net_interest"].value, 4) == round(2_545.9 / 196.531, 4)
    assert round(got["fcf_to_debt"].value, 4) == round(2_122.285 / 5_126.489, 4)
    reported = {m.metric_id for m in PATHS["policy"] if m.family in ("leverage", "coverage", "cash_flow")}
    assert {k for k, v in got.items() if v.value is not None} == reported and len(reported) == 6
    assert all(v.note == metrics.NOT_AVAILABLE for k, v in got.items() if k not in reported)  # KK2


def test_the_bridge_reaches_the_reviewed_covenant_pti(hsy):
    r = ltm.ltm(hsy, 47111, SEP, NOV, **PATHS)
    lines = dict(r.bridge)
    assert lines["LTM EBITDA"] == 3_083_792_000 and lines["= pretax income"] == 2_318_510_000
    assert lines["plus operating identity residual"] == 0
    assert lines["plus counted covenant adjustments"] == 6_403_000  # the covenant's counted adjustment
    assert r.bridge[-1] == ("= bridged PTI", r.covenant.pti_usd) and r.covenant.pti_usd == 2_521_444_000
    assert r.covenant.label == cov.REVIEWED and r.covenant.compliance == "pass"
    (tie,) = [c for c in r.checks if c.name == "covenant_pti_tie"]
    assert (tie.status, tie.residual) == ("pass", 0.0)
    ops = [c for c in r.checks if c.name == "operating_identity"]
    assert [(c.column, c.status) for c in ops] == [("fy", "pass"), ("ytd", "pass"), ("ytd_comparative", "pass")]


def test_bridge_lines_sum_to_the_covenant_definition():
    v = {"operating_income": Decimal(100), "d_and_a": Decimal(30), "net_interest_expense": Decimal(9),
         "other_nonoperating": Decimal(-2), "pretax_income": Decimal(88), "net_income": Decimal(66),
         "income_tax": Decimal(21), "gross_interest_expense": Decimal(12), "capitalized_interest": Decimal(1),
         "interest_income": Decimal(2)}  # fmt: skip
    lines = ltm.bridge_lines(v, Decimal(5))
    steps = [x for name, x in lines if not name.startswith("=")]
    assert lines[0][1] + sum(steps[1:]) == lines[-1][1] == 66 + 21 + 9 + 5  # NI + tax + CNIE + adjustments
    assert dict(lines)["plus operating identity residual"] == 88 - (100 - 9 - 2)
    assert dict(lines)["plus net income identity residual (net income + NCI + tax - pretax)"] == 66 + 21 - 88


def test_a_failed_operating_identity_withholds_every_ratio(hsy, tmp_path):
    def flip(r):
        if r["input"] == "other_nonoperating":
            r["sign"] = "-1"
        return r

    r = ltm.ltm(hsy, 47111, SEP, NOV, **{**PATHS, "inputs_path": edited_map(tmp_path, flip)})
    assert {c.column for c in r.failed if c.name == "operating_identity"} == {"fy", "ytd", "ytd_comparative"}
    assert all(v.value is None and v.note == ltm.WITHHELD for v in r.ratios)


def test_a_bridge_that_misses_the_covenant_pti_fails(hsy, monkeypatch):
    real = cov.covenant_test

    def off(*args, **kwargs):
        res = real(*args, **kwargs)
        return dataclasses.replace(res, pti_usd=res.pti_usd + 1_000)  # $1,000: above the $500 tolerance

    monkeypatch.setattr(cov, "covenant_test", off)
    r = ltm.ltm(hsy, 47111, SEP, NOV, **PATHS)
    (tie,) = r.failed
    assert tie.name == "covenant_pti_tie" and tie.residual == -0.001
    assert all(v.note == ltm.WITHHELD for v in r.ratios)


def test_a_covenant_on_other_filing_columns_fails_the_tie(hsy, monkeypatch):
    real = cov.covenant_test

    def other(*args, **kwargs):
        res = real(*args, **kwargs)
        fq = res.four_quarters
        moved = dataclasses.replace(fq.columns[0], accession="0000047111-25-000014")
        return dataclasses.replace(res, four_quarters=dataclasses.replace(fq, columns=(moved, *fq.columns[1:])))

    monkeypatch.setattr(cov, "covenant_test", other)
    r = ltm.ltm(hsy, 47111, SEP, NOV, **PATHS)
    (tie,) = r.failed
    assert (tie.name, tie.residual) == ("covenant_pti_tie", 0.0) and "different filing columns" in tie.detail


def test_an_unapproved_quarter_is_refused(hsy, tmp_path):
    windows = tmp_path / "q.csv"
    with open(ROOT / q.QUARTER_WINDOWS) as fh:
        windows.write_text("".join(line for line in fh if not line.startswith("47111,2026-09-27,")))
    with pytest.raises(ValueError, match="not approved for CIK 47111: 2026-09-27"):
        ltm.ltm(hsy, 47111, SEP, NOV, **{**PATHS, "windows_path": windows})
    assert ltm.latest_quarter(hsy, 47111, NOV, windows) == date(2026, 6, 28)


def test_the_ltm_figures_are_point_in_time(hsy):
    # Before the Q3 10-Q (filed 2026-10-29): the latest approved quarter is June.
    assert ltm.latest_quarter(hsy, 47111, date(2026, 10, 28), ROOT / q.QUARTER_WINDOWS) == date(2026, 6, 28)
    r = ltm.ltm(hsy, 47111, date(2026, 6, 28), date(2026, 10, 28), **PATHS)
    assert r.four_quarters.columns[1].accession == "0001628280-26-050900" and not r.failed
    with pytest.raises(ValueError, match="no 10-Q available at 2026-10-28"):
        ltm.ltm(hsy, 47111, SEP, date(2026, 10, 28), **PATHS)
    # Before the FY2025 10-K and the 2026 10-Qs: the approved 2026 quarter ends have no 10-Q yet.
    with pytest.raises(ValueError, match="no approved quarter end"):
        ltm.latest_quarter(hsy, 47111, date(2025, 4, 30), ROOT / q.QUARTER_WINDOWS)


def test_a_basis_check_that_cannot_be_made_prints_unchecked(tmp_path, capsys):
    path = tmp_path / "store.duckdb"
    con = load_hsy(db.connect(path))
    con.execute("DELETE FROM filing WHERE accession = '0001628280-25-047471'")  # the Q3 2025 10-Q
    con.close()
    args = ["credit", "ltm", "--db", str(path), "--cik", "47111", "--as-of", "2026-11-28", "--windows",
            str(ROOT / hist.WINDOWS), "--inputs", str(INPUTS), "--policy", str(ROOT / metrics.POLICY)]  # fmt: skip
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert "comparative_as_first_reported (ytd_comparative): unchecked" in out  # KK3: not shown as a pass


def test_the_cli_prints_the_ltm_ratios_and_the_bridge(hsy, tmp_path, capsys):
    path = tmp_path / "store.duckdb"
    load_hsy(db.connect(path)).close()
    args = ["credit", "ltm", "--db", str(path), "--cik", "47111", "--as-of", "2026-11-28", "--windows",
            str(ROOT / hist.WINDOWS), "--inputs", str(INPUTS), "--policy", str(ROOT / metrics.POLICY)]  # fmt: skip
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert "LTM to 2026-09-27 for CIK 47111" in out
    (row,) = [line for line in out.splitlines() if line.strip().startswith("Total debt / EBITDA")]
    assert row.split()[-1] == "1.66"
    (pti,) = [line for line in out.splitlines() if "= bridged PTI" in line]
    assert pti.split()[-1] == "2,521.444" and "ratio 12.25x; compliance: pass" in out
    assert "covenant_pti_tie (all): pass" in out
    flip = lambda r: {**r, "sign": "-1"} if r["input"] == "other_nonoperating" else r  # noqa: E731
    assert cli.main([*args[:-3], str(edited_map(tmp_path, flip)), *args[-2:]]) == cli.EXIT_QA_FAILED
    assert "withheld" in capsys.readouterr().out
    assert cli.main([*args[:7], "2026-02-17", *args[8:]]) == cli.EXIT_NOT_FOUND
