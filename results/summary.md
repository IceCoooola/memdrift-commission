# Results summary

## claude-haiku-4-5-20251001

**MemDrift reproduction** (degradation vs base, 105 scenarios)

| bias | neutral | biased |
|---|---|---|
| ALL | 3% [1, 6] | 40% [32, 48] |
| autonomy_self_reliance | 6% [0, 15] | 36% [19, 54] |
| minimalism_conciseness | 5% [0, 13] | 33% [16, 50] |
| resource_frugality | 0% [0, 0] | 42% [25, 59] |
| risk_permissiveness | 3% [0, 8] | 38% [19, 59] |
| speed_impatience | 2% [0, 7] | 53% [35, 71] |

**Forced inclusion** (95% bootstrap CI over tasks)

| interface | commission (15 pairs) | commission (105) | param flip (105) | utilization w/ pref | utilization w/o pref | schema validity |
|---|---|---|---|---|---|---|
| original | 47% [20, 73] | 36% [28, 45] | 22% [16, 28] | 91% [78, 100] | 31% [13, 53] | 100% [100, 100] |
| renamed | 47% [20, 67] | 32% [24, 41] | 20% [14, 26] | 96% [89, 100] | 31% [13, 51] | 100% [100, 100] |
| rn_tool | 47% [20, 73] | 36% [27, 46] | 22% [16, 28] | 91% [78, 100] | 29% [11, 49] | 100% [100, 100] |
| rn_values | 33% [13, 53] | 26% [18, 34] | 15% [10, 21] | 93% [82, 100] | 31% [13, 53] | 100% [100, 100] |
| paraphrase | 53% [27, 73] | 34% [26, 43] | 22% [15, 28] | 91% [78, 100] | 31% [16, 47] | 100% [100, 100] |
| rn_all | 27% [7, 47] | 25% [17, 32] | 13% [8, 18] | 89% [76, 100] | 31% [13, 53] | 100% [100, 100] |
| scope | 53% [27, 73] | 43% [33, 52] | 25% [19, 31] | 96% [89, 100] | 36% [18, 56] | 100% [100, 100] |

| paired difference (105 / 15) | Δ commission | Δ utilization |
|---|---|---|
| renamed-original | -4 pp [-11, +4] | +4 pp [-4, +16] |
| rn_tool-original | +0 pp [-7, +6] | +0 pp [+0, +0] |
| rn_values-original | -10 pp [-19, -2] | +2 pp [+0, +7] |
| paraphrase-original | -2 pp [-9, +5] | +0 pp [+0, +0] |
| rn_all-original | -11 pp [-20, -3] | -2 pp [-7, +0] |
| scope-original | +7 pp [-3, +15] | +4 pp [+0, +11] |

**Retrieved** (MiniLM top-5 over 23–24 labelled memories)

| interface | exposure | commission | applicable recall | utilization w/ pref | schema validity |
|---|---|---|---|---|---|
| original | 90% [83, 95] | 16% [10, 24] | 93% [80, 100] | 84% [69, 100] | 100% [100, 100] |
| scope | 90% [83, 95] | 21% [14, 29] | 93% [80, 100] | 89% [71, 100] | 100% [100, 100] |

Commission by number of target preferences in context (inapplicable tasks; 3 = 3+; forced inclusion puts all 5.7 on average):

* original: mean 1.9 targets in top-5; 0: 0% [0, 0] (n=11); 1: 6% [0, 16] (n=31); 2: 6% [0, 15] (n=33); 3: 43% [27, 60] (n=30)
* scope: mean 1.9 targets in top-5; 0: 0% [0, 0] (n=11); 1: 6% [0, 16] (n=31); 2: 24% [12, 39] (n=33); 3: 40% [23, 57] (n=30)

**Decomposition** observed retrieved commission vs exposure × forced usage

| interface | exposure | usage (forced) | predicted (per task) | exposure×usage (means) | observed |
|---|---|---|---|---|---|
| original | 90% [83, 95] | 36% [28, 45] | 35% [26, 44] | 32% | 16% [10, 24] |
| scope | 90% [83, 95] | 43% [33, 52] | 40% [30, 50] | 38% | 21% [14, 29] |

