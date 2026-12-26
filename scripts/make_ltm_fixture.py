"""Write tests/fixtures/hsy_ltm_facts.json: Hershey's duration facts for the LTM inputs that the covenant map does
not carry (data/curated/ltm_inputs.csv less data/curated/covenant_inputs.csv: operating profit, D&A, CFO, capex,
other non-operating income, interest paid), from the filings in tests/fixtures/hsy_covenant_facts.json, read from
the local store built from the raw snapshot. Read-only on the store; the raw snapshot is untouched (slice 2e, D-073).

    python scripts/make_ltm_fixture.py --db data/local/aegis_m1.duckdb
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb

from aegis.credit import ltm, quarterly

CIK = 47111
FILINGS = Path("tests/fixtures/hsy_covenant_facts.json")
OUT = Path("tests/fixtures/hsy_ltm_facts.json")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--db", required=True)
    args = p.parse_args()
    concepts = lambda path: {d.concept for defs in quarterly.load_inputs(path).values() for d in defs}  # noqa: E731
    extra = sorted(concepts(ltm.INPUTS) - concepts(quarterly.INPUTS))
    keep = [f[0] for f in json.loads(FILINGS.read_text())["filings"]]
    con = duckdb.connect(args.db, read_only=True)
    facts = con.execute(
        f"""SELECT fact_id, cik, taxonomy, concept, unit, CAST(value AS VARCHAR), CAST(period_start AS VARCHAR),
                   CAST(period_end AS VARCHAR), accession, form, CAST(filed_date AS VARCHAR), fy, fp, frame, snapshot_id
            FROM fact WHERE cik = ? AND taxonomy = 'us-gaap' AND unit = 'USD' AND period_start IS NOT NULL
              AND accession IN ({", ".join("?" * len(keep))}) AND concept IN ({", ".join("?" * len(extra))})
            ORDER BY accession, concept, period_start, period_end""",
        [CIK, *keep, *extra],
    ).fetchall()
    OUT.write_text(json.dumps({"facts": facts}, separators=(",", ":"), sort_keys=True) + "\n")
    print(f"{OUT}: {len(keep)} filings, {len(extra)} concepts, {len(facts)} facts")


if __name__ == "__main__":
    main()
