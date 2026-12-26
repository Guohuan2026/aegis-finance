"""Perimeter changes: cited events, basis selection, comparison flags, growth bridge, cash tie-out (D-028)."""

import csv
import html
import re
from datetime import date
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path

import pytest

from aegis import cli, perimeter
from aegis.standardize import statements as st
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/hsy_companyfacts_trimmed.json"
SUBMISSIONS = ROOT / "tests/fixtures/hsy_submissions_trimmed.json"
OVERRIDES = ROOT / "data/curated/overrides.csv"
EVENTS = ROOT / "data/curated/perimeter_events.csv"
CONTRIBUTIONS = ROOT / "data/curated/acquisition_contributions.csv"
RAW = ROOT / "data/raw/sec/2026-11-25/hsy_filings"
HSY = 47111


@pytest.fixture(scope="module")
def store():
    con = db.connect()
    db.load_companyfacts(con, FIXTURE)
    db.load_submissions(con, SUBMISSIONS)
    db.load_overrides(con, OVERRIDES)
    events, contributions = perimeter.read_events(EVENTS), perimeter.read_contributions(CONTRIBUTIONS)
    available = perimeter.availability(con, set(events.accession) | set(contributions.accession))
    return con, events, contributions, available


def view(store, label: str):
    """(events, contributions, std) on one basis, standardized from FY2019 as in the pilot build."""
    con, events, contributions, available = store
    basis = st.Basis.parse(label)
    std = st.standardize(con, HSY, basis)
    std = std[std.fiscal_year >= 2019]
    chosen = perimeter.select(events, ["event_id"], basis, available)
    return chosen, perimeter.select(contributions, ["fiscal_year", "period", "scope"], basis, available), std


def test_tables_are_cited_and_complete():
    events, contributions = perimeter.read_events(EVENTS), perimeter.read_contributions(CONTRIBUTIONS)
    assert (len(events), events.event_id.nunique(), len(contributions)) == (25, 9, 16)
    # approved by a person (H9, 2026-11-28); a new row needs a review
    assert events.approved_by.notna().all() and contributions.approved_by.notna().all()
    assert events.quotes.str.count(r"\|\|").min() >= 1  # at least two verbatim fragments per row
    annual = contributions[contributions.period == "FY"]
    assert sorted(set(annual.fiscal_year)) == [2020, 2021, 2022, 2023, 2024, 2025]
    assert annual[annual.fiscal_year.isin([2023, 2024])].contribution_pct.isna().all()  # none stated


def test_each_basis_reads_its_own_vintage(store):
    first, _, _ = view(store, "as_first_reported")
    latest, _, _ = view(store, "latest")
    early, _, _ = view(store, "as_of:2022-03-01")
    before_10k, _, _ = view(store, "as_of:2026-02-17")
    dots = {name: frame.set_index("event_id").loc["hsy-acq-2021-dots"] for name, frame in
            (("first", first), ("latest", latest), ("early", early))}  # fmt: skip
    assert (dots["first"].consideration, dots["first"].allocation) == (Decimal(894_166_000), "preliminary")
    assert (dots["latest"].consideration, dots["latest"].allocation) == (Decimal(891_169_000), "final")
    assert dots["early"].accession == "0000047111-22-000017"  # FY2021 10-K, usable from the 2022-02-22 close
    assert set(early.event_id) == {"hsy-acq-2019-one-brands", "hsy-div-2020-krave-sb-dagoba", "hsy-div-2021-lsfc",
                                   "hsy-acq-2021-lilys", "hsy-acq-2021-dots", "hsy-acq-2021-pretzels"}  # fmt: skip
    # The FY2025 10-K was accepted after the 2026-02-17 close, so LesserEvil is not yet disclosed then.
    assert "hsy-acq-2025-lesserevil" not in set(before_10k.event_id)
    lesser = latest.set_index("event_id").loc["hsy-acq-2025-lesserevil"]
    assert (lesser.accession, lesser.allocation) == ("0001628280-26-050900", "final")  # Q2 2026 10-Q


