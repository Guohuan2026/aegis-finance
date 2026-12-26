"""The share-repurchase authorization bridge (J6, K4; L5 as amended by Codex, D-042; N1-N7, D-043).

Repurchases are two drivers: `buybacks_program`, under Board authorizations, and `buybacks_offset`,
which offsets incentive-plan issuance and uses no authorization. From the cited table
(`aegis.buybacks`), using only rows whose filing was accepted by the close of the model's date D:
- **programs** in their effective sequence: those remaining at the opening balance-sheet date (the
  anchor, N1), then each authorization approved after it, counted from the forecast year it was approved
  in. A program is used only once the programs before it are used up, and never for purchases dated
  before its approval (N2);
- **known purchases**: for each forecast year with disclosures, the latest year-to-date program and
  offset purchases. Each is a floor for that category's cash outflow in that year (N3);
- **reconciliation**: every later remaining amount must equal the anchor less the known purchases,
  program by program in sequence, within the printed rounding, or the bridge is refused;
- the history's full-year program and offset purchases, which calibrate the mechanical drivers (N6).

`plan` then sets each year's purchases. Known program purchases use the programs approved by their
cutoff; only the incremental program purchases above them use what is left. Purchases above the known
ones are the year's implied rest (`program_implied`, `offset_implied`: for HSY in FY2026, the fourth
quarter). `buyback_new_authorization` adds a program at the start of each year, used after the cited
ones and never for purchases already disclosed. The mechanical set (and the sensitivity drafts built
from it) is capped and floored visibly: `program_cut` shows what the cap removed. Any other set is
refused if it assumes program purchases above the authorizations or purchases below the known ones.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from aegis.model.assumptions import AssumptionSet
from aegis.model.history import History

MILLION = 1_000_000.0
TOL = 1e-6  # $m
MECHANICAL = "mechanical"
PURCHASES = ("program_purchases", "offset_purchases")
PLAN_LINES = ("program_assumed", "offset_assumed", "program_known", "offset_known", "authorization_added",
              "budget_open", "program_implied", "offset_implied", "program", "offset", "program_cut",
              "budget_close")  # fmt: skip
REMAINING = "remaining "  # the plan's rows after PLAN_LINES: each program's balance at the year end
CHECK_COLUMNS = ["as_of", "program", "disclosed", "bridged", "difference", "tolerance", "status", "accession"]


@dataclass(frozen=True)
class Program:
    """One authorization in the effective sequence."""

    name: str  # the approval month, as cited (e.g. "2023-12")
    amount: float  # $m remaining at the base date, or authorized
    rounding: float  # $m, as printed
    approved: date | None  # the cited approval date; None for a program remaining at the base date
    year: int  # the forecast year it counts from (1 for a program remaining at the base date)
    accession: str


@dataclass(frozen=True)
class Known:
    """Purchases disclosed for part of forecast year t, year to date: floors for that year (N3)."""

    year: int
    program: float  # $m
    offset: float  # $m
    through: date
    rounding: float  # $m, the program row's printed rounding
    source: str


@dataclass(frozen=True)
class Authorization:
    cik: int
    base_date: date
    base_source: str
    programs: tuple[Program, ...]  # the effective sequence
    known: tuple[Known, ...]  # one per forecast year with disclosures
    program_history: dict[int, float]  # fiscal year -> program purchases ($m), full years only
    offset_history: dict[int, float]  # fiscal year -> offset purchases ($m), full years only
    history_tolerance: dict[int, float]  # fiscal year -> the two rows' printed rounding ($m)
    history_source: str
    reconciliation: pd.DataFrame  # CHECK_COLUMNS, one row per later remaining amount

    @property
    def base_remaining(self) -> dict[str, float]:
        return {p.name: p.amount for p in self.programs if p.approved is None}

    @property
    def budget_at_base(self) -> float:
        return sum(self.base_remaining.values())

    @property
    def added(self) -> tuple[tuple[int, str, float, str], ...]:
        """(forecast year t, program, $m, accession) for each authorization approved after the base date."""
        return tuple((p.year, p.name, p.amount, p.accession) for p in self.programs if p.approved is not None)

    def known_in(self, t: int) -> Known | None:
        return next((k for k in self.known if k.year == t), None)

    def fingerprint(self) -> str:
        text = repr((self.cik, self.base_date, self.base_source, self.programs, self.known,
                     sorted(self.program_history.items()), sorted(self.offset_history.items()),
                     sorted(self.history_tolerance.items()), self.history_source))  # fmt: skip
        return hashlib.sha256(text.encode()).hexdigest()


def _year_end(base_date: date, t: int) -> date:
    from aegis.model.engine import add_years  # late import: engine imports this module

    return add_years(base_date, t)


def _forecast_year(base_date: date, d: date) -> int:
    """The forecast year t (1 = the first) whose fiscal year contains `d`, for annual years ending on the
    base date's anniversary."""
    t = 1
    while d > _year_end(base_date, t):
        t += 1
    return t


