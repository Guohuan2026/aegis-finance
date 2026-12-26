"""Treasury inputs (M4 slice 4a; Codex KKK, LLL; D-149): the concept map, statuses, point in time, the command."""

from __future__ import annotations

import csv
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from aegis import cli
from aegis.qa import gate as qa_gate
from aegis.treasury import inputs as tin
from aegis.universe import admit, rank
from aegis.xbrl import filing as xbrl_filing
from aegis.xbrl.filing import Fact, Filing, Role

ROLES = [
    Role("r/bs", "0000002 - Statement - Consolidated Balance Sheets", True),
    Role("r/is", "0000003 - Statement - Consolidated Statements of Income", True),
    Role("r/cf", "0000004 - Statement - Consolidated Statements of Cash Flows", True),
]
YEARS = [(date(y, 1, 1), date(y, 12, 31)) for y in (2023, 2024, 2025)]
END, PRIOR = date(2025, 12, 31), date(2024, 12, 31)
FY = YEARS[-1]
E = "0000000042"
HSY_ZIP = Path("data/raw/sec/2026-12-14-2/hsy/Archives__edgar__data__47111__000162828026008586__0001628280-26-"
               "008586-xbrl.zip")  # fmt: skip
M1 = Path("data/local/aegis_m1.duckdb")


def fact(concept, period, value, *, decimals=-3, entity=E, unit=tin.USD, dims=(), nil=False, caption=None):
    start, end = period if isinstance(period, tuple) else (None, period)
    return Fact(f"us-gaap:{concept}", None if value is None else Decimal(value), decimals, start, end, unit,
                tuple(dims), nil, None, None, entity, caption)  # fmt: skip


def make(bs=(), is_=(), cf=(), facts=(), roles=ROLES) -> Filing:
    base = [fact("Assets", d, 1000) for d in (PRIOR, END)]
    base += [fact(c, p, 10) for p in YEARS for c in ("NetIncomeLoss", "NetCashProvidedByUsedInOperatingActivities")]
    calc = {"r/bs": [("us-gaap:Assets", "us-gaap:OtherAssetsNoncurrent", Decimal(1))],
            "r/is": [("us-gaap:NetIncomeLoss", "us-gaap:OtherNonoperatingIncomeExpense", Decimal(1))],
            "r/cf": [("us-gaap:NetCashProvidedByUsedInOperatingActivities", "us-gaap:NetIncomeLoss",
                      Decimal(1))]}  # fmt: skip
    pres = {r: [("us-gaap:StatementLineItems", f"us-gaap:{c}") for c in lines]
            for r, lines in (("r/bs", bs), ("r/is", is_), ("r/cf", cf))}  # fmt: skip
    return Filing(Path("x.zip"), "x.htm", [*base, *facts], roles, calc, {}, [], pres)


def got_for(filing: Filing, cik: int = 42) -> tin.Extract:
    return tin.extract(filing, tin.read_map(), cik=cik, accession="0000000042-26-000001", map_digest="d")


# --- the map ---------------------------------------------------------------------------------------------------


def test_the_map_is_the_approved_one_and_reads():
    measures = tin.read_map()
    assert tin.map_sha256() == tin.APPROVED_MAP_SHA256  # LLL4: any change needs a new decision
    names = {m.name for m in measures}
    assert {"cash", "receivables", "inventory", "payables", "payables_and_accrued", "revenue", "cost_of_sales", "cfo",
            "capex", "dividends", "dividends_common", "maturity_year_1"} <= names  # fmt: skip
    concepts = [c for m in measures for c in m.concepts]
    assert len(concepts) == len(set(concepts))


MAP_TEXT = tin.MAP.read_text() if tin.MAP.exists() else ""


