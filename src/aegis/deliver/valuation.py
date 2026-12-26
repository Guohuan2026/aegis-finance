"""The draft valuation report (M3 increment 10, slice 10c; D-116, D-120).

Every figure is a typed reference to a logged result (`core.Fig`): the WACC, the DCF, the bridge to value per share,
the two grids, the two reverse DCFs and the comps cross-check. Comps are a labelled cross-check at their own price
date and are never blended into the value (D-110). The prose is Claude's, for Guohuan's review. It is a draft: not a
recommendation, not investment advice, not a price target, and it shows a locally typed close (H3).
"""

from __future__ import annotations

from aegis.deliver.core import ONLY, Fig

WACC, DCF, BRIDGE, COMPS = "value wacc", "value dcf", "value bridge", "value comps"
GRID_WG, GRID_MG = "value grid wacc-growth", "value grid margin-growth"
REV_RG, REV_GM = "value reverse revenue-growth", "value reverse gross-margin"
COMPS_AS_OF = "2026-11-27"  # the comps price date: the peers' closes are dated there (D-109, D-111)
VAL = "at the valuation date"


def _w(key: str, field: str, unit: str = "%", digits: int = 2) -> Fig:
    return Fig(key, WACC, ("wacc", field), unit, "at the cutoff", digits=digits)


def _flow(i: int) -> tuple[Fig, ...]:
    row = ("dcf", "flows", i)
    return (Fig(f"flow{i}_label", DCF, (*row, "label"), "text", "forecast period"),
            Fig(f"flow{i}_cf", DCF, (*row, "cash_flow"), "$m", "forecast period"),
            Fig(f"flow{i}_pv", DCF, (*row, "present_value"), "$m", VAL))  # fmt: skip


def _grid(prefix: str, command: str, axis_unit: str, axis_digits: int) -> tuple[Fig, ...]:
    figs = [Fig(f"{prefix}_row_label", command, ("grid", "row_label"), "text", "grid axis"),
            Fig(f"{prefix}_col_label", command, ("grid", "col_label"), "text", "grid axis")]  # fmt: skip
    for i in range(5):
        figs.append(Fig(f"{prefix}_r{i}", command, ("grid", "rows", i), axis_unit, "grid axis",
                        digits=axis_digits))  # fmt: skip
        figs.append(Fig(f"{prefix}_c{i}", command, ("grid", "cols", i), axis_unit, "grid axis",
                        digits=axis_digits))  # fmt: skip
        figs += [Fig(f"{prefix}_{i}{j}", command, ("grid", "cells", i, j, "value"), "$ a share", VAL)
                 for j in range(5)]  # fmt: skip
    return tuple(figs)


def _reverse(prefix: str, command: str) -> tuple[Fig, ...]:
    return (Fig(f"{prefix}_status", command, ("reverse", "solution", "status"), "text", "the solve"),
            Fig(f"{prefix}_shift", command, ("reverse", "solution", "roots", 0, "x"), "pt", "every forecast year",
                digits=2),
            Fig(f"{prefix}_path", command, ("implied_paths", ONLY, 0), "%", "every forecast year",
                digits=2))  # fmt: skip


def _range(prefix: str, multiple: str) -> tuple[Fig, ...]:
    row = ("ranges", {"multiple": multiple})
    figs = [Fig(f"{prefix}_usable", COMPS, (*row, "usable"), "count", "LTM at the price date", as_of=COMPS_AS_OF)]
    for q, name in enumerate(("low", "mid", "high")):
        figs.append(Fig(f"{prefix}_q_{name}", COMPS, (*row, "quartiles", q), "x", "LTM at the price date",
                        as_of=COMPS_AS_OF))  # fmt: skip
        figs.append(Fig(f"{prefix}_ps_{name}", COMPS, (*row, "per_share", q), "$ a share", "at the price date",
                        as_of=COMPS_AS_OF))  # fmt: skip
    return tuple(figs)


