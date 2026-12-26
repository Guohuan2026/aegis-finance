"""Known-answer tests for the pilot data probe, on synthetic companyfacts documents.

All numbers below are made up for testing; they describe no real company.
"""

import importlib.util
from datetime import date, timedelta
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "probe", Path(__file__).resolve().parents[1] / "scripts" / "probe_pilot_feasibility.py"
)
probe = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(probe)

YEARS = list(probe.YEARS)


class Doc:
    """Builds a companyfacts-shaped dict. Each fiscal year y has one original 10-K (accn A<y>)
    filed in February of y+1, holding current and prior-year figures, as real 10-Ks do."""

    def __init__(self, fy_end_mmdd: str = "12-31"):
        self.mmdd = fy_end_mmdd
        self.facts: dict[str, list] = {}

    def end(self, y: int) -> str:
        return f"{y}-{self.mmdd}"

    def start(self, y: int) -> str:
        """The day after the prior fiscal year ends."""
        return (date.fromisoformat(self.end(y - 1)) + timedelta(days=1)).isoformat()

    def flow(self, concept, y, val, accn, filed):
        row = {
            "start": self.start(y),
            "end": self.end(y),
            "val": val,
            "accn": accn,
            "fy": y,
            "fp": "FY",
            "form": "10-K",
            "filed": filed,
        }
        self.facts.setdefault(concept, []).append(row)

    def stock(self, concept, y, val, accn, filed):
        row = {"end": self.end(y), "val": val, "accn": accn, "fy": y, "fp": "FY", "form": "10-K", "filed": filed}
        self.facts.setdefault(concept, []).append(row)

    def as_dict(self):
        return {
            "entityName": "SYNTHETIC CO",
            "facts": {"us-gaap": {c: {"units": {"USD": rows}} for c, rows in self.facts.items()}},
        }


def tidy_company(fy_end_mmdd="12-31", cfo=None):
    """Cash rises by 10 every year: CFO 80, CFI -40, CFF -30. Assets 500 = L 300 + E 200."""
    d = Doc(fy_end_mmdd)
    cash = {y: 100 + 10 * (y - YEARS[0] + 1) for y in [YEARS[0] - 1, *YEARS]}
    for y in YEARS:
        accn, filed = f"A{y}", f"{y + 1}-02-15"
        d.flow("NetIncomeLoss", y, 50, accn, filed)
        d.flow("NetCashProvidedByUsedInOperatingActivities", y, (cfo or {}).get(y, 80), accn, filed)
        d.flow("NetCashProvidedByUsedInInvestingActivities", y, -40, accn, filed)
        d.flow("NetCashProvidedByUsedInFinancingActivities", y, -30, accn, filed)
        for yy in (y, y - 1):  # current and comparative balance sheet in the same filing
            d.stock("CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", yy, cash[yy], accn, filed)
        d.stock("Assets", y, 500, accn, filed)
        d.stock("Liabilities", y, 300, accn, filed)
        d.stock("StockholdersEquity", y, 200, accn, filed)
    return d


def test_tidy_company_ties_out_every_year():
    s = probe.score_company(tidy_company().as_dict())
    assert s["cash_residual"] == {y: 0.0 for y in YEARS}
    assert s["bs_residual"] == {y: 0.0 for y in YEARS}
    assert s["recasts"]["beyond_rounding"] == 0
    assert s["recasts"]["precision"] == 0
    assert s["conflicts"] == []


def test_broken_roll_forward_is_measured_exactly():
    s = probe.score_company(tidy_company(cfo={2023: 85}).as_dict())
    assert s["cash_residual"][2023] == pytest.approx(5.0)
    assert all(s["cash_residual"][y] == 0.0 for y in YEARS if y != 2023)


def test_later_recast_does_not_contaminate_the_original_basis():
    """A later 10-K recasts FY2022 CFO (e.g. a reclassification). The original-10-K tie-out must
    still close; a 'latest value per concept' approach would mix vintages and show a false break."""
    d = tidy_company()
    d.flow("NetCashProvidedByUsedInOperatingActivities", 2022, 70, "A2023", "2024-02-15")
    d.flow("NetCashProvidedByUsedInFinancingActivities", 2022, -20, "A2023", "2024-02-15")
    s = probe.score_company(d.as_dict())
    assert s["cash_residual"][2022] == 0.0
    assert s["recasts"]["beyond_rounding"] == 2
    assert {e[0] for e in s["recasts"]["examples"]} == {"cfo", "cff"}


