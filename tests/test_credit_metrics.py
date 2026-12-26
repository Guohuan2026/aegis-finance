"""Credit metrics on GAAP reported debt (M3 increment 2, slice 2a; Codex GG, D-068)."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import date
from pathlib import Path

import pytest

from aegis import cli
from aegis.credit import metrics as cm
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / cm.POLICY
FIXTURE = ROOT / "tests/fixtures/hsy_companyfacts_trimmed.json"
SUBMISSIONS = ROOT / "tests/fixtures/hsy_submissions_trimmed.json"
OVERRIDES = ROOT / "data/curated/overrides.csv"
WINDOWS = ROOT / "data/curated/history_windows.csv"
LEASES = ROOT / "tests/fixtures/hsy_lease_facts.json"
NOV = date(2026, 11, 28)


def test_the_policy_names_six_reported_five_lease_adjusted_and_two_adjusted_cited_ratios():
    assert [(m.metric_id, m.family) for m in cm.read_policy(POLICY) if m.family in cm.OWN_COMMAND] == [
        ("dscr", "cfads")
    ]  # reported by `aegis credit cfads` (D-071), not by `aegis credit metrics`
    policy = cm.table_policy(cm.read_policy(POLICY))
    assert [m.metric_id for m in policy] == ["debt_to_ebitda", "net_debt_to_ebitda", "ebitda_to_net_interest",
                                             "ebit_to_net_interest", "cfo_to_debt", "fcf_to_debt",
                                             "lease_debt_to_ebitdar", "lease_net_debt_to_ebitdar",
                                             "ebitdar_to_interest_and_lease_cost", "cfo_to_lease_debt",
                                             "fcf_to_lease_debt", "debt_to_adj_ebitda",
                                             "adj_ebitda_to_net_interest"]  # fmt: skip
    assert all(m.source and m.definition for m in policy)
    assert all("not the Section 5.03" in m.definition for m in policy if "interest" in m.denominator)
    leased = [m for m in policy if m.family == "lease-adjusted"]
    assert len(leased) == 5 and all("D-069" in m.source for m in leased)
    assert "finance leases are already in reported debt" in leased[0].definition
    assert all("after operating lease payments" in m.definition for m in leased if m.numerator in ("cfo", "fcf"))
    adjusted = [m for m in policy if m.family == "adjusted"]
    assert len(adjusted) == 2 and all("D-070" in m.source for m in adjusted)
    assert "not a measure Hershey publishes" in adjusted[0].definition


@pytest.mark.parametrize(("row", "message"), [
    ("x,leverage,total_debt,ebitdax,X,d,s", "unknown component"),
    ("debt_to_ebitda,leverage,total_debt,ebitda,X,d,s", "listed twice"),
    ("y,leverage,total_debt,ebitda,X,d,", "needs a label, a definition and a source"),
])  # fmt: skip
def test_the_policy_refuses_bad_rows(tmp_path, row, message):
    p = tmp_path / "p.csv"
    p.write_text(",".join(cm.POLICY_FIELDS) + "\ndebt_to_ebitda,leverage,total_debt,ebitda,X,d,s\n" + row + "\n")
    with pytest.raises(ValueError, match=message):
        cm.read_policy(p)


def test_components_by_hand():
    # Operating income 100, D&A 20; debt 10 + 5 + 85; cash 30; interest_net -8 (an expense); CFO 90, capex -40.
    c = cm.components(100, 20, 10, 5, 85, 30, -8, 90, -40)
    assert c == {"ebitda": 120, "ebit": 100, "total_debt": 100, "cash": 30, "net_debt": 70, "net_interest": 8,
                 "cfo": 90, "fcf": 50}  # fmt: skip
    r = {m.metric_id: m.value for m in cm.ratios(c, cm.read_policy(POLICY), cm.HISTORY, 2025) if m.value is not None}
    assert r == pytest.approx({"debt_to_ebitda": 100 / 120, "net_debt_to_ebitda": 70 / 120,
                               "ebitda_to_net_interest": 15, "ebit_to_net_interest": 12.5, "cfo_to_debt": 0.9,
                               "fcf_to_debt": 0.5})  # fmt: skip


@pytest.mark.parametrize("ebitda", [0, -5])
def test_a_zero_or_negative_denominator_is_not_meaningful(ebitda):
    c = cm.components(ebitda - 20, 20, 10, 5, 85, 30, 8, 90, -40)  # EBITDA as given; net interest income
    r = {m.metric_id: m for m in cm.ratios(c, cm.read_policy(POLICY), cm.HISTORY, 2025)}
    for mid in ("debt_to_ebitda", "net_debt_to_ebitda", "ebitda_to_net_interest", "ebit_to_net_interest"):
        assert (r[mid].value, r[mid].note) == (None, cm.NOT_MEANINGFUL)
    assert r["cfo_to_debt"].value == pytest.approx(0.9)


def test_net_cash_keeps_its_negative_ratio_and_is_labelled():
    c = cm.components(100, 20, 10, 5, 85, 160, -8, 90, -40)  # cash 160 > debt 100
    (nd,) = [m for m in cm.ratios(c, cm.read_policy(POLICY), cm.HISTORY, 2025) if m.metric_id == "net_debt_to_ebitda"]
    assert nd.value == pytest.approx(-60 / 120) and nd.note == cm.NET_CASH


def load_hsy(con):
    """Hershey's trimmed companyfacts and submissions, plus the lease facts of every 10-K from FY2019 (slice 2b)."""
    db.load_companyfacts(con, FIXTURE)
    db.load_submissions(con, SUBMISSIONS)
    db.load_overrides(con, OVERRIDES)
    data = json.loads(LEASES.read_text())
    con.executemany("INSERT OR IGNORE INTO filing VALUES (?, ?, ?, ?, ?, ?)", data["filings"])
    con.executemany("INSERT OR IGNORE INTO filing_acceptance VALUES (?, ?, ?, ?, ?, ?)", data["acceptance"])
    con.executemany("INSERT OR IGNORE INTO fact VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", data["facts"])
    return con


