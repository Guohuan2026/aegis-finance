"""Slice 7a: the Power BI star schema (D-168, Codex ZZZ) on synthetic multi-year and reference fixtures. The book
in it is SIMULATED."""

from __future__ import annotations

import copy
import csv
import json
from pathlib import Path

import duckdb
import pytest

from aegis.export import powerbi as pb
from aegis.monitor.rules import SIGNALS
from aegis.portfolio.exposures import G4_NOTE, G4_NOTES

with open("data/curated/monitor_rules.csv") as fh:
    RULES = list(csv.DictReader(fh))
RANKED = [{"cik": "0000000011", "sic_group": "D manufacturing"}, {"cik": "22", "sic_group": "F-G trade"},
          {"cik": "33", "sic_group": "D manufacturing"}]  # fmt: skip
ISSUERS = [
    ("11", "ALPHA CO", "1", "on"),
    ("22", "BETA CO", "2", "indeterminate"),
    ("33", "GAMMA CO", "3", "not assessed"),
]
DIMS = {r["signal"]: r["dimension"] for r in RULES}


def watch_rows():
    rows = []
    for cik, name, pos, watch in [*ISSUERS, ("47111", "Hershey", "", "indeterminate")]:
        ref = "yes" if cik == "47111" else "no"
        for s in SIGNALS:
            state = "fired" if (watch == "on" and s in ("S2", "S3")) else "unavailable" if s == "S4" else "cleared"
            rows.append({"cik": cik, "name": name, "position": pos, "tier": "primary", "counted": "yes" if ref == "no"
                         else "no", "reference": ref, "watch": watch, "watch_why": f"why {watch}", "signal": s,
                         "dimension": DIMS[s], "state": state, "accession": "0000000001-26-000001",
                         "prior_accession": "0000000001-25-000001", "proxy": "no", "bound": "", "why": ""})  # fmt: skip
    return rows


def treasury_rows():
    rows = []
    for cik, name, _, _ in ISSUERS:
        for fye in ("2024-12-31", "2025-12-31"):  # two fiscal years: the same figure twice per issuer
            for figure, unit, value in (("dso", "days", "31.25"), ("ratio", "x", ""), ("need", "USD", "-12000000.5")):
                rows.append({"cik": cik, "name": name, "tool": "funding" if unit != "x" else "leverage",
                             "figure": figure, "stress": "", "bucket": "", "scope": "", "unit": unit, "label": "",
                             "fiscal_year_end": fye, "accession": f"0000000{cik}-26-000001", "value": value[:6],
                             "value_unrounded": value, "available": "yes" if value else "no", "proxy": "",
                             "overlap": "", "source": "s" if value else "", "why": "" if value else "absent",
                             "map_sha256": "m"})  # fmt: skip
    return rows


def exposure_rows():
    out = []
    for cik, _, _, watch in ISSUERS:
        for f, c, d in (("term_loan", 100, 100), ("revolver", 300, 120)):
            out.append({"simulated": "true", "basis": "simulated, seed 1", "g4_note": G4_NOTE, "cik": int(cik),
                        "facility_id": f"{cik}-{f}", "facility": f, "commitment": str(c), "funded": str(d),
                        "undrawn": str(c - d), "maturity_bucket": "1-3y", "currency": "USD",
                        "watch": watch})  # fmt: skip
    return out


def sources():
    return ({"rows": treasury_rows()}, {"rows": watch_rows(), "count": {"counted": []}}, {"rows": exposure_rows()})


@pytest.fixture
def tables():
    t, w, x = sources()
    return pb.build(t, w, x, RANKED, RULES)


def test_the_tables_and_their_keys(tables):
    assert pb.problems(tables) == []
    counts = {k: len(v) for k, v in tables.items()}
    assert counts == {"dim_issuer": 4, "dim_signal": 7, "dim_watch_state": 4, "dim_facility_type": 3, "dim_figure": 3,
                      "fact_treasury": 18, "fact_signal": 28, "fact_watch": 4, "fact_exposure": 6}  # fmt: skip
    assert all(r["issuer_key"] == "11" for r in tables["fact_treasury"][:6])  # CIK as text, no leading zeros


def test_admission_eligibility_and_final_count_are_distinct(tables):
    by = {r["issuer_key"]: r for r in tables["dim_issuer"]}
    assert (by["11"]["admitted"], by["11"]["monitor_eligible"], by["11"]["final_count"]) == (True, True, False)
    assert by["33"]["monitor_eligible"] is False and by["33"]["sic_group"] == "D manufacturing"
    ref = by["47111"]
    assert ref["reference"] and not ref["admitted"] and ref["position"] is None and ref["sic_group"] is None
    t, w, x = sources()
    w["count"] = {"counted": ["22"]}
    by = {r["issuer_key"]: r for r in pb.build(t, w, x, RANKED, RULES)["dim_issuer"]}
    assert {k for k, r in by.items() if r["final_count"]} == {"22"}
    assert by["11"]["monitor_eligible"] and not by["11"]["final_count"]  # eligible, yet not counted


