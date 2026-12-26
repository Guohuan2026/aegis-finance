# Treasury: funding the simulated holding, and Hershey's own funding

**Fact.** The holding is fully funded: commitment {{exposure.total_commitment}} $m, funded {{exposure.total_funded}} $m and
undrawn {{exposure.total_undrawn}} $m, so no undrawn commitment can be drawn on the holder (D-165).

**Fact.** Its amounts are simulated by the pinned generator, not a real position, and the M4 book beside it records:
{{exposure.g4}} (D-165).

**Judgment.** With no validated book, treasury cannot test this holding against a portfolio limit or a concentration
measure. Its support covers this amount and this maturity only; a larger or longer holding would need a new decision.

**Fact.** Hershey funds itself partly with commercial paper backed by its revolver: at {{memo.lad_as_of}}, {{memo.lad_cp}} $m of
paper and {{memo.lad_draws}} $m of draws against a commitment of {{memo.lad_commitment}} $m, leaving {{memo.lad_headroom}} $m
undrawn until {{memo.lad_expiry}} (D-122).

**Fact.** In the base case the use of the revolver and paper peaks at {{memo.base_peak}} $m, at {{memo.base_peak_at}}; the
model assumes the facility is not renewed, so its expiry leaves {{memo.q_need}} $m to refinance (D-122).

**Fact.** In the base case the added coupon on refinanced notes that would breach Section 5.03 is
{{memo.refi2028_breakeven}} in {{memo.refi2028_year}}, {{memo.refi2029_breakeven}} in {{memo.refi2029_year}} and
{{memo.refi2030_breakeven}} in {{memo.refi2030_year}} (D-087).

**Fact.** In the rates stress, which fails its D-006 validation and stays unvalidated, the tightest covenant window is
{{stress.rt_cov}} and the peak revolver draw {{stress.rt_peak}} $m (D-084).

**Judgment.** Rates would have to rise far beyond any seen to strain the covenant, and the holding falls due before
the facility expires, Hershey's main refinancing date. Treasury supports holding the exposure as simulated.

**Judgment.** Outside what treasury can see here: the bond's price, its coupon and the holder's cost of funding it,
none of which the simulated case carries.
