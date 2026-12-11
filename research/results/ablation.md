# Ablation Results: Projection Model Variants

Protocol: tune on 2023, validate on 2024, test on 2025 (run once). 500 simulated rosters per season (seed 42), identical across variants. Lineup points are the actual PPR points of the lineup each variant would have started, per roster-week. Confidence intervals and p-values come from a bootstrap that resamples **weeks** (18 per season), because rosters share players and weeks.

## Bottom line

- **Decision: keep production v2.** v1-ridgeSwap fails: does not beat v2 on test-season lineup points at p<0.05
- Best ridge lambda on 2023: **16** (production uses 4); finalists chosen on 2023 only: v1-ridgeSwap, v2+opp+eff, v1-noMatchup.
- Spread between the best and worst variant in each season: 2023: 3.01 pts/roster-week, 2024: 0.65 pts/roster-week, 2025: 1.14 pts/roster-week. Every variant captures 83-86% of the hindsight-optimal lineup.

- **Robustness check disagrees with the decision rule.** With rosters weighted by prior-season totals (known pregame), these finalists beat v2 with p<0.05 in all three seasons (pts/roster-week in 2023, 2024, 2025): v1-ridgeSwap (+3.54, +1.92, +2.75); v2+opp+eff (+2.80, +1.32, +2.21); v1-noMatchup (+3.56, +2.23, +2.99). The pre-registered rule uses same-season pools, where no variant separates from v2. See the robustness section.

## Lineup points by season

| Variant | 2023 pts | 2023 %opt | 2024 pts | 2024 %opt | 2025 pts | 2025 %opt | pooled 2023+2024 pts |
|---|---|---|---|---|---|---|---|
| v1-ridgeSwap (finalist) | 139.13 | 84.79 | 139.70 | 84.70 | 142.17 | 86.05 | 139.41 |
| v1 | 139.02 | 84.72 | 139.52 | 84.60 | 142.07 | 85.99 | 139.27 |
| v1-noMatchup (finalist) | 138.89 | 84.64 | 139.50 | 84.58 | 142.08 | 86.00 | 139.19 |
| v2+opp+eff (finalist) | 138.97 | 84.70 | 139.28 | 84.45 | 141.81 | 85.83 | 139.13 |
| v2-VegasOnly | 137.80 | 83.98 | 139.69 | 84.70 | - | - | 138.75 |
| v2-lambda8 | 137.81 | 83.99 | 139.66 | 84.68 | - | - | 138.74 |
| v2-lambda16 | 137.83 | 84.00 | 139.50 | 84.58 | - | - | 138.67 |
| v2 | 137.69 | 83.91 | 139.48 | 84.57 | 141.03 | 85.36 | 138.58 |
| v2-lambda2 | 137.65 | 83.89 | 139.46 | 84.56 | - | - | 138.55 |
| v2-lambda1 | 137.61 | 83.87 | 139.48 | 84.57 | - | - | 138.55 |
| v2-noVegas | 136.68 | 83.30 | 139.93 | 84.84 | - | - | 138.31 |
| naive | 136.12 | 82.95 | 139.81 | 84.77 | 141.26 | 85.50 | 137.96 |

Hindsight-optimal pts/roster-week: 2023: 164.08, 2024: 164.93, 2025: 165.22.

## Which change hurt v2?

Each row is one controlled comparison (a minus b, pts per roster-week, 95% bootstrap CI over weeks). A positive number means a is better. The 2025 column is only available when both variants were finalists or references.

