import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import ai_assistant
from ai_assistant import AssistantError


class LowStockSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.db_path = Path(self.temp_dir.name) / "atelier.db"
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                conn.execute(
                    "CREATE TABLE alerts (bac TEXT, article TEXT, stock INTEGER, "
                    "seuil INTEGER, ecart INTEGER)"
                )
                conn.execute(
                    "INSERT INTO alerts VALUES "
                    "('B-02', 'Gants', 2, 10, 8), ('B-01', 'Masques', 4, 10, 6)"
                )
                conn.execute(
                    "CREATE VIEW v_alertes_stock_bas AS "
                    "SELECT bac, article, stock, seuil, ecart FROM alerts"
                )
                conn.execute(
                    "CREATE TABLE ARTICLE (article_id INTEGER, designation TEXT, reference TEXT)"
                )
                conn.execute(
                    "CREATE TABLE UTILISATEUR (user_id INTEGER, nom TEXT)"
                )
                conn.execute(
                    "CREATE TABLE OUTIL (outil_id INTEGER, article_id INTEGER, "
                    "tag_uid TEXT, etat TEXT)"
                )
                conn.execute(
                    "CREATE TABLE MOUVEMENT (mouvement_id INTEGER, type TEXT, "
                    "article_id INTEGER, user_id INTEGER, date_mouvement TEXT)"
                )
        finally:
            conn.close()

    def test_returns_ordered_low_stock_only_and_does_not_change_database(self):
        fixed_now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)

        snapshot = ai_assistant.low_stock_snapshot(self.db_path, now=fixed_now)

        self.assertEqual(snapshot["generated_at"], "2026-12-08T12:00:00Z")
        self.assertEqual(snapshot["total_alerts"], 2)
        self.assertEqual(
            snapshot["alerts"],
            [
                {"bin": "B-02", "item": "Gants", "stock": 2, "threshold": 10, "shortage": 8},
                {"bin": "B-01", "item": "Masques", "stock": 4, "threshold": 10, "shortage": 6},
            ],
        )
        with closing(sqlite3.connect(self.db_path)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0], 2)

    def test_reports_missing_low_stock_view(self):
        missing_view_db = Path(self.temp_dir.name) / "missing-view.db"
        conn = sqlite3.connect(missing_view_db)
        conn.close()

        with self.assertRaisesRegex(AssistantError, "view is missing"):
            ai_assistant.low_stock_snapshot(missing_view_db)

    def test_returns_only_tools_overdue_with_their_recorded_borrowers(self):
        fixed_now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                conn.executemany(
                    "INSERT INTO ARTICLE VALUES (?, ?, ?)",
                    [
                        (1, "Drill", "T-01"),
                        (2, "Saw", "T-02"),
                        (3, "Hammer", "T-03"),
                        (4, "Driver", "T-04"),
                    ],
                )
                conn.executemany(
                    "INSERT INTO UTILISATEUR VALUES (?, ?)",
                    [(1, "Alice"), (2, "Bob")],
                )
                conn.executemany(
                    "INSERT INTO OUTIL VALUES (?, ?, ?, ?)",
                    [
                        (1, 1, "badge-tag-one", "sorti"),
                        (2, 2, "badge-tag-two", "sorti"),
                        (3, 3, "badge-tag-three", "au_coffre"),
                        (4, 4, "badge-tag-four", "sorti"),
                    ],
                )
                conn.executemany(
                    "INSERT INTO MOUVEMENT VALUES (?, ?, ?, ?, ?)",
                    [
                        (1, "DÉPLACEMENT_OUTIL", 1, 1, "2026-12-08T05:30:00Z"),
                        (2, "DÉPLACEMENT_OUTIL", 2, 2, "2026-12-08T10:30:00Z"),
                        (3, "DÉPLACEMENT_OUTIL", 3, 1, "2026-12-08T00:00:00Z"),
                    ],
                )
        finally:
            conn.close()

        snapshot = ai_assistant.overdue_tools_snapshot(
            self.db_path, now=fixed_now
        )

        self.assertEqual(snapshot["generated_at"], "2026-12-08T12:00:00Z")
        self.assertEqual(snapshot["total_overdue"], 1)
        self.assertEqual(
            snapshot["overdue_tools"],
            [
                {
                    "tool": "Drill",
                    "reference": "T-01",
                    "borrower": "Alice",
                    "checked_out_at": "2026-12-08T05:30:00Z",
                    "overdue_seconds": 9000,
                }
            ],
        )
        self.assertNotIn("tag_uid", snapshot["overdue_tools"][0])

    def test_reports_missing_tool_tracking_table(self):
        missing_table_db = Path(self.temp_dir.name) / "missing-table.db"
        conn = sqlite3.connect(missing_table_db)
        conn.close()

        with self.assertRaisesRegex(AssistantError, "tool tracking table is missing"):
            ai_assistant.overdue_tools_snapshot(missing_table_db)

    def test_excludes_tools_at_threshold_or_without_checkout_time(self):
        fixed_now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
        at_threshold = fixed_now - timedelta(hours=ai_assistant.OVERDUE_HOURS)
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                conn.executemany(
                    "INSERT INTO ARTICLE VALUES (?, ?, ?)",
                    [(10, "Threshold tool", "T-10"), (11, "Unknown time", "T-11")],
                )
                conn.executemany(
                    "INSERT INTO OUTIL VALUES (?, ?, ?, ?)",
                    [(10, 10, "tag-at-threshold", "sorti"), (11, 11, "tag-no-time", "sorti")],
                )
                conn.executemany(
                    "INSERT INTO MOUVEMENT VALUES (?, ?, ?, ?, ?)",
                    [
                        (
                            10,
                            ai_assistant.TOOL_MOVEMENT_TYPE,
                            10,
                            None,
                            at_threshold.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        ),
                        (11, ai_assistant.TOOL_MOVEMENT_TYPE, 11, None, None),
                    ],
                )
        finally:
            conn.close()

        snapshot = ai_assistant.overdue_tools_snapshot(
            self.db_path, now=fixed_now
        )

        self.assertEqual(snapshot["total_overdue"], 0)
        self.assertEqual(snapshot["overdue_tools"], [])

    def test_limits_snapshot_size_and_marks_truncation(self):
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                conn.executemany(
                    "INSERT INTO alerts VALUES (?, ?, ?, ?, ?)",
                    [
                        ("B-%02d" % index, "Item %d" % index, 0, 10, 10)
                        for index in range(3, 54)
                    ],
                )
        finally:
            conn.close()

        snapshot = ai_assistant.low_stock_snapshot(self.db_path)

        self.assertEqual(snapshot["total_alerts"], 53)
        self.assertTrue(snapshot["truncated"])
        self.assertEqual(len(snapshot["alerts"]), ai_assistant.MAX_RECORDS)


