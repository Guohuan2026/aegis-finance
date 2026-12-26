"""The simulated book joined to the logged watchlist (M4 slice 6b; Codex YYY4; D-165). SIMULATED exposures.

The watchlist is read from one pinned run log entry: its id, result hash, as-of date and command must all be the
approved ones, and the result must still match its hash. The entry holds seven signal rows per issuer; they are
collapsed to one watch state per non-reference issuer (refused when the rows disagree or a signal is missing or
repeated) before a many-to-one join, so no exposure is counted seven times. Totals by watch state are reconciled with
the detail. Hershey, the reference, is never in the book. Every row is flagged simulated with the G4 note (D-164).
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from aegis import runlog
from aegis.monitor import engine
from aegis.monitor.rules import SIGNALS
from aegis.portfolio import exposures as x


@dataclass(frozen=True)
class Pin:
    entry_id: str
    result_sha256: str
    as_of: str
    command: str


# The watchlist logged with the map revision from clean dde9bfc (slice 5d-iv; D-163).
APPROVED_WATCHLIST = Pin("3f534829f9ef7e96f6b91d26942c5aa42e8828dca2730d93f03064ad6cea4cc7",
                         "2a651da9f22dec8cb57b98b1e57f8ceff2cfc8ec1af934e2562339fe01631866", "2026-11-28",
                         "monitor watchlist")  # fmt: skip
# Design v2's one recount from clean 6540296 (D-230): 46 admitted issuers, 23 of them counted.
RECOUNT_V2 = Pin("8c6233959439245cfd583406b4dbfbd96a26de5240a4cbf44397aa89bc852dac",
                 "67c6bcd87e023880be146ebb34e8a63b16bca3ea71dc03bfe0a7197ae9c939c5", "2026-11-28",
                 "monitor watchlist")  # fmt: skip
WATCHES = tuple(sorted(engine.WATCH_ORDER, key=engine.WATCH_ORDER.get))  # on, indeterminate, off, not assessed
SAME = ("name", "position", "tier", "counted", "watch", "watch_why")  # one value per issuer across its signal rows
DETAIL_FIELDS = [*x.CSV_FIELDS, "name", "position", "tier", "watch", "watch_why"]
TOTAL_FIELDS = ["simulated", "basis", "g4_note", "config_sha256", "watch", "issuers", "facilities", "commitment",
                "funded", "undrawn", "currency"]  # fmt: skip
SUMMED = ("issuers", "facilities", "commitment", "funded", "undrawn")
COUNTS = ("counted", "admitted, not counted")


@dataclass(frozen=True)
class Issuer:
    cik: int
    name: str
    position: str
    tier: str
    counted: str
    watch: str
    watch_why: str


def pinned_watchlist(log: Path, pin: Pin | None = None) -> dict:
    """The approved watchlist entry, read back against its hash; refused when any pinned property differs."""
    pin = pin or APPROVED_WATCHLIST
    e = runlog.evidence_of(pin.entry_id, log)
    got = Pin(e["entry_id"], e["result_sha256"], str(e["as_of"]), e["command"])
    if got != pin:
        raise ValueError(f"run log entry {pin.entry_id[:12]} is not the approved watchlist ({got} != {pin})")
    return e


def watch_states(result: dict) -> dict[int, Issuer]:
    """One watch state per non-reference issuer from its seven signal rows (YYY4)."""
    by: dict[int, list[dict]] = {}
    for r in result["rows"]:
        if r["reference"] == "yes":
            continue
        by.setdefault(int(r["cik"]), []).append(r)
    if not by:
        raise ValueError("the watchlist has no admitted issuer")
    out = {}
    for cik, rows in by.items():
        signals = sorted(r["signal"] for r in rows)
        if signals != sorted(SIGNALS):
            raise ValueError(f"issuer {cik}: signal rows {', '.join(signals)} are not exactly {', '.join(SIGNALS)}")
        for f in SAME:
            if len({r[f] for r in rows}) != 1:
                raise ValueError(f"issuer {cik}: its signal rows disagree on {f}")
        first = rows[0]
        if first["watch"] not in WATCHES:
            raise ValueError(f"issuer {cik}: unknown watch state {first['watch']!r}")
        out[cik] = Issuer(cik, *(first[f] for f in SAME))
    return out


def join(config: x.Config, states: dict[int, Issuer], book: list[x.Exposure], note: str = x.G4_NOTE) -> list[dict]:
    """Each exposure with its issuer's watch state: many to one; refuses an exposure without a state and an issuer
    without an exposure."""
    missing = sorted({e.cik for e in book} - set(states))
    empty = sorted(set(states) - {e.cik for e in book})
    if missing or empty:
        raise ValueError(f"join: exposures without a watch state {missing}; issuers without exposure {empty}")
    rows = []
    for row, e in zip(x.csv_rows(config, book, note), book, strict=True):
        s = states[e.cik]
        rows.append(row | {"name": s.name, "position": s.position, "tier": s.tier, "watch": s.watch,
                           "watch_why": s.watch_why})  # fmt: skip
    return rows


def totals(config: x.Config, states: dict[int, Issuer], book: list[x.Exposure], note: str = x.G4_NOTE,
           counted: set[int] | None = None) -> list[dict]:  # fmt: skip
    """Issuers, facilities, commitment, funded and undrawn by watch state, then all; reconciled with the detail. With
    the CIKs the monitor's recount `counted`, by count instead: counted, admitted but not counted, all (D-237)."""
    labels = {"simulated": "true", "basis": config.basis, "g4_note": note, "config_sha256": config.sha256}
    if counted is None:
        field, parts = "watch", {w: {c for c, s in states.items() if s.watch == w} for w in WATCHES}
    elif not counted <= set(states):
        raise ValueError(f"counted issuers not in the watchlist: {sorted(counted - set(states))}")
    else:
        field, parts = "count", dict(zip(COUNTS, (counted, set(states) - counted), strict=True))
    out = []
    for name, ciks in (parts | {"all": set(states)}).items():
        part = [e for e in book if e.cik in ciks]
        out.append(labels | {field: name, "issuers": len(ciks), "facilities": len(part),
                             "commitment": sum((e.commitment for e in part), Decimal(0)),
                             "funded": sum((e.funded for e in part), Decimal(0)),
                             "undrawn": sum((e.undrawn for e in part), Decimal(0)),
                             "currency": config.currency})  # fmt: skip
    *each, everything = out
    for k in SUMMED:
        if sum(r[k] for r in each) != everything[k]:
            raise ValueError(f"totals do not reconcile on {k}")
    detail = {"issuers": len(states), "facilities": len(book), "commitment": sum(e.commitment for e in book),
              "funded": sum(e.funded for e in book), "undrawn": sum(e.undrawn for e in book)}  # fmt: skip
    if any(everything[k] != v for k, v in detail.items()):
        raise ValueError("the totals do not reconcile with the detail")
    if everything["funded"] + everything["undrawn"] != everything["commitment"]:
        raise ValueError("funded + undrawn differs from commitment")
    return [r | {k: f"{r[k]:f}" for k in ("commitment", "funded", "undrawn")} for r in out]


def csv_text(fields: list[str], rows: list[dict]) -> str:
    """The CSV as written: the header is the first line (Power BI; YYY3)."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()
