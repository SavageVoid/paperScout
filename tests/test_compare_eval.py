"""The paired eval harness: pairing, flip counting, McNemar, and the refusals.

A comparison tool that pairs the wrong rows, or compares runs over different
golden sets, produces numbers that look exactly like real ones. These tests pin
the parts that decide whether the output means anything.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import pathlib
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

_SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", _SCRIPTS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cmp = _load("compare_eval")
ev = _load("day8_eval")


def r(query, rank, *, kind="phrase", mode="vector", ids=None, expect="p"):
    return {
        "kind": kind,
        "mode": mode,
        "query": query,
        "expect": [expect],
        "rank": rank,
        "rr": (1 / rank) if rank else 0.0,
        "ids": ids if ids is not None else [f"{query}-{rank}"],
    }


class McNemarTests(unittest.TestCase):
    def test_no_discordant_pairs_is_no_evidence(self):
        self.assertEqual(cmp.mcnemar_exact(0, 0), 1.0)

    def test_four_to_zero_is_not_significant(self):
        # 2 * (1/2)^4: four flips all one way still cannot clear 0.05
        self.assertAlmostEqual(cmp.mcnemar_exact(4, 0), 0.125)

    def test_symmetric_in_direction(self):
        self.assertEqual(cmp.mcnemar_exact(9, 2), cmp.mcnemar_exact(2, 9))

    def test_nine_to_two_matches_the_binomial(self):
        # 2 * P(X <= 2 | n=11, 1/2) = 2 * (1 + 11 + 55) / 2048
        self.assertAlmostEqual(cmp.mcnemar_exact(9, 2), 134 / 2048)

    def test_balanced_flips_cap_at_one(self):
        self.assertEqual(cmp.mcnemar_exact(5, 5), 1.0)


class FlipTableTests(unittest.TestCase):
    def test_cells_are_counted_per_query(self):
        a = [r("q1", 1), r("q2", 3), r("q3", 0), r("q4", 0), r("q5", 12)]
        b = [r("q1", 2), r("q2", 0), r("q3", 5), r("q4", 0), r("q5", 4)]
        g = cmp.compare(a, b)["groups"][("phrase", "vector")]
        self.assertEqual((g["both"], g["a_only"], g["b_only"], g["neither"]), (1, 1, 2, 1))
        self.assertEqual(g["n"], 5)

    def test_rank_beyond_k_counts_as_missed(self):
        g = cmp.compare([r("q", 11)], [r("q", 10)], k=10)["groups"][("phrase", "vector")]
        self.assertEqual(g["b_only"], 1)

    def test_hit1_metric_only_counts_rank_one(self):
        g = cmp.compare([r("q", 1)], [r("q", 2)], metric="hit1")["groups"][("phrase", "vector")]
        self.assertEqual(g["a_only"], 1)

    def test_flips_record_both_ranks(self):
        g = cmp.compare([r("q", 3)], [r("q", 0)])["groups"][("phrase", "vector")]
        self.assertEqual(
            g["flips"], [{"cell": "a_only", "query": "q", "expect": "p", "rank_a": 3, "rank_b": 0}]
        )


class PairingTests(unittest.TestCase):
    def test_kinds_and_modes_are_separate_groups(self):
        a = [r("q", 1, kind="title", mode="keyword"), r("q", 1, kind="title", mode="vector")]
        groups = cmp.compare(a, a)["groups"]
        self.assertEqual(set(groups), {("title", "keyword"), ("title", "vector")})

    def test_rows_missing_from_one_run_are_reported_not_paired(self):
        res = cmp.compare([r("q1", 1), r("q2", 1)], [r("q1", 1)])
        self.assertEqual((res["unpaired_a"], res["unpaired_b"]), (1, 0))
        self.assertEqual(res["groups"][("phrase", "vector")]["n"], 1)

    def test_repeated_queries_are_not_collapsed(self):
        a = [r("q", 1), r("q", 0)]
        b = [r("q", 0), r("q", 0)]
        g = cmp.compare(a, b)["groups"][("phrase", "vector")]
        self.assertEqual((g["n"], g["a_only"], g["neither"]), (2, 1, 1))

    def test_cross_mode_pairs_on_the_query(self):
        rows = [
            r("q1", 5, mode="vector"),
            r("q1", 0, mode="hybrid"),
            r("q2", 0, mode="vector"),
            r("q2", 2, mode="hybrid"),
        ]
        groups = cmp.compare(rows, rows, mode_a="vector", mode_b="hybrid")["groups"]
        g = groups[("phrase", "vector vs hybrid")]
        self.assertEqual((g["a_only"], g["b_only"]), (1, 1))

    def test_one_sided_mode_is_refused(self):
        with self.assertRaises(ValueError):
            cmp.compare([], [], mode_a="vector")


class ComparabilityTests(unittest.TestCase):
    def test_different_golden_sets_are_fatal(self):
        fatal, _ = cmp.comparability({"golden_sha256": "a", "k": 10}, {"golden_sha256": "b", "k": 10})
        self.assertTrue(fatal)

    def test_corpus_drift_is_a_warning_only(self):
        fatal, warn = cmp.comparability(
            {"golden_sha256": "a", "k": 10, "n_meta": 8937}, {"golden_sha256": "a", "k": 10, "n_meta": 15485}
        )
        self.assertEqual(fatal, [])
        self.assertTrue(any("n_meta" in w for w in warn))

    def test_identical_lists_raise_the_no_treatment_warning(self):
        rows = [r("q1", 1), r("q2", 0)]
        res = cmp.compare(rows, rows)
        text = cmp.render(
            res, {}, {}, metric="found", k=10, show=0, names=("a", "b"), warnings=[], a_rows=rows, b_rows=rows
        )
        self.assertIn("never reached the system", text)

    def test_differing_lists_do_not_raise_it(self):
        a, b = [r("q", 3, ids=["x", "y"])], [r("q", 3, ids=["y", "x"])]
        text = cmp.render(
            cmp.compare(a, b),
            {},
            {},
            metric="found",
            k=10,
            show=0,
            names=("a", "b"),
            warnings=[],
            a_rows=a,
            b_rows=b,
        )
        self.assertNotIn("never reached the system", text)


class MainTests(unittest.TestCase):
    def write(self, folder, name, header, rows):
        path = pathlib.Path(folder) / name
        path.write_text(json.dumps({**header, "rows": rows}), encoding="utf-8")
        return str(path)

    def test_end_to_end_report_and_exit_codes(self):
        h = {"golden_sha256": "g", "k": 10}
        with tempfile.TemporaryDirectory() as d:
            a = self.write(d, "a.json", h, [r("q1", 1), r("q2", 4)])
            b = self.write(d, "b.json", h, [r("q1", 1), r("q2", 0)])
            other = self.write(d, "c.json", {**h, "golden_sha256": "x"}, [r("q1", 1)])
            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(cmp.main([a, b, "--show", "5"]), 0)
            self.assertIn("| phrase | vector | 2 | 1 | **1** | **0** | 0 |", out.getvalue())
            with redirect_stderr(StringIO()):
                self.assertEqual(cmp.main([a, other]), 2)


class EvalRowTests(unittest.TestCase):
    def test_prefix_echo_is_read_from_the_response(self):
        self.assertIs(ev.prefix_applied({"query_prefix": {"applied": False}}), False)
        self.assertIsNone(ev.prefix_applied({"query_prefix": "Represent this"}))
        self.assertIsNone(ev.prefix_applied({}))

    def test_mode_override_leaves_author_alone(self):
        self.assertEqual(ev.modes_for("phrase", ("hybrid",)), ("hybrid",))
        self.assertEqual(ev.modes_for("author", ("hybrid",)), ("author",))
        self.assertEqual(ev.modes_for("title", None), ("keyword", "vector"))


class V1ContractTests(unittest.TestCase):
    """day8_eval.py reads the pinned /v1 API, and a malformed response is an error,
    never a miss: a miss would read as a retrieval regression."""

    def test_queries_go_to_v1(self):
        url = ev.build_url("http://h:1/", {"query": "sparse attention"}, "vector", 10)
        self.assertTrue(url.startswith("http://h:1/v1/search?"), url)
        url = ev.build_url("http://h:1", {"query": "Ada Lovelace"}, "author", 10)
        self.assertTrue(url.startswith("http://h:1/v1/search?"), url)
        self.assertIn("author=Ada", url)
        self.assertNotIn("mode=", url)

    def test_result_ids_in_rank_order(self):
        payload = {"results": [{"arxiv_id": "a"}, {"arxiv_id": "b"}]}
        self.assertEqual(ev.result_ids(payload), ["a", "b"])
        self.assertEqual(ev.result_ids({"results": []}), [])

    def test_old_or_renamed_shapes_are_contract_errors(self):
        for payload in (
            {"hits": [{"arxiv_id": "a"}]},  # the list under another key
            {"results": [{"id": "a"}]},  # the id under another key
            {"results": [{"arxiv_id": ""}]},
            {"results": "a"},
            [],
        ):
            with self.subTest(payload=payload), self.assertRaises(ev.ContractError):
                ev.result_ids(payload)

    def test_contract_error_is_counted_as_an_error_not_scored(self):
        responses = iter([({}, 1.0), ({"hits": [{"arxiv_id": "p"}]}, 2.0)])
        original = ev.fetch
        ev.fetch = lambda url, timeout: next(responses)
        try:
            out = ev.run(
                [{"kind": "phrase", "query": "q", "expect": ["p"]}],
                "http://h",
                10,
                1.0,
                modes=("vector",),
            )
        finally:
            ev.fetch = original
        self.assertEqual(out["rows"], [])
        self.assertEqual(len(out["errors"]), 1)
        self.assertIn("results", out["errors"][0])


class WriteReportTests(unittest.TestCase):
    def test_new_file_is_written_whole_with_markers(self):
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "new.md"
            ev.write_report(out, "TABLE\n")
            text = out.read_text(encoding="utf-8")
            self.assertIn(ev.BEGIN_MARK + "\nTABLE\n" + ev.END_MARK, text)

    def test_only_the_block_is_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "EVAL.md"
            out.write_text(f"intro\n{ev.BEGIN_MARK}\nold\n{ev.END_MARK}\nanalysis\n", encoding="utf-8")
            ev.write_report(out, "new\n")
            self.assertEqual(
                out.read_text(encoding="utf-8"), f"intro\n{ev.BEGIN_MARK}\nnew\n{ev.END_MARK}\nanalysis\n"
            )

    def test_existing_file_without_markers_is_refused_and_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "EVAL.md"
            out.write_text("hand-written analysis\n", encoding="utf-8")
            with self.assertRaises(SystemExit):
                ev.write_report(out, "new\n")
            self.assertEqual(out.read_text(encoding="utf-8"), "hand-written analysis\n")


if __name__ == "__main__":
    unittest.main()


class RegressionGateTests(unittest.TestCase):
    """--fail-on-regression: 0 pass, 1 significant loss, 2 not comparable."""

    HEADER = {"golden_sha256": "g", "k": 10, "n_meta": 4160, "n_vectors": 4160, "model_fingerprint": "fp"}

    def gate(self, a_rows, b_rows, *, a_extra=None, b_extra=None, extra_args=()):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for name, rows, extra in (("a", a_rows, a_extra), ("b", b_rows, b_extra)):
                path = pathlib.Path(tmp) / f"{name}.json"
                path.write_text(json.dumps({**self.HEADER, **(extra or {}), "rows": rows}), encoding="utf-8")
                paths.append(str(path))
            out = StringIO()
            with redirect_stdout(out), redirect_stderr(StringIO()):
                code = cmp.main([*paths, "--fail-on-regression", "--show", "0", *extra_args])
            return code, out.getvalue()

    @staticmethod
    def runs(lost, gained, same=10):
        """Baseline A and candidate B over the same queries."""
        a = [r(f"lost{i}", 1) for i in range(lost)] + [r(f"gain{i}", 0) for i in range(gained)]
        b = [r(f"lost{i}", 0) for i in range(lost)] + [r(f"gain{i}", 2) for i in range(gained)]
        a += [r(f"same{i}", 1) for i in range(same)]
        b += [r(f"same{i}", 1) for i in range(same)]
        return a, b

    def test_identical_runs_pass(self):
        a, _ = self.runs(0, 0)
        code, out = self.gate(a, a)
        self.assertEqual(code, 0)
        self.assertIn("regression gate: pass", out)

    def test_significant_loss_fails_and_lists_the_lost_queries(self):
        a, b = self.runs(lost=9, gained=0)  # p = 2 / 2^9 ~ 0.004
        code, out = self.gate(a, b)
        self.assertEqual(code, 1)
        self.assertIn("REGRESSION", out)
        self.assertIn("lost: lost0", out)

    def test_loss_that_is_not_significant_passes(self):
        a, b = self.runs(lost=7, gained=1)  # p = 0.070, the demo's prefix-off result
        self.assertEqual(self.gate(a, b)[0], 0)

    def test_a_significant_gain_is_not_a_regression(self):
        a, b = self.runs(lost=0, gained=9)
        self.assertEqual(self.gate(a, b)[0], 0)

    def test_alpha_is_configurable(self):
        a, b = self.runs(lost=7, gained=1)
        self.assertEqual(self.gate(a, b, extra_args=("--alpha", "0.1"))[0], 1)

    def test_a_different_corpus_is_not_comparable(self):
        a, b = self.runs(0, 0)
        self.assertEqual(self.gate(a, b, b_extra={"n_vectors": 26372})[0], 2)

    def test_a_different_model_is_not_comparable(self):
        a, b = self.runs(0, 0)
        self.assertEqual(self.gate(a, b, b_extra={"model_fingerprint": "other"})[0], 2)

    def test_request_errors_are_not_comparable(self):
        a, b = self.runs(0, 0)
        self.assertEqual(self.gate(a, b, b_extra={"errors": ["vector: q -> timeout"]})[0], 2)

    def test_missing_rows_are_not_comparable(self):
        a, b = self.runs(0, 0)
        self.assertEqual(self.gate(a, b[:-1])[0], 2)

    def test_without_the_flag_a_corpus_difference_is_only_a_warning(self):
        a, b = self.runs(lost=9, gained=0)
        with tempfile.TemporaryDirectory() as tmp:
            pa, pb = pathlib.Path(tmp) / "a.json", pathlib.Path(tmp) / "b.json"
            pa.write_text(json.dumps({**self.HEADER, "rows": a}), encoding="utf-8")
            pb.write_text(json.dumps({**self.HEADER, "n_vectors": 1, "rows": b}), encoding="utf-8")
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                self.assertEqual(cmp.main([str(pa), str(pb)]), 0)


class CommittedBaselineTests(unittest.TestCase):
    """eval/baselines/ is what make eval compares against: demo corpus, both modes."""

    def test_baselines_are_demo_corpus_runs_with_no_errors(self):
        manifest = json.loads((_SCRIPTS.parent / "demo" / "manifest.json").read_text(encoding="utf-8"))
        for name in ("golden", "paraphrase100"):
            with self.subTest(name=name):
                doc = json.loads((_SCRIPTS.parent / "eval" / "baselines" / f"{name}.json").read_text("utf-8"))
                self.assertEqual(doc["n_vectors"], manifest["n_papers"])
                self.assertEqual(doc["model_fingerprint"], manifest["model_fp"])
                self.assertFalse(doc["errors"])
                self.assertEqual({row["mode"] for row in doc["rows"]} - {"author"}, {"vector", "keyword"})
                golden = _SCRIPTS.parent / "eval" / f"{name}.json"
                self.assertEqual(doc["golden_sha256"], hashlib.sha256(golden.read_bytes()).hexdigest())
