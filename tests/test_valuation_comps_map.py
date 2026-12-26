"""The cited comps inputs map and `aegis value comps-inputs` (M3 increment 8, slice 8c-ii; D-108)."""

from __future__ import annotations

import csv
from datetime import timedelta
from pathlib import Path

import duckdb

from aegis import cli
from aegis.valuation import comps_inputs as ci
from aegis.valuation import peers as vpe
from tests.test_valuation_comps_inputs import ALL, SOURCES

ROOT = Path(__file__).resolve().parents[1]
DROPPED = {63754: "MKC", 48465: "HRL"}  # no share count in their companyfacts (D-108)


def test_the_committed_map_covers_every_approved_peer_with_every_input():
    sources = ci.read_map(ROOT / ci.INPUTS)
    approved = {p.cik for p in vpe.read_peers(ROOT / vpe.PEERS) if p.status == vpe.APPROVED}
    assert set(sources) == approved | {vpe.SUBJECT} and len(approved) == 8  # Hershey's own rows too (D-111)
    for cik, rows in sources.items():
        assert {s.input for s in rows if s.priority == 1} == set(ci.DURATIONS + ci.INSTANTS), cik
    with open(ROOT / ci.INPUTS, newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert {r["author"] for r in rows} == {"Claude"}
    flagged = {(int(r["cik"]), r["input"]) for r in rows if "no share count" in r["citation"]}
    assert flagged == {(cik, "shares") for cik in DROPPED}


def build(path: Path, ciks: list[int]) -> Path:
    con = duckdb.connect(str(path))
    con.execute(
        "CREATE TABLE filing (accession VARCHAR, cik INTEGER, form VARCHAR, filed_date DATE, fy INTEGER, fp VARCHAR)"
    )
    con.execute("CREATE TABLE filing_acceptance (accession VARCHAR, cik INTEGER, form VARCHAR, filing_date DATE, "
                "accepted_at TIMESTAMP, snapshot_id VARCHAR)")  # fmt: skip
    con.execute("CREATE TABLE fact (accession VARCHAR, cik INTEGER, taxonomy VARCHAR, concept VARCHAR, unit VARCHAR, "
                "period_start DATE, period_end DATE, value DECIMAL(38, 6))")  # fmt: skip
    for cik in ciks:
        for filing, facts in ALL:
            acc, filed = f"{cik}-{filing.accession}", filing.period_end + timedelta(days=30)
            con.execute("INSERT INTO filing VALUES (?, ?, ?, ?, NULL, NULL)", [acc, cik, filing.form, filed])
            con.execute("INSERT INTO filing_acceptance VALUES (?, ?, ?, ?, ?, 's')",
                        [acc, cik, filing.form, filed, f"{filed} 15:00:00"])  # fmt: skip
            for f in facts:
                tax, name = f.concept.split(":")
                con.execute("INSERT INTO fact VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            [acc, cik, tax, name, f.unit, f.start, f.end, f.value])  # fmt: skip
    con.close()
    return path


def write_map(path: Path, ciks: list[int], without: dict[int, str] | None = None) -> Path:
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(ci.FIELDS)
        for cik in ciks:
            for s in SOURCES:
                for concept, sign in s.parts:
                    name = ((without or {}).get(cik) == s.input and "us-gaap:NotThere") or concept
                    w.writerow((cik, s.input, s.priority, name, sign, "synthetic", "Claude"))
    return path


def peers_file(path: Path) -> Path:
    with open(ROOT / vpe.PEERS, newline="") as fh:
        rows = list(csv.DictReader(fh))
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=vpe.FIELDS)
        w.writeheader()
        w.writerows({**r, "cik": i} for i, r in enumerate(rows, start=1))
        w.writerow({**rows[0], "cik": 9, "ticker": "XP", "status": "pending", "approved_by": "", "approved_on": ""})
    return path


def test_the_command_shows_each_peer_and_keeps_only_those_that_pass(tmp_path, capsys):
    ciks = list(range(1, 9))
    db, peers = build(tmp_path / "p.duckdb", ciks), peers_file(tmp_path / "peers.csv")
    base = ["value", "comps-inputs", "--db", str(db), "--peers", str(peers), "--as-of", "2026-11-27"]
    m = write_map(tmp_path / "m.csv", ciks[:7], without={7: "cash"})
    assert cli.main([*base, "--map", str(m)]) == 0
    out = capsys.readouterr().out
    assert "6 of 8 approved peers pass the comps QA" in out and "fewer than" not in out
    assert out.count("  pass") == 6 and "dropped: reported:cash" in out and "dropped: no map rows" in out
    eps = sum((1.25 + q / 100 for q in (4, 1, 2, 3)), 0.0)  # the last four synthetic quarters
    assert out.count("10-Q to 2026-09-30    ") == 7 and f"{eps:>11,.2f}" in out
    assert "XP" not in out  # a pending peer is never shown
    assert cli.main([*base[:-1], "2026-09-15", "--map", str(m)]) == 0  # the third quarter is filed 2026-10-30
    assert "10-Q to 2026-06-30" in capsys.readouterr().out
    m = write_map(tmp_path / "m.csv", ciks[:6], without={6: "shares"})
    assert cli.main([*base, "--map", str(m)]) == cli.EXIT_QA_FAILED
    out = capsys.readouterr().out
    assert "5 of 8" in out and "fewer than 6 peers pass: comps are not shown" in out
    assert cli.main([*base[:2], "--db", str(tmp_path / "none.duckdb"), "--as-of", "2026-11-27"]) == cli.EXIT_NOT_FOUND
    assert cli.main([*base, "--map", str(tmp_path / "none.csv")]) == cli.EXIT_NOT_FOUND
    assert "no comps inputs:" in capsys.readouterr().err