@pytest.fixture(scope="module")
def hsy():
    con = load_hsy(db.connect())
    yield con
    con.close()


def test_hersheys_fy2025_metrics_equal_the_printed_10k(hsy):
    r = {(m.metric_id, m.fiscal_year): m for m in cm.history_metrics(hsy, 47111, NOV, cm.read_policy(POLICY), WINDOWS)}
    # Printed, FY2025 10-K, $ thousands: operating profit 1,441,528; D&A 503,701; debt 218,546 + 503,327 +
    # 4,681,194; cash 925,859; interest expense, net 190,206; CFO 2,277,367; capital additions 454,622.
    ebitda, debt = 1_441_528 + 503_701, 218_546 + 503_327 + 4_681_194
    assert r[("debt_to_ebitda", 2025)].value == pytest.approx(debt / ebitda)
    assert r[("net_debt_to_ebitda", 2025)].value == pytest.approx((debt - 925_859) / ebitda)
    assert r[("ebitda_to_net_interest", 2025)].value == pytest.approx(ebitda / 190_206)
    assert r[("ebit_to_net_interest", 2025)].value == pytest.approx(1_441_528 / 190_206)
    assert r[("fcf_to_debt", 2025)].value == pytest.approx((2_277_367 - 454_622) / debt)
    assert {m.basis for m in r.values()} == {cm.HISTORY} and round(r[("debt_to_ebitda", 2025)].value, 2) == 2.78


def test_history_is_point_in_time(hsy):
    before = {m.fiscal_year for m in cm.history_metrics(hsy, 47111, date(2026, 2, 17), cm.read_policy(POLICY),
                                                         WINDOWS)}  # fmt: skip
    assert 2025 not in before  # the FY2025 10-K was accepted after the close of 2026-02-17


LINES = {("IS", "operating_income"): 200.0, ("IS", "interest_net"): -10.0, ("CF", "depreciation"): 30.0,
         ("CF", "amortization"): 10.0, ("CF", "cfo"): 150.0, ("CF", "capex"): -50.0, ("BS", "short_term_debt"): 20.0,
         ("BS", "current_ltd"): 30.0, ("BS", "long_term_debt"): 430.0, ("BS", "cash"): 80.0}  # fmt: skip
INPUT_HASH = "ab" * 32
RUN_ID = "20261202T000000.000000Z-" + INPUT_HASH[:12]


