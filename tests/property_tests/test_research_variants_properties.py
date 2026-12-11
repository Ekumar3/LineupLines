"""Property tests for research.model.apply_variant (the pure stage composition)."""

from hypothesis import given, strategies as st

from research import defense, model
from research.model import (
    NAIVE_SPEC,
    STAT_COMPONENTS,
    V1_SPEC,
    V2_SPEC,
    adjustment,
    apply_variant,
    expected_line,
    expected_line_v2,
)

_delta = st.floats(min_value=-1.0, max_value=1.0, allow_nan=False)
_factor = st.floats(min_value=defense.FACTOR_CLAMP[0], max_value=defense.FACTOR_CLAMP[1], allow_nan=False)
_stat = st.floats(min_value=0.0, max_value=400.0, allow_nan=False)

deltas_st = st.fixed_dictionaries(
    {k: _delta for k in ("delta_opportunity", "delta_environment", "delta_efficiency", "delta_matchup")}
)
baseline_st = st.fixed_dictionaries({c: _stat for c in STAT_COMPONENTS})


@given(baseline_st, deltas_st, _factor, _factor)
def test_all_stages_off_returns_the_baseline(baseline, deltas, pf, rf):
    expected, scalar, p, r, env = apply_variant(baseline, deltas, pf, rf, NAIVE_SPEC)
    assert expected == baseline
    assert (scalar, p, r, env) == (1.0, 1.0, 1.0, 1.0)


@given(baseline_st, deltas_st, _factor, _factor)
def test_v1_spec_matches_reference_formula(baseline, deltas, pf, rf):
    expected, *_ = apply_variant(baseline, deltas, pf, rf, V1_SPEC)
    assert expected == expected_line(baseline, adjustment(deltas))


@given(baseline_st, deltas_st, _factor, _factor)
def test_v2_spec_matches_reference_formula(baseline, deltas, pf, rf):
    expected, *_ = apply_variant(baseline, deltas, pf, rf, V2_SPEC)
    env_mult = 1.0 + model.V2_ENVIRONMENT_WEIGHT * deltas["delta_environment"]
    assert expected == expected_line_v2(baseline, pf, rf, env_mult)


@given(baseline_st, deltas_st, _factor, _factor)
def test_fumbles_are_never_scaled_by_a_channel_factor(baseline, deltas, pf, rf):
    expected, *_ = apply_variant(baseline, deltas, pf, rf, V2_SPEC)
    env_mult = 1.0 + model.V2_ENVIRONMENT_WEIGHT * deltas["delta_environment"]
    assert expected["fumbles_lost"] == baseline["fumbles_lost"] * env_mult


@given(baseline_st, deltas_st, _factor, _factor)
def test_scalar_multiplier_stays_inside_the_clamp(baseline, deltas, pf, rf):
    _, scalar, *_ = apply_variant(baseline, deltas, pf, rf, V1_SPEC)
    lo, hi = model.ADJUSTMENT_CLAMP
    assert 1.0 + lo - 1e-12 <= scalar <= 1.0 + hi + 1e-12
