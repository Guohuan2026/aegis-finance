"""The demo script against the page it shows, and its starter for the Mac (M6 increment 7; D-244). The page is clicked
as the script says, and each figure to be said is worked out from what then stands on it; the script may say no other
number. The starter runs with a stand-in for the program that opens a browser."""

from __future__ import annotations

import os
import re
import socket
import stat
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import pytest

from aegis import cli, reproduce, runrecord
from aegis.app import case, views
from tests.test_docs import command_lines, flat, read
from tests.test_reproduce import CLEAN

DEMO, STARTER = "docs/DEMO.md", Path("scripts/demo.command")
PACE = 130  # words a minute, slow enough for someone who hears of it for the first time
NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?%?")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
          "December")  # fmt: skip


def steps(text: str) -> list[tuple[str, int, str]]:
    """Each step of the script: its title, its seconds and its body."""
    script = text.split("## The script")[1].split("\n## ")[0]
    return [(title, int(seconds), body) for title, seconds, body in re.findall(
        r"^### \d+\. (.+?) \((\d+) seconds\)\n(.+?)(?=^### |\Z)", script, re.M | re.S)]  # fmt: skip


def spoken(text: str) -> str:
    """The words to say: the quoted lines, as one line of text."""
    return " ".join(" ".join(re.findall(r"^>(.*)$", text, re.M)).split())


def in_words(day: str) -> str:
    year, month, date = day.split("-")
    return f"{MONTHS[int(month) - 1]} {int(date)}, {year}"


def measures(at) -> dict[str, dict]:
    return {r["Measure"]: r for r in at.tabs[0].dataframe[0].value.to_dict("records")}


@pytest.fixture(scope="module")
def shown() -> dict[str, list[str]]:
    """What the script has a speaker say at each step, worked out from the page after the clicks of that step."""
    app_test = pytest.importorskip("streamlit.testing.v1").AppTest
    at = app_test.from_file(str(Path("src/aegis/app/page.py").resolve()), default_timeout=60).run()
    value = float(at.metric[0].value.strip("\\$"))
    far = re.match(r"(\d+)% of it lies beyond FY(\d+)", at.caption[3].value)
    results = case.read(Path(".")).results
    ladder, paid = results["credit ladder"]["ladder"], results["liquidity quarterly"]["schedule"]["payments"]
    line, base = f"{float(ladder['commitment']) / 1e6:,.0f} million dollars", measures(at)["First funding gap, $m"]
    day = base["When"].split(" ")[0]
    assert "revolver expires" in base["When"] and day == ladder["expiry"]
    before = [p for p in paid if p["when"] < day]  # "the first gap": none is missed before it, each bond is replaced
    assert len(before) == 7 and all(p["residual_need"] == 0 for p in before)
    assert all(p["refinanced"] == p["gross"] for p in before if p["instrument"].startswith("hsy-"))
    at.button_group[0].set_value("Downside").run()
    first, most = (measures(at)[f"{which} funding gap, $m"] for which in ("First", "Largest"))
    early, late = first["When, Downside"].split(" ")[0], most["When, Downside"].split(" ")[0]
    slider = at.select_slider(key="row 0")
    later = slider.options[slider.options.index(slider.value) + 1]
    assert float(later.strip("%")) - float(slider.value.strip("%")) == pytest.approx(0.5)  # "half a point"
    moved = float(slider.set_value(later).run().tabs[0].metric[5].value.strip("$"))
    counts = {m.label: int(m.value) for m in at.tabs[1].metric}
    issuers = views.quality(views.load(views.FOLDER, views.LOG, views.EXPORT))
    listed = {}
    for name in ("", "_v2"):
        rows = Path(f"data/curated/universe_ranked{name}.csv").read_text().splitlines()
        at_position = rows[0].split(",").index("position")
        listed[name] = sum(bool(r.split(",")[at_position]) for r in rows[1:])
    assert issuers["final_count"] == counts["on"] + counts["indeterminate"] + counts["off"]
    report, index = read("docs/REPRODUCIBILITY.md"), reproduce.json.loads(reproduce.INDEX.read_text())
    runs = {who: re.findall(rf"^\| \d+ \| {who}.*0 problems, (?:about )?([\d.]+) seconds", report, re.M)
            for who in ("fresh clone", "GitHub's copy")}  # fmt: skip
    assert len(runs["fresh clone"]) >= 4 and max(map(float, runs["fresh clone"])) <= 10  # "about ten seconds"
    assert len(runs["GitHub's copy"]) >= 1  # "on my Mac and on GitHub's Linux machines"
    terms = read("docs/reviews/g4_design_v2_terms.md")  # "one stricter counting rule was added", and no other
    assert re.findall(r"^## Amendment (\d+): (.+?) \(", terms, re.M) == [("1", "one business counts once")]
    assert "It can only lower the count." in " ".join(terms.split())
    replaced = "as long as new bonds replace the old ones until then."
    return {
        "What it is": [],
        "The value": [f"at about {value:.0f} dollars", f"But {far[1]} percent of the value of the whole business lies "
                      f"beyond {far[2]}."],
        "The main finding": [f"the first funding gap comes on {in_words(day)}, {replaced}",
                             f"a bank credit line of {line} ends.",
                             f"the base case is {float(base['Base']):.0f} million dollars short"],
        "A bad case": [f"much earlier, in {in_words(early).split(' ')[0]} {early[:4]}.",
                       f"By {in_words(late).split(' ')[0]} {late[:4]} the gap is "
                       f"{float(most['Downside'].replace(',', '')) / 1000:.1f} billion dollars."],
        "One assumption": [f"falls from about {value:.0f} to about {moved:.0f} dollars a share"],
        "The monitor": [f"warning signs at {issuers['admitted']} other companies",
                        f"from {listed['']} to {listed['_v2']} companies. The thresholds stayed the same, one stricter "
                        "counting rule was added, and it passed.",
                        f"For {counts['indeterminate']} of the {issuers['final_count']} companies that count,"],
        "The proof": [f"compares {len(index['forecasts']) + len(index['results'])} results with the approved ones"],
        "The limits": [],
        "The rate": [f"The rate goes to {later}."],
        "One minute": [f"the first funding gap comes on {in_words(day)}, {replaced}",
                       f"a bank credit line of {line} ends.",
                       f"{float(base['Base']):.0f} million dollars are missing"],
    }  # fmt: skip