FIGS: tuple[Fig, ...] = (
    Fig("cutoff", BRIDGE, ("bridge", "cutoff"), "date", "the data cutoff"),
    Fig("val_date", DCF, ("dcf", "valuation_date"), "date", "the latest balance sheet"),
    _w("rf", "rf"), _w("beta_u", "beta_unlevered", "score"), _w("beta_l", "beta_levered", "score"),
    _w("erp", "erp"), _w("ke", "ke"), _w("kd", "kd"), _w("kd_at", "kd_after_tax"), _w("tax", "tax_rate", digits=0),
    _w("de", "target_debt_to_equity", "x"), _w("wd", "debt_weight", digits=1), _w("wacc", "wacc"),
    Fig("g", DCF, ("dcf", "growth"), "%", "terminal"), Fig("ronic", DCF, ("dcf", "ronic"), "%", "terminal", digits=0),
    *(f for i in range(5) for f in _flow(i)),
    Fig("tv", DCF, ("dcf", "terminal_value"), "$m", "terminal"),
    Fig("tv_pv", DCF, ("dcf", "terminal_present_value"), "$m", VAL),
    Fig("tv_share", DCF, ("dcf", "terminal_share"), "%", VAL, digits=0),
    Fig("ev_multiple", DCF, ("dcf", "implied_ebitda_multiple"), "x", VAL),
    Fig("ev", BRIDGE, ("bridge", "enterprise_value"), "$m", VAL),
    Fig("debt", BRIDGE, ("bridge", "debt"), "$m", VAL), Fig("cash", BRIDGE, ("bridge", "cash"), "$m", VAL),
    Fig("pension", BRIDGE, ("bridge", "pension_after_tax"), "$m", VAL),
    Fig("other", BRIDGE, ("bridge", "other_nonoperating"), "$m", VAL),
    Fig("nci", BRIDGE, ("bridge", "nci"), "$m", VAL),
    Fig("equity", BRIDGE, ("bridge", "equity"), "$m", VAL),
    Fig("shares", BRIDGE, ("bridge", "shares"), "count", VAL),
    Fig("per_share", BRIDGE, ("bridge", "per_share"), "$ a share", VAL),
    Fig("per_share_cutoff", BRIDGE, ("bridge", "per_share_at_cutoff"), "$ a share", "rolled to the cutoff"),
    *_grid("wg", GRID_WG, "%", 1), *_grid("mg", GRID_MG, "pt", 0),
    Fig("price_date", REV_RG, ("reverse", "price_date"), "date", "the price date"),
    Fig("close", REV_RG, ("reverse", "close"), "$ a share", "the price date"),
    Fig("base_at_price", REV_RG, ("reverse", "base_value"), "$ a share", "rolled to the price date"),
    *_reverse("rg", REV_RG), *_reverse("gm", REV_GM),
    Fig("c_close", COMPS, ("close", "close"), "$ a share", "the price date", as_of=COMPS_AS_OF),
    Fig("c_date", COMPS, ("close", "price_date"), "date", "the price date", as_of=COMPS_AS_OF),
    Fig("c_ev_rev", COMPS, ("multiples", "ev_revenue"), "x", "LTM at the price date", as_of=COMPS_AS_OF),
    Fig("c_ev_ebitda", COMPS, ("multiples", "ev_ebitda"), "x", "LTM at the price date", as_of=COMPS_AS_OF),
    Fig("c_pe", COMPS, ("multiples", "pe"), "x", "LTM at the price date", as_of=COMPS_AS_OF),
    *_range("rev", "ev_revenue"), *_range("ebitda", "ev_ebitda"),
    Fig("ebitda_indicative", COMPS, ("ranges", {"multiple": "ev_ebitda"}, "indicative"), "flag",
        "LTM at the price date", as_of=COMPS_AS_OF),
    Fig("pe_usable", COMPS, ("ranges", {"multiple": "pe"}, "usable"), "count", "LTM at the price date",
        as_of=COMPS_AS_OF),
)  # fmt: skip

_ROWS = "\n".join(f"| {{{{wg_r{i}}}}} | " + " | ".join(f"{{{{wg_{i}{j}}}}}" for j in range(5)) + " |" for i in range(5))
_MROWS = "\n".join(
    f"| {{{{mg_r{i}}}}} | " + " | ".join(f"{{{{mg_{i}{j}}}}}" for j in range(5)) + " |" for i in range(5)
)
_COMPS = "\n".join(
    f"| {name} | {{{{{p}_usable}}}} | "
    + " | ".join(f"{{{{{p}_q_{q}}}}}, {{{{{p}_ps_{q}}}}}" for q in ("low", "mid", "high"))
    + " |"
    for name, p in (("EV / revenue", "rev"), ("EV / EBITDA (indicative: {{ebitda_indicative}})", "ebitda"))
)
_FLOWS = "\n".join(f"| {{{{flow{i}_label}}}} | {{{{flow{i}_cf}}}} | {{{{flow{i}_pv}}}} |" for i in range(5))