@pytest.mark.parametrize(
    ("old", "new", "why"),
    [
        ("measure,rank,concept", "measure,rank,concept_name", "header"),
        ("payables,2,us-gaap:AccountsPayableTradeCurrent", "payables,2,us-gaap:AccountsPayableCurrent", "mapped twice"),
        ("payables,2,us-gaap:AccountsPayableTradeCurrent", "payables,3,us-gaap:AccountsPayableTradeCurrent", "ranks"),
        (
            "payables,2,us-gaap:AccountsPayableTradeCurrent,balance_sheet,instant,positive",
            "payables,2,us-gaap:AccountsPayableTradeCurrent,balance_sheet,instant,any",
            "differ between rows",
        ),
        (
            "inventory,1,us-gaap:InventoryNet,balance_sheet,instant",
            "inventory,1,us-gaap:InventoryNet,balance_sheet,duration",
            "is instant",
        ),
        ("ThereafterX", "", "never matches"),
        (
            "maturity_year_2,1,us-gaap:LongTermDebtMaturitiesRepaymentsOfPrincipalInYearTwo,note,instant,positive,,",
            "maturity_year_2,1,us-gaap:LongTermDebtMaturitiesRepaymentsOfPrincipalInYearTwo,note,instant,positive,x,",
            "family pattern",
        ),
        (
            "operating_income,1,us-gaap:OperatingIncomeLoss,income_statement,duration,any,OperatingIncome|OperatingProfit"
            "|OperatingLoss,",
            "operating_income,1,us-gaap:OperatingIncomeLoss,income_statement,duration,any,(,",
            "does not compile",
        ),
        (
            "cfo,1,us-gaap:NetCashProvidedByUsedInOperatingActivities,cash_flow,duration,any,OperatingActivities,"
            "Net cash from operating activities",
            "cfo,1,us-gaap:NetCashProvidedByUsedInOperatingActivities,cash_flow,duration,any,OperatingActivities, ",
            "definition is empty",
        ),
        ("cfo,1,us-gaap:", "CFO,1,us-gaap:", "lower_snake_case"),
        ("cfo,1,us-gaap:NetCash", "cfo,1,hsy:NetCash", "us-gaap concept"),
        ("cfo,1,us-gaap:NetCash", "cfo,one,us-gaap:NetCash", "whole number"),
        (
            "cfo,1,us-gaap:NetCashProvidedByUsedInOperatingActivities,cash_flow,duration,any",
            "cfo,1,us-gaap:NetCashProvidedByUsedInOperatingActivities,cash_flow,duration,sometimes",
            "not recognized",
        ),
    ],
)
def test_the_map_is_checked(tmp_path, old, new, why):
    if old == "ThereafterX":  # a statement measure without a family pattern
        old = ",income_statement,duration,any,OperatingIncome|OperatingProfit|OperatingLoss,"
        new = ",income_statement,duration,any,,"
    assert MAP_TEXT.count(old) == 1, old
    path = tmp_path / "map.csv"
    path.write_text(MAP_TEXT.replace(old, new))
    with pytest.raises(ValueError, match=why if why != "never matches" else "needs a family pattern"):
        tin.read_map(path)


# --- statuses --------------------------------------------------------------------------------------------------


def statuses_filing() -> Filing:
    return make(
        bs=["Cash", "InventoryNet", "AccountsPayableAndAccruedLiabilitiesCurrent", "ShortTermBorrowings", "Assets"],
        is_=["Revenues", "OperatingIncomeLoss", "CostOfRevenue", "InterestExpense", "NetIncomeLoss"],
        cf=["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsOfDividendsCommonStock",
            "PaymentsForRepurchaseOfPreferredStockAndPreferenceStock", "NetCashProvidedByUsedInOperatingActivities"],
        facts=[
            fact("Cash", END, 70), fact("Cash", PRIOR, 60),
            fact("InventoryNet", END, 100, caption="Inventories"), fact("InventoryNet", PRIOR, 90),
            fact("AccountsPayableAndAccruedLiabilitiesCurrent", END, 50),
            fact("AccountsPayableAndAccruedLiabilitiesCurrent", PRIOR, 40),
            fact("AccountsReceivableNetCurrent", END, 30), fact("AccountsReceivableNetCurrent", PRIOR, 20),
            fact("ShortTermBorrowings", END, 5),
            fact("Revenues", FY, 900), fact("OperatingIncomeLoss", FY, -5),
            fact("CostOfRevenue", FY, 600, decimals=0), fact("CostOfRevenue", FY, 650, decimals=0),
            fact("InterestExpense", FY, None, nil=True),
            fact("PaymentsToAcquirePropertyPlantAndEquipment", FY, -12),
            fact("PaymentsOfDividendsCommonStock", FY, 8),
            fact("LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths", END, 7, decimals=None),
            fact("LongTermDebtMaturitiesRepaymentsOfPrincipalInYearTwo", END, 3, dims=[("us-gaap:DebtInstrumentAxis",
                                                                                         "x:NoteMember")]),
        ],
    )  # fmt: skip


