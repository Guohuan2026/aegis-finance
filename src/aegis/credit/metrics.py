"""Credit metrics on GAAP reported debt (M3 increment 2, slice 2a; Codex GG, D-068), lease-adjusted (slice 2b;
Codex HH, D-069) and on Aegis-adjusted operating EBITDA (slice 2c; Codex II, D-070).

The metric policy is data: `data/curated/metric_policy.csv` names each ratio's numerator and denominator from the
components below, with its definition and source. Components, in $ millions:

- `ebitda`: GAAP-derived operating EBITDA = operating income + depreciation and amortization (GG2). Other
  non-operating items (Hershey's tax-credit partnership write-downs) stay outside; impairments are not added back.
- `ebit`: operating income.
- `total_debt`: short-term debt + current portion of long-term debt + long-term debt, as reported.
- `net_debt`: total debt less cash; negative means net cash.
- `net_interest`: net interest expense as reported (interest expense less capitalized interest and interest income),
  a positive number for an expense. The coverage ratios are not the Section 5.03 covenant (`credit.covenants`).
- `cfo`, `fcf`: cash from operations, and cash from operations less capital expenditure.

Lease-adjusted components (slice 2b; `credit.leases`), operating leases only, since finance leases are already in
reported debt, D&A and net interest (HH1):

- `op_lease_cost`, `op_lease_liability`: as reported in the lease note (no multiple, no present-value recomputation).
- `ebitdar`: GAAP-derived operating EBITDA + operating lease cost (HH2).
- `lease_debt`, `lease_net_debt`: reported debt + operating lease liabilities, and that less cash (HH2).
- `interest_and_lease_cost`: net interest + operating lease cost, for fixed-charge-style coverage (HH3).

`adj_ebitda` (slice 2c; `credit.adjusted`): GAAP-derived operating EBITDA plus the items of Hershey's audited segment
reconciliation that Guohuan approved, for history years whose reconciliation ties and whose items all have a current
decision; never in forecast years, since the model has no adjustment schedule (II6).

A ratio whose denominator is zero or negative is "not meaningful" (None); negative net debt keeps its ratio,
labelled net cash (GG6). A ratio that needs a component the year lacks is "not available" (None): a lease input
missing or unverified in the filing, or any forecast year, since the model does not forecast leases (HH5, HH6).

History comes from the approved annual window, point in time (`model.history.load_history`). Forecast years come
only from a verified published run that matches the request (GG5): `resolve_run` checks the run's cutoff, company,
approved base set, publication and validation status, that its id names its input hash, and the forecast file's
SHA-256 against the run record. Forecast ratios are labelled modelled.
"""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb

from aegis.credit import adjusted, leases
from aegis.model import history as hist

POLICY = Path("data/curated/metric_policy.csv")
REPORTED = ("ebitda", "ebit", "total_debt", "cash", "net_debt", "net_interest", "cfo", "fcf")
LEASED = ("op_lease_cost", "op_lease_liability", "ebitdar", "lease_debt", "lease_net_debt", "interest_and_lease_cost")
ADJUSTED = ("adj_ebitda",)
CFADS = ("cfads", "debt_service")  # computed by aegis.credit.cfads (D-071)
COMPONENTS = REPORTED + LEASED + ADJUSTED + CFADS
POLICY_FIELDS = ("metric_id", "family", "numerator", "denominator", "label", "definition", "source")
NOT_MEANINGFUL = "not meaningful"
NOT_AVAILABLE = "not available"
NET_CASH = "net cash"
NET_DEBT = ("net_debt", "lease_net_debt")
HISTORY = "reported history"
OWN_COMMAND = ("cfads",)  # policy families with a command of their own (`aegis credit cfads`, D-071)


@dataclass(frozen=True)
class MetricDef:
    metric_id: str
    family: str
    numerator: str
    denominator: str
    label: str
    definition: str
    source: str


def table_policy(policy: tuple[MetricDef, ...]) -> tuple[MetricDef, ...]:
    """The policy rows `aegis credit metrics` reports: all but the families with a command of their own."""
    return tuple(m for m in policy if m.family not in OWN_COMMAND)


def read_policy(path: str | Path = POLICY) -> tuple[MetricDef, ...]:
    rows, ids = [], set()
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != POLICY_FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(POLICY_FIELDS)}")
        for r in reader:
            m = MetricDef(*(r[f] for f in POLICY_FIELDS))
            if m.metric_id in ids:
                raise ValueError(f"{path}: metric {m.metric_id} is listed twice")
            if m.numerator not in COMPONENTS or m.denominator not in COMPONENTS:
                raise ValueError(f"{path}: metric {m.metric_id} uses an unknown component; known: {COMPONENTS}")
            if not (m.label and m.definition and m.source):
                raise ValueError(f"{path}: metric {m.metric_id} needs a label, a definition and a source")
            ids.add(m.metric_id)
            rows.append(m)
    return tuple(rows)


