"""The model workbook (M2 increment 5, D-045): live formulas that re-implement the projection independently of
the Python engine, for the reconciliation of increment 6 (D-004, E4; VALIDATION §2-§3).

Slice 5a (D-045) writes the operating block: the income statement down to operating income, working capital,
PP&E, intangibles, goodwill, the held-flat lines, and the cash flow's non-cash items, working-capital changes,
capex and dividends. Slice 5b-i (D-046) adds the notes on a Debt sheet: the year-end dates, each note's chain of
possible re-issues, note interest, issuance, repayment and the current / long-term split. Slice 5b-ii (D-047)
writes the rest: the short-term tiers and the year-end step on a Valve sheet, the revolver's refinancing note as
one more chain on the Debt sheet, short-term and cash interest, tax and net income, operating and financing
cash flow, cash, equity and the balance-sheet totals, and the engine's checks. Slice 5c (D-048) writes the
repurchase authorization bridge on a Bridge sheet: its cited facts (protected), then the plan of
authorization.plan as formulas, which the cash flow's repurchases read. Slice 5d (D-049) adds the run's
identity and validation to the Inputs sheet for `aegis workbook`, and content_hash, the workbook's canonical
hash (Codex T2, T4, T5). Slice 6a (D-050) adds a History sheet: every standardized line the history holds, by
fiscal year, with the filing behind each statement-year (protected; Codex U2). The base column links to it, so
the workbook holds one copy of each historical value (Codex U3).

Rules (D-045):
- The only data are inputs: the assumption set (one column per forecast year), the standardized history
  (History sheet, protected), the debt schedule and, with a bridge, its cited facts and the engine's mode for the
  set (Bridge sheet, protected; Codex S3, S5). The base column's opening balance sheet, its reported totals and
  the base year's revenue and dividends are links to the History sheet; an optional line the history lacks is an
  explicit zero, as the engine reads it (Codex U3). Formulas hold only the model's own constants (365 days, the
  drivers' bounds, the engine's check tolerance, the bridge's $1 threshold). Every other number is a formula,
  and the manifest lists each one, the base column's links too (VALIDATION §3, workbook health).
- Formulas use a restricted subset (R7): + - * /, comparisons, SUM, MIN, MAX, IF, AND, OR, ABS, and for
  dates DATE, YEAR, MONTH, DAY and INT. Nothing volatile, no arrays, no iterative calculation (D-006: the
  model's convention has no circularity). Interest is on opening balances with time-weighted scheduled
  movements; the average-balance benchmark of D-006 runs in Python only (Codex R4).
- Dates are Excel serial dates (1900 system). A year end is the base date plus t years, never chained,
  and adding years to 29 February gives 28 February in a common year, as the engine's add_years does
  (DATE alone would give 1 March): MIN(DATE(y+n, m, d), DATE(y+n, m+1, 0)).
- Each note has a fixed chain of horizon + 1 links: the note and at most one re-issue per forecast year
  (the shortest tenor is one year). A link is active only when its predecessor matures inside the horizon
  with a share to re-issue, so an edit can switch links on or off without a rebuild. A revolver with a
  maturity date has a chain of horizon links: the note its draws may be refinanced into when it matures,
  then that note's re-issues.
- Each formula is written from METHODOLOGY §16.3-§16.5, §16.17 and §16.18 in a spreadsheet's natural order (a subtotal
  is a SUM over its rows), not copied from the engine's code. Order is kept only where it is the model's
  meaning: depreciation on the opening balance, each charge on the balance it names, scheduled debt before the
  year-end step. The formulas read only the workbook's own cells and agree with the engine within VALIDATION
  §3's tolerance, not bit for bit.
- The builder runs the engine first, so a set the engine refuses gets no workbook. Inside the workbook the
  Checks sheet raises a flag (1) where an edited input would make the engine refuse the set (invalid inputs:
  a driver outside its bounds, a charge that takes a balance below zero, a fractional tenor, an opening
  balance sheet or debt schedule the engine would reject, or repurchases the bridge refuses: below the
  disclosed ones or above the authorizations in a set that is not mechanical, or disclosed purchases a program
  approved later would have to cover) and where one of the engine's 19 checks, recomputed from the workbook's
  own values, fails (integrity). The Inputs sheet shows both counts and their total, red above zero.
- Column A holds the engine's names (the reconciliation keys), column B a readable label with its unit.
- openpyxl writes formulas without cached values; the workbook asks Excel or LibreOffice to recalculate
  everything when it is opened. Until then a reader that takes cached values sees none (L61).
- openpyxl stores numbers with 16 significant digits, so an input can differ from the engine's in its last
  bit (L61).
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from aegis.model import authorization as bridge
from aegis.model import engine
from aegis.model.assumptions import KEYS, AssumptionSet
from aegis.model.authorization import Authorization
from aegis.model.history import History
from aegis.model.schedules import DebtSchedule
from aegis.standardize.statements import load_line_items

SLICE = "7a"
FUNCTIONS = frozenset({"SUM", "MIN", "MAX", "IF", "AND", "OR", "ABS", "DATE", "YEAR", "MONTH", "DAY", "INT"})  # R7
FIRST_YEAR_COLUMN = 3  # column C: the base year; forecast years follow on every sheet
AMOUNT = "#,##0.0;-#,##0.0"
HISTORY_AMOUNT = "#,##0.000;-#,##0.000"  # the history's $ thousands, shown in $ millions
DATE_FORMAT = "yyyy-mm-dd"
YEAR_WIDTH = 12  # fits a date and any amount; in a narrower column Excel shows ### instead of the number (D-243)
ACCESSION_WIDTH = 22  # the History sheet's years also hold the filings' numbers
SUM_ARGUMENTS = 200  # Excel's SUM takes at most 255 arguments
TITLE = Font(bold=True)
RAISED = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
UNITS = {"ratio": "ratio", "usd_m": "$m", "days": "days", "years": "years"}

# Every statement line is a formula in the forecast years; in the base year the totals are, and the opening balance
# sheet, revenue and dividends are links to the History sheet (or explicit zeros: Codex U3).
IS_FORMULAS, BS_FORMULAS, CF_FORMULAS = engine.IS_LINES, engine.BS_LINES, engine.CF_LINES
TOTALS = ("total_current_assets", "total_assets", "total_current_liabilities", "total_liabilities",
          "total_liabilities_and_equity")  # fmt: skip
HELD_FLAT = ("other_noncurrent_assets", "deferred_tax_assets", "accrued_income_taxes", "other_lt_liabilities",
             "deferred_tax_liabilities")  # fmt: skip
FLOORED = ("ppe_net", "intangibles", "goodwill")  # refused below zero, not capped (J4, K2)

# Readable labels for the model's own lines; the others come from the standardized line items.
MODEL_LABELS = {
    "restructuring": "Restructuring charges",
    "impairment": "Impairment charges (goodwill, intangibles, PP&E)",
    "other_operating": "Other operating income (expense)",
    "interest_expense_notes": "Interest expense on notes and debentures",
    "interest_expense_short_term": "Interest expense on short-term borrowing",
    "interest_income_cash": "Interest income on cash",
    "depreciation": "Depreciation",
    "amortization": "Amortization of intangible assets",
    "impairment_goodwill": "Goodwill impairment (non-cash, added back)",
    "impairment_intangibles": "Intangibles impairment (non-cash, added back)",
    "impairment_ppe": "PP&E impairment (non-cash, added back)",
    "change_receivables": "Change in receivables",
    "change_inventory": "Change in inventories",
    "change_prepaid": "Change in prepaid and other current assets",
    "change_payables": "Change in payables",
    "change_accrued": "Change in accrued liabilities",
    "short_term_net": "Short-term borrowing, net",
    "cash_begin": "Cash at the start of the year",
    "cash_end": "Cash at the end of the year",
}
SHEETS = {"IS": "Income statement", "BS": "Balance sheet", "CF": "Cash flow"}
SIGNS = "$ millions; expenses and cash outflows are negative"
# The History sheet (Codex U2): a header row, the balance-sheet date and the filing behind each statement-year, then
# one row per standardized line, the years from column D.
HISTORY_FIRST_YEAR_COLUMN = 4
PERIOD_END = "period_end"
ACCESSION = "accession:"  # + the statement
HISTORY_SIGNS = ("$ millions as standardized: income lines carry their effect on income, cash-flow lines their "
                 "effect on cash, balances are positive; the model's inputs, protected (cited facts, not "
                 "assumptions)")  # fmt: skip
# The Debt sheet: dates and totals, then each note's links (a link's id is the note's, plus "/refi" per re-issue).
DEBT_ROWS = {
    "year_end": "year end: the base date plus t years",
    "next_year_end": "the next year end (for the current portion)",
    "days": "days in the year",
    "other_debt": "finance leases and carrying adjustment, held flat ($m)",
    "revolver_maturity": "the revolver's maturity date",
    "notes:interest": "interest on notes ($m)",
    "notes:issued": "notes issued: re-issues and revolver draws refinanced ($m)",
    "notes:repaid": "notes repaid ($m)",
    "notes:closing": "notes outstanding at the year end ($m)",
    "notes:current": "of which due by the next year end ($m)",
}
LINK_ROWS = {
    "maturity": "maturity date",
    "principal": "principal ($m)",
    "coupon": "coupon [ratio]",
    "tenor": "tenor of this re-issue (years)",
    "active": "1 = this re-issue happens",
    "start": "1 = outstanding at the start of the year",
    "matures": "1 = matures in the year",
    "issued": "issued in the year ($m)",
    "interest": "interest in the year ($m)",
    "repaid": "repaid in the year ($m)",
    "closing": "outstanding at the year end ($m)",
    "current": "outstanding at the year end and due by the next year end ($m)",
    "scheduled": "1 = outstanding at the start of the year once issued (from dates alone)",
    "opening": "outstanding at the start of the year ($m)",
}
NOTE_LINK = ("maturity", "principal", "coupon", "start", "matures", "interest", "repaid", "closing", "current")
RE_ISSUE = ("maturity", "principal", "coupon", "tenor", "active", "start", "matures", "issued", "interest", "repaid",
            "closing", "current")  # fmt: skip
# The revolver's chain: its first amount is the revolver's balance at the maturity, which depends on cash, so its
# timing comes from dates alone and its amounts carry from year to year; no year reads a later one (D-006).
REFINANCING = ("maturity", "coupon", "tenor", "scheduled", "matures", "issued", "opening", "interest", "repaid",
               "closing", "current")  # fmt: skip
# The Valve sheet (5b-ii, J5, J9; D-042): the engine's valve lines in its order (the reconciliation keys), then
# the workings they need. The base column holds the debt schedule: the tiers at the base date and the commitment.
VALVE_ROWS = {
    "revolver_opening": "revolver draws at the start of the year ($m)",
    "cp_opening": "commercial paper at the start of the year ($m)",
    "bank_opening": "bank borrowings at the start of the year ($m)",
    "due_at_expiry": "revolver draws and commercial paper due at the revolver's maturity ($m)",
    "bank_due": "bank borrowings due at the year end: the share not rolled over ($m)",
    "capacity": "committed capacity at the year end, none on or after the maturity ($m; base year: the commitment)",
    "available": "capacity left for draws after the commercial paper it backstops ($m)",
    "cash_before_valve": "cash before the year-end step ($m)",
    "min_cash": "minimum cash ($m)",
    "draw": "revolver drawn at the year end ($m)",
    "repay_revolver": "revolver repaid from cash above the minimum at the year end ($m)",
    "revolver_closing": "revolver draws at the year end ($m)",
    "cp_closing": "commercial paper at the year end ($m)",
    "bank_closing": "bank borrowings at the year end ($m)",
    "undrawn_committed": "committed capacity undrawn at the year end ($m)",
    "liquidity": "cash plus undrawn committed capacity ($m)",
    "principal_due_gross": "principal maturing in the year ($m)",
    "refinanced_or_rolled": "of which re-issued, refinanced or rolled over ($m)",
    "debt_due": "of which due in cash ($m)",
    "debt_service_shortfall": "debt due that cash, operating and investing flows and drawable capacity miss ($m)",
    "min_cash_shortfall": "cash below the minimum ($m)",
    "funding_gap": "cash below zero: a pro forma funding need ($m)",
}
VALVE_WORKINGS = {
    "expiring": "1 = the revolver matures in the year",
    "to_expiry": "share of the year to the revolver's maturity (1 when it does not mature in the year)",
    "revolver:due": "revolver draws due at the maturity ($m)",
    "commercial_paper:due": "commercial paper due at the maturity, after the share rolled over ($m)",
    "revolver:mid": "revolver draws after the maturity, before the year-end step ($m)",
    "commercial_paper:mid": "commercial paper after the maturity ($m)",
    "revolver:weighted": "revolver draws, time-weighted to the maturity ($m)",
    "commercial_paper:weighted": "commercial paper, time-weighted to the maturity ($m)",
    "revolver:interest": "interest on revolver draws ($m)",
    "commercial_paper:interest": "interest on commercial paper ($m)",
    "bank_borrowings:interest": "interest on bank borrowings: a full year on the opening balance ($m)",
    "revolver:paid": "revolver draws repaid: due at the maturity plus the year-end repayment ($m)",
    "refinanced": "revolver draws refinanced as a note at the maturity ($m)",
    "resources": "opening cash + operating and investing cash flow + drawable capacity ($m)",
}
# The engine's checks (engine.run_checks), recomputed from the workbook's values each year.
INTEGRITY = ("bs_identity", "cf_internal", "cash_rollforward", "ppe_rollforward", "intangibles_rollforward",
             "goodwill_rollforward", "equity_rollforward", "debt_rollforward", "nwc_link", "ni_to_cfo",
             "short_term_tiers", "draws_within_capacity", "liquidity_reported", "revolver_used_before_shortfall",
             "draws_repaid_from_surplus", "funding_gap_reported", "debt_due_reported", "principal_due_split",
             "debt_service_shortfall_reported")  # fmt: skip
# The Bridge sheet (5c, D-048; METHODOLOGY §16.18): the plan's lines (authorization.PLAN_LINES), its workings, and
# each program's rows by kind, so that the programs before one are a block of consecutive rows.
BRIDGE_PLAN = {
    "program_assumed": "program repurchases assumed (buybacks_program, $m)",
    "offset_assumed": "offset repurchases assumed (buybacks_offset, $m)",
    "program_known": "program repurchases disclosed year to date: a floor ($m)",
    "offset_known": "offset repurchases disclosed year to date: a floor ($m)",
    "authorization_added": "authorizations added: cited ones counting from this year, and the assumed one as assumed "
    "(even at $1 or less, L60; $m)",
    "budget_open": "authorizations left at the start of the year, with this year's additions ($m)",
    "program_implied": "program repurchases beyond the disclosed ones, within what is left ($m)",
    "offset_implied": "offset repurchases beyond the disclosed ones ($m)",
    "program": "program repurchases ($m)",
    "offset": "offset repurchases ($m)",
    "program_cut": "program repurchases assumed above what is left: cut when mechanical, else refused ($m)",
    "budget_close": "authorizations left at the year end ($m)",
}
BRIDGE_WORKINGS = {
    "known:taken": "disclosed program repurchases taken from the programs approved by then (above $1; $m)",
    "cover": "left in the programs approved by the disclosure's date ($m; N2)",
    "cover_rounding": "their printed rounding ($m; N2)",
    "left": "left in every program after the disclosed repurchases ($m)",
    "incremental": "program repurchases assumed beyond the disclosed ones ($m)",
}
BRIDGE_CITED = ("opens", "counted", "balance_open", "eligible", "eligible_balance", "eligible_rounding", "take_known",
                "balance_mid", "take", "remaining")  # fmt: skip
BRIDGE_ASSUMED = ("opens", "counted", "balance_open", "balance_mid", "take", "remaining")
BRIDGE_KINDS = {
    "opens": "1 in the year it counts from",
    "counted": "1 once it counts",
    "balance_open": "left at the start of the year, with its amount in the year it counts from ($m)",
    "eligible": "1 when it counts and was approved by the disclosure's date (N2)",
    "eligible_balance": "left at the start of the year, if approved by the disclosure's date ($m)",
    "eligible_rounding": "printed rounding, if approved by the disclosure's date ($m)",
    "take_known": "disclosed repurchases it covers, earliest program first ($m)",
    "balance_mid": "left after the disclosed repurchases ($m)",
    "take": "further repurchases it covers, earliest program first ($m)",
    "remaining": "left at the year end ($m)",
}
BRIDGE_FLAGS = ("bridge:floor", "bridge:cap", "bridge:approval")
assert tuple(BRIDGE_PLAN) == bridge.PLAN_LINES
COUNTS = {"flags": "flags raised", "invalid_inputs": "invalid inputs", "integrity_failures": "integrity failures"}
assert tuple(VALVE_ROWS) == engine.VALVE_LINES


@dataclass(frozen=True)
class FormulaCell:
    """One manifest row: a cell that must hold a formula. A total over years has no fiscal year."""

    sheet: str
    cell: str
    line: str
    fiscal_year: int | None


@dataclass(frozen=True)
class Built:
    path: Path
    manifest: tuple[FormulaCell, ...]
    input_hash: str  # the engine run the workbook was built beside


def labels() -> dict[str, str]:
    """A readable label for every statement line."""
    return {key: item.label for key, item in load_line_items().items()} | MODEL_LABELS


def driver_label(key: str) -> str:
    """The driver's description with its unit, unless the description already names it."""
    spec = KEYS[key]
    unit = UNITS[spec.unit]
    return spec.description if unit in spec.description else f"{spec.description} [{unit}]"


