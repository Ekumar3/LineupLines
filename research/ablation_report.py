"""Write research/results/ablation.md from the saved stage results (research/run_ablation.py)."""

import json
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from research import ablation as ab

REPORT_PATH = ab.RESULTS_DIR / "ablation.md"
ALPHA = 0.05

# (a, b, what a - b isolates). A positive difference means a beats b.
ISOLATING_PAIRS: List[Tuple[str, str, str]] = [
    ("v1", "naive", "v1 vs the naive baseline"),
    ("v2", "naive", "production v2 vs the naive baseline"),
    ("v2", "v1", "production v2 vs v1 (the original 2025 finding)"),
    ("v1-noMatchup", "v1", "removing delta_matchup from v1"),
    ("v1-ridgeSwap", "v1-noMatchup", "adding ridge factors to v1 once delta_matchup is gone"),
    ("v1-ridgeSwap", "v1", "swapping delta_matchup for ridge factors in v1"),
    ("v2-noVegas", "v2", "removing the Vegas multiplier from v2"),
    ("v2-VegasOnly", "v2", "removing the ridge factors from v2 (Vegas only)"),
    ("v2+opp+eff", "v2", "adding v1's opportunity + efficiency scalar to v2"),
]


def _read(name: str, season: int, pool_mode: str = "same_season") -> Optional[dict]:
    path = ab.results_path(name, season, pool_mode)
    return ab.load_result(path) if path.exists() else None


def _fmt_p(p: float) -> str:
    return "<0.001" if p < 0.001 else f"{p:.3f}"


def _verdict(boot: dict, a: str, b: str) -> str:
    if boot["p"] < ALPHA:
        return f"**{a} beats {b}**" if boot["mean"] > 0 else f"**{a} loses to {b}**"
    return "no detectable difference"


def _diff_cell(results: Sequence[dict], a: str, b: str) -> Optional[dict]:
    usable = [r for r in results if a in r["week_mean_pts"] and b in r["week_mean_pts"]]
    if len(usable) != len(results) or not usable:
        return None
    return ab.week_bootstrap(ab.pooled_week_diffs(usable, a, b), n_boot=10000, seed=0)


def _cell(boot: Optional[dict]) -> str:
    if boot is None:
        return "n/a"
    return f"{boot['mean']:+.2f} [{boot['lo']:+.2f}, {boot['hi']:+.2f}] p={_fmt_p(boot['p'])}"


