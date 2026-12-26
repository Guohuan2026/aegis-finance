"""Cited amortization (D-034) on a synthetic fact table: which filing, date and duration are used.
All numbers are made up."""

from datetime import date

import pytest

from aegis.model import amortization, drivers
from aegis.model.history import History
from aegis.store import db

CIK = 999
END_2023, END_2024 = date(2023, 12, 31), date(2024, 12, 31)


def history() -> History:
    return History(
        cik=CIK,
        as_of=date(2025, 3, 3),
        basis="as_of:2025-03-03",
        years=(2023, 2024),
        values={("d_and_a", 2024): 50.0, ("ppe_net", 2023): 400.0},
        period_end={2023: END_2023, 2024: END_2024},
        accession={("BS", 2023): "A-2023", ("CF", 2023): "A-2023", ("BS", 2024): "A-2024", ("CF", 2024): "A-2024"},
    )


@pytest.fixture
def con():
    c = db.connect()
    yield c
    c.close()


def fact(con, concept: str, value_m: float, accession: str, end: date, start: date | None = None) -> None:
    n = con.execute("select count(*) from fact").fetchone()[0]
    con.execute(
        "insert into fact values (?, ?, 'us-gaap', ?, 'USD', ?, ?, ?, ?, '10-K', ?, null, null, null, 'synthetic')",
        [f"f{n}", CIK, concept, value_m * 1_000_000, start, end, accession, end],
    )


def estimate(con, accession: str, end: date, first: float = 10.0) -> None:
    for i, concept in enumerate(amortization.ESTIMATE):
        fact(con, concept, first - i, accession, end)


def test_the_estimate_comes_from_the_opening_balance_sheets_filing_at_its_date(con):
    estimate(con, "A-2024", END_2024)  # the opening 10-K
    estimate(con, "A-2025", date(2025, 12, 31), first=99.0)  # a later 10-K, after the model's date
    estimate(con, "A-2024", END_2023, first=77.0)  # same filing, another date
    cited = amortization.load(con, history())
    assert cited.source == "A-2024"
    assert cited.estimate == pytest.approx((10.0, 9.0, 8.0, 7.0, 6.0))


def test_expense_by_year_uses_each_years_cash_flow_filing_and_annual_durations(con):
    estimate(con, "A-2024", END_2024)
    fact(con, amortization.EXPENSE, 10.0, "A-2024", END_2024, start=date(2024, 1, 1))
    fact(con, amortization.EXPENSE, 2.5, "A-2024", END_2024, start=date(2024, 10, 1))  # a quarter: ignored
    fact(con, amortization.EXPENSE, 9.0, "A-2023", END_2023, start=date(2023, 1, 1))
    fact(con, amortization.EXPENSE, 9.5, "A-2024", END_2023, start=date(2023, 1, 1))  # not FY2023's CF filing
    cited = amortization.load(con, history())
    assert cited.expense == pytest.approx({2023: 9.0, 2024: 10.0})
    assert cited.expense_source == {2023: "A-2023", 2024: "A-2024"}


def test_no_estimate_gives_none_and_a_partial_one_is_refused(con):
    assert amortization.load(con, history()) is None
    for concept in amortization.ESTIMATE[:4]:
        fact(con, concept, 5.0, "A-2024", END_2024)
    with pytest.raises(ValueError, match=r"incomplete.*YearFive"):
        amortization.load(con, history())


def test_conflicting_values_in_one_filing_are_refused(con):
    estimate(con, "A-2024", END_2024)
    fact(con, amortization.ESTIMATE[0], 11.0, "A-2024", END_2024)
    with pytest.raises(ValueError, match="conflicting"):
        amortization.load(con, history())


def test_the_depreciation_rate_excludes_amortization_once_it_is_cited():
    h = history()
    assert drivers.driver_history(h)["depreciation_rate"][2024] == pytest.approx(50.0 / 400.0)  # interim
    cited = amortization.Amortization({2024: 10.0}, {2024: "A-2024"}, (10.0,) * 5, "A-2024")
    split = drivers.driver_history(h, cited)
    assert split["depreciation_rate"][2024] == pytest.approx((50.0 - 10.0) / 400.0)
    assert split["amortization"] == {2023: None, 2024: 10.0}
    # A year without a filed expense is undefined, never filled in from total D&A.
    no_expense = amortization.Amortization({}, {}, (10.0,) * 5, "A-2024")
    assert drivers.driver_history(h, no_expense)["depreciation_rate"][2024] is None
