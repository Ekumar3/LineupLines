"""Tests for scripts/publish_to_s3.py: the scheduled-refresh entry point.

Covers the off-season exit path, the failure path (nothing uploaded when the
refresh fails), and the run summary. No AWS or Sleeper calls are made.
"""

import sys
from unittest.mock import MagicMock, patch

import pytest

from scripts import publish_to_s3 as pub


def _run_main(argv):
    with patch.object(sys, "argv", ["publish_to_s3.py", *argv]):
        return pub.main()


class TestRegularSeasonActive:
    def test_regular_season_is_active(self):
        assert pub.regular_season_active({"season_type": "regular", "week": 5}) is True

    @pytest.mark.parametrize("season_type", ["off", "pre", "post"])
    def test_other_phases_are_inactive(self, season_type):
        assert pub.regular_season_active({"season_type": season_type}) is False

    def test_unknown_state_does_not_skip(self):
        # Sleeper unreachable: proceed so a real failure is loud, not silent.
        assert pub.regular_season_active(None) is True


class TestMainExitPaths:
    @pytest.fixture
    def sleeper(self):
        with patch("src.data_sources.sleeper_client.SleeperClient") as cls:
            yield cls.return_value

    def test_offseason_exits_zero_without_refresh_or_upload(self, sleeper):
        sleeper.get_nfl_state.return_value = {"season_type": "off", "season": "2026", "week": 1}
        with patch("scripts.recommend.ensure_data_current") as refresh, \
                patch.object(pub, "upload_all") as upload:
            code = _run_main(["--bucket", "b", "--refresh"])
        assert code == 0
        refresh.assert_not_called()
        upload.assert_not_called()

    def test_refresh_failure_exits_nonzero_and_uploads_nothing(self, sleeper):
        sleeper.get_nfl_state.return_value = {"season_type": "regular", "season": "2026", "week": 5}
        with patch("scripts.recommend._resolve_current_week", return_value=(2026, 5)), \
                patch("scripts.recommend.ensure_data_current", return_value=False), \
                patch.object(pub, "build_uploads") as build, \
                patch.object(pub, "upload_all") as upload:
            code = _run_main(["--bucket", "b", "--refresh", "--formats", "ppr"])
        assert code == 1
        build.assert_not_called()
        upload.assert_not_called()

    def test_explicit_week_skips_season_check(self, sleeper):
        with patch("scripts.recommend.ensure_data_current", return_value=False):
            code = _run_main(["--bucket", "b", "--refresh", "--season", "2026", "--week", "5"])
        sleeper.get_nfl_state.assert_not_called()
        assert code == 1


class TestBuildSummary:
    def test_with_odds(self):
        uploads = [
            pub.Upload("odds/implied_totals_2026_wk05.parquet", b"x" * 2048, "odds week 5"),
            pub.Upload("projections/2026_wk05_ppr.parquet", b"y" * 1024, "projection ppr (10 players)"),
        ]
        text = pub.build_summary(2026, 5, "bucket", uploads)
        assert "week 5" in text
        assert "live Vegas lines were included" in text
        assert "MISSING" not in text

    def test_without_odds_flags_it(self):
        uploads = [pub.Upload("projections/2026_wk05_ppr.parquet", b"y", "projection ppr")]
        text = pub.build_summary(2026, 5, "bucket", uploads)
        assert "Odds: MISSING" in text

    def test_step_summary_written_only_in_actions(self, tmp_path, monkeypatch):
        target = tmp_path / "summary.md"
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(target))
        pub.write_step_summary("hello\n")
        assert target.read_text() == "hello\n"

        monkeypatch.delenv("GITHUB_STEP_SUMMARY")
        pub.write_step_summary("ignored")  # must not raise
