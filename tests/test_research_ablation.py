"""Tests for research/ablation.py: lineup totals, K/DEF invariance, statistics, decision rule."""

import numpy as np
import polars as pl
import pytest

from research import ablation as ab
from research import backtest as bt
from research import model
from research.model import STAT_COMPONENTS, DeltaContext, VariantSpec
from research.scoring import score_stat_line

SEASON = 2025


def _qb_row(week, player_id, passing_yards):
    row = {c: 0.0 for c in STAT_COMPONENTS}
    row.update(
        {
            "season": SEASON,
            "week": week,
            "player_id": player_id,
            "position": "QB",
            "team": "KC",
            "opponent_team": "BUF",
            "passing_yards": float(passing_yards),
            "target_share": 0.0,
            "carries": 0.0,
            "team_carries": 25.0,
            "targets": 0.0,
            "attempts": 30.0,
            "offense_pct": 1.0,
            "implied_team_total": 24.0,
            "passing_epa": 0.0,
            "rushing_epa": 0.0,
            "receiving_epa": 0.0,
        }
    )
    return row


# passing yards by week 1..3: qa 300/100/280, qb 200/250/150  (points = 0.04 * yards)
QB_YARDS = {"qa": (300, 100, 280), "qb": (200, 250, 150)}


def _world(context=None, with_kd=False):
    rows = [_qb_row(w, pid, yds[w - 1]) for pid, yds in QB_YARDS.items() for w in (1, 2, 3)]
    feature_table = pl.DataFrame(rows)
    schedules = pl.DataFrame({"season": [SEASON, SEASON], "week": [2, 3]})  # target weeks 2 and 3

    if with_kd:
        kicker_table = pl.DataFrame(
            {
                "player_id": ["k1"] * 3,
                "player_display_name": ["K One"] * 3,
                "team": ["KC"] * 3,
                "season": [SEASON] * 3,
                "week": [1, 2, 3],
                "fantasy_points": [5.0, 9.0, 3.0],
            }
        )
        def_table = {("KC", SEASON, 1): 4.0, ("KC", SEASON, 2): 1.0, ("KC", SEASON, 3): -1.0}
    else:
        kicker_table = pl.DataFrame(
            schema={
                "player_id": pl.Utf8, "player_display_name": pl.Utf8, "team": pl.Utf8,
                "season": pl.Int64, "week": pl.Int64, "fantasy_points": pl.Float64,
            }
        )
        def_table = {}

    ctx = context or DeltaContext({}, {}, {}, {}, {})
    return ab.World(
        seasons=(SEASON,),
        feature_table=feature_table,
        schedules=schedules,
        kicker_table=kicker_table,
        def_table=def_table,
        has_game={("KC", SEASON, w): True for w in (1, 2, 3)},
        player_index=model.index_by_player(feature_table),
        kicker_index=bt._index_scalar_series(kicker_table.to_dicts(), "player_id", "fantasy_points"),
        def_index=bt._index_scalar_series(
            [{"team": t, "season": s, "week": w, "pts": p} for (t, s, w), p in def_table.items()], "team", "pts"
        ),
        contexts={4.0: ctx},
    )


def _empty_roster(**overrides):
    roster = {"QB": [], "RB": [], "WR": [], "TE": [], "K": [], "DEF": []}
    roster.update(overrides)
    return roster


def _fix_rosters(monkeypatch, rosters):
    monkeypatch.setattr(bt, "build_rosters", lambda pools, n, seed: rosters)


NAIVE_V1 = [model.NAIVE_SPEC, model.V1_SPEC]


def test_lineup_totals_match_hand_computation(monkeypatch):
    # Roster A owns both QBs; roster B only qa.
    _fix_rosters(monkeypatch, [_empty_roster(QB=["qa", "qb"]), _empty_roster(QB=["qa"])])
    res = ab.simulate_season(_world(), SEASON, [model.NAIVE_SPEC], n_rosters=2)

    assert res["weeks"] == [2, 3]
    # Week 2: naive baseline is week 1 -> starts qa (12 > 8). Actual qa=4.0 for both rosters.
    # Week 3: baseline is mean of weeks 1-2: qa 8.0 < qb 9.0 -> roster A starts qb (actual 6.0);
    #         roster B only has qa (actual 11.2).
    assert res["week_mean_pts"]["naive"] == pytest.approx([4.0, (6.0 + 11.2) / 2])
    # Hindsight: A starts the better actual QB (qb=10.0 in week 2, qa=11.2 in week 3); B has only qa.
    assert res["week_mean_pts"]["hindsight"] == pytest.approx([(10.0 + 4.0) / 2, 11.2])


def test_neutral_deltas_make_v1_identical_to_naive(monkeypatch):
    _fix_rosters(monkeypatch, [_empty_roster(QB=["qa", "qb"])])
    res = ab.simulate_season(_world(), SEASON, NAIVE_V1, n_rosters=1)
    assert res["week_mean_pts"]["v1"] == pytest.approx(res["week_mean_pts"]["naive"])
    assert ab.week_diffs(res, "v1", "naive").tolist() == pytest.approx([0.0, 0.0])


def test_k_and_def_are_identical_across_variants(monkeypatch):
    spec = VariantSpec(name="odd", scalar_weights=(("delta_opportunity", 0.45),), use_ridge=True)
    _fix_rosters(monkeypatch, [_empty_roster(K=["k1"], DEF=["KC"])])
    res = ab.simulate_season(_world(with_kd=True), SEASON, [model.NAIVE_SPEC, model.V1_SPEC, spec], n_rosters=1)
    # Week 2: K actual 9 + DEF actual 1. Week 3: K actual 3 + DEF actual -1 for any variant that
    # starts the DEF (its trailing average, 2.5, is positive). Hindsight benches the -1 DEF.
    for variant in ("naive", "v1", "odd"):
        assert res["week_mean_pts"][variant] == pytest.approx([10.0, 2.0])
    assert res["week_mean_pts"]["hindsight"] == pytest.approx([10.0, 3.0])


