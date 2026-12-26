# G4 route 2: options for a change to the pre-registered design

Written 2026-12-21 (D-220) at Guohuan's "Plan a design change". **A plan only: nothing here is adopted.** No rule,
map, threshold, list, result or gate verdict changes unless Guohuan approves an option. G4 stays failed (D-217).

## Where G4 stands

- The criterion (VALIDATION §4): at least 20 issuers pass data QA; below 20 the gate fails.
- Round 6 and its recount (D-216, entry 7fa309a3ca5d): 70 judged, 23 admitted, **12 eligible**; the reserve is spent.
- 47 were not admitted, mostly because a statement line is tagged only by a dimension member, so it cannot be footed.
- 11 were admitted but not assessed: 5 present no operating-income line (D.R. Horton, Chevron, HCA, Occidental,
  MasTec), 2 have a D&A gap (Alphabet, EMCOR), and 4 have profitability but only bounds on funding (McKesson, Costco,
  Jacobs, Target).

**Every one of these results has been seen.** Any change now is post hoc. It must be labelled as an amended design,
and the original failure must stay on the record.

## The options

| | Option | What changes | What stays | Main objection |
|---|---|---|---|---|
| A | One larger sample, same rules | One more batch of a size fixed in advance, from the same mechanical ranking | Footing, admission, map, eligibility, thresholds, one-third cap, cutoff, minimum of 20 | The sample is extended after a failure; it may still fall short |
| B | Change eligibility | For example, count the measured base interest cover as assessed debt service (today S3 can never clear, L125) | The minimum of 20, the 70 issuers | A rule chosen after seeing which issuers fail |
| C | Relax the footing engine | Accept more lines tagged only by a member | The 70 issuers | Same objection as B, the most work, and it touches the frozen issuer gate (D-130) |
| D | Lower the minimum | Fewer than 20 would pass | Everything else | VALIDATION §4 rules it out in words: the gate "does not pass with a smaller universe" |
| E | Leave G4 failed, change M6's dependency | M6 may start with G4 shown as failed wherever M4 output appears | Every gate, rule and result | The release carries a failed gate, stated openly |

For B and C, the count each would give has **not** been computed, following the guard set in D-159 (WWW1).

## Sizing option A

3,122 candidates passed the original as-filed screen (D-133) and 70 were used. 8 more eligible issuers are needed.

| Batch | Expected eligible | Chance of at least 8 |
|---|---|---|
| 50 | 8.6 | 0.62 |
| 70 | 12.0 | 0.86 |
| 100 | 17.1 | 0.97 |
| 150 | 25.7 | >0.99 |

These assume the old yield (12 of 70) carries over, with its uncertainty included (beta-binomial, Jeffreys prior).
**Read them as indicative, probably optimistic or pessimistic by an unknown amount:** later ranks are smaller
companies, the industry mix differs, and tier yields so far ran from 1 to 4 in 10.

Cost of 100 issuers: about 300 filings and 460 MB at the average size so far, plus submissions indexes for ranks
beyond 100. No paid service. Every download waits for Guohuan's approval.

## Recommendation (Codex BAC, Claude agrees): option A, once, with 100 more issuers

If Guohuan approves, these terms are frozen before any new filing is judged:

1. **One batch of 100**, ranks 71-170 of the same mechanical ranking, list caps continued as before. The original 70
   stay as they are; the new 100 are verified, and Guohuan approves the extended list before any QA (BAC4).
2. **No early stop and no second extension.** The whole batch is judged and whatever it gives stands. This replaces
   D-131's "when the reserve is spent below 20, G4 fails" for design v2 only.
3. **Same rules for all 170**, rerun from one clean commit, including the D-218 and D-219 fixes (BAC4). No change to
   footing, admission, map, eligibility, thresholds, cutoff or the minimum.
4. **20 must count after the one-third SIC cap** and after the monitor's input QA (BAC4). The chances above are
   before the cap.
5. **A pass is recorded as "G4 passed under amended design v2"**, only if all four G4 criteria hold. The v1 failure
   and the deliverables that state it are kept permanently (BAC3).
6. **If it falls short, G4 stays failed and the search ends.** Whether M6 may then proceed with G4 failed (option E)
   is a separate decision for Guohuan, not automatic (BAC1).

Steps after approval: verify ranks 71-170 (indexes for ranks beyond the 100 already held are a download); Guohuan
approves the list; Guohuan approves and runs the filings download; one gate round and one logged recount; Codex
reviews; Guohuan records the verdict.

## What Guohuan decides

- **Approve option A** as written above, or
- **choose option E**: keep G4 failed and let M6 start with the failure shown, or
- **hold**: nothing changes, and M6 stays blocked.
