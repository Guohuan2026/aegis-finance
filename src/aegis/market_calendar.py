"""NYSE sessions and closing times, for point-in-time cutoffs (DECISIONS D-022), and the Federal Reserve
Board's posting days (D-236).

A value stamped at the close of day D may use only information accepted by EDGAR at or before that
close. This module gives the closes. It is rule-based: NYSE's regular holiday rules, the 13:00 early
closes, and the unscheduled closures listed below. It covers 2000-2028 and raises outside that range.
Unscheduled closures announced after this table was written are not included (docs/LIMITATIONS.md).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
FIRST_YEAR, LAST_YEAR = 2000, 2028
REGULAR_CLOSE, EARLY_CLOSE = time(16), time(13)
MON, THU, FRI, SAT, SUN = 0, 3, 4, 5, 6
UNSCHEDULED_CLOSURES = {
    date(2001, 9, 11): "September 11 attacks",
    date(2001, 9, 12): "September 11 attacks",
    date(2001, 9, 13): "September 11 attacks",
    date(2001, 9, 14): "September 11 attacks",
    date(2004, 6, 11): "National day of mourning, President Reagan",
    date(2007, 1, 2): "National day of mourning, President Ford",
    date(2012, 10, 29): "Hurricane Sandy",
    date(2012, 10, 30): "Hurricane Sandy",
    date(2018, 12, 5): "National day of mourning, President George H. W. Bush",
    date(2025, 1, 9): "National day of mourning, President Carter",
}


def _check(year: int) -> None:
    if not FIRST_YEAR <= year <= LAST_YEAR:
        raise ValueError(f"market calendar covers {FIRST_YEAR}-{LAST_YEAR}, not {year}")


def easter(year: int) -> date:
    """Gregorian Easter Sunday (anonymous Gregorian algorithm)."""
    a, (b, c) = year % 19, divmod(year, 100)
    d, e = divmod(b, 4)
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    weekday_shift = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * weekday_shift) // 451
    month, day = divmod(h + weekday_shift - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The n-th given weekday of a month; n = -1 is the last one."""
    if n > 0:
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))
    last = (date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(day: date) -> date:
    """Saturday holidays are observed on Friday, Sunday holidays on Monday."""
    return day + timedelta(days={SAT: -1, SUN: 1}.get(day.weekday(), 0))


@cache
def holidays(year: int) -> dict[date, str]:
    _check(year)
    out = {}
    new_year = date(year, 1, 1)
    if new_year.weekday() != SAT:  # NYSE does not close on the preceding Friday (Dec 31)
        out[_observed(new_year)] = "New Year's Day"
    out[_nth_weekday(year, 1, MON, 3)] = "Martin Luther King Jr. Day"
    out[_nth_weekday(year, 2, MON, 3)] = "Washington's Birthday"
    out[easter(year) - timedelta(days=2)] = "Good Friday"
    out[_nth_weekday(year, 5, MON, -1)] = "Memorial Day"
    if year >= 2022:
        out[_observed(date(year, 6, 19))] = "Juneteenth"
    out[_observed(date(year, 7, 4))] = "Independence Day"
    out[_nth_weekday(year, 9, MON, 1)] = "Labor Day"
    out[_nth_weekday(year, 11, THU, 4)] = "Thanksgiving Day"
    out[_observed(date(year, 12, 25))] = "Christmas Day"
    return out | {d: why for d, why in UNSCHEDULED_CLOSURES.items() if d.year == year}


@cache
def early_closes(year: int) -> frozenset[date]:
    """13:00 closes: July 3 and December 24 when they fall Monday to Thursday, and the day after Thanksgiving."""
    _check(year)
    days = {date(year, 7, 3), date(year, 12, 24)}
    out = {d for d in days if d.weekday() <= THU}
    out.add(_nth_weekday(year, 11, THU, 4) + timedelta(days=1))
    return frozenset(out)


@cache
def board_closed(year: int) -> frozenset[date]:
    """Weekdays on which the Federal Reserve Board is closed and posts no release (D-236): the holidays of its K.8
    calendar, and the days of mourning above, on which federal offices closed too.

    The Board, unlike the Reserve Banks, also closes on the Friday before a Saturday holiday (K.8).
    """
    _check(year)
    days = {date(year, 1, 1), _nth_weekday(year, 1, MON, 3), _nth_weekday(year, 2, MON, 3),
            _nth_weekday(year, 5, MON, -1), date(year, 7, 4), _nth_weekday(year, 9, MON, 1),
            _nth_weekday(year, 10, MON, 2), date(year, 11, 11), _nth_weekday(year, 11, THU, 4),
            date(year, 12, 25), date(year + 1, 1, 1)}  # fmt: skip
    if year >= 2021:
        days.add(date(year, 6, 19))
    return frozenset(d for d in {_observed(d) for d in days} | set(UNSCHEDULED_CLOSURES) if d.year == year)


def first_board_day_after(day: date) -> date:
    """The first weekday after `day` on which the Federal Reserve Board posts its daily releases."""
    day += timedelta(days=1)
    while day.weekday() > FRI or day in board_closed(day.year):
        day += timedelta(days=1)
    return day


def is_trading_day(day: date) -> bool:
    return day.weekday() <= FRI and day not in holidays(day.year)


def close_at(day: date) -> datetime:
    """The close of a trading session, as a UTC datetime."""
    if not is_trading_day(day):
        raise ValueError(f"{day} is not an NYSE trading day")
    local = REGULAR_CLOSE if day not in early_closes(day.year) else EARLY_CLOSE
    return datetime.combine(day, local, tzinfo=ET).astimezone(UTC)


def last_session_on_or_before(day: date) -> date:
    while not is_trading_day(day):
        day -= timedelta(days=1)
    return day


def first_session_after(day: date) -> date:
    day += timedelta(days=1)
    while not is_trading_day(day):
        day += timedelta(days=1)
    return day


def cutoff_at(as_of: date) -> datetime:
    """The point-in-time cutoff for a value stamped `as_of`: the last close on or before that date (UTC)."""
    return close_at(last_session_on_or_before(as_of))


def available_at(accepted_at: datetime | None, filed: date) -> tuple[datetime, str]:
    """The first close at which a filing may be used, and how that was determined.

    With an EDGAR acceptance time (naive UTC or aware): the first close at or after it. Without one,
    the filing date alone cannot place it before or after that day's close, so it counts from the
    first close strictly after the filing date and is flagged as a fallback (D-022).
    """
    if accepted_at is None:
        return close_at(first_session_after(filed)), "filing_date_fallback"
    accepted = accepted_at if accepted_at.tzinfo else accepted_at.replace(tzinfo=UTC)
    day = accepted.astimezone(ET).date()
    if is_trading_day(day) and accepted <= close_at(day):
        return close_at(day), "acceptance"
    return close_at(first_session_after(day)), "acceptance"
