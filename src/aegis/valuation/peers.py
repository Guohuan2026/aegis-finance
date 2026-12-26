"""The comps peer list (M3 increment 8, slice 8a; D-102, D-103).

`data/curated/peers.csv` holds the peers Claude proposed and their status. A peer is `pending` until Guohuan approves
it (`approved`, with who and when) or turns it down (`rejected`). Nothing is downloaded for a peer that is not
approved: `aegis ingest` calls `require_approved` before any live request, so a plan naming a pending or rejected
peer is refused (a dry run is allowed, since it makes no request).

The CIKs were written by Claude from memory; slice 8b confirms each against the company name in the EDGAR
submissions file it downloads, and a mismatch drops the peer.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from aegis.ingest.plan import TICKER, IngestPlan

PEERS = Path("data/curated/peers.csv")
PLAN = Path("configs/ingest_peers.toml")
FIELDS = ("cik", "ticker", "name", "fiscal_year_end", "status", "proposed_by", "proposed_on", "approved_by",
          "approved_on", "reason")  # fmt: skip
PENDING, APPROVED, REJECTED = "pending", "approved", "rejected"
SUBJECT = 47111  # Hershey is the company valued, never its own peer
MIN_PEERS, MAX_PEERS = 6, 10  # CC7


@dataclass(frozen=True)
class Peer:
    cik: int
    ticker: str
    name: str
    fiscal_year_end: str
    status: str
    proposed_by: str
    proposed_on: date
    approved_by: str
    approved_on: date | None
    reason: str


def _peer(r: dict, where: str) -> Peer:
    for f in ("cik", "ticker", "name", "fiscal_year_end", "status", "proposed_by", "proposed_on", "reason"):
        if not (r[f] or "").strip():
            raise ValueError(f"{where}: {f} is required")
    cik, ticker, status = int(r["cik"]), r["ticker"], r["status"]
    if cik <= 0 or cik == SUBJECT:
        raise ValueError(f"{where}: CIK {cik} cannot be a peer")
    if not TICKER.fullmatch(ticker):
        raise ValueError(f"{where}: ticker {ticker!r} must be upper-case letters, '.' or '-'")
    if status not in (PENDING, APPROVED, REJECTED):
        raise ValueError(f"{where}: status must be {PENDING}, {APPROVED} or {REJECTED}, not {status!r}")
    decided = bool((r["approved_by"] or "").strip()), bool((r["approved_on"] or "").strip())
    if status == PENDING and any(decided):
        raise ValueError(f"{where}: a pending peer has no decision yet (approved_by and approved_on stay empty)")
    if status != PENDING and not all(decided):
        article = "an" if status == APPROVED else "a"
        raise ValueError(f"{where}: {article} {status} peer needs approved_by and approved_on (who decided, and when)")
    proposed = date.fromisoformat(r["proposed_on"])
    decided_on = date.fromisoformat(r["approved_on"]) if decided[1] else None
    if decided_on and decided_on < proposed:
        raise ValueError(f"{where}: decided on {decided_on}, before it was proposed on {proposed}")
    return Peer(cik, ticker, r["name"], r["fiscal_year_end"], status, r["proposed_by"], proposed,
                r["approved_by"], decided_on, r["reason"])  # fmt: skip


def read_peers(path: str | Path = PEERS) -> tuple[Peer, ...]:
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(FIELDS)}")
        rows = []
        for n, r in enumerate(reader, start=2):
            if None in r or None in r.values():
                raise ValueError(f"{path} line {n}: the row has the wrong number of fields")
            try:
                rows.append(_peer(r, f"{path} line {n}"))
            except ValueError as exc:
                raise ValueError(str(exc) if str(exc).startswith(str(path)) else f"{path} line {n}: {exc}") from exc
    for name, values in (("CIK", [p.cik for p in rows]), ("ticker", [p.ticker for p in rows])):
        if len(set(values)) != len(values):
            raise ValueError(f"{path}: a {name} appears twice")
    live = [p for p in rows if p.status != REJECTED]
    if not MIN_PEERS <= len(live) <= MAX_PEERS:
        raise ValueError(f"{path}: {len(live)} peers not rejected; comps need {MIN_PEERS} to {MAX_PEERS} (CC7)")
    return tuple(rows)


def require_plan_matches(peers: tuple[Peer, ...], plan: IngestPlan) -> None:
    """The peer plan downloads exactly the peers not rejected, companyfacts and submissions for each."""
    want = {(p.cik, p.ticker) for p in peers if p.status != REJECTED}
    have = {(c.cik, c.ticker) for c in plan.companies}
    if want != have:
        raise ValueError(f"the peer plan and the peer list differ: plan only {sorted(have - want)}, "
                         f"list only {sorted(want - have)}")  # fmt: skip
    if not all(c.companyfacts and c.submissions for c in plan.companies):
        raise ValueError("every peer needs companyfacts and submissions")


def require_approved(plan: IngestPlan, path: str | Path = PEERS) -> None:
    """Before a live SEC download: every company other than Hershey must be a peer Guohuan approved in the peer
    list; a missing or invalid list refuses them all. Hershey's own plan needs no list."""
    others = [c for c in plan.companies if c.cik != SUBJECT]
    if not others:
        return
    try:
        status = {p.cik: p.status for p in read_peers(path)}
    except (OSError, ValueError) as exc:
        raise ValueError(f"no usable peer list, so no company other than Hershey is downloaded: {exc}") from exc
    blocked = [f"{c.ticker} ({status.get(c.cik, 'not a listed peer')})" for c in others
               if status.get(c.cik) != APPROVED]  # fmt: skip
    if blocked:
        raise ValueError(f"not approved by Guohuan, so not downloaded: {', '.join(blocked)} ({path}, D-103)")