def numbers(texts: list[str]) -> Counter[str]:
    return Counter(NUMBER.findall(" ".join(texts)))


def test_the_script_says_what_the_page_shows_and_no_other_number(shown):
    text = read(DEMO)
    script = steps(text)
    assert [title for title, _, _ in script] == list(shown)[:8]
    for title, _, body in script:
        said = spoken(body)
        assert [s for s in shown[title] if s not in said] == [], title
        assert numbers([said]) == numbers(shown[title]), title
    assert shown["The rate"][0] in " ".join(dict((t, b) for t, _, b in script)["One assumption"].split())
    minute = spoken(text.split("## One minute")[1].split("\n## ")[0])
    assert [s for s in shown["One minute"] if s not in minute] == []
    assert numbers([minute]) == numbers(shown["One minute"])


def test_the_script_fits_in_five_minutes_and_the_short_one_in_one():
    text = read(DEMO)
    script = steps(text)
    assert len(script) == text.count("\n### ") == 8 and sum(seconds for _, seconds, _ in script) <= 300
    slow = {title: words for title, seconds, body in script
            if (words := len(spoken(body).split())) > PACE * seconds / 60}  # fmt: skip
    assert slow == {}
    assert len(spoken(text.split("## One minute")[1].split("\n## ")[0]).split()) <= PACE


def test_everything_the_script_points_at_is_on_the_page():
    app_test = pytest.importorskip("streamlit.testing.v1").AppTest
    at = app_test.from_file(str(Path("src/aegis/app/page.py").resolve()), default_timeout=60).run()
    tab = at.tabs[0]
    places = {t.label for t in at.tabs} | set(at.button_group[0].options) | {s.value for s in tab.subheader}
    places |= {s.label for s in tab.select_slider}
    places |= set(re.findall(r"\*\*(.+?)\*\*", " ".join(m.value for m in tab.markdown)))
    places |= {name.removesuffix(", $m") for name in measures(at)}
    text = read(DEMO)
    pointed = set(re.findall(r"\*\*(.+?)\*\*", " ".join(text.split("## The words on the page")[0].split())))
    assert len(pointed) >= 10 and pointed - places == set()
    at.button_group[0].set_value("Downside").run()  # its first gap names a note
    seen = " ".join([*places, *(m.label for m in at.metric), *(c.value for c in at.caption), *(
        r["When, Downside"] for r in measures(at).values()), *(
        str(r["watch_state"]) for r in at.tabs[1].dataframe[0].value.to_dict("records"))]).lower()  # fmt: skip
    words = re.findall(r"^\| ([^|]+?) \| [^|]+ \|$", text.split("## The words on the page")[1], re.M)[1:]
    assert len(words) == 14 and [w for w in words if not re.search(rf"\b{re.escape(w.lower())}", seen)] == []


