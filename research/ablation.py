"""Ablation harness: compare projection-model variants on identical simulated rosters.

Why this exists: production runs v2 (ridge defense factors x Vegas), but the
2025 backtest had v2 losing to v1. v2 changed three things at once (swapped
delta_matchup for ridge factors, dropped delta_opportunity / delta_efficiency
and the clamp, added a Vegas multiplier), so that result can't say which change
hurt. This module scores a family of variants (see build_variants) built from
one flag-driven projector (research.model.project_player_week_variant) on the
same rosters and weeks, in any season.

What it measures, per variant and season:
  * lineup points: actual points of the lineup the variant would have started
    (research.assignment), as a share of the hindsight-optimal lineup;
  * per-player accuracy on a "fantasy-relevant" population (top-K players per
    position-week by the naive baseline): MAE, bias and within-position
    Spearman rank correlation of projection vs actual;
  * roster-weighted MAE, computed the same way as research/backtest.py so the
    reference variants reproduce backtest.md.

Statistics: roster-weeks share players and weeks, so the old per-roster-week
paired t-test overstates significance. Differences are summarized per WEEK
(mean across rosters) and a week-level bootstrap gives the CI and p-value.

Protocol (fixed before looking at results): tune on 2023, validate on 2024,
test on 2025 exactly once. See research/run_ablation.py. No variant ever reads
the target week or later (tests/test_research_variants.py).

Limitations carried over from research/backtest.py: no pregame injury feed (a
player who goes inactive scores 0 for every variant), K and DEF use the same
trailing average for every variant, and Vegas lines come from nflverse
schedules rather than the live Odds API.
"""

import json
import logging
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import polars as pl
from scipy import stats

from research import backtest as bt
from research import defense, model
from research.assignment import LineupPlayer, apply_exclusions, assign_lineup, starting_slots
from research.model import VariantSpec
from research.scoring import STAT_COMPONENTS, score_stat_line

logger = logging.getLogger(__name__)

PPR = bt.PPR
SKILL_POSITIONS = ("QB", "RB", "WR", "TE")
LAMBDA_SWEEP = (1.0, 2.0, 4.0, 8.0, 16.0)
REFERENCE_VARIANTS = ("naive", "v1", "v2")

# Population for per-player metrics: top-K players at each position by the
# naive (pregame-known) baseline that week, so the metric covers the players a
# manager actually has to choose between rather than the long tail of backups.
POPULATION_TOP_K = {"QB": 20, "RB": 40, "WR": 50, "TE": 20}

RESULTS_DIR = Path(__file__).resolve().parent / "results"
ABLATION_DATA_DIR = RESULTS_DIR / "ablation_data"
ABLATION_PREDICTIONS_DIR = Path(__file__).resolve().parent / "data" / "predictions_ablation"


# ---------------------------------------------------------------------------
# Variants
# ---------------------------------------------------------------------------

def _lambda_tag(lam: float) -> str:
    return f"{lam:g}"


def build_variants(
    best_lambda: float = defense.RIDGE_LAMBDA, include_sweep: bool = True
) -> List[VariantSpec]:
    """The ablation family.

    Reference variants (naive, v1, v2) always use production settings. The two
    hybrids use ``best_lambda`` (chosen on the tuning season). The lambda sweep
    adds one v2 variant per lambda other than the production value.
    """
    no_matchup = tuple((k, w) for k, w in model.WEIGHTS.items() if k != "delta_matchup")
    opp_eff = (
        ("delta_opportunity", model.WEIGHTS["delta_opportunity"]),
        ("delta_efficiency", model.WEIGHTS["delta_efficiency"]),
    )
    specs = [
        model.NAIVE_SPEC,
        model.V1_SPEC,
        model.V2_SPEC,
        replace(model.V2_SPEC, name="v2-noVegas", env_multiplier_weight=0.0),
        replace(model.V2_SPEC, name="v2-VegasOnly", use_ridge=False),
        VariantSpec(name="v1-noMatchup", scalar_weights=no_matchup),
        # v1's opportunity/environment/efficiency scalar, matchup removed (weights
        # NOT renormalized), then per-channel ridge factors. Tests the swap itself.
        VariantSpec(
            name="v1-ridgeSwap", scalar_weights=no_matchup, use_ridge=True, ridge_lambda=best_lambda
        ),
        # v2 untouched (ridge x Vegas multiplier) with v1's opportunity and
        # efficiency scalar layered on top as its own clamped multiplier. Tests
        # whether dropping those two deltas caused v2's loss. (The environment
        # signal enters only through v2's multiplier, so it is not double counted.)
        VariantSpec(
            name="v2+opp+eff",
            scalar_weights=opp_eff,
            env_multiplier_weight=model.V2_ENVIRONMENT_WEIGHT,
            use_ridge=True,
            ridge_lambda=best_lambda,
        ),
    ]
    if include_sweep:
        for lam in LAMBDA_SWEEP:
            if lam == defense.RIDGE_LAMBDA:
                continue
            specs.append(
                replace(model.V2_SPEC, name=f"v2-lambda{_lambda_tag(lam)}", ridge_lambda=lam)
            )
    names = [s.name for s in specs]
    assert len(names) == len(set(names)), "variant names must be unique"
    return specs


