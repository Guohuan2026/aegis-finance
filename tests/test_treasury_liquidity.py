"""The quarterly pilot liquidity schedule (slice 3b-i; Codex LL4-LL6, Claude's NN1-NN6, D-077)."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import date
from pathlib import Path

import pytest

from aegis import cli
from aegis.store import db
from aegis.treasury import liquidity as lq
from aegis.treasury import seasonality as se

ROOT = Path(__file__).resolve().parents[1]
TABLE = ROOT / se.TABLE
INSTRUMENTS = str(ROOT / "data/curated/debt_instruments.csv")
NOV = date(2026, 11, 28)
YEARS = (2026, 2027, 2028, 2029, 2030)
RATE = 0.034456484150783166
INPUT_HASH = "ab" * 32
RUN_ID = "20261202T000000.000000Z-" + INPUT_HASH[:12]
# The verified base run's annual lines, $m (rounded to 0.1): CFO, interest net, capex, dividends, repurchases.
FORECAST = {("CF", "cfo"): (2006.7, 2380.3, 2498.3, 2607.4, 2713.8),
            ("IS", "interest_net"): (-210.0, -213.5, -199.6, -198.0, -199.9),
            ("CF", "capex"): (-654.4, -678.1, -702.7, -728.1, -754.5),
            ("CF", "dividends"): (-1218.3, -1367.7, -1535.3, -1723.5, -1934.8),
            ("CF", "buybacks"): (-452.7, -253.0, -253.0, -253.0, -253.0)}  # fmt: skip
ASSUMPTIONS = {"min_cash": (686.169,) * 5, "refinance_share": (1.0,) * 5, "refinance_coupon": (RATE,) * 5,
               "valve_rate": (RATE,) * 5, "cp_rate": (RATE,) * 5, "bank_rate": (RATE,) * 5, "cash_rate": (0.0,) * 5,
               "bank_rollover_share": (0.0,) * 5, "cp_rollover_after_expiry": (0.0,) * 5,
               "revolver_refinance_share": (0.0,) * 5, "buybacks_offset": (239.4, 39.733, 39.733, 39.733, 39.733),
               "buyback_new_authorization": (0, 0, 0, 0, 500)}  # fmt: skip
# The Q3 2026 10-Q (0001628280-26-068136), nine months to 2026-09-27, $m in the concept map's signs.
NINE_MONTHS = {"cfo_before_interest": 1638.803 + 180.038, "capex": -304.986, "dividends": -859.224,
               "repurchases": -439.354}  # fmt: skip
NOTES_Q3 = {"hsy-deb-2027-7200": (193.639, 0.072), "hsy-note-2028-4550": (500, 0.0455),
            "hsy-note-2028-4250": (350, 0.0425), "hsy-note-2029-2450": (300, 0.0245),
            "hsy-note-2030-4750": (500, 0.0475), "hsy-note-2030-1700": (350, 0.017),
            "hsy-note-2032-4950": (500, 0.0495), "hsy-note-2033-4500": (400, 0.045),
            "hsy-note-2035-5100": (500, 0.051), "hsy-note-2046-3375": (300, 0.03375),
            "hsy-note-2049-3125": (400, 0.03125), "hsy-note-2050-2650": (350, 0.0265)}  # fmt: skip


def load_hsy(con):
    """The debt-snapshot store of the ladder tests plus the 10-Q cash-flow facts of the seasonality tests."""
    from tests.test_credit_maturities import load_hsy as ladder_store

    ladder_store(con)
    data = json.loads((ROOT / "tests/fixtures/hsy_seasonality_facts.json").read_text())
    con.executemany("INSERT OR IGNORE INTO filing VALUES (?, ?, ?, ?, ?, ?)", data["filings"])
    con.executemany("INSERT OR IGNORE INTO filing_acceptance VALUES (?, ?, ?, ?, ?, ?)", data["acceptance"])
    con.executemany("INSERT OR IGNORE INTO fact VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", data["facts"])
    return con


@pytest.fixture(scope="module")
def hsy():
    con = load_hsy(db.connect())
    yield con
    con.close()


def balances() -> list[tuple[str, str, int, float]]:
    """Year-end balances that follow the synthetic run's own flows: cash at the minimum, notes of 5,143.6 (the 2026
    note refinanced, as the run does), the FY2025 bank borrowings of 218.5 repaid in FY2026, the revolver the rest."""
    rows = [("BS", "cash", 2025, 925.9), ("DEBT", "notes.opening", 2026, 5143.6),
            ("DEBT", "bank_borrowings.opening", 2026, 218.5), ("DEBT", "commercial_paper.opening", 2026, 0.0),
            ("DEBT", "revolver.opening", 2026, 0.0)]  # fmt: skip
    position = 925.9 - 5143.6 - 218.5
    for i, y in enumerate(YEARS):
        cfo, interest_net, capex, dividends, buybacks = (FORECAST[k][i] for k in FORECAST)
        position += cfo + capex + dividends + buybacks  # CFO is after interest, as in the run
        revolver = 686.169 - 5143.6 - position
        rows += [("BS", "cash", y, 686.169), ("DEBT", "notes.closing", y, 5143.6), ("DEBT", "revolver.closing", y,
                 revolver), ("DEBT", "bank_borrowings.closing", y, 0.0), ("DEBT", "commercial_paper.closing", y, 0.0),
                 ("IS", "interest_expense_notes", y, interest_net + 5), ("IS", "interest_expense_short_term", y, -5.0),
                 ("IS", "interest_income_cash", y, 0.0)]  # fmt: skip
        if y > YEARS[0]:
            rows += [("DEBT", f"{k}.opening", y, v) for (g, k, fy, v) in [(g, line.split(".")[0], fy, v) for g, line,
                     fy, v in rows if g == "DEBT" and line.endswith(".closing") and fy == y - 1]]  # fmt: skip
    return rows


def publish(root: Path, as_of: date = NOV, change=None, extra=()) -> Path:
    """A synthetic verified base run with the base run's lines and assumptions; `change(assumptions)` edits them and
    `extra` (group, line, year, delta) moves a balance."""
    folder = root / "runs" / RUN_ID
    folder.mkdir(parents=True)
    with open(folder / "model.forecast.csv", "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["group", "line", "fiscal_year", "value"])
        for (g, line), values in FORECAST.items():
            w.writerows([g, line, y, v] for y, v in zip(YEARS, values, strict=True))
        moves = {(g, line, y): d for g, line, y, d in extra}
        w.writerows([g, line, y, v + moves.get((g, line, y), 0.0)] for g, line, y, v in balances())
    a = {k: list(v) for k, v in ASSUMPTIONS.items()}
    if change:
        change(a)
    with open(folder / "model.assumptions.csv", "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["key", "period_index", "value", "unit", "basis", "source_ref"])
        for k, values in a.items():
            w.writerows([k, i, v, "x", "test", ""] for i, v in enumerate(values))
    sha = {n: hashlib.sha256((folder / f"model.{n}.csv").read_bytes()).hexdigest() for n in ("forecast", "assumptions")}
    record = {"run_id": RUN_ID, "input_hash": INPUT_HASH, "cik": 47111, "as_of": as_of.isoformat(), "scenario": "base",
              "status": "approved", "draft": False, "publication": "verified", "validation": {"status": "passed"},
              "sidecars": {n: {"file": f"model.{n}.csv", "sha256": sha[n]} for n in sha}}  # fmt: skip
    (folder / "model.run.json").write_text(json.dumps(record))
    (root / "current.json").write_text(json.dumps({"run_id": RUN_ID, "run": f"runs/{RUN_ID}"}))
    return root


def run(hsy, tmp_path, **kw) -> lq.Schedule:
    return lq.schedule(hsy, 47111, kw.pop("cutoff", NOV), publish(tmp_path, **kw), TABLE, INSTRUMENTS)


def quarter(s, label):
    (q,) = [q for q in s.quarters if q.label == label]
    return q


def test_the_stub_is_the_year_less_the_printed_nine_months(hsy, tmp_path):
    s = run(hsy, tmp_path)
    assert (s.as_of, s.accession) == (date(2026, 9, 27), "0001628280-26-068136")
    stub = quarter(s, "Q4 FY2026 (stub)")
    assert (stub.start, stub.end) == (date(2026, 9, 28), date(2026, 12, 31))
    assert stub.flows["cfo_before_interest"] == pytest.approx(2006.7 + 210.0 - NINE_MONTHS["cfo_before_interest"])
    assert stub.flows["capex"] == pytest.approx(-654.4 - NINE_MONTHS["capex"])
    assert stub.flows["dividends"] == pytest.approx(-1218.3 - NINE_MONTHS["dividends"])
    assert stub.flows["repurchases_program"] == pytest.approx(-452.7 - NINE_MONTHS["repurchases"])
    assert stub.flows["repurchases_offset"] == 0
    assert all(c.status == "pass" for c in s.checks) and s.passed
    # The stub's 0.534 of the year's capex is outside FY2021-FY2025's Q4 range, so it is flagged, not changed.
    assert {f.line for f in s.flags} >= {"cfo_before_interest", "capex", "dividends"}


def test_later_years_use_the_approved_shares_and_reconcile(hsy, tmp_path):
    s = run(hsy, tmp_path)
    shares = {k: [float(x) for x in v] for k, v in se.require_approved(se.read_table(TABLE), 47111).items()}
    q1 = quarter(s, "Q1 FY2027")
    assert q1.flows["capex"] == pytest.approx(-678.1 * shares["capex"][0])
    # Program purchases (the run's total less the offset) fall in Q1; offset purchases are spread evenly (D-076).
    assert q1.flows["repurchases_program"] == pytest.approx(-253.0 + 39.733)
    assert quarter(s, "Q2 FY2027").flows["repurchases_program"] == 0
    assert all(quarter(s, f"Q{i} FY2027").flows["repurchases_offset"] == pytest.approx(-39.733 / 4) for i in (1, 2))
    for line in lq.LINES:
        assert sum(q.flows[line] for q in s.quarters if q.fiscal_year == 2028) == pytest.approx(
            {"cfo_before_interest": 2498.3 + 199.6, "capex": -702.7, "dividends": -1535.3,
             "repurchases_program": -253.0 + 39.733, "repurchases_offset": -39.733}[line])  # fmt: skip
    assert any("FY2030" in f.detail and f.line == "repurchases_program" for f in s.flags)


def test_stub_interest_by_hand(hsy, tmp_path):
    s = run(hsy, tmp_path)
    days = 95  # 2026-09-28 to 2026-12-31
    notes = sum(p * c for p, c in NOTES_Q3.values())
    expected = (notes + (269.116 + 166.896) * RATE) * days / 365  # CP and bank borrowings at their rates; no draws
    assert quarter(s, "Q4 FY2026 (stub)").interest == pytest.approx(expected, abs=1e-3)


def test_a_maturity_inside_a_quarter_is_paid_on_its_date(hsy, tmp_path):
    half = run(hsy, tmp_path, change=lambda a: a.update(refinance_share=[0.5] * 5))
    (p,) = [p for p in half.payments if p.instrument == "hsy-deb-2027-7200"]
    assert (p.when, p.gross, p.refinanced) == (date(2027, 8, 15), 193.639, pytest.approx(96.8195))
    full = run(hsy, tmp_path / "full")
    # Interest: from 2027-08-15 (47 days to Sep 30) only the refinanced half bears the refinance coupon.
    saved = 96.8195 * RATE * 47 / 365
    assert quarter(half, "Q3 FY2027").interest - quarter(full, "Q3 FY2027").interest == pytest.approx(-saved)
    # Cash at the maturity: the unrefinanced half is paid that day; interest accrues evenly (46 of 92 days elapsed).
    (c,) = [c for c in half.checkpoints if c.event == "hsy-deb-2027-7200 matures"]
    (f,) = [c for c in full.checkpoints if c.event == "hsy-deb-2027-7200 matures"]
    assert c.cash_before - f.cash_before == pytest.approx(-96.8195 + saved * 46 / 92)


def test_the_refinanced_coupon_replaces_the_old_one_from_the_maturity(hsy, tmp_path):
    s = run(hsy, tmp_path, change=lambda a: a.update(refinance_coupon=[0.10] * 5, valve_rate=[0.0] * 5))
    base = run(hsy, tmp_path / "b", change=lambda a: a.update(valve_rate=[0.0] * 5))
    # Q3 FY2027 (Jul 1 - Sep 30): the deb's 193.639 at 10% instead of the base 3.45% from 2027-08-15, 47 days.
    diff = quarter(s, "Q3 FY2027").interest - quarter(base, "Q3 FY2027").interest
    assert diff == pytest.approx(193.639 * (0.10 - RATE) * 47 / 365)


def test_the_revolver_expiry_is_the_first_gap(hsy, tmp_path):
    s = run(hsy, tmp_path)
    gap, peak = s.first_gap, s.peak_draw
    assert gap.when == date(2030, 10, 21) and gap.event.startswith("revolver expires") and gap.gap > 0
    assert peak.when < gap.when and peak.draws > 0
    after = [c for c in s.checkpoints if c.when >= date(2030, 10, 21)]
    assert all(c.draws == 0 and c.capacity_left == 0 for c in after)
    (p,) = [p for p in s.payments if p.when == date(2030, 10, 21)]
    (before,) = [c for c in s.checkpoints if c.when == date(2030, 9, 30)]
    assert p.gross == pytest.approx(269.116 + before.draws) and p.refinanced == 0  # no renewal assumed (L53)
    assert p.residual_need == pytest.approx(gap.shortfall)
    assert quarter(s, "Q4 FY2030").cp_end == 0
    # The bank borrowings are repaid at the first fiscal year end (rollover share 0), funded by the revolver.
    (bank,) = [c for c in s.checkpoints if c.event == "bank borrowings repaid"]
    assert bank.when == date(2026, 12, 31) and bank.draw > 0 and bank.cash_after == pytest.approx(686.169)


def test_draws_respect_capacity_and_surplus_repays_them(hsy, tmp_path):
    s = run(hsy, tmp_path)
    for c in s.checkpoints:
        if c.when < date(2030, 10, 21):
            assert c.draws <= 1875 - 269.116 + 1e-9 and c.capacity_left == pytest.approx(1875 - 269.116 - c.draws)
        if c.event.endswith(" end") and c.draws > 0:
            assert c.cash_after == pytest.approx(686.169)  # drawn only to the minimum, surplus repays
    assert any(c.draw < 0 for c in s.checkpoints)


def test_the_schedule_is_point_in_time(hsy, tmp_path):
    # At 2026-08-15 the Q3 10-Q is not filed: the schedule opens from the Q2 position and the six months to date.
    s = run(hsy, tmp_path, as_of=date(2026, 8, 15), cutoff=date(2026, 8, 15))
    assert s.as_of == date(2026, 6, 28) and s.accession == "0001628280-26-050900"
    stub = s.quarters[0]
    assert stub.label == "rest of FY2026 (stub)" and stub.start == date(2026, 6, 29)
    assert stub.flows["capex"] != pytest.approx(-654.4 - NINE_MONTHS["capex"])
    assert not any(f.detail.startswith("the stub is") for f in s.flags)  # the Q4 range applies to a Q4 stub only


def test_the_assumptions_must_match_the_run_record(hsy, tmp_path):
    root = publish(tmp_path)
    path = root / "runs" / RUN_ID / "model.assumptions.csv"
    path.write_text(path.read_text().replace("686.169", "600"))
    with pytest.raises(ValueError, match="does not match the run record's hash"):
        lq.schedule(hsy, 47111, NOV, root, TABLE, INSTRUMENTS)


def test_the_cli_reports_the_gap_as_a_finding(tmp_path, capsys):
    path = tmp_path / "store.duckdb"
    load_hsy(db.connect(path)).close()
    root = publish(tmp_path / "out")
    args = ["liquidity", "quarterly", "--db", str(path), "--cik", "47111", "--as-of", "2026-11-28", "--run-root",
            str(root), "--table", str(TABLE), "--instruments", INSTRUMENTS]  # fmt: skip
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert f"modelled, quarterly allocation of run {RUN_ID}" in out
    assert "First funding gap: " in out and "at 2030-10-21 (revolver expires; CP repaid)" in out
    assert "Peak revolver draw: " in out and "Refinancing need: " in out
    unapproved = tmp_path / "table.csv"
    unapproved.write_text(TABLE.read_text().replace("Guohuan", ""))
    assert cli.main([*args[:-3], str(unapproved), *args[-2:]]) == cli.EXIT_QA_FAILED
    assert "seasonality table cannot be used" in capsys.readouterr().err


def test_note_interest_stops_at_maturity_and_draws_bear_the_valve_rate(hsy, tmp_path):
    zero = {"refinance_coupon": [0.0] * 5, "cp_rate": [0.0] * 5, "bank_rate": [0.0] * 5, "valve_rate": [0.0] * 5}
    s = run(hsy, tmp_path, change=lambda a: a.update(zero))
    # Q3 FY2027 (Jul 1 - Sep 30, 92 days): the 7.2% debenture to 2027-08-14 (45 days), every other note all quarter.
    others = sum(p * c for n, (p, c) in NOTES_Q3.items() if n != "hsy-deb-2027-7200")
    expected = (others * 92 + 193.639 * 0.072 * 45) / 365
    assert quarter(s, "Q3 FY2027").interest == pytest.approx(expected)
    valve = run(hsy, tmp_path / "v", change=lambda a: a.update({**zero, "valve_rate": [0.05] * 5}))
    # Draws pay the valve rate on the quarter's opening balance: Q1 FY2027 opens with the stub's closing draws.
    opening = quarter(valve, "Q4 FY2026 (stub)").draws_end
    extra = quarter(valve, "Q1 FY2027").interest - quarter(s, "Q1 FY2027").interest
    assert opening > 0 and extra == pytest.approx(opening * 0.05 * 90 / 365)
    # By class: the draws' interest is short-term; the notes' is unchanged.
    q1, q1_base = quarter(valve, "Q1 FY2027").interest_by, quarter(s, "Q1 FY2027").interest_by
    assert q1["short_term"] == pytest.approx(opening * 0.05 * 90 / 365)
    assert q1["notes"] == pytest.approx(q1_base["notes"])


def test_draws_stop_at_capacity_and_the_rest_is_a_shortfall(hsy, tmp_path):
    s = run(hsy, tmp_path, change=lambda a: a.update(min_cash=[3000.0] * 5))
    first = s.checkpoints[0]
    assert first.draws == pytest.approx(1875 - 269.116) and first.capacity_left == 0
    assert first.shortfall == pytest.approx(3000 - first.cash_after) and first.shortfall > 0


NET_SNAPSHOT = 676.688 - 4643.639 - 269.116 - 166.896  # the 2026-09-27 position: cash less all principal
OPENING = NET_SNAPSHOT - (925.9 - 5143.6 - 218.5 + 1818.841 - 304.986 - 859.224 - 439.354 - 180.038)


def test_the_year_end_bridge_closes_on_opening_and_interest(hsy, tmp_path):
    s = run(hsy, tmp_path)
    c = lq.compare(s)
    assert [y.fiscal_year for y in c.years] == list(YEARS) and c.passed
    paid = 0.0
    for y in c.years:
        q, a = y.balances["net"]
        paid += -FORECAST[("IS", "interest_net")][y.fiscal_year - 2026] - y.interest["total"][0]
        assert y.bridge[0][1] == pytest.approx(OPENING) and y.bridge[1][1] == pytest.approx(paid)
        assert q - a == pytest.approx(OPENING + paid) and abs(y.residual) < 1e-9
    first = c.years[0]
    # FY2026's quarterly interest: the year-to-date interest paid plus the stub's; not split by class.
    assert first.interest["total"][0] == pytest.approx(180.038 + quarter(s, "Q4 FY2026 (stub)").interest)
    assert first.interest["notes"][0] is None and first.interest["notes"][1] == pytest.approx(210.0 - 5)
    # The debt mix: the snapshot has the 2026 note repaid and 269.1 of CP; the run refinanced the note and has no CP.
    assert first.balances["notes"] == (pytest.approx(4643.639), 5143.6)
    assert first.balances["cp"] == (pytest.approx(269.116), 0.0)


def test_interest_by_class_adds_up(hsy, tmp_path):
    s = run(hsy, tmp_path, change=lambda a: a.update(cash_rate=[0.01] * 5))
    for q in s.quarters:
        by = q.interest_by
        assert q.interest == pytest.approx(by["notes"] + by["short_term"] - by["cash_income"]) and by["cash_income"] > 0
    (fy27,) = [y for y in lq.compare(s).years if y.fiscal_year == 2027]
    assert fy27.interest["short_term"][0] == pytest.approx(sum(q.interest_by["short_term"] for q in s.quarters
                                                               if q.fiscal_year == 2027))  # fmt: skip
    assert lq.annual_balances(s.run, 2026, "opening") == {"cash": 925.9, "revolver": 0.0, "cp": 0.0, "bank": 218.5,
                                                           "notes": 5143.6}  # fmt: skip


def test_a_run_whose_balances_do_not_follow_its_flows_fails_the_bridge(hsy, tmp_path):
    c = lq.compare(run(hsy, tmp_path, extra=[("BS", "cash", 2028, 10.0)]))
    status = {ch.name: ch.status for ch in c.checks}
    assert status["fy2028_bridge"] == "fail" and status["fy2027_bridge"] == status["fy2029_bridge"] == "pass"
    (fy28,) = [y for y in c.years if y.fiscal_year == 2028]
    assert fy28.residual == pytest.approx(-10.0)


def test_the_cli_prints_the_year_ends_and_fails_a_broken_bridge(tmp_path, capsys):
    path = tmp_path / "store.duckdb"
    load_hsy(db.connect(path)).close()
    args = ["liquidity", "quarterly", "--db", str(path), "--cik", "47111", "--as-of", "2026-11-28", "--table",
            str(TABLE), "--instruments", INSTRUMENTS, "--run-root"]  # fmt: skip
    assert cli.main([*args, str(publish(tmp_path / "ok"))]) == 0
    out = capsys.readouterr().out
    assert "Year ends against the annual run (explained, not forced; D-078)" in out
    assert out.count("residual 0.0000") == 10 and "fy2030_bridge: pass" in out  # five blocks, five checks
    (notes,) = [line for line in out.splitlines() if line.strip().startswith("notes (principal)")][:1]
    assert notes.split()[-3:] == ["4,643.6", "5,143.6", "-500.0"]
    assert cli.main([*args, str(publish(tmp_path / "bad", extra=[("BS", "cash", 2028, 10.0)]))]) == cli.EXIT_QA_FAILED
    assert "fy2028_bridge: fail" in capsys.readouterr().out