def test_the_treasury_key_needs_the_fiscal_year_end(tables):
    keys = [(r["issuer_key"], r["figure_key"]) for r in tables["fact_treasury"]]
    assert len(set(keys)) == len(keys) // 2  # two years per issuer-figure pair
    t, w, x = sources()
    t["rows"] = [r | {"fiscal_year_end": "2025-12-31"} for r in t["rows"]]
    assert any("duplicate keys" in p for p in pb.problems(pb.build(t, w, x, RANKED, RULES)))


def test_unavailable_values_stay_null_and_exact_text_is_kept(tables):
    rows = tables["fact_treasury"]
    gaps = [r for r in rows if not r["available"]]
    assert len(gaps) == 6 and all(r["value"] is None and r["value_text"] is None for r in gaps)
    need = next(r for r in rows if r["figure_key"].startswith("funding|need"))
    assert need["value_text"] == "-12000000.5" and need["value"] == -12000000.5


def test_inconsistent_inputs_are_refused():
    t, w, x = sources()
    t["rows"][0] = t["rows"][0] | {"available": "yes", "value_unrounded": ""}
    with pytest.raises(ValueError, match="availability and value disagree"):
        pb.build(t, w, x, RANKED, RULES)
    t, w, x = sources()
    t["rows"][3] = t["rows"][3] | {"unit": "USD"}
    with pytest.raises(ValueError, match="unit or label differ"):
        pb.build(t, w, x, RANKED, RULES)
    t, w, x = sources()
    w["rows"][2] = w["rows"][2] | {"watch": "off"}
    with pytest.raises(ValueError, match="disagree on watch"):
        pb.build(t, w, x, RANKED, RULES)
    t, w, x = sources()
    x["rows"][0] = x["rows"][0] | {"watch": "off"}
    with pytest.raises(ValueError, match="differs from the watchlist"):
        pb.build(t, w, x, RANKED, RULES)
    t, w, x = sources()
    x["rows"][0] = x["rows"][0] | {"simulated": "false"}
    with pytest.raises(ValueError, match="not flagged simulated"):
        pb.build(t, w, x, RANKED, RULES)
    t, w, x = sources()
    with pytest.raises(ValueError, match="not in the ranked list"):
        pb.build(t, w, x, RANKED[:2], RULES)
    with pytest.raises(ValueError, match="not a CIK"):
        pb._cik("12a")


def test_problems_finds_broken_keys_links_and_labels(tables):
    bad = copy.deepcopy(tables)
    bad["fact_signal"][0]["signal"] = "S9"
    bad["fact_exposure"][0]["watch_state"] = "off"
    bad["fact_exposure"][1]["funded"] += 1
    bad["dim_issuer"][0]["name"] = None
    bad["fact_watch"].append(dict(bad["fact_watch"][0]))
    found = " | ".join(pb.problems(bad))
    for text in ("fact_signal.signal", "watch state differs from fact_watch", "funded + undrawn", "dim_issuer.name",
                 "fact_watch: 1 duplicate keys"):  # fmt: skip
        assert text in found
    ref = copy.deepcopy(tables)
    ref["fact_exposure"][0]["issuer_key"] = "47111"
    assert any("reference issuer has a book" in p for p in pb.problems(ref))
    cols = copy.deepcopy(tables)
    cols["dim_signal"][0]["extra"] = 1
    assert any("columns" in p for p in pb.problems(cols))
    assert pb.problems({"dim_issuer": []})[0].startswith("tables")


def test_every_relationship_is_many_to_one_from_a_dimension_key():
    for r in pb.RELATIONSHIPS:
        assert pb.TABLES[r.fact].kind == "fact" and pb.TABLES[r.dimension].kind == "dimension"
        assert pb.TABLES[r.dimension].key == (r.key,)
        assert r.column in pb.TABLES[r.fact].names
    linked = {(r.fact, r.dimension) for r in pb.RELATIONSHIPS}
    assert ("fact_watch", "dim_watch_state") in linked and ("fact_exposure", "dim_watch_state") in linked


def test_the_measures_in_sql(tables):
    v = pb.measure_values(tables)
    assert v["Simulated funded exposure (USD)"] == 3 * 220 and v["Simulated undrawn commitment (USD)"] == 3 * 180
    assert v["Simulated commitment (USD)"] == 3 * 400 and v["Issuers on the watchlist"] == 1
    assert v["Monitor-eligible issuers"] == 2 and v["Unavailable treasury values"] == 6
    assert all("Simulated" in m.name for m in pb.MEASURES if m.table == "fact_exposure")
    assert not any("fact_treasury[value]" in m.dax for m in pb.MEASURES)  # never summed across units