def test_both_comparisons_around_each_event_are_flagged(store):
    events, _, std = view(store, "latest")
    flagged = perimeter.flags(events, std)
    by_pair = flagged.groupby(["from_year", "to_year"]).event_id.apply(set)
    assert {"hsy-acq-2021-dots", "hsy-acq-2021-lilys", "hsy-acq-2021-pretzels"} <= by_pair[(2021, 2022)]
    assert by_pair[(2025, 2026)] == {"hsy-acq-2025-lesserevil"}  # the year after the last reported one
    tiers = flagged.set_index(["event_id", "effect"]).tier
    assert tiers[("hsy-acq-2021-dots", "annualisation")] == "material"  # 891,169 / 9,131,845 = 9.8%
    assert tiers[("hsy-acq-2025-lesserevil", "annualisation")] == "material"  # 769,090 / 12,946,861 = 5.9%
    assert tiers[("hsy-acq-2021-lilys", "part_year")] == "minor"  # 4.6%
    assert tiers[("hsy-acq-2019-one-brands", "annualisation")] == "unsized"  # FY2018 assets not standardized
    counts = flagged.event_id.value_counts()
    assert counts.drop("hsy-acq-2019-one-brands").eq(2).all() and counts["hsy-acq-2019-one-brands"] == 1


def test_growth_excluding_the_disclosed_ma_effect(store):
    events, contributions, std = view(store, "latest")
    bridge = perimeter.growth_bridge(perimeter.flags(events, std), contributions, std).set_index("to_year")
    assert (bridge.loc[2020:2025].growth_check == "pass").all()  # computed growth matches the printed growth
    assert bridge.status.to_dict() == {2020: "disclosed", 2021: "disclosed", 2022: "disclosed",
                                       2023: "no_revenue_perimeter_change", 2024: "not_disclosed",
                                       2025: "disclosed", 2026: "period_not_reported"}  # fmt: skip
    row = bridge.loc[2022]
    assert (row.reported_growth_pct, row.contribution_pp, row.growth_ex_disclosed_ma_pct) == (
        Decimal("16.14"), Decimal("4.3"), Decimal("11.84"))  # fmt: skip
    assert bridge.loc[2025].approximate is True and bridge.loc[2025].growth_ex_disclosed_ma_pct == Decimal("3.38")
    assert bridge.loc[2024].growth_ex_disclosed_ma_pct is None  # Sour Strips closed; no effect stated, not zero
    assert bridge.loc[2023].growth_ex_disclosed_ma_pct == bridge.loc[2023].reported_growth_pct  # capacity only
    assert "9M 2026: growth 6.6%, net M&A approximately 2 pp" in bridge.loc[2026].detail
    assert bridge.loc[2026].tier == "material"


def test_an_undisclosed_contribution_is_never_zero_and_an_unexplained_one_is_queried(store):
    events, contributions, std = view(store, "latest")
    blank = contributions.copy()
    blank.loc[(blank.fiscal_year == 2022) & (blank.period == "FY"), "contribution_pct"] = None
    bridge = perimeter.growth_bridge(perimeter.flags(events, std), blank, std).set_index("to_year")
    assert (bridge.loc[2022].status, bridge.loc[2022].growth_ex_disclosed_ma_pct) == ("not_disclosed", None)
    without_2021 = events[~events.event_id.str.startswith("hsy-acq-2021")]
    bridge = perimeter.growth_bridge(perimeter.flags(without_2021, std), contributions, std).set_index("to_year")
    assert bridge.loc[2022].status == "review"  # 4.3 pp printed, but only the non-operating LSFC sale is cited
    none = perimeter.growth_bridge(perimeter.flags(events.iloc[0:0], std), blank, std).set_index("to_year")
    assert none.loc[2022].status == "no_event" and none.loc[2022].growth_ex_disclosed_ma_pct == Decimal("16.14")


def test_note_consideration_against_the_cash_flow_line(store):
    events, _, std = view(store, "latest")
    tie = perimeter.acquisition_cash_tieout(events, std).set_index("fiscal_year")
    assert tie.loc[2019].residual == 0 and tie.loc[2023].residual == 0
    assert tie.loc[2021].residual == Decimal(16_640_000)  # 1,617,713 printed vs 1,601,073 paid, net of cash acquired
    assert tie.loc[2025].residual == Decimal(12_955_000)
    assert (tie.loc[2024].status, tie.loc[2024].residual) == ("missing_input", None)  # Note 2: "immaterial"
    assert set(tie.status) == {"info", "missing_input"}  # differences are reported, never judged
    first, _, _ = view(store, "as_first_reported")
    assert perimeter.acquisition_cash_tieout(first, std).set_index("fiscal_year").loc[2021].residual == Decimal(
        19_780_000)  # initial Dot's and Pretzels amounts  # fmt: skip