def test_evaluator_matches_the_reference_projector():
    context = DeltaContext(
        team_environment_trailing={("KC", SEASON, 3): 20.0},
        position_efficiency_trailing={},
        matchup_percentile_trailing={("QB", "BUF", SEASON, 3): 80.0},
        position_td_rate_trailing={},
        defense_factors={("BUF", SEASON, 3, "pass"): 1.15, ("BUF", SEASON, 3, "rush"): 0.9},
    )
    world = _world(context)
    specs = [model.NAIVE_SPEC, model.V1_SPEC, model.V2_SPEC]
    ev = ab.Evaluator(world, SEASON, specs)
    pw = ev.get("qa", "QB", 3)
    rows = world.player_index["qa"]
    for spec in specs:
        ref = model.project_player_week_variant(rows, SEASON, 3, "QB", "KC", "BUF", 24.0, context, spec)
        assert pw.pts[spec.name] == pytest.approx(score_stat_line(ref.expected, ab.PPR))
    assert pw.pts["v2"] != pytest.approx(pw.pts["naive"])  # the context really does move v2


def test_week_bootstrap_of_identical_variants_is_exactly_zero():
    out = ab.week_bootstrap(np.zeros(18))
    assert out["mean"] == 0.0 and out["lo"] == 0.0 and out["hi"] == 0.0 and out["p"] == 1.0


def test_week_bootstrap_is_seeded_and_detects_a_consistent_edge():
    diffs = np.array([1.0, 1.4, 0.8, 1.1, 0.9, 1.3, 1.0, 1.2])
    a = ab.week_bootstrap(diffs, n_boot=2000, seed=3)
    b = ab.week_bootstrap(diffs, n_boot=2000, seed=3)
    assert a == b
    assert a["mean"] == pytest.approx(diffs.mean())
    assert a["lo"] > 0 and a["p"] < 0.01


def test_week_bootstrap_does_not_call_noise_significant():
    diffs = np.array([1.0, -1.1, 0.9, -1.0, 1.2, -0.9, 1.0, -1.2, 0.1, -0.1])
    assert ab.week_bootstrap(diffs, n_boot=4000, seed=1)["p"] > 0.5


def test_tune_stage_never_requests_the_test_season(monkeypatch):
    from research import run_ablation

    requested = []

    def fake_load_world(seasons, lambdas=()):
        requested.append(tuple(seasons))
        raise RuntimeError("stop after recording")

    monkeypatch.setattr(ab, "load_world", fake_load_world)
    args = type("A", (), {"n_rosters": 1, "no_log": True})()
    with pytest.raises(RuntimeError):
        run_ablation.stage_tune(args)
    assert requested == [run_ablation.TUNE_STAGE_SEASONS]
    assert run_ablation.TEST_SEASON not in requested[0]


def test_test_stage_refuses_to_rerun(monkeypatch, tmp_path):
    from research import run_ablation

    monkeypatch.setattr(ab, "ABLATION_DATA_DIR", tmp_path)
    existing = ab.results_path("test", run_ablation.TEST_SEASON)
    existing.write_text("{}")
    args = type("A", (), {"n_rosters": 1, "no_log": True, "force": False})()
    assert run_ablation.stage_test(args) == 2


def _fake_result(variants, weekly):
    """Result dict with only what decide() reads."""
    names = list(variants)
    pop = {}
    for v, (mae, rho) in variants.items():
        for pos in ab.SKILL_POSITIONS:
            pop[f"{v}|{pos}"] = {"mae": mae, "bias": 0.0, "spearman": rho, "n": 100}
    return {
        "variants": names,
        "lambda": {v: 4.0 for v in names},
        "week_mean_pts": {v: list(weekly[v]) for v in names},
        "population": pop,
    }


def test_decide_switches_only_when_every_criterion_passes():
    base = [100.0, 101.0, 99.0, 100.5, 100.2, 99.8, 100.1, 100.4]
    better = [x + 1.0 + 0.1 * (i % 3) for i, x in enumerate(base)]
    stats = {"v2": (6.5, 0.30), "cand": (6.4, 0.31)}

    tune = _fake_result(stats, {"v2": base, "cand": better})
    val = _fake_result(stats, {"v2": base, "cand": better})
    test = _fake_result(stats, {"v2": base, "cand": better})
    out = ab.decide([tune, val], val, test, finalists=["cand"])
    assert out["winner"] == "cand" and out["switch"] is True

    worse_mae = {"v2": (6.5, 0.30), "cand": (6.9, 0.31)}
    test_bad = _fake_result(worse_mae, {"v2": base, "cand": better})
    out = ab.decide([tune, val], val, test_bad, finalists=["cand"])
    assert out["switch"] is False and out["criteria"]["mae_not_worse"] is False


def test_decide_keeps_incumbent_when_it_has_the_best_pooled_score():
    base = [100.0, 101.0, 99.0, 100.5]
    stats = {"v2": (6.5, 0.30), "cand": (6.4, 0.31)}
    worse = [x - 1.0 for x in base]
    res = _fake_result(stats, {"v2": base, "cand": worse})
    out = ab.decide([res, res], res, res, finalists=["cand"])
    assert out["winner"] == "v2" and out["switch"] is False
