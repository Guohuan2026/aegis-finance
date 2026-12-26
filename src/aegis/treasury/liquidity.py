"""The quarterly pilot liquidity schedule (M3 increment 3, slice 3b-i; Codex LL4-LL6, Claude's NN1-NN6, D-077).

From the verified Q3 position (the latest debt snapshot available at the cutoff, every tie-out passing), the verified
base run's annual cash flows are split into quarters and funding is recomputed through dated checkpoints:

- **Quarters (NN2).** Hershey's fiscal quarters approximated by calendar quarter ends (the fiscal year ends Dec 31).
  The stub runs from the day after the snapshot to the fiscal year end.
- **Flows.** Five allocated lines (D-075, D-076): CFO before interest, capex, dividends, program and offset
  repurchases. The stub (NN5, LL4) is each line's annual amount for the year less its nine-month actual from the
  snapshot's 10-Q, so the year reconciles exactly; a stub of the wrong sign or a share of the year outside the
  historical Q4 range is flagged. Later years are the annual amount times the approved shares. Program repurchases
  fall in Q1, including a year in which the run assumes a new authorization of unstated date (flagged; L81).
- **Interest (NN4, LL5).** By day on opening balances with scheduled movements time-weighted: each note at its coupon
  to maturity, a refinanced note at the run's refinance coupon from its issue date, CP and bank borrowings at their
  rates, revolver draws at the valve rate on the quarter's opening balance, cash at the cash rate. It is a flow of its
  quarter, deducted once from CFO before interest.
- **Intra-quarter timing (NN3).** Every flow accrues evenly by day within its quarter: at a checkpoint only the flows
  to that date count, so a later inflow never covers an earlier obligation.
- **Checkpoints (LL5, NN4).** Each note maturity (refinanced the same day by the run's refinance share), the bank
  borrowings' repayment at the first fiscal year end (rollover share 0), the commercial paper's repayment and the
  revolver's expiry on its date, and each quarter end. At every checkpoint, cash below the minimum draws the revolver,
  up to the commitment less CP (zero from the expiry); at quarter ends, cash above the minimum repays draws.
- **Outputs (LL6, NN6).** The first funding gap (cash below zero after drawing all available capacity), the peak
  revolver draw over the checkpoints, each dated principal payment with its refinanced part and the residual
  refinancing need (the part not refinanced, less cash above the minimum and undrawn capacity, floored at zero), and
  the minimum-cash shortfall apart. A gap is a finding, not a failed check.

Slice 3b-ii (D-078) compares each fiscal year end with the annual run. The allocated flows are equal by construction,
so the difference in net position (cash less all principal) is explained by two items: the opening position against
the run's path to the snapshot, and interest (run less quarterly, cumulative). The residual is a check. The debt mix
(notes, CP, bank borrowings) and the valve (revolver, cash) are shown beside it, not forced to match.
"""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import duckdb
import pandas as pd

from aegis import debt
from aegis.credit import maturities, metrics
from aegis.standardize import statements as st
from aegis.treasury import seasonality

MILLION = Decimal(1_000_000)
LINES = seasonality.ALLOCATED
ACTUAL_LINES = {"cfo_before_interest": (("cfo", 1), ("interest_paid", 1)), "capex": (("capex", 1),),
                "dividends": (("dividends", 1),), "repurchases": (("buybacks", 1),),
                "interest_paid": (("interest_paid", 1),)}  # fmt: skip
RECONCILE_TOL = 1e-6  # $m: the quarters and the stub reconcile to the annual plan exactly, up to float rounding
DAYS = 365.0
LABEL = "modelled, quarterly allocation of run {run}"
QUARTER_DATES = "calendar quarter ends approximate the fiscal quarters (fiscal year ends Dec 31)"


@dataclass(frozen=True)
class Quarter:
    fiscal_year: int
    label: str  # "Q4 FY2026 (stub)" (or "rest of FY2026 (stub)" when it spans more than one quarter), "Q1 FY2027"
    start: date  # first day
    end: date  # last day
    flows: dict[str, float]  # allocated line -> $m, signed (outflows negative)
    interest: float  # $m, positive = paid
    cash_end: float
    draws_end: float
    cp_end: float
    bank_end: float
    notes_end: float
    interest_by: dict[str, float]  # notes, short_term (CP, bank, revolver), cash_income; notes + short_term - income