def _history(rows: pd.DataFrame, history: History) -> tuple[dict, dict, dict, set]:
    """Full-year program and offset purchases for each historical fiscal year, with their rounding."""
    program, offset, tolerance, sources = {}, {}, {}, set()
    for y in history.years:
        if y - 1 not in history.period_end:
            continue
        start, end = history.period_end[y - 1] + timedelta(days=1), history.period_end[y]
        found = {}
        for kind in PURCHASES:
            hit = rows[(rows.kind == kind) & (rows.period_start == start) & (rows.period_end == end)]
            if len(hit) > 1:
                raise ValueError(f"two {kind} rows for FY{y}")
            if len(hit):
                found[kind] = (hit.amount.iloc[0] / MILLION, hit.rounding.iloc[0] / MILLION)
                sources.add(hit.accession.iloc[0])
        if "program_purchases" in found:
            program[y] = found["program_purchases"][0]
        if "offset_purchases" in found:
            offset[y] = found["offset_purchases"][0]
        if len(found) == len(PURCHASES):
            tolerance[y] = sum(r for _, r in found.values())
    return program, offset, tolerance, sources


def _known(rows: pd.DataFrame, base_date: date) -> tuple[tuple[Known, ...], dict[int, list]]:
    """The latest year-to-date purchases of each forecast year with disclosures, and every year-to-date
    program row by year (for the approval check)."""
    by_year: dict[int, list] = {}
    for r in rows[rows.kind.isin(PURCHASES) & (rows.period_end > base_date)].itertuples():
        t = _forecast_year(base_date, r.period_end)
        if r.period_start == _year_end(base_date, t - 1) + timedelta(days=1):  # year to date, not a quarter alone
            by_year.setdefault(t, []).append(r)
    known = []
    for t in sorted(by_year):
        latest = {}
        for kind in PURCHASES:
            mine = [r for r in by_year[t] if r.kind == kind]
            if mine:
                latest[kind] = max(mine, key=lambda r: r.period_end)
        ends = sorted({r.period_end for r in latest.values()})
        if len(ends) > 1:
            raise ValueError(f"known program and offset purchases end on different dates: {ends[0]} and {ends[1]}")
        p, o = latest.get("program_purchases"), latest.get("offset_purchases")
        known.append(Known(t, p.amount / MILLION if p else 0.0, o.amount / MILLION if o else 0.0, ends[0],
                           p.rounding / MILLION if p else 0.0,
                           ", ".join(sorted({r.accession for r in latest.values()}))))  # fmt: skip
    programs_by_year = {t: [r for r in rs if r.kind == "program_purchases"] for t, rs in by_year.items()}
    return tuple(known), programs_by_year


def _eligible(programs, through: date) -> list[Program]:
    """The programs that may cover purchases made by `through`: approved by then (N2)."""
    return [p for p in programs if p.approved is None or p.approved <= through]