def _number(x: float) -> str:
    """A constant as a formula literal: the shortest text that reads back as the same double."""
    return repr(float(x)).upper()


def _add_years(d: str, n: str) -> str:
    """The engine's add_years as a formula: 29 February plus n years is 28 February in a common year."""
    return f"MIN(DATE(YEAR({d})+{n},MONTH({d}),DAY({d})),DATE(YEAR({d})+{n},MONTH({d})+1,0))"


def _sum(cells: list[str]) -> str:
    """A SUM of many cells, nested so that no SUM takes more arguments than Excel allows."""
    if not cells:
        return "0"
    if len(cells) <= SUM_ARGUMENTS:
        return f"SUM({','.join(cells)})"
    return _sum([_sum(cells[i : i + SUM_ARGUMENTS]) for i in range(0, len(cells), SUM_ARGUMENTS)])


def _flag(computed: str, expected: str) -> str:
    """1 when two amounts differ by more than the engine's tolerance (VALIDATION §3), as engine.run_checks."""
    allowance = f"{_number(engine.ABS_TOL)}+{_number(engine.REL_TOL)}*MAX(ABS({computed}),ABS({expected}))"
    return f"IF(ABS(({computed})-({expected}))>{allowance},1,0)"


RUN_ID = "run id"  # the Inputs sheet's row for the export's run id, the one cell content_hash leaves out
NOT_EXPORTED = "none: not exported by `aegis workbook`"
NOT_VALIDATED = "not run: `aegis workbook` runs the engine's checks and the D-006 benchmark"


def content_hash(path: Path, spell: Callable[[float], str] = repr) -> str:
    """The workbook's canonical hash (Codex T5): sheet names, cell coordinates, formulas and typed values, in
    order, without the run id (which differs between exports of the same model) or the file's packaging (zip
    entry times). Two exports of the same model have the same content hash, not the same bytes. `spell` writes a
    typed number that is not whole; another way than `repr` gives another hash."""
    wb = load_workbook(path)  # formulas, not cached values
    digest = hashlib.sha256()
    for ws in wb.worksheets:
        digest.update(json.dumps(["sheet", ws.title]).encode() + b"\n")
        skip = {f"B{c.row}" for c in ws["A"] if c.value == RUN_ID} if ws.title == "Inputs" else set()
        for row in ws.iter_rows():
            for cell in row:
                value = cell.value
                if value is None or cell.coordinate in skip:
                    continue
                if isinstance(value, str):
                    typed = ["f" if value.startswith("=") else "s", value]
                elif isinstance(value, bool):
                    typed = ["b", value]
                elif isinstance(value, int):
                    typed = ["i", value]
                elif isinstance(value, float):
                    typed = ["n", spell(value)]
                elif isinstance(value, datetime | date):
                    typed = ["d", value.isoformat()]
                else:
                    raise ValueError(f"{ws.title}!{cell.coordinate}: no canonical form for {value!r}")
                digest.update(json.dumps([cell.coordinate, *typed]).encode() + b"\n")
    return digest.hexdigest()