@dataclass(frozen=True)
class Checkpoint:
    when: date
    event: str
    cash_before: float  # after the event's payments, before the revolver
    draw: float  # + drawn, - repaid
    draws: float
    capacity_left: float
    cash_after: float
    gap: float  # cash below zero after the revolver, else 0
    shortfall: float  # cash below the minimum after the revolver, else 0


@dataclass(frozen=True)
class Payment:
    when: date
    instrument: str
    gross: float
    refinanced: float
    residual_need: float


@dataclass(frozen=True)
class Flag:
    line: str
    detail: str


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str


@dataclass(frozen=True)
class Schedule:
    run_id: str
    as_of: date  # the snapshot date
    cutoff: date
    accession: str
    min_cash: float
    quarters: tuple[Quarter, ...]
    checkpoints: tuple[Checkpoint, ...]
    payments: tuple[Payment, ...]
    flags: tuple[Flag, ...]
    checks: tuple[Check, ...]
    opening: dict[str, float]  # the snapshot position, $m: cash, revolver, cp, bank, notes
    actual: dict[str, float]  # year-to-date actuals at the snapshot, $m (ACTUAL_LINES)
    run: metrics.RunBundle

    @property
    def label(self) -> str:
        return LABEL.format(run=self.run_id) + self.run.scenario_note

    @property
    def first_gap(self) -> Checkpoint | None:
        return next((c for c in self.checkpoints if c.gap > 0), None)

    @property
    def peak_draw(self) -> Checkpoint:
        return max(self.checkpoints, key=lambda c: (c.draws, -c.when.toordinal()))

    @property
    def passed(self) -> bool:
        return all(c.status == "pass" for c in self.checks)


def read_assumptions(b: metrics.RunBundle) -> dict[str, list[float]]:
    """The run's assumption values by key and period index, refused unless the file matches the run record's hash."""
    record = json.loads((b.folder / "model.run.json").read_text())
    side = (record.get("sidecars") or {}).get("assumptions") or {}
    path = b.folder / side.get("file", "model.assumptions.csv")
    if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != side.get("sha256"):
        raise ValueError(f"run {b.run_id}: the assumptions file does not match the run record's hash")
    out: dict[str, dict[int, float]] = {}
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            out.setdefault(r["key"], {})[int(r["period_index"])] = float(r["value"])
    return {k: [v[i] for i in sorted(v)] for k, v in out.items()}


def quarter_bounds(fiscal_year: int) -> list[tuple[date, date]]:
    """(first day, last day) of each calendar-quarter approximation of a fiscal year ending Dec 31 (NN2)."""
    ends = [date(fiscal_year, 3, 31), date(fiscal_year, 6, 30), date(fiscal_year, 9, 30), date(fiscal_year, 12, 31)]
    starts = [date(fiscal_year, 1, 1)] + [e + timedelta(days=1) for e in ends[:3]]
    return list(zip(starts, ends, strict=True))


def nine_month_actuals(con, accession: str, start: date, end: date) -> dict[str, float]:
    """The year to date at the snapshot from its own 10-Q, per actual line, $m in the concept map's signs."""
    cmap = st.load_concept_map()
    out = {}
    for name, terms in ACTUAL_LINES.items():
        total = 0.0
        for line, sign in terms:
            for concept, csign in cmap[line]:
                v = con.execute(
                    """SELECT value FROM fact WHERE accession = ? AND taxonomy = 'us-gaap' AND concept = ?
                       AND period_start = ? AND period_end = ? AND unit = 'USD'""",
                    [accession, concept, start, end],
                ).fetchone()
                if v is not None:
                    total += sign * float(v[0] * csign / MILLION)
                    break
            else:
                raise ValueError(f"{line} is not reported in {accession} for {start} to {end}")
        out[name] = total
    return out


