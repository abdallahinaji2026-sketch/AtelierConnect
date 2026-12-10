import unittest
from datetime import datetime, timedelta, timezone

import pandas as pd

import dash_data


class LatencySummaryTests(unittest.TestCase):
    def test_summarizes_only_valid_values_in_the_50_newest_events(self):
        start = datetime(2026, 12, 9, tzinfo=timezone.utc)
        values = [999, 1000] + list(range(1, 49)) + [-1, float("inf")]
        events = pd.DataFrame(
            [
                {
                    "ts": (start + timedelta(seconds=index)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "Latence (s)": value,
                }
                for index, value in enumerate(values)
            ]
        )

        result = dash_data.latency_summary(events)

        self.assertEqual(result["count"], 48)
        self.assertEqual(result["average"], 24.5)
        self.assertEqual(result["max"], 48.0)

    def test_empty_or_unmeasurable_events_have_no_latency_values(self):
        self.assertEqual(
            dash_data.latency_summary(pd.DataFrame()),
            {"count": 0, "average": None, "max": None},
        )
        events = pd.DataFrame({"Latence (s)": [float("nan")]})
        result = dash_data.latency_summary(events)
        self.assertEqual(result, {"count": 0, "average": None, "max": None})


class ToolLoanHistoryTests(unittest.TestCase):
    def test_returns_completed_and_active_history_for_selected_tool(self):
        movements = pd.DataFrame(
            [
                {
                    "mouvement_id": 1,
                    "article_id": 1,
                    "Outil": "Clé",
                    "user_id": 7,
                    "Utilisateur": "Alice",
                    "Heure": pd.Timestamp("2026-12-09T10:00:00Z").tz_convert(dash_data.LOCAL_TZ),
                    "Action": "sortie",
                },
                {
                    "mouvement_id": 2,
                    "article_id": 1,
                    "Outil": "Clé",
                    "user_id": 7,
                    "Utilisateur": "Alice",
                    "Heure": pd.Timestamp("2026-12-09T10:01:00Z").tz_convert(dash_data.LOCAL_TZ),
                    "Action": "retour",
                },
                {
                    "mouvement_id": 3,
                    "article_id": 1,
                    "Outil": "Clé",
                    "user_id": 8,
                    "Utilisateur": "Benoît",
                    "Heure": pd.Timestamp("2026-12-09T23:00:00Z").tz_convert(dash_data.LOCAL_TZ),
                    "Action": "sortie",
                },
                {
                    "mouvement_id": 4,
                    "article_id": 2,
                    "Outil": "Pince",
                    "user_id": 9,
                    "Utilisateur": "Camille",
                    "Heure": pd.Timestamp("2026-12-09T12:00:00Z").tz_convert(dash_data.LOCAL_TZ),
                    "Action": "sortie",
                },
            ]
        )
        now = pd.Timestamp("2026-12-10T00:00:00Z")

        history = dash_data.tool_loan_history(movements, "Clé", now=now)

        self.assertEqual(len(history), 2)
        self.assertEqual(history.iloc[0]["Utilisateur"], "Benoît")
        self.assertTrue(history.iloc[0]["En cours"])
        self.assertEqual(history.iloc[0]["Durée (s)"], 3600)
        self.assertEqual(history.iloc[1]["Utilisateur"], "Alice")
        self.assertFalse(history.iloc[1]["En cours"])
        self.assertEqual(history.iloc[1]["Durée (s)"], 60)


if __name__ == "__main__":
    unittest.main()