def lambda_sweep_variants() -> List[VariantSpec]:
    """v2 at every sweep lambda (including the production value), for picking lambda."""
    return [
        replace(
            model.V2_SPEC,
            name="v2" if lam == defense.RIDGE_LAMBDA else f"v2-lambda{_lambda_tag(lam)}",
            ridge_lambda=lam,
        )
        for lam in LAMBDA_SWEEP
    ]


# ---------------------------------------------------------------------------
# World: everything loaded once for a set of seasons
# ---------------------------------------------------------------------------

@dataclass
class World:
    seasons: Tuple[int, ...]
    feature_table: pl.DataFrame
    schedules: pl.DataFrame
    kicker_table: pl.DataFrame
    def_table: Dict[Tuple[str, int, int], float]
    has_game: Dict[Tuple[str, int, int], bool]
    player_index: Dict[str, List[dict]]
    kicker_index: Dict[str, list]
    def_index: Dict[str, list]
    contexts: Dict[float, model.DeltaContext]

    @property
    def base_context(self) -> model.DeltaContext:
        return next(iter(self.contexts.values()))


def load_world(seasons: Sequence[int], lambdas: Iterable[float] = (defense.RIDGE_LAMBDA,)) -> World:
    """Load nflverse data for ``seasons`` and build one DeltaContext per ridge lambda.

    Only the requested seasons are read, so a tuning run (e.g. 2022-2024)
    never touches the held-out test season's data.
    """
    seasons = tuple(sorted(seasons))
    lambdas = sorted(set(lambdas) | {defense.RIDGE_LAMBDA})
    logger.info("Loading nflverse data for seasons=%s ...", seasons)
    feature_table = model.build_feature_table(seasons)
    schedules = model.load_schedules(seasons)
    kicker_table = bt.build_kicker_table(seasons)
    def_table = bt.build_def_table(schedules)

    logger.info("Building delta context (lambda=%g) ...", defense.RIDGE_LAMBDA)
    base = model.DeltaContext.build(feature_table, schedules)
    contexts: Dict[float, model.DeltaContext] = {defense.RIDGE_LAMBDA: base}
    for lam in lambdas:
        if lam not in contexts:
            logger.info("Fitting defense factors for lambda=%g ...", lam)
            contexts[lam] = model.context_with_lambda(base, feature_table, lam)

    return World(
        seasons=seasons,
        feature_table=feature_table,
        schedules=schedules,
        kicker_table=kicker_table,
        def_table=def_table,
        has_game=bt.team_has_game(schedules),
        player_index=model.index_by_player(feature_table),
        kicker_index=bt._index_scalar_series(kicker_table.to_dicts(), "player_id", "fantasy_points"),
        def_index=bt._index_scalar_series(
            [{"team": t, "season": s, "week": w, "pts": pts} for (t, s, w), pts in def_table.items()],
            "team", "pts",
        ),
        contexts=contexts,
    )


# ---------------------------------------------------------------------------
# Per player-week evaluation (cached: rosters share players)
# ---------------------------------------------------------------------------

@dataclass
class PlayerWeek:
    player_id: str
    position: str
    team: Optional[str]
    opponent: Optional[str]
    on_bye: bool
    played: bool
    actual_pts: float
    pts: Dict[str, Optional[float]]  # variant -> expected PPR points (None = no baseline)
    detail: Dict[str, dict] = field(default_factory=dict)  # variant -> logged fields
    actual_line: Optional[Dict[str, float]] = None


