"""5d-i audit (read-only): every non-reported treasury input in the 44 filings the logged watchlist run read."""

import csv
import json
import re
import sys
from pathlib import Path

from aegis import runlog
from aegis.treasury import inputs as tin
from aegis.xbrl import filing as xf

out = Path(sys.argv[1])
entry = next(e for e in runlog.read_log(Path("outputs/run_log.jsonl")) if e["entry_id"].startswith("a74ee6b83235"))
names = {}
for r in entry["result"]["rows"]:
    names[r["cik"]] = r["name"]
zips = {p.name: p for p in Path("data/raw/sec").rglob("*-xbrl.zip")}
measures = tin.read_map(tin.MAP)
by_measure = {}
with open(tin.MAP) as fh_map:
    for row in csv.DictReader(fh_map):
        by_measure.setdefault(row["measure"], []).append(row["concept"])
seen_acc = set()
with out.open("w") as fh:
    for f in entry["result"]["filings"]:
        if f["accession"] in seen_acc:
            continue
        seen_acc.add(f["accession"])
        path = zips[f["zip"]]
        filing = xf.load_zip(path)
        got = tin.extract(filing, measures, cik=f["cik"], accession=f["accession"], map_digest=tin.map_sha256(tin.MAP))
        parents = {}
        for arcs in filing.calculation.values():
            for parent, child, _w in arcs:
                parents.setdefault(child, set()).add(parent)
        children = {}
        for role, arcs in filing.calculation.items():
            for parent, child, w in arcs:
                children.setdefault(parent, []).append((child, str(w), role.rsplit("/", 1)[-1]))
        for v in got.values:
            if v.offset not in (0, -1) or v.status == "reported":
                continue
            named = re.findall(r"\b[a-z][a-z0-9-]*:[A-Z][A-Za-z0-9]+", v.detail)
            for m in re.findall(r"presents ([a-z_, ]+) instead", v.detail):
                for meas in [x.strip() for x in m.split(",")]:
                    named += by_measure.get(meas, [])
            facts = []
            for c in dict.fromkeys(named):
                hits = [
                    fa
                    for fa in filing.facts
                    if fa.concept == c and not fa.dims and fa.end == v.end and fa.start == v.start
                ]
                if not hits:
                    continue
                facts.append(
                    {
                        "concept": c,
                        "value": sorted({str(fa.value) for fa in hits}),
                        "caption": " | ".join(sorted({(fa.caption or "")[:80] for fa in hits})),
                        "calc_parents": sorted(parents.get(c, ())),
                        "siblings": sorted({k for p in parents.get(c, ()) for k, _, _ in children.get(p, [])}),
                    }
                )
            fh.write(
                json.dumps(
                    {
                        "cik": f["cik"],
                        "name": names.get(str(f["cik"]), "Hershey" if f["cik"] == 47111 else ""),
                        "accession": f["accession"],
                        "fye": str(got.fiscal_year_end),
                        "measure": v.measure,
                        "offset": v.offset,
                        "status": v.status,
                        "detail": v.detail,
                        "facts": facts,
                    }
                )
                + "\n"
            )
        print(f["accession"], "done", flush=True)


def _short(text: str, n: int = 10) -> str:
    words = text.split()
    return " ".join(words[:n]) + (" ..." if len(words) > n else "")


if len(sys.argv) > 2:  # the evidence CSV the package cites
    with open(sys.argv[2], "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["cik", "issuer", "accession", "fiscal_year_end", "measure", "offset", "status", "detail",
                    "presented_concept", "presented_value", "caption_first_words", "calculation_parents"])  # fmt: skip
        for line in out.read_text().splitlines():
            r = json.loads(line)
            base = [r["cik"], r["name"], r["accession"], r["fye"], r["measure"], r["offset"], r["status"], r["detail"]]
            if not r["facts"]:
                w.writerow([*base, "", "", "", ""])
            for f in r["facts"]:
                captions = " | ".join(_short(c) for c in f["caption"].split(" | "))
                w.writerow([*base, f["concept"], "; ".join(f["value"]), captions, "; ".join(f["calc_parents"])])