def load(frame: pd.DataFrame, history: History, usable: set[str]) -> Authorization:
    """The bridge at the history's opening balance sheet from `aegis.buybacks.read_authorizations` rows,
    keeping only rows whose accession is in `usable` (accepted by the close of D)."""
    rows = frame[(frame.cik == history.cik) & frame.accession.isin(usable)]
    base_date = history.period_end[history.base_year]
    first_day = base_date + timedelta(days=1)
    base = rows[(rows.kind == "remaining") & (rows.period_end == base_date)]
    if base.empty:
        raise ValueError(f"no cited remaining repurchase authorization at {base_date} (the FY{history.base_year} "
                         "balance sheet) in a filing available at the model's date")  # fmt: skip
    if base.program.duplicated().any():
        raise ValueError(f"two remaining amounts for one program at {base_date}")
    programs = [Program(r.program, r.amount / MILLION, r.rounding / MILLION, None, 1, r.accession)
                for r in base.sort_values("program").itertuples()]  # fmt: skip
    added_rows = rows[(rows.kind == "authorized") & (rows.period_end > base_date)]
    for r in added_rows.sort_values(["period_end", "program"]).itertuples():
        if r.program in {p.name for p in programs}:
            raise ValueError(f"authorization {r.program} is cited twice (remaining at {base_date} or added after it)")
        programs.append(Program(r.program, r.amount / MILLION, r.rounding / MILLION, r.period_end,
                                _forecast_year(base_date, r.period_end), r.accession))  # fmt: skip

    program_history, offset_history, tolerance, history_sources = _history(rows, history)
    known, program_rows = _known(rows, base_date)
    for r in sorted(program_rows.get(1, []), key=lambda r: r.period_end):
        eligible = _eligible(programs, r.period_end)
        cover = sum(p.amount for p in eligible)
        if r.amount / MILLION > cover + r.rounding / MILLION + sum(p.rounding for p in eligible) + TOL:
            raise ValueError(f"program purchases of {r.amount / MILLION:,.1f} $m through {r.period_end} exceed the "
                             f"{cover:,.1f} $m of programs approved by then: a later authorization cannot cover "
                             "earlier purchases (N2)")  # fmt: skip

    checks = []
    for r in rows[(rows.kind == "remaining") & (rows.period_end > base_date)].sort_values("period_end").itertuples():
        bought = rows[(rows.kind == "program_purchases") & (rows.period_start == first_day)
                      & (rows.period_end == r.period_end)]  # fmt: skip
        if bought.empty:
            raise ValueError(f"remaining amount at {r.period_end} has no program purchases to the same date")
        balances = {p.name: p.amount for p in _eligible(programs, r.period_end)}
        if r.program not in balances:
            raise ValueError(f"remaining amount at {r.period_end} names program {r.program}, not known at that date")
        left = bought.amount.iloc[0] / MILLION
        for program in balances:  # the effective sequence: the earliest approval is used first
            use = min(left, balances[program])
            balances[program] -= use
            left -= use
        own = next(p.rounding for p in programs if p.name == r.program)
        tol = r.rounding / MILLION + own + bought.rounding.iloc[0] / MILLION
        diff = r.amount / MILLION - balances[r.program]
        checks.append([r.period_end, r.program, r.amount / MILLION, balances[r.program], diff, tol,
                       "pass" if abs(diff) <= tol + TOL else "fail", r.accession])  # fmt: skip
    reconciliation = pd.DataFrame(checks, columns=CHECK_COLUMNS)
    if (reconciliation.status == "fail").any():
        raise ValueError("the cited remaining authorization does not reconcile with the known purchases:\n"
                         + reconciliation[reconciliation.status == "fail"].to_string(index=False))  # fmt: skip
    return Authorization(
        cik=history.cik, base_date=base_date, base_source=", ".join(sorted(set(base.accession))),
        programs=tuple(programs), known=known, program_history=program_history, offset_history=offset_history,
        history_tolerance=tolerance, history_source=", ".join(sorted(history_sources)), reconciliation=reconciliation,
    )  # fmt: skip