class Evaluator:
    """Computes every variant's projection for a (player, week) once, then caches it.

    Mirrors the per-player logic in research/backtest.simulate (same team /
    opponent / implied-total lookup, same bye rule, same baseline), but runs the
    flag-driven projector for each variant from a single baseline + deltas
    computation.
    """

    def __init__(self, world: World, season: int, specs: Sequence[VariantSpec], keep_detail: bool = False):
        missing = {s.ridge_lambda for s in specs if s.use_ridge} - set(world.contexts)
        if missing:
            raise ValueError(f"World has no defense factors for lambda={sorted(missing)}")
        self.world = world
        self.season = season
        self.specs = list(specs)
        # The per-player population is defined by the naive baseline, so it is
        # always computed even when "naive" isn't one of the scored variants.
        if all(s.name != model.NAIVE_SPEC.name for s in self.specs):
            self.specs.append(model.NAIVE_SPEC)
        self.keep_detail = keep_detail
        self.cache: Dict[Tuple[str, str, int], PlayerWeek] = {}

    def get(self, player_id: str, position: str, week: int) -> PlayerWeek:
        key = (player_id, position, week)
        hit = self.cache.get(key)
        if hit is not None:
            return hit
        pw = self._compute(player_id, position, week)
        self.cache[key] = pw
        return pw

    def _compute(self, player_id: str, position: str, week: int) -> PlayerWeek:
        world, season = self.world, self.season
        rows = world.player_index.get(player_id, [])
        ctx = model.target_context(rows, season, week)
        if ctx:
            team, opponent, implied = ctx["team"], ctx["opponent_team"], ctx["implied_team_total"]
        else:
            team, opponent, implied = model.current_team(rows, season, week), None, None
        on_bye = team is not None and not world.has_game.get((team, season, week), False)

        base_ctx = world.base_context
        baseline = model.baseline_stat_line(
            rows, season, week, position=position, position_td_rates=base_ctx.position_td_rate_trailing
        )
        actual = model.actual_stat_line(rows, season, week)

        pts: Dict[str, Optional[float]] = {s.name: None for s in self.specs}
        detail: Dict[str, dict] = {}
        if baseline is not None and team is not None:
            deltas = model.compute_deltas(rows, season, week, position, team, opponent, implied, base_ctx)
            for spec in self.specs:
                if opponent is None:
                    pf = rf = 1.0
                else:
                    fctx = world.contexts[spec.ridge_lambda if spec.use_ridge else defense.RIDGE_LAMBDA]
                    pf = defense.factor_for(fctx.defense_factors, opponent, season, week, "pass")
                    rf = defense.factor_for(fctx.defense_factors, opponent, season, week, "rush")
                expected, scalar_mult, pf, rf, env_mult = model.apply_variant(baseline, deltas, pf, rf, spec)
                pts[spec.name] = score_stat_line(expected, PPR)
                if self.keep_detail:
                    detail[spec.name] = {
                        "expected": expected,
                        "scalar_multiplier": scalar_mult,
                        "defense_pass_factor": pf,
                        "defense_rush_factor": rf,
                        "environment_multiplier": env_mult,
                        "deltas": deltas,
                    }

        return PlayerWeek(
            player_id=player_id,
            position=position,
            team=team,
            opponent=opponent,
            on_bye=on_bye,
            played=bool(actual),
            actual_pts=score_stat_line(actual, PPR) if actual else 0.0,
            pts=pts,
            detail=detail,
            actual_line=actual,
        )


# ---------------------------------------------------------------------------
# Roster pools
# ---------------------------------------------------------------------------

