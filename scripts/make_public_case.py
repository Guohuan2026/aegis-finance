"""Make data/public/: the public input files of Hershey's case, its approved forecasts, the approved run log lines
behind the reports, and a copy of the monitor's logged export with its line of the run log.

Usage: PYTHONPATH=src python scripts/make_public_case.py <project with the raw files and the run log> <out folder>

Reads the project's `data/raw/`, `outputs/run_log.jsonl` and approved run folders, and writes only `<out folder>`. The
same inputs give the same bytes. Two files are copied whole (the SEC's company facts for Hershey, Treasury's HQM file)
and two are cut: the SEC's list of Hershey's filings to its 10-K and 10-Q rows, and the Federal Reserve Board's H.15
package to the four series the project loads, from START on, every line that is kept unchanged. The Board's package also
holds series of others (Moody's, the Bond Buyer index, swap rates), so it is not passed on whole (D-239).
It prints the two hashes that `reproduce.PINS` must hold.
"""

import hashlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path

from aegis import cli, reproduce, runlog, runrecord
from aegis.app import views
from aegis.deliver import committee
from aegis.export import powerbi
from aegis.ingest import plan as ingest_plan
from aegis.store import db

SEC = Path("data/raw/sec/2026-11-25")
RAW = {reproduce.FACTS: SEC / "companyfacts/companyfacts_HSY_CIK0000047111.json",
       reproduce.SUBMISSIONS: SEC / "hsy_filings/submissions__CIK0000047111.json",
       reproduce.H15: Path("data/raw/frb/2026-12-23/h15/FRB_h15_xml.zip"),
       reproduce.HQM: Path("data/raw/ust/2026-12-23/hqm/hqm_24_28.xls")}  # fmt: skip
FORMS = ("10-K", "10-K/A", "10-Q", "10-Q/A")
COLUMNS = ("accessionNumber", "form", "filingDate", "acceptanceDateTime", "reportDate")
START = "2026-10-01"  # the case reads the last usable value, so a few weeks before its date are enough
CUT = {
    reproduce.SUBMISSIONS: "only the rows of 10-K and 10-Q filings, and the five columns read; every value unchanged",
    reproduce.H15: f"only the series DGS2, DGS5, DGS10 and DFF, from {START}; every line kept is unchanged",
}
FOLDER = re.compile(r'(?<=")(?:/[^/"]+)+/(?=[^/"]+")')  # the folder of an absolute path; the file's own name stays
PRICES = "it needs Hershey's typed closing price, which is not published (H3)"
WITH_PRICES = ("value comps", "value reverse revenue-growth", "value reverse gross-margin")
APPROVED = {"credit metrics": "4daa3c77e2e6", "credit bridge": "9a548b197523", "credit cfads": "0545260359c3",
            "credit ladder": "069384d7db1f", "credit ltm": "ad081214d9f3", "credit risk": "7794d4bdfe4f",
            "liquidity quarterly": "234bec88163a", "liquidity covenant": "c524e74638bf",
            "liquidity refinancing": "868c1b3bd8c8", "liquidity headroom": "9eada2f929db", "value wacc": "4b865e5b80b3",
            "value dcf": "b3f35efe86a3", "value bridge": "d11b03cce590", "value grid wacc-growth": "689af3fc4e0c",
            "value grid margin-growth": "b4ea06a32047"}  # fmt: skip


def submissions(raw: bytes) -> bytes:
    doc = json.loads(raw)
    recent = doc["filings"]["recent"]
    keep = [i for i, form in enumerate(recent["form"]) if form in FORMS]
    cut = {"cik": doc["cik"], "name": doc["name"],
           "filings": {"recent": {c: [recent[c][i] for i in keep] for c in COLUMNS}}}  # fmt: skip
    return (json.dumps(cut, indent=1, sort_keys=True) + "\n").encode()


def h15(raw: bytes, names: set[bytes]) -> bytes:
    """The Board's own lines: its header, each named series with its description, and its dates from START on."""
    with zipfile.ZipFile(io.BytesIO(raw)) as package:
        lines = package.read("H15_data.xml").splitlines(keepends=True)
    out, inside, keep = [], False, False
    for line in lines:
        if series := re.search(rb'<[\w:]*Series [^>]*SERIES_NAME="([^"]+)"', line):
            inside, keep = True, series[1] in names
        day = re.search(rb'TIME_PERIOD="([\d-]+)"', line)
        if not inside or (keep and not (day and day[1].decode() < START)):
            out.append(line)
        if re.search(rb"</[\w:]*Series>", line):
            inside = False
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as package:  # a fixed time, so the same lines give the same bytes
        info = zipfile.ZipInfo("H15_data.xml", (2026, 12, 23, 0, 0, 0))
        package.writestr(info, b"".join(out), zipfile.ZIP_DEFLATED, 9)
    return packed.getvalue()


def forecast(root: Path, run: str, to: Path) -> dict[str, str]:
    """An approved run's forecast, copied as it is once its folder holds every file with the hash its record gives."""
    folder = root / run
    record = json.loads((folder / "model.run.json").read_text())
    problems = runrecord._check_folder(folder, record)
    if problems or record["run_id"] != run or record["publication"] != "verified":
        sys.exit(f"{folder}: not the approved run: {problems}")
    to.write_bytes((folder / runrecord.FORECAST).read_bytes())
    return {"approved_run": run, "label": record["label"], "sha256": hashlib.sha256(to.read_bytes()).hexdigest(),
            "checksum": reproduce.forecast_checksum(to)}  # fmt: skip