def components(operating_income, d_and_a, short_term_debt, current_ltd, long_term_debt, cash, interest_net, cfo,
               capex) -> dict[str, float]:  # fmt: skip
    """The components from statement lines in their standardized signs (interest_net and capex negative)."""
    total_debt = short_term_debt + current_ltd + long_term_debt
    return {"ebitda": operating_income + d_and_a, "ebit": operating_income, "total_debt": total_debt, "cash": cash,
            "net_debt": total_debt - cash, "net_interest": -interest_net, "cfo": cfo, "fcf": cfo + capex}  # fmt: skip


@dataclass(frozen=True)
class MetricValue:
    basis: str  # HISTORY or "modelled, run <id>"
    fiscal_year: int
    metric_id: str
    value: float | None
    note: str  # NOT_MEANINGFUL, NOT_AVAILABLE, NET_CASH or ""


def ratios(comp: dict[str, float], policy: tuple[MetricDef, ...], basis: str, year: int) -> list[MetricValue]:
    out = []
    for m in policy:
        if m.numerator not in comp or m.denominator not in comp:
            out.append(MetricValue(basis, year, m.metric_id, None, NOT_AVAILABLE))
            continue
        num, den = comp[m.numerator], comp[m.denominator]
        if den <= 0:
            out.append(MetricValue(basis, year, m.metric_id, None, NOT_MEANINGFUL))
        else:
            out.append(MetricValue(basis, year, m.metric_id, num / den, NET_CASH if m.numerator in NET_DEBT
                                   and num < 0 else ""))  # fmt: skip
    return out


def history_components(h: hist.History, year: int) -> dict[str, float]:
    v = lambda line: h.value(line, year, 0.0)  # noqa: E731 - optional lines absent in a year are zero
    return components(h.require("operating_income", year), h.require("d_and_a", year), v("short_term_debt"),
                      v("current_ltd"), h.require("long_term_debt", year), h.require("cash", year),
                      h.require("interest_net", year), h.require("cfo", year), h.require("capex", year))  # fmt: skip


def lease_components(comp: dict[str, float], lease: leases.LeaseYear) -> dict[str, float]:
    """The lease-adjusted components a year's lease inputs allow; a missing input leaves its components out."""
    out = {}
    if lease.op_lease_cost is not None:
        out |= {"op_lease_cost": lease.op_lease_cost, "ebitdar": comp["ebitda"] + lease.op_lease_cost,
                "interest_and_lease_cost": comp["net_interest"] + lease.op_lease_cost}  # fmt: skip
    if lease.op_lease_liability is not None:
        debt = comp["total_debt"] + lease.op_lease_liability
        out |= {"op_lease_liability": lease.op_lease_liability, "lease_debt": debt,
                "lease_net_debt": debt - comp["cash"]}  # fmt: skip
    return out


@dataclass(frozen=True)
class HistoryResult:
    metrics: list[MetricValue]
    leases: tuple[leases.LeaseYear, ...]
    adjusted: tuple[adjusted.AdjustedYear, ...]


def history(
    con: duckdb.DuckDBPyConnection, cik: int, as_of: date, policy: tuple[MetricDef, ...],
    windows: str | Path = hist.WINDOWS, lease_inputs: str | Path = leases.INPUTS,
    reconciliation: str | Path = adjusted.RECONCILIATION, approvals: str | Path = adjusted.APPROVALS,
) -> HistoryResult:  # fmt: skip
    """The metrics for every approved year, with each year's lease inputs, checks and adjusted EBITDA."""
    policy = table_policy(policy)
    h = hist.load_history(con, cik, as_of, windows)
    years = leases.lease_years(con, h, lease_inputs)
    adj = {a.fiscal_year: a for a in adjusted.adjusted_years(h, reconciliation, approvals)}
    out = []
    for lease in years:
        y = lease.fiscal_year
        comp = history_components(h, y)
        comp |= lease_components(comp, lease)
        if adj[y].adj_ebitda is not None:
            comp["adj_ebitda"] = adj[y].adj_ebitda
        out += ratios(comp, policy, HISTORY, y)
    return HistoryResult(out, years, tuple(adj.values()))


def history_metrics(
    con: duckdb.DuckDBPyConnection, cik: int, as_of: date, policy: tuple[MetricDef, ...],
    windows: str | Path = hist.WINDOWS, lease_inputs: str | Path = leases.INPUTS,
) -> list[MetricValue]:  # fmt: skip
    return history(con, cik, as_of, policy, windows, lease_inputs).metrics