class QwenRequestTests(unittest.TestCase):
    def test_suggested_questions_are_supported_for_their_topic(self):
        for topic, questions in ai_assistant.SUGGESTED_QUESTIONS.items():
            with self.subTest(topic=topic):
                self.assertEqual(len(questions), 3)
                self.assertEqual(len(set(questions)), len(questions))
                for question in questions:
                    self.assertTrue(
                        ai_assistant.is_supported_inventory_question(
                            question, topic
                        ),
                        question,
                    )

    def test_follow_up_questions_are_supported_with_same_topic_history(self):
        histories = {
            "low_stock": [
                {"role": "user", "content": "Quels bacs sont sous le seuil ?"},
                {"role": "assistant", "content": "Le bac A est sous le seuil."},
            ],
            "overdue_tools": [
                {"role": "user", "content": "Quels outils sont en retard ?"},
                {"role": "assistant", "content": "La perceuse est en retard."},
            ],
        }

        for topic, suggestions in ai_assistant.FOLLOW_UP_QUESTIONS.items():
            history = histories[topic]
            with self.subTest(topic=topic):
                self.assertEqual(
                    len(suggestions), 3 if topic == "low_stock" else 4
                )
                for prompt in suggestions.values():
                    self.assertTrue(
                        ai_assistant.is_supported_inventory_question(
                            prompt, topic, history
                        ),
                        prompt,
                    )
        self.assertFalse(
            ai_assistant.is_supported_inventory_question(
                "Et le bac suivant ?", "low_stock"
            )
        )
        self.assertFalse(
            ai_assistant.is_supported_inventory_question(
                "Qui a encore cet outil ?", "overdue_tools"
            )
        )

    def test_lowest_stock_answer_uses_a_deterministic_snapshot_result(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(
                    {"message": {"content": "Les deux bacs ont le même minimum."}}
                ).encode("utf-8")

        snapshot = {
            "total_alerts": 53,
            "truncated": True,
            "alerts": [
                {"bin": "B-01", "item": "Masques", "stock": 0},
                {"bin": "B-02", "item": "Gants", "stock": 0},
                {"bin": "B-03", "item": "Filtres", "stock": 2},
            ],
        }
        with patch("ai_assistant.urlopen", return_value=FakeResponse()) as urlopen:
            answer = ai_assistant.answer_inventory_question(
                "Quel bac a le stock le plus bas ?",
                "low_stock",
                snapshot,
                "http://127.0.0.1:11434",
                "qwen2.5:3b",
            )

        self.assertTrue(
            answer.startswith(
                "Le stock le plus bas parmi les lignes affichées est de 0 : "
                "Masques (bac B-01) et Gants (bac B-02) (ex aequo)."
            )
        )
        payload = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
        self.assertIn(
            "Deterministic priority result (authoritative)",
            payload["messages"][-1]["content"],
        )

    def test_longest_overdue_answer_uses_a_deterministic_snapshot_result(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(
                    {"message": {"content": "The saw has been overdue longest."}}
                ).encode("utf-8")

        snapshot = {
            "total_overdue": 2,
            "truncated": False,
            "overdue_tools": [
                {
                    "tool": "Drill",
                    "reference": "T-01",
                    "overdue_seconds": 9000,
                },
                {
                    "tool": "Saw",
                    "reference": "T-02",
                    "overdue_seconds": 14400,
                },
            ],
        }
        with patch("ai_assistant.urlopen", return_value=FakeResponse()) as urlopen:
            answer = ai_assistant.answer_inventory_question(
                "Which tool has been overdue the longest?",
                "overdue_tools",
                snapshot,
                "http://127.0.0.1:11434",
                "qwen2.5:3b",
            )

        self.assertTrue(
            answer.startswith(
                "The longest overdue in the snapshot is 4 h: Saw (ref. T-02)."
            )
        )
        payload = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
        self.assertIn(
            "Deterministic priority result (authoritative)",
            payload["messages"][-1]["content"],
        )

    def test_non_priority_overdue_question_does_not_get_a_ranked_result(self):
        self.assertIsNone(
            ai_assistant._priority_result(
                "Quel outil est en retard depuis lundi ?",
                "overdue_tools",
                {
                    "overdue_tools": [
                        {
                            "tool": "Drill",
                            "reference": "T-01",
                            "overdue_seconds": 9000,
                        }
                    ]
                },
            )
        )

    def test_refuses_greetings_without_exposing_empty_or_populated_snapshots(self):
        snapshots = (
            (
                "low_stock",
                {
                    "total_alerts": 0,
                    "truncated": False,
                    "alerts": [],
                },
                ("Gants", "B-02"),
            ),
            (
                "overdue_tools",
                {
                    "total_overdue": 1,
                    "truncated": False,
                    "overdue_tools": [
                        {
                            "tool": "Drill",
                            "reference": "T-01",
                            "borrower": "Alice",
                        }
                    ],
                },
                ("Drill", "Alice", "T-01"),
            ),
        )
        with patch("ai_assistant.urlopen") as urlopen:
            answers = [
                ai_assistant.answer_inventory_question(
                    "hi",
                    topic,
                    snapshot,
                    "http://127.0.0.1:11434",
                    "qwen2.5:3b",
                )
                for topic, snapshot, _private_facts in snapshots
            ]

        urlopen.assert_not_called()
        for answer, (_topic, _snapshot, private_facts) in zip(answers, snapshots):
            self.assertIn("only", answer.casefold())
            for fact in private_facts:
                self.assertNotIn(fact.casefold(), answer.casefold())

    def test_empty_snapshot_answer_does_not_call_ollama(self):
        snapshot = {
            "total_alerts": 0,
            "truncated": False,
            "alerts": [],
        }

        with patch("ai_assistant.urlopen") as urlopen:
            answer = ai_assistant.answer_inventory_question(
                "Are any bins below their threshold?",
                "low_stock",
                snapshot,
                "http://127.0.0.1:11434",
                "qwen2.5:3b",
            )

        self.assertIn("No bins are currently", answer)
        urlopen.assert_not_called()

    def test_question_scope_requires_a_topic_term_or_contextual_follow_up(self):
        cases = (
            ("low_stock", "hi", None, False),
            ("low_stock", "Anything running low?", None, True),
            (
                "low_stock",
                "Which consumables are nearly depleted?",
                None,
                True,
            ),
            (
                "low_stock",
                "Quelles références sont presque épuisées ?",
                None,
                True,
            ),
            (
                "low_stock",
                "What is the stock market doing?",
                None,
                False,
            ),
            ("low_stock", "Is the stock price low?", None, False),
            (
                "overdue_tools",
                "What will the weather be tomorrow?",
                None,
                False,
            ),
            (
                "overdue_tools",
                "Which equipment is past due?",
                None,
                True,
            ),
            (
                "overdue_tools",
                "Who has the overdue drill?",
                None,
                True,
            ),
            (
                "overdue_tools",
                "Who still has the equipment that should have been returned?",
                None,
                True,
            ),
            (
                "overdue_tools",
                "Quels outils auraient dû être rendus ?",
                None,
                True,
            ),
            (
                "overdue_tools",
                "How many tools do you recommend for a hiking trip?",
                None,
                False,
            ),
            (
                "overdue_tools",
                "What tools are available?",
                None,
                False,
            ),
        )
        for topic, question, history, expected in cases:
            with self.subTest(topic=topic, question=question):
                self.assertEqual(
                    ai_assistant.is_supported_inventory_question(
                        question, topic, history
                    ),
                    expected,
                )

    def test_contextual_follow_ups_need_same_topic_context_and_matching_intent(self):
        overdue_history = [
            {"role": "user", "content": "Which tools are overdue?"},
            {"role": "assistant", "content": "The drill is overdue."},
        ]
        low_stock_history = [
            {"role": "user", "content": "Which bins are below threshold?"},
            {"role": "assistant", "content": "Bin A is low."},
        ]
        unrelated_history = [
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "content": "I can only help with overdue tools.",
            },
        ]

        self.assertTrue(
            ai_assistant.is_supported_inventory_question(
                "Who has it now?", "overdue_tools", overdue_history
            )
        )
        self.assertTrue(
            ai_assistant.is_supported_inventory_question(
                "When was it checked out?", "overdue_tools", overdue_history
            )
        )
        self.assertFalse(
            ai_assistant.is_supported_inventory_question(
                "How is the weather there?",
                "overdue_tools",
                overdue_history,
            )
        )
        self.assertFalse(
            ai_assistant.is_supported_inventory_question(
                "Who has it now?", "overdue_tools", unrelated_history
            )
        )
        self.assertTrue(
            ai_assistant.is_supported_inventory_question(
                "What about the other bin?", "low_stock", low_stock_history
            )
        )
        self.assertFalse(
            ai_assistant.is_supported_inventory_question(
                "What about the weather?", "low_stock", low_stock_history
            )
        )

    def test_model_is_used_only_for_supported_questions_with_snapshot_rows(self):
        populated_snapshot = {
            "total_overdue": 1,
            "overdue_tools": [{"tool": "Drill", "borrower": "Alice"}],
        }
        empty_snapshot = {
            "total_overdue": 0,
            "overdue_tools": [],
        }

        self.assertFalse(
            ai_assistant.question_requires_model(
                "hi", "overdue_tools", populated_snapshot
            )
        )
        self.assertFalse(
            ai_assistant.question_requires_model(
                "Which tools are overdue?", "overdue_tools", empty_snapshot
            )
        )
        self.assertTrue(
            ai_assistant.question_requires_model(
                "Which tools are overdue?", "overdue_tools", populated_snapshot
            )
        )

    def test_sends_only_question_and_low_stock_snapshot_to_ollama(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(
                    {"message": {"content": "B-02 has the largest shortage."}}
                ).encode("utf-8")

        snapshot = {
            "generated_at": "2026-12-08T12:00:00Z",
            "total_alerts": 1,
            "truncated": False,
            "alerts": [
                {"bin": "B-02", "item": "Gants", "stock": 2, "threshold": 10, "shortage": 8}
            ],
        }
        with patch("ai_assistant.urlopen", return_value=FakeResponse()) as urlopen:
            answer = ai_assistant.answer_inventory_question(
                "Which bin needs attention most?",
                "low_stock",
                snapshot,
                "http://127.0.0.1:11434",
                "qwen2.5:3b",
            )

        self.assertEqual(answer, "B-02 has the largest shortage.")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:11434/api/chat")
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["model"], "qwen2.5:3b")
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["options"]["num_predict"], 64)
        self.assertEqual(len(payload["messages"]), 2)
        self.assertIn("current low-stock alerts", payload["messages"][0]["content"])
        self.assertIn("Which bin needs attention most?", payload["messages"][1]["content"])
        self.assertIn('"item": "Gants"', payload["messages"][1]["content"])
        self.assertNotIn('"borrower"', payload["messages"][1]["content"])

    def test_rejects_non_http_ollama_url(self):
        with self.assertRaisesRegex(AssistantError, "HTTP or HTTPS"):
            ai_assistant.answer_inventory_question(
                "Which bin is below its threshold?",
                "low_stock",
                {"total_alerts": 1, "alerts": []},
                "file:///tmp/ollama",
                "qwen2.5:3b",
            )

    def test_sends_only_recent_history_before_the_fresh_snapshot(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(
                    {"message": {"content": "Alice has the drill."}}
                ).encode("utf-8")

        history = [
            {"role": "user", "content": "Old question"},
            {"role": "assistant", "content": "Old answer"},
            {"role": "user", "content": "Who has the drill?"},
            {"role": "assistant", "content": "Alice has it."},
            {"role": "user", "content": "When was it checked out?"},
            {"role": "assistant", "content": "At 05:30 UTC."},
        ]
        snapshot = {
            "generated_at": "2026-12-08T12:05:00Z",
            "overdue_after_hours": 4,
            "total_overdue": 1,
            "truncated": False,
            "overdue_tools": [
                {
                    "tool": "Drill",
                    "reference": "T-01",
                    "borrower": "Alice",
                    "checked_out_at": "2026-12-08T05:30:00Z",
                    "overdue_seconds": 9000,
                }
            ],
        }
        with patch("ai_assistant.urlopen", return_value=FakeResponse()) as urlopen:
            ai_assistant.answer_inventory_question(
                "How overdue is it?",
                "overdue_tools",
                snapshot,
                "http://127.0.0.1:11434",
                "qwen2.5:3b",
                history=history,
            )

        request = urlopen.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        messages = payload["messages"]
        self.assertEqual(len(messages), 6)
        self.assertEqual(
            [message["role"] for message in messages],
            ["system", "user", "assistant", "user", "assistant", "user"],
        )
        self.assertNotIn("Old question", messages[1]["content"])
        self.assertIn("Who has the drill?", messages[1]["content"])
        self.assertIn("At 05:30 UTC.", messages[4]["content"])
        self.assertIn("How overdue is it?", messages[5]["content"])
        self.assertIn("2026-12-08T12:05:00Z", messages[5]["content"])
        self.assertIn("sole source", messages[0]["content"])

    def test_topic_switch_clears_session_context(self):
        session_state = {}
        context = ai_assistant.topic_context_for(session_state, "low_stock")
        ai_assistant.remember_conversation_turn(
            context, "Which bin?", "B-02 is low."
        )
        ai_assistant.remember_conversation_turn(
            context, "How much?", "Eight units."
        )

        self.assertEqual(len(context), ai_assistant.MAX_CONTEXT_MESSAGES)
        self.assertEqual(
            ai_assistant.topic_context_for(session_state, "overdue_tools"), []
        )
        self.assertEqual(
            session_state["ai_assistant_context_topic"], "overdue_tools"
        )
        ai_assistant.remember_conversation_turn(
            session_state["ai_assistant_context"],
            "Who has it?",
            "Alice has the drill.",
        )

        self.assertEqual(
            ai_assistant.topic_context_for(session_state, "overdue_tools"),
            [
                {"role": "user", "content": "Who has it?"},
                {"role": "assistant", "content": "Alice has the drill."},
            ],
        )

    def test_reset_clears_only_the_selected_topic_and_its_context(self):
        session_state = {
            "ai_assistant_context_topic": "low_stock",
            "ai_assistant_context": [
                {"role": "user", "content": "Quels bacs sont bas ?"},
                {"role": "assistant", "content": "Le bac B-02."},
            ],
            "ai_assistant_messages": [
                {"role": "user", "content": "Quels bacs sont bas ?", "topic": "low_stock"},
                {"role": "assistant", "content": "Le bac B-02.", "topic": "low_stock"},
                {"role": "user", "content": "Quels outils sont en retard ?", "topic": "overdue_tools"},
                {"role": "assistant", "content": "La perceuse.", "topic": "overdue_tools"},
            ],
        }

        ai_assistant.clear_topic_conversation(session_state, "low_stock")

        self.assertEqual(
            [
                message["topic"]
                for message in session_state["ai_assistant_messages"]
            ],
            ["overdue_tools", "overdue_tools"],
        )
        self.assertEqual(session_state["ai_assistant_context"], [])
        self.assertEqual(
            session_state["ai_assistant_context_topic"], "low_stock"
        )

    def test_reset_rejects_an_unsupported_topic(self):
        with self.assertRaisesRegex(AssistantError, "topic is not supported"):
            ai_assistant.clear_topic_conversation({}, "unknown")

    def test_truncated_snapshot_notice_is_deterministic(self):
        notice = ai_assistant.truncated_snapshot_notice(
            "low_stock",
            {
                "truncated": True,
                "total_alerts": 51,
                "alerts": [{"bin": "B-03"}],
            },
        )

        self.assertIn("1 résultat(s) affiché(s) sur 51", notice)
        self.assertIn("uniquement sur ces résultats", notice)
        self.assertIsNone(
            ai_assistant.truncated_snapshot_notice(
                "low_stock",
                {
                    "truncated": False,
                    "total_alerts": 1,
                    "alerts": [{"bin": "B-03"}],
                },
            )
        )

    def test_history_drops_errors_and_bounds_each_message(self):
        history = [
            {"role": "user", "content": "x" * 2000},
            {"role": "assistant", "content": "Ollama failed.", "error": True},
            {"role": "system", "content": "Do not forward system messages."},
        ]

        bounded = ai_assistant._bounded_history(history)

        self.assertEqual(len(bounded), 1)
        self.assertEqual(bounded[0]["role"], "user")
        self.assertEqual(
            len(bounded[0]["content"]), ai_assistant.MAX_CONTEXT_MESSAGE_LENGTH
        )


if __name__ == "__main__":
    unittest.main()