def build_pools(world: World, season: int, pool_mode: str) -> Dict[str, List[Tuple[str, float]]]:
    """Roster-sampling pools.

    ``same_season`` (matches research/backtest.py): weight by the target
    season's full-year totals. This favors players who turned out well, which
    is hindsight; it is kept as the primary mode for comparability.

    ``prior_season`` (robustness check): weight by the PREVIOUS season's totals,
    which a manager could have known pregame. Players with no row in the target
    season are dropped so rosters aren't filled with retired players (a mild
    compromise: it uses the fact that a player exists this year, not how he did).
    """
    if pool_mode == "same_season":
        return bt._season_points_pools(world.feature_table, world.kicker_table, world.def_table, season)
    if pool_mode != "prior_season":
        raise ValueError(f"unknown pool_mode {pool_mode!r}")

    prior = bt._season_points_pools(world.feature_table, world.kicker_table, world.def_table, season - 1)
    active = {
        "K": set(world.kicker_table.filter(pl.col("season") == season)["player_id"].to_list()),
    }
    for pos in SKILL_POSITIONS:
        active[pos] = set(
            world.feature_table.filter((pl.col("season") == season) & (pl.col("position") == pos))[
                "player_id"
            ].to_list()
        )
    pools = {}
    for pos, entries in prior.items():
        pools[pos] = [e for e in entries if pos == "DEF" or e[0] in active[pos]]
    return pools


# ---------------------------------------------------------------------------
# Season simulation
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def simulate_season(
    world: World,
    season: int,
    specs: Sequence[VariantSpec],
    n_rosters: int = bt.N_ROSTERS,
    seed: int = bt.RANDOM_SEED,
    pool_mode: str = "same_season",
    log_dir: Optional[Path] = None,
) -> dict:
    """Score every variant on identical simulated rosters for one target season.

    Returns a JSON-serializable dict (see module docstring for the metrics).
    """
    if season not in world.seasons:
        raise ValueError(f"season {season} not loaded in this World ({world.seasons})")
    names = [s.name for s in specs]
    strategies = names + ["hindsight"]
    ev = Evaluator(world, season, specs, keep_detail=log_dir is not None)

    kicker_team = {
        r["player_id"]: r["team"]
        for r in world.kicker_table.filter(pl.col("season") <= season).sort(["season", "week"]).to_dicts()
    }
    pools = build_pools(world, season, pool_mode)
    rosters = bt.build_rosters(pools, n_rosters, seed)
    weeks = bt._target_weeks(world.schedules, season)
    slots = starting_slots(bt.ROSTER_POSITIONS)

    week_sum = {s: {w: 0.0 for w in weeks} for s in strategies}
    roster_mae: Dict[str, List[float]] = {}  # "variant|pos" -> [sum_abs_err, sum_err, n]

    for roster_i, roster in enumerate(rosters):
        if roster_i and roster_i % 100 == 0:
            logger.info("  season %d: roster %d/%d", season, roster_i, n_rosters)
        for week in weeks:
            entries = []  # (player_id, position, on_bye, {strategy: pts or None})
            for pos in SKILL_POSITIONS:
                for pid in roster[pos]:
                    pw = ev.get(pid, pos, week)
                    pts = dict(pw.pts)
                    pts["hindsight"] = pw.actual_pts
                    entries.append((pid, pos, pw.on_bye, pts))
                    if pw.played:
                        for v in names:
                            if pw.pts[v] is not None:
                                rec = roster_mae.setdefault(f"{v}|{pos}", [0.0, 0.0, 0])
                                err = pw.pts[v] - pw.actual_pts
                                rec[0] += abs(err)
                                rec[1] += err
                                rec[2] += 1
            for pid in roster["K"]:
                team = kicker_team.get(pid)
                base = bt._trailing_scalar(world.kicker_index, pid, season, week)
                on_bye = team is not None and not world.has_game.get((team, season, week), False)
                actual_pts = bt._scalar_at(world.kicker_index, pid, season, week) or 0.0
                entries.append((pid, "K", on_bye, {**{v: base for v in names}, "hindsight": actual_pts}))
            for team in roster["DEF"]:
                base = bt._trailing_scalar(world.def_index, team, season, week)
                on_bye = not world.has_game.get((team, season, week), False)
                actual_pts = bt._scalar_at(world.def_index, team, season, week) or 0.0
                entries.append((team, "DEF", on_bye, {**{v: base for v in names}, "hindsight": actual_pts}))

            actual_by_key = {(pid, pos): pts["hindsight"] for pid, pos, _bye, pts in entries}
            for strat in strategies:
                pool = [
                    LineupPlayer(pid, pos, pts[strat], on_bye=bye)
                    for pid, pos, bye, pts in entries
                    if pts[strat] is not None
                ]
                lineup = assign_lineup(apply_exclusions(pool), bt.ROSTER_POSITIONS)
                week_sum[strat][week] += sum(
                    actual_by_key.get((p.player_id, p.position), 0.0) for p in lineup if p is not None
                )

    population = population_metrics(world, ev, season, weeks, names)

    result = {
        "season": season,
        "pool_mode": pool_mode,
        "n_rosters": n_rosters,
        "seed": seed,
        "weeks": weeks,
        "n_slots": len(slots),
        "variants": names,
        "lambda": {s.name: s.ridge_lambda for s in specs},
        "week_mean_pts": {s: [week_sum[s][w] / n_rosters for w in weeks] for s in strategies},
        "roster_mae": roster_mae,
        "population": population,
        "generated_at": _now_iso(),
    }
    if log_dir is not None:
        write_prediction_log(ev, specs, season, result["generated_at"], log_dir)
    return result