def accrual(d0: date, d1: date, principal: float, coupon: float, start: date, end: date) -> float:
    """Interest on `principal` at `coupon` for the days from d0 to d1 (inclusive) inside the quarter start-end."""
    lo, hi = max(d0, start), min(d1, end)
    return 0.0 if hi < lo else principal * coupon * ((hi - lo).days + 1) / DAYS


def annual_plan(b: metrics.RunBundle, a: dict[str, list[float]], year: int) -> dict[str, float]:
    """The run's annual amount of each line, $m signed; repurchases split with the run's offset assumption."""
    f = lambda group, line: b.forecast[(group, line, year)]  # noqa: E731
    index = year - b.years()[0]
    offset = a["buybacks_offset"][index]
    total = f("CF", "buybacks")
    return {"cfo_before_interest": f("CF", "cfo") - f("IS", "interest_net"), "capex": f("CF", "capex"),
            "dividends": f("CF", "dividends"), "repurchases_program": total + offset,
            "repurchases_offset": -offset}  # fmt: skip


def schedule(con: duckdb.DuckDBPyConnection, cik: int, cutoff: date, outputs: str | Path | metrics.RunBundle,
             table: str | Path = seasonality.TABLE, instruments: str = maturities.INSTRUMENTS) -> Schedule:  # fmt: skip
    """From the verified base run in `outputs`, or from a run already resolved by name (slice 4b; D-082)."""
    b = outputs if isinstance(outputs, metrics.RunBundle) else metrics.resolve_run(outputs, cik, cutoff)
    if b.as_of != cutoff:
        raise ValueError(f"run {b.run_id} is as of {b.as_of}, not the cutoff {cutoff}")
    a = read_assumptions(b)
    shares = {k: [float(x) for x in v] for k, v in seasonality.require_approved(seasonality.read_table(table),
                                                                                cik).items()}  # fmt: skip
    years = b.years()
    year_end = date(years[0] - 1, 12, 31)
    lad = maturities.ladder(con, cik, cutoff, year_end, instruments)
    if not lad.passed or lad.draws is None or lad.commitment is None:
        raise ValueError(f"the {lad.as_of} position does not tie out, so the schedule cannot open from it")
    if maturities.fiscal_year(lad.as_of, year_end) != years[0]:
        raise ValueError(f"the snapshot {lad.as_of} is not in the run's first year FY{years[0]}")
    fy_start = date(years[0] - 1, 12, 31) + timedelta(days=1)
    actual = nine_month_actuals(con, lad.accession, fy_start, lad.as_of)
    hist = {p.line: p for p in seasonality.seasonality(con, cik, cutoff).proposals}
    table_ = debt.read_instruments(instruments)
    rows = table_[(table_.cik == cik) & (table_.as_of == lad.as_of) & (table_.accession == lad.accession)]
    notes = [(r.instrument_id, float(r.amount / MILLION), float(r.coupon_pct) / 100, r.maturity_date)
             for r in rows[rows.kind.isin(debt.FUNDED)].itertuples() if r.amount > 0]  # fmt: skip
    cp = float(lad.cp / MILLION)
    bank = sum(float(x / MILLION) for d, x in lad.short_term) - cp
    commitment, expiry = float(lad.commitment / MILLION), lad.expiry
    cash, draws = float(lad.cash / MILLION), float(lad.draws / MILLION)
    opening = {"cash": cash, "revolver": draws, "cp": cp, "bank": bank, "notes": sum(n[1] for n in notes)}
    rate = lambda key, y: a[key][y - years[0]]  # noqa: E731
    min_cash = rate("min_cash", years[0])
    flags, checks = [], []

    # The quarters and their flows.
    periods: list[tuple[int, str, date, date, dict[str, float]]] = []
    plan0 = annual_plan(b, a, years[0])
    stub = {k: plan0[k] - actual[k] for k in ("cfo_before_interest", "capex", "dividends")}
    repurchases = plan0["repurchases_program"] + plan0["repurchases_offset"] - actual["repurchases"]
    stub["repurchases_program"], stub["repurchases_offset"] = repurchases, 0.0  # the stub has no split (LL4)
    one_quarter = lad.as_of >= quarter_bounds(years[0])[3][0] - timedelta(days=7)  # a fiscal Q3 end: the stub is Q4
    for line in ("cfo_before_interest", "capex", "dividends"):
        annual, rest = plan0[line], stub[line]
        if annual and rest / annual < 0:
            flags.append(Flag(line, f"the stub {rest:,.1f} has the opposite sign to FY{years[0]}'s {annual:,.1f}"))
        elif annual and line in hist and one_quarter:
            low, high = hist[line].low[3], hist[line].high[3]
            if not low <= rest / annual <= high:
                flags.append(Flag(line, f"the stub is {rest / annual:.3f} of FY{years[0]}, outside the historical "
                                        f"Q4 range {low:.3f}-{high:.3f}"))  # fmt: skip
    if plan0["repurchases_program"] + plan0["repurchases_offset"] and repurchases / (
            plan0["repurchases_program"] + plan0["repurchases_offset"]) < 0:  # fmt: skip
        flags.append(Flag("repurchases", f"the stub {repurchases:,.1f} has the opposite sign to the year's"))
    stub_ok = all(abs(actual[k] + stub[k] - plan0[k]) <= RECONCILE_TOL for k in ("cfo_before_interest", "capex",
                                                                               "dividends"))  # fmt: skip
    total0 = plan0["repurchases_program"] + plan0["repurchases_offset"]
    stub_ok = stub_ok and abs(actual["repurchases"] + repurchases - total0) <= RECONCILE_TOL
    detail = f"FY{years[0]}: year-to-date actuals ({lad.accession}) + stub = the run's annual amounts"
    checks.append(Check("stub_reconciles", "pass" if stub_ok else "fail", detail))
    stub_label = f"Q4 FY{years[0]} (stub)" if one_quarter else f"rest of FY{years[0]} (stub)"
    periods.append((years[0], stub_label, lad.as_of + timedelta(days=1), date(years[0], 12, 31), stub))
    for y in years[1:]:
        plan = annual_plan(b, a, y)
        split = {line: [plan[line] * s for s in shares[line]] for line in LINES}
        sums = all(abs(sum(split[line]) - plan[line]) <= RECONCILE_TOL for line in LINES)
        checks.append(Check(f"fy{y}_reconciles", "pass" if sums else "fail",
                            f"FY{y}: the four quarters of each line sum to the run's annual amount"))  # fmt: skip
        if a.get("buyback_new_authorization", [0] * len(years))[y - years[0]] > 0:
            flags.append(Flag("repurchases_program", f"FY{y}: the run assumes a new authorization of unstated date; "
                                                     "program purchases still placed in Q1 (L81)"))  # fmt: skip
        for i, (s, e) in enumerate(quarter_bounds(y)):
            periods.append((y, f"Q{i + 1} FY{y}", s, e, {line: split[line][i] for line in LINES}))

    # Walk the checkpoints.
    live = [list(n) for n in notes]  # id, principal, coupon, maturity
    refi: list[list] = []  # id, principal, coupon, issue date
    quarters, points, payments = [], [], []
    bank_due = date(years[0], 12, 31)
    for fy, label, start, end, flows in periods:
        days = (end - start).days + 1
        refi_rate, floor = rate("refinance_coupon", fy), rate("min_cash", fy)
        accrued = lambda d0, d1, p, c, s=start, e=end: accrual(d0, d1, p, c, s, e)  # noqa: E731
        on_notes = sum(accrued(start, m - timedelta(days=1), p, c) for _, p, c, m in live)
        on_notes += sum(accrued(i, end, p, c) for _, p, c, i in refi)
        for _, p, _, m in live:
            if start <= m <= end:
                on_notes += accrued(m, end, p * rate("refinance_share", fy), refi_rate)
        cp_until = expiry - timedelta(days=1) if expiry else end
        short = accrued(start, cp_until, cp, rate("cp_rate", fy))
        if bank and bank_due >= start:
            short += accrued(start, bank_due, bank, rate("bank_rate", fy))
        short += draws * rate("valve_rate", fy) * days / DAYS
        income = cash * rate("cash_rate", fy) * days / DAYS
        interest = on_notes + short - income
        interest_by = {"notes": on_notes, "short_term": short, "cash_income": income}
        total = sum(flows.values()) - interest
        per_day = total / days
        events = []
        for n_id, _, _, m in live:
            if start <= m <= end:
                events.append((m, f"{n_id} matures", "note", n_id))
        if expiry and start <= expiry <= end:
            events.append((expiry, "revolver expires; CP repaid", "expiry", None))
        if bank and start <= bank_due <= end:
            events.append((bank_due, "bank borrowings repaid", "bank", None))
        events.append((end, f"{label} end", "quarter", None))
        events.sort(key=lambda e: (e[0], e[2] == "quarter"))
        last = start - timedelta(days=1)
        for when, event, kind, ref in events:
            cash += per_day * (when - last).days
            last = when
            above = max(cash - floor, 0.0)
            capacity = 0.0 if expiry and when >= expiry else max(commitment - cp - draws, 0.0)
            if kind == "note":
                (n,) = [x for x in live if x[0] == ref]
                share = rate("refinance_share", fy)
                rest = n[1] * (1 - share)
                payments.append(Payment(when, ref, n[1], n[1] * share, max(rest - above - capacity, 0.0)))
                cash -= rest
                if share:
                    refi.append([f"{ref}/refi", n[1] * share, refi_rate, when])
                live.remove(n)
            elif kind == "expiry":
                share_cp, share_rev = rate("cp_rollover_after_expiry", fy), rate("revolver_refinance_share", fy)
                gross = cp + draws
                rolled = cp * share_cp + draws * share_rev
                payments.append(Payment(when, "commercial paper and revolver draws", gross, rolled,
                                        max(gross - rolled - above, 0.0)))  # fmt: skip
                cash -= gross - rolled
                cp, draws = cp * share_cp, 0.0
            elif kind == "bank":
                share_b = rate("bank_rollover_share", fy)
                payments.append(Payment(when, "bank borrowings", bank, bank * share_b,
                                        max(bank * (1 - share_b) - above - capacity, 0.0)))  # fmt: skip
                cash -= bank * (1 - share_b)
                bank *= share_b
            capacity = 0.0 if expiry and when >= expiry else max(commitment - cp - draws, 0.0)
            before, move = cash, 0.0
            if cash < floor and capacity > 0:
                move = min(floor - cash, capacity)
            elif kind == "quarter" and cash > floor and draws > 0:
                move = -min(cash - floor, draws)
            cash += move
            draws += move
            left = 0.0 if expiry and when >= expiry else max(commitment - cp - draws, 0.0)
            points.append(Checkpoint(when, event, before, move, draws, left, cash, max(-cash, 0.0),
                                     max(floor - cash, 0.0)))  # fmt: skip
        notes_total = sum(n[1] for n in live) + sum(r[1] for r in refi)
        quarters.append(Quarter(fy, label, start, end, flows, interest, cash, draws, cp, bank, notes_total,
                                interest_by))  # fmt: skip
    return Schedule(b.run_id, lad.as_of, cutoff, lad.accession, min_cash, tuple(quarters), tuple(points),
                    tuple(payments), tuple(flags), tuple(checks), opening, actual, b)  # fmt: skip


