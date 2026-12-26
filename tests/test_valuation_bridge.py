"""The bridge from enterprise value to value per share (M3 increment 6, slice 6d; D-096)."""

from __future__ import annotations

import csv
import html
import re
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from aegis import cli, runlog
from aegis.model import freeze as fz
from aegis.valuation import bridge as vb
from aegis.valuation import dcf
from aegis.valuation import fcff as vf
from tests.test_valuation_dcf import DEC, SEP, setup, year  # noqa: F401 (setup is a fixture, used by name)

ROOT = Path(__file__).resolve().parents[1]
ACC = "0001628280-26-068136"
RAW = ROOT / "data/raw/sec/2026-11-25/hsy_filings"
NOV = date(2026, 11, 28)
FACTS = {"CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents": 676.688e6, "ShortTermBorrowings": 436.012e6,
         "LongTermDebtCurrent": 197.843e6, "LongTermDebtAndCapitalLeaseObligations": 4492.634e6,
         "LongTermDebtNoncurrent": 1.0, "DefinedBenefitPensionPlanLiabilitiesNoncurrent": 38.839e6,
         "OtherPostretirementDefinedBenefitPlanLiabilitiesNoncurrent": 93.389e6,
         "DefinedBenefitPlanAssetsForPlanBenefitsNoncurrent": 70.391e6}  # fmt: skip


def insert(con, facts: dict, accession: str = ACC, as_of: date = SEP) -> None:
    sql = (
        "INSERT INTO fact VALUES (?, 47111, 'us-gaap', ?, 'USD', ?, NULL, ?, ?, '10-Q', DATE '2026-10-28', NULL, NULL, "
    )
    for concept, value in facts.items():
        con.execute(sql + "NULL, 'test')", [f"{accession}-{as_of}-{concept}", concept, value, as_of, accession])


def test_balances_follow_the_concept_map_and_net_the_pension_plans(con):
    insert(con, FACTS)
    b = vb.balances(con, ACC, SEP)
    assert b.cash == pytest.approx(676.688)
    # long_term_debt takes the priority-1 concept (with finance leases), not LongTermDebtNoncurrent
    assert b.debt == pytest.approx({"short_term_debt": 436.012, "current_ltd": 197.843, "long_term_debt": 4492.634})
    assert b.pension == pytest.approx(38.839 + 93.389 - 70.391) and b.nci == 0.0
    insert(con, {"MinorityInterest": 12.5e6})
    assert vb.balances(con, ACC, SEP).nci == pytest.approx(12.5)
    assert vb.balances(con, ACC, SEP).accession == ACC


MISSING = [
    "ShortTermBorrowings",
    "OtherPostretirementDefinedBenefitPlanLiabilitiesNoncurrent",
    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
]


@pytest.mark.parametrize("missing", MISSING)
def test_a_line_the_filing_does_not_report_is_refused(con, missing):
    insert(con, {k: v for k, v in FACTS.items() if k != missing})
    with pytest.raises(ValueError, match="is not reported in"):
        vb.balances(con, ACC, SEP)
    with pytest.raises(ValueError, match="is not reported in"):
        vb.balances(con, ACC, date(2026, 6, 28))


def test_the_committed_share_counts_and_their_diluted_total():
    s = vb.read_shares(47111, SEP, ACC, ROOT / vb.SHARES)
    assert (s.common_outstanding, s.class_b, s.dilutive) == (166_939_511 - 20_580_446, 54_613_514, 537_000)
    assert s.diluted == 201_509_579
    with pytest.raises(ValueError, match="no common issued, common treasury, class_b issued, common dilutive"):
        vb.read_shares(47111, DEC, ACC, ROOT / vb.SHARES)


@pytest.mark.skipif(not RAW.exists(), reason="raw filings are local only (data/raw is not committed)")
def test_each_count_is_printed_in_the_cited_10q():
    text = (RAW / f"Archives__edgar__data__47111__{ACC.replace('-', '')}__hsy-20260927.htm").read_text(errors="replace")
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))
    with open(ROOT / vb.SHARES, newline="") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        if r["kind"] == "dilutive":
            assert "Employee stock options 68 — 176 — Performance and restricted stock units 469" in text
        else:
            caption = r["citation"].split("caption: ", 1)[1]
            assert caption in text and f"{int(r['shares']):,}" in caption