def test_each_status_from_the_statement_and_its_notes():
    got = got_for(statuses_filing())
    assert got.problems == [] or all("fiscal years" not in p for p in got.problems)
    assert got.fiscal_year_end == END and got.entity == E

    def s(measure, offset=0):
        v = got.get(measure, offset)
        return v.status, v.value

    assert s("cash") == ("reported", Decimal(70)) and s("cash", -1) == ("reported", Decimal(60))
    assert s("inventory") == ("reported", Decimal(100)) and got.get("inventory").caption == "Inventories"
    # LLL3: accounts payable and accrued liabilities is its own measure, never trade payables
    assert s("payables") == ("other_measure", None)
    assert "payables_and_accrued" in got.get("payables").detail
    assert s("payables_and_accrued") == ("reported", Decimal(50))
    # tagged in a note for the statement's own period: used, flagged
    assert s("receivables") == ("off_statement", Decimal(30)) and s("receivables", -1)[0] == "off_statement"
    # nothing of the kind on the statement: absent, never zero
    assert s("short_term_investments") == ("absent", None)
    # presented but not tagged for the prior year end
    assert s("short_term_borrowings") == ("reported", Decimal(5))
    assert s("short_term_borrowings", -1)[0] == "missing"
    assert "not tagged for this period" in got.get("short_term_borrowings", -1).detail
    assert s("revenue") == ("reported", Decimal(900))
    assert s("operating_income") == ("reported", Decimal(-5))  # a loss is a legitimate value (LLL2)
    assert s("cost_of_sales")[0] == "conflict" and "disagree" in got.get("cost_of_sales").detail
    assert s("interest_expense")[0] == "missing" and "no usable value" in got.get("interest_expense").detail
    assert s("capex") == ("unexpected_sign", Decimal(-12))
    assert s("dividends") == ("other_measure", None) and s("dividends_common") == ("reported", Decimal(8))
    # a family concept the map does not cover: absence is not confirmed
    assert s("buybacks")[0] == "unmapped"
    assert "PaymentsForRepurchaseOfPreferredStockAndPreferenceStock" in got.get("buybacks").detail
    assert s("maturity_year_1") == ("reported", Decimal(7)) and got.get("maturity_year_1").decimals is None
    assert s("maturity_year_2") == ("not_tagged", None)  # tagged only by member: not the total
    # periods: three fiscal years of flows, two balance sheet dates, notes at the latest year end only
    assert {v.offset for v in got.values if v.measure == "revenue"} == {0, -1, -2}
    assert {v.offset for v in got.values if v.measure == "cash"} == {0, -1}
    assert {v.offset for v in got.values if v.measure == "maturity_year_1"} == {0}


def test_also_presented_concepts_are_named_and_precedence_holds():
    f = make(bs=["CashAndCashEquivalentsAtCarryingValue", "Cash", "Assets"],
             facts=[fact("CashAndCashEquivalentsAtCarryingValue", END, 9), fact("Cash", END, 8)])  # fmt: skip
    v = got_for(f).get("cash")
    assert (v.status, v.value, v.concept) == ("reported", Decimal(9), "us-gaap:CashAndCashEquivalentsAtCarryingValue")
    assert "also presented: us-gaap:Cash" in v.detail


def test_another_entity_another_unit_and_other_periods_are_not_used():
    f = make(bs=["InventoryNet", "Assets"],
             facts=[fact("InventoryNet", END, 100, entity="0000000099"),
                    fact("InventoryNet", PRIOR, 90, unit="iso4217:EUR"),
                    fact("AccountsReceivableNetCurrent", date(2025, 6, 30), 5),
                    fact("ShortTermInvestments", END, 4,
                         dims=[("srt:ConsolidationItemsAxis", "srt:ParentCompanyMember")])])  # fmt: skip
    got = got_for(f)
    assert got.get("inventory").status == "missing" and "another entity" in got.get("inventory").detail
    assert got.get("inventory", -1).status == "missing" and "other than USD" in got.get("inventory", -1).detail
    assert got.get("receivables").status == "absent"  # a mid-year fact is not the statement's period
    assert got.get("short_term_investments").status == "absent"  # a member fact is not the consolidated total
    other = got_for(f, cik=7)
    assert any("entity 0000000007" in p for p in other.problems)


