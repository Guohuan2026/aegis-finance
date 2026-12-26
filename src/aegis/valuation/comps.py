"""The comps cross-check: peer quartiles and the value per share they imply (M3 increment 8, slice 8e-i; D-102 UU4,
D-110).

For each multiple, the quartiles (first, median, third; the inclusive method) of the peers' meaningful values
(`multiples`, D-109; "n/m" left out). A multiple with fewer meaningful peers than the minimum has no quartiles. The
value per share each quartile implies for the subject:

    EV multiples: (multiple x the subject's LTM revenue or EBITDA - debt - noncontrolling interests + cash) / shares
    P / E:        multiple x the subject's LTM diluted EPS

A subject denominator that is zero or negative, or a missing one (Hershey's EPS, reported only per class), implies
nothing. The range is a cross-check shown beside the DCF, never blended into it.
"""

from __future__ import annotations

import csv
import statistics
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from aegis.valuation import bridge, comps_inputs
from aegis.valuation.multiples import MULTIPLES, Multiples
from aegis.valuation.peers import MIN_PEERS, SUBJECT

QUARTILE_MIN = 4  # Codex WW1 B (D-114): quartiles from four meaningful peers, labelled indicative below six
SUBJECT_EPS = Path("data/curated/subject_eps.csv")
EPS_FIELDS = ("cik", "used_accession", "part", "source_accession", "period_start", "period_end", "share_class",
              "diluted_eps", "citation", "author", "approved_by")  # fmt: skip
BASIS = {"ev_revenue": "revenue", "ev_ebitda": "ebitda", "pe": "diluted_eps"}


@dataclass(frozen=True)
class Subject:
    """The company valued, over the same last twelve months and at its own balance sheet date ($; EPS $ a share)."""

    revenue: Decimal
    ebitda: Decimal
    diluted_eps: Decimal | None
    debt: Decimal
    nci: Decimal
    cash: Decimal
    shares: Decimal


@dataclass(frozen=True)
class Range:
    multiple: str
    usable: int  # peers with a meaningful value
    quartiles: tuple[Decimal, Decimal, Decimal] | None  # first, median, third; None: too few peers
    per_share: tuple[Decimal, Decimal, Decimal] | None  # the value per share each quartile implies; None: nothing

    @property
    def indicative(self) -> bool:
        """Quartiles from fewer than six meaningful peers (CC7's minimum) are shown as indicative only (WW1 B)."""
        return self.quartiles is not None and self.usable < MIN_PEERS


def quartiles(values: list[Decimal | None], minimum: int = QUARTILE_MIN) -> tuple[Decimal, Decimal, Decimal] | None:
    """First quartile, median and third quartile of the meaningful values; None with fewer than the minimum."""
    usable = sorted(v for v in values if v is not None)
    if len(usable) < minimum:
        return None
    q1, q2, q3 = statistics.quantiles(usable, n=4, method="inclusive")
    return Decimal(q1), Decimal(q2), Decimal(q3)


def implied(name: str, multiple: Decimal, s: Subject) -> Decimal | None:
    """The value per share one multiple implies for the subject; None when its basis is missing or not positive."""
    basis = getattr(s, BASIS[name])
    if basis is None or basis <= 0:
        return None
    if name == "pe":
        return multiple * basis
    if s.shares <= 0:
        raise ValueError("the subject's shares must be positive")
    return (multiple * basis - s.debt - s.nci + s.cash) / s.shares


def ranges(peers: list[Multiples], s: Subject, minimum: int = QUARTILE_MIN) -> tuple[Range, ...]:
    out = []
    for name in MULTIPLES:
        values = [m.values[name] for m in peers]
        q = quartiles(values, minimum)
        per = None
        if q is not None:
            got = tuple(implied(name, v, s) for v in q)
            per = None if any(g is None for g in got) else got
        out.append(Range(name, sum(v is not None for v in values), q, per))
    return tuple(out)


ABSENT = ("reported:diluted_eps", "reported:shares")  # Hershey reports EPS per class and no cover count (D-111)


def subject_eps(used: comps_inputs.Filing, eligible: set[str], path: str | Path = SUBJECT_EPS) -> Decimal:
    """Hershey's LTM diluted EPS for its listed Common stock from cited rows (Codex WW3 amend B, D-114): the fiscal
    year + the year to date - the comparative year to date, each read from a filing available at the cutoff; the
    classes are never combined."""
    path = Path(path)
    parts: dict[str, dict[str, str]] = {}
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != EPS_FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(EPS_FIELDS)}")
        for r in reader:
            if None in r or None in r.values() or any(not (r[f] or "").strip() for f in EPS_FIELDS):
                raise ValueError(f"{path}: every field is required")
            if r["share_class"] != "common":
                raise ValueError(f"{path}: only the listed Common stock is used, not {r['share_class']!r}")
            if int(r["cik"]) != SUBJECT or r["used_accession"] != used.accession:
                continue
            if r["part"] in parts or r["part"] not in ("fy", "ytd", "prior_ytd"):
                raise ValueError(f"{path}: part {r['part']!r} is unknown or given twice")
            if r["source_accession"] not in eligible:
                raise ValueError(f"{path}: {r['source_accession']} was not available at the cutoff")
            parts[r["part"]] = r
    if set(parts) != {"fy", "ytd", "prior_ytd"}:
        raise ValueError(f"{path}: Hershey needs fy, ytd and prior_ytd rows for {used.accession}")
    day = {k: (date.fromisoformat(r["period_start"]), date.fromisoformat(r["period_end"])) for k, r in parts.items()}
    if day["ytd"][1] != used.period_end or abs((day["ytd"][0] - day["fy"][1]).days - 1) > 7:
        raise ValueError(f"{path}: the year to date must start after the fiscal year and end at {used.period_end}")
    if abs((day["prior_ytd"][0] - day["fy"][0]).days) > 7:
        raise ValueError(f"{path}: the comparative year to date must start with the fiscal year")
    v = {k: Decimal(r["diluted_eps"]) for k, r in parts.items()}
    return v["fy"] + v["ytd"] - v["prior_ytd"]


def subject(con, sources: dict, cutoff: date, shares_path=bridge.SHARES, eps_path=SUBJECT_EPS):
    """Hershey's inputs at the cutoff, through the same map and QA as the peers, except that its EPS is absent
    (reported per class only) and its basic shares come from the cited balance sheet counts (D-096, D-111)."""
    if SUBJECT not in sources:
        raise ValueError(f"the map has no rows for Hershey (CIK {SUBJECT})")
    filings, facts = comps_inputs.load(con, SUBJECT, cutoff)
    r = comps_inputs.inputs(SUBJECT, filings, facts, sources[SUBJECT])
    failed = [c.name for c in r.checks if not c.passed and c.name not in ABSENT]
    if failed:
        raise ValueError(f"Hershey fails the comps QA at {cutoff}: {', '.join(failed)}")
    s = bridge.read_shares(SUBJECT, r.filing.period_end, r.filing.accession, shares_path)
    v = r.values
    eps = v.get("diluted_eps")
    if eps is None:
        eps = subject_eps(r.filing, {f.accession for f in filings}, eps_path)
    return Subject(v["revenue"], v["operating_income"] + v["d_and_a"], eps, v["debt"], v["nci"],
                   v["cash"], Decimal(s.common_outstanding + s.class_b)), r.filing  # fmt: skip
