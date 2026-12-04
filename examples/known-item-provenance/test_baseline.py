"""Acceptance controls for the synthetic known-item ranking proof."""

import unittest

from baseline import AIRPORT, CASES, TELESCOPE, evaluate, evaluate_case


class KnownItemBaselineTests(unittest.TestCase):
    def test_rank_distractor_miss_and_score(self):
        report = evaluate()
        direct, distractor, missing = report["cases"]
        self.assertEqual([r["relevant_rank"] for r in report["cases"]], [1, 2, None])
        self.assertEqual([r["reciprocal_rank"] for r in report["cases"]], [1.0, 0.5, 0.0])
        self.assertEqual(report["mean_reciprocal_rank_at_k"], 0.5)
        self.assertEqual(direct["ranked_items"][0]["item_key"], TELESCOPE.key)
        self.assertEqual(distractor["ranked_items"][1]["item_key"], AIRPORT.key)
        self.assertEqual(missing["retrieval_status"], "no_results")
        self.assertEqual(missing["ranked_items"], [])
        self.assertTrue(all(s["status"] == "completed" for s in missing["source_receipts"]))

    def test_duplicate_has_one_rank_and_both_native_sources(self):
        row = evaluate_case(*CASES[0])
        ranked = row["ranked_items"]
        matches = [r for r in ranked if r["item_key"] == TELESCOPE.key]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["sources"], ["fictional-archive", "fictional-index"])
        self.assertEqual(matches[0]["passage"], TELESCOPE.passage)
        self.assertEqual(row["supersearch_schema"], "supersearch.search.v1")

    def test_gold_label_changes_scoring_only(self):
        case, query, _ = CASES[0]
        original = evaluate_case(*CASES[0])
        changed_label = evaluate_case(case, query, "absent-test-key")
        self.assertEqual(changed_label["ranked_items"], original["ranked_items"])
        self.assertEqual(changed_label["reciprocal_rank"], 0.0)


if __name__ == "__main__":
    unittest.main()