TEMPLATE = (
    """\
# DRAFT: valuation report, The Hershey Company

**Draft for Guohuan's review, written by Claude from logged model results (D-116).** Not a recommendation, not
investment advice and not a price target. Data cutoff {{cutoff}}; valuation date {{val_date}}. The closing prices
shown were typed locally from a single source (H3, L101); a copy outside `outputs/` needs H3 clearance. Every figure is
read from the run log and listed under Sources.

## Cost of capital

| Input | Value |
|---|---|
| Risk-free rate | {{rf}} |
| Unlevered beta / relevered beta | {{beta_u}} / {{beta_l}} |
| Equity risk premium | {{erp}} |
| Cost of equity | {{ke}} |
| Cost of debt, before / after tax ({{tax}} tax) | {{kd}} / {{kd_at}} |
| Target debt / equity, debt weight | {{de}}, {{wd}} |
| **WACC** | **{{wacc}}** |

## Discounted cash flow

Free cash flow to the firm from the verified base run, $m:

| Period | FCFF | Present value |
|---|---|---|
"""
    + _FLOWS
    + """

Terminal growth {{g}} with a return on new capital of {{ronic}}: terminal value {{tv}} $m, worth {{tv_pv}} $m today,
{{tv_share}} of enterprise value. The enterprise value is {{ev}} $m, {{ev_multiple}} the base run's EBITDA.

## Bridge to value per share

| Item | $m |
|---|---|
| Enterprise value | {{ev}} |
| less debt | {{debt}} |
| plus cash | {{cash}} |
| less pension deficit after tax | {{pension}} |
| other non-operating items (present value) | {{other}} |
| less non-controlling interests | {{nci}} |
| **Equity value** | **{{equity}}** |

Over {{shares}} shares: **{{per_share}}** a share at {{val_date}}, {{per_share_cutoff}} rolled to the cutoff.

## Sensitivity

Value per share by {{wg_row_label}} (rows) and terminal {{wg_col_label}} (columns):

| | {{wg_c0}} | {{wg_c1}} | {{wg_c2}} | {{wg_c3}} | {{wg_c4}} |
|---|---|---|---|---|---|
"""
    + _ROWS
    + """

Value per share by change in {{mg_row_label}} (rows) and change in {{mg_col_label}} (columns), in percentage
points in every forecast year:

| | {{mg_c0}} | {{mg_c1}} | {{mg_c2}} | {{mg_c3}} | {{mg_c4}} |
|---|---|---|---|---|---|
"""
    + _MROWS
    + """

## What the price implies

The close was {{close}} on {{price_date}}, against a base value of {{base_at_price}} rolled to that date. Holding
everything else at the base set, the price implies revenue growth {{rg_shift}} in every forecast year, to
{{rg_path}} (solve: {{rg_status}}), or a gross margin {{gm_shift}}, to {{gm_path}} (solve: {{gm_status}}).
One driver moves at a time; the roll ignores dividends that have no cited source (L101).

## Comparable companies, a cross-check

At {{c_date}}, with the close of {{c_close}}, Hershey trades at {{c_ev_rev}} revenue, {{c_ev_ebitda}} EBITDA and
{{c_pe}} earnings. Peer quartiles and the value per share they would imply (D-111, D-114):

| Multiple | Usable peers | Lower quartile | Median | Upper quartile |
|---|---|---|---|---|
"""
    + _COMPS
    + """

P / E has {{pe_usable}} usable peers, too few for a range. The comps are a cross-check, never blended into the
value: the revenue multiple ignores Hershey's higher margins, and the EBITDA upper quartile reflects one peer's
impairment-depressed EBITDA, so its upper value is not meaningful (L106).

## Limitations

- One base set, frozen and gated (D-090, D-095); the bear set fails D-006 and is not valued (K1, D-061).
- Inputs cited from one public source each; the tax rate page is older than the other inputs (D-094).
- Closing prices come from one source, typed locally; no second source checks them (L101, H3).
- The roll to the price date and the cutoff subtracts only cited dividends, and none is cited yet (L101).

*Draft. Not investment advice. Not a recommendation or a price target.*
"""
)
