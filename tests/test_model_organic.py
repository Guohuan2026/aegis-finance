"""Growth without the disclosed acquisition effect (R22, D-035) and the labelled mixed-basis average (J11,
D-039): drivers and rationale. Made-up numbers."""

from datetime import date

import pytest

from aegis.model import drivers
from aegis.model.history import History
from aegis.model.organic import OrganicGrowth


def history() -> History:
    years = (2022, 2023, 2024)
    return History(
        cik=999,
        as_of=date(2025, 3, 3),
        basis="as_of:2025-03-03",
        years=years,
        values={("revenue", 2022): 100.0, ("revenue", 2023): 110.0, ("revenue", 2024): 115.5},
        period_end={y: date(y, 12, 31) for y in years},
        accession={},
    )


def test_only_the_disclosed_effect_is_subtracted():
    growth = OrganicGrowth({2023: 0.02}, {2023: "disclosed", 2024: "not_disclosed"}, {2023: "A-2023"}, {2023: False})
    d = drivers.driver_history(history(), organic=growth)
    assert d["revenue_growth"][2023] == pytest.approx(0.10)
    assert d["revenue_growth_ex_ma"][2023] == pytest.approx(0.08)
    assert d["revenue_growth_ex_ma"][2024] is None  # not disclosed: adjusted growth is unavailable (J11)
    assert d["revenue_growth_mixed"][2023] == pytest.approx(0.08)
    assert d["revenue_growth_mixed"][2024] == pytest.approx(0.05)  # reported growth, in the labelled mixed series
    assert d["revenue_growth_ex_ma"][2022] is None and d["revenue_growth_mixed"][2022] is None  # no prior year
    assert growth.not_disclosed((2022, 2023, 2024)) == [2024]


def test_a_comparison_the_bridge_could_not_settle_stays_undefined():
    growth = OrganicGrowth({2023: 0.0}, {2023: "no_event", 2024: "review"}, {}, {})
    d = drivers.driver_history(history(), organic=growth)
    assert d["revenue_growth_ex_ma"][2023] == pytest.approx(0.10)  # no event: reported growth is organic
    assert d["revenue_growth_ex_ma"][2024] is None and d["revenue_growth_mixed"][2024] is None
    assert not {"revenue_growth_ex_ma", "revenue_growth_mixed"} & set(drivers.driver_history(history()))


def test_the_rationale_names_each_adjusted_and_undisclosed_year():
    growth = OrganicGrowth({2023: 0.043}, {2023: "disclosed", 2024: "not_disclosed"}, {2023: "A-2023"}, {2023: True})
    text = drivers._organic_rationale(growth, [2023, 2024])
    assert text.startswith("mixed-basis growth average of FY2023-FY2024 net sales (J11): ")
    assert "FY2023 excluding approximately 4.3 pp of disclosed net M&A (A-2023)" in text
    assert "FY2024 reported, adjusted growth unavailable" in text and "not disclosed (L46)" in text