def test_conflicting_duplicate_in_one_filing_is_an_exception_not_a_pick():
    d = tidy_company()
    d.flow("NetCashProvidedByUsedInOperatingActivities", 2021, 81, "A2021", "2022-02-15")
    s = probe.score_company(d.as_dict())
    assert s["cash_residual"][2021] is None
    assert len(s["conflicts"]) >= 1
    assert s["coverage"]["cfo"][1] == len(YEARS) - 1


def test_untagged_liabilities_are_not_derived_for_the_identity_check():
    d = tidy_company()
    del d.facts["Liabilities"]
    s = probe.score_company(d.as_dict())
    assert all(v is None for v in s["bs_residual"].values())
    assert s["coverage"]["total_liabilities"] == (None, 0)


def test_fx_tag_switch_is_resolved_per_filing():
    """Real filers switch FX-effect tags between years (seen in HSY, CHD and RSG data). The probe
    must find the FX line in each year's own filing instead of fixing one tag for all years."""
    d = tidy_company(cfo={2020: 75, 2023: 84})  # flows now differ from the cash change by the FX effect
    d.flow("EffectOfExchangeRateOnCashAndCashEquivalents", 2020, 5, "A2020", "2021-02-15")
    d.flow(
        "EffectOfExchangeRateOnCashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
        2023,
        -4,
        "A2023",
        "2024-02-15",
    )
    s = probe.score_company(d.as_dict())
    assert s["cash_residual"] == {y: 0.0 for y in YEARS}
    assert 2020 not in s["fx_missing"]
    assert 2023 not in s["fx_missing"]


def test_coverage_counts_a_tag_switch_as_covered():
    d = tidy_company()
    for y in YEARS:
        concept = "Revenues" if y <= 2020 else "RevenueFromContractWithCustomerExcludingAssessedTax"
        d.flow(concept, y, 1000, f"A{y}", f"{y + 1}-02-15")
    concepts, n = probe.score_company(d.as_dict())["coverage"]["revenue"]
    assert n == len(YEARS)
    assert set(concepts) == {"Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"}


def test_precision_only_recast_is_separated_from_beyond_rounding():
    d = tidy_company()
    d.flow("Revenues", 2022, 13_511.3e6, "A2022", "2023-02-15")
    d.flow("Revenues", 2022, 13_511.0e6, "A2023", "2024-02-15")  # same figure shown in whole millions
    d.flow("SellingGeneralAndAdministrativeExpense", 2022, 706e6, "A2022", "2023-02-15")
    d.flow("SellingGeneralAndAdministrativeExpense", 2022, 1_117e6, "A2023", "2024-02-15")  # reclassified
    r = probe.score_company(d.as_dict())["recasts"]
    assert r["precision"] == 1
    assert r["beyond_rounding"] == 1
    assert r["examples"][0][0] == "sga"


def test_residual_split_points_to_a_statement_line_the_standard_tags_miss():
    """Pattern seen in HSY FY2020/FY2021: the reported net change agrees with the balance sheet, but
    CFO + CFI + CFF + FX does not add up to it, so the statement must contain another line."""
    d = tidy_company(cfo={2020: 91.5, 2021: 68.6})
    change = (
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecreaseIncludingExchangeRateEffect"
    )
    for y in YEARS:
        d.flow(change, y, 10, f"A{y}", f"{y + 1}-02-15")
    s = probe.score_company(d.as_dict())
    stmt, link = s["cash_split"][2020]
    assert stmt == pytest.approx(11.5)
    assert link == pytest.approx(0.0)
    stmt, link = s["cash_split"][2021]
    assert stmt == pytest.approx(-11.4)
    assert link == pytest.approx(0.0)


@pytest.mark.parametrize(("mmdd", "end_2023"), [("09-30", "2023-09-30"), ("12-31", "2023-12-31")])
def test_fiscal_year_mapping_uses_actual_period_dates(mmdd, end_2023):
    s = probe.score_company(tidy_company(fy_end_mmdd=mmdd).as_dict())
    assert s["fy_end"][2023] == end_2023
    assert s["filing"][2023] == "A2023"
    assert s["cash_residual"][2023] == 0.0
