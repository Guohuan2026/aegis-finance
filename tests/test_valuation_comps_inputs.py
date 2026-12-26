"""The comps inputs and their QA (M3 increment 8, slice 8c-i; D-107). A synthetic company only: calendar quarters,
10-Qs for Q1 to Q3 and a 10-K each year."""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D

import duckdb
import pytest

from aegis.valuation import comps_inputs as ci

CIK = 1
Q_END = {1: (3, 31), 2: (6, 30), 3: (9, 30), 4: (12, 31)}
Q_START = {1: (1, 1), 2: (4, 1), 3: (7, 1), 4: (10, 1)}


def qs(y: int, q: int) -> date:
    return date(y, *Q_START[q])


def qe(y: int, q: int) -> date:
    return date(y, *Q_END[q])


def amount(name: str, y: int, q: int) -> D:
    base = {"Revenues": 1000, "OperatingIncomeLoss": 150, "DepreciationDepletionAndAmortization": 40,
            "EarningsPerShareDiluted": D("1.25")}[name]  # fmt: skip
    return D(base) + D(10 * q) + D(100 * (y - 2024)) if name != "EarningsPerShareDiluted" else base + D(q) / 100


DUR = ("Revenues", "OperatingIncomeLoss", "DepreciationDepletionAndAmortization", "EarningsPerShareDiluted")


def instants(acc: str, end: date, assets: int = 900) -> list[ci.Fact]:
    rows = {"Assets": assets, "LiabilitiesAndStockholdersEquity": 900, "CashAndCashEquivalentsAtCarryingValue": 50,
            "LongTermDebtNoncurrent": 300, "LongTermDebtCurrent": 20, **{f"Other{i}": i for i in range(6)}}  # fmt: skip
    return [ci.Fact(acc, f"us-gaap:{k}", "USD", None, end, D(v)) for k, v in rows.items()]


def ten_q(y: int, q: int) -> tuple[ci.Filing, list[ci.Fact]]:
    acc = f"q{y}{q}"
    facts = []
    for name in DUR:
        for yy in (y, y - 1):
            facts.append(ci.Fact(acc, f"us-gaap:{name}", "USD", qs(yy, q), qe(yy, q), amount(name, yy, q)))
            ytd = sum((amount(name, yy, k) for k in range(1, q + 1)), D(0))
            if q > 1:
                facts.append(ci.Fact(acc, f"us-gaap:{name}", "USD", qs(yy, 1), qe(yy, q), ytd))
    facts += instants(acc, qe(y, q)) + instants(acc, qe(y - 1, 4))
    facts.append(ci.Fact(acc, "dei:EntityCommonStockSharesOutstanding", "shares", None, date(y, Q_END[q][0] + 1, 20),
                         D(1000)))  # fmt: skip
    facts.append(ci.Fact(acc, "us-gaap:Assets", "USD", None, date(y, Q_END[q][0] + 1, 5), D(1)))  # a later event
    return ci.Filing(acc, "10-Q", qe(y, q)), facts


def ten_k(y: int) -> tuple[ci.Filing, list[ci.Fact]]:
    acc = f"k{y}"
    facts = []
    for name in DUR:
        for yy in (y, y - 1):
            facts.append(ci.Fact(acc, f"us-gaap:{name}", "USD", qs(yy, 1), qe(yy, 4),
                                 sum((amount(name, yy, k) for k in range(1, 5)), D(0))))  # fmt: skip
    facts += instants(acc, qe(y, 4)) + instants(acc, qe(y - 1, 4))
    facts.append(ci.Fact(acc, "dei:EntityCommonStockSharesOutstanding", "shares", None, date(y + 1, 2, 1), D(990)))
    return ci.Filing(acc, "10-K", qe(y, 4)), facts


def company(*filings) -> tuple[list[ci.Filing], dict[str, list[ci.Fact]]]:
    return [f for f, _ in filings], {f.accession: x for f, x in filings}


ALL = (ten_k(2024), ten_q(2025, 1), ten_q(2025, 2), ten_q(2025, 3), ten_k(2025), ten_q(2026, 1), ten_q(2026, 2),
       ten_q(2026, 3))  # fmt: skip