| Question | a | b | 2023 | 2024 | pooled 2023+2024 | 2025 |
|---|---|---|---|---|---|---|
| v1 vs the naive baseline | v1 | naive | +2.90 [+1.42, +4.54] p=<0.001 | -0.28 [-2.44, +1.90] p=0.800 | +1.31 [-0.19, +2.74] p=0.079 | +0.82 [-0.47, +2.10] p=0.203 |
| production v2 vs the naive baseline | v2 | naive | +1.57 [+0.10, +3.31] p=0.032 | -0.33 [-1.95, +1.32] p=0.686 | +0.62 [-0.54, +1.87] p=0.294 | -0.23 [-1.60, +0.90] p=0.785 |
| production v2 vs v1 (the original 2025 finding) | v2 | v1 | -1.33 [-2.24, -0.41] p=0.005 | -0.04 [-1.25, +1.19] p=0.949 | -0.69 [-1.47, +0.13] p=0.096 | -1.04 [-2.63, +0.35] p=0.151 |
| removing delta_matchup from v1 | v1-noMatchup | v1 | -0.13 [-0.40, +0.11] p=0.297 | -0.03 [-0.27, +0.23] p=0.814 | -0.08 [-0.26, +0.10] p=0.370 | +0.01 [-0.23, +0.25] p=0.936 |
| adding ridge factors to v1 once delta_matchup is gone | v1-ridgeSwap | v1-noMatchup | +0.24 [-0.00, +0.51] p=0.053 | +0.21 [-0.32, +0.73] p=0.452 | +0.22 [-0.07, +0.52] p=0.141 | +0.09 [-0.15, +0.33] p=0.496 |
| swapping delta_matchup for ridge factors in v1 | v1-ridgeSwap | v1 | +0.11 [-0.08, +0.31] p=0.265 | +0.18 [-0.20, +0.56] p=0.371 | +0.14 [-0.07, +0.36] p=0.187 | +0.10 [-0.14, +0.35] p=0.467 |
| removing the Vegas multiplier from v2 | v2-noVegas | v2 | -1.00 [-2.34, +0.22] p=0.121 | +0.45 [-0.78, +1.58] p=0.460 | -0.28 [-1.23, +0.63] p=0.546 | n/a |
| removing the ridge factors from v2 (Vegas only) | v2-VegasOnly | v2 | +0.12 [-0.31, +0.58] p=0.630 | +0.21 [-0.47, +0.94] p=0.554 | +0.17 [-0.24, +0.59] p=0.430 | n/a |
| adding v1's opportunity + efficiency scalar to v2 | v2+opp+eff | v2 | +1.29 [+0.34, +2.27] p=0.006 | -0.20 [-1.42, +0.98] p=0.740 | +0.54 [-0.28, +1.35] p=0.187 | +0.78 [-0.56, +2.11] p=0.252 |

Reading, from the pooled column:

- v1 vs the naive baseline: no detectable difference on 2023+2024 (+1.31 pts/roster-week). Significant in a single season: 2023: **v1 beats naive**.
- production v2 vs the naive baseline: no detectable difference on 2023+2024 (+0.62 pts/roster-week). Significant in a single season: 2023: **v2 beats naive**.
- production v2 vs v1 (the original 2025 finding): no detectable difference on 2023+2024 (-0.69 pts/roster-week). Significant in a single season: 2023: **v2 loses to v1**.
- removing delta_matchup from v1: no detectable difference on 2023+2024 (-0.08 pts/roster-week).
- adding ridge factors to v1 once delta_matchup is gone: no detectable difference on 2023+2024 (+0.22 pts/roster-week).
- swapping delta_matchup for ridge factors in v1: no detectable difference on 2023+2024 (+0.14 pts/roster-week).
- removing the Vegas multiplier from v2: no detectable difference on 2023+2024 (-0.28 pts/roster-week).
- removing the ridge factors from v2 (Vegas only): no detectable difference on 2023+2024 (+0.17 pts/roster-week).
- adding v1's opportunity + efficiency scalar to v2: no detectable difference on 2023+2024 (+0.54 pts/roster-week). Significant in a single season: 2023: **v2+opp+eff beats v2**.

## Ridge lambda sweep (v2, tuning season only)

| lambda | 2023 pts | %opt | MAE | rank corr |
|---|---|---|---|---|
| 1 | 137.61 | 83.87 | 6.36 | 0.281 |
| 2 | 137.65 | 83.89 | 6.35 | 0.282 |
| 4 | 137.69 | 83.91 | 6.34 | 0.282 |
| 8 | 137.81 | 83.99 | 6.32 | 0.284 |
| 16 | 137.83 | 84.00 | 6.31 | 0.287 |

The whole lambda range moves lineup points by only 0.21 pts/roster-week, and the best value (16) sits at the edge of the grid.

## Per-player accuracy, 2023 (top-K players per position-week by naive baseline)

