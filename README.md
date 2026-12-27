# Aegis Finance

Aegis Finance studies one US company, **The Hershey Company**, and answers three questions: can it pay its debts, what
is it worth, and what could go wrong? It reads the SEC filings, builds a linked three-statement forecast, tests cash and
the bank covenant under stress, values the company, and writes the papers for a credit committee. Every figure leads
back to its source: a filing, published market data or a recorded assumption.

A smaller monitor looks for warning signs at 46 other companies. One command rebuilds Hershey's case from public files
and compares it with the approved results, without a key or a connection.

This is an educational project. It is not investment, credit or lending advice and not a credit rating, and no regulator
has approved it. Every credit exposure in it is **simulated**.

![The app page on Hershey's case, with the downside picked](docs/images/app_page_case.png)

## Hershey in five figures

| Figure | Result | What it is |
|---|---|---|
| Value per share | $174.58 | modelled, base case, at 2026-09-27, the last balance sheet; $176.75 carried forward to 2026-11-28 |
| Enterprise value | $43,002.3 million | modelled, base case, at 2026-09-27; 83% of it lies beyond FY2030 |
| Discount rate (WACC) | 6.58% | modelled, from market rates and cited inputs usable at 2026-11-28 |
| Long-term growth | 2.50% a year | Claude's judgment, from FY2031 on |
| Debt / EBITDA | 2.78x | calculated from reported FY2025 figures |

## Run it

You need `git` and [uv](https://docs.astral.sh/uv/getting-started/installation/). The [install guide](docs/INSTALL.md)
explains each line and what to do when one fails.

```bash
git clone https://github.com/Guohuan2026/aegis-finance.git
cd aegis-finance
uv venv --python 3.12
uv pip install --no-deps --only-binary :all: -r requirements-lock.txt
uv pip install --no-deps -e .
source .venv/bin/activate
aegis reproduce
```

The last command takes ten to thirty seconds. It says `same` 21 times, for 6 forecasts and 15 results, and checks 9 of
14 reports and committee packs figure by figure. The other 5 rest on a share price, which is not published, and are
named. This opens the page shown above, which reads the approved results and runs nothing:

```bash
streamlit run src/aegis/app/page.py
```

## One decision, from the evidence to the report

Hershey's bank credit line of $1,875.0 million ends on 2030-10-21. Should the forecast count on a renewal?

- **Evidence.** The credit agreement allows two extensions of one year each (SEC filing 0001628280-25-045714). The
  report for the third quarter of 2026 still gives the same end date (0001628280-26-068136).
- **Decision.** Guohuan chose no renewal (D-059). The model has a rule behind it: a line that has expired cannot lend.
  Hershey's notes are treated the other way: a new one replaces each one that falls due (D-059, L165).
- **Result.** Under these two assumptions the model pays everything that falls due until that day and first shows a gap
  on it: $586.2 million, and $1,272.4 million would need refinancing to keep the minimum cash. The gap follows from the
  assumptions. It does not say that Hershey will be unable to pay: the credit memo calls it "a refinancing date to plan
  for, not a forecast of default".
- **What would change it.** A filing that shows an extension or a new line. The assumption would get a new value and a
  new source, Guohuan would approve the set again, and every result would be run again.

## Who did what

Guohuan Yu owns the project. Guohuan chose the open assumptions of the base case, approved the reports, signed the
committee's decisions on Hershey and Apple, and decides what is published. Guohuan also approved the statement, debt and
share data that Claude typed from filings, on the evidence of automated checks, not row by row (L36). Other numbers,
such as the valuation inputs and the stress tests, Guohuan left to Claude; the records say which.

Claude, an AI model made by Anthropic, wrote the code, the documents and three of the four opinions in each committee
pack. Codex, an AI model made by OpenAI, answered the design questions that Guohuan delegated to it, reviewed the code
and the results, and wrote the fourth opinion, the validator's. Because it also advised on the design, its reviews are a
second opinion and not an independent check of the method (L139). No other person has reviewed the work yet.

## What to keep in mind

1. **One company in depth.** Only Hershey has the whole chain, from filing to committee (L14).
2. **The value rests on judgments.** Small changes in long-term growth or the discount rate move it a lot (L96).
3. **Only the base case passed the benchmark check.** It compares two ways to count interest (D-006). The downside and
   the four stresses missed its tolerance: they are evidence to discuss, not validated forecasts (L84, L87).
4. **The monitor shows little yet.** Its gate failed with 60 companies and again with 70. It passed after the sample
   grew to 170. 23 companies count, and for 20 of them the monitor cannot say whether they belong on the watchlist
   (L147, L152).
5. **Little outside proof.** Hershey's case came out the same on one Mac and on GitHub's Linux machines, but no
   outside expert has checked the project, and no person has tried its workbook in Excel by hand (L139, L160, L164).

All limits, each with its effect: [docs/LIMITATIONS.md](docs/LIMITATIONS.md).

## Where it stands

| Gate | What it checks | State |
|---|---|---|
| G1 | data and accounting | passed 2026-11-28 |
| G2 | three-statement model | passed 2026-12-03 |
| G3 | credit and valuation | passed 2026-12-14 |
| G4 | the monitor on many companies | failed twice, then passed 2026-12-23 under an amended design |
| G5 | reports and committee | passed 2026-12-18 |
| G6 | public release | closed 2026-12-26 with one waiver: no person has done the Excel check by hand |

The criteria and the evidence are in [docs/GATES.md](docs/GATES.md).

## Read further

| If you want | Read |
|---|---|
| a tour of the page in five minutes | [DEMO](docs/DEMO.md) |
| the result | [credit memo](docs/deliverables/hsy/2026-11-28/credit_memo/credit_memo.md), [stress report](docs/deliverables/hsy/2026-11-28/stress_report/stress_report.md), [Apple's signed case study](docs/deliverables/aapl/2026-11-28/final_case_study/final_case_study.md) |
| proof that it rebuilds | [REPRODUCIBILITY](docs/REPRODUCIBILITY.md) |
| how it is built | [TECHNICAL](docs/TECHNICAL.md), [DATA_SCHEMA](docs/DATA_SCHEMA.md), [POWERBI](docs/POWERBI.md) |
| every command | [COMMANDS](docs/COMMANDS.md) |
| the methods and the reasons | [METHODOLOGY](docs/METHODOLOGY.md), [DECISIONS](docs/DECISIONS.md) |
| how it is checked | [VALIDATION](docs/VALIDATION.md), [ERRORS found in filings](docs/ERRORS.md), [RISKS](docs/RISKS.md) |
| how it came about | [ROADMAP](docs/ROADMAP.md), [RESEARCH](docs/RESEARCH.md), [PILOT_SELECTION](docs/PILOT_SELECTION.md), [ARCHITECTURE, the first design](docs/ARCHITECTURE.md) |

Codes like D-059 are entries in DECISIONS, and L14 in LIMITATIONS.

## Data and licence

US Treasury yields and the federal funds rate: Source: Board of Governors of the Federal Reserve System (H.15 Selected
Interest Rates); the New York Fed calculates the federal funds rate, and its notice is in
[data/public](data/public/README.md). The 10-year corporate rate: Source: U.S. Department of the Treasury (HQM corporate
bond yield curve, monthly average spot rates). Neither endorses this project. Canadian rates and USD/CAD: Source: Bank
of Canada (Valet API), values as published, with transformations noted where applied; the Bank of Canada does not
endorse this project, and its exchange rates are indicative, not for trading. Company facts: U.S. Securities and
Exchange Commission, EDGAR, public filings, cited by accession number. Equity risk premium, betas and tax rate: Aswath
Damodaran, NYU Stern; the marginal tax rates in that file come from KPMG. Terms:
[docs/RELEASE_SOURCES.md](docs/RELEASE_SOURCES.md).

The code is under the [MIT licence](LICENSE); it does not cover the SEC's, the central banks' or other sources' data.
