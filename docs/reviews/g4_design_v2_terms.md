# G4 under amended design v2: the terms

Frozen 2026-12-21 (D-221), **before any filing of the 100 new issuers was downloaded or judged**. Guohuan chose option
A of `g4_route2_options_2026-12.md` in chat ("Add 100 companies", 13:14 EST). Codex settled the details (BAD1-7).

**This is an amendment after a failure.** All 70 results of design v1 were known when it was chosen. The v1 failure
(D-164, D-217) stays on the record whatever v2 gives.

## The sample

1. Ranks 71-170 of the same mechanical ranking (METHODOLOGY 26.1-26.2) join the original 70 as one batch, "extension
   1". The first 70 places do not change. The one-third group cap for this batch is a third of 170, which is 56.
2. Candidates are verified from their own submissions index, as before. One that fails verification is dropped and the
   next in rank moves up. This is the only way the list can change, and it happens before any QA.
3. The 170-name list is a new file, `data/curated/universe_ranked_v2.csv`, approved by Guohuan against its SHA-256. The
   v1 list, its approval and the records of rounds 1-6 stay byte-identical. v2 is used only when asked for by name.

## The judging

4. **No early stop and no second extension.** All 170 are judged, from one clean commit.
5. **Every rule is unchanged:** the footing engine and issuer gate (D-130), the as-of cutoff (2026-11-28), the monitor
   rules (2b9281ab3165), policy (073a48dfc578) and eligibility, the concept map (826badc8b268) and the issuer rows
   (5c41584865c3). **No new issuer row is written for a new issuer**, even for a gap like those D-161 filled.
6. Two existing procedures stay open, as they were in v1:
   - a filing defect confirmed in `universe_defects.csv` turns a refused year into a failed one, so it can only lower
     the count;
   - an issuer held for conflicting comparatives may be cleared by a reconciliation Guohuan approves (JJJ1-3). **Every**
     held issuer is reviewed, and every outcome written down, before the monitor count is computed. One left unresolved
     does not count.
7. A processing fault (our code, not the filing) may be fixed for that fault only, with tests. All 170 are then judged
   again from one commit. Any changed verdict among the first 70 is reported against round 6, not tuned.

## The result

8. One gate round over all 170, then all reviews, then **exactly one** logged monitor recount. That recount is the
   result.
9. The issuers counted are those eligible after the monitor's input QA, under the one-third cap (METHODOLOGY 26.6). **At
   least 20 must count.**
10. A result is refused unless exactly the 170 approved CIKs were judged (BAD7).
11. If 20 count and the other three G4 criteria still hold, Guohuan may record "G4 passed under amended design v2".
12. If fewer than 20 count, G4 stays failed and the search ends. Whether M6 may then go ahead with G4 failed is a
    separate decision for Guohuan.

## Order of work

1. Guohuan approves pool blocks 3 and 4 (ranks 101-200, 100 submissions indexes) and runs the download. Ranks 71-100
   are already verified. Ranks 171-200 are spares for item 2.
2. Older index pages, if verification needs any. Then the 170-name list is written and Guohuan approves it.
3. The gate gets its v2 option and the check of item 10. Guohuan approves and runs the filings download (about 300
   zips, about 460 MB).
4. Items 8 to 12.

## Amendment 1: one business counts once (in force since 2026-12-21)

Proposed 2026-12-21 (D-223, Codex BAE1-2, BAE4) and **approved by Guohuan the same day with the 170-name list**
("Approve list and rule", D-224), before any filing of a new issuer was downloaded or judged. It can only lower the count.

The ranking takes filers (CIKs), not businesses, so the list holds two pairs with the same FY2025 revenue: Plains All
American Pipeline LP (94) with Plains GP Holdings LP (101), and Charter Communications (66) with CCO Holdings LLC (73).
The terms above do not say how to count them.

13. The 170-name list stays exactly as the rule gives it.
14. Issuers joined by consolidation form one group, directly or through a parent that is not eligible or not listed. Of
    each group **only the highest-ranked eligible issuer counts**, applied before the one-third cap. The result states
    the count with and without this rule.
15. The groups come from a register written after the filings are downloaded and **before the gate runs**. Each entry
    cites the issuer's own 10-K usable at the cutoff that shows the consolidation. Equal revenue is only a lead, not
    proof. Guohuan approves the register against its SHA-256.
16. A pair found later may be added only with the same evidence and Guohuan's approval. None may be removed.

The register of item 15 is `data/curated/universe_groups.csv` (SHA-256 0cbf8a137418): two pairs, approved by Guohuan on
2026-12-21 before the gate ran (D-226).

**Result (2026-12-23):** 23 count, 20 needed (D-230). Guohuan recorded "G4 passed under amended design v2" (D-231).