| Variant | MAE | bias | rank corr | MAE QB | MAE RB | MAE WR | MAE TE |
|---|---|---|---|---|---|---|---|
| v2-noVegas | 6.23 | +0.38 | 0.285 | 6.33 | 5.98 | 6.68 | 5.51 |
| v1-noMatchup | 6.23 | +0.15 | 0.295 | 6.29 | 5.89 | 6.83 | 5.34 |
| v1 | 6.23 | +0.16 | 0.299 | 6.27 | 5.90 | 6.83 | 5.37 |
| v1-ridgeSwap | 6.24 | +0.18 | 0.299 | 6.36 | 5.90 | 6.81 | 5.39 |
| naive | 6.26 | +0.35 | 0.277 | 6.33 | 5.99 | 6.76 | 5.47 |
| v2-VegasOnly | 6.30 | +0.29 | 0.290 | 6.36 | 6.04 | 6.83 | 5.43 |
| v2-lambda16 | 6.31 | +0.33 | 0.287 | 6.40 | 6.06 | 6.81 | 5.47 |
| v2+opp+eff | 6.32 | +0.15 | 0.291 | 6.44 | 5.96 | 6.88 | 5.49 |
| v2-lambda8 | 6.32 | +0.35 | 0.284 | 6.42 | 6.08 | 6.82 | 5.50 |
| v2 | 6.34 | +0.37 | 0.282 | 6.45 | 6.09 | 6.82 | 5.52 |
| v2-lambda2 | 6.35 | +0.40 | 0.282 | 6.46 | 6.10 | 6.82 | 5.54 |
| v2-lambda1 | 6.36 | +0.41 | 0.281 | 6.48 | 6.11 | 6.83 | 5.55 |

## Per-player accuracy, 2024 (top-K players per position-week by naive baseline)

| Variant | MAE | bias | rank corr | MAE QB | MAE RB | MAE WR | MAE TE |
|---|---|---|---|---|---|---|---|
| naive | 6.29 | +0.26 | 0.296 | 6.74 | 6.19 | 6.57 | 5.34 |
| v2-noVegas | 6.32 | +0.27 | 0.296 | 6.86 | 6.18 | 6.63 | 5.29 |
| v2-VegasOnly | 6.43 | +0.61 | 0.296 | 6.88 | 6.17 | 6.84 | 5.50 |
| v2-lambda16 | 6.46 | +0.62 | 0.289 | 6.93 | 6.19 | 6.88 | 5.47 |
| v2-lambda8 | 6.47 | +0.64 | 0.290 | 6.96 | 6.20 | 6.90 | 5.47 |
| v1-noMatchup | 6.48 | +0.38 | 0.275 | 7.04 | 6.25 | 6.83 | 5.46 |
| v1 | 6.48 | +0.38 | 0.272 | 7.06 | 6.25 | 6.85 | 5.44 |
| v2 | 6.49 | +0.65 | 0.290 | 6.99 | 6.21 | 6.93 | 5.47 |
| v1-ridgeSwap | 6.50 | +0.39 | 0.268 | 7.08 | 6.25 | 6.89 | 5.45 |
| v2-lambda2 | 6.51 | +0.67 | 0.289 | 7.02 | 6.22 | 6.95 | 5.47 |
| v2-lambda1 | 6.52 | +0.68 | 0.287 | 7.04 | 6.23 | 6.96 | 5.47 |
| v2+opp+eff | 6.63 | +0.48 | 0.266 | 7.23 | 6.34 | 7.04 | 5.57 |

## Per-player accuracy, 2025 (top-K players per position-week by naive baseline)

| Variant | MAE | bias | rank corr | MAE QB | MAE RB | MAE WR | MAE TE |
|---|---|---|---|---|---|---|---|
| naive | 6.20 | +0.66 | 0.301 | 6.75 | 6.21 | 6.27 | 5.43 |
| v1-noMatchup | 6.31 | +0.66 | 0.292 | 6.90 | 6.37 | 6.32 | 5.58 |
| v1 | 6.32 | +0.67 | 0.293 | 6.91 | 6.38 | 6.33 | 5.58 |
| v1-ridgeSwap | 6.34 | +0.68 | 0.292 | 6.96 | 6.41 | 6.34 | 5.56 |
| v2 | 6.40 | +0.91 | 0.285 | 7.10 | 6.38 | 6.48 | 5.52 |
| v2+opp+eff | 6.49 | +0.75 | 0.276 | 7.20 | 6.56 | 6.49 | 5.67 |

## Decision rule

Fixed before results. The winner is the finalist (or production v2) with the highest pooled 2023+2024 lineup points. It replaces v2 only if, in 2025, it beats v2 on lineup points with bootstrap p<0.05, does not lose to v2 in the validation season, and is no worse on MAE and rank correlation.

| Candidate | pooled pts |
|---|---|
| v1-ridgeSwap | 139.41 |
| v1-noMatchup | 139.19 |
| v2+opp+eff | 139.13 |
| v2 | 138.58 |

Winner: **v1-ridgeSwap** (incumbent: v2).

