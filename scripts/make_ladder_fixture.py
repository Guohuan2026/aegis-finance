"""Write tests/fixtures/hsy_ladder_facts.json: Hershey's balance-sheet cash facts (both concepts the concept map
lists for `cash`) at each debt snapshot date in data/curated/debt_instruments.csv, from the snapshot's own filing,
read from the local store built from the raw snapshot. Read-only on the store; the raw snapshot is untouched. The
trimmed companyfacts fixture lacks the 10-Q cash lines the maturity ladder shows (slice 2d-ii, D-072).

    python scripts/make_ladder_fixture.py --db data/local/aegis_m1.duckdb
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb

from aegis import debt
from aegis.credit import maturities
from aegis.standardize import statements as st

CIK = 47111
OUT = Path("tests/fixtures/hsy_ladder_facts.json")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--db", required=True)
    args = p.parse_args()
    table = debt.read_instruments(maturities.INSTRUMENTS)
    funded = table[(table.cik == CIK) & table.kind.isin(debt.FUNDED)]
    pairs = sorted({(r.accession, r.as_of.isoformat()) for r in funded.itertuples()})
    concepts = [c for c, _ in st.load_concept_map()["cash"]]
    con = duckdb.connect(args.db, read_only=True)
    facts = []
    for accession, as_of in pairs:
        facts += con.execute(
            f"""SELECT fact_id, cik, taxonomy, concept, unit, CAST(value AS VARCHAR), CAST(period_start AS VARCHAR),
                       CAST(period_end AS VARCHAR), accession, form, CAST(filed_date AS VARCHAR), fy, fp, frame,
                       snapshot_id
                FROM fact WHERE cik = ? AND taxonomy = 'us-gaap' AND unit = 'USD' AND accession = ?
                  AND period_start IS NULL AND period_end = ? AND concept IN ({", ".join("?" * len(concepts))})
                ORDER BY concept""",
            [CIK, accession, as_of, *concepts],
        ).fetchall()
    OUT.write_text(json.dumps({"facts": facts}, separators=(",", ":"), sort_keys=True) + "\n")
    print(f"{OUT}: {len(pairs)} snapshots, {len(facts)} facts")


if __name__ == "__main__":
    main()
