"""The comps peer list and its download guard (M3 increment 8, slice 8a; D-103). No request is ever made."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from aegis import cli
from aegis.ingest import plan as ingest_plan
from aegis.ingest import snapshot
from aegis.valuation import peers as vpe

ROOT = Path(__file__).resolve().parents[1]
PROPOSED = ("MDLZ", "GIS", "KHC", "SJM", "CPB", "CAG", "MKC", "HRL")


def rows() -> list[dict]:
    """The committed list as Claude proposed it: every peer pending (the tests decide for themselves)."""
    with open(ROOT / vpe.PEERS, newline="") as fh:
        return [{**r, "status": "pending", "approved_by": "", "approved_on": ""} for r in csv.DictReader(fh)]


def write(path: Path, data: list[dict]) -> Path:
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=vpe.FIELDS)
        w.writeheader()
        w.writerows(data)
    return path


def plan_for(tmp_path: Path, tickers_ciks: list[tuple[str, int]]) -> Path:
    body = "".join(f'[[sec.company]]\ncik = {c}\nticker = "{t}"\ncompanyfacts = true\nsubmissions = true\n\n'
                   for t, c in tickers_ciks)  # fmt: skip
    path = tmp_path / "plan.toml"
    path.write_text(f'raw_root = "{tmp_path / "raw"}"\nmanifest_root = "{tmp_path / "man"}"\n\n' + body)
    return path


def approve(data: list[dict], *tickers: str) -> list[dict]:
    return [{**r, "status": "approved", "approved_by": "Guohuan", "approved_on": "2026-12-14"} if r["ticker"] in tickers
            else r for r in data]  # fmt: skip


def test_the_committed_list_is_claudes_eight_approved_by_guohuan_and_the_plan_matches():
    peers = vpe.read_peers(ROOT / vpe.PEERS)
    assert tuple(p.ticker for p in peers) == PROPOSED
    assert all(p.status == vpe.APPROVED and p.proposed_by == "Claude" for p in peers)
    assert {(p.approved_by, p.approved_on.isoformat()) for p in peers} == {("Guohuan", "2026-12-14")}  # D-104
    assert {p.ticker: p.cik for p in peers} == {"MDLZ": 1103982, "GIS": 40704, "KHC": 1637459, "SJM": 91419,
                                                "CPB": 16732, "CAG": 23217, "MKC": 63754, "HRL": 48465}  # fmt: skip
    plan = ingest_plan.load(ROOT / vpe.PLAN)
    vpe.require_plan_matches(peers, plan)
    assert all(not c.documents for c in plan.companies)  # companyfacts and submissions only
    assert vpe.SUBJECT == 47111 and (vpe.MIN_PEERS, vpe.MAX_PEERS) == (6, 10)


@pytest.mark.parametrize(("change", "message"), [
    ({"cik": "47111"}, "CIK 47111 cannot be a peer"),
    ({"cik": "0"}, "CIK 0 cannot be a peer"),
    ({"ticker": "mdlz"}, "must be upper-case"),
    ({"status": "maybe"}, "status must be pending, approved or rejected"),
    ({"name": ""}, "name is required"),
    ({"reason": " "}, "reason is required"),
    ({"approved_by": "Guohuan"}, "a pending peer has no decision yet"),
    ({"approved_on": "2026-12-14"}, "a pending peer has no decision yet"),
    ({"status": "approved", "approved_by": "Guohuan"}, "an approved peer needs approved_by and approved_on"),
    ({"status": "rejected", "approved_on": "2026-12-14"}, "a rejected peer needs approved_by and approved_on"),
    ({"status": "approved", "approved_by": "G", "approved_on": "2026-12-13"}, "before it was proposed on 2026-12-14"),
    ({"proposed_on": "2026-13-01"}, "month must be in"),
])  # fmt: skip
def test_a_bad_row_is_refused_with_its_line(tmp_path, change, message):
    data = rows()
    data[1] = {**data[1], **change}
    with pytest.raises(ValueError, match=message) as info:
        vpe.read_peers(write(tmp_path / "p.csv", data))
    assert "line 3" in str(info.value)


def test_the_list_as_a_whole_is_checked(tmp_path):
    data = rows()
    with pytest.raises(ValueError, match="a CIK appears twice"):
        vpe.read_peers(write(tmp_path / "a.csv", [*data, {**data[0], "ticker": "ZZZ"}]))
    with pytest.raises(ValueError, match="a ticker appears twice"):
        vpe.read_peers(write(tmp_path / "b.csv", [*data, {**data[0], "cik": "1"}]))
    rejected = [{**r, "status": "rejected", "approved_by": "Guohuan", "approved_on": "2026-12-14"} for r in data[:3]]
    with pytest.raises(ValueError, match="5 peers not rejected; comps need 6 to 10"):
        vpe.read_peers(write(tmp_path / "c.csv", rejected + data[3:]))
    assert len(vpe.read_peers(write(tmp_path / "d.csv", rejected[:2] + data[2:]))) == 8  # six left is enough
    extra = [{**data[0], "cik": str(n), "ticker": f"X{c}"} for n, c in ((1, "A"), (2, "B"), (3, "C"))]
    with pytest.raises(ValueError, match="11 peers not rejected"):
        vpe.read_peers(write(tmp_path / "e.csv", data + extra))
    with pytest.raises(ValueError, match="columns must be"):
        (tmp_path / "f.csv").write_text("cik,ticker\n1,A\n")
        vpe.read_peers(tmp_path / "f.csv")
    (tmp_path / "g.csv").write_text(",".join(vpe.FIELDS) + "\n1,A\n")
    with pytest.raises(ValueError, match="line 2: the row has the wrong number of fields"):
        vpe.read_peers(tmp_path / "g.csv")


def test_the_plan_must_download_exactly_the_peers_not_rejected(tmp_path):
    peers = vpe.read_peers(ROOT / vpe.PEERS)
    pairs = [(p.ticker, p.cik) for p in peers]
    vpe.require_plan_matches(peers, ingest_plan.load(plan_for(tmp_path, pairs)))
    with pytest.raises(ValueError, match=r"plan only \[\], list only \[\(48465, 'HRL'\)\]"):
        vpe.require_plan_matches(peers, ingest_plan.load(plan_for(tmp_path, pairs[:-1])))
    with pytest.raises(ValueError, match=r"plan only \[\(1, 'ZZZ'\)\]"):
        vpe.require_plan_matches(peers, ingest_plan.load(plan_for(tmp_path, [*pairs, ("ZZZ", 1)])))
    data = approve(rows(), "GIS")
    data[-1] = {**data[-1], "status": "rejected", "approved_by": "Guohuan", "approved_on": "2026-12-14"}
    one_rejected = vpe.read_peers(write(tmp_path / "p.csv", data))
    with pytest.raises(ValueError, match=r"plan only \[\(48465, 'HRL'\)\]"):  # a rejected peer is not downloaded
        vpe.require_plan_matches(one_rejected, ingest_plan.load(plan_for(tmp_path, pairs)))
    vpe.require_plan_matches(
        vpe.read_peers(write(tmp_path / "p.csv", data)), ingest_plan.load(plan_for(tmp_path, pairs[:-1]))
    )
    body = (
        plan_for(tmp_path, pairs[:-1]).read_text()
        + '[[sec.company]]\ncik = 48465\nticker = "HRL"\ncompanyfacts = true\n'
    )
    (tmp_path / "half.toml").write_text(body)
    with pytest.raises(ValueError, match="needs companyfacts and submissions"):
        vpe.require_plan_matches(peers, ingest_plan.load(tmp_path / "half.toml"))


def test_only_approved_peers_and_hershey_may_be_downloaded(tmp_path):
    hsy = ingest_plan.load(plan_for(tmp_path, [("HSY", 47111)]))
    vpe.require_approved(hsy, tmp_path / "none.csv")  # Hershey's own plan needs no list
    two = ingest_plan.load(plan_for(tmp_path, [("HSY", 47111), ("GIS", 40704), ("MKC", 63754)]))
    with pytest.raises(
        ValueError, match=r"not approved by Guohuan, so not downloaded: GIS \(pending\), MKC \(pending\)"
    ):
        vpe.require_approved(two, write(tmp_path / "pending.csv", rows()))
    path = write(tmp_path / "p.csv", approve(rows(), "GIS"))
    with pytest.raises(ValueError, match=r"downloaded: MKC \(pending\)$|downloaded: MKC \(pending\) \("):
        vpe.require_approved(two, path)
    vpe.require_approved(ingest_plan.load(plan_for(tmp_path, [("GIS", 40704)])), path)
    with pytest.raises(ValueError, match=r"ZZZ \(not a listed peer\)"):
        vpe.require_approved(ingest_plan.load(plan_for(tmp_path, [("ZZZ", 1)])), path)
    rejected = approve(rows(), "GIS")
    rejected[3] = {**rejected[3], "status": "rejected", "approved_by": "Guohuan", "approved_on": "2026-12-14"}
    with pytest.raises(ValueError, match=r"SJM \(rejected\)"):
        vpe.require_approved(
            ingest_plan.load(plan_for(tmp_path, [("SJM", 91419)])), write(tmp_path / "r.csv", rejected)
        )
    with pytest.raises(ValueError, match="no usable peer list, so no company other than Hershey"):
        vpe.require_approved(ingest_plan.load(plan_for(tmp_path, [("GIS", 40704)])), tmp_path / "none.csv")


def test_a_live_ingest_of_pending_peers_makes_no_request(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SEC_USER_AGENT", "test agent")
    monkeypatch.setattr(snapshot, "http_get", lambda *a: pytest.fail("a request was made for an unapproved peer"))
    config = str(plan_for(tmp_path, [("GIS", 40704)]))
    pending = str(write(tmp_path / "pending.csv", rows()))
    assert cli.main(["ingest", "--config", config, "--source", "sec", "--peers", pending]) == cli.EXIT_NOT_FOUND
    assert "GIS (pending)" in capsys.readouterr().err and not (tmp_path / "raw").exists()
    assert cli.main(["ingest", "--config", config, "--dry-run"]) == 0  # a dry run makes no request
    assert "companyfacts/CIK0000040704.json" in capsys.readouterr().out


def test_the_cli_lists_the_peers(tmp_path, capsys):
    pending = write(tmp_path / "pending.csv", rows())
    assert cli.main(["value", "peers", "--peers", str(pending), "--plan", str(ROOT / vpe.PLAN)]) == 0
    out = capsys.readouterr().out
    assert "0 approved, 8 pending, 0 rejected" in out and "Nothing is downloaded for a peer until Guohuan" in out
    assert "MDLZ     1103982" in out
    path = write(tmp_path / "p.csv", approve(rows(), *PROPOSED))
    assert cli.main(["value", "peers", "--peers", str(path), "--plan", str(ROOT / vpe.PLAN)]) == 0
    out = capsys.readouterr().out
    assert "8 approved, 0 pending" in out and "by Guohuan on 2026-12-14" in out and "Nothing is downloaded" not in out
    assert cli.main(["value", "peers", "--peers", str(tmp_path / "none.csv")]) == cli.EXIT_NOT_FOUND
    assert "no peer list:" in capsys.readouterr().err


def test_extra_or_reordered_columns_and_a_mismatched_plan_are_refused(tmp_path, capsys):
    data = rows()
    for fields in ((*vpe.FIELDS, "note"), tuple(reversed(vpe.FIELDS))):
        with open(tmp_path / "x.csv", "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, restval="")
            w.writeheader()
            w.writerows(data)
        with pytest.raises(ValueError, match="columns must be"):
            vpe.read_peers(tmp_path / "x.csv")
    plan = plan_for(tmp_path, [("GIS", 40704)])
    assert cli.main(["value", "peers", "--peers", str(ROOT / vpe.PEERS), "--plan", str(plan)]) == cli.EXIT_NOT_FOUND
    assert "the peer plan and the peer list differ" in capsys.readouterr().err


def test_the_peer_download_is_recorded_for_every_approved_peer():
    """8b (D-105): Guohuan's live download of 2026-12-14, one committed manifest per peer, the files' hashes and URLs;
    no contact detail is written."""
    import json
    import re

    for p in vpe.read_peers(ROOT / vpe.PEERS):
        path = ROOT / "data" / "manifests" / "sec" / "2026-12-14" / f"{p.ticker.lower()}.json"
        text = path.read_text()
        assert "@" not in text and "User-Agent" not in text and "SEC_USER_AGENT" not in text
        files = json.loads(text)["files"]
        cik = f"CIK{p.cik:010d}.json"
        assert set(files) == {f"api__xbrl__companyfacts__{cik}", f"submissions__{cik}"}
        for f in files.values():
            assert f["license_class"] == "public_filing" and re.fullmatch(r"[0-9a-f]{64}", f["sha256"])
            assert f["url"].startswith("https://data.sec.gov/") and f["url"].endswith(cik) and f["bytes"] > 100_000