def test_the_filer_is_the_first_entity_of_the_document_when_two_are_tagged_as_often():
    """Only used when no CIK is given; the facts come in the order of the document (D-238)."""
    a, b = (Fact("us-gaap:Assets", Decimal(1), 0, None, END, tin.USD, entity=e) for e in ("0000000042", "0000000007"))
    of = lambda *facts: tin._entity(Filing(Path("."), "x", list(facts), [], {}, {}), None)  # noqa: E731
    assert (of(a, b), of(b, a), of(a, b, b), of()) == ("0000000042", "0000000007", "0000000007", "")


def test_a_statement_role_not_identified_leaves_its_measures_missing():
    f = make(facts=[fact("InventoryNet", END, 100)], roles=ROLES[1:])
    got = got_for(f)
    assert any(p.startswith("balance_sheet: no anchored statement role") for p in got.problems)
    assert got.get("inventory").status == "missing" and "not identified" in got.get("inventory").detail
    f = make(facts=[fact("Revenues", FY, 1)], roles=[ROLES[0], ROLES[2]])
    got = got_for(f)
    assert got.get("revenue").status == "missing" and "not identified" in got.get("revenue").detail


def test_the_caption_is_the_first_cell_of_the_fact_row():
    from lxml import etree

    from aegis.xbrl.filing import _caption

    class ModelInlineFact(etree.ElementBase):
        pass

    parser = etree.XMLParser()
    parser.set_element_class_lookup(etree.ElementDefaultClassLookup(element=ModelInlineFact))
    page = ('<html xmlns="http://www.w3.org/1999/xhtml"><body><p>x</p><table><tr><td> </td><td>Accounts '
            "<b>payable</b></td><td><span>1,234</span></td></tr></table></body></html>")  # fmt: skip
    root = etree.fromstring(page, parser)
    ns = "{http://www.w3.org/1999/xhtml}"
    assert _caption(root.find(f".//{ns}span")) == "Accounts payable"
    assert _caption(root.find(f".//{ns}p")) is None
    assert _caption(object()) is None


# --- point in time ---------------------------------------------------------------------------------------------


def zip_for(accession: str) -> Path:
    return Path(f"Archives__edgar__data__42__{accession.replace('-', '')}__{accession}-xbrl.zip")


TEN_KS = [
    rank.TenK("0000000042-26-000001", date(2025, 12, 31), date(2026, 2, 17), datetime(2026, 2, 17, 21, 5, tzinfo=UTC)),
    rank.TenK("0000000042-25-000001", date(2024, 12, 31), date(2025, 2, 18), datetime(2025, 2, 18, 11, 0, tzinfo=UTC)),
    rank.TenK("0000000042-24-000001", date(2023, 12, 31), date(2024, 2, 20), None),
]


def test_the_latest_10k_usable_at_the_as_of_close_is_chosen():
    zips = [zip_for(k.accession) for k in TEN_KS]
    pick = tin.choose(42, "X", zips, TEN_KS, date(2026, 11, 28))
    assert pick.accession == "0000000042-26-000001" and pick.zip == zips[0]
    # accepted after the 2026-02-17 close: first usable at the next close, not that day's
    assert tin.choose(42, "X", zips, TEN_KS, date(2026, 2, 17)).accession == "0000000042-25-000001"
    assert tin.choose(42, "X", zips, TEN_KS, date(2026, 2, 18)).accession == "0000000042-26-000001"
    # no acceptance time: usable from the first close strictly after the filing date (D-022)
    assert tin.choose(42, "X", zips[2:], TEN_KS, date(2024, 2, 20)).zip is None
    assert tin.choose(42, "X", zips[2:], TEN_KS, date(2024, 2, 21)).accession == "0000000042-24-000001"
    assert "none of its gated 10-Ks" in tin.choose(42, "X", zips, TEN_KS, date(2024, 1, 2)).why
    stray = tin.choose(42, "X", [zip_for("0000000042-26-000009")], TEN_KS, date(2026, 11, 28))
    assert stray.zip is None and "not among" in stray.why