def population_metrics(
    world: World, ev: Evaluator, season: int, weeks: Sequence[int], names: Sequence[str]
) -> Dict[str, dict]:
    """Per-variant, per-position MAE / bias / Spearman on the top-K-by-baseline population.

    "population" = the K highest naive-baseline players at each position who
    actually played that week. MAE and bias are over every (player, week) in it;
    Spearman is computed per (position, week) and averaged weighted by n.
    """
    rows_by_week_pos: Dict[Tuple[int, str], List[PlayerWeek]] = {}
    season_rows = world.feature_table.filter(pl.col("season") == season).select(
        "player_id", "position", "week"
    ).to_dicts()
    for r in season_rows:
        pw = ev.get(r["player_id"], r["position"], r["week"])
        if pw.played and pw.pts.get("naive") is not None:
            rows_by_week_pos.setdefault((r["week"], r["position"]), []).append(pw)

    out: Dict[str, dict] = {}
    for v in names:
        for pos in SKILL_POSITIONS:
            abs_sum = err_sum = 0.0
            n_total = 0
            rho_weighted = 0.0
            rho_n = 0
            for week in weeks:
                group = rows_by_week_pos.get((week, pos), [])
                group = sorted(group, key=lambda p: -p.pts["naive"])[: POPULATION_TOP_K[pos]]
                group = [p for p in group if p.pts.get(v) is not None]
                if not group:
                    continue
                proj = np.array([p.pts[v] for p in group])
                act = np.array([p.actual_pts for p in group])
                abs_sum += float(np.abs(proj - act).sum())
                err_sum += float((proj - act).sum())
                n_total += len(group)
                if len(group) >= 5 and proj.std() > 0 and act.std() > 0:
                    rho = stats.spearmanr(proj, act).statistic
                    if not np.isnan(rho):
                        rho_weighted += float(rho) * len(group)
                        rho_n += len(group)
            out[f"{v}|{pos}"] = {
                "mae": abs_sum / n_total if n_total else None,
                "bias": err_sum / n_total if n_total else None,
                "spearman": rho_weighted / rho_n if rho_n else None,
                "n": n_total,
            }
    return out


# ---------------------------------------------------------------------------
# Prediction log (shape reusable for the future history table)
# ---------------------------------------------------------------------------

def write_prediction_log(
    ev: Evaluator, specs: Sequence[VariantSpec], season: int, generated_at: str, log_dir: Path
) -> List[Path]:
    """One row per (variant, player, week) for every skill player-week evaluated.

    Appends under season=/week=/part-<run_id>.parquet and never overwrites.
    ``run_id`` distinguishes reruns.
    """
    run_id = uuid.uuid4().hex
    rows: List[dict] = []
    for (pid, pos, week), pw in ev.cache.items():
        for spec in specs:
            d = pw.detail.get(spec.name)
            if d is None:
                continue
            row = {
                "run_id": run_id,
                "season": season,
                "week": week,
                "player_id": pid,
                "position": pos,
                "team": pw.team,
                "opponent": pw.opponent,
                "model_version": f"ablation:{spec.name}",
                "ridge_lambda": spec.ridge_lambda if spec.use_ridge else None,
                "expected_points_ppr": pw.pts[spec.name],
                "actual_points_ppr": pw.actual_pts,
                "played": pw.played,
                "on_bye": pw.on_bye,
                "scalar_multiplier": d["scalar_multiplier"],
                "environment_multiplier": d["environment_multiplier"],
                "defense_pass_factor": d["defense_pass_factor"],
                "defense_rush_factor": d["defense_rush_factor"],
                "generated_at": generated_at,
            }
            row.update(d["deltas"])
            row.update({f"projected_{c}": d["expected"][c] for c in STAT_COMPONENTS})
            row.update({f"actual_{c}": (pw.actual_line[c] if pw.actual_line else None) for c in STAT_COMPONENTS})
            rows.append(row)
    if not rows:
        return []
    df = pl.DataFrame(rows, infer_schema_length=None)
    paths = []
    for week in sorted(df["week"].unique().to_list()):
        part_dir = log_dir / f"season={season}" / f"week={week}"
        part_dir.mkdir(parents=True, exist_ok=True)
        path = part_dir / f"part-{run_id}.parquet"
        df.filter(pl.col("week") == week).write_parquet(path)
        paths.append(path)
    return paths