def test_a_measure_summing_mixed_units_is_a_problem(tables, monkeypatch):
    m = pb.Measure("Total treasury", "fact_treasury", "SUM(fact_treasury[value])", "select 1", "x")
    monkeypatch.setattr(pb, "MEASURES", (*pb.MEASURES, m))
    assert any("across units" in p for p in pb.problems(tables))


def test_every_watch_and_exposure_row_carries_its_labels(tables):
    for r in tables["fact_exposure"]:
        assert r["simulated"] is True and r["basis"] and r["g4_note"] == G4_NOTE and r["disclaimer"] == pb.DISCLAIMER
    assert all(r["disclaimer"] == pb.DISCLAIMER and r["g4_note"] == G4_NOTE for r in tables["fact_watch"])
    assert all(r["simulated"] is True for r in tables["dim_facility_type"])
    assert {r["issuer_key"]: r["fired_dimensions"] for r in tables["fact_watch"]}["11"] == 2


def test_the_g4_note_is_the_books_own(tmp_path):
    t, w, x = sources()
    x["rows"] = [r | {"g4_note": G4_NOTES["v2"]} for r in x["rows"]]
    tables = pb.build(t, w, x, RANKED, RULES)
    assert {r["g4_note"] for name in ("fact_watch", "fact_exposure") for r in tables[name]} == {G4_NOTES["v2"]}
    assert pb.write(tables, tmp_path / "powerbi", {}, "v2")["g4_note"] == G4_NOTES["v2"]
    x["rows"][0]["g4_note"] = G4_NOTE
    with pytest.raises(ValueError, match="carries 2 different G4 notes"):
        pb.build(t, w, x, RANKED, RULES)
    tables["fact_watch"][0]["g4_note"] = G4_NOTE
    assert "the watch and exposure rows carry 2 different G4 notes" in pb.problems(tables)


def test_an_admitted_issuer_without_figures_or_a_book_is_a_problem(tables):
    for fact in ("fact_treasury", "fact_exposure"):
        short = tables | {fact: [r for r in tables[fact] if r["issuer_key"] != "33"]}
        assert f"{fact}: 1 admitted issuers have no row, first 33" in pb.problems(short)


def test_design_v2_keeps_its_own_unlogged_folder(tables, tmp_path):
    folder = tmp_path / "v2"
    first = pb.write(tables, folder, {"a": 1}, "v2")
    kept = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir()}
    assert first["design"] == "v2" and pb.write(tables, folder, {"a": 1}, "v2") == first
    with pytest.raises(ValueError, match="exists with other content"):
        pb.write(tables, folder, {"a": 2}, "v2")
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir()} == kept
    assert [p.name for p in tmp_path.iterdir()] == ["v2"]
    assert "design" not in pb.write(tables, tmp_path / "v1", {})  # v1's manifest stays as it was logged


def test_an_export_leaves_another_runs_folder_alone(tables, tmp_path, monkeypatch):
    for name in ("powerbi.staging", ".powerbi.abc"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "file").write_text("another run")
    pb.write(tables, tmp_path / "powerbi", {})
    monkeypatch.setattr(pb, "MEASURES", (*pb.MEASURES, pb.Measure("m", "fact_watch", "x", "select no_such", "x")))
    with pytest.raises(duckdb.Error):
        pb.write(tables, tmp_path / "second", {})  # a run that fails half way removes only its own folder
    assert sorted(p.name for p in tmp_path.iterdir()) == [".powerbi.abc", "powerbi", "powerbi.staging"]
    assert all((tmp_path / n / "file").read_text() == "another run" for n in ("powerbi.staging", ".powerbi.abc"))


def test_an_export_made_again_must_have_the_logged_manifest(tables, tmp_path):
    pb.write(tables, tmp_path / "first", {"a": 1}, "v2")
    logged = pb._sha(tmp_path / "first" / "manifest.json")
    with pytest.raises(ValueError, match="this export is not the logged one"):
        pb.write(tables, tmp_path / "again", {"a": 2}, "v2", logged)
    assert not (tmp_path / "again").exists()
    pb.write(tables, tmp_path / "again", {"a": 1}, "v2", logged)
    assert pb._bytes(tmp_path / "again") == pb._bytes(tmp_path / "first")