def test_staleness_and_coverage():
    assert tin.staleness_days(END, date(2026, 11, 28)) == 331  # to the 2026-11-27 close
    assert tin.staleness_days(None, date(2026, 11, 28)) is None
    measures = tin.read_map()
    cov = tin.coverage([got_for(statuses_filing()), got_for(make())], measures)
    assert cov["cash"]["reported"] == 1 and cov["cash"]["absent"] == 1
    assert sum(cov["revenue"].values()) == 2


def test_reconcile_against_m1_facts(tmp_path):
    db = tmp_path / "m1.duckdb"
    con = duckdb.connect(str(db))
    con.execute("create table fact (cik integer, taxonomy varchar, concept varchar, unit varchar, value decimal(38,6),"
                " period_start date, period_end date, accession varchar)")  # fmt: skip
    acc = "0000000042-26-000001"
    con.execute("insert into fact values (42, 'us-gaap', 'InventoryNet', 'USD', 100, null, '2025-12-31', ?),"
                "(42, 'us-gaap', 'Revenues', 'USD', 901, '2025-01-01', '2025-12-31', ?)", [acc, acc])  # fmt: skip
    con.close()
    checked = {(v.measure, v.offset): s for v, s in tin.reconcile(got_for(statuses_filing()), db, 42)}
    assert checked[("inventory", 0)] == "match"
    assert checked[("revenue", 0)].startswith("differs: M1 901")
    assert checked[("inventory", -1)] == "not in M1"
    assert ("payables", 0) not in checked  # only usable values are reconciled


# --- the command -----------------------------------------------------------------------------------------------


@pytest.fixture
def universe(monkeypatch, tmp_path):
    zips = [tmp_path / zip_for(k.accession).name for k in TEN_KS]
    place = {"position": "3", "tier": "primary", "cik": "42", "name": "EXAMPLE  CORP", "sic_group": "D manufacturing"}
    judged = admit.Judged(place, qa_gate.Issuer("cik42", [qa_gate.Year(z) for z in zips], []))
    outcome = admit.Outcome([judged], [judged.ranked()], "met", "", [])
    seen = {}

    def judge(*a, **k):
        seen["judge"] = True
        return outcome

    monkeypatch.setattr(admit, "judge", judge)
    monkeypatch.setattr(admit, "read_defects", lambda p: {})
    monkeypatch.setattr(admit, "read_reviews", lambda p: [])
    monkeypatch.setattr(cli.universe_filings, "require_approved", lambda *a: "sha")
    monkeypatch.setattr(cli.universe_filings, "read_ranked", lambda p: [place])
    monkeypatch.setattr(cli.universe_filings, "issuer_ten_ks", lambda cik, raw: TEN_KS)
    monkeypatch.setattr(cli.xbrl_taxonomy, "verify", lambda c, m: [])

    def load(path, cache, manifest):
        seen["loaded"] = path
        return statuses_filing()

    monkeypatch.setattr(xbrl_filing, "load_zip", load)
    return outcome, seen, zips


def test_the_universe_run_reads_each_counted_issuers_chosen_10k(universe, tmp_path, capsys):
    _, seen, zips = universe
    out = tmp_path / "inputs.csv"
    assert cli.main(["treasury", "inputs", "--write", str(out)]) == 0
    text = capsys.readouterr().out
    assert seen["judge"] and seen["loaded"] == zips[0]
    assert "1 issuers count" in text and "EXAMPLE CORP" in text and "0000042-26-000001" in text
    assert f"map {tin.APPROVED_MAP_SHA256[:12]} (approved)" in text
    assert "coverage at each issuer's latest fiscal year (1 issuers)" in text
    rows = list(csv.DictReader(out.open()))
    assert list(rows[0]) == tin.CSV_FIELDS
    inv = next(r for r in rows if r["measure"] == "inventory" and r["offset"] == "0")
    assert inv["value"] == "100" and inv["status"] == "reported" and inv["map_sha256"] == tin.APPROVED_MAP_SHA256
    assert inv["staleness_days"] == "331" and inv["accession"] == "0000000042-26-000001"
    # an earlier date chooses the earlier filing and says membership is the cutoff's
    assert cli.main(["treasury", "inputs", "--as-of", "2026-02-17"]) == 0
    text = capsys.readouterr().out
    assert seen["loaded"] == zips[1] and "not at 2026-02-17" in text


