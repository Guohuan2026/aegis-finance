"""NYSE calendar and the point-in-time availability of filings (D-022).

Expected dates are NYSE's published holiday and early-close schedules for those years.
"""

from datetime import UTC, date, datetime

import pytest

from aegis import market_calendar as mc


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)


@pytest.mark.parametrize(
    ("year", "closed", "early"),
    [
        (2022, ["01-17", "02-21", "04-15", "05-30", "06-20", "07-04", "09-05", "11-24", "12-26"], ["11-25"]),
        (2025, ["01-01", "01-09", "01-20", "02-17", "04-18", "05-26", "06-19", "07-04", "09-01", "11-27", "12-25"],
         ["07-03", "11-28", "12-24"]),
        (2026, ["01-01", "01-19", "02-16", "04-03", "05-25", "06-19", "07-03", "09-07", "11-26", "12-25"],
         ["11-27", "12-24"]),
    ],
)  # fmt: skip
def test_holidays_and_early_closes_match_published_schedules(year, closed, early):
    assert sorted(mc.holidays(year)) == [date.fromisoformat(f"{year}-{d}") for d in closed]
    assert sorted(mc.early_closes(year)) == [date.fromisoformat(f"{year}-{d}") for d in early]


def test_easter():
    assert [mc.easter(y) for y in (2019, 2024, 2025, 2026)] == [
        date(2019, 4, 21), date(2024, 3, 31), date(2025, 4, 20), date(2026, 4, 5),
    ]  # fmt: skip


def test_closes_follow_daylight_saving_and_early_closes():
    assert mc.close_at(date(2026, 2, 18)) == utc(2026, 2, 18, 21)  # 16:00 EST
    assert mc.close_at(date(2026, 7, 2)) == utc(2026, 7, 2, 20)  # 16:00 EDT
    assert mc.close_at(date(2025, 11, 28)) == utc(2025, 11, 28, 18)  # 13:00 EST, day after Thanksgiving
    with pytest.raises(ValueError, match="not an NYSE trading day"):
        mc.close_at(date(2026, 2, 16))


def test_cutoff_on_a_non_trading_day_is_the_previous_close():
    assert mc.cutoff_at(date(2022, 2, 21)) == utc(2022, 2, 18, 21)  # Washington's Birthday -> Friday close
    assert mc.cutoff_at(date(2026, 2, 21)) == utc(2026, 2, 20, 21)  # Saturday -> Friday close


def test_hershey_10k_acceptance_times():
    """EDGAR acceptance times (UTC) from the submissions feed for HSY's FY2025, FY2024 and FY2021 10-Ks."""
    after_close = mc.available_at(datetime(2026, 2, 17, 21, 20, 15), date(2026, 2, 17))  # 16:20:15 EST
    assert after_close == (utc(2026, 2, 18, 21), "acceptance")
    morning = mc.available_at(datetime(2025, 2, 18, 15, 55, 47), date(2025, 2, 18))  # 10:55:47 EST
    assert morning == (utc(2025, 2, 18, 21), "acceptance")
    before_holiday = mc.available_at(datetime(2022, 2, 18, 21, 3, 10), date(2022, 2, 18))  # Friday 16:03 EST
    assert before_holiday == (utc(2022, 2, 22, 21), "acceptance")  # Monday was Washington's Birthday


def test_acceptance_after_an_early_close_waits_for_the_next_session():
    assert mc.available_at(utc(2025, 11, 28, 18, 30), date(2025, 11, 28)) == (utc(2025, 12, 1, 21), "acceptance")


def test_missing_acceptance_time_counts_from_the_next_close_and_is_flagged():
    assert mc.available_at(None, date(2026, 2, 17)) == (utc(2026, 2, 18, 21), "filing_date_fallback")
    assert mc.available_at(None, date(2022, 2, 18)) == (utc(2022, 2, 22, 21), "filing_date_fallback")


def test_out_of_range_years_are_refused():
    with pytest.raises(ValueError, match="covers 2000-2028"):
        mc.is_trading_day(date(2029, 3, 1))