# ---------------------------------------------------------------------------
# Summaries and statistics
# ---------------------------------------------------------------------------

def mean_lineup_points(res: dict, variant: str) -> float:
    """Mean actual points of the variant's lineup per roster-week."""
    return float(np.mean(res["week_mean_pts"][variant]))


def pct_of_hindsight(res: dict, variant: str) -> float:
    return 100.0 * mean_lineup_points(res, variant) / mean_lineup_points(res, "hindsight")


def week_diffs(res: dict, a: str, b: str) -> np.ndarray:
    """Per-week mean (across rosters) lineup-point difference a - b."""
    return np.asarray(res["week_mean_pts"][a]) - np.asarray(res["week_mean_pts"][b])


def pooled_week_diffs(results: Sequence[dict], a: str, b: str) -> np.ndarray:
    return np.concatenate([week_diffs(r, a, b) for r in results])


def pooled_mean_points(results: Sequence[dict], variant: str) -> float:
    return float(np.mean(np.concatenate([np.asarray(r["week_mean_pts"][variant]) for r in results])))


def week_bootstrap(diffs: np.ndarray, n_boot: int = 10000, seed: int = 0) -> dict:
    """Bootstrap the mean of per-week differences (resampling WEEKS).

    Returns mean, 95% CI and a two-sided p-value (twice the smaller tail mass
    of the bootstrap distribution around zero). Identical variants give mean 0,
    p 1.0.
    """
    diffs = np.asarray(diffs, dtype=float)
    mean = float(diffs.mean())
    if np.allclose(diffs, 0.0):
        return {"mean": 0.0, "lo": 0.0, "hi": 0.0, "p": 1.0, "n_weeks": int(diffs.size)}
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, diffs.size, size=(n_boot, diffs.size))
    boot = diffs[idx].mean(axis=1)
    lo, hi = np.percentile(boot, [2.5, 97.5])
    p = 2.0 * min(float((boot <= 0).mean()), float((boot >= 0).mean()))
    return {"mean": mean, "lo": float(lo), "hi": float(hi), "p": min(1.0, p), "n_weeks": int(diffs.size)}


def population_summary(res: dict, variant: str) -> dict:
    """n-weighted MAE / bias / Spearman across positions, plus the per-position values."""
    per_pos = {}
    tot_n = abs_w = bias_w = rho_w = rho_n = 0.0
    for pos in SKILL_POSITIONS:
        m = res["population"][f"{variant}|{pos}"]
        per_pos[pos] = m
        if m["n"]:
            tot_n += m["n"]
            abs_w += m["mae"] * m["n"]
            bias_w += m["bias"] * m["n"]
            if m["spearman"] is not None:
                rho_w += m["spearman"] * m["n"]
                rho_n += m["n"]
    return {
        "mae": abs_w / tot_n if tot_n else None,
        "bias": bias_w / tot_n if tot_n else None,
        "spearman": rho_w / rho_n if rho_n else None,
        "n": int(tot_n),
        "by_position": per_pos,
    }


def roster_weighted_mae(res: dict, variant: str, position: str) -> Optional[float]:
    """MAE counted once per roster appearance, as research/backtest.py reports it."""
    rec = res["roster_mae"].get(f"{variant}|{position}")
    return rec[0] / rec[2] if rec and rec[2] else None


