"""Shared test helpers. All numbers in synthetic documents are made up and describe no real company."""

from __future__ import annotations

import csv
import json
import platform
import sys
from datetime import UTC, datetime
from pathlib import Path

import lo_harness as lo
import pytest

from aegis import runrecord
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
K23 = {"accn": "0000000999-24-000001", "fy": 2023, "filed": "2024-02-20"}
K24 = {"accn": "0000000999-25-000001", "fy": 2024, "filed": "2025-02-20"}


class CompanyFacts:
    """Builds a companyfacts-shaped document."""

    def __init__(self, cik: int = 999):
        self.cik = cik
        self.facts: dict[str, dict] = {}

    def add(self, concept, val, end, *, accn, fy, filed, start=None, form="10-K", unit="USD", taxonomy="us-gaap"):
        row = {"end": end, "val": val, "accn": accn, "fy": fy, "fp": "FY", "form": form, "filed": filed}
        if start:
            row["start"] = start
        node = self.facts.setdefault(taxonomy, {}).setdefault(concept, {"units": {}})
        node["units"].setdefault(unit, []).append(row)
        return self

    def flows(self, filing: dict, year: int, values: dict[str, int], scale: int = 1000):
        for concept, v in values.items():
            self.add(concept, v * scale, f"{year}-12-31", start=f"{year}-01-01", **filing)
        return self

    def stocks(self, filing: dict, end: str, values: dict[str, int], scale: int = 1000):
        for concept, v in values.items():
            self.add(concept, v * scale, end, **filing)
        return self

    def remove(self, concept: str, accn: str, end: str):
        rows = self.facts["us-gaap"][concept]["units"]["USD"]
        rows[:] = [r for r in rows if not (r["accn"] == accn and r["end"] == end)]
        return self

    def doc(self) -> dict:
        return {"cik": self.cik, "entityName": "SYNTHETIC CO", "facts": self.facts}

    def write(self, path: Path) -> Path:
        path.write_text(json.dumps(self.doc()))
        return path


def income(rev, cogs, sga, oi, interest, other, tax):
    gp, pretax = rev - cogs, oi + interest + other
    return {
        "RevenueFromContractWithCustomerExcludingAssessedTax": rev, "CostOfGoodsAndServicesSold": cogs,
        "GrossProfit": gp, "SellingGeneralAndAdministrativeExpense": sga, "OperatingIncomeLoss": oi,
        "InterestIncomeExpenseNonoperatingNet": interest, "OtherNonoperatingIncomeExpense": other,
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": pretax,
        "IncomeTaxExpenseBenefit": tax, "NetIncomeLoss": pretax - tax,
    }  # fmt: skip


def cash_flows(cfo, capex, dividends, repaid, fx=0, hfs=0):
    cfi, cff = -capex, -dividends - repaid
    return {
        "NetCashProvidedByUsedInOperatingActivities": cfo, "DepreciationDepletionAndAmortization": 40,
        "PaymentsToAcquirePropertyPlantAndEquipment": capex, "NetCashProvidedByUsedInInvestingActivities": cfi,
        "PaymentsOfDividendsCommonStock": dividends, "RepaymentsOfLongTermDebt": repaid,
        "NetCashProvidedByUsedInFinancingActivities": cff,
        "EffectOfExchangeRateOnCashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents": fx,
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecreaseIncludingExchangeRateEffect":
            cfo + cfi + cff + fx + hfs,
    }  # fmt: skip


def balance(
    cash,
    ar,
    inv,
    prepaid,
    ppe,
    gw,
    intang,
    other_a,
    ap,
    accrued,
    taxes,
    std,
    cur_ltd,
    ltd,
    other_l,
    dtl,
    ltd_tags=("LongTermDebtAndCapitalLeaseObligationsCurrent", "LongTermDebtAndCapitalLeaseObligations"),
):
    tca = cash + ar + inv + prepaid
    ta = tca + ppe + gw + intang + other_a
    tcl = ap + accrued + taxes + std + cur_ltd
    tl = tcl + ltd + other_l + dtl
    return {
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents": cash, "AccountsReceivableNetCurrent": ar,
        "InventoryNet": inv, "PrepaidExpenseAndOtherAssetsCurrent": prepaid, "AssetsCurrent": tca,
        "PropertyPlantAndEquipmentNet": ppe, "Goodwill": gw, "IntangibleAssetsNetExcludingGoodwill": intang,
        "OtherAssetsNoncurrent": other_a, "Assets": ta, "AccountsPayableCurrent": ap,
        "AccruedLiabilitiesCurrent": accrued, "AccruedIncomeTaxesCurrent": taxes, "ShortTermBorrowings": std,
        ltd_tags[0]: cur_ltd, "LiabilitiesCurrent": tcl, ltd_tags[1]: ltd, "OtherLiabilitiesNoncurrent": other_l,
        "DeferredIncomeTaxLiabilitiesNet": dtl, "Liabilities": tl, "StockholdersEquity": ta - tl,
        "LiabilitiesAndStockholdersEquity": ta,
    }  # fmt: skip


