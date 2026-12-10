import unittest

from ai_feedback import new_feedback_totals, record_assistant_feedback


class AssistantFeedbackTests(unittest.TestCase):
    def test_records_only_a_category_total_for_an_assistant_response(self):
        response = {
            "id": "answer-1",
            "role": "assistant",
            "content": "The answer text remains in the existing session transcript.",
        }
        messages = [response]
        totals = new_feedback_totals()

        recorded = record_assistant_feedback(
            messages, totals, "answer-1", "Fait incorrect"
        )

        self.assertTrue(recorded)
        self.assertEqual(totals["incorrect_fact"], 1)
        self.assertEqual(sum(totals.values()), 1)
        self.assertTrue(response["feedback_submitted"])
        self.assertNotIn("feedback_category", response)
        self.assertEqual(
            response["content"],
            "The answer text remains in the existing session transcript.",
        )

    def test_rejects_an_unrecognized_choice_without_changing_totals(self):
        messages = [{"id": "answer-1", "role": "assistant", "content": "Answer"}]
        totals = new_feedback_totals()

        with self.assertRaisesRegex(ValueError, "Choisissez un avis"):
            record_assistant_feedback(messages, totals, "answer-1", "Free text")

        self.assertEqual(sum(totals.values()), 0)
        self.assertNotIn("feedback_submitted", messages[0])

    def test_prevents_duplicate_feedback_and_ignores_non_assistant_messages(self):
        messages = [
            {"id": "question-1", "role": "user", "content": "Question"},
            {
                "id": "error-1",
                "role": "assistant",
                "content": "Assistant error",
                "error": True,
            },
            {"id": "answer-1", "role": "assistant", "content": "Answer"},
        ]
        totals = new_feedback_totals()

        self.assertFalse(
            record_assistant_feedback(
                messages, totals, "question-1", "Réponse utile"
            )
        )
        self.assertFalse(
            record_assistant_feedback(
                messages, totals, "error-1", "Réponse utile"
            )
        )
        self.assertTrue(
            record_assistant_feedback(
                messages, totals, "answer-1", "Réponse utile"
            )
        )
        self.assertFalse(
            record_assistant_feedback(
                messages, totals, "answer-1", "Fait incorrect"
            )
        )
        self.assertEqual(totals["helpful"], 1)
        self.assertEqual(sum(totals.values()), 1)


if __name__ == "__main__":
    unittest.main()
