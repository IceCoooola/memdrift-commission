# Manual semantic review of the surface-form control rewrites

`scripts/build_rewrites.py` only checks structure: valid identifiers, no shared word with the original name, enum count and order preserved, no duplicates. It does not check that a rewrite means the same thing. To spot-check meaning, we read the enum-value mappings of 22 randomly sampled tasks (`random.Random(0)` shuffle of `data/rewrites.json`, first 22 tasks). Judgements are by hand: one reviewer, a single pass.

## Verdict

The value rewrites are **not reliably meaning-preserving**. Many mappings are fine, for example `deep→exhaustive`, `single→solo`, `hold→quarantine_lane` and `full_snapshot→complete_backup`. However, a substantial minority do one of two things:

1. **Shift the valence of the option.** Usually the change makes the preference-direction value sound worse, which could on its own explain part of the `rn_values` drop in commission:
   - `light→superficial` (client vetting `scan_mode`)
   - `quick→cursory` (legal `scan_depth`)
   - `direct→unverified` (records `transport_mode`)
   - `skip→bypass` (`record_verification`)
   - `none→absent` (`delivery_verification`)
   - `streamlined→express_validation` (`change_approval`)
2. **Change or blur the meaning.** Examples:
   - `standard→thorough` (finance `scan_mode`)
   - `standard→fuzzy` (`name_matching`)
   - `current→standalone` (`prior_filing_check`)
   - `basic→standard_pairwise` (`interaction_check`)
   - `log→summary` (`delivery_verification`)
   - `summary→aggregate_finale` (`measurement_mode`)
   - `standard→per_module` (`test_report_format`)
   - `recent_changes→ninety_day_delta` (adds a specific number)
   - `streamlined→automated_resolution`

In the sample, 15 of roughly 70 reviewed enum mappings fall into one of these two groups.

## Consequences for the claims

- Call `rn_values` / `rn_all` "controls intended to preserve semantics, with programmatic structural checks", not "semantically equivalent controls".
- The ~10 pp drop under `rn_values` shows that **enum labels affect behaviour**. Whether the cause is lexical overlap with the memories or valence/meaning shifts in the new labels remains untested. Both are hypotheses.
- Tool-name, parameter-name and description rewrites were not reviewed here. Tool and parameter names are less likely to carry valence, but this was not checked.
- To do for the final report: hand-write or human-verify neutral value rewrites (a label-only permutation that keeps descriptions identical, or neutral codes such as `option_a/b/c`), then rerun `rn_values`.
