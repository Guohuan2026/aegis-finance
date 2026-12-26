# Treasury: funding the simulated revolver, and Apple's own funding

**Fact.** Of the commitment of {{case.rv_commitment}} $m, {{case.rv_undrawn}} $m is undrawn, in the {{case.rv_bucket}}
bucket, so the holder can be called on to fund that amount at the borrower's choice (D-165).

**Fact.** The amounts are simulated by the pinned generator, not a real position, and the book records:
{{case.g4}} (D-165).

**Judgment.** With no validated book, treasury cannot test this revolver against a portfolio limit or a
concentration measure. Its view covers this commitment and this maturity only; a larger or longer exposure would need
a new decision.

**Fact.** The issuer's usable cash at its year end is {{case.cash_value}} $m, and its funding need after dividends is
{{case.need_value}} $m, a surplus (D-164).

**Judgment.** A borrower that funds itself after dividends and holds this much cash has little reason to draw. Treasury
should still plan for the undrawn amount to be called in full, since the commitment runs for years.

**Judgment.** Support. The undrawn amount is small beside the issuer's cash, and planning for a full draw is a funding
assumption, not a reason to refuse the hold.