def test_the_universe_run_refuses(universe, tmp_path, capsys):
    outcome, _, _ = universe
    other = tmp_path / "map.csv"
    other.write_text(tin.MAP.read_text().replace("Net cash from operating activities", "Net operating cash", 1))
    assert cli.main(["treasury", "inputs", "--map", str(other)]) == cli.EXIT_QA_FAILED
    assert "not the approved map" in capsys.readouterr().err
    assert cli.main(["treasury", "inputs", "--as-of", "2026-11-30"]) == cli.EXIT_NOT_FOUND
    assert "after the universe cutoff" in capsys.readouterr().err
    outcome.status = "spent"
    assert cli.main(["treasury", "inputs"]) == cli.EXIT_QA_FAILED
    assert "universe condition is not met" in capsys.readouterr().err


def test_one_zip_as_a_reference_check(universe, tmp_path, capsys, monkeypatch):
    db = tmp_path / "m1.duckdb"
    con = duckdb.connect(str(db))
    con.execute("create table fact (cik integer, taxonomy varchar, concept varchar, unit varchar, value decimal(38,6),"
                " period_start date, period_end date, accession varchar)")  # fmt: skip
    con.close()
    z = tmp_path / zip_for("0000000042-26-000001").name
    out = tmp_path / "one.csv"
    code = cli.main(["treasury", "inputs", "--zip", str(z), "--reconcile", str(db), "--write", str(out)])
    text = capsys.readouterr().out
    assert code == 0 and "entity 0000000042, fiscal year end 2025-12-31" in text
    assert "0 of" in text and "not in M1" in text
    assert any(r["measure"] == "inventory" for r in csv.DictReader(out.open()))
    monkeypatch.setattr(tin, "reconcile", lambda got, db, cik: [(got.get("inventory"), "differs: M1 1")])
    assert cli.main(["treasury", "inputs", "--zip", str(z), "--reconcile", str(db)]) == cli.EXIT_QA_FAILED


# --- Hershey, the reference (LLL5): real filing, M1 and the printed statements ---------------------------------


@pytest.mark.skipif(not (HSY_ZIP.exists() and M1.exists()), reason="needs the raw snapshot and the M1 store")
def test_hershey_fy2025_matches_m1_and_its_printed_statements():
    got = tin.extract(xbrl_filing.load_zip(HSY_ZIP), tin.read_map(), cik=47111, accession="0001628280-26-008586",
                      map_digest=tin.map_sha256())  # fmt: skip
    assert got.problems == [] and got.fiscal_year_end == date(2025, 12, 31)
    checked = tin.reconcile(got, M1, 47111)
    assert len(checked) == 53 and {s for _, s in checked} == {"match"}
    # selected values against the caption printed beside them in the statements (both paths could pick the
    # wrong concept; the printed caption shows the line is the one the measure means)
    printed = {
        "revenue": ("Net sales", "11692576000"),
        "cost_of_sales": ("Cost of sales", "7769885000"),
        "operating_income": ("Operating profit", "1441528000"),
        "receivables": ("Accounts receivable—trade, net", "729547000"),
        "inventory": ("Inventories", "1429254000"),
        "payables": ("Accounts payable", "1255701000"),
        "short_term_borrowings": ("Short-term debt", "218546000"),
        "cfo": ("Net cash provided by operating activities", "2277367000"),
        "capex": ("Capital additions (including software)", "454622000"),
        "dividends_common": ("Cash dividends paid", "1085296000"),
    }
    for measure, (caption, value) in printed.items():
        v = got.get(measure)
        assert (v.status, v.caption, format(v.value, "f")) == ("reported", caption, value), measure
    assert got.get("interest_expense").status == "off_statement"
    assert got.get("dividends").status == "other_measure" and got.get("cash").status == "other_measure"
