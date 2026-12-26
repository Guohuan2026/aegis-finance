"""The comps cross-check engine: peer quartiles and the implied value per share (M3 increment 8, slice 8e-i; D-110)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D

import pytest

from aegis.valuation import comps as co
from aegis.valuation.multiples import Multiples

SUBJECT = co.Subject(revenue=D(1000), ebitda=D(200), diluted_eps=D(4), debt=D(300), nci=D(20), cash=D(70), shares=D(50))


def peer(ev_revenue, ev_ebitda, pe) -> Multiples:
    return Multiples(1, date(2026, 11, 27), D(1), D(1), D(1), D(1),
                     {"ev_revenue": ev_revenue, "ev_ebitda": ev_ebitda, "pe": pe})  # fmt: skip


def test_quartiles_are_inclusive_and_skip_values_that_are_not_meaningful():
    assert co.quartiles([D(v) for v in (6, 1, 5, 2, 4, 3)]) == (D("2.25"), D("3.5"), D("4.75"))
    assert co.quartiles([D(v) for v in (1, 2, 3)] + [None, None, None]) is None  # three meaningful, below four (WW1 B)
    assert co.quartiles([D(v) for v in (1, 2, 3, 4)] + [None, None]) == (D("1.75"), D("2.5"), D("3.25"))
    assert co.quartiles([D(v) for v in (1, 2, 3, 4, 5)] + [None], minimum=6) is None
    assert co.quartiles([D(v) for v in (1, 2, 3, 4, 5, 9)] + [None, None]) == (D("2.25"), D("3.5"), D("4.75"))


def test_the_value_per_share_each_multiple_implies():
    assert co.implied("ev_revenue", D(2), SUBJECT) == (2000 - 300 - 20 + 70) / D(50)  # 35
    assert co.implied("ev_ebitda", D(10), SUBJECT) == (2000 - 300 - 20 + 70) / D(50)
    assert co.implied("pe", D(20), SUBJECT) == D(80)
    no_eps = co.Subject(**{**SUBJECT.__dict__, "diluted_eps": None})
    assert co.implied("pe", D(20), no_eps) is None
    loss = co.Subject(**{**SUBJECT.__dict__, "ebitda": D(0), "diluted_eps": D(-1)})
    assert co.implied("ev_ebitda", D(10), loss) is None and co.implied("pe", D(20), loss) is None
    with pytest.raises(ValueError, match="shares must be positive"):
        co.implied("ev_revenue", D(2), co.Subject(**{**SUBJECT.__dict__, "shares": D(0)}))


def test_ranges_follow_the_usable_peers():
    peers = [peer(D(v), D(5 * v), None if v > 3 else D(10 * v)) for v in (1, 2, 3, 4, 5, 6)]
    r = {x.multiple: x for x in co.ranges(peers, SUBJECT)}
    assert (r["ev_revenue"].usable, r["ev_ebitda"].usable, r["pe"].usable) == (6, 6, 3)
    assert r["ev_revenue"].quartiles == (D("2.25"), D("3.5"), D("4.75"))
    assert r["ev_revenue"].per_share == tuple((q * 1000 - 250) / 50 for q in r["ev_revenue"].quartiles)
    assert r["ev_ebitda"].per_share == tuple((q * 200 - 250) / 50 for q in r["ev_ebitda"].quartiles)
    assert r["pe"].quartiles is None and r["pe"].per_share is None
    assert {x.multiple: x for x in co.ranges(peers, SUBJECT, minimum=3)}["pe"].per_share == (D(60), D(80), D(100))
    no_eps = co.Subject(**{**SUBJECT.__dict__, "diluted_eps": None})
    r = {x.multiple: x for x in co.ranges(peers, no_eps, minimum=3)}
    assert r["pe"].quartiles == (D(15), D(20), D(25)) and r["pe"].per_share is None


SHARES_FIELDS = "cik,as_of,accession,share_class,kind,shares,citation,author,approved_by\n"


def shares_file(path, accession="47111-q20263", as_of="2026-09-30"):
    rows = (
        ("common", "issued", 1200),
        ("common", "treasury", 300),
        ("class_b", "issued", 100),
        ("common", "dilutive", 7),
    )
    path.write_text(
        SHARES_FIELDS + "".join(f"47111,{as_of},{accession},{c},{k},{n},cited,Claude,Claude\n" for c, k, n in rows)
    )
    return path


EPS_HEAD = ",".join(co.EPS_FIELDS) + "\n"
EPS_ROWS = (("fy", "47111-k2025", "2025-01-01", "2025-12-31", "5.10"),
            ("ytd", "47111-q20263", "2026-01-01", "2026-09-30", "3.81"),
            ("prior_ytd", "47111-q20263", "2025-01-01", "2025-09-30", "3.81"))  # fmt: skip


def eps_file(path, rows=EPS_ROWS, share_class="common"):
    body = "".join(
        f"47111,47111-q20263,{p},{a},{s},{e},{share_class},{v},cited,Claude,Claude\n" for p, a, s, e, v in rows
    )
    path.write_text(EPS_HEAD + body)
    return path


def test_hersheys_common_eps_comes_from_cited_rows_available_at_the_cutoff(tmp_path):
    from aegis.valuation import comps_inputs as ci

    used, ok = ci.Filing("47111-q20263", "10-Q", date(2026, 9, 30)), {"47111-k2025", "47111-q20263"}
    assert co.subject_eps(used, ok, eps_file(tmp_path / "e.csv")) == D("5.10")
    other = eps_file(tmp_path / "o.csv").read_text().replace("47111,47111-q20263,", "47111,older,")
    (tmp_path / "o.csv").write_text(eps_file(tmp_path / "e.csv").read_text() + other.split("\n", 1)[1])
    assert co.subject_eps(used, ok, tmp_path / "o.csv") == D("5.10")  # rows for another filing used are ignored
    short_ytd = ("ytd", "47111-q20263", "2026-01-01", "2026-09-29", "3.81")
    cases = ((dict(share_class="class_b"), "only the listed Common stock"),
             (dict(rows=EPS_ROWS[:2]), "needs fy, ytd and prior_ytd"),
             (dict(rows=(*EPS_ROWS, EPS_ROWS[0])), "given twice"),
             (dict(rows=(EPS_ROWS[0], short_ytd, EPS_ROWS[2])), "end at 2026-09-30"),
             (dict(rows=(EPS_ROWS[0], EPS_ROWS[1], ("prior_ytd", "47111-q20263", "2025-02-01", "2025-09-30", "3.81"))),
              "start with the fiscal year"))  # fmt: skip
    for kw, message in cases:
        with pytest.raises(ValueError, match=message):
            co.subject_eps(used, ok, eps_file(tmp_path / "e.csv", **kw))
    with pytest.raises(ValueError, match="47111-k2025 was not available at the cutoff"):
        co.subject_eps(used, {"47111-q20263"}, eps_file(tmp_path / "e.csv"))
    (tmp_path / "bad.csv").write_text("cik,eps\n")
    with pytest.raises(ValueError, match="columns must be"):
        co.subject_eps(used, ok, tmp_path / "bad.csv")


def test_quartiles_from_four_or_five_peers_are_indicative():
    peers = [peer(D(v), None if v > 4 else D(5 * v), None) for v in (1, 2, 3, 4, 5, 6)]
    r = {x.multiple: x for x in co.ranges(peers, SUBJECT)}
    assert not r["ev_revenue"].indicative and r["ev_ebitda"].indicative and r["ev_ebitda"].usable == 4
    assert not r["pe"].indicative and r["pe"].quartiles is None


def hershey_map(tmp_path, ciks, name="m.csv", **kw):
    from tests.test_valuation_comps_map import write_map

    return write_map(tmp_path / name, [*ciks, 47111], **kw)


def test_hersheys_subject_uses_the_map_and_its_cited_basic_shares(tmp_path):
    import duckdb

    from aegis.valuation import comps_inputs as ci
    from tests.test_valuation_comps_map import build

    db = build(tmp_path / "h.duckdb", [47111])
    m = ci.read_map(hershey_map(tmp_path, []))
    con = duckdb.connect(str(db), read_only=True)
    s, used = co.subject(con, m, date(2026, 11, 27), shares_file(tmp_path / "s.csv"))
    assert used.accession == "47111-q20263" and s.shares == 1000  # 1,200 - 300 + 100 Class B; dilutive left out
    assert (s.revenue, s.ebitda, s.cash, s.debt, s.nci) == (D(4800), D(2360), D(50), D(320), D(0))
    with pytest.raises(ValueError, match="no common issued"):
        co.subject(con, m, date(2026, 11, 27), shares_file(tmp_path / "s2.csv", accession="other"))
    bad = ci.read_map(hershey_map(tmp_path, [], without={47111: "cash"}))
    with pytest.raises(ValueError, match="fails the comps QA at 2026-11-27: reported:cash"):
        co.subject(con, bad, date(2026, 11, 27), shares_file(tmp_path / "s.csv"))
    with pytest.raises(ValueError, match="no rows for Hershey"):
        co.subject(con, {1: m[47111]}, date(2026, 11, 27), shares_file(tmp_path / "s.csv"))
    con.close()


def test_the_comps_command(tmp_path, capsys):
    from aegis import cli
    from tests.test_valuation_comps_map import build, peers_file
    from tests.test_valuation_multiples import prices

    ciks = list(range(1, 9))
    peers_db, hsy_db = build(tmp_path / "p.duckdb", ciks), build(tmp_path / "h.duckdb", [47111])
    m = hershey_map(tmp_path, ciks[:7], without={7: "cash"})
    px = prices(tmp_path / "px.csv", [(c, "2026-11-27", "51") for c in [*range(1, 7), 47111]])
    pe, sh = peers_file(tmp_path / "pe.csv"), shares_file(tmp_path / "s.csv")
    base = ["value", "comps", "--db", str(peers_db), "--subject-db", str(hsy_db), "--peers", str(pe),
            "--map", str(m), "--prices", str(px), "--shares", str(sh), "--as-of", "2026-11-27"]  # fmt: skip
    assert cli.main(base) == 0
    out = capsys.readouterr().out
    # Hershey here is the synthetic company itself, so every quartile implies its own close
    assert "(6 of 8 approved)" in out and out.count(" 51.00") == 9 and "per share class" not in out
    assert f"{D(51270) / D(4800):,.1f}x" in out and "dropped: reported:cash" in out
    no_eps = hershey_map(tmp_path, ciks[:7], name="m2.csv", without={7: "cash", 47111: "diluted_eps"})
    eps = eps_file(tmp_path / "eps.csv")
    assert cli.main([*base[:9], str(no_eps), *base[10:], "--subject-eps", str(eps)]) == 0
    out = capsys.readouterr().out  # the cited Common-class EPS, 5.10 over the last twelve months (D-114)
    assert "P/E            10.0x       6" in out and "LTM diluted EPS, $5.10" in out and out.count(" 51.00") == 9
    assert cli.main([*base[:9], str(no_eps), *base[10:], "--subject-eps", str(tmp_path / "none.csv")]) == 1
    assert cli.main([*base[:-1], "2026-11-30"]) == cli.EXIT_NOT_FOUND  # Hershey's close is 11-27
    assert "not 2026-11-30" in capsys.readouterr().err
    few = prices(tmp_path / "px2.csv", [(c, "2026-11-27", "51") for c in [*range(1, 6), 47111]])
    assert cli.main([*base[:11], str(few), *base[12:]]) == cli.EXIT_QA_FAILED
    out = capsys.readouterr().out
    assert "fewer than 6 peers with multiples" in out and out.count("indicative: 5 meaningful peers, below 6") == 3
    assert cli.main([*base[:3], str(tmp_path / "none.duckdb"), *base[4:]]) == cli.EXIT_NOT_FOUND


def test_the_subjects_own_multiples():
    from aegis.valuation.multiples import multiples_of

    # EV = 10 x 50 shares + 300 debt + 20 NCI - 70 cash = 750
    assert multiples_of(SUBJECT, D(10)) == {"ev_revenue": D("0.75"), "ev_ebitda": D("3.75"), "pe": D("2.5")}
    no_eps = co.Subject(**{**SUBJECT.__dict__, "diluted_eps": None})
    assert multiples_of(no_eps, D(10))["pe"] is None
