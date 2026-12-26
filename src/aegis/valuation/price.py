"""The analyst's dated price input (M3 increment 7, slice 7a; D-003, D-098, D-099).

The platform never fetches a price. Guohuan types each closing price, with its date, currency, source and who
recorded it, into `data/local/price_input.csv`, which git ignores (the `price_input` table of DATA_SCHEMA; H3 keeps
prices out of the repository). `configs/price_input.example.csv` holds the header to copy.

Point in time: a close stamped on a trading day D is known at the close of D, so the price usable at a cutoff is the
row with the latest price_date on or before it. Every field is required; the close must be a positive finite number
in USD for the listed common stock (Class B is not traded); the date must be an NYSE trading day; a row cannot have
been recorded before its close; and a company has at most one row per date. Rows for other companies are ignored.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from aegis import market_calendar

PRICES = Path("data/local/price_input.csv")
EXAMPLE = Path("configs/price_input.example.csv")
FIELDS = ("cik", "price_date", "close", "currency", "shares_basis", "source_name", "source_url_or_ref",
          "recorded_by", "recorded_at")  # fmt: skip
CURRENCY, BASIS = "USD", "common"


@dataclass(frozen=True)
class Price:
    cik: int
    price_date: date
    close: float
    currency: str
    shares_basis: str
    source_name: str
    source_ref: str
    recorded_by: str
    recorded_at: datetime


@dataclass(frozen=True)
class Usable:
    price: Price
    later: int  # rows for the company dated after the cutoff, ignored


def _row(r: dict[str, str], line: int, path: Path) -> Price:
    where = f"{path} line {line}"
    if any(not (r[f] or "").strip() for f in FIELDS):
        missing = [f for f in FIELDS if not (r[f] or "").strip()]
        raise ValueError(f"{where}: every field is required (missing {', '.join(missing)})")
    try:
        cik, day, close = int(r["cik"]), date.fromisoformat(r["price_date"]), float(r["close"])
        recorded = datetime.fromisoformat(r["recorded_at"])
    except ValueError as exc:
        raise ValueError(f"{where}: {exc}") from None
    if not (math.isfinite(close) and close > 0):
        raise ValueError(f"{where}: the close {r['close']} must be a positive number")
    if r["currency"] != CURRENCY:
        raise ValueError(f"{where}: only {CURRENCY} prices are supported, not {r['currency']!r}")
    if r["shares_basis"] != BASIS:
        raise ValueError(f"{where}: only the listed {BASIS} stock is supported, not {r['shares_basis']!r}")
    if not market_calendar.is_trading_day(day):
        raise ValueError(f"{where}: {day} is not an NYSE trading day, so it has no close")
    stamp = recorded if recorded.tzinfo else recorded.replace(tzinfo=market_calendar.ET)
    if stamp < market_calendar.close_at(day):
        raise ValueError(f"{where}: recorded at {r['recorded_at']}, before the {day} close")
    return Price(cik, day, close, r["currency"], r["shares_basis"], r["source_name"].strip(),
                 r["source_url_or_ref"].strip(), r["recorded_by"].strip(), recorded)  # fmt: skip


def read_prices(path: str | Path = PRICES) -> tuple[Price, ...]:
    """Every row, validated; refuses a missing file (with where to start), wrong columns or a ragged row."""
    path = Path(path)
    if not path.exists():
        raise ValueError(f"{path} does not exist: copy the header from {EXAMPLE} and type the dated close (D-003)")
    out: list[Price] = []
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(FIELDS)}")
        for line, r in enumerate(reader, start=2):
            if None in r or None in r.values():
                raise ValueError(f"{path} line {line}: the row has the wrong number of fields")
            out.append(_row(r, line, path))
    seen: set[tuple[int, date]] = set()
    for p in out:
        if (p.cik, p.price_date) in seen:
            raise ValueError(f"{path}: two rows for CIK {p.cik} on {p.price_date}")
        seen.add((p.cik, p.price_date))
    return tuple(out)


def usable(cik: int, cutoff: date, path: str | Path = PRICES) -> Usable:
    """The latest close on or before the cutoff for the company; refuses when there is none."""
    mine = [p for p in read_prices(path) if p.cik == cik]
    known = [p for p in mine if p.price_date <= cutoff]
    if not known:
        raise ValueError(f"{path}: no close for CIK {cik} dated on or before {cutoff}")
    return Usable(max(known, key=lambda p: p.price_date), sum(p.price_date > cutoff for p in mine))