def export(project: Path, out: Path) -> None:
    """The monitor's export as it was logged, and its line of the run log, once the app's own checks accept both."""
    folder, log = project / powerbi.FOLDERS["v2"], project / runlog.LOG
    views.load(folder, log, views.EXPORT)
    (out / views.FOLDER.name).mkdir()
    for path in folder.glob("[!.]*"):
        (out / views.FOLDER.name / path.name).write_bytes(path.read_bytes())
    (line,) = [x for x in log.read_text().splitlines() if json.loads(x)["entry_id"] == views.EXPORT.entry_id]
    (out / views.LOG.name).write_text(line + "\n")


def main(project: Path, out: Path) -> None:
    case = out / "hsy"
    case.mkdir(parents=True)
    (out / reproduce.FORECASTS.name).mkdir()
    names = {s.name.encode() for s in ingest_plan.load(Path("configs/ingest.toml")).frb_series}
    make = {reproduce.SUBMISSIONS: submissions, reproduce.H15: lambda raw: h15(raw, names)}
    files = {}
    for name, source in RAW.items():
        entry = db.manifest_entry(project / source)  # refused when it is not the file its manifest describes
        raw = (project / source).read_bytes()
        data = make[name](raw) if name in make else raw
        (case / name).write_bytes(data)
        files[name] = {"url": entry["url"], "retrieved_at": entry["retrieved_at"], "bytes": len(data),
                       "sha256": hashlib.sha256(data).hexdigest(), "original_sha256": hashlib.sha256(raw).hexdigest(),
                       "cut": CUT.get(name, "nothing: the whole file, byte for byte")}  # fmt: skip
    (case / "MANIFEST.json").write_text(json.dumps({"files": files}, indent=2, sort_keys=True) + "\n")

    log = project / runlog.LOG
    raw = log.read_text().splitlines(keepends=True)
    lines = runlog.verified(log)
    command = {e["entry_id"]: e["command"] for e in lines if "command" in e}
    approved = {name: next(i for i in command if i.startswith(short)) for name, short in APPROVED.items()}
    folders = sorted(p.parent for pattern in reproduce.REPORTS for p in Path(".").glob(pattern))
    asked, cited = {}, set()
    texts = "".join(p.read_text() for folder in folders for p in folder.iterdir())
    small = out / "cited.jsonl"  # the lines whose ids the reports name: enough for their checks, and read faster
    small.write_text("".join(line for line, e in zip(raw, lines, strict=True) if e["entry_id"] in texts))
    for folder in folders:
        cited |= {d for p in folder.iterdir() for d in re.findall(r"\bD-(\d{3})\b", p.read_text())}
    with runlog.held(small) as read:  # the entries that each check reads, directly or through its sources
        for folder in folders:
            read.clear()
            if problems := cli.report_problems(folder, small):
                sys.exit(f"{folder}: {len(problems)} problems with the project's own log")
            asked[folder.as_posix()] = set(read)
    small.unlink()
    priced = {i for i, name in command.items() if name in WITH_PRICES}
    ids = (set(approved.values()) | {i for wanted in asked.values() for i in wanted}) - priced
    kept = [FOLDER.sub(reproduce.CUT, line) for line, e in zip(raw, lines, strict=True) if e["entry_id"] in ids]
    (out / reproduce.EXTRACT.name).write_text("".join(kept))
    runs = [c["run_id"] for c in runlog.result_of(approved["liquidity headroom"], log)["result"]["columns"]]
    forecasts = {}
    for name, run in zip((reproduce.BASE, *reproduce.STRESSES), runs, strict=True):
        root = project / "outputs" / name.replace(reproduce.BASE, "hsy") / "runs"
        forecasts[name] = forecast(root, run, out / reproduce.FORECASTS.name / f"{name}.csv")
    export(project, out)
    index = {
        "about": "What `aegis reproduce` must rebuild (docs/METHODOLOGY.md, section 38). Made by "
                 "scripts/make_public_case.py.",
        "extract_sha256": hashlib.sha256((out / reproduce.EXTRACT.name).read_bytes()).hexdigest(),
        "entries": {i: command[i] for i in sorted(ids)},
        "cut_lines": {e["entry_id"]: places for e in map(json.loads, kept) if (places := reproduce.cut_places(e))},
        "forecasts": forecasts,
        "results": {name: {"entry": i, "checksum": reproduce.checksum(name, runlog.result_of(i, log)["result"], True)}
                    for name, i in approved.items()},
        "reports": {f: sorted(wanted) for f, wanted in asked.items() if not wanted & priced},
        "reports_not_checked": {f: PRICES for f, wanted in asked.items() if wanted & priced},
        "results_not_here": {name: PRICES for name in WITH_PRICES},
        "decisions": sorted(cited & committee.known().decisions),
    }  # fmt: skip
    (out / reproduce.INDEX.name).write_text(json.dumps(index, indent=1) + "\n")
    print(f"{out}: {len(files)} files, {len(ids)} entries, {len(index['reports'])} reports checkable, "
          f"{len(index['reports_not_checked'])} not")  # fmt: skip
    for path in reproduce.PINS:
        print(
            f"PINS[{path.name}] = {hashlib.sha256((out / path.relative_to(reproduce.PUBLIC)).read_bytes()).hexdigest()}"
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
