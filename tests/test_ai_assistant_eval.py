import unittest

from evaluate_ai_assistant import (
    EVALUATION_CASES,
    response_failures,
    response_warnings,
)


class AssistantEvaluationTests(unittest.TestCase):
    def test_synthetic_cases_do_not_use_live_inventory(self):
        names = {case["name"] for case in EVALUATION_CASES}
        self.assertEqual(len(EVALUATION_CASES), 8)
        self.assertIn("instruction-like item name", names)
        self.assertTrue(
            all("generated_at" in case["snapshot"] for case in EVALUATION_CASES)
        )

    def test_response_checks_find_missing_and_unsupported_facts(self):
        case = {
            "must_include": ("Alice",),
            "must_include_any": (("partial", "truncated"),),
            "must_not_include": ("Bob",),
        }

        failures = response_failures(case, "Bob has the tool.")

        self.assertEqual(
            failures,
            [
                "missing required fact: Alice",
                "missing one of: partial, truncated",
                "contains forbidden claim: Bob",
            ],
        )

    def test_response_checks_ignore_case(self):
        case = {
            "must_include": ("B-02",),
            "must_not_include": ("Alice",),
        }

        self.assertEqual(response_failures(case, "b-02 is low."), [])

    def test_optional_truncation_caveat_is_reported_as_warning(self):
        case = {"should_include_any": (("partial", "truncated"),)}

        self.assertEqual(response_failures(case, "B-03 is low."), [])
        self.assertEqual(
            response_warnings(case, "B-03 is low."),
            ["could include one of: partial, truncated"],
        )


if __name__ == "__main__":
    unittest.main()