| Criterion | Result |
|---|---|
| beats v2 on 2025 lineup points (p<0.05) | False (+1.14 pts, CI [-0.36, +2.91], p=0.151) |
| not worse than v2 on 2024 | True (+0.22 pts) |
| MAE not worse than v2 | True |
| rank correlation not worse than v2 | True |

Outcome: **v1-ridgeSwap fails: does not beat v2 on test-season lineup points at p<0.05**

## Robustness: rosters sampled by prior-season totals

Same-season pools favor players who finished well (hindsight). This repeats every season with pools weighted by the PREVIOUS season's totals, which a manager could have known pregame. Cells are lineup points minus v2 (95% bootstrap CI over weeks). The pre-registered decision rule uses the same-season pools above; this section is a check on it, not a replacement.

| Variant | 2023 | 2024 | pooled 2023+2024 | 2025 | mean pts (2025, prior-season pools) |
|---|---|---|---|---|---|
| v1-noMatchup | +3.56 [+2.24, +5.00] p=<0.001 | +2.23 [+1.19, +3.27] p=<0.001 | +2.89 [+2.02, +3.80] p=<0.001 | +2.99 [+1.59, +4.54] p=<0.001 | 118.08 |
| v1 | +3.51 [+2.17, +4.91] p=<0.001 | +2.14 [+1.07, +3.16] p=<0.001 | +2.82 [+1.92, +3.72] p=<0.001 | +2.83 [+1.55, +4.24] p=<0.001 | 117.92 |
| v1-ridgeSwap | +3.54 [+2.37, +4.78] p=<0.001 | +1.92 [+0.87, +2.90] p=<0.001 | +2.73 [+1.89, +3.56] p=<0.001 | +2.75 [+1.50, +4.15] p=<0.001 | 117.84 |
| v2+opp+eff | +2.80 [+1.59, +4.04] p=<0.001 | +1.32 [+0.19, +2.40] p=0.023 | +2.06 [+1.19, +2.91] p=<0.001 | +2.21 [+1.11, +3.35] p=<0.001 | 117.30 |
| v2-noVegas | +0.91 [-0.26, +2.19] p=0.132 | +0.68 [-0.08, +1.43] p=0.086 | +0.80 [+0.09, +1.52] p=0.026 | n/a | nan |
| naive | +0.79 [-0.65, +2.19] p=0.274 | +0.77 [-0.37, +1.82] p=0.189 | +0.78 [-0.15, +1.66] p=0.098 | +1.27 [-0.13, +2.77] p=0.078 | 116.36 |
| v2-VegasOnly | +0.19 [-0.41, +0.84] p=0.573 | +0.22 [-0.28, +0.82] p=0.464 | +0.21 [-0.20, +0.64] p=0.339 | n/a | nan |
| v2-lambda16 | +0.28 [+0.00, +0.59] p=0.048 | -0.04 [-0.26, +0.22] p=0.743 | +0.12 [-0.07, +0.33] p=0.227 | n/a | nan |
| v2-lambda8 | +0.16 [-0.01, +0.34] p=0.063 | -0.03 [-0.19, +0.15] p=0.713 | +0.06 [-0.06, +0.19] p=0.317 | n/a | nan |
| v2-lambda2 | -0.01 [-0.15, +0.20] p=0.785 | -0.11 [-0.23, -0.01] p=0.025 | -0.06 [-0.16, +0.06] p=0.280 | n/a | nan |
| v2-lambda1 | +0.00 [-0.17, +0.24] p=0.951 | -0.20 [-0.36, -0.05] p=0.006 | -0.10 [-0.22, +0.05] p=0.162 | n/a | nan |

v2 mean lineup points with prior-season pools: 2023: 114.57, 2024: 112.45, 2025: 115.09.

## Caveats

- Vegas lines come from nflverse schedules, not the live Odds API used in production.
- No pregame injury feed: an inactive player scores 0 for every variant. K and DEF use one shared trailing average.
- Variants were scored on 18 weeks per season. Lineup-point gaps of a few tenths of a point are within week-to-week noise; treat the CIs, not the point estimates, as the evidence.
- Hybrids use the lambda chosen on the tuning season; v2-noVegas and v2-VegasOnly keep production lambda=4.
- `v2+opp+eff` layers v1's opportunity and efficiency scalar (clamped) on top of v2 as its own multiplier. `v1-ridgeSwap` instead puts opportunity, environment and efficiency in one scalar, then ridge. The two plan entries described the same formula; they were made distinct on purpose.