def history_rows(history: History) -> tuple[tuple[int, ...], tuple[str, ...]]:
    """The History sheet's years (every year the history holds, ascending) and lines (every standardized line it
    holds, in the catalog's order)."""
    items = load_line_items()
    held = {line for line, _ in history.values}
    unknown = held - set(items)
    if unknown:
        raise ValueError(f"lines outside the standardized catalog: {sorted(unknown)}")
    years = tuple(sorted({year for _, year in history.values} | set(history.years)))
    return years, tuple(line for line in items if line in held)


def _history_sheet(ws, history: History, names: dict[str, str]) -> dict[tuple[str, int], str]:
    """Write the History sheet (Codex U2) and return each value's cell, as a reference from another sheet."""
    items = load_line_items()
    years, lines = history_rows(history)
    columns = {year: get_column_letter(HISTORY_FIRST_YEAR_COLUMN + i) for i, year in enumerate(years)}
    ws.cell(1, 1, "Standardized history").font = TITLE
    ws.cell(1, 2, f"as of {history.as_of.isoformat()} (basis {history.basis}); {HISTORY_SIGNS}")
    for col, name in ((1, "line item"), (2, "label"), (3, "statement")):
        ws.cell(2, col, name).font = TITLE
    for year, col in columns.items():
        ws[f"{col}2"] = year
        ws[f"{col}2"].font = TITLE
    ws.cell(3, 1, PERIOD_END)
    ws.cell(3, 2, "balance-sheet date")
    ws.cell(3, 3, "BS")
    for year, col in columns.items():
        end = history.period_end.get(year)
        if end is not None:
            ws[f"{col}3"] = end.date() if isinstance(end, datetime) else end
            ws[f"{col}3"].number_format = DATE_FORMAT
    for r, statement in enumerate(SHEETS, start=4):
        ws.cell(r, 1, ACCESSION + statement)
        ws.cell(r, 2, f"the filing behind the {SHEETS[statement].lower()}")
        ws.cell(r, 3, statement)
        for year, col in columns.items():
            ws[f"{col}{r}"] = history.accession.get((statement, year), "none")
    cells = {}
    for r, line in enumerate(lines, start=4 + len(SHEETS)):
        ws.cell(r, 1, line)
        ws.cell(r, 2, names[line])
        ws.cell(r, 3, items[line].statement)
        for year, col in columns.items():
            value = history.value(line, year)
            if value is not None:
                ws[f"{col}{r}"] = value
                ws[f"{col}{r}"].number_format = HISTORY_AMOUNT
                cells[(line, year)] = f"History!{col}{r}"
    ws.column_dimensions["A"].width = 32
    ws.column_dimensions["B"].width = 50
    for col in columns.values():
        ws.column_dimensions[col].width = ACCESSION_WIDTH
    ws.protection.sheet = True  # cited facts, not assumptions: unprotect to edit (L62)
    return cells