def source(name: str, *concepts: str, priority: int = 1, sign: int = 1) -> ci.Source:
    return ci.Source(name, priority, tuple((c, sign) for c in concepts))


SOURCES = (source("revenue", "us-gaap:Revenues"), source("operating_income", "us-gaap:OperatingIncomeLoss"),
           source("d_and_a", "us-gaap:DepreciationDepletionAndAmortization"),
           source("diluted_eps", "us-gaap:EarningsPerShareDiluted"),
           source("cash", "us-gaap:CashAndCashEquivalentsAtCarryingValue"),
           source("debt", "us-gaap:LongTermDebtNoncurrent", "us-gaap:LongTermDebtCurrent"),
           source("nci", "us-gaap:MinorityInterest"),
           source("shares", "dei:EntityCommonStockSharesOutstanding"))  # fmt: skip


def last_four(name: str, quarters: list[tuple[int, int]]) -> D:
    return sum((amount(name, y, q) for y, q in quarters), D(0))


def test_ltm_from_a_10q_is_the_last_four_quarters():
    r = ci.inputs(CIK, *company(*ALL), SOURCES)
    four = [(2025, 4), (2026, 1), (2026, 2), (2026, 3)]
    assert r.filing == ci.Filing("q20263", "10-Q", date(2026, 9, 30))
    assert r.values["revenue"] == last_four("Revenues", four)
    assert r.values["operating_income"] == last_four("OperatingIncomeLoss", four)
    assert r.values["d_and_a"] == last_four("DepreciationDepletionAndAmortization", four)
    assert r.values["diluted_eps"] == last_four("EarningsPerShareDiluted", four)
    assert "FY to 2025-12-31 + YTD to 2026-09-30 - YTD to 2025-09-30" in r.concepts["revenue"]
    assert (r.values["cash"], r.values["debt"], r.values["nci"], r.values["shares"]) == (50, 320, 0, 1000)
    assert r.concepts["nci"] == "none reported (0)" and "at 2026-10-20 (1 class(es))" in r.concepts["shares"]
    assert r.passed and {c.name for c in r.checks} >= {"balance_sheet_balances", "quarters_add_up:revenue"}


def test_ltm_from_a_10k_is_its_fiscal_year_and_a_tie_prefers_the_10k():
    r = ci.inputs(CIK, *company(*ALL[:5]), SOURCES)
    assert r.filing.accession == "k2025" and r.values["revenue"] == last_four(
        "Revenues", [(2025, q) for q in range(1, 5)]
    )
    assert r.passed  # the quarters of 2025 add up to its nine months
    q = ci.Filing("x", "10-Q", date(2025, 12, 31))
    assert ci.inputs(CIK, [*company(*ALL[:5])[0], q], company(*ALL[:5])[1], SOURCES).filing.accession == "k2025"


def test_a_filing_date_is_its_busiest_latest_balance_sheet_date():
    _, facts = ten_q(2026, 3)
    assert ci.period_end(facts) == date(2026, 9, 30)  # the lone later instant does not move it
    assert ci.period_end([f for f in facts if f.start]) is None


def test_priorities_parts_and_signs():
    f = [ci.Fact("a", "us-gaap:X", "USD", None, date(2026, 1, 1), D(5)),
         ci.Fact("a", "us-gaap:Y", "USD", None, date(2026, 1, 1), D(2))]  # fmt: skip
    src = (
        ci.Source("debt", 1, (("us-gaap:X", 1), ("us-gaap:Z", 1))),
        ci.Source("debt", 2, (("us-gaap:X", 1), ("us-gaap:Y", -1))),
    )
    assert ci.pick(f, src, "debt", None, date(2026, 1, 1)) == (D(3), "us-gaap:X + us-gaap:Y")  # 1 lacks Z
    assert ci.pick(f, src[:1], "debt", None, date(2026, 1, 1)) is None
    assert ci.pick(f, src, "debt", None, date(2026, 1, 2)) is None  # another date
    both = (ci.Source("debt", 2, (("us-gaap:Y", 1),)), ci.Source("debt", 1, (("us-gaap:X", 1),)))
    assert ci.pick(f, both, "debt", None, date(2026, 1, 1)) == (D(5), "us-gaap:X")  # priority 1 wins when both are


