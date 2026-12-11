"""nDCG / precision / sign test in scripts/graded_eval.py, checked by hand."""

from __future__ import annotations

import importlib.util
import math
import sys
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "graded_eval", Path(__file__).resolve().parent.parent / "scripts" / "graded_eval.py"
)
ge = importlib.util.module_from_spec(_spec)
sys.modules["graded_eval"] = ge
_spec.loader.exec_module(ge)


class ScoreTests(unittest.TestCase):
    GRADES = {"a": 2, "b": 1, "c": 1, "d": 0, "e": None}

    def test_ideal_order_scores_one(self):
        s = ge.score_query(["a", "b", "c", "d"], self.GRADES, k=10)
        self.assertAlmostEqual(s["ndcg"], 1.0)
        self.assertAlmostEqual(s["p"], 0.3)  # 3 relevant of k=10, not of 4 returned

    def test_hand_computed_ndcg(self):
        # ranks: d(0) a(2) b(1) -> DCG = 3/log2(3) + 1/log2(4); IDCG = 3 + 1/log2(3) + 1/2
        s = ge.score_query(["d", "a", "b"], self.GRADES, k=3)
        dcg = 3 / math.log2(3) + 1 / 2
        idcg = 3 + 1 / math.log2(3) + 1 / 2
        self.assertAlmostEqual(s["ndcg"], dcg / idcg)

    def test_unjudged_counts_as_zero_and_lowers_judged(self):
        s = ge.score_query(["e", "x"], self.GRADES, k=2)
        self.assertEqual(s["ndcg"], 0.0)
        self.assertEqual(s["judged"], 0.0)  # "e" is in the pool but null; "x" is not in it

    def test_no_relevant_documents_is_zero_not_a_division_error(self):
        self.assertEqual(ge.score_query(["d"], {"d": 0}, k=10)["ndcg"], 0.0)


class SignTestTests(unittest.TestCase):
    def test_values(self):
        self.assertEqual(ge.sign_test(0, 0), 1.0)
        self.assertAlmostEqual(ge.sign_test(9, 2), 2 * sum(math.comb(11, i) for i in range(3)) / 2**11)
        self.assertAlmostEqual(ge.sign_test(5, 5), 1.0)


class ProvisionalTests(unittest.TestCase):
    def test_proposed_grade_marks_the_run_provisional(self):
        items = [
            {
                "kind": "k",
                "query": "q",
                "param": {"q": "q"},
                "candidates": [
                    {"arxiv_id": "a", "grade": 2, "by": "golden"},
                    {"arxiv_id": "b", "grade": 1, "by": "proposed"},
                ],
            }
        ]
        _, prov = ge.evaluate(items, lambda q, m: ["a"], ("vector",), 10)
        self.assertTrue(prov)
        items[0]["candidates"][1]["by"] = "confirmed"
        _, prov = ge.evaluate(items, lambda q, m: ["a"], ("vector",), 10)
        self.assertFalse(prov)


_spec2 = importlib.util.spec_from_file_location(
    "grade_eval", Path(__file__).resolve().parent.parent / "scripts" / "grade_eval.py"
)
gr = importlib.util.module_from_spec(_spec2)
sys.modules["grade_eval"] = gr
_spec2.loader.exec_module(gr)


class GradeToolTests(unittest.TestCase):
    def item(self):
        return {
            "candidates": [
                {"arxiv_id": "g", "grade": 2, "by": "golden"},
                {"arxiv_id": "a", "grade": 0, "by": "proposed"},
                {"arxiv_id": "b", "grade": 1, "by": "proposed"},
            ]
        }

    def test_edits_confirm_only_what_they_touch(self):
        it = self.item()
        self.assertEqual(gr.apply_edits(it, "1=1 9=2 x"), ["9=2", "x"])
        self.assertEqual((it["candidates"][1]["grade"], it["candidates"][1]["by"]), (1, "confirmed"))
        self.assertEqual(it["candidates"][2]["by"], "proposed")
        self.assertFalse(gr.is_confirmed(it))

    def test_accepting_confirms_the_rest_and_keeps_golden(self):
        it = self.item()
        gr.confirm(it)
        self.assertTrue(gr.is_confirmed(it))
        self.assertEqual(it["candidates"][0]["by"], "golden")