def synthetic_company(hfs_2024: int = 0, restructuring_2024: int = 0) -> CompanyFacts:
    """Two 10-Ks. The FY2024 10-K recasts FY2023 revenue and COGS (+5 each) and switches long-term
    debt tags. `hfs_2024` adds an untagged held-for-sale cash line to FY2024 (included in net change);
    `restructuring_2024` adds an untagged operating expense line to FY2024 (included in operating income)."""
    cf = CompanyFacts()
    old_tags = ("LongTermDebtCurrent", "LongTermDebtNoncurrent")
    bs22 = {"CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents": 90}
    bs23 = dict(cash=100, ar=70, inv=90, prepaid=20, ppe=480, gw=100, intang=55, other_a=25, ap=55, accrued=35,
                taxes=10, std=0, cur_ltd=0, ltd=450, other_l=40, dtl=50)  # fmt: skip
    bs24 = dict(cash=120 + hfs_2024, ar=80, inv=100, prepaid=20, ppe=500, gw=100, intang=50, other_a=30 - hfs_2024,
                ap=60, accrued=40, taxes=10, std=20, cur_ltd=30, ltd=400, other_l=40, dtl=50)  # fmt: skip
    # FY2023 10-K: FY2023 current, FY2022 opening cash.
    cf.flows(K23, 2023, income(900, 550, 220, 130, -18, -2, 22) | cash_flows(140, 70, 30, 30))
    cf.stocks(K23, "2023-12-31", balance(**bs23, ltd_tags=old_tags))
    cf.stocks(K23, "2022-12-31", bs22)
    # FY2024 10-K: FY2024 current, FY2023 comparative (recast), new debt tags.
    cf.flows(
        K24,
        2024,
        income(1000, 600, 250, 150 - restructuring_2024, -20, -5, 25) | cash_flows(150, 80, 30, 20, hfs=hfs_2024),
    )
    cf.flows(K24, 2023, income(905, 555, 220, 130, -18, -2, 22) | cash_flows(140, 70, 30, 30))
    cf.stocks(K24, "2024-12-31", balance(**bs24))
    cf.stocks(K24, "2023-12-31", balance(**bs23))
    cf.stocks(K24, "2022-12-31", bs22)
    return cf


OVERRIDE_FIELDS = ("override_id", "cik", "kind", "line_item", "fiscal_year", "accession", "value", "reason",
                   "citation", "author", "approved_by")  # fmt: skip


def write_overrides(path: Path, rows: list[dict]) -> Path:
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=OVERRIDE_FIELDS)
        writer.writeheader()
        for r in rows:
            writer.writerow({"author": "test", "approved_by": "", "reason": "test", "citation": "test"} | r)
    return path


def write_submissions(path: Path, filings: list[tuple[str, str, str, str]], cik: int = 999) -> Path:
    """A submissions-shaped document; each filing is (accession, form, filing date, acceptance time in UTC)."""
    columns = ("accessionNumber", "form", "filingDate", "acceptanceDateTime")
    recent = {c: [f[i] for f in filings] for i, c in enumerate(columns)}
    path.write_text(json.dumps({"cik": str(cik).zfill(10), "name": "SYNTHETIC CO", "filings": {"recent": recent}}))
    return path


@pytest.fixture
def con():
    connection = db.connect()
    yield connection
    connection.close()


CLEAN_CODE = {"state": "clean", "commit": "0" * 40, "dirty_paths": []}


@pytest.fixture(autouse=True)
def clean_checkout(monkeypatch):
    """`aegis workbook` runs as from a clean checkout of a fixed commit (D-053), whatever the state of the tree the
    tests run in; a test of another state patches `runrecord.code_version` itself."""
    monkeypatch.setattr(runrecord, "code_version", lambda root=runrecord.ROOT: dict(CLEAN_CODE, dirty_paths=[]))


# The LibreOffice recalculator as a session fixture, and the required mode's record (D-052, Codex W1). It lives
# here, not in a conftest of tests/reconciliation, because a second conftest would shadow this module for the
# tests that import from it.
LIBREOFFICE_COUNTS = {"passed": 0, "failed": 0, "skipped": 0}
LIBREOFFICE_FOUND: dict[str, str] = {}


@pytest.fixture(scope="session")
def libreoffice(tmp_path_factory) -> lo.LibreOffice:
    soffice = lo.find()
    if soffice is None:
        message = "LibreOffice is not installed (H7, D-051)"
        if lo.required():
            pytest.fail(f"{message}, and {lo.MODE}=required")
        pytest.skip(f"{message}; set {lo.MODE}=required to fail instead")
    profile = tmp_path_factory.mktemp("libreoffice-profile")
    lo.seed_profile(profile)
    version, build = lo.version(soffice, profile)
    LIBREOFFICE_FOUND.update(soffice=str(soffice), version=version, build=build)
    if (version, build) != (lo.PINNED_VERSION, lo.PINNED_BUILD):
        pytest.fail(
            f"LibreOffice {version} ({build}) at {soffice}; the pin is {lo.PINNED_VERSION} ({lo.PINNED_BUILD}), D-051"
        )
    return lo.LibreOffice(soffice, profile, version, build)


def pytest_runtest_logreport(report):
    if "libreoffice" in report.keywords and (report.when == "call" or report.outcome != "passed"):
        LIBREOFFICE_COUNTS[report.outcome] += 1


def pytest_terminal_summary(terminalreporter):
    if not any(LIBREOFFICE_COUNTS.values()) and not lo.required():
        return
    seen = LIBREOFFICE_FOUND
    found = f"LibreOffice {seen['version']} ({seen['build']})" if seen else "LibreOffice not found"
    counts = ", ".join(f"{n} {k}" for k, n in LIBREOFFICE_COUNTS.items())
    terminalreporter.write_line(
        f"libreoffice tests: {counts}; {found}; mode {'required' if lo.required() else 'optional'}"
    )
    if lo.required():
        path = Path(lo.os.environ.get(lo.RECORD) or lo.DEFAULT_RECORD)
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "mode": "required",
            "pinned": {"version": lo.PINNED_VERSION, "build": lo.PINNED_BUILD},
            "found": LIBREOFFICE_FOUND,
            "counts": LIBREOFFICE_COUNTS,
            "python": sys.version.split()[0],
            "platform": platform.platform(),
        }
        path.write_text(json.dumps(record, indent=2) + "\n")
        terminalreporter.write_line(f"libreoffice run record: {path}")