def test_a_missing_input_fails_the_peer_and_nci_may_be_absent():
    filings, facts = company(*ALL)
    facts = {
        a: [f for f in x if f.concept != "us-gaap:CashAndCashEquivalentsAtCarryingValue"] for a, x in facts.items()
    }
    r = ci.inputs(CIK, filings, facts, SOURCES)
    assert not r.passed and "cash" not in r.values
    assert [c.detail for c in r.checks if c.name == "reported:cash"] == ["cash is not reported"]
    gone = {a: [f for f in x if f.concept != "us-gaap:Revenues" or a != "k2025"] for a, x in company(*ALL)[1].items()}
    r = ci.inputs(CIK, filings, gone, SOURCES)
    assert not r.passed and "revenue" not in r.values


def test_shares_sum_the_classes_or_fall_back_to_the_balance_sheet():
    filings, facts = company(*ALL)
    acc = "q20263"
    extra = ci.Fact(acc, "dei:EntityCommonStockSharesOutstanding", "shares", None, date(2026, 10, 20), D(60))
    old = ci.Fact(acc, "dei:EntityCommonStockSharesOutstanding", "shares", None, date(2026, 10, 1), D(7))
    r = ci.inputs(CIK, filings, {**facts, acc: [*facts[acc], extra, old]}, SOURCES)
    assert r.values["shares"] == 1060 and "(2 class(es))" in r.concepts["shares"]
    no_dei = {a: [f for f in x if not f.concept.startswith("dei:")] for a, x in facts.items()}
    assert not ci.inputs(CIK, filings, no_dei, SOURCES).passed
    bs = ci.Fact(acc, "us-gaap:CommonStockSharesOutstanding", "shares", None, date(2026, 9, 30), D(995))
    src = (*SOURCES, ci.Source("shares", 2, (("us-gaap:CommonStockSharesOutstanding", 1),)))
    r = ci.inputs(CIK, filings, {**no_dei, acc: [*no_dei[acc], bs]}, src)
    assert r.passed and r.values["shares"] == 995


def test_an_unbalanced_sheet_or_quarters_that_do_not_add_up_fail():
    filings, facts = company(*ALL)

    def tamper(f: ci.Fact) -> ci.Fact:
        hit = f.concept == "us-gaap:Assets" and f.end == date(2026, 9, 30)
        return ci.Fact(f.accession, f.concept, f.unit, None, f.end, D(901)) if hit else f

    bad = {**facts, "q20263": [tamper(f) for f in facts["q20263"]]}
    r = ci.inputs(CIK, filings, bad, SOURCES)
    assert [c.passed for c in r.checks if c.name == "balance_sheet_balances"] == [False] and not r.passed
    q2 = [f if not (f.concept == "us-gaap:Revenues" and f.start == date(2026, 4, 1)) else
          ci.Fact(f.accession, f.concept, f.unit, f.start, f.end, f.value + 5) for f in facts["q20262"]]  # fmt: skip
    r = ci.inputs(CIK, filings, {**facts, "q20262": q2}, SOURCES)
    check = next(c for c in r.checks if c.name == "quarters_add_up:revenue")
    assert not check.passed and "gap 5" in check.detail and not r.passed
    assert next(c for c in r.checks if c.name == "quarters_add_up:operating_income").passed
    r = ci.inputs(CIK, [f for f in filings if f.accession != "q20262"], facts, SOURCES)
    assert "not all reported" in next(c for c in r.checks if c.name == "quarters_add_up:revenue").detail
    r = ci.inputs(CIK, *company(*ALL[:2]), SOURCES)
    assert (
        "no third-quarter 10-Q is eligible" in next(c for c in r.checks if c.name == "quarters_add_up:revenue").detail
    )
    with pytest.raises(ValueError, match="no 10-K or 10-Q is available"):
        ci.inputs(CIK, [], {}, SOURCES)