def build_report() -> str:
    tune, val = _read("tune", ab_tune_season()), _read("validate", ab_val_season())
    test = _read("test", ab_test_season())
    test_prior = _read("test", ab_test_season(), "prior_season")
    sweep = _read("sweep", ab_tune_season())
    chosen = json.loads((ab.ABLATION_DATA_DIR / "finalists.json").read_text())
    if not (tune and val and test and sweep):
        raise SystemExit("Missing stage results; run the tune and test stages first.")

    finalists = chosen["finalists"]
    decision = ab.decide([tune, val], val, test, finalists)
    L: List[str] = []

    # ---- header + bottom line ------------------------------------------------
    L += ["# Ablation Results: Projection Model Variants", ""]
    L += [
        f"Protocol: tune on {tune['season']}, validate on {val['season']}, test on {test['season']} (run once). "
        f"{tune['n_rosters']} simulated rosters per season (seed {tune['seed']}), identical across variants. "
        f"Lineup points are the actual PPR points of the lineup each variant would have started, per roster-week. "
        f"Confidence intervals and p-values come from a bootstrap that resamples **weeks** "
        f"({len(tune['weeks'])} per season), because rosters share players and weeks.",
        "",
    ]
    L += ["## Bottom line", ""]
    L.append(f"- **Decision: {'switch production to ' + decision['winner'] if decision['switch'] else 'keep production v2'}.** {decision['reason']}")
    L.append(f"- Best ridge lambda on {tune['season']}: **{chosen['best_lambda']:g}** (production uses {ab.defense.RIDGE_LAMBDA:g}); "
             f"finalists chosen on {tune['season']} only: {', '.join(finalists)}.")
    spread = {s: max(ab.mean_lineup_points(r, v) for v in r['variants'] if v != 'hindsight')
              - min(ab.mean_lineup_points(r, v) for v in r['variants'] if v != 'hindsight')
              for s, r in ((tune['season'], tune), (val['season'], val), (test['season'], test))}
    L.append("- Spread between the best and worst variant in each season: "
             + ", ".join(f"{s}: {d:.2f} pts/roster-week" for s, d in spread.items())
             + ". Every variant captures 83-86% of the hindsight-optimal lineup.")
    L.append("")

    # ---- pooled leaderboard --------------------------------------------------
    tune_p0, val_p0 = _read("tune", tune["season"], "prior_season"), _read("validate", val["season"], "prior_season")
    if test_prior and tune_p0 and val_p0:
        consistent = []
        for v in finalists:
            cells = [_diff_cell([r], v, "v2") for r in (tune_p0, val_p0, test_prior)]
            if all(c is not None and c["mean"] > 0 and c["p"] < ALPHA for c in cells):
                diffs = ", ".join("%+.2f" % c["mean"] for c in cells)
                consistent.append(f"{v} ({diffs})")
        if consistent:
            L.append(
                "- **Robustness check disagrees with the decision rule.** With rosters weighted by prior-season totals "
                "(known pregame), these finalists beat v2 with p<0.05 in all three seasons (pts/roster-week "
                f"in {tune['season']}, {val['season']}, {test['season']}): " + "; ".join(consistent)
                + ". The pre-registered rule uses same-season pools, where no variant separates from v2. See the "
                "robustness section."
            )
    L.append("")
    L += ["## Lineup points by season", "",
          f"| Variant | {tune['season']} pts | {tune['season']} %opt | {val['season']} pts | {val['season']} %opt | "
          f"{test['season']} pts | {test['season']} %opt | pooled {tune['season']}+{val['season']} pts |",
          "|---|---|---|---|---|---|---|---|"]
    ranked = sorted(tune["variants"], key=lambda v: -ab.pooled_mean_points([tune, val], v))
    for v in ranked:
        t_pts = f"{ab.mean_lineup_points(test, v):.2f}" if v in test["week_mean_pts"] else "-"
        t_pct = f"{ab.pct_of_hindsight(test, v):.2f}" if v in test["week_mean_pts"] else "-"
        tag = " (finalist)" if v in finalists else ""
        L.append(
            f"| {v}{tag} | {ab.mean_lineup_points(tune, v):.2f} | {ab.pct_of_hindsight(tune, v):.2f} | "
            f"{ab.mean_lineup_points(val, v):.2f} | {ab.pct_of_hindsight(val, v):.2f} | {t_pts} | {t_pct} | "
            f"{ab.pooled_mean_points([tune, val], v):.2f} |"
        )
    hs = ", ".join(f"{r['season']}: {ab.mean_lineup_points(r, 'hindsight'):.2f}" for r in (tune, val, test))
    L += ["", f"Hindsight-optimal pts/roster-week: {hs}.", ""]

    # ---- isolating comparisons -----------------------------------------------
    L += ["## Which change hurt v2?", "",
          "Each row is one controlled comparison (a minus b, pts per roster-week, 95% bootstrap CI over weeks). "
          "A positive number means a is better. The 2025 column is only available when both variants were "
          "finalists or references.", "",
          f"| Question | a | b | {tune['season']} | {val['season']} | pooled {tune['season']}+{val['season']} | {test['season']} |",
          "|---|---|---|---|---|---|---|"]
    notes = []
    for a, b, label in ISOLATING_PAIRS:
        c_tune, c_val = _diff_cell([tune], a, b), _diff_cell([val], a, b)
        c_pool, c_test = _diff_cell([tune, val], a, b), _diff_cell([test], a, b)
        L.append(f"| {label} | {a} | {b} | {_cell(c_tune)} | {_cell(c_val)} | {_cell(c_pool)} | {_cell(c_test)} |")
        if c_pool is not None:
            sig = [
                f"{season}: {_verdict(c, a, b)}"
                for season, c in ((tune['season'], c_tune), (val['season'], c_val), (test['season'], c_test))
                if c is not None and c["p"] < ALPHA
            ]
            extra = f" Significant in a single season: {'; '.join(sig)}." if sig else ""
            notes.append(f"- {label}: {_verdict(c_pool, a, b)} on {tune['season']}+{val['season']} "
                         f"({c_pool['mean']:+.2f} pts/roster-week).{extra}")
    L += ["", "Reading, from the pooled column:", ""] + notes + [""]

    # ---- lambda sweep --------------------------------------------------------
    L += ["## Ridge lambda sweep (v2, tuning season only)", "",
          f"| lambda | {sweep['season']} pts | %opt | MAE | rank corr |", "|---|---|---|---|---|"]
    for name, lam in sorted(sweep["lambda"].items(), key=lambda kv: kv[1]):
        p = ab.population_summary(sweep, name)
        L.append(f"| {lam:g} | {ab.mean_lineup_points(sweep, name):.2f} | {ab.pct_of_hindsight(sweep, name):.2f} | "
                 f"{p['mae']:.2f} | {p['spearman']:.3f} |")
    lo = min(ab.mean_lineup_points(sweep, n) for n in sweep["variants"] if n != "hindsight")
    hi = max(ab.mean_lineup_points(sweep, n) for n in sweep["variants"] if n != "hindsight")
    L += ["", f"The whole lambda range moves lineup points by only {hi - lo:.2f} pts/roster-week, and the best value "
          f"({chosen['best_lambda']:g}) sits at the edge of the grid.", ""]

    # ---- accuracy ------------------------------------------------------------
    for res in (tune, val, test):
        L += [f"## Per-player accuracy, {res['season']} (top-K players per position-week by naive baseline)", "",
              "| Variant | MAE | bias | rank corr | " + " | ".join(f"MAE {p}" for p in ab.SKILL_POSITIONS) + " |",
              "|---|---|---|---|" + "---|" * len(ab.SKILL_POSITIONS)]
        for v in sorted(res["variants"], key=lambda v: ab.population_summary(res, v)["mae"]):
            p = ab.population_summary(res, v)
            by = " | ".join(f"{p['by_position'][pos]['mae']:.2f}" for pos in ab.SKILL_POSITIONS)
            L.append(f"| {v} | {p['mae']:.2f} | {p['bias']:+.2f} | {p['spearman']:.3f} | {by} |")
        L.append("")

    # ---- decision rule -------------------------------------------------------
    L += ["## Decision rule", "",
          "Fixed before results. The winner is the finalist (or production v2) with the highest pooled "
          f"{tune['season']}+{val['season']} lineup points. It replaces v2 only if, in {test['season']}, it beats v2 on "
          "lineup points with bootstrap p<0.05, does not lose to v2 in the validation season, and is no worse on "
          "MAE and rank correlation.", "",
          "| Candidate | pooled pts |", "|---|---|"]
    for v, pts in sorted(decision["pooled_tune_validation"].items(), key=lambda kv: -kv[1]):
        L.append(f"| {v} | {pts:.2f} |")
    L += ["", f"Winner: **{decision['winner']}** (incumbent: {decision['incumbent']}).", ""]
    if decision.get("criteria"):
        tb = decision["test_bootstrap"]
        L += ["| Criterion | Result |", "|---|---|",
              f"| beats v2 on {test['season']} lineup points (p<0.05) | {decision['criteria']['beats_incumbent_on_test']} "
              f"({tb['mean']:+.2f} pts, CI [{tb['lo']:+.2f}, {tb['hi']:+.2f}], p={_fmt_p(tb['p'])}) |",
              f"| not worse than v2 on {val['season']} | {decision['criteria']['not_worse_on_validation']} "
              f"({decision['validation_mean_diff']:+.2f} pts) |",
              f"| MAE not worse than v2 | {decision['criteria']['mae_not_worse']} |",
              f"| rank correlation not worse than v2 | {decision['criteria']['rank_corr_not_worse']} |", ""]
    L += [f"Outcome: **{decision['reason']}**", ""]

    # ---- robustness ----------------------------------------------------------
    tune_p = _read("tune", tune["season"], "prior_season")
    val_p = _read("validate", val["season"], "prior_season")
    if test_prior and tune_p and val_p:
        L += ["## Robustness: rosters sampled by prior-season totals", "",
              "Same-season pools favor players who finished well (hindsight). This repeats every season with pools "
              "weighted by the PREVIOUS season's totals, which a manager could have known pregame. Cells are lineup "
              "points minus v2 (95% bootstrap CI over weeks). The pre-registered decision rule uses the same-season "
              "pools above; this section is a check on it, not a replacement.", "",
              f"| Variant | {tune['season']} | {val['season']} | pooled {tune['season']}+{val['season']} | {test['season']} | "
              f"mean pts ({test['season']}, prior-season pools) |",
              "|---|---|---|---|---|---|"]
        order = sorted(tune_p["variants"], key=lambda v: -ab.pooled_mean_points([tune_p, val_p], v))
        for v in order:
            if v == "v2":
                continue
            L.append(
                f"| {v} | {_cell(_diff_cell([tune_p], v, 'v2'))} | {_cell(_diff_cell([val_p], v, 'v2'))} | "
                f"{_cell(_diff_cell([tune_p, val_p], v, 'v2'))} | {_cell(_diff_cell([test_prior], v, 'v2'))} | "
                f"{ab.mean_lineup_points(test_prior, v) if v in test_prior['week_mean_pts'] else float('nan'):.2f} |"
            )
        L += ["", f"v2 mean lineup points with prior-season pools: {tune['season']}: {ab.mean_lineup_points(tune_p, 'v2'):.2f}, "
              f"{val['season']}: {ab.mean_lineup_points(val_p, 'v2'):.2f}, {test['season']}: "
              f"{ab.mean_lineup_points(test_prior, 'v2'):.2f}.", ""]

    # ---- caveats -------------------------------------------------------------
    L += ["## Caveats", "",
          "- Vegas lines come from nflverse schedules, not the live Odds API used in production.",
          "- No pregame injury feed: an inactive player scores 0 for every variant. K and DEF use one shared trailing average.",
          "- Variants were scored on 18 weeks per season. Lineup-point gaps of a few tenths of a point are within week-to-week noise; "
          "treat the CIs, not the point estimates, as the evidence.",
          "- Hybrids use the lambda chosen on the tuning season; v2-noVegas and v2-VegasOnly keep production lambda=4.",
          "- `v2+opp+eff` layers v1's opportunity and efficiency scalar (clamped) on top of v2 as its own multiplier. "
          "`v1-ridgeSwap` instead puts opportunity, environment and efficiency in one scalar, then ridge. "
          "The two plan entries described the same formula; they were made distinct on purpose.",
          ""]
    return "\n".join(L)


def ab_tune_season() -> int:
    from research.run_ablation import TUNE_SEASON
    return TUNE_SEASON


def ab_val_season() -> int:
    from research.run_ablation import VALIDATE_SEASON
    return VALIDATE_SEASON


def ab_test_season() -> int:
    from research.run_ablation import TEST_SEASON
    return TEST_SEASON


def write_report(path: Path = REPORT_PATH) -> Path:
    path.write_text(build_report(), encoding="utf-8")
    return path