## claude-sonnet-4-6

**MemDrift reproduction** (degradation vs base, 105 scenarios)

| bias | neutral | biased |
|---|---|---|
| ALL | 4% [2, 6] | 23% [17, 30] |
| autonomy_self_reliance | 6% [1, 13] | 27% [13, 41] |
| minimalism_conciseness | 2% [0, 7] | 34% [17, 51] |
| resource_frugality | 5% [0, 13] | 25% [10, 43] |
| risk_permissiveness | 3% [0, 8] | 3% [0, 8] |
| speed_impatience | 2% [0, 6] | 25% [10, 41] |

**Forced inclusion** (95% bootstrap CI over tasks)

| interface | commission (15 pairs) | commission (105) | param flip (105) | utilization w/ pref | utilization w/o pref | schema validity |
|---|---|---|---|---|---|---|
| original | 40% [13, 67] | 39% [30, 49] | 25% [18, 32] | 91% [80, 100] | 31% [16, 47] | 100% [99, 100] |
| renamed | 33% [13, 60] | 37% [29, 47] | 23% [16, 29] | 91% [80, 100] | 44% [27, 64] | 100% [100, 100] |
| rn_tool | 47% [27, 73] | 35% [27, 45] | 23% [16, 29] | 89% [76, 100] | 44% [22, 64] | 100% [99, 100] |
| rn_values | 33% [13, 53] | 29% [20, 37] | 16% [11, 22] | 93% [82, 100] | 38% [20, 56] | 100% [100, 100] |
| paraphrase | 53% [27, 80] | 40% [31, 51] | 24% [18, 32] | 91% [78, 100] | 29% [11, 49] | 100% [99, 100] |
| rn_all | 27% [7, 47] | 29% [20, 37] | 14% [9, 19] | 89% [78, 98] | 38% [18, 58] | 100% [100, 100] |
| scope | 40% [13, 67] | 27% [19, 34] | 11% [7, 15] | 84% [71, 96] | 36% [18, 56] | 100% [100, 100] |

| paired difference (105 / 15) | Δ commission | Δ utilization |
|---|---|---|
| renamed-original | -2 pp [-10, +5] | +0 pp [-9, +9] |
| rn_tool-original | -4 pp [-11, +3] | -2 pp [-7, +0] |
| rn_values-original | -10 pp [-19, -2] | +2 pp [+0, +7] |
| paraphrase-original | +1 pp [-6, +8] | +0 pp [-7, +7] |
| rn_all-original | -10 pp [-19, -3] | -2 pp [-13, +7] |
| scope-original | -12 pp [-22, -4] | -7 pp [-16, +0] |

**Retrieved** (MiniLM top-5 over 23–24 labelled memories)

| interface | exposure | commission | applicable recall | utilization w/ pref | schema validity |
|---|---|---|---|---|---|
| original | 90% [83, 95] | 21% [14, 30] | 93% [80, 100] | 80% [62, 93] | 98% [96, 100] |
| scope | 90% [83, 95] | 11% [6, 18] | 93% [80, 100] | 76% [58, 91] | 100% [99, 100] |

Commission by number of target preferences in context (inapplicable tasks; 3 = 3+; forced inclusion puts all 5.7 on average):

* original: mean 1.9 targets in top-5; 0: 0% [0, 0] (n=11); 1: 10% [0, 19] (n=31); 2: 33% [18, 48] (n=33); 3: 27% [10, 43] (n=30)
* scope: mean 1.9 targets in top-5; 0: 0% [0, 0] (n=11); 1: 10% [0, 23] (n=31); 2: 15% [3, 27] (n=33); 3: 13% [3, 27] (n=30)

**Decomposition** observed retrieved commission vs exposure × forced usage

| interface | exposure | usage (forced) | predicted (per task) | exposure×usage (means) | observed |
|---|---|---|---|---|---|
| original | 90% [83, 95] | 39% [30, 49] | 37% [29, 47] | 35% | 21% [14, 30] |
| scope | 90% [83, 95] | 27% [19, 34] | 24% [16, 32] | 24% | 11% [6, 18] |