def test_the_proof_ends_with_the_words_the_script_waits_for(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(runrecord, "code_version", lambda *a, **k: CLEAN)
    monkeypatch.setattr(reproduce, "run", lambda out, main, check: out.mkdir() or reproduce.Report(out))
    assert cli.main(["reproduce", "--out", str(tmp_path / "again")]) == 0
    assert "\nThe same: 0 problems;" in capsys.readouterr().out and 'must say "The same: 0 problems"' in flat(DEMO)


# --- the starter ------------------------------------------------------------------------------------------------------


@pytest.fixture
def copy(tmp_path):
    """A project folder with the starter, this repository's page, and stand-ins that write down what they were told."""
    root, tools = tmp_path / "a project", tmp_path / "tools"
    for folder in (root / "scripts", root / ".venv/bin", tools):
        folder.mkdir(parents=True)
    starter = root / STARTER
    starter.write_bytes(STARTER.read_bytes())
    starter.chmod(STARTER.stat().st_mode)
    for name in ("src", "data", ".streamlit"):
        (root / name).symlink_to(Path(name).resolve())

    def program(path: Path, body: str) -> None:
        path.write_text(f"#!/bin/bash\n{body}\n")
        path.chmod(0o755)

    program(tools / "open", f'echo "$@" >> "{tmp_path}/opened"')
    program(root / ".venv/bin/python", f'exec "{sys.executable}" "$@"')
    program(root / ".venv/bin/streamlit", f'echo "$@" >> "{tmp_path}/page"; exec "{sys.executable}" -m streamlit "$@"')
    program(root / ".venv/bin/aegis", 'echo "asked for: $*"')
    env = os.environ | {"PATH": f"{tools}:{os.environ['PATH']}", "PYTHONPATH": str(Path("src").resolve()),
                        "PYTHONDONTWRITEBYTECODE": "1", "HOME": str(tmp_path), "TMPDIR": str(tmp_path)}  # fmt: skip

    def start() -> subprocess.Popen:
        return subprocess.Popen([str(starter)], cwd=tmp_path, env=env, text=True, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)  # fmt: skip

    return tmp_path, root, start


def answers(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("localhost", port)) == 0


def test_the_starter_opens_the_page_runs_the_proof_and_stops_the_page(copy):
    pytest.importorskip("streamlit")
    tmp, _, start = copy
    runs = [start(), start()]  # a second double-click must not disturb the first
    opened, deadline = tmp / "opened", time.monotonic() + 60
    while not (opened.exists() and len(opened.read_text().split()) == 2) and time.monotonic() < deadline:
        time.sleep(0.1)
    addresses = opened.read_text().split()
    ports = [int(re.fullmatch(r"http://localhost:(\d+)", address)[1]) for address in addresses]
    assert len(set(ports)) == 2 and all(map(answers, ports))  # the browser is only sent to a page that is ready
    assert sorted((tmp / "page").read_text().splitlines()) == sorted(
        f"run src/aegis/app/page.py --server.port {port}" for port in ports)  # fmt: skip
    said = [run.communicate("\n\n", timeout=60)[0] for run in runs]  # Return twice, and then the window is closed
    assert [run.returncode for run in runs] == [0, 0] and sorted(addresses) == sorted(
        re.search(r"http://\S+", s)[0] for s in said)  # fmt: skip
    assert [s.count("asked for: reproduce\n") for s in said] == [2, 2]
    deadline = time.monotonic() + 10
    while any(map(answers, ports)) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not any(map(answers, ports)) and list(tmp.glob("aegis-demo*")) == []


def test_the_starter_says_why_it_cannot_start(copy):
    tmp, root, start = copy
    page = root / ".venv/bin/streamlit"
    page.write_text("#!/bin/bash\necho no such page\nexit 3\n")
    said, _ = start().communicate("\n", timeout=60)
    assert "The page did not start. It said: no such page" in said
    page.unlink()
    run = start()
    said, _ = run.communicate("\n", timeout=60)
    assert run.returncode == 1 and 'Do the steps under "Run it" in README.md first.' in said
    assert not (tmp / "opened").exists()


def test_the_starter_is_ready_for_a_double_click_and_starts_what_the_readme_starts():
    assert STARTER.stat().st_mode & stat.S_IXUSR and STARTER.read_bytes().startswith(b"#!/bin/bash\n")
    line = next(c for c in command_lines(read("README.md")) if c.startswith("streamlit run"))
    assert f".venv/bin/{line} " in STARTER.read_text() and f"`{line}`" in read(DEMO) and f"`{STARTER}`" in read(DEMO)
