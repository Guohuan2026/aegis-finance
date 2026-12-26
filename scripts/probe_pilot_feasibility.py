"""Pilot-company data-feasibility probe (SEC XBRL companyfacts).

Usage:
    python -I probe_pilot_feasibility.py fetch <raw_dir> <TICKER> [...]
    python -I probe_pilot_feasibility.py score <raw_dir> <TICKER> [...]

`fetch` downloads SEC's ticker map and each company's companyfacts JSON into <raw_dir>
(one request each, well under SEC's 10 req/s fair-access limit) and records SHA-256 hashes.
`score` reads the saved files only (offline). Every per-year figure comes from one filing, the
original 10-K for that fiscal year, so values from different vintages are never mixed in a
tie-out. It reports, per company:
  * fiscal-year-end month and reporting units,
  * coverage of the concepts a three-statement + credit model needs (FY2019-FY2025 10-Ks),
    with acceptable alternative tags resolved per filing (companies switch tags over time),
  * the cash roll-forward tie-out (CFO + CFI + CFF + FX = change in cash) per fiscal year, with
    any residual split into a statement-internal part and a balance-sheet link part,
  * the balance-sheet identity where total liabilities are tagged,
  * how often a reported value for the same concept/period changed in a later filing, split into
    presentation-precision changes and recasts beyond rounding.
Nothing here is a model output; it only measures data quality.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

UA = os.environ.get("SEC_USER_AGENT", "AegisFinance-feasibility-probe/0.1 (educational research)")
YEARS = range(2019, 2026)

# Each model input -> ordered list of acceptable us-gaap concepts (first available wins).
REQUIRED: dict[str, list[str]] = {
    "revenue": [
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
    ],
    "cogs": ["CostOfGoodsAndServicesSold", "CostOfRevenue", "CostOfGoodsSold"],
    "sga": ["SellingGeneralAndAdministrativeExpense"],
    "operating_income": ["OperatingIncomeLoss"],
    "interest_expense": [
        "InterestExpense",
        "InterestExpenseNonoperating",
        "InterestExpenseDebt",
        "InterestIncomeExpenseNonoperatingNet",
    ],
    "income_tax": ["IncomeTaxExpenseBenefit"],
    "net_income": ["NetIncomeLoss"],
    "d_and_a": [
        "DepreciationDepletionAndAmortization",
        "DepreciationAmortizationAndAccretionNet",
        "DepreciationAndAmortization",
    ],
    "cash": ["CashAndCashEquivalentsAtCarryingValue"],
    "receivables": ["AccountsReceivableNetCurrent"],
    "inventory": ["InventoryNet"],
    "payables": ["AccountsPayableCurrent", "AccountsPayableTradeCurrent"],
    "total_assets": ["Assets"],
    "total_liabilities": ["Liabilities"],
    "total_l_and_e": ["LiabilitiesAndStockholdersEquity"],
    "equity": [
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ],
    "lt_debt_noncurrent": ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"],
    "debt_current": [
        "LongTermDebtCurrent",
        "DebtCurrent",
        "ShortTermBorrowings",
        "CommercialPaper",
        "LongTermDebtAndCapitalLeaseObligationsCurrent",
    ],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    "cfo": ["NetCashProvidedByUsedInOperatingActivities"],
    "cfi": ["NetCashProvidedByUsedInInvestingActivities"],
    "cff": ["NetCashProvidedByUsedInFinancingActivities"],
    "dividends_paid": ["PaymentsOfDividendsCommonStock", "PaymentsOfDividends"],
    "buybacks": ["PaymentsForRepurchaseOfCommonStock"],
    "maturity_y1": [
        "LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths",
    ],
    "maturity_y2": ["LongTermDebtMaturitiesRepaymentsOfPrincipalInYearTwo"],
    "maturity_after_y5": ["LongTermDebtMaturitiesRepaymentsOfPrincipalAfterYearFive"],
    "operating_lease_liab": ["OperatingLeaseLiability"],
    "diluted_shares": ["WeightedAverageNumberOfDilutedSharesOutstanding"],
    "pension_benefit_obligation": ["DefinedBenefitPlanBenefitObligation"],
}
CASH_TOTAL = [
    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
    "CashAndCashEquivalentsAtCarryingValue",
]
# Companies switch between these tags from year to year (observed on HSY, CHD and RSG data,
# 2026-11-25), so each filing is searched in this order rather than fixing one tag for all years.
FX_EFFECT = [
    "EffectOfExchangeRateOnCashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
    "EffectOfExchangeRateOnCashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsIncludingDisposalGroupAndDiscontinuedOperations",
    "EffectOfExchangeRateOnCashAndCashEquivalents",
]
# The statement's own "net increase (decrease) in cash" line, used to split a roll-forward residual
# into a statement-internal part (a line the standard tags don't carry) and a balance-sheet link part.
NET_CHANGE_INCL_FX = [
    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecreaseIncludingExchangeRateEffect",
    "CashAndCashEquivalentsPeriodIncreaseDecrease",
]
NET_CHANGE_EXCL_FX = [
    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecreaseExcludingExchangeRateEffect",
    "CashAndCashEquivalentsPeriodIncreaseDecreaseExcludingExchangeRateEffect",
]
# Heuristic for a recast that only changes presentation precision (e.g. thousands -> millions):
# the values differ by at most $1m and at most 0.1%. Anything larger is "beyond rounding" (not a materiality judgment).
PRECISION_ABS, PRECISION_REL = 1e6, 1e-3


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=60) as resp:  # fixed SEC hosts only
        return resp.read()


def fetch(raw_dir: Path, tickers: list[str]) -> None:
    raw_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, dict[str, str]] = {}
    tmap_path = raw_dir / "company_tickers.json"
    if not tmap_path.exists():
        tmap_path.write_bytes(_get("https://www.sec.gov/files/company_tickers.json"))
        time.sleep(0.5)
    tmap = json.loads(tmap_path.read_text())
    cik_by_ticker = {v["ticker"].upper(): int(v["cik_str"]) for v in tmap.values()}
    manifest["company_tickers.json"] = {"sha256": _sha(tmap_path), "url": "sec.gov/files/company_tickers.json"}
    for t in tickers:
        cik = cik_by_ticker[t.upper()]
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
        out = raw_dir / f"companyfacts_{t.upper()}_CIK{cik:010d}.json"
        if not out.exists():
            out.write_bytes(_get(url))
            time.sleep(0.5)
        manifest[out.name] = {"sha256": _sha(out), "url": url}
        print(f"{t}: CIK {cik} -> {out.name} ({out.stat().st_size:,} bytes)")
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    (raw_dir / "MANIFEST.json").write_text(json.dumps({"retrieved": stamp, "files": manifest}, indent=2))


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _facts(cf: dict, concept: str) -> list[dict]:
    node = cf.get("facts", {}).get("us-gaap", {}).get(concept)
    if not node:
        return []
    out = []
    for unit, rows in node["units"].items():
        for r in rows:
            out.append({**r, "unit": unit})
    return out


def _value_in_filing(
    rows: list[dict], accn: str | None, end: str | None, instant: bool, conflicts: list | None = None
) -> float | None:
    """Value for the period ending `end` exactly as reported in filing `accn`.

    Using one filing per fiscal year keeps every number in a tie-out on a single, coherent basis
    (no mixing of an original figure with a later recast). Two different values for the same
    concept, period and filing are a data conflict: they are recorded and the value is treated as
    unavailable rather than silently picking one.
    """
    if accn is None or end is None:
        return None
    vals = {
        float(r["val"])
        for r in rows
        if r.get("accn") == accn
        and r["end"] == end
        and (instant == ("start" not in r))
        and (instant or _days(r["start"], r["end"]) > 350)
    }
    if len(vals) > 1:
        if conflicts is not None:
            conflicts.append((accn, end, sorted(vals)))
        return None
    return vals.pop() if vals else None


def _opening_date(cf: dict, accn: str | None, end: str | None) -> str | None:
    """Balance-sheet date that opens the fiscal year: the day before the annual period starts.

    Taken from the same filing, so it also works for 52/53-week years and for the first year in
    the window (whose prior year may have no 10-K of its own in the data)."""
    from datetime import date, timedelta

    for r in _facts(cf, "NetIncomeLoss"):
        if r.get("accn") == accn and r["end"] == end and "start" in r and _days(r["start"], r["end"]) > 350:
            return (date.fromisoformat(r["start"]) - timedelta(days=1)).isoformat()
    return None


def _fy_filings(cf: dict, fy_end: dict[int, str]) -> dict[int, str]:
    """Accession of the original 10-K for each fiscal year (earliest 10-K reporting that year's net income)."""
    first: dict[int, tuple[str, str]] = {}
    for r in _facts(cf, "NetIncomeLoss"):
        if not r.get("form", "").startswith("10-K") or "start" not in r:
            continue
        for y, end in fy_end.items():
            is_annual = r["end"] == end and _days(r["start"], r["end"]) > 350
            if is_annual and (y not in first or r["filed"] < first[y][0]):
                first[y] = (r["filed"], r["accn"])
    return {y: accn for y, (_, accn) in first.items()}


def _days(a: str, b: str) -> int:
    from datetime import date

    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def _fy_ends(cf: dict) -> dict[int, str]:
    """Fiscal-year end dates, taken from annual (>350-day) NetIncomeLoss facts in 10-K filings."""
    ends: dict[int, str] = {}
    for r in _facts(cf, "NetIncomeLoss"):
        is_annual_10k = r.get("form", "").startswith("10-K") and r.get("fp") == "FY" and "start" in r
        if is_annual_10k and _days(r["start"], r["end"]) > 350:
            yr = int(r["end"][:4]) if r["end"][5:7] > "06" else int(r["end"][:4]) - 1
            ends.setdefault(yr, r["end"])
    return ends


INSTANT_KEYS = {
    "cash",
    "receivables",
    "inventory",
    "payables",
    "total_assets",
    "total_liabilities",
    "total_l_and_e",
    "equity",
    "lt_debt_noncurrent",
    "debt_current",
    "maturity_y1",
    "maturity_y2",
    "maturity_after_y5",
    "operating_lease_liab",
    "pension_benefit_obligation",
}


def score_company(cf: dict) -> dict:
    """Data-quality measures for one companyfacts document, each on the original-10-K basis."""
    fy_end = _fy_ends(cf)
    accn = _fy_filings(cf, fy_end)
    conflicts: list = []

    def val(concept: str | None, filing_year: int, period_year: int, instant: bool) -> float | None:
        if not concept:
            return None
        return _value_in_filing(_facts(cf, concept), accn.get(filing_year), fy_end.get(period_year), instant, conflicts)

    def first(concepts: list[str], y: int, instant: bool) -> tuple[str | None, float | None]:
        """First acceptable tag that has a value in fiscal year y's own 10-K."""
        for c in concepts:
            v = val(c, y, y, instant)
            if v is not None:
                return c, v
        return None, None

    # Coverage: a year counts if any acceptable tag has a value in that year's 10-K (companies
    # switch tags over time; the tags actually used are reported).
    coverage: dict[str, tuple[tuple[str, ...] | None, int]] = {}
    for key, concepts in REQUIRED.items():
        used = [first(concepts, y, key in INSTANT_KEYS)[0] for y in YEARS]
        found = [c for c in used if c]
        coverage[key] = (tuple(dict.fromkeys(found)) or None, len(found))

    # Cash roll-forward, every term from the same filing and each tag resolved per filing:
    #   total residual  = CFO + CFI + CFF + FX - (cash_t - cash_t-1)
    #   statement part  = CFO + CFI + CFF + FX - reported net change   (a line the standard tags miss)
    #   balance part    = reported net change - (cash_t - cash_t-1)
    cash_residual: dict[int, float | None] = {}
    cash_split: dict[int, tuple[float | None, float | None]] = {}
    fx_missing: list[int] = []
    cash_concepts: set[str] = set()
    for y in YEARS:
        flows = [first(REQUIRED[k], y, False)[1] for k in ("cfo", "cfi", "cff")]
        fx_c, fx = first(FX_EFFECT, y, False)
        if fx_c is None:  # treated as zero; it shows up in the residual if that is wrong
            fx = 0.0
            fx_missing.append(y)
        opening = _opening_date(cf, accn.get(y), fy_end.get(y))
        c0 = c1 = None
        for c in CASH_TOTAL:  # opening and closing cash must use the same tag
            c1 = val(c, y, y, True)
            c0 = _value_in_filing(_facts(cf, c), accn.get(y), opening, True, conflicts)
            if c0 is not None and c1 is not None:
                cash_concepts.add(c)
                break
        if None in flows or c1 is None or c0 is None:
            cash_residual[y], cash_split[y] = None, (None, None)
            continue
        cash_residual[y] = sum(flows) + fx - (c1 - c0)
        _, incl = first(NET_CHANGE_INCL_FX, y, False)
        _, excl = first(NET_CHANGE_EXCL_FX, y, False)
        change = incl if incl is not None else (excl + fx if excl is not None else None)
        cash_split[y] = (None, None) if change is None else (sum(flows) + fx - change, change - (c1 - c0))

    # Balance-sheet identity, only where total liabilities is tagged. Deriving liabilities from
    # L&E minus equity would make this check circular, so untagged years are "not checkable".
    bs_residual: dict[int, float | None] = {}
    for y in YEARS:
        a = val("Assets", y, y, True)
        liab = val("Liabilities", y, y, True)
        eq_tot = val("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", y, y, True)
        if eq_tot is None:
            eq_tot = val("StockholdersEquity", y, y, True)
        mezz = val("RedeemableNoncontrollingInterestEquityCarryingAmount", y, y, True) or 0.0
        bs_residual[y] = None if None in (a, liab, eq_tot) else a - liab - eq_tot - mezz

    # Recasts: the same concept and period reported with different values in different 10-Ks,
    # split into presentation-precision changes and recasts beyond rounding (each needs an explanation).
    recasts = {"beyond_rounding": 0, "precision": 0, "compared": 0, "examples": []}
    used_concepts = {(k, c) for k, (cs, _) in coverage.items() for c in (cs or ())}
    for key, concept in sorted(used_concepts):
        groups: dict[tuple, set] = defaultdict(set)
        for r in _facts(cf, concept):
            if r.get("form", "").startswith("10-K") and int(r["end"][:4]) >= YEARS[0] - 1:
                groups[(r.get("start"), r["end"], r["unit"])].add(float(r["val"]))
        for g, vals in groups.items():
            recasts["compared"] += 1
            if len(vals) > 1:
                lo, hi = min(vals), max(vals)
                if hi - lo <= PRECISION_ABS and hi - lo <= PRECISION_REL * max(abs(lo), abs(hi)):
                    recasts["precision"] += 1
                else:
                    recasts["beyond_rounding"] += 1
                    recasts["examples"].append((key, concept, g[1], sorted(vals)))

    return {
        "entity": cf.get("entityName"),
        "fy_end": fy_end,
        "filing": accn,
        "coverage": coverage,
        "cash_concepts": sorted(cash_concepts),
        "cash_residual": cash_residual,
        "cash_split": cash_split,
        "fx_missing": fx_missing,
        "bs_residual": bs_residual,
        "recasts": recasts,
        "conflicts": conflicts,
        "units": sorted({r["unit"] for _, c in used_concepts for r in _facts(cf, c)}),
    }


def _fmt(d: dict[int, float | None]) -> str:
    return " ".join(f"{y}:{'n/a' if v is None else f'{v / 1e6:+.1f}m'}" for y, v in d.items())


def score(raw_dir: Path, tickers: list[str]) -> None:
    for t in tickers:
        path = next(raw_dir.glob(f"companyfacts_{t.upper()}_CIK*.json"))
        s = score_company(json.loads(path.read_text()))
        months = sorted({e[5:7] for y, e in s["fy_end"].items() if y in YEARS})
        print(f"\n=== {t} | {s['entity']} | FY-end months {months} ===")
        print("Original 10-K per FY:", {y: s["filing"].get(y) for y in YEARS})
        n_years = len(YEARS)
        missing = [k for k, (_, n) in s["coverage"].items() if n == 0]
        partial = [f"{k}:{n}/{n_years}" for k, (_, n) in s["coverage"].items() if 0 < n < n_years]
        switched = [f"{k}{list(cs)}" for k, (cs, _) in s["coverage"].items() if cs and len(cs) > 1]
        full = len(REQUIRED) - len(missing) - len(partial)
        print(f"Coverage: {full}/{len(REQUIRED)} complete for FY{YEARS[0]}-FY{YEARS[-1]} (original-10-K basis)")
        print("  missing:", missing or "none")
        print("  partial:", partial or "none")
        print("  tag switches:", switched or "none")
        print(f"Cash roll-forward residual {s['cash_concepts']}: {_fmt(s['cash_residual'])}")
        split = {y: v for y, v in s["cash_split"].items() if s["cash_residual"].get(y)}
        for y, (stmt, link) in split.items():
            stmt_s = "n/a" if stmt is None else f"{stmt / 1e6:+.1f}m"
            link_s = "n/a" if link is None else f"{link / 1e6:+.1f}m"
            print(f"   {y}: statement-internal {stmt_s}, balance-sheet link {link_s}")
        if s["fx_missing"]:
            print(f"   (no FX-effect tag found in FY {s['fx_missing']}; treated as zero)")
        print(f"A - L - E residual (tagged liabilities only): {_fmt(s['bs_residual'])}")
        r = s["recasts"]
        print(
            f"Recasts across 10-Ks: {r['beyond_rounding']} beyond rounding, "
            f"{r['precision']} precision-only, of {r['compared']}"
        )
        for key, concept, end, vals in r["examples"][:6]:
            print(f"   beyond rounding: {key} ({concept}) {end}: {[round(v / 1e6, 3) for v in vals]}m")
        print(f"Conflicting duplicate facts within one filing: {len(s['conflicts'])}")
        print("Units seen:", s["units"])


if __name__ == "__main__":
    cmd, raw, *tks = sys.argv[1:]
    {"fetch": fetch, "score": score}[cmd](Path(raw), tks)