def test_write_publishes_csv_parquet_and_manifest_together(tables, tmp_path):
    folder = tmp_path / "powerbi"
    m = pb.write(tables, folder, {"treasury": "t"})
    assert [p.name for p in tmp_path.iterdir()] == ["powerbi"]  # no temporary folder left
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        [f"{t}.{e}" for t in pb.TABLES for e in ("csv", "parquet")] + ["manifest.json"])  # fmt: skip
    saved = json.loads((folder / "manifest.json").read_text())
    assert saved["simulated_exposures"] is True and saved["dax_verified"] is False and saved["g4_note"] == G4_NOTE
    assert saved["sources"] == {"treasury": "t"} and saved["measures"]["Issuers on the watchlist"] == "1"
    con = duckdb.connect()
    for t in pb.SCHEMA:
        csv_path, pq = folder / f"{t.name}.csv", folder / f"{t.name}.parquet"
        assert csv_path.read_text().splitlines()[0] == ",".join(t.names)  # header first
        assert m["files"][csv_path.name]["rows"] == len(tables[t.name])
        types = {c.name: pb.TYPES[c.type] for c in t.columns}
        a = con.execute(f"select * from read_csv('{csv_path}', header=true, columns={types}) order by all").fetchall()
        b = con.execute(f"select * from read_parquet('{pq}') order by all").fetchall()
        assert a == b, t.name
    cols = dict(con.execute(f"describe select * from read_parquet('{folder / 'fact_treasury.parquet'}')").fetchall()
                [i][:2] for i in range(11))  # fmt: skip
    assert cols["issuer_key"] == "VARCHAR" and cols["fiscal_year_end"] == "DATE" and cols["value"] == "DOUBLE"


def test_write_refuses_problems_and_never_overwrites(tables, tmp_path):
    bad = copy.deepcopy(tables)
    bad["fact_signal"][0]["signal"] = "S9"
    with pytest.raises(ValueError, match="has problems"):
        pb.write(bad, tmp_path / "a", {})
    assert not (tmp_path / "a").exists()
    pb.write(tables, tmp_path / "b", {})
    with pytest.raises(ValueError, match="never overwrites"):
        pb.write(tables, tmp_path / "b", {})


def test_the_dictionary_matches_the_schema():
    text = pb.dictionary()
    assert "SIMULATED" in text and "where G4 stood" in text and "unverified" in text and pb.DISCLAIMER in text
    for t in pb.SCHEMA:
        assert f"## {t.name} ({t.kind})" in text
        assert all(f"| {c.name} | {pb.TYPES[c.type]} |" in text for c in t.columns)
    assert all(f"| {r.fact}.{r.column} | {r.dimension}.{r.key} |" in text for r in pb.RELATIONSHIPS)
    assert all(f"`{m.dax}`" in text for m in pb.MEASURES)


REAL = Path("outputs/run_log.jsonl")


@pytest.mark.skipif(not REAL.exists(), reason="the run log is local data")
def test_the_real_pinned_results_build_cleanly():
    from aegis import runlog

    t, w, x = (runlog.result_of(e)["result"] for e in ("367792fa4043", "3f534829f9ef", "af6e1196fb30"))
    with open("data/curated/universe_ranked.csv") as fh:
        tables = pb.build(t, w, x, list(csv.DictReader(fh)), RULES)
    assert pb.problems(tables) == []
    assert (
        len(tables["fact_treasury"]) == 1871 and len(tables["dim_figure"]) == 75 and len(tables["fact_exposure"]) == 36
    )
    v = pb.measure_values(tables)
    totals = {r["watch"]: r for r in x["totals"]}
    assert str(v["Simulated funded exposure (USD)"]) == totals["all"]["funded"]
    assert str(v["Simulated undrawn commitment (USD)"]) == totals["all"]["undrawn"]
    assert v["Unavailable treasury values"] == 747 and v["Monitor-eligible issuers"] == 11
    for state in ("on", "indeterminate", "off", "not assessed"):
        mine = [r for r in tables["fact_exposure"] if r["watch_state"] == state]
        assert (
            str(sum(r["funded"] for r in mine)) == totals[state]["funded"] and len(mine) == totals[state]["facilities"]
        )


def test_fired_dimensions_counts_distinct_dimensions():
    t, w, x = sources()
    for r in w["rows"]:
        if r["cik"] == "11" and r["signal"] in ("S2", "S7"):  # both profitability
            r["state"] = "fired"
        elif r["cik"] == "11":
            r["state"] = "cleared"
    got = {r["issuer_key"]: r["fired_dimensions"] for r in pb.build(t, w, x, RANKED, RULES)["fact_watch"]}
    assert got["11"] == 1


def test_a_null_key_is_named(tables):
    bad = copy.deepcopy(tables)
    bad["fact_treasury"][0]["fiscal_year_end"] = None
    assert "fact_treasury: a key is null" in pb.problems(bad)