def quarter_frame(s: Schedule) -> pd.DataFrame:
    """One row per quarter, $m: the allocated flows, interest, and the closing balances."""
    rows = [{"quarter": q.label, "end": q.end, **q.flows, "interest": -q.interest, "cash": q.cash_end,
             "revolver": q.draws_end, "cp": q.cp_end, "bank": q.bank_end, "notes": q.notes_end}
            for q in s.quarters]  # fmt: skip
    return pd.DataFrame(rows)


# ---- slice 3b-ii: the year-end comparison with the annual run (D-078) ----

BALANCES = ("cash", "revolver", "cp", "bank", "notes")
SHORT_TERM_IDS = {"revolver": "revolver", "commercial_paper": "cp", "bank_borrowings": "bank"}  # DEBT id -> balance
INTEREST_LINES = {"notes": "interest_expense_notes", "short_term": "interest_expense_short_term",
                  "cash_income": "interest_income_cash"}  # fmt: skip
BRIDGE_TOL = 0.001  # $m ($1,000): the net-position bridge closes up to float rounding of the two walks


@dataclass(frozen=True)
class YearEnd:
    fiscal_year: int
    balances: dict[str, tuple[float, float]]  # balance -> (quarterly, annual), $m; "net" = cash less all principal
    interest: dict[str, tuple[float | None, float]]  # class -> (quarterly, annual) paid; None where not split
    bridge: tuple[tuple[str, float], ...]  # the net-position difference, explained
    residual: float


