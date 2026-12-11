"""Entrypoint for the projection-model ablation. Stages, in order:

    python -m research.run_ablation parity   # harness check: reproduce backtest.md numbers (v1/v2/naive, 2025)
    python -m research.run_ablation tune     # 2023 lambda sweep + all variants on 2023 and 2024; picks finalists
    python -m research.run_ablation robust-dev  # prior-season-pool robustness check on 2023 and 2024 only
    python -m research.run_ablation test     # 2025 final test, run ONCE (refuses to rerun without --force)
    python -m research.run_ablation report   # write research/results/ablation.md

``tune`` loads only 2022-2024. It never reads the 2025 data, so the held-out
test season cannot influence lambda or the finalists. ``parity`` is the one
exception that touches 2025, and it scores only the three already-published
reference strategies (v1, v2, naive) to check the harness against backtest.md.
"""

import argparse
import json
import logging
import sys

from research import ablation as ab
from research import backtest as bt

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

TUNE_SEASON, VALIDATE_SEASON, TEST_SEASON = 2023, 2024, 2025
# Seasons the tune stage may load: the target seasons plus the prior-season fallback.
TUNE_STAGE_SEASONS = (2022, 2023, 2024)
FINALISTS_PATH = ab.ABLATION_DATA_DIR / "finalists.json"


def _log_dir(args):
    return None if args.no_log else ab.ABLATION_PREDICTIONS_DIR


# Published backtest.md reference values (2025, 500 rosters, seed 42).
BACKTEST_REFERENCE = {
    "mean_pts": {"v1": 142.07, "v2": 141.03, "naive": 141.26, "hindsight": 165.22},
    "mae": {  # roster-weighted MAE, QB row of backtest.md
        ("v1", "QB"): 6.78, ("v2", "QB"): 6.89, ("naive", "QB"): 6.68,
    },
}


def stage_parity(args) -> int:
    from research import model

    specs = [model.NAIVE_SPEC, model.V1_SPEC, model.V2_SPEC]
    world = ab.load_world(bt.TRAIN_SEASONS)
    res = ab.simulate_season(world, TEST_SEASON, specs, n_rosters=args.n_rosters, log_dir=None)
    ab.save_result(res, ab.results_path("parity", TEST_SEASON))

    print("\nParity vs research/results/backtest.md (2025, same-season rosters)")
    ok = True
    for v in ("v1", "v2", "naive", "hindsight"):
        got = ab.mean_lineup_points(res, v)
        want = BACKTEST_REFERENCE["mean_pts"][v]
        flag = "ok" if abs(got - want) < 0.01 else "MISMATCH"
        ok &= flag == "ok"
        print(f"  {v:10s} lineup pts/roster-week: {got:8.2f}  (backtest.md {want:8.2f})  {flag}")
    for (v, pos), want in BACKTEST_REFERENCE["mae"].items():
        got = ab.roster_weighted_mae(res, v, pos)
        flag = "ok" if abs(got - want) < 0.01 else "MISMATCH"
        ok &= flag == "ok"
        print(f"  {v:10s} {pos} roster-weighted MAE:   {got:8.2f}  (backtest.md {want:8.2f})  {flag}")
    return 0 if ok else 1


def stage_tune(args) -> int:
    lambdas = ab.LAMBDA_SWEEP
    world = ab.load_world(TUNE_STAGE_SEASONS, lambdas)
    assert max(world.seasons) < TEST_SEASON, "tune stage must not load the test season"

    # 1. lambda sweep on the tuning season only
    sweep = ab.simulate_season(
        world, TUNE_SEASON, ab.lambda_sweep_variants(), n_rosters=args.n_rosters, log_dir=None
    )
    ab.save_result(sweep, ab.results_path("sweep", TUNE_SEASON))
    lam = ab.best_lambda(sweep)
    logger.info("Best ridge lambda on %d: %g", TUNE_SEASON, lam)

    # 2. every variant on the tuning and validation seasons (hybrids use the chosen lambda)
    specs = ab.build_variants(best_lambda=lam)
    tune_res = ab.simulate_season(
        world, TUNE_SEASON, specs, n_rosters=args.n_rosters, log_dir=_log_dir(args)
    )
    val_res = ab.simulate_season(
        world, VALIDATE_SEASON, specs, n_rosters=args.n_rosters, log_dir=_log_dir(args)
    )
    ab.save_result(tune_res, ab.results_path("tune", TUNE_SEASON))
    ab.save_result(val_res, ab.results_path("validate", VALIDATE_SEASON))

    finalists = ab.select_finalists(tune_res, k=3)
    ab.save_result({"best_lambda": lam, "finalists": finalists}, FINALISTS_PATH)

    print(f"\nBest lambda ({TUNE_SEASON}): {lam:g}   finalists: {finalists}")
    print(f"\n{'variant':16s} {'2023 pts':>9s} {'2023 %opt':>9s} {'2024 pts':>9s} {'2024 %opt':>9s}"
          f" {'MAE23':>6s} {'rho23':>6s} {'MAE24':>6s} {'rho24':>6s}")
    for v in tune_res["variants"]:
        p23, p24 = ab.population_summary(tune_res, v), ab.population_summary(val_res, v)
        print(
            f"{v:16s} {ab.mean_lineup_points(tune_res, v):9.2f} {ab.pct_of_hindsight(tune_res, v):9.2f}"
            f" {ab.mean_lineup_points(val_res, v):9.2f} {ab.pct_of_hindsight(val_res, v):9.2f}"
            f" {p23['mae']:6.2f} {p23['spearman']:6.3f} {p24['mae']:6.2f} {p24['spearman']:6.3f}"
        )
    return 0