@dataclass(frozen=True)
class RunBundle:
    run_id: str
    input_hash: str
    as_of: date
    folder: Path
    forecast: dict[tuple[str, str, int], float]  # (group, line, fiscal_year) -> $ millions
    scenario: str = "base"
    validation: str = "passed"

    @property
    def review_evidence(self) -> bool:
        """A kept run whose validation failed (D-061): usable as review evidence, never presented as validated."""
        return self.validation != "passed"

    @property
    def scenario_note(self) -> str:
        """Empty for the verified base run; otherwise the set and its validation, so no output reads as base."""
        if self.scenario == "base" and not self.review_evidence:
            return ""
        tail = "; review evidence, not validated" if self.review_evidence else ""
        return f" ({self.scenario} set, validation {self.validation}{tail})"

    @property
    def basis(self) -> str:
        return f"modelled, run {self.run_id}{self.scenario_note}"

    def years(self) -> tuple[int, ...]:
        return tuple(sorted({y for (g, _, y) in self.forecast if g == "IS"}))


def _check_run(folder: Path, record: dict, cik: int, as_of: date) -> list[str]:
    """The checks every run read here passes: it names itself and its input hash, matches the request, comes from an
    approved set and a verified publication, and its forecast file is the one its record signed."""
    problems = []
    if folder.name != record.get("run_id"):
        problems.append("the folder and record name different runs")
    if not str(record.get("run_id", "")).endswith("-" + str(record.get("input_hash", ""))[:12]):
        problems.append("the run id does not name its input hash")
    if record.get("cik") != cik or record.get("as_of") != as_of.isoformat():
        problems.append(f"the run is for CIK {record.get('cik')} as of {record.get('as_of')}")
    side = (record.get("sidecars") or {}).get("forecast") or {}
    path = folder / side.get("file", "model.forecast.csv")
    if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != side.get("sha256"):
        problems.append("the forecast file does not match the run record's hash")
    return problems


def _bundle(folder: Path, record: dict, as_of: date) -> RunBundle:
    side = (record.get("sidecars") or {}).get("forecast") or {}
    with open(folder / side.get("file", "model.forecast.csv"), newline="") as fh:
        forecast = {(r["group"], r["line"], int(r["fiscal_year"])): float(r["value"]) for r in csv.DictReader(fh)}
    return RunBundle(record["run_id"], record["input_hash"], as_of, folder, forecast, record.get("scenario", ""),
                     (record.get("validation") or {}).get("status", ""))  # fmt: skip


def resolve_run(outputs: str | Path, cik: int, as_of: date) -> RunBundle:
    """The verified base run `current.json` points to, refused unless it matches the request (GG5)."""
    root = Path(outputs)
    pointer = json.loads((root / "current.json").read_text())
    folder = root / pointer["run"]
    record = json.loads((folder / "model.run.json").read_text())
    problems = []
    if record.get("run_id") != pointer.get("run_id"):
        problems.append("the pointer, folder and record name different runs")
    problems += _check_run(folder, record, cik, as_of)
    if record.get("scenario") != "base" or record.get("status") != "approved" or record.get("draft"):
        problems.append("the run is not the approved base set")
    if record.get("publication") != "verified" or (record.get("validation") or {}).get("status") != "passed":
        problems.append("the run is not verified with validation passed")
    if problems:
        raise ValueError(f"run {pointer.get('run_id')} in {root} cannot be used: " + "; ".join(problems))
    return _bundle(folder, record, as_of)


def resolve_named_run(folder: str | Path, cik: int, as_of: date) -> RunBundle:
    """A named kept run, `outputs/<name>/runs/<run id>` (M3 increment 4, slice 4b; D-082): any approved set, from a
    verified publication whose reconciliation did not fail. A run whose validation failed is accepted and labelled
    review evidence (D-061), never validated; it is never made current, so it is read by name."""
    folder = Path(folder)
    record = json.loads((folder / "model.run.json").read_text())
    problems = _check_run(folder, record, cik, as_of)
    if record.get("status") != "approved" or record.get("draft"):
        problems.append("the run's assumption set is not approved")
    if record.get("publication") != "verified":
        problems.append("the run is not a verified publication")
    if (record.get("validation") or {}).get("status") not in ("passed", "failed"):
        problems.append("the run has no validation result")
    if (record.get("reconciliation") or {}).get("status") == "failed":
        problems.append("the run's workbook reconciliation failed")
    if problems:
        raise ValueError(f"run {folder} cannot be used: " + "; ".join(problems))
    return _bundle(folder, record, as_of)


def forecast_components(b: RunBundle, year: int) -> dict[str, float]:
    f = lambda group, line: b.forecast[(group, line, year)]  # noqa: E731
    return components(f("IS", "operating_income"), f("CF", "depreciation") + f("CF", "amortization"),
                      f("BS", "short_term_debt"), f("BS", "current_ltd"), f("BS", "long_term_debt"), f("BS", "cash"),
                      f("IS", "interest_net"), f("CF", "cfo"), f("CF", "capex"))  # fmt: skip


def forecast_metrics(b: RunBundle, policy: tuple[MetricDef, ...]) -> list[MetricValue]:
    return [m for y in b.years() for m in ratios(forecast_components(b, y), table_policy(policy), b.basis, y)]