def is_mechanical(aset: AssumptionSet) -> bool:
    """The mechanical set and the sensitivity drafts built from it ("mechanical, <driver> <step> sustained")."""
    return aset.scenario == MECHANICAL or aset.scenario.startswith(MECHANICAL + ",")


def _use(balance: dict[str, float], names: list[str], amount: float) -> None:
    """Take `amount` from the programs in `names`, in that order (the effective sequence)."""
    for name in names:
        take = min(amount, balance[name])
        balance[name] -= take
        amount -= take


def plan(auth: Authorization, aset: AssumptionSet) -> pd.DataFrame:
    """Each forecast year's program and offset purchases under the bridge: rows PLAN_LINES, then each
    program's balance at the year end (REMAINING + name; NaN before it counts), columns t."""
    capped = is_mechanical(aset)
    names = [p.name for p in auth.programs]
    rounding = {p.name: p.rounding for p in auth.programs}
    balance: dict[str, float] = {}  # the programs counted so far
    out = {}
    for t in range(1, aset.horizon_years + 1):
        fy = auth.base_date.year + t
        want_p, want_o = aset.value("buybacks_program", t), aset.value("buybacks_offset", t)
        known = auth.known_in(t)
        known_p, known_o = (known.program, known.offset) if known else (0.0, 0.0)
        opened = [p for p in auth.programs if p.year == t]
        balance |= {p.name: p.amount for p in opened}
        new = aset.value("buyback_new_authorization", t)
        if new > TOL:  # an assumed program: the newest, so used last, and never for disclosed purchases
            names.append(f"assumed FY{fy}")
            balance[names[-1]] = new
        # O10 (Guohuan, D-056): one cutoff: an assumed authorization of $1 or less adds neither a program nor a row.
        added = sum(p.amount for p in opened if p.approved is not None) + (new if new > TOL else 0.0)
        opening = sum(balance.values())
        if not capped and (want_p < known_p - TOL or want_o < known_o - TOL):
            raise ValueError(f"FY{fy}: the set assumes program {want_p:,.1f} and offset {want_o:,.1f} $m, below the "
                             f"purchases already disclosed through {known.through} (program {known_p:,.1f}, offset "
                             f"{known_o:,.1f}; {known.source}; L5)")  # fmt: skip
        if known is not None and known_p > TOL:
            eligible = [p.name for p in _eligible(auth.programs, known.through) if p.name in balance]
            cover = sum(balance[n] for n in eligible)
            if known_p > cover + known.rounding + sum(rounding[n] for n in eligible) + TOL:
                raise ValueError(f"FY{fy}: known program purchases of {known_p:,.1f} $m through {known.through} "
                                 f"exceed the {cover:,.1f} $m left in the programs approved by then: a later "
                                 "authorization cannot cover earlier purchases (N2)")  # fmt: skip
            _use(balance, eligible, known_p)
        left = sum(balance.values())
        incremental = max(want_p, known_p) - known_p
        if not capped and incremental > left + TOL:
            raise ValueError(f"FY{fy}: the set assumes program purchases of {want_p:,.1f} $m, above the "
                             f"{known_p + left:,.1f} $m the authorizations allow (L5); assume a new authorization "
                             "(buyback_new_authorization) or lower the purchases")  # fmt: skip
        allowed = min(incremental, left)
        _use(balance, [n for n in names if n in balance], allowed)
        offset = max(want_o, known_o)
        out[t] = {"program_assumed": want_p, "offset_assumed": want_o, "program_known": known_p,
                  "offset_known": known_o, "authorization_added": added, "budget_open": opening,
                  "program_implied": allowed, "offset_implied": offset - known_o, "program": known_p + allowed,
                  "offset": offset, "program_cut": incremental - allowed,
                  "budget_close": sum(balance.values())}  # fmt: skip
        out[t] |= {REMAINING + n: balance.get(n, math.nan) for n in names}  # fmt: skip
    return pd.DataFrame(out).reindex(list(PLAN_LINES) + [REMAINING + n for n in names])