def publish(root: Path, **changes) -> Path:
    """A synthetic published run: current.json, the run record and one forecast year (2026)."""
    folder = root / "runs" / RUN_ID
    folder.mkdir(parents=True)
    with open(folder / "model.forecast.csv", "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["group", "line", "fiscal_year", "value"])
        for (g, line), v in LINES.items():
            w.writerow([g, line, 2026, v])
    sha = hashlib.sha256((folder / "model.forecast.csv").read_bytes()).hexdigest()
    record = {"run_id": RUN_ID, "input_hash": INPUT_HASH, "cik": 47111, "as_of": "2026-11-28", "scenario": "base",
              "status": "approved", "draft": False, "publication": "verified", "validation": {"status": "passed"},
              "sidecars": {"forecast": {"file": "model.forecast.csv", "sha256": sha, "rows": len(LINES)}}}  # fmt: skip
    record.update(changes)
    (folder / "model.run.json").write_text(json.dumps(record))
    (root / "current.json").write_text(json.dumps({"run_id": RUN_ID, "run": f"runs/{RUN_ID}"}))
    return root


def test_forecast_metrics_come_from_the_matching_verified_run(tmp_path):
    b = cm.resolve_run(publish(tmp_path), 47111, NOV)
    r = {m.metric_id: m for m in cm.forecast_metrics(b, cm.read_policy(POLICY))}
    # EBITDA 200 + 30 + 10 = 240; debt 480; net interest 10; FCF 100.
    assert r["debt_to_ebitda"].value == pytest.approx(2.0) and r["ebitda_to_net_interest"].value == pytest.approx(24)
    assert r["fcf_to_debt"].value == pytest.approx(100 / 480)
    assert {m.basis for m in r.values()} == {f"modelled, run {RUN_ID}"} and b.years() == (2026,)
    leased = [m for m in r.values() if m.metric_id.startswith(("lease", "ebitdar", "cfo_to_lease", "fcf_to_lease"))]
    assert len(leased) == 5 and {(m.value, m.note) for m in leased} == {(None, cm.NOT_AVAILABLE)}  # HH6
    adj = [r["debt_to_adj_ebitda"], r["adj_ebitda_to_net_interest"]]
    assert {(m.value, m.note) for m in adj} == {(None, cm.NOT_AVAILABLE)}  # II6: no adjustment schedule


@pytest.mark.parametrize(("changes", "message"), [
    ({"as_of": "2026-11-27"}, "as of 2026-11-27"),
    ({"cik": 1}, "for CIK 1"),
    ({"status": "draft"}, "not the approved base set"),
    ({"scenario": "bear"}, "not the approved base set"),
    ({"publication": "unverified draft"}, "not verified"),
    ({"validation": {"status": "failed"}}, "not verified"),
    ({"input_hash": "cd" * 32}, "does not name its input hash"),
    ({"sidecars": {"forecast": {"file": "model.forecast.csv", "sha256": "0" * 64}}}, "does not match"),
])  # fmt: skip
def test_a_run_that_does_not_match_is_refused(tmp_path, changes, message):
    with pytest.raises(ValueError, match=message):
        cm.resolve_run(publish(tmp_path, **changes), 47111, NOV)


def test_an_edited_forecast_file_is_refused(tmp_path):
    root = publish(tmp_path)
    path = root / "runs" / RUN_ID / "model.forecast.csv"
    path.write_text(path.read_text().replace("430.0", "43.0"))
    with pytest.raises(ValueError, match="does not match"):
        cm.resolve_run(root, 47111, NOV)


def test_the_cli_prints_history_and_the_modelled_years(hsy, tmp_path, capsys):
    store = tmp_path / "store.duckdb"
    load_hsy(db.connect(store)).close()
    args = ["credit", "metrics", "--db", str(store), "--cik", "47111", "--as-of", "2026-11-28", "--windows",
            str(WINDOWS), "--policy", str(POLICY), "--run-root", str(publish(tmp_path / "out"))]  # fmt: skip
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert "FY2019-FY2025: reported history" in out and f"FY2026-FY2026: modelled, run {RUN_ID}" in out
    assert "not the Section 5.03 covenant" in out and "2.78" in out
    assert "Lease-adjusted, history only" in out and "finance leases are already in reported debt" in out
    (row,) = [line for line in out.splitlines() if line.strip().startswith("Lease-adj. debt / EBITDAR")]
    assert row.split()[-2:] == ["2.86", "n.a."]  # FY2025 from the filing; FY2026 modelled years have no leases
    assert "lease inputs, FY2019: operating lease cost from 0000047111-21-000007" in out
    (adj,) = [line for line in out.splitlines() if line.strip().startswith("Total debt / Aegis-adj. EBITDA")]
    assert adj.split()[-2:] == ["2.23", "n.a."] and "not a measure Hershey publishes" in out
    bad = publish(tmp_path / "bad", as_of="2026-11-27")
    assert cli.main([*args[:-1], str(bad)]) == 0
    assert "forecast not shown" in capsys.readouterr().out