def test_a_ragged_unsourced_or_doubled_shares_table_is_refused(tmp_path):
    with open(ROOT / vb.SHARES, newline="") as fh:
        rows = list(csv.DictReader(fh))

    def write(rs, name="s.csv"):
        p = tmp_path / name
        with open(p, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=vb.FIELDS)
            w.writeheader()
            w.writerows(rs)
        return p

    for change, message in [({"approved_by": " "}, "needs its citation and who approved it"),
                            ({"citation": ""}, "needs its citation"), ({"shares": "1,000"}, "whole, non-negative"),
                            ({"kind": "authorized"}, "unknown share class and kind")]:  # fmt: skip
        with pytest.raises(ValueError, match=message):
            vb.read_shares(47111, SEP, ACC, write([{**rows[0], **change}, *rows[1:]]))
    with pytest.raises(ValueError, match="two"):
        vb.read_shares(47111, SEP, ACC, write([*rows, rows[0]]))
    big = [{**r, "shares": "999999999"} if r["kind"] == "treasury" else r for r in rows]
    with pytest.raises(ValueError, match="not positive"):
        vb.read_shares(47111, SEP, ACC, write(big))
    (tmp_path / "bad.csv").write_text("cik,as_of\n47111,2026-09-27\n")
    with pytest.raises(ValueError, match="columns must be"):
        vb.read_shares(47111, SEP, ACC, tmp_path / "bad.csv")
    (tmp_path / "ragged.csv").write_text(",".join(vb.FIELDS) + "\n47111,2026-09-27," + ACC + ",common,issued\n")
    with pytest.raises(ValueError, match="wrong number of fields"):
        vb.read_shares(47111, SEP, ACC, tmp_path / "ragged.csv")


def test_the_other_nonoperating_value_by_hand():
    d = dcf.value(SEP, DEC, 0.0, (year(2027, 100.0), year(2028, 110.0)), 0.08, 0.02, 0.12, 0.05)
    stub = 95 / 365
    other = {2026: -999.0, 2027: -50.0, 2028: -60.0}  # FY2026 is the stub's year: already in its CFO, so unused
    expected = (-50.0 * 0.8 * 1.08 ** -(stub + 0.5) - 60.0 * 0.8 * 1.08 ** -(stub + 1.5)
                - 60.0 * 0.8 * 1.02 / 0.06 * 1.08 ** -(stub + 2))  # fmt: skip
    assert vb.nonoperating_value(d, DEC, (year(2027, 100.0), year(2028, 110.0)), other) == pytest.approx(expected)
    with pytest.raises(ValueError, match="no forecast years"):
        vb.nonoperating_value(d, DEC, (), other)


def balances(**kw) -> vb.Balances:
    base = {"as_of": SEP, "accession": ACC, "cash": 500.0, "debt": {"short_term_debt": 100.0, "long_term_debt": 900.0},
            "pension": 40.0, "nci": 10.0}  # fmt: skip
    return vb.Balances(**{**base, **kw})


SHARES = vb.Shares(SEP, ACC, 150_000_000, 50_000_000, 1_000_000)


def test_the_bridge_by_hand():
    d = dcf.value(SEP, DEC, 0.0, (year(2027, 100.0),), 0.08, 0.02, 0.12, 0.05)
    r = vb.bridge(d, balances(), SHARES, -200.0, 0.25, 0.09, NOV)
    equity = d.enterprise_value + 500.0 - 1000.0 - 40.0 * 0.75 - 10.0 - 200.0
    assert (r.cash, r.debt, r.pension_after_tax, r.nci, r.other_nonoperating) == (500.0, 1000.0, 30.0, 10.0, -200.0)
    assert r.equity == pytest.approx(equity) and r.shares == 201_000_000
    assert r.per_share == pytest.approx(equity * 1e6 / 201_000_000)
    assert r.per_share_at_cutoff == pytest.approx(r.per_share * 1.09 ** (62 / 365))
    assert vb.bridge(d, balances(), SHARES, -200.0, 0.25, 0.09, SEP).per_share_at_cutoff == r.per_share