def stage_robust_dev(args) -> int:
    """Robustness check on the development seasons: rosters weighted by PRIOR-season totals.

    Same-season pools favor players who finished well. This repeats the tuning
    and validation runs with pools a manager could have known pregame. Reads
    only 2022-2024, like the tune stage.
    """
    if not FINALISTS_PATH.exists():
        logger.error("Run the tune stage first.")
        return 2
    lam = json.loads(FINALISTS_PATH.read_text())["best_lambda"]
    specs = ab.build_variants(best_lambda=lam)
    world = ab.load_world(TUNE_STAGE_SEASONS, ab.LAMBDA_SWEEP)
    assert max(world.seasons) < TEST_SEASON, "robust-dev must not load the test season"
    for season, stage in ((TUNE_SEASON, "tune"), (VALIDATE_SEASON, "validate")):
        res = ab.simulate_season(
            world, season, specs, n_rosters=args.n_rosters, pool_mode="prior_season", log_dir=None
        )
        ab.save_result(res, ab.results_path(stage, season, "prior_season"))
    print("Wrote prior-season-pool results for 2023 and 2024. Run the report stage next.")
    return 0


def stage_test(args) -> int:
    out = ab.results_path("test", TEST_SEASON)
    if out.exists() and not args.force:
        logger.error(
            "%s already exists. The 2025 test is run once; rerunning would let results influence "
            "choices. Pass --force only for a deliberate rerun.", out,
        )
        return 2
    if not FINALISTS_PATH.exists():
        logger.error("Run the tune stage first (no finalists file at %s).", FINALISTS_PATH)
        return 2
    chosen = json.loads(FINALISTS_PATH.read_text())
    specs_by_name = {s.name: s for s in ab.build_variants(best_lambda=chosen["best_lambda"])}
    names = list(dict.fromkeys([*ab.REFERENCE_VARIANTS, *chosen["finalists"]]))
    specs = [specs_by_name[n] for n in names]

    # 2025 needs only 2024 (prior-season fallback) and 2025; all factors are no-leak.
    lambdas = {s.ridge_lambda for s in specs if s.use_ridge}
    world = ab.load_world(bt.TRAIN_SEASONS, lambdas)
    main = ab.simulate_season(world, TEST_SEASON, specs, n_rosters=args.n_rosters, log_dir=_log_dir(args))
    robust = ab.simulate_season(
        world, TEST_SEASON, specs, n_rosters=args.n_rosters, pool_mode="prior_season", log_dir=None
    )
    ab.save_result(main, out)
    ab.save_result(robust, ab.results_path("test", TEST_SEASON, "prior_season"))
    print(f"\n2025 results for {names} written. Run the report stage next.")
    return 0


def stage_report(args) -> int:
    from research.ablation_report import write_report

    path = write_report()
    print(f"Wrote {path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("stage", choices=["parity", "tune", "robust-dev", "test", "report"])
    parser.add_argument("--n-rosters", type=int, default=bt.N_ROSTERS)
    parser.add_argument("--force", action="store_true", help="allow rerunning the 2025 test")
    parser.add_argument("--no-log", action="store_true", help="skip writing the per-player prediction log")
    args = parser.parse_args()
    return {
        "parity": stage_parity, "tune": stage_tune, "robust-dev": stage_robust_dev,
        "test": stage_test, "report": stage_report,
    }[args.stage](args)


if __name__ == "__main__":
    sys.exit(main())
