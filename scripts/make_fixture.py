"""Trim a companyfacts JSON to what the standardizer reads, for a small committed test fixture.

Usage: python scripts/make_fixture.py <companyfacts.json> <out.json>

Keeps us-gaap concepts named in src/aegis/standardize/concept_map.csv, the debt tie-out, share and
amortization concepts (EXTRA_CONCEPTS, used by src/aegis/debt.py, src/aegis/shares.py and
src/aegis/model/amortization.py) and facts from annual filings (10-K, 10-K/A) filed on or after
FILED_FROM (the FY2019 10-K onward for the pilot), plus 10-Q facts
filed on or after QUARTER_FILED_FROM for QUARTER_CONCEPTS (the 2026 debt roll-forward, D-027). The output
records the source file's sha256, URL and retrieval time from the raw snapshot's MANIFEST.json, so
the fixture can be traced back to and re-derived from the raw snapshot.
SEC EDGAR data are public filings.
"""

import csv
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORMS = {"10-K", "10-K/A"}
FILED_FROM = "2020-01-01"
EXTRA_CONCEPTS = {  # aegis.debt.LADDER, FINANCE_LEASE_CONCEPT, the aegis.shares concepts and amortization
    "LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths",
    "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearTwo",
    "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearThree",
    "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearFour",
    "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearFive",
    "LongTermDebtMaturitiesRepaymentsOfPrincipalAfterYearFive",
    "FinanceLeaseLiability",
    "CommonStockSharesIssued",
    "TreasuryStockCommonShares",
    "TreasuryStockShares",
    "CommonStockSharesOutstanding",
    # aegis.model.amortization: the expense by year and the 10-K's five-year estimate (D-034)
    "AmortizationOfIntangibleAssets",
    "FiniteLivedIntangibleAssetsAmortizationExpenseNextTwelveMonths",
    "FiniteLivedIntangibleAssetsAmortizationExpenseYearTwo",
    "FiniteLivedIntangibleAssetsAmortizationExpenseYearThree",
    "FiniteLivedIntangibleAssetsAmortizationExpenseYearFour",
    "FiniteLivedIntangibleAssetsAmortizationExpenseYearFive",
}
QUARTER_FILED_FROM = "2026-01-01"
QUARTER_CONCEPTS = {  # aegis.debt.quarter_tieouts: balance-sheet debt lines and the debt-note totals
    "ShortTermBorrowings",
    "LongTermDebtAndCapitalLeaseObligationsCurrent",
    "LongTermDebtCurrent",
    "LongTermDebtAndCapitalLeaseObligations",
    "LongTermDebtNoncurrent",
    "LongTermDebt",
    "FinanceLeaseLiability",
}


def _keep(concept: str, row: dict, annual: set[str]) -> bool:
    if concept in annual and row.get("form") in FORMS and row["filed"] >= FILED_FROM:
        return True
    return concept in QUARTER_CONCEPTS and row.get("form") == "10-Q" and row["filed"] >= QUARTER_FILED_FROM


def main(src: Path, out: Path) -> None:
    raw = src.read_bytes()
    manifest = json.loads((src.parent / "MANIFEST.json").read_text())
    entry = manifest["files"][src.name]
    digest = hashlib.sha256(raw).hexdigest()
    if digest != entry["sha256"]:
        sys.exit(f"{src.name}: sha256 does not match MANIFEST.json")
    with open(ROOT / "src/aegis/standardize/concept_map.csv", newline="") as fh:
        concepts = {r["concept"] for r in csv.DictReader(fh)} | EXTRA_CONCEPTS
    doc = json.loads(raw)
    facts = {}
    for concept, node in doc["facts"].get("us-gaap", {}).items():
        if concept not in concepts | QUARTER_CONCEPTS:
            continue
        units = {u: [r for r in rows if _keep(concept, r, concepts)] for u, rows in node["units"].items()}
        units = {u: rows for u, rows in units.items() if rows}
        if units:
            facts[concept] = {"units": units}
    trimmed = {
        "cik": doc["cik"],
        "entityName": doc["entityName"],
        "fixture_provenance": {
            "source_url": entry.get("url"),
            "source_sha256": digest,
            "retrieved_at": entry.get("retrieved_at") or manifest.get("retrieved"),
            "rule": f"concepts in concept_map.csv and EXTRA_CONCEPTS; 10-K and 10-K/A filed from {FILED_FROM}; "
            f"10-Q facts for {sorted(QUARTER_CONCEPTS)} filed from {QUARTER_FILED_FROM}; "
            "values unchanged",
        },
        "facts": {"us-gaap": facts},
    }
    out.write_text(json.dumps(trimmed, separators=(",", ":"), sort_keys=True) + "\n")
    print(f"{out}: {len(facts)} concepts, {out.stat().st_size} bytes")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
