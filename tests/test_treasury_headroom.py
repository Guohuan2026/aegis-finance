"""The headroom table: the verified base run beside named kept runs (slice 4b-ii; D-083)."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import date
from pathlib import Path

import pytest

from aegis import cli, runlog
from aegis.credit import metrics as cm
from aegis.store import db
from aegis.treasury import coverage as cv
from aegis.treasury import headroom as hr
from aegis.treasury import liquidity as lq
from tests import test_treasury_liquidity as tlq
from tests.test_named_runs import DOWNSIDE, NOTE, kept
from tests.test_treasury_coverage import with_pretax

ROOT = Path(__file__).resolve().parents[1]
POLICY = cm.read_policy(ROOT / cm.POLICY)
NOV = date(2026, 11, 28)
LIQUIDITY = (900.0, 800.0, 700.0, 750.0, 600.0)
PRINCIPAL = (500.0, 193.6, 850.0, 300.0, 850.0)
LTD = (4800.0, 4800.0, 7200.0, 4800.0, 4800.0)  # EBITDA 2,400 a year, so leverage 2, 2, 3, 2, 2


def credit_lines(root: Path, liquidity=LIQUIDITY, ltd=LTD) -> Path:
    """Add the lines the credit tools read to a synthetic run and re-sign its forecast file."""
    folder = root / "runs" / tlq.RUN_ID
    rows = []
    for i, y in enumerate(tlq.YEARS):
        rows += [("VALVE", "liquidity", y, liquidity[i]), ("VALVE", "principal_due_gross", y, PRINCIPAL[i]),
                 ("VALVE", "refinanced_or_rolled", y, PRINCIPAL[i]), ("VALVE", "debt_due", y, 0.0),
                 ("CF", "ltd_issued", y, PRINCIPAL[i]), ("CF", "ltd_repaid", y, -PRINCIPAL[i]),
                 ("CF", "depreciation", y, 350.0), ("CF", "amortization", y, 50.0),
                 ("IS", "operating_income", y, 2000.0), ("BS", "short_term_debt", y, 0.0),
                 ("BS", "current_ltd", y, 0.0), ("BS", "long_term_debt", y, ltd[i])]  # fmt: skip
    with open(folder / "model.forecast.csv", "a", newline="") as fh:
        csv.writer(fh, lineterminator="\n").writerows(rows)
    record = json.loads((folder / "model.run.json").read_text())
    record["sidecars"]["forecast"]["sha256"] = hashlib.sha256((folder / "model.forecast.csv").read_bytes()).hexdigest()
    (folder / "model.run.json").write_text(json.dumps(record))
    return root


def full_run(root: Path, extra=(), **lines) -> Path:
    return credit_lines(with_pretax(tlq.publish(root, extra=extra)), **lines)


@pytest.fixture(scope="module")
def hsy():
    con = tlq.load_hsy(db.connect())
    yield con
    con.close()


def test_each_measure_comes_from_its_tool(hsy, tmp_path):
    b = cm.resolve_run(full_run(tmp_path), 47111, NOV)
    col = hr.column(hsy, 47111, NOV, b, tlq.TABLE, tlq.INSTRUMENTS, policy=POLICY)
    s = lq.schedule(hsy, 47111, NOV, b, tlq.TABLE, tlq.INSTRUMENTS)
    c = cv.coverage(hsy, 47111, s)
    assert (col.get("min_liquidity_annual").value, col.get("min_liquidity_annual").at) == (600.0, "FY2030")
    low = min(p.cash_after + p.capacity_left for p in s.checkpoints)
    assert col.get("min_liquidity_quarterly").value == pytest.approx(low)
    assert col.get("first_gap").value == pytest.approx(s.first_gap.gap)
    assert col.get("first_gap").at.startswith(str(s.first_gap.when))
    assert col.get("largest_gap").value == pytest.approx(max(p.gap for p in s.checkpoints))
    assert col.get("peak_draw").value == pytest.approx(s.peak_draw.draws)
    assert col.get("refinancing_need").value == pytest.approx(sum(p.residual_need for p in s.payments))
    assert col.get("tightest_covenant").value == pytest.approx(c.tightest.ratio)
    # DSCR by hand: (CFO + interest + capex) / (interest + principal), interest = -interest_net.
    dscr = {y: (cfo - i + capex) / (-i + p) for y, cfo, i, capex, p in zip(
        tlq.YEARS, tlq.FORECAST[("CF", "cfo")], tlq.FORECAST[("IS", "interest_net")], tlq.FORECAST[("CF", "capex")],
        PRINCIPAL, strict=True)}  # fmt: skip
    year = min(dscr, key=dscr.get)
    assert col.get("lowest_dscr").value == pytest.approx(dscr[year]) and col.get("lowest_dscr").at == f"FY{year}"
    assert col.get("highest_leverage").value == pytest.approx(3.0) and col.get("highest_leverage").at == "FY2028"
    assert col.passed and col.basis == s.label and [m.key for m in col.measures] == [k for k, _ in hr.ROWS]


def test_liquidity_counts_undrawn_capacity_not_cash_alone():
    point = lambda day, cash, left: lq.Checkpoint(date(2027, 1, day), "e", cash, 0.0, 0.0, left, cash, 0.0, 0.0)  # noqa: E731
    points = (point(1, 100.0, 80.0), point(2, 60.0, 500.0), point(3, 120.0, 30.0), point(4, 90.0, 60.0))
    assert hr.lowest_liquidity(points).when == date(
        2027, 1, 3
    )  # 150 at the 3rd and 4th, earliest; lowest cash is the 2nd


def test_the_change_column_rules():
    m = lambda key, v: hr.Measure(key, key, v, "")  # noqa: E731
    assert hr.change(m("peak_draw", 1000.0), m("peak_draw", 1600.0)) == pytest.approx(600.0)
    assert hr.change(m("first_gap", 586.2), m("first_gap", 6.1)) is None  # compared by date, never by amount
    assert hr.change(m("largest_gap", None), m("largest_gap", 40.0)) == pytest.approx(40.0)  # no gap counts as zero
    assert hr.change(m("refinancing_need", 10.0), m("refinancing_need", None)) == pytest.approx(-10.0)
    assert hr.change(m("lowest_dscr", None), m("lowest_dscr", 1.2)) is None


@pytest.fixture
def store(tmp_path) -> Path:
    path = tmp_path / "store.duckdb"
    tlq.load_hsy(db.connect(path)).close()
    return path


def args(store: Path, base: Path, *runs: Path) -> list[str]:
    named = [x for r in runs for x in ("--run", str(r))]
    return ["liquidity", "headroom", "--db", str(store), "--cik", "47111", "--as-of", "2026-11-28", "--run-root",
            str(base), *named, "--table", str(tlq.TABLE), "--instruments", tlq.INSTRUMENTS, "--policy",
            str(ROOT / cm.POLICY)]  # fmt: skip


def row(out: str, label: str) -> list[str]:
    line = next(x for x in out.splitlines() if x.strip().startswith(label))  # the table's row, before the dates
    return line[len(line) - len(line.lstrip()) + len(label) :].split()


def test_the_cli_sets_the_named_run_beside_the_base(store, tmp_path, capsys):
    base = full_run(tmp_path / "base")
    down = kept(full_run(tmp_path / "down", liquidity=(900.0, 500.0, 300.0, 400.0, 250.0),
                         ltd=(4800.0, 9600.0, 4800.0, 4800.0, 4800.0)), tlq.RUN_ID, **DOWNSIDE)  # fmt: skip
    assert cli.main(args(store, base, down)) == 0
    out = capsys.readouterr().out
    assert f"  downside: modelled, quarterly allocation of run {tlq.RUN_ID}{NOTE}" in out
    assert row(out, "minimum liquidity, annual year ends ($m)") == ["600.0", "250.0", "-350.0"]
    assert row(out, "highest total debt / EBITDA (x)") == ["3.00", "4.00", "+1.00"]
    assert row(out, "first funding gap ($m)")[-2:] == ["see", "dates"]
    assert "    downside: FY2027" in out and "review evidence, never validated (D-061)" in out


def test_a_failing_schedule_or_a_refused_run_is_not_a_clean_table(store, tmp_path, capsys):
    base = full_run(tmp_path / "base")
    broken = kept(full_run(tmp_path / "broken", extra=[("BS", "cash", 2028, 10.0)]), tlq.RUN_ID, **DOWNSIDE)
    assert cli.main(args(store, base, broken)) == cli.EXIT_QA_FAILED
    assert "Schedule checks failed for: downside" in capsys.readouterr().out
    draft = kept(full_run(tmp_path / "draft"), tlq.RUN_ID, **{**DOWNSIDE, "status": "draft"})
    assert cli.main(args(store, base, draft)) == cli.EXIT_NOT_FOUND
    assert "no headroom table: " in capsys.readouterr().err
    with pytest.raises(SystemExit) as exc:
        cli.main(args(store, base))  # --run is required
    assert exc.value.code == 2


def test_long_run_names_keep_their_columns_apart(store, tmp_path, capsys):
    base = full_run(tmp_path / "base")
    long = kept(full_run(tmp_path / "long"), tlq.RUN_ID, **{**DOWNSIDE, "scenario": "stress_inventory"})
    assert cli.main(args(store, base, long)) == 0
    out = capsys.readouterr().out
    head = next(x for x in out.splitlines() if x.strip().startswith("measure"))
    assert head.split() == ["measure", "base", "stress_inventory", "change", "(stress_inventory)"]
    assert row(out, "highest total debt / EBITDA (x)") == ["3.00", "3.00", "+0.00"]


def test_the_evidence_line_names_every_run_and_keeps_a_failing_table(store, tmp_path, capsys):
    base = full_run(tmp_path / "base")
    down = kept(full_run(tmp_path / "down"), tlq.RUN_ID, **DOWNSIDE)
    log = tmp_path / "log.jsonl"
    assert cli.main([*args(store, base, down), "--log", str(log)]) == 0
    (e,) = runlog.read_log(log)
    assert [r["run_id"] for r in e["config"]["runs"]] == [tlq.RUN_ID, tlq.RUN_ID]
    assert e["config"]["runs"][1]["folder"] == str(down)
    runs = [k for k in e["inputs"] if k.startswith("run ")]
    assert (
        len(e["config"]["runs"]) == 2 and runs and all(e["inputs"][k]["path"].endswith("model.run.json") for k in runs)
    )
    assert {"db", "table", "instruments", "policy"} <= set(e["inputs"])
    assert e["result"]["exit"] == 0 and [c["scenario"] for c in e["result"]["columns"]][1] == "downside"
    changes = e["result"]["changes"]  # the change columns, as printed (D-121)
    assert [(c["scenario"], c["key"]) for c in changes] == [("downside", k) for k, _ in hr.ROWS]
    cols = {c["scenario"]: {m["key"]: m["value"] for m in c["measures"]} for c in e["result"]["columns"]}
    for c in changes:
        a, b = cols["base"][c["key"]], cols["downside"][c["key"]]
        expected = hr.change(hr.Measure(c["key"], "", a, ""), hr.Measure(c["key"], "", b, ""))
        assert c["change"] == expected
    assert next(c for c in changes if c["key"] == "first_gap")["change"] is None
    lower = kept(full_run(tmp_path / "lower", liquidity=(900.0, 500.0, 300.0, 400.0, 250.0),
                          ltd=(4800.0, 9600.0, 4800.0, 4800.0, 4800.0)), tlq.RUN_ID, **DOWNSIDE)  # fmt: skip
    assert cli.main([*args(store, base, lower), "--log", str(log)]) == 0
    moved = {c["key"]: c["change"] for c in runlog.read_log(log)[-1]["result"]["changes"]}
    assert moved["min_liquidity_annual"] == -350.0  # the downside less the base, as printed (600.0 to 250.0)
    broken = kept(full_run(tmp_path / "broken", extra=[("BS", "cash", 2028, 10.0)]), tlq.RUN_ID, **DOWNSIDE)
    assert cli.main([*args(store, base, broken), "--log", str(log)]) == cli.EXIT_QA_FAILED
    assert runlog.read_log(log)[-1]["result"]["exit"] == cli.EXIT_QA_FAILED  # recorded, and marked as failing