def test_mismatched_inputs_and_a_negative_equity_are_refused():
    d = dcf.value(SEP, DEC, 0.0, (year(2027, 100.0),), 0.08, 0.02, 0.12, 0.05)
    with pytest.raises(ValueError, match="must be at 2026-09-27"):
        vb.bridge(d, balances(as_of=DEC), SHARES, 0.0, 0.25, 0.09, NOV)
    with pytest.raises(ValueError, match="must be at 2026-09-27"):
        vb.bridge(d, balances(), vb.Shares(DEC, ACC, 1, 1, 0), 0.0, 0.25, 0.09, NOV)
    with pytest.raises(ValueError, match="different filings"):
        vb.bridge(d, balances(accession="x"), SHARES, 0.0, 0.25, 0.09, NOV)
    with pytest.raises(ValueError, match="is before the valuation date"):
        vb.bridge(d, balances(), SHARES, 0.0, 0.25, 0.09, date(2026, 9, 1))
    with pytest.raises(ValueError, match="is not positive"):
        vb.bridge(d, balances(), SHARES, -1e9, 0.25, 0.09, NOV)


@pytest.fixture
def bridge_setup(request, monkeypatch):
    base = request.getfixturevalue("setup")
    sched = cli.treasury_liquidity.schedule(None)  # the DCF fixture's stand-in, with the 10-Q's accession added
    monkeypatch.setattr(cli.treasury_liquidity, "schedule", lambda *a: SimpleNamespace(**vars(sched), accession=ACC))
    monkeypatch.setattr(cli.valuation_bridge, "balances", lambda con, acc, as_of: balances())
    base["args"] = ["value", "bridge", *base["args"][2:], "--shares", str(ROOT / vb.SHARES)]
    return base


def test_the_bridge_cli_is_gated_and_logs_its_balances(bridge_setup, capsys):
    s = bridge_setup
    assert cli.main(s["args"]) == cli.EXIT_QA_FAILED
    assert "refused by the valuation gate" in capsys.readouterr().err
    fz.freeze(s["base"], "f", "Claude", "test", s["ledger"], now=datetime(2026, 12, 8, tzinfo=UTC))
    assert cli.main(s["args"]) == 0
    out = capsys.readouterr().out
    years = vf.years(s["b"])
    w = 0.8 * (0.0491 + 0.7125 * 0.045) + 0.2 * 0.0602 * 0.75  # as in test_valuation_dcf
    ke = 0.0491 + 0.7125 * 0.045
    stub = dcf.stub_cash_flow({"cfo_before_interest": 300.0, "capex": -100.0}, 10.0, years[0].tax_rate)
    d = dcf.value(SEP, DEC, stub, years[1:], w, dcf.TERMINAL_GROWTH, dcf.RONIC, 0.0491)
    other = {y.fiscal_year: -30.0 for y in years}
    shares, pv = vb.read_shares(47111, SEP, ACC, ROOT / vb.SHARES), vb.nonoperating_value(d, DEC, years[1:], other)
    r = vb.bridge(d, balances(), shares, pv, 0.25, ke, NOV)
    assert f"value per share ${r.per_share:,.2f} at 2026-09-27" in out
    assert f"${r.per_share_at_cutoff:,.2f}" in out
    assert "diluted shares 201,509,579" in out and "noncontrolling interests" in out and "Not investment advice" in out
    started, finished = runlog.read_log(s["log"])
    assert started["command"] == "value bridge" and finished["outcome"] == "shown"
    assert (
        finished["result"]["bridge"]["per_share"] == r.per_share and finished["result"]["bridge"]["shares"] == r.shares
    )
    assert finished["result"]["dcf"]["enterprise_value"] == r.enterprise_value
    assert started["config"]["bridge"]["cash"] == 500.0 and started["config"]["bridge"]["dilutive"] == 537_000


def test_a_changed_balance_is_a_revision_and_a_negative_equity_fails(bridge_setup, capsys, monkeypatch):
    s = bridge_setup
    fz.freeze(s["base"], "f", "Claude", "test", s["ledger"])
    assert cli.main(s["args"]) == 0
    monkeypatch.setattr(cli.valuation_bridge, "balances", lambda con, acc, as_of: balances(debt={"x": 1e9}))
    capsys.readouterr()
    assert cli.main(s["args"]) == cli.EXIT_QA_FAILED
    assert "a revision needs a stated reason" in capsys.readouterr().err
    assert cli.main([*s["args"], "--revision-reason", "restated debt"]) == cli.EXIT_QA_FAILED
    assert "is not positive" in capsys.readouterr().err
    assert runlog.read_log(s["log"])[-1]["outcome"] == "failed"