def build_workbook(history: History, aset: AssumptionSet, schedule: DebtSchedule, path: Path,
                   authorization: Authorization | None = None, run_id: str | None = None,
                   validation: str | None = None, publication: str | None = None) -> Built:  # fmt: skip
    """Write the workbook for this set to `path`; refused exactly when the engine refuses the set. `run_id`,
    `validation` and `publication` come from `aegis workbook` (Codex T2, T4, X3); a validation starting "FAILED"
    and an unverified publication are shown in red."""
    model = engine.project(history, aset, schedule, authorization=authorization)  # raises for a refused set
    base, years = model.base_year, model.years
    base_date = history.period_end[base]
    columns = {year: get_column_letter(FIRST_YEAR_COLUMN + i) for i, year in enumerate((base, *years))}
    b, first, last = columns[base], columns[years[0]], columns[years[-1]]
    wb = Workbook()
    wb.calculation.fullCalcOnLoad = True  # no cached values are written: recalculate on open (L61)
    inputs = wb.active
    inputs.title = "Inputs"
    hws = wb.create_sheet("History")
    sheets = {name: wb.create_sheet(name) for name in ("IS", "BS", "CF")}
    dws = wb.create_sheet("Debt")
    vws = wb.create_sheet("Valve")
    bws = wb.create_sheet("Bridge") if authorization is not None else None
    checks = wb.create_sheet("Checks")
    manifest: list[FormulaCell] = []

    # Inputs: the run's identity, then every assumption by forecast year (the same columns as the statements).
    inputs["A1"] = f"Aegis Finance model workbook (M2, slice {SLICE})"
    inputs["A1"].font = TITLE
    meta = (("CIK", history.cik), ("as of", aset.as_of.isoformat()), ("scenario", aset.scenario),
            ("assumption set", aset.set_id), ("status", aset.status), ("label", aset.label),
            ("engine version", engine.ENGINE_VERSION), ("input hash", model.input_hash),
            ("interest basis", "opening (D-006); the average-balance benchmark runs in Python only"),
            ("units", "$ millions, unrounded; ratios are decimals (0.25 = 25%); rounding is display only"),
            ("edits", "an edited input makes a different, unregistered set: the id, status and hash above "
                      "describe the set as built"),
            (RUN_ID, run_id or NOT_EXPORTED), ("validation", validation or NOT_VALIDATED),
            ("publication", publication or NOT_EXPORTED),
            *((text, None) for text in COUNTS.values()))  # fmt: skip
    for i, (name, value) in enumerate(meta, start=2):
        inputs.cell(i, 1, name)
        inputs.cell(i, 2, value)
        if name == "validation" and str(value).startswith("FAILED"):  # Codex T4: visible in the workbook too
            inputs.cell(i, 2).fill = RAISED
        if name == "publication" and value not in ("verified", NOT_EXPORTED):  # Codex X3: an unverified draft
            inputs.cell(i, 2).fill = RAISED
    count_row = {key: 2 + len(meta) - len(COUNTS) + k for k, key in enumerate(COUNTS)}
    head = len(meta) + 3
    for col, name in ((1, "assumption"), (2, "label [unit]"), (3, "basis")):
        inputs.cell(head, col, name).font = TITLE
    for year in years:
        inputs[f"{columns[year]}{head}"] = year
        inputs[f"{columns[year]}{head}"].font = TITLE
    key_row = {}
    for i, item in enumerate(aset.assumptions, start=head + 1):
        inputs.cell(i, 1, item.key)
        inputs.cell(i, 2, driver_label(item.key))
        inputs.cell(i, 3, item.basis)
        key_row[item.key] = i
        for t, year in enumerate(years, start=1):
            inputs[f"{columns[year]}{i}"] = aset.value(item.key, t)
    inputs.column_dimensions["A"].width = 30
    inputs.column_dimensions["B"].width = 60

    def a(key: str, year: int) -> str:
        return f"Inputs!{columns[year]}{key_row[key]}"

    # Statement sheets: the engine's line names in column A, labels in B, the base year in C, forecast years after.
    names = labels()
    held = _history_sheet(hws, history, names)
    rows: dict[str, dict[str, int]] = {}
    for name, lines in (("IS", engine.IS_LINES), ("BS", engine.BS_LINES), ("CF", engine.CF_LINES)):
        ws = sheets[name]
        ws.cell(1, 1, SHEETS[name]).font = TITLE
        ws.cell(1, 2, SIGNS)
        for year, col in columns.items():
            ws[f"{col}1"] = year
            ws[f"{col}1"].font = TITLE
        rows[name] = {}
        for r, line in enumerate(lines, start=2):
            ws.cell(r, 1, line)
            ws.cell(r, 2, names[line])
            rows[name][line] = r
        ws.column_dimensions["A"].width = 32
        ws.column_dimensions["B"].width = 50
    IS, BS, CF = (rows[k] for k in ("IS", "BS", "CF"))

    def span(sheet: str, first: str, last: str, col: str) -> str:
        """A block of consecutive rows on one sheet, as a range."""
        order = list(rows[sheet])
        assert order.index(last) - order.index(first) == rows[sheet][last] - rows[sheet][first] > 0
        return f"{sheet}!{col}{rows[sheet][first]}:{col}{rows[sheet][last]}"

    def formula(ws, cell: str, text: str, line: str, year: int | None, number_format: str = AMOUNT) -> None:
        ws[cell] = "=" + text
        ws[cell].number_format = number_format
        manifest.append(FormulaCell(ws.title, cell, line, year))

    def linked(ws, cell: str, line: str, key: str, optional: bool) -> None:
        """A base-year input (Codex U3): a link to its History cell or, for an optional line the history lacks,
        an explicit zero, as the engine reads it."""
        if (line, base) in held:
            formula(ws, cell, held[(line, base)], key, base)
        elif optional:
            ws[cell] = 0.0
            ws[cell].number_format = AMOUNT
        else:
            history.require(line, base)  # raises: the engine refused this set already

    # Base-year inputs: the opening balance sheet as the history gives it with its reported totals (the opening
    # check compares the components with them), the base year's revenue (growth starts from it) and dividends
    # (growth starts from them).
    for line in engine.ASSETS + engine.CLAIMS:
        linked(sheets["BS"], f"{b}{BS[line]}", line, line, line in engine.OPTIONAL_BS)
    reported = {}
    for r, line in enumerate(("total_assets", "total_liabilities_and_equity"), start=len(engine.BS_LINES) + 3):
        sheets["BS"].cell(r, 1, f"reported:{line}")
        sheets["BS"].cell(r, 2, f"{names[line]}, as reported for the base year (the opening check)")
        linked(sheets["BS"], f"{b}{r}", line, f"reported:{line}", False)
        reported[line] = f"BS!{b}{r}"
    linked(sheets["IS"], f"{b}{IS['revenue']}", "revenue", "revenue", False)
    linked(sheets["CF"], f"{b}{CF['dividends']}", "dividends", "dividends", True)

    def put(sheet: str, line: str, year: int, text: str) -> None:
        formula(sheets[sheet], f"{columns[year]}{rows[sheet][line]}", text, line, year)

    prev = base
    for year in years:
        c, p = columns[year], columns[prev]

        def i(line: str, col: str = c) -> str:
            return f"IS!{col}{IS[line]}"

        def s(line: str, col: str = c) -> str:
            return f"BS!{col}{BS[line]}"

        def f(line: str, col: str = c) -> str:
            return f"CF!{col}{CF[line]}"

        # Income statement to operating income (§16.3: gross profit = revenue x margin; COGS = gross profit -
        # revenue; impairment is the three charges; operating income is the sum of the lines above it).
        put("IS", "revenue", year, f"{i('revenue', p)}*(1+{a('revenue_growth', year)})")
        put("IS", "gross_profit", year, f"{i('revenue')}*{a('gross_margin', year)}")
        put("IS", "cogs", year, f"{i('gross_profit')}-{i('revenue')}")
        put("IS", "sga", year, f"-{a('sga_pct_revenue', year)}*{i('revenue')}")
        put("IS", "restructuring", year, a("restructuring", year))
        put("IS", "impairment", year, f"-SUM({span('CF', 'impairment_goodwill', 'impairment_ppe', c)})")
        put("IS", "other_operating", year, a("other_operating", year))
        put("IS", "operating_income", year, f"SUM({span('IS', 'gross_profit', 'other_operating', c)})")
        # Working capital: year-end balance = days / 365 x revenue or COGS, or a ratio of revenue.
        put("BS", "accounts_receivable", year, f"{a('dso_days', year)}/365*{i('revenue')}")
        put("BS", "inventory", year, f"{a('dio_days', year)}/365*-{i('cogs')}")
        put("BS", "prepaid_other_current", year, f"{a('prepaid_pct_revenue', year)}*{i('revenue')}")
        put("BS", "accounts_payable", year, f"{a('dpo_days', year)}/365*-{i('cogs')}")
        put("BS", "accrued_liabilities", year, f"{a('accrued_pct_revenue', year)}*{i('revenue')}")
        # Long-lived assets (§16.4): depreciation on the opening balance, each charge on the balance it names;
        # capex is negative on the cash flow, so PP&E = opening - capex line - depreciation - charge.
        put("CF", "depreciation", year, f"{a('depreciation_rate', year)}*{s('ppe_net', p)}")
        put("CF", "amortization", year, a("amortization", year))
        for line in ("impairment_goodwill", "impairment_intangibles", "impairment_ppe"):
            put("CF", line, year, a(line, year))
        put("CF", "capex", year, f"-{a('capex_pct_revenue', year)}*{i('revenue')}")
        put("CF", "cfi", year, f("capex"))
        put("BS", "ppe_net", year, f"{s('ppe_net', p)}-{f('capex')}-{f('depreciation')}-{f('impairment_ppe')}")
        put("BS", "intangibles", year, f"{s('intangibles', p)}-{f('amortization')}-{f('impairment_intangibles')}")
        put("BS", "goodwill", year, f"{s('goodwill', p)}-{f('impairment_goodwill')}")
        for line in HELD_FLAT:
            put("BS", line, year, s(line, p))
        # Cash-flow lines that need no interest: stock comp, working-capital changes (an asset's increase is a
        # use of cash, a liability's a source), dividends.
        put("CF", "stock_comp", year, f"{a('stock_comp_pct_revenue', year)}*{i('revenue')}")
        put("CF", "change_receivables", year, f"{s('accounts_receivable', p)}-{s('accounts_receivable')}")
        put("CF", "change_inventory", year, f"{s('inventory', p)}-{s('inventory')}")
        put("CF", "change_prepaid", year, f"{s('prepaid_other_current', p)}-{s('prepaid_other_current')}")
        put("CF", "change_payables", year, f"{s('accounts_payable')}-{s('accounts_payable', p)}")
        put("CF", "change_accrued", year, f"{s('accrued_liabilities')}-{s('accrued_liabilities', p)}")
        put("CF", "dividends", year, f"{f('dividends', p)}*(1+{a('dividend_growth', year)})")
        prev = year

    # Debt (slice 5b-i, D-046; §16.5): the year-end dates, then each note's chain. A note accrues coupon x
    # principal for a full year, or to its maturity by days / days in the year; at maturity it is repaid, and
    # the share refinance_share of that year is re-issued that day at that year's coupon and tenor. The revolver's
    # draws, when it matures in the horizon, may be refinanced into a note too (5b-ii, J9): one more chain.
    dws["A1"] = "Debt"
    dws["A1"].font = TITLE
    dws["B1"] = "notes and their possible re-issues; $ millions; dates are serial dates"
    for year, col in columns.items():
        dws[f"{col}1"] = year
        dws[f"{col}1"].font = TITLE
    drow = {}
    for r, (key, text) in enumerate(DEBT_ROWS.items(), start=2):
        dws.cell(r, 1, key)
        dws.cell(r, 2, text)
        drow[key] = r
    END, NEXT, DAYS = drow["year_end"], drow["next_year_end"], drow["days"]
    dws[f"{b}{END}"] = base_date
    dws[f"{b}{END}"].number_format = DATE_FORMAT
    dws[f"{b}{drow['other_debt']}"] = schedule.other_debt
    dws[f"{b}{drow['other_debt']}"].number_format = AMOUNT
    dws[f"{b}{drow['revolver_maturity']}"] = schedule.expiry if schedule.expiry is not None else "none"
    dws[f"{b}{drow['revolver_maturity']}"].number_format = DATE_FORMAT
    expiry = f"Debt!${b}${drow['revolver_maturity']}"  # read only when the schedule has one
    prev = base
    for year in years:
        c, p = columns[year], columns[prev]
        formula(dws, f"{c}{END}", _add_years(f"${b}${END}", f"({c}$1-${b}$1)"), "year_end", year, DATE_FORMAT)
        formula(dws, f"{c}{NEXT}", _add_years(f"${b}${END}", f"({c}$1-${b}$1+1)"), "next_year_end", year,
                DATE_FORMAT)  # fmt: skip
        formula(dws, f"{c}{DAYS}", f"{c}{END}-{p}{END}", "days", year, "0")
        prev = year
    vrow = {key: r for r, key in enumerate(VALVE_ROWS, start=2)}
    vrow |= {key: r for r, key in enumerate(VALVE_WORKINGS, start=len(VALVE_ROWS) + 3)}
    totals: dict[str, dict[int, list[str]]] = {n: {y: [] for y in years} for n in ("interest", "issued", "repaid",
                                                                                    "closing", "current")}  # fmt: skip
    principals = [f"Debt!{b}{drow['other_debt']}"]  # the debt schedule's long-term debt, for the opening check
    r = max(drow.values()) + 2

    def lay_out(lid: str, kinds: tuple[str, ...]) -> dict[str, int]:
        """A link's rows: a note's, a re-issue's (with its tenor, flag and issuance) or a refinancing's."""
        nonlocal r
        row = {}
        for name in kinds:
            dws.cell(r, 1, f"{lid}:{name}")
            dws.cell(r, 2, LINK_ROWS[name])
            row[name] = r
            r += 1
        return row

    def after_note(prior: dict[str, int]):
        """A re-issue's predecessor: the link before it, re-issued at the share of the year it matures."""

        def matures(col: str) -> str:
            return f"{col}{prior['matures']}"

        def issued(col: str, year: int) -> str:
            return f"{col}{prior['matures']}*{a('refinance_share', year)}*${b}${prior['principal']}"

        return matures, f"${b}${prior['maturity']}", issued

    def write_link(lid: str, row: dict[str, int], predecessor) -> None:
        """A link's formulas. `predecessor` is None for a note itself (its inputs are already written), else the
        predecessor's matures flag by column, its maturity date and the amount issued by year."""
        M, P, C = (f"${b}${row[n]}" for n in ("maturity", "principal", "coupon"))
        if predecessor is not None:  # its share, coupon and tenor are those of the year its predecessor matures
            matured, matured_on, issued = predecessor

            def picked(key: str) -> str:
                return "+".join(f"{matured(columns[y])}*{a(key, y)}" for y in years)

            formula(dws, f"{b}{row['tenor']}", picked("refinance_tenor_years"), f"{lid}:tenor", None, "0")
            formula(dws, f"{b}{row['coupon']}", picked("refinance_coupon"), f"{lid}:coupon", None, "0.000%")
            formula(dws, f"{b}{row['principal']}", f"SUM({first}{row['issued']}:{last}{row['issued']})",
                    f"{lid}:principal", None)  # fmt: skip
            formula(dws, f"{b}{row['active']}", f"IF({P}>0,1,0)", f"{lid}:active", None, "0")
            formula(dws, f"{b}{row['maturity']}", _add_years(matured_on, f"${b}${row['tenor']}"), f"{lid}:maturity",
                    None, DATE_FORMAT)  # fmt: skip
        prev = base
        for t, year in enumerate(years, start=1):
            c, p = columns[year], columns[prev]
            start, matures = f"{c}{row['start']}", f"{c}{row['matures']}"
            cells = {}
            if predecessor is None:
                cells["start"] = f"IF({P}>0,1,0)" if t == 1 else f"{p}{row['start']}-{p}{row['matures']}"
                issued_now, accrue_new = "", "0"
            else:
                active = f"${b}${row['active']}"
                issued_now = f"+{matured(c)}*{active}"  # issued this year
                cells["start"] = "0" if t == 1 else f"{p}{row['start']}-{p}{row['matures']}+{matured(p)}*{active}"
                accrue_new = f"IF({matured(c)}*{active}=1,({c}${END}-{matured_on})/{c}${DAYS},0)"
                cells["issued"] = issued(c, year)
            cells["matures"] = f"IF(AND({start}=1,{M}<={c}${END}),1,0)"
            cells["interest"] = f"{C}*{P}*IF({start}=1,IF({matures}=1,({M}-{p}${END})/{c}${DAYS},1),{accrue_new})"
            cells["repaid"] = f"{matures}*{P}"
            cells["closing"] = f"({start}-{matures}{issued_now})*{P}"
            cells["current"] = f"IF(AND({c}{row['closing']}>0,{M}<={c}${NEXT}),{c}{row['closing']},0)"
            for name, text in cells.items():
                flag = name in ("start", "matures")
                formula(dws, f"{c}{row[name]}", text, f"{lid}:{name}", year, "0" if flag else AMOUNT)
                if name in totals:
                    totals[name][year].append(f"{c}{row[name]}")
            prev = year

    for tr in schedule.tranches:
        prior: dict[str, int] | None = None  # the previous link's rows
        for k in range(len(years) + 1):
            lid = tr.instrument_id + "/refi" * k
            row = lay_out(lid, RE_ISSUE if k else NOTE_LINK)
            if prior is None:  # the note itself: inputs from the debt schedule
                given = (("maturity", tr.maturity, DATE_FORMAT), ("principal", tr.principal, AMOUNT),
                         ("coupon", tr.coupon, "0.000%"))  # fmt: skip
                for name, value, number_format in given:
                    dws[f"{b}{row[name]}"] = value
                    dws[f"{b}{row[name]}"].number_format = number_format
                principals.append(f"Debt!{b}{row['principal']}")
            write_link(lid, row, None if prior is None else after_note(prior))
            prior = row
        r += 1
    if schedule.expiry is not None:  # the revolver's refinancing note and its re-issues (Codex R1)
        prior = None
        for k in range(1, len(years) + 1):
            lid = "revolver" + "/refi" * k
            row = lay_out(lid, REFINANCING)
            if prior is None:  # issued when the revolver matures, at the share revolver_refinance_share of its draws

                def due(col: str) -> str:
                    return f"Valve!{col}{vrow['expiring']}"

                def issued(col: str, year: int) -> str:
                    return f"Valve!{col}{vrow['refinanced']}"

                issued_on = f"${b}${drow['revolver_maturity']}"
            else:  # issued when the link before it matures, at the share refinance_share of what it repays

                def due(col: str, prior: dict[str, int] = prior) -> str:
                    return f"{col}{prior['matures']}"

                def issued(col: str, year: int, prior: dict[str, int] = prior) -> str:
                    return f"{a('refinance_share', year)}*{col}{prior['repaid']}"

                issued_on = f"${b}${prior['maturity']}"
            M, C = f"${b}${row['maturity']}", f"${b}${row['coupon']}"
            for key, name, number_format in (("refinance_tenor_years", "tenor", "0"),
                                             ("refinance_coupon", "coupon", "0.000%")):  # fmt: skip
                picked = "+".join(f"{due(columns[y])}*{a(key, y)}" for y in years)
                formula(dws, f"{b}{row[name]}", picked, f"{lid}:{name}", None, number_format)
            formula(dws, f"{b}{row['maturity']}", _add_years(issued_on, f"${b}${row['tenor']}"), f"{lid}:maturity",
                    None, DATE_FORMAT)  # fmt: skip
            prev = base
            for t, year in enumerate(years, start=1):
                c, p = columns[year], columns[prev]
                opening, matures, now = f"{c}{row['opening']}", f"{c}{row['matures']}", f"{c}{row['issued']}"
                cells = {
                    "scheduled": "0" if t == 1 else f"{p}{row['scheduled']}-{p}{row['matures']}+{due(p)}",
                    "matures": f"IF(AND({c}{row['scheduled']}=1,{M}<={c}${END}),1,0)",
                    "issued": issued(c, year),
                    "opening": "0" if t == 1 else f"{p}{row['closing']}",
                    "interest": (
                        f"{C}*({opening}*IF({matures}=1,({M}-{p}${END})/{c}${DAYS},1)"
                        f"+{now}*({c}${END}-{issued_on})/{c}${DAYS})"
                    ),
                    "repaid": f"{matures}*{opening}",
                    "closing": f"{opening}-{c}{row['repaid']}+{now}",
                    "current": f"IF(AND({c}{row['closing']}>0,{M}<={c}${NEXT}),{c}{row['closing']},0)",
                }
                for name, text in cells.items():
                    flag = name in ("scheduled", "matures")
                    formula(dws, f"{c}{row[name]}", text, f"{lid}:{name}", year, "0" if flag else AMOUNT)
                    if name in totals:
                        totals[name][year].append(f"{c}{row[name]}")
                prev = year
            prior = row
        r += 1
    for name, by_year in totals.items():
        for year, cells in by_year.items():
            formula(dws, f"{columns[year]}{drow['notes:' + name]}", _sum(cells), f"notes:{name}", year)
    dws.column_dimensions["A"].width = 34
    dws.column_dimensions["B"].width = 50
    for year in years:
        c = columns[year]
        put("IS", "interest_expense_notes", year, f"-Debt!{c}{drow['notes:interest']}")
        put("CF", "ltd_issued", year, f"Debt!{c}{drow['notes:issued']}")
        put("CF", "ltd_repaid", year, f"-Debt!{c}{drow['notes:repaid']}")
        put("BS", "current_ltd", year, f"Debt!{c}{drow['notes:current']}")
        put("BS", "long_term_debt", year, f"Debt!{c}{drow['notes:closing']}-Debt!{c}{drow['notes:current']}"
                                          f"+Debt!${b}${drow['other_debt']}")  # fmt: skip

    # Valve (5b-ii, D-047; §16.17, J5, J9, D-042): on the revolver's maturity date its draws fall due, except a
    # share refinanced as a note, and commercial paper falls due, except a share rolled over; each accrues to that
    # date on what falls due. Bank borrowings fall due at the year end, except a share rolled over. At the year end
    # cash below the minimum draws the revolver, up to the capacity left after the commercial paper it backstops,
    # and cash above the minimum repays draws only. The capacity is none on or after the maturity.
    vws["A1"] = "Valve"
    vws["A1"].font = TITLE
    vws["B1"] = "short-term debt and the year-end step; $ millions"
    for year, col in columns.items():
        vws[f"{col}1"] = year
        vws[f"{col}1"].font = TITLE
    for key, text in (VALVE_ROWS | VALVE_WORKINGS).items():
        vws.cell(vrow[key], 1, key)
        vws.cell(vrow[key], 2, text)
    vws.cell(len(VALVE_ROWS) + 2, 1, "workings").font = TITLE
    for line, value in (("revolver_closing", schedule.revolver_opening), ("cp_closing", schedule.cp_opening),
                        ("bank_closing", schedule.bank_opening), ("capacity", schedule.capacity)):  # fmt: skip
        vws[f"{b}{vrow[line]}"] = value
        vws[f"{b}{vrow[line]}"].number_format = AMOUNT
    dated = schedule.expiry is not None  # without a maturity date the revolver never matures (D-033)
    prev = base
    for year in years:
        c, p = columns[year], columns[prev]

        def v(line: str, col: str = c) -> str:
            return f"{col}{vrow[line]}"

        end, end_prev, days = f"Debt!{c}${END}", f"Debt!{p}${END}", f"Debt!{c}${DAYS}"
        cash_open, cash_before, floor = f"BS!{p}{BS['cash']}", v("cash_before_valve"), v("min_cash")
        operating = f"CF!{c}{CF['cfo']}+CF!{c}{CF['cfi']}"
        cells = {
            "revolver_opening": v("revolver_closing", p),
            "cp_opening": v("cp_closing", p),
            "bank_opening": v("bank_closing", p),
            "expiring": f"IF(AND({expiry}>{end_prev},{expiry}<={end}),1,0)" if dated else "0",
            "to_expiry": f"IF({v('expiring')}=1,({expiry}-{end_prev})/{days},1)" if dated else "1",
            "revolver:due": f"{v('expiring')}*{v('revolver_opening')}",
            "commercial_paper:due": f"{v('expiring')}*(1-{a('cp_rollover_after_expiry', year)})*{v('cp_opening')}",
            "revolver:mid": f"{v('revolver_opening')}-{v('revolver:due')}",
            "commercial_paper:mid": f"{v('cp_opening')}-{v('commercial_paper:due')}",
            "revolver:weighted": f"{v('revolver_opening')}*{v('to_expiry')}+{v('revolver:mid')}*(1-{v('to_expiry')})",
            "commercial_paper:weighted": (
                f"{v('cp_opening')}*{v('to_expiry')}+{v('commercial_paper:mid')}*(1-{v('to_expiry')})"
            ),
            "revolver:interest": f"{a('valve_rate', year)}*{v('revolver:weighted')}",
            "commercial_paper:interest": f"{a('cp_rate', year)}*{v('commercial_paper:weighted')}",
            "bank_borrowings:interest": f"{a('bank_rate', year)}*{v('bank_opening')}",
            "due_at_expiry": f"{v('revolver:due')}+{v('commercial_paper:due')}",
            "bank_due": f"(1-{a('bank_rollover_share', year)})*{v('bank_opening')}",
            "capacity": f"IF({end}>={expiry},0,${b}${vrow['capacity']})" if dated else f"${b}${vrow['capacity']}",
            "available": f"MAX(0,{v('capacity')}-{v('revolver:mid')}-{v('commercial_paper:mid')})",
            "refinanced": f"{a('revolver_refinance_share', year)}*{v('revolver:due')}",
            # Scheduled debt is paid before the year-end step (the cash-flow lines carry their signs).
            "cash_before_valve": (
                f"{cash_open}+{operating}+CF!{c}{CF['ltd_issued']}+CF!{c}{CF['ltd_repaid']}"
                f"-{v('due_at_expiry')}-{v('bank_due')}+CF!{c}{CF['dividends']}"
                f"+CF!{c}{CF['buybacks']}"
            ),
            "min_cash": a("min_cash", year),
            "draw": f"IF({cash_before}<{floor},MIN({floor}-{cash_before},{v('available')}),0)",
            "repay_revolver": f"IF({cash_before}>{floor},MIN({cash_before}-{floor},{v('revolver:mid')}),0)",
            "revolver_closing": f"{v('revolver:mid')}+{v('draw')}-{v('repay_revolver')}",
            "cp_closing": v("commercial_paper:mid"),
            "bank_closing": f"{v('bank_opening')}-{v('bank_due')}",
            "revolver:paid": f"{v('revolver:due')}+{v('repay_revolver')}",
            "undrawn_committed": f"MAX(0,{v('capacity')}-{v('revolver_closing')}-{v('cp_closing')})",
            "liquidity": f"BS!{c}{BS['cash']}+{v('undrawn_committed')}",
            "principal_due_gross": (
                f"Debt!{c}{drow['notes:repaid']}+{v('expiring')}*({v('revolver_opening')}"
                f"+{v('cp_opening')})+{v('bank_opening')}"
            ),
            "refinanced_or_rolled": (
                f"Debt!{c}{drow['notes:issued']}+{v('expiring')}*({v('cp_opening')}"
                f"-{v('commercial_paper:due')})+{v('bank_opening')}-{v('bank_due')}"
            ),
            # Notes not re-issued, short-term debt due at the maturity and not refinanced, bank borrowings due.
            "debt_due": (
                f"Debt!{c}{drow['notes:repaid']}-(Debt!{c}{drow['notes:issued']}-{v('refinanced')})"
                f"+{v('due_at_expiry')}-{v('refinanced')}+{v('bank_due')}"
            ),
            "resources": f"{cash_open}+{operating}+{v('available')}",
            "debt_service_shortfall": f"MAX(0,{v('debt_due')}-MAX(0,{v('resources')}))",
            "min_cash_shortfall": f"MAX(0,{floor}-BS!{c}{BS['cash']})",
            "funding_gap": f"MAX(0,-BS!{c}{BS['cash']})",
        }
        for line, text in cells.items():
            number_format = {"expiring": "0", "to_expiry": "0.0000"}.get(line, AMOUNT)
            formula(vws, v(line), text, line, year, number_format)
        prev = year
    vws.column_dimensions["A"].width = 30
    vws.column_dimensions["B"].width = 60

    # The repurchase bridge (5c, D-048; METHODOLOGY §16.18): the cited facts and the engine's mode as protected
    # inputs (Codex S3, S5), then authorization.plan as formulas. Disclosed program repurchases are taken first
    # from the cited programs approved by their date, then the rest from every program that counts, cited ones in
    # their effective sequence and then the assumed ones by year (two waterfalls, Codex S2). A take is
    # MIN(left in the program, what is still to cover after the programs before it).
    brow: dict[str, int] = {}
    if bws is not None:
        auth = authorization
        bws["A1"] = "Bridge"
        bws["A1"].font = TITLE
        bws["B1"] = ("the repurchase authorization bridge (K4, L5, N2): cited facts and the engine's mode (protected "
                     "inputs), then the plan as formulas; $ millions; dates are serial dates")  # fmt: skip
        for year, col in columns.items():
            bws[f"{col}1"] = year
            bws[f"{col}1"].font = TITLE
        nxt = 2

        def add(key: str, text: str, value=None, number_format: str | None = None) -> int:
            nonlocal nxt
            bws.cell(nxt, 1, key)
            bws.cell(nxt, 2, text)
            if value is not None:
                bws[f"{b}{nxt}"] = value
                bws[f"{b}{nxt}"].number_format = number_format or AMOUNT
            brow[key] = nxt
            nxt += 1
            return nxt - 1

        def heading(title: str, text: str) -> None:
            nonlocal nxt
            nxt += 1
            bws.cell(nxt, 1, title).font = TITLE
            bws.cell(nxt, 2, text)
            nxt += 1

        for name, value in (("fingerprint", auth.fingerprint()), ("base source", auth.base_source),
                            ("history source", auth.history_source),
                            ("protection", "the cited facts are validated in Python when the bridge is loaded "
                                           "(D-043); this sheet is protected, without a password, against "
                                           "accidental edits; repurchase assumptions are edited on the Inputs "
                                           "sheet")):  # fmt: skip
            bws.cell(nxt, 1, name)
            bws.cell(nxt, 2, value)
            nxt += 1
        add("mechanical", "the engine's mode, resolved from the scenario: 1 = mechanical (repurchases below the floors "
                          "or above the authorizations are cut), 0 = refused (L5); locked (Codex S3)",
            int(bridge.is_mechanical(aset)), "0")  # fmt: skip
        mode = f"${b}${brow['mechanical']}"
        heading("cited programs", "the effective sequence, earliest first: source facts (D-043)")
        for prog in auth.programs:
            when = "remaining at the base date" if prog.approved is None else f"authorized {prog.approved.isoformat()}"
            add(f"amount:{prog.name}", f"{prog.name}: {when} ($m; {prog.accession})", prog.amount)
            add(f"rounding:{prog.name}", f"{prog.name}: printed rounding ($m)", prog.rounding)
            add(f"approved:{prog.name}", f"{prog.name}: approved (one remaining at the base date shows the base date)",
                prog.approved or base_date, DATE_FORMAT)  # fmt: skip
        heading("known repurchases", "disclosed year to date in each forecast year (floors, N3): source facts; "
                                     "zeros and 'none' where nothing is disclosed")  # fmt: skip
        known_rows = {"known:program": "program repurchases disclosed ($m)",
                      "known:offset": "offset repurchases disclosed ($m)",
                      "known:through": "the date they run to", "known:rounding": "printed rounding of the program "
                      "row ($m)", "known:source": "accession"}  # fmt: skip
        for key, text in known_rows.items():
            add(key, text)
        for t, year in enumerate(years, start=1):
            known, c = auth.known_in(t), columns[year]
            values = {"known:program": known.program, "known:offset": known.offset, "known:through": known.through,
                      "known:rounding": known.rounding, "known:source": known.source} if known else {
                      "known:program": 0.0, "known:offset": 0.0, "known:through": "none", "known:rounding": 0.0,
                      "known:source": "none"}  # fmt: skip
            for key, value in values.items():
                bws[f"{c}{brow[key]}"] = value
                bws[f"{c}{brow[key]}"].number_format = DATE_FORMAT if key == "known:through" else AMOUNT
        heading("plan", "authorization.plan as formulas: the cash flow's repurchases are program + offset")
        for key, text in BRIDGE_PLAN.items():
            add(key, text)
        add("refused", "1 = the engine would refuse this year's repurchases (the Checks sheet's bridge rows; Codex S3)")
        heading("workings", "")
        for key, text in BRIDGE_WORKINGS.items():
            add(key, text)
        cited = [prog.name for prog in auth.programs]
        assumed = {year: f"assumed FY{auth.base_date.year + t}" for t, year in enumerate(years, start=1)}
        everyone = cited + list(assumed.values())

        def bkey(kind: str, name: str) -> str:
            """A program's row: its year-end balance has the engine's plan row name (authorization.REMAINING)."""
            return bridge.REMAINING + name if kind == "remaining" else f"{kind}:{name}"

        for kind in BRIDGE_CITED:
            nxt += 1
            for name in everyone if kind in BRIDGE_ASSUMED else cited:
                add(bkey(kind, name), f"{name}: {BRIDGE_KINDS[kind]}")

        def block(kind: str, upto: int, col: str) -> str:
            """The rows of `kind` for the first `upto` programs, as a range (programs before one)."""
            group = everyone if kind in BRIDGE_ASSUMED else cited
            rows_ = [brow[bkey(kind, n)] for n in group[:upto]]
            return f"{col}{rows_[0]}:{col}{rows_[-1]}"

        def waterfall(kind: str, i: int, amount: str, col: str) -> str:
            name = (everyone if kind != "eligible_balance" else cited)[i]
            have = f"{col}{brow[f'{kind}:{name}']}"
            return (
                f"MIN({have},MAX(0,{amount}))" if i == 0 else f"MIN({have},MAX(0,{amount}-SUM({block(kind, i, col)})))"
            )

        def bput(key: str, year: int, text: str, number_format: str = AMOUNT) -> None:
            formula(bws, f"{columns[year]}{brow[key]}", text, key, year, number_format)

        tol = _number(bridge.TOL)
        prev = base
        for year in years:
            c, p = columns[year], columns[prev]

            def x(key: str, col: str = c) -> str:
                return f"{col}{brow[key]}"

            want_p, want_o = a("buybacks_program", year), a("buybacks_offset", year)
            known_p, known_o, through = x("known:program"), x("known:offset"), x("known:through")
            end, end_prev = f"Debt!{c}${END}", f"Debt!{p}${END}"
            first_year = year == years[0]
            for name in everyone:
                if name in cited:
                    approved, amount = f"${b}${brow['approved:' + name]}", f"${b}${brow['amount:' + name]}"
                    bput(f"opens:{name}", year, f"IF({approved}<={end},1,0)" if first_year else
                         f"IF(AND({approved}>{end_prev},{approved}<={end}),1,0)", "0")  # fmt: skip
                else:
                    own = next(y for y, n in assumed.items() if n == name)
                    amount = a("buyback_new_authorization", own)
                    bput(f"opens:{name}", year, f"IF({amount}>{tol},1,0)" if year == own else "0", "0")
                opened = x(f"opens:{name}")
                bput(f"counted:{name}", year, opened if first_year else f"{x(f'counted:{name}', p)}+{opened}", "0")
                carried = "" if first_year else f"{x(bridge.REMAINING + name, p)}+"
                bput(f"balance_open:{name}", year, f"{carried}{opened}*{amount}")
            for i, name in enumerate(cited):
                approved, rounding = f"${b}${brow['approved:' + name]}", f"${b}${brow['rounding:' + name]}"
                bput(f"eligible:{name}", year, f"IF({known_p}>{tol},IF(AND({x(f'counted:{name}')}=1,{approved}<="
                                               f"{through}),1,0),0)", "0")  # fmt: skip
                bput(f"eligible_balance:{name}", year, f"{x(f'eligible:{name}')}*{x(f'balance_open:{name}')}")
                bput(f"eligible_rounding:{name}", year, f"{x(f'eligible:{name}')}*{rounding}")
                bput(f"take_known:{name}", year, waterfall("eligible_balance", i, x("known:taken"), c))
            for i, name in enumerate(everyone):
                if name in cited:
                    bput(f"balance_mid:{name}", year, f"{x(f'balance_open:{name}')}-{x(f'take_known:{name}')}")
                else:
                    bput(f"balance_mid:{name}", year, x(f"balance_open:{name}"))
                bput(f"take:{name}", year, waterfall("balance_mid", i, x("program_implied"), c))
                bput(bridge.REMAINING + name, year, f"{x(f'balance_mid:{name}')}-{x(f'take:{name}')}")
            n, m = len(cited), len(everyone)
            bput("known:taken", year, f"IF({known_p}>{tol},{known_p},0)")
            bput("cover", year, f"SUM({block('eligible_balance', n, c)})")
            bput("cover_rounding", year, f"SUM({block('eligible_rounding', n, c)})")
            bput("left", year, f"SUM({block('balance_mid', m, c)})")
            bput("incremental", year, f"MAX({want_p},{known_p})-{known_p}")
            added = "".join(f"+IF(${b}${brow['approved:' + name]}>Debt!${b}${END},{x(f'opens:{name}')}"
                            f"*${b}${brow['amount:' + name]},0)" for name in cited)  # fmt: skip
            plan = {
                "program_assumed": want_p,
                "offset_assumed": want_o,
                "program_known": known_p,
                "offset_known": known_o,
                "authorization_added": f"IF({a('buyback_new_authorization', year)}>{tol},"
                f"{a('buyback_new_authorization', year)},0){added}",  # O10, D-056
                "budget_open": f"SUM({block('balance_open', m, c)})",
                "program_implied": f"MIN({x('incremental')},{x('left')})",
                "offset_implied": f"{x('offset')}-{known_o}",
                "program": f"{known_p}+{x('program_implied')}",
                "offset": f"MAX({want_o},{known_o})",
                "program_cut": f"{x('incremental')}-{x('program_implied')}",
                "budget_close": f"SUM({block('remaining', m, c)})",
            }
            for key, text in plan.items():
                bput(key, year, text)
            prev = year
        bws.column_dimensions["A"].width = 30
        bws.column_dimensions["B"].width = 70
        bws.protection.sheet = True  # no password: a guard against accidental edits (Codex S3, S5; L62)

    # The rest of the statements (5b-ii, §16.17): interest, tax (the effective rate on pre-tax income; a loss gets
    # the loss benefit rate, none by default), net income, the cash-flow subtotals, cash and equity.
    prev = base
    for year in years:
        c, p = columns[year], columns[prev]

        def i(line: str, col: str = c) -> str:
            return f"IS!{col}{IS[line]}"

        def s(line: str, col: str = c) -> str:
            return f"BS!{col}{BS[line]}"

        def f(line: str, col: str = c) -> str:
            return f"CF!{col}{CF[line]}"

        def v(line: str, col: str = c) -> str:
            return f"Valve!{col}{vrow[line]}"

        put("IS", "interest_expense_short_term", year,
            f"-SUM({v('revolver:interest')}:{c}{vrow['bank_borrowings:interest']})")  # fmt: skip
        put("IS", "interest_income_cash", year, f"{a('cash_rate', year)}*{s('cash', p)}")
        put("IS", "interest_net", year, f"SUM({span('IS', 'interest_expense_notes', 'interest_income_cash', c)})")
        put("IS", "other_nonoperating", year, a("other_nonoperating", year))
        put("IS", "pretax_income", year, f"{i('operating_income')}+{i('interest_net')}+{i('other_nonoperating')}")
        pretax = i("pretax_income")
        put("IS", "income_tax", year,
            f"-IF({pretax}>=0,{a('tax_rate', year)},{a('loss_tax_benefit_rate', year)})*{pretax}")  # fmt: skip
        put("IS", "net_income", year, f"{pretax}+{i('income_tax')}")
        put("CF", "net_income", year, i("net_income"))
        put("CF", "cfo", year, f"SUM({span('CF', 'net_income', 'change_accrued', c)})")
        put("CF", "short_term_net", year, f"{v('draw')}-{v('repay_revolver')}-{v('due_at_expiry')}-{v('bank_due')}")
        if brow:
            program, offset = (f"Bridge!{c}{brow[key]}" for key in ("program", "offset"))
        else:
            program, offset = a("buybacks_program", year), a("buybacks_offset", year)
        put("CF", "buybacks", year, f"-({program}+{offset})")
        put("CF", "cff", year, f"SUM({span('CF', 'ltd_issued', 'buybacks', c)})")
        put("CF", "net_change_cash", year, f"{f('cfo')}+{f('cfi')}+{f('cff')}")
        put("CF", "cash_begin", year, s("cash", p))
        put("CF", "cash_end", year, f"{f('cash_begin')}+{f('net_change_cash')}")
        put("BS", "cash", year, f("cash_end"))
        put("BS", "short_term_debt", year, f"SUM({v('revolver_closing')}:{c}{vrow['bank_closing']})")
        put("BS", "total_equity", year, f"{s('total_equity', p)}+{f('net_income')}+{f('dividends')}+{f('buybacks')}"
                                        f"+{f('stock_comp')}")  # fmt: skip
        prev = year
    for year in (base, *years):  # the totals, in the base year too
        c = columns[year]
        put("BS", "total_current_assets", year, f"SUM({span('BS', 'cash', 'prepaid_other_current', c)})")
        put("BS", "total_assets", year,
            f"BS!{c}{BS['total_current_assets']}+SUM({span('BS', 'ppe_net', 'deferred_tax_assets', c)})")  # fmt: skip
        put("BS", "total_current_liabilities", year, f"SUM({span('BS', 'accounts_payable', 'current_ltd', c)})")
        put(
            "BS",
            "total_liabilities",
            year,
            f"BS!{c}{BS['total_current_liabilities']}"
            f"+SUM({span('BS', 'long_term_debt', 'deferred_tax_liabilities', c)})",
        )
        put("BS", "total_liabilities_and_equity", year, f"BS!{c}{BS['total_liabilities']}+BS!{c}{BS['total_equity']}")

    # Checks (D-045 P7; Codex R3): 1 where the engine would refuse the inputs, by year, and for the opening
    # balance sheet and debt schedule; then the engine's 19 checks, recomputed from the workbook's own values.
    checks["A1"] = "Checks"
    checks["A1"].font = TITLE
    checks["B1"] = "1 = a flag: an input the engine would refuse, or one of the engine's checks failing"
    for year in years:
        checks[f"{columns[year]}1"] = year
        checks[f"{columns[year]}1"].font = TITLE

    def section(row: int, title: str, text: str) -> None:
        checks.cell(row, 1, title).font = TITLE
        checks.cell(row, 2, text)

    def by_year(row: int, line: str, text: str, test) -> None:
        """One flag per forecast year: `test(year, column, prior column)` is the condition that raises it."""
        checks.cell(row, 1, line)
        checks.cell(row, 2, text)
        prev = base
        for year in years:
            formula(checks, f"{columns[year]}{row}", test(year, columns[year], columns[prev]), line, year, "0")
            prev = year

    section(
        2,
        "invalid inputs",
        "the engine refuses these inputs: a driver outside its bounds when the set is "
        "built (assumptions.KEYS), a balance below zero when it is projected (J4, K2), repurchases the bridge "
        "refuses (L5, N2)",
    )
    r = first_input = 3
    for item in aset.assumptions:
        spec = KEYS[item.key]
        low, high = math.isfinite(spec.low), math.isfinite(spec.high)
        if not (low or high):
            continue
        bounds = (f"within [{spec.low:g}, {spec.high:g}]" if low and high else
                  f"at least {spec.low:g}" if low else f"at most {spec.high:g}")  # fmt: skip

        def outside(year: int, c: str, p: str, key: str = item.key, low: bool = low, high: bool = high) -> str:
            x, spec = a(key, year), KEYS[key]
            tests = [f"{x}<{_number(spec.low)}"] * low + [f"{x}>{_number(spec.high)}"] * high
            return f"IF({tests[0] if len(tests) == 1 else 'OR(' + ','.join(tests) + ')'},1,0)"

        by_year(r, f"bounds:{item.key}", f"{item.key} {bounds} {UNITS[spec.unit]}", outside)
        r += 1
    for line in FLOORED:

        def below(year: int, c: str, p: str, line: str = line) -> str:
            closing, opening = f"BS!{c}{BS[line]}", f"BS!{p}{BS[line]}"
            allowance = f"{_number(engine.ABS_TOL)}+{_number(engine.REL_TOL)}*MAX(ABS({opening}),ABS({closing}))"
            return f"IF({closing}<-({allowance}),1,0)"

        by_year(r, f"floor:{line}", f"{names[line]} not below zero (J4, K2)", below)
        r += 1

    def fractional(year: int, c: str, p: str) -> str:  # a tenor must be whole (D-046, Codex Q3)
        x = a("refinance_tenor_years", year)
        return f"IF({x}<>INT({x}),1,0)"

    by_year(r, "whole:refinance_tenor_years", "refinance_tenor_years a whole number of years", fractional)
    r += 1
    bridge_row = {}
    if brow:  # the engine refuses these years (authorization.plan); the formulas still show capped amounts (S3)

        def refusal(year: int, c: str, p: str, kind: str = "") -> str:
            x = {k: f"Bridge!{c}{brow[k]}" for k in ("program_known", "offset_known", "program_assumed",
                                                       "offset_assumed", "incremental", "left", "cover",
                                                       "cover_rounding", "known:rounding")}  # fmt: skip
            tol, mode = _number(bridge.TOL), f"Bridge!${b}${brow['mechanical']}"
            if kind == "bridge:floor":
                return (
                    f"IF(AND({mode}=0,OR({x['program_assumed']}<{x['program_known']}-{tol},"
                    f"{x['offset_assumed']}<{x['offset_known']}-{tol})),1,0)"
                )
            if kind == "bridge:cap":
                return f"IF(AND({mode}=0,{x['incremental']}>{x['left']}+{tol}),1,0)"
            return (
                f"IF(AND({x['program_known']}>{tol},{x['program_known']}>{x['cover']}+{x['known:rounding']}"
                f"+{x['cover_rounding']}+{tol}),1,0)"
            )

        texts = {"bridge:floor": "repurchases assumed not below those disclosed, unless the set is mechanical (L5)",
                 "bridge:cap": "program repurchases within the authorizations left, unless the set is mechanical "
                               "(L5)",
                 "bridge:approval": "disclosed program repurchases within the programs approved by their date, in "
                                    "every set (N2)"}  # fmt: skip
        for kind in BRIDGE_FLAGS:

            def test(year: int, c: str, p: str, kind: str = kind) -> str:
                return refusal(year, c, p, kind)

            by_year(r, kind, texts[kind], test)
            bridge_row[kind] = r
            r += 1
    last_input = r - 1
    r += 1
    section(r, "opening", "the opening balance sheet and debt schedule, as the engine requires them (base year)")
    r += 1
    first_open = r
    tiers = f"SUM(Valve!{b}{vrow['revolver_closing']}:{b}{vrow['bank_closing']})"
    ob = {line: f"BS!{b}{BS[line]}" for line in engine.BS_LINES}
    rev, cp, bank, cap = (f"Valve!{b}{vrow[k]}" for k in ("revolver_closing", "cp_closing", "bank_closing", "capacity"))
    opening = {
        "opening:assets_foot": ("the assets foot to the reported total", _flag(ob["total_assets"],
                                                                              reported["total_assets"])),
        "opening:claims_foot": ("the liabilities and equity foot to the reported total",
                                _flag(ob["total_liabilities_and_equity"], reported["total_liabilities_and_equity"])),
        "opening:balance": ("the opening balance sheet balances", _flag(ob["total_assets"],
                                                                        ob["total_liabilities_and_equity"])),
        "opening:long_term_debt": ("the notes and other debt equal the current and long-term debt (to $1)",
                                   f"IF(ABS({ob['current_ltd']}+{ob['long_term_debt']}-{_sum(principals)})>1E-06,1,0)"),
        "opening:short_term_debt": ("the three tiers equal the short-term debt (to $1)",
                                    f"IF(ABS({ob['short_term_debt']}-{tiers})>1E-06,1,0)"),
        "opening:schedule": ("no tier or commitment below zero", f"IF(OR({rev}<0,{cp}<0,{bank}<0,{cap}<0),1,0)"),
    }  # fmt: skip
    if dated:
        opening["opening:facility_ended"] = ("no revolver draws or commercial paper once the revolver has ended",
                                             f"IF(AND({expiry}<=Debt!{b}{END},OR({rev}<>0,{cp}<>0)),1,0)")  # fmt: skip
    if brow:
        mode = f"Bridge!{b}{brow['mechanical']}"
        opening["opening:bridge_mode"] = (
            "the bridge's mode is 1 (mechanical) or 0",
            f"IF(AND({mode}<>0,{mode}<>1),1,0)",
        )
    for line, (text, test) in opening.items():
        checks.cell(r, 1, line)
        checks.cell(r, 2, text)
        formula(checks, f"{b}{r}", test, line, base, "0")
        r += 1
    last_open = r - 1
    r += 1
    section(r, "integrity", "the engine's checks (engine.run_checks), recomputed from the workbook's values")
    r += 1
    first_check = r

    def tests(year: int, c: str, p: str) -> dict[str, tuple[str, str]]:
        def s(line: str, col: str = c) -> str:
            return f"BS!{col}{BS[line]}"

        def f(line: str) -> str:
            return f"CF!{c}{CF[line]}"

        def v(line: str) -> str:
            return f"Valve!{c}{vrow[line]}"

        cash, floor = s("cash"), v("min_cash")
        undrawn = f"MAX(0,{v('capacity')}-{v('revolver_closing')}-{v('cp_closing')})"
        tol = f"{_number(engine.ABS_TOL)}+{_number(engine.REL_TOL)}*MAX(ABS({cash}),ABS({floor}))"
        due = f"-{f('ltd_repaid')}-{f('ltd_issued')}+{v('due_at_expiry')}+{v('bank_due')}"
        wc = f"SUM({span('CF', 'change_receivables', 'change_accrued', c)})"
        debt = ("short_term_debt", "current_ltd", "long_term_debt")
        balances = (
            f"{s('accounts_receivable', p)}-{s('accounts_receivable')}+{s('inventory', p)}-{s('inventory')}"
            f"+{s('prepaid_other_current', p)}-{s('prepaid_other_current')}+{s('accounts_payable')}"
            f"-{s('accounts_payable', p)}+{s('accrued_liabilities')}-{s('accrued_liabilities', p)}"
        )
        negative = "+".join(f"MAX(0,-{v(k)})" for k in ("revolver_closing", "cp_closing", "bank_closing"))
        return {
            "bs_identity": (s("total_assets"), s("total_liabilities_and_equity")),
            "cf_internal": (f("net_change_cash"), f"{f('cfo')}+{f('cfi')}+{f('cff')}"),
            "cash_rollforward": (cash, f"{s('cash', p)}+{f('net_change_cash')}"),
            "ppe_rollforward": (
                s("ppe_net"),
                f"{s('ppe_net', p)}-{f('capex')}-{f('depreciation')}-{f('impairment_ppe')}",
            ),
            "intangibles_rollforward": (
                s("intangibles"),
                f"{s('intangibles', p)}-{f('amortization')}-{f('impairment_intangibles')}",
            ),
            "goodwill_rollforward": (s("goodwill"), f"{s('goodwill', p)}-{f('impairment_goodwill')}"),
            "equity_rollforward": (
                s("total_equity"),
                f"{s('total_equity', p)}+{f('net_income')}+{f('dividends')}+{f('buybacks')}+{f('stock_comp')}",
            ),
            "debt_rollforward": (
                "+".join(s(k) for k in debt),
                "+".join(s(k, p) for k in debt) + f"+{f('ltd_issued')}+{f('ltd_repaid')}+{f('short_term_net')}",
            ),
            "nwc_link": (wc, balances),
            "ni_to_cfo": (
                f("cfo"),
                f"{f('net_income')}+{f('depreciation')}+{f('amortization')}"
                f"+SUM({span('CF', 'impairment_goodwill', 'impairment_ppe', c)})+{f('stock_comp')}"
                f"+{wc}",
            ),
            "short_term_tiers": (
                s("short_term_debt"),
                f"{v('revolver_closing')}+{v('cp_closing')}+{v('bank_closing')}",
            ),
            "draws_within_capacity": (f"{negative}+MAX(0,{v('draw')}-{v('available')})", "0"),
            "liquidity_reported": (v("liquidity"), f"{cash}+{undrawn}"),
            "revolver_used_before_shortfall": (
                f"IF(AND({cash}<{floor}-({tol}),{undrawn}>{tol}),MIN({floor}-{cash},{undrawn}),0)",
                "0",
            ),
            "draws_repaid_from_surplus": (
                f"IF(AND({cash}>{floor}+{tol},{v('revolver_closing')}>{tol}),"
                f"MIN({cash}-{floor},{v('revolver_closing')}),0)",
                "0",
            ),
            "funding_gap_reported": (v("funding_gap"), f"MAX(0,-{cash})"),
            "debt_due_reported": (v("debt_due"), due),
            "principal_due_split": (f"{v('principal_due_gross')}-{v('refinanced_or_rolled')}", v("debt_due")),
            "debt_service_shortfall_reported": (
                v("debt_service_shortfall"),
                f"MAX(0,{due}-MAX(0,{f('cash_begin')}+{f('cfo')}+{f('cfi')}+{v('available')}))",
            ),
        }

    for name in INTEGRITY:

        def failed(year: int, c: str, p: str, name: str = name) -> str:
            return _flag(*tests(year, c, p)[name])

        by_year(r, f"check:{name}", f"engine check {name}", failed)
        r += 1
    last_check = r - 1
    r += 1
    sums = {"invalid_inputs": f"SUM({first}{first_input}:{last}{last_input})+SUM({b}{first_open}:{b}{last_open})",
            "integrity_failures": f"SUM({first}{first_check}:{last}{last_check})"}  # fmt: skip
    total_row = {key: r + k for k, key in enumerate(("invalid_inputs", "integrity_failures", "flags"))}
    sums["flags"] = f"{b}{total_row['invalid_inputs']}+{b}{total_row['integrity_failures']}"
    explain = {"invalid_inputs": "inputs the engine would refuse", "integrity_failures": "engine checks failing",
               "flags": "flags raised: 0 means the engine accepts these inputs and its checks pass"}  # fmt: skip
    red = CellIsRule(operator="greaterThan", formula=["0"], fill=RAISED)
    for key, row in total_row.items():
        checks.cell(row, 1, key).font = TITLE
        checks.cell(row, 2, explain[key])
        formula(checks, f"{b}{row}", sums[key], key, None, "0")
        checks.conditional_formatting.add(f"{b}{row}", red)
    for key in COUNTS:  # the Inputs sheet shows each count beside the run's identity
        formula(inputs, f"B{count_row[key]}", f"Checks!{b}{total_row[key]}", key, None, "0")
        inputs.conditional_formatting.add(f"B{count_row[key]}", red)
    inputs.cell(count_row["flags"], 3, "0: the engine accepts these inputs and its checks pass; see the Checks sheet")
    for block in (f"{first}{first_input}:{last}{last_input}", f"{b}{first_open}:{b}{last_open}",
                  f"{first}{first_check}:{last}{last_check}"):  # fmt: skip
        checks.conditional_formatting.add(block, red)
    if brow:
        for year in years:
            c = columns[year]
            refused = ",".join(f"Checks!{c}{bridge_row[k]}" for k in BRIDGE_FLAGS)
            formula(bws, f"{c}{brow['refused']}", f"MAX({refused})", "refused", year, "0")
            bws.conditional_formatting.add(f"{c}{brow['refused']}", red)
    checks.column_dimensions["A"].width = 34
    checks.column_dimensions["B"].width = 60
    for sheet in wb.worksheets:
        if sheet is not hws:
            for column in range(FIRST_YEAR_COLUMN, sheet.max_column + 1):
                sheet.column_dimensions[get_column_letter(column)].width = YEAR_WIDTH
    inputs.column_dimensions["C"].width = 34  # each input's basis, a text

    # The manifest: every formula cell, as a sheet in the workbook and in the result.
    ws = wb.create_sheet("Manifest")
    for col, name in enumerate(("sheet", "cell", "line", "fiscal_year"), start=1):
        ws.cell(1, col, name).font = TITLE
    for r, m in enumerate(manifest, start=2):
        for col, value in enumerate((m.sheet, m.cell, m.line, m.fiscal_year), start=1):
            ws.cell(r, col, value)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return Built(path, tuple(manifest), model.input_hash)
