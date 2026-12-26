# Show the project in five minutes

A script for showing Aegis Finance to someone who has never seen it. It says what to click, what appears and what to
say. The quoted words are for Guohuan, the project's owner. Without them, the steps are a guided tour for anyone.

Every figure here is an approved result. A test clicks through the page and compares each one (`tests/test_demo.py`).

## Before you start

1. On a Mac, double-click `scripts/demo.command` in the project's folder. A window opens, and then the page opens in the
   browser. If the Mac asks whether Terminal may use files in this folder, say yes. On another computer, run the line
   `streamlit run src/aegis/app/page.py` from the [README](../README.md).
2. Rehearse the proof: click the window that opened first and press Return. After about ten seconds it must say "The
   same: 0 problems". If it says anything else, leave out step 7.
3. Go back to the page. The tab **Hershey case** is open and the scenario **Base** is picked.

If the page does not open, show the picture in the README. It is the same page with the scenario **Downside** picked.

## The script

### 1. What it is (40 seconds)

Show the top of the page.

> This is a study of one company, Hershey. It asks three questions. Can Hershey pay its debts? What is it worth? And
> what could go wrong?
>
> It starts from the reports that Hershey files with the SEC. I chose the company and the open assumptions of the base
> case. Claude, an AI model, wrote the code, and Codex, a second AI model, reviewed it. It is an educational project,
> not investment advice.

### 2. The value (25 seconds)

Point at the five figures.

> The model values one share at about 175 dollars. But 83 percent of the value of the whole business lies beyond 2030.
> So this number rests on judgments. In a moment I show how much it moves.

### 3. The main finding (55 seconds)

Scroll down to the three charts. Point at the last one, **Liquidity at year end**: the line falls in 2030. Then scroll
to the table **Cash and credit under this scenario** and point at **First funding gap**.

> Can Hershey pay its debts? In the model's base case the first funding gap comes on October 21, 2030, as long as new
> bonds replace the old ones until then.
>
> On that day a bank credit line of 1,875 million dollars ends. The filings I used show no extension, so I assumed
> that it is not renewed. Then the base case is 586 million dollars short. That does not mean that Hershey will
> default. It means that this date needs a plan.

### 4. A bad case (50 seconds)

Scroll up to **What if the business does worse?** and click **Downside**. Point at the last chart, then at the same line
of the table.

> Now a bad case. Cocoa costs more, sales fall, and new debt is dearer. The first gap comes much earlier, in
> February 2028. By October 2030 the gap is 4.7 billion dollars.
>
> One warning, which also stands on the page. This scenario missed the model's own benchmark check. It shows how the
> case reacts. It is not a validated forecast.

### 5. One assumption (35 seconds)

Scroll down to **What if the assumptions are different?** Click the round handle of **Discount rate (WACC)**, then press
the right arrow key once. The rate goes to 7.08%.

> Here I change one assumption, the discount rate, by half a point. The value falls from about 175 to about 153
> dollars a share. That is why the value should never stand without its assumptions.

### 6. The monitor (50 seconds)

Scroll to the top and click the tab **Watchlist**.

> The second part looks for warning signs at 46 other companies. Its acceptance test failed twice, because too few
> companies had usable data. I kept both failures on record. Then I had the sample enlarged from 70 to 170 companies.
> The thresholds stayed the same, one stricter counting rule was added, and it passed.
>
> It still shows little. For 20 of the 23 companies that count, it cannot say whether they belong on the list.

### 7. The proof (25 seconds)

Click the window that opened first and press Return. The results count through.

> This rebuilds the Hershey case from public files, without the internet. It takes about ten seconds and compares 21
> results with the approved ones.

### 8. The limits (20 seconds)

> Three things to keep in mind. Only Hershey went through the whole chain. The proof ran on my Mac and on GitHub's
> Linux machines, nowhere else. And no outside expert has checked it.

To stop, close the window that opened first. If the Mac asks whether to end the running programs, say yes.

## One minute, without a computer

> I own an educational project about one company, Hershey. It asks whether Hershey can pay its debts, what it is worth
> and what could go wrong. Two AI models did the building: Claude wrote the code, and Codex reviewed it. I chose the
> open assumptions of the base case and approved the reports.
>
> In the model's base case the first funding gap comes on October 21, 2030, as long as new bonds replace the old ones
> until then. On that day a bank credit line of 1,875 million dollars ends. If it is not renewed, 586 million dollars
> are missing. That is a date to plan for, not a forecast of default.
>
> The lending in it is simulated, and no outside expert has checked it.

## The words on the page

| On the page | In plain words |
|---|---|
| Modelled value per share | what one share would be worth if the forecast and its assumptions came true; not a share price |
| Modelled enterprise value | the value of the whole business, for lenders and shareholders together |
| Discount rate (WACC) | the yearly return that lenders and shareholders together require; the higher it is, the less future cash is worth today |
| Long-term growth | how fast the cash flow is assumed to grow each year after 2030 |
| Debt / EBITDA | the debt, counted in years of earnings before interest, taxes, depreciation and amortization |
| Note | a bond: a loan from investors with a fixed end date; the forecast replaces each one with a new one |
| Revolver | the credit line at the banks: money can be drawn, paid back and drawn again until the line ends |
| Commercial paper | short-term borrowing from investors; the credit line stands behind it |
| Liquidity | cash plus the part of the credit line that is still free |
| Funding gap | the cash that is missing on a day when everything due is paid |
| Refinancing need | the new money needed on that day to pay what is due and still keep the minimum cash |
| Covenant | a promise in the loan contract; here a profit measure must be at least 2.0 times the interest expense |
| DSCR | the cash of a year, before debt payments, divided by the interest and debt due in that year; below 1 that cash alone is not enough |
| Indeterminate | some signals cannot be computed, and they could change the answer |
