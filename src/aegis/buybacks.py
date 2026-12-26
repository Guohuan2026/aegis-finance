"""Share repurchases and their authorizations: a cited, curated table (K4, L5; D-040, D-042).

The table (data/curated/buyback_authorizations.csv) is typed from the 10-K's MD&A share-repurchase
table and the 10-Qs' Item 2 (Part II) repurchase disclosures, one row per disclosed figure:
- `program_purchases`: repurchases under a Board authorization, for a period (`period_start` to
  `period_end`); a 10-Q period is year to date;
- `offset_purchases`: repurchases "to replace Treasury Stock issued for stock options and incentive
  compensation", which use no authorization;
- `remaining`: the dollar amount left under one program (`program`, its approval month) at `period_end`;
- `authorized`: a new authorization. `program` is its approval month; one dated only to a month
  (`date_precision` month) is given as the month's last day, the latest it can be, so it never covers
  purchases made before its approval (N2, D-043).

Amounts are whole dollars, as printed, with `rounding` the printed precision. Every row cites its page
and quotes it. `author` and `approved_by` record the H9 review. Rows are used only from the acceptance of
their filing (`aegis.model.authorization`).
"""

from __future__ import annotations

import csv
import re
from calendar import monthrange
from datetime import date
from pathlib import Path

import pandas as pd

KINDS = {
    "program_purchases": "repurchases under a Board authorization, for the period",
    "offset_purchases": "repurchases offsetting incentive-plan issuance, outside any authorization",
    "remaining": "dollar amount remaining under one program at the period end",
    "authorized": "a new Board authorization",
}
PURCHASES = ("program_purchases", "offset_purchases")
COLUMNS = ("event_id", "cik", "accession", "kind", "program", "period_start", "period_end", "date_precision", "amount",
           "rounding", "citation", "quotes", "author", "approved_by")  # fmt: skip
PRECISIONS = ("day", "month")
MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])")  # a program's name: its approval month


def _date(text: str) -> date | None:
    return date.fromisoformat(text) if text.strip() else None


def read_authorizations(path: str | Path) -> pd.DataFrame:
    """Read and validate the curated table. Refuses an unknown kind, a missing citation or quote, a
    purchase row without its period, a program row without its program, or a duplicate event id."""
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise ValueError(f"{path}: columns {reader.fieldnames} differ from {list(COLUMNS)}")
        rows = list(reader)
    seen = set()
    out = []
    for r in rows:
        where = f"{path}: {r['event_id'] or '(no event_id)'}"
        if not r["event_id"] or r["event_id"] in seen:
            raise ValueError(f"{where}: missing or duplicate event_id")
        seen.add(r["event_id"])
        if r["kind"] not in KINDS:
            raise ValueError(f"{where}: unknown kind {r['kind']!r}; expected one of {sorted(KINDS)}")
        if not r["citation"].strip() or not r["quotes"].strip():
            raise ValueError(f"{where}: every row needs a citation and the quoted text")
        if r["date_precision"] not in PRECISIONS:
            raise ValueError(f"{where}: date_precision must be one of {PRECISIONS}")
        start, end = _date(r["period_start"]), _date(r["period_end"])
        if end is None:
            raise ValueError(f"{where}: period_end is required")
        if r["kind"] in PURCHASES and (start is None or start > end):
            raise ValueError(f"{where}: a purchase row needs period_start on or before period_end")
        program = r["program"].strip()
        if r["kind"] in ("remaining", "authorized") and not MONTH.fullmatch(program):
            raise ValueError(f"{where}: a {r['kind']} row names its program (approval month, YYYY-MM)")
        if r["kind"] == "authorized":
            if program != f"{end:%Y-%m}":
                raise ValueError(f"{where}: an authorized row's program is its approval month, {end:%Y-%m}")
            if r["date_precision"] == "month" and end.day != monthrange(end.year, end.month)[1]:
                raise ValueError(f"{where}: an authorization dated to a month is given as the month's last day")
        amount, rounding = int(r["amount"]), int(r["rounding"])
        if amount < 0 or rounding <= 0:
            raise ValueError(f"{where}: amount must be >= 0 and rounding > 0")
        out.append({"event_id": r["event_id"], "cik": int(r["cik"]), "accession": r["accession"], "kind": r["kind"],
                    "program": program or None, "period_start": start, "period_end": end,
                    "date_precision": r["date_precision"], "amount": amount, "rounding": rounding,
                    "citation": r["citation"], "author": r["author"], "approved_by": r["approved_by"]})  # fmt: skip
    return pd.DataFrame(out)
