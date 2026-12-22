from __future__ import annotations

import os

import _no_real_email  # noqa: F401,E402  (prima di app.*)
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("NEXI_ENDPOINT", "https://example.test/nexi")
os.environ.setdefault("NEXI_SUCCESS_URL", "https://example.test/success")
os.environ.setdefault("NEXI_FAILURE_URL", "https://example.test/failure")
os.environ.setdefault("SESSION_SECRET", "test-wattlab-secret")

from app.wattlab_leaderboard import add_session, build_leaderboard, load_sessions  # noqa: E402

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
NAMES = {1: ("Ada", "Rossi"), 2: ("Bea", "Verdi")}


class LeaderboardTests(unittest.TestCase):
    def test_sums_per_member_and_sorts_by_distance(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            add_session(1, {"distanceM": 20000, "durationSecs": 3600, "workKj": 600, "maxPower": 700,
                            "bests": [{"windowSecs": 1200, "watts": 240}]}, root, NOW)
            add_session(1, {"distanceM": 10000, "durationSecs": 1800, "workKj": 300, "maxPower": 650,
                            "bests": [{"windowSecs": 1200, "watts": 255}, {"windowSecs": 60, "watts": 400}]}, root, NOW)
            add_session(2, {"distanceM": 45000, "durationSecs": 5400, "workKj": 900}, root, NOW)
            entries = build_leaderboard(load_sessions(root), NAMES, "month", NOW)
        self.assertEqual([e["memberId"] for e in entries], [2, 1])
        ada = entries[1]
        self.assertEqual((ada["sessions"], ada["distanceM"], ada["durationSecs"], ada["workKj"]), (2, 30000, 5400, 900))
        self.assertEqual((ada["maxPower"], ada["best20min"]), (700, 255))
        self.assertNotIn("maxPower", entries[0])
        self.assertEqual(entries[0]["firstName"], "Bea")

    def test_period_and_unknown_members_are_filtered(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            add_session(1, {"distanceM": 1000}, root, NOW - timedelta(days=10))
            add_session(1, {"distanceM": 2000}, root, NOW - timedelta(days=40))
            add_session(99, {"distanceM": 9000}, root, NOW)
            sessions = load_sessions(root)
        self.assertEqual(build_leaderboard(sessions, NAMES, "week", NOW), [])
        self.assertEqual(build_leaderboard(sessions, NAMES, "month", NOW)[0]["distanceM"], 1000)
        self.assertEqual(build_leaderboard(sessions, NAMES, "all", NOW)[0]["distanceM"], 3000)

    def test_dirty_input_is_cleaned(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            entry = add_session(
                1,
                {"title": "x" * 500, "distanceM": "abc", "durationSecs": -5, "workKj": float("nan"),
                 "maxPower": None, "bests": [{"windowSecs": 0, "watts": 1}, "boh", {"windowSecs": 5, "watts": "300"}]},
                root,
                NOW,
            )
            self.assertEqual(len(entry["title"]), 120)
            self.assertEqual((entry["distanceM"], entry["durationSecs"], entry["workKj"]), (0, 0, 0))
            self.assertIsNone(entry["maxPower"])
            self.assertEqual(entry["bests"], [{"windowSecs": 5.0, "watts": 300.0}])
            self.assertEqual(len(load_sessions(root)), 1)


if __name__ == "__main__":
    unittest.main()