def test_cli_prints_the_report(tmp_path, capsys):
    path = str(tmp_path / "p.duckdb")
    build = ["build", "--companyfacts", str(FIXTURE), "--submissions", str(SUBMISSIONS), "--overrides",
             str(OVERRIDES), "--db", path, "--from-year", "2019"]  # fmt: skip
    assert cli.main(build) == 0
    assert cli.main(["perimeter", "--db", path, "--cik", str(HSY), "--basis", "latest"]) == 0
    out = capsys.readouterr().out
    assert "[latest] 9 perimeter events" in out and "11.84" in out and "not_disclosed" in out
    assert cli.main(["perimeter", "--db", path, "--cik", "999", "--basis", "latest"]) == cli.EXIT_NOT_FOUND


def _rewrite(tmp_path: Path, source: Path, change) -> Path:
    with open(source, newline="") as fh:
        reader = csv.DictReader(fh)
        rows, fields = list(reader), reader.fieldnames
    change(rows)
    path = tmp_path / source.name
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return path


@pytest.mark.parametrize(
    ("change", "message"),
    [(lambda rows: rows[0].update(kind="merger"), "kind"),
     (lambda rows: rows[0].update(quotes=""), "quotes"),
     (lambda rows: rows[0].update(consideration="402,160"), "whole number"),
     (lambda rows: rows[0].update(consideration_source=""), "go together"),
     (lambda rows: rows[2].update(allocation="final"), "no purchase price allocation"),
     (lambda rows: rows[1].update(closed_date="2019-09-24"), "differ between filings"),
     (lambda rows: rows.append(dict(rows[0])), "duplicate")],
)  # fmt: skip
def test_invalid_event_rows_are_rejected(tmp_path, change, message):
    with pytest.raises(ValueError, match=message):
        perimeter.read_events(_rewrite(tmp_path, EVENTS, change))


@pytest.mark.parametrize(
    ("change", "message"),
    [(lambda rows: rows[0].update(approximate=""), "approximate"),
     (lambda rows: next(r for r in rows if not r["contribution_pct"]).update(approximate="false"), "approximate"),
     (lambda rows: rows[0].update(period="FY2020"), "unknown period"),
     (lambda rows: rows[0].update(citation=""), "citation")],
)  # fmt: skip
def test_invalid_contribution_rows_are_rejected(tmp_path, change, message):
    with pytest.raises(ValueError, match=message):
        perimeter.read_contributions(_rewrite(tmp_path, CONTRIBUTIONS, change))


class _Text(HTMLParser):
    """Visible text of a filing document; block elements become line breaks."""

    def __init__(self):
        super().__init__()
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in ("script", "style")
        if tag in ("p", "div", "tr", "br", "li", "table"):
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" | ")

    def handle_endtag(self, tag):
        self.skip -= tag in ("script", "style")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


@pytest.mark.skipif(not RAW.exists(), reason="raw filings are local only (data/raw is not committed)")
def test_every_quote_appears_in_the_cited_filing():
    texts = {}
    for path in (EVENTS, CONTRIBUTIONS):
        with open(path, newline="") as fh:
            for r in csv.DictReader(fh):
                accession = r["accession"]
                if accession not in texts:
                    document = r["citation"].split(") ", 1)[1].split(",", 1)[0]
                    (source,) = RAW.glob(f"*{accession.replace('-', '')}__{document}")
                    parser = _Text()
                    parser.feed(source.read_text(errors="replace"))
                    texts[accession] = re.sub(r"\s+", " ", html.unescape("".join(parser.parts)).replace("\xa0", " "))
                missing = [q for q in r["quotes"].split(" || ") if q not in texts[accession]]
                assert not missing, f"{path.name} {accession}: {missing}"
    assert len(texts) == 9  # six 10-Ks and three 10-Qs


def test_fiscal_year_of_a_closing_date_follows_the_standardizer():
    assert st.fiscal_year_label(date(2021, 12, 13)) == 2021
    assert st.fiscal_year_label(date(2026, 1, 2)) == 2025  # first week of January belongs to the prior year
