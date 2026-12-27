# Sources and terms of the shipped files

Read on 2026-12-23 and 2026-12-24 (M6 increments 1, 1b and 3; D-233, D-234, D-236, D-239). This is a reading of the
public terms by Claude, checked by Codex. It is not legal advice. `configs/release.toml` holds the decision for every file
and `aegis release check` enforces it.

| Source | What ships | Terms, as read | What this project does |
|---|---|---|---|
| **SEC EDGAR** | Facts from filings, quotations under 15 words with their accession numbers, and the hashes and URLs of downloads. Hershey's company facts as the SEC sends them, and when its 10-K and 10-Q filings were accepted (`data/public/hsy/`, D-239). Figures of 46 companies from their filings, each with its accession number, in the monitor's tables (`data/public/powerbi_v2/`, D-241). No filing document | [SEC website policy](https://www.sec.gov/about/privacy-information), reviewed 2026-12-07: information on sec.gov is public and may be copied and passed on without permission; a citation is asked for. It does not say who holds the copyright in what companies file | Cites the SEC and the accession number, ships facts and short quotations only, and marks the cut list of filings as its own cut |
| **FRED**, Federal Reserve Bank of St. Louis | Nothing. Older notes and assumption texts name it as the source used until 2026-12-23 | [FRED legal page](https://fred.stlouisfed.org/legal/): FRED content may not be stored, cached, archived, passed on or put in a database, and the API may not be used in developing software. Public-domain series may be used only without such a use. A licence ends by itself when the terms are broken. All copies must then be destroyed, no period of grace is given, and the API's terms also ask for a confirmation to the Bank that this was done | No longer used. The stored copies were deleted on 2026-12-23 (D-235), and the client and its tests were removed the same day (D-236). The list of that download (addresses, times and hashes) is private. Every rate this project shows is now read from the publisher's own file, the two rows below. Whether to write to the Bank is Guohuan's decision (D-234) |
| **Federal Reserve Board**, H.15 | Hashes and URLs of the download, the few rates quoted in documents, assumption sets and tests, and an extract with four series from 2026-10-01 on (`data/public/hsy/`, D-239). The rest of the file, with rates of other publishers, does not ship | [Board's notice](https://www.federalreserve.gov/disclaimer.htm), 2024-08-02: its information is in the public domain unless marked otherwise and may be copied and passed on, with a citation. [H.15](https://www.federalreserve.gov/releases/h15/) needs no key; its file is offered on the release page | The source of the Treasury yields and the federal funds rate (D-236). Names the Board as the source and marks the extract as its own cut. The whole file stays on this Mac |
| **Federal Reserve Bank of New York**, effective federal funds rate | Its daily values from 2026-10-01 to 2026-12-22 inside the H.15 extract, and the few quoted | [Terms of use](https://www.newyorkfed.org/privacy/termsofuse), updated 2023-06-09, read 2026-12-24: its content may be copied, changed and passed on, a change must be marked, and no endorsement may be suggested. Whoever passes on a reference rate adds a set notice | Reads the rate from the Board's file, where nothing marks it as restricted. The notice stands in `data/public/README.md` all the same |
| **US Treasury**, HQM corporate curve | Hashes and URLs of the download, the few rates quoted in documents, assumption sets and tests, a test file with invented rates in Treasury's layout, and since D-239 the file itself (`data/public/hsy/`) | [Treasury's page](https://home.treasury.gov/data/treasury-coupon-issues-and-corporate-bond-yield-curve/corporate-bond-yield-curve) posts the spot-rate files without a key. Neither it nor the site's policy page states reuse terms. A work of the US government has no copyright in the United States ([17 U.S.C. 105](https://www.copyright.gov/title17/92chap1.html#105)) | The source of the 10-year corporate rate: the row for 10.0 years of the monthly average spot rates (D-236). Names Treasury as the source. The file ships as it was downloaded, as a work of the US government |
| **Bank of Canada**, Valet | Hashes and URLs, and a synthetic test file | [Terms](https://www.bankofcanada.ca/terms/): free to use and pass on, naming the Bank and any change, with no hint of its endorsement. Its exchange rates come from LSEG, and the Bank gives no permission for third parties' content | Ships no observation. If one is ever needed, yields only |
| **Damodaran**, NYU Stern | Four figures, each cited | [Usage rules](https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datahistory.html): he wants the data widely used, sets few rules, and thanks those who name the source without asking for it. For the marginal tax rates [his data page](https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datacurrent.html) asks users to credit KPMG | Cites each figure, and credits KPMG in the README |
| **A commercial price site** | Nothing | Not read, so the right to publish the price is **not verified**. RESEARCH notes that such sites bar passing prices on | Guohuan decided to publish no share price (H3, D-245). The seven files that show Hershey's one typed close are private, and so is the draft of one of them, which compares the price with the value in words. The numbers from which a close could be worked out are taken out of the other documents. The six peers' closes appear in no tracked file |
| **StockAnalysis**, a second price site | Nothing | [Terms](https://stockanalysis.com/terms-of-use/), updated 2026-11-10, read 2026-12-26: personal use in a browser; no bots or scrapers, but AI agents that follow its robots file are excepted, and that file does not bar its price history. [Its sources](https://stockanalysis.com/data-sources/) are Cboe and the consolidated tape | Seven closes were compared once with the typed ones (D-248). No price was kept |
| **XBRL taxonomies** (FASB, SEC, XBRL International, W3C) | Hashes, sizes and URLs; element names in the concept maps | Not read, because no taxonomy file ships | Keeps the files local |
| **Python packages** | Names and versions only | 53 packages, by their own metadata: MIT, BSD, Apache, PSF and similar licences, and MPL 2.0 for certifi and Hypothesis | Bundles none |

**Private details.** On 2026-12-23 the check found no key, password, email address, home folder or agent id in the
files that ship or are held. That is what a search for known forms found, not a proof that there is none. The decision
log had 34 agent ids, one home folder and two names of another private project; each was replaced by a marker in square
brackets, and every decision kept its text (D-233). The working log (`RUN_SUMMARY.md`) and the raw questions to Codex
(`docs/REVIEW.md`) stay private. The git history stays private too, because each commit carries a personal email.

On 2026-12-24 the check found one more: a line of the run log that was to ship held the path of a temporary folder and a
session id. The folder is cut from the public copy, and `data/public/CHECKSUMS.json` says where (D-239).

On 2026-12-25 the check took two long decimals in the monitor's treasury table for keys (D-241). They are shares of a
revenue change with 32 decimals. The rule for that one file now says so. It holds only for the exact file that was
reviewed, and only for a decimal that fills its field in one named column. Everywhere else the check looks for keys as
before.

**What the check cannot do.** It knows the forms of private details listed in `src/aegis/release.py`, not every
possible one, and it does not read pictures: a file that is not text ships only as the exact bytes that Claude looked at.
It finds a typed price only as the number itself, not a number worked out from one (L166). So the release has to be read
as well. Two AI models read it: Claude, which also wrote it, and Codex, which read parts. The only person known to have
read any of it as a release is Guohuan, who read the README (L168).

## Where this copy comes from

The public repository is a copy. The owner works in a private one, and `aegis release export` makes the copy from one
saved version and compares every file with it. Each commit of the copy names its version (D-245 to D-247). Fourteen
files are left out:

- seven that show Hershey's share price: the valuation report, its final and the presentation, each with its manifest,
  and the equity analyst's opinion in Hershey's committee pack;
- the draft of that opinion, which compares the price with the value in words;
- the working log (`RUN_SUMMARY.md`) and the raw questions to Codex (`docs/REVIEW.md`), which some documents name;
- private texts of the owner, the test that checks them, and a test that looks for numbers which rest on a share
  price;
- the list of the files that were once downloaded from FRED.

Square brackets in [DECISIONS](DECISIONS.md) and [GATES](GATES.md) mark the places where a private detail, or a number
that rests on a share price, was taken out.