def test_the_map_is_read_and_checked(tmp_path):
    head = ",".join(ci.FIELDS) + "\n"
    ok = head + "1,debt,1,us-gaap:A,1,c,Claude\n1,debt,1,us-gaap:B,-1,c,Claude\n1,debt,2,us-gaap:C,1,c,Claude\n"
    (tmp_path / "m.csv").write_text(ok)
    assert ci.read_map(tmp_path / "m.csv") == {1: (ci.Source("debt", 1, (("us-gaap:A", 1), ("us-gaap:B", -1))),
                                                   ci.Source("debt", 2, (("us-gaap:C", 1),)))}  # fmt: skip
    for body, message in ((head + "1,debt,1,us-gaap:A,2,c,C\n", "sign must be 1 or -1"),
                          (head + "1,price,1,us-gaap:A,1,c,C\n", "unknown input"),
                          (head + "1,debt,1,A,1,c,C\n", "must name its taxonomy"),
                          (head + "1,debt,1,us-gaap:A,1,,C\n", "every field is required"),
                          (head + "1,debt,2,us-gaap:A,1,c,C\n", "has no priority 1"),
                          (head + "1,debt,1,us-gaap:A,1,c,C\n1,debt,1,us-gaap:A,1,c,C\n", "twice"),
                          ("cik,input\n1,debt\n", "columns must be")):  # fmt: skip
        (tmp_path / "b.csv").write_text(body)
        with pytest.raises(ValueError, match=message):
            ci.read_map(tmp_path / "b.csv")


def test_load_reads_only_filings_available_at_the_cutoff(tmp_path):
    con = duckdb.connect(str(tmp_path / "t.duckdb"))
    con.execute(
        "CREATE TABLE filing (accession VARCHAR, cik INTEGER, form VARCHAR, filed_date DATE, fy INTEGER, fp VARCHAR)"
    )
    con.execute("CREATE TABLE filing_acceptance (accession VARCHAR, cik INTEGER, form VARCHAR, filing_date DATE, "
                "accepted_at TIMESTAMP, snapshot_id VARCHAR)")  # fmt: skip
    con.execute("CREATE TABLE fact (accession VARCHAR, cik INTEGER, taxonomy VARCHAR, concept VARCHAR, unit VARCHAR, "
                "period_start DATE, period_end DATE, value DECIMAL(38, 6))")  # fmt: skip
    for acc, form, filed, accepted in (("k", "10-K", date(2026, 2, 10), "2026-02-10 21:00:00"),
                                       ("q", "10-Q/A", date(2026, 5, 1), "2026-05-01 21:30:00")):  # fmt: skip
        con.execute("INSERT INTO filing VALUES (?, 1, ?, ?, NULL, NULL)", [acc, form, filed])
        con.execute("INSERT INTO filing_acceptance VALUES (?, 1, ?, ?, ?, 's')", [acc, form, filed, accepted])
        end = date(2025, 12, 31) if acc == "k" else date(2026, 3, 31)
        con.execute("INSERT INTO fact VALUES (?, 1, 'us-gaap', 'Assets', 'USD', NULL, ?, 1)", [acc, end])
        con.execute("INSERT INTO fact VALUES (?, 1, 'dei', 'EntityCommonStockSharesOutstanding', 'shares', NULL, ?, 9)",
                    [acc, date(2026, 6, 1)])  # fmt: skip
    con.execute("INSERT INTO fact VALUES ('k', 2, 'us-gaap', 'Assets', 'USD', NULL, '2025-12-31', 1)")
    filings, facts = ci.load(con, 1, date(2026, 5, 1))  # the 10-Q/A was accepted 17:30 New York time, after the close
    assert filings == [ci.Filing("k", "10-K", date(2025, 12, 31))]
    assert {f.concept for f in facts["k"]} == {"us-gaap:Assets", "dei:EntityCommonStockSharesOutstanding"}
    filings, _ = ci.load(con, 1, date(2026, 5, 4))
    assert sorted(f.form for f in filings) == ["10-K", "10-Q"]  # an amendment counts as its base form
    assert ci.load(con, 1, date(2026, 2, 9)) == ([], {})