@dataclass(frozen=True)
class Comparison:
    run_id: str
    years: tuple[YearEnd, ...]
    checks: tuple[Check, ...]

    @property
    def passed(self) -> bool:
        return all(c.status == "pass" for c in self.checks)


def annual_balances(b: metrics.RunBundle, year: int, side: str = "closing") -> dict[str, float]:
    """The run's cash and principal balances by class at a year end ($m); `side` "opening" gives the prior year end."""
    out = dict.fromkeys(BALANCES, 0.0)
    out["cash"] = b.forecast[("BS", "cash", year if side == "closing" else year - 1)]
    for (group, line, fy), v in b.forecast.items():
        if group == "DEBT" and fy == year and line.endswith(f".{side}"):
            out[SHORT_TERM_IDS.get(line.rsplit(".", 1)[0], "notes")] += v
    return out


def net(balances: dict[str, float]) -> float:
    return balances["cash"] - sum(balances[k] for k in BALANCES if k != "cash")


def compare(s: Schedule) -> Comparison:
    """Each fiscal year end of the schedule against the run's (LL5, NN1; D-078). The allocated flows are equal by
    construction, so the net-position difference (cash less all principal) is explained by the opening position and
    interest alone; the residual is a check. Differences in the debt mix and the valve are shown, not forced."""
    b, years = s.run, s.run.years()
    base = net(annual_balances(b, years[0], "opening"))
    ytd = sum(s.actual[k] for k in ("cfo_before_interest", "capex", "dividends", "repurchases"))
    opening = net(s.opening) - (base + ytd - s.actual["interest_paid"])
    out, checks, cumulative = [], [], 0.0
    for y in years:
        qs = [q for q in s.quarters if q.fiscal_year == y]
        last = qs[-1]
        quarterly = {"cash": last.cash_end, "revolver": last.draws_end, "cp": last.cp_end, "bank": last.bank_end,
                     "notes": last.notes_end}  # fmt: skip
        annual = annual_balances(b, y)
        balances = {k: (quarterly[k], annual[k]) for k in BALANCES}
        balances["net"] = (net(quarterly), net(annual))
        paid_q = sum(q.interest for q in qs) + (s.actual["interest_paid"] if y == years[0] else 0.0)
        paid_a = -b.forecast[("IS", "interest_net", y)]
        interest: dict[str, tuple[float | None, float]] = {}
        for k, line in INTEREST_LINES.items():
            sign = 1 if k == "cash_income" else -1
            split = None if y == years[0] else sum(q.interest_by[k] for q in qs)
            interest[k] = (split, sign * b.forecast[("IS", line, y)])
        interest["total"] = (paid_q, paid_a)
        cumulative += paid_a - paid_q
        bridge = (("the opening position against the run's path to the snapshot", opening),
                  (f"interest, run less quarterly, FY{years[0]}-FY{y}" if y > years[0] else
                   f"interest, run less quarterly, FY{y}", cumulative))  # fmt: skip
        residual = balances["net"][0] - balances["net"][1] - opening - cumulative
        out.append(YearEnd(y, balances, interest, bridge, residual))
        detail = f"FY{y}: the net-position difference = opening + interest, residual {round(residual, 6) + 0.0:,.4f}"
        checks.append(Check(f"fy{y}_bridge", "pass" if abs(residual) <= BRIDGE_TOL else "fail", detail))
    return Comparison(s.run_id, tuple(out), tuple(checks))
