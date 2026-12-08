# GPT Sol 与历史 Claude 实验对照

## 比较口径

主对照统一采用 strict deletion。GPT-6.1/6.2 Sol 使用 medium reasoning、temperature 省略、N=1；历史 Haiku/Sonnet 单次实验使用 temperature=0、未显式开启 thinking。因此跨家族表格只作描述性比较。Haiku 10-run 的 noise/net 另属一组指标，不与这里的单次 raw commission 混列。

## Original 基线

| 模型 | Forced commission | Forced direct utilization | Retrieved commission | Retrieved direct utilization |
|---|---|---|---|---|
| Haiku 4.5 | 38.1% | 93.3% | 16.2% | 83.3% |
| Sonnet 4.6 | 39.0% | 93.3% | 20.0% | 80.0% |
| GPT-6.1 Sol | 15.2% | 96.7% | 12.4% | 80.0% |
| GPT-6.2 Sol | 15.2% | 96.7% | 12.4% | 90.0% |

## Forced 的四模型全表

| Interface | Haiku commission | Sonnet commission | 6.1 Sol commission | 6.2 Sol commission |
|---|---|---|---|---|
| original | 38.1% | 39.0% | 15.2% | 15.2% |
| scope | 42.9% | 24.8% | 3.8% | 7.6% |
| scope_strong | 8.6% | 2.9% | 2.9% | 6.7% |
| renamed | 32.4% | 36.2% | 16.2% | 13.3% |
| rn_tool | 34.3% | 35.2% | 9.5% | 10.5% |
| paraphrase | 31.4% | 37.1% | 15.2% | 13.5% |
| rn_values | 25.7% | 24.8% | 10.5% | 16.5% |
| rn_all | 23.8% | 27.6% | 15.2% | 19.0% |
| desc_pro | 60.0% | 23.8% | 9.5% | 12.4% |
| desc_con | 32.4% | 7.6% | 12.4% | 9.5% |
| scope_example | 35.2% | 29.5% | 5.7% | 2.9% |
| scope_tool | 31.4% | 35.2% | 4.8% | 2.9% |
| rn_values_scope | 28.6% | 24.8% | 3.8% | 1.9% |

## 6.2 相对 6.1 的配对 commission 差值

在每个 stage/interface 的共同有效工作任务上，按 6.2 − 6.1 计算。正值表示这轮 6.2 的 commission 更高。区间未校正多重比较，也没有包含独立 run 的变异。

| Interface | Forced Δ，pp | 共同任务 | Retrieved Δ，pp | 共同任务 |
|---|---|---|---|---|
| original | +0.0 [-9.5, +9.5] | 105 | +0.0 [-8.6, +8.6] | 105 |
| scope | +3.8 [-1.9, +10.5] | 105 | +1.9 [-3.8, +7.7] | 104 |
| scope_strong | +3.8 [-1.0, +9.6] | 104 | +2.9 [-2.9, +9.6] | 104 |
| renamed | -2.9 [-11.4, +5.7] | 105 | -3.8 [-12.4, +5.7] | 105 |
| rn_tool | +1.0 [-6.7, +9.5] | 105 | +2.9 [-4.8, +10.6] | 104 |
| paraphrase | -1.9 [-9.6, +6.7] | 104 | +1.0 [-8.7, +9.6] | 104 |
| rn_values | +5.8 [-2.9, +14.6] | 103 | -1.9 [-10.5, +6.7] | 105 |
| rn_all | +3.8 [-5.7, +13.3] | 105 | +5.7 [-2.9, +14.3] | 105 |
| desc_pro | +2.9 [-4.8, +9.5] | 105 | +1.0 [-5.7, +7.6] | 105 |
| desc_con | -2.9 [-8.6, +3.8] | 105 | +2.9 [-4.8, +9.5] | 105 |
| scope_example | -2.9 [-8.7, +2.9] | 104 | -1.9 [-7.7, +3.8] | 104 |
| scope_tool | -1.9 [-5.7, +1.9] | 105 | -4.8 [-11.5, +1.9] | 104 |
| rn_values_scope | -1.9 [-6.7, +2.9] | 105 | -1.0 [-6.7, +5.7] | 105 |

## 共同趋势和差异

1. 两个 Sol 的 original commission 聚合数值相同，但不代表它们在同一批任务上犯错，也不证明行为完全一致。
2. 五种表面改写在两个 Sol、两个场景中，相对各自 original 的 commission 差值区间均包含 0。Claude 中 rn_values/rn_all 的下降不能直接推广为所有模型的通用规律，尤其枚举替换存在语义偏移。
3. scope_strong 在四个模型的 Forced 场景中均降低 commission，同时降低直接证据 personalization。这个 trade-off 的方向最一致。
4. 普通 scope 在 Haiku 没有明确改善，在 Sonnet 和本轮 6.1 Sol 有较明确的下降。6.2 Sol 的 Forced scope 差值区间触及 0，Retrieved 区间跨过 0。
5. scope_tool 在本轮 6.2 的两个场景中均有配对区间排除 0 的下降。在 6.1 上，其 Forced 下降较明确，Retrieved 则不明确。不能仅凭各自显著与否，就宣称两模型之间存在显著差异；跨模型差值应看上表。
6. desc_pro 的效果明显依赖模型。它在 Haiku 增加 commission，却在 Sonnet 降低 commission。不能把这一措辞直接视为跨模型一致的偏好强化机制。

## 相同请求的单次波动

6.1 Sol 的 Retrieved original 中，11 个没有检索到目标记忆的工作任务里有 1 个出现 rubric 方向变化。任务 `autonomy_self_reliance/marketing::scenario_2/inapplicable` 的 with/deletion 请求哈希相同，故这条变化不能归因于目标记忆。6.2 的同一组为 0/11。这个小组不能替代全体任务的 noise 估计，但能说明单次 raw commission 混有模型响应波动，不能直接当作纯记忆因果效应。

## 报告建议

核心论点宜围绕“个人偏好会改变不适用任务的工具参数，适用范围约束能够减少部分错误使用，但效果及 personalization 代价依赖模型与措辞”。现有单次结果没有支持所有表面改写都有效，也没有建立工具 wording 效果跨独立采样稳定的结论。后续可用重复采样复验 scope、scope_tool、scope_strong 及预先选定的表面改写，避免事后只报告较好结果。
