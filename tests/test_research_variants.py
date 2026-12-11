"""Parity and no-leak tests for the flag-driven ablation projector in research/model.py.

v1 and v2 are two settings of one projector. These tests pin that the flag
version reproduces project_player_week / project_player_week_v2 exactly, so
every ablation variant is built on a verified foundation.
"""

import copy
from dataclasses import replace

import pytest

from research import model
from research.model import (
    NAIVE_SPEC,
    STAT_COMPONENTS,
    V1_SPEC,
    V2_SPEC,
    DeltaContext,
    VariantSpec,
    baseline_stat_line,
    project_player_week,
    project_player_week_v2,
    project_player_week_variant,
)

SEASON, WEEK = 2025, 4


def _row(week, position="WR", team="KC", opponent="BUF", season=SEASON, **overrides):
    row = {
        "season": season,
        "week": week,
        "player_id": "p1",
        "position": position,
        "team": team,
        "opponent_team": opponent,
        "target_share": 0.22,
        "carries": 2.0,
        "team_carries": 25.0,
        "targets": 8.0,
        "attempts": 0.0,
        "offense_pct": 0.8,
        "implied_team_total": 24.0,
        "passing_epa": 0.0,
        "rushing_epa": 0.1,
        "receiving_epa": 2.0,
    }
    for component in STAT_COMPONENTS:
        row[component] = 0.0
    row.update({"receptions": 5.0, "receiving_yards": 60.0, "receiving_tds": 0.3, "rushing_yards": 5.0})
    row.update(overrides)
    return row


def _history():
    return [
        _row(1, target_share=0.18, offense_pct=0.7, receiving_yards=45.0, receptions=4.0),
        _row(2, target_share=0.25, offense_pct=0.85, receiving_yards=88.0, receptions=7.0, receiving_tds=1.0),
        _row(3, target_share=0.30, offense_pct=0.9, receiving_yards=70.0, receptions=6.0),
    ]


def _context(pass_factor=1.12, rush_factor=0.88, env=21.0, percentile=72.0):
    return DeltaContext(
        team_environment_trailing={("KC", SEASON, WEEK): env},
        position_efficiency_trailing={("WR", SEASON, WEEK): 0.25},
        matchup_percentile_trailing={("WR", "BUF", SEASON, WEEK): percentile},
        position_td_rate_trailing={
            ("WR", SEASON, WEEK): {"passing_tds": 0.0, "rushing_tds": 0.01, "receiving_tds": 0.25}
        },
        defense_factors={
            ("BUF", SEASON, WEEK, "pass"): pass_factor,
            ("BUF", SEASON, WEEK, "rush"): rush_factor,
        },
    )


def _project(spec, rows=None, context=None, opponent="BUF", implied=27.5):
    return project_player_week_variant(
        rows if rows is not None else _history(),
        SEASON, WEEK, "WR", "KC", opponent, implied,
        context if context is not None else _context(),
        spec,
    )


@pytest.mark.parametrize("env,implied,percentile", [(21.0, 27.5, 72.0), (26.0, 19.0, 15.0), (24.0, 24.0, 50.0)])
def test_v1_spec_reproduces_project_player_week_exactly(env, implied, percentile):
    ctx = _context(env=env, percentile=percentile)
    ref = project_player_week(_history(), SEASON, WEEK, "WR", "KC", "BUF", implied, ctx)
    got = _project(V1_SPEC, context=ctx, implied=implied)
    assert got.expected == ref.expected
    assert got.deltas == ref.deltas


@pytest.mark.parametrize("env,implied", [(21.0, 27.5), (26.0, 19.0), (24.0, 24.0)])
def test_v2_spec_reproduces_project_player_week_v2_exactly(env, implied):
    ctx = _context(env=env)
    ref = project_player_week_v2(_history(), SEASON, WEEK, "WR", "KC", "BUF", implied, ctx)
    got = _project(V2_SPEC, context=ctx, implied=implied)
    assert got.expected == ref.expected
    assert got.pass_factor == ref.pass_factor
    assert got.rush_factor == ref.rush_factor
    assert got.environment_multiplier == ref.environment_multiplier


def test_v2_spec_with_unknown_opponent_matches_reference():
    ref = project_player_week_v2(_history(), SEASON, WEEK, "WR", "KC", None, 27.5, _context())
    got = _project(V2_SPEC, opponent=None)
    assert got.expected == ref.expected


def test_naive_spec_equals_the_shrunk_baseline():
    ctx = _context()
    baseline = baseline_stat_line(
        _history(), SEASON, WEEK, position="WR", position_td_rates=ctx.position_td_rate_trailing
    )
    assert _project(NAIVE_SPEC, context=ctx).expected == baseline


def test_returns_none_without_a_baseline():
    assert _project(V1_SPEC, rows=[]) is None
    assert _project(V2_SPEC, rows=[]) is None


@pytest.mark.parametrize(
    "spec",
    [
        NAIVE_SPEC,
        V1_SPEC,
        V2_SPEC,
        replace(V2_SPEC, name="v2-noVegas", env_multiplier_weight=0.0),
        replace(V2_SPEC, name="v2-VegasOnly", use_ridge=False),
        VariantSpec(name="v1-noMatchup", scalar_weights=tuple((k, w) for k, w in model.WEIGHTS.items() if k != "delta_matchup")),
    ],
)
def test_variants_never_read_the_target_week_or_later(spec):
    clean = _history()
    leaky = clean + [
        _row(WEEK, receiving_yards=999.0, receptions=99.0, receiving_tds=9.0, target_share=0.9, offense_pct=1.0),
        _row(WEEK + 1, receiving_yards=999.0, receptions=99.0, receiving_tds=9.0),
    ]
    a = _project(spec, rows=clean)
    b = _project(spec, rows=copy.deepcopy(leaky))
    assert a.expected == b.expected


def test_ridge_off_ignores_defense_factors_and_ridge_on_uses_them():
    low = _project(replace(V2_SPEC, use_ridge=False), context=_context(pass_factor=1.2, rush_factor=1.2))
    high = _project(replace(V2_SPEC, use_ridge=False), context=_context(pass_factor=0.8, rush_factor=0.8))
    assert low.expected == high.expected

    f_hi = _project(V2_SPEC, context=_context(pass_factor=1.2))
    f_lo = _project(V2_SPEC, context=_context(pass_factor=0.8))
    assert f_hi.expected["receiving_yards"] > f_lo.expected["receiving_yards"]


def test_scalar_stage_is_clamped_like_v1():
    spec = VariantSpec(name="big", scalar_weights=(("delta_opportunity", 10.0),))
    got = _project(spec)
    low, high = model.ADJUSTMENT_CLAMP
    assert 1.0 + low - 1e-12 <= got.scalar_multiplier <= 1.0 + high + 1e-12


def test_context_with_lambda_replaces_only_the_defense_factors(monkeypatch):
    calls = []

    def fake_factors(table, lam=4.0, **kwargs):
        calls.append(lam)
        return {("BUF", SEASON, WEEK, "pass"): 1.5}

    monkeypatch.setattr(model.defense, "defense_factors", fake_factors)
    base = _context()
    out = model.context_with_lambda(base, feature_table=None, ridge_lambda=8.0)
    assert calls == [8.0]
    assert out.defense_factors == {("BUF", SEASON, WEEK, "pass"): 1.5}
    assert out.team_environment_trailing is base.team_environment_trailing