# ---------------------------------------------------------------------------
# Selection and decision rules (fixed before results; see run_ablation.py)
# ---------------------------------------------------------------------------

def best_lambda(sweep_result: dict) -> float:
    """Lambda with the best lineup points in a sweep run (rank correlation breaks ties)."""
    best = None
    for name, lam in sweep_result["lambda"].items():
        score = (
            round(mean_lineup_points(sweep_result, name), 6),
            population_summary(sweep_result, name)["spearman"] or -1.0,
        )
        if best is None or score > best[0]:
            best = (score, lam)
    return float(best[1])


def select_finalists(tune_result: dict, k: int = 3, exclude: Sequence[str] = REFERENCE_VARIANTS) -> List[str]:
    """Top ``k`` non-reference variants by tuning-season lineup points (rank correlation breaks ties)."""
    ranked = sorted(
        (v for v in tune_result["variants"] if v not in exclude),
        key=lambda v: (
            -round(mean_lineup_points(tune_result, v), 6),
            -(population_summary(tune_result, v)["spearman"] or -1.0),
        ),
    )
    return ranked[:k]


CRITERION_LABELS = {
    "beats_incumbent_on_test": "does not beat v2 on test-season lineup points at p<0.05",
    "not_worse_on_validation": "loses to v2 on the validation season",
    "mae_not_worse": "has a worse MAE than v2",
    "rank_corr_not_worse": "has a worse rank correlation than v2",
}


def decide(
    tune_val_results: Sequence[dict],
    validation_result: dict,
    test_result: dict,
    finalists: Sequence[str],
    incumbent: str = "v2",
    alpha: float = 0.05,
) -> dict:
    """Apply the pre-registered decision rule. See the module docstring / plan.

    winner = finalist (or incumbent) with the highest pooled lineup points over
    the tuning + validation seasons. It replaces ``incumbent`` only if, on the
    test season: lineup points beat the incumbent with bootstrap p < alpha; AND
    it does not lose to the incumbent in the validation season; AND its MAE is
    no worse and its rank correlation no worse than the incumbent's.
    """
    candidates = [incumbent] + [f for f in finalists if f != incumbent]
    pooled = {v: pooled_mean_points(tune_val_results, v) for v in candidates}
    winner = max(candidates, key=lambda v: pooled[v])
    out = {"pooled_tune_validation": pooled, "winner": winner, "incumbent": incumbent, "criteria": {}}
    if winner == incumbent:
        out.update(switch=False, reason=f"{incumbent} has the best pooled tuning/validation lineup points.")
        return out

    test_boot = week_bootstrap(week_diffs(test_result, winner, incumbent))
    val_diff = float(week_diffs(validation_result, winner, incumbent).mean())
    w_pop = population_summary(test_result, winner)
    i_pop = population_summary(test_result, incumbent)
    crit = {
        "beats_incumbent_on_test": test_boot["mean"] > 0 and test_boot["p"] < alpha,
        "not_worse_on_validation": val_diff >= 0.0,
        "mae_not_worse": (w_pop["mae"] is not None and i_pop["mae"] is not None and w_pop["mae"] <= i_pop["mae"]),
        "rank_corr_not_worse": (
            w_pop["spearman"] is not None and i_pop["spearman"] is not None and w_pop["spearman"] >= i_pop["spearman"]
        ),
    }
    out["criteria"] = crit
    out["test_bootstrap"] = test_boot
    out["validation_mean_diff"] = val_diff
    out["switch"] = all(crit.values())
    out["reason"] = (
        f"{winner} meets every criterion against {incumbent}."
        if out["switch"]
        else f"{winner} fails: " + ", ".join(CRITERION_LABELS[k] for k, ok in crit.items() if not ok)
    )
    return out


# ---------------------------------------------------------------------------
# Results persistence
# ---------------------------------------------------------------------------

def results_path(stage: str, season: int, pool_mode: str = "same_season") -> Path:
    suffix = "" if pool_mode == "same_season" else f"_{pool_mode}"
    return ABLATION_DATA_DIR / f"{stage}_{season}{suffix}.json"


def save_result(result: dict, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=1))
    return path


def load_result(path: Path) -> dict:
    return json.loads(path.read_text())
