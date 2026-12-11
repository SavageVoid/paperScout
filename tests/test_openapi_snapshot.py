"""The committed OpenAPI schema is the reviewed contract: the API must match it.

When this fails, the API's schema changed. If the change is intended, run
``python3 scripts/export_openapi.py`` and commit contracts/openapi.json with it,
so the contract change is visible in review.
"""

from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path

try:
    import fastapi  # noqa: F401
except ModuleNotFoundError:  # pragma: no cover - host venv without the API deps
    raise unittest.SkipTest("fastapi not installed — pip install -r requirements-search.txt") from None

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "export_openapi.py"


def load_exporter():
    spec = importlib.util.spec_from_file_location("export_openapi", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class OpenApiSnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exporter = load_exporter()
        cls.schema = cls.exporter.current_schema()

    def test_api_matches_the_committed_snapshot(self):
        committed = self.exporter.SNAPSHOT.read_text(encoding="utf-8")
        self.assertEqual(
            self.exporter.render(self.schema),
            committed,
            "the API schema changed: if intended, run scripts/export_openapi.py and commit "
            "contracts/openapi.json",
        )

    def test_v1_routes_are_published_and_legacy_aliases_are_not(self):
        paths = set(self.schema["paths"])
        self.assertTrue({"/v1/search", "/v1/papers/{arxiv_id}", "/v1/stats"} <= paths, paths)
        self.assertFalse({"/search", "/papers/{arxiv_id}", "/stats"} & paths, paths)

    def test_v1_search_response_is_typed(self):
        ok = self.schema["paths"]["/v1/search"]["get"]["responses"]["200"]
        ref = ok["content"]["application/json"]["schema"]["$ref"]
        self.assertTrue(ref.endswith("/SearchResponse"), ref)
        model = self.schema["components"]["schemas"]["SearchResponse"]
        self.assertFalse(model.get("additionalProperties", True), "extra fields must be forbidden")

    def test_snapshot_is_valid_sorted_json(self):
        committed = self.exporter.SNAPSHOT.read_text(encoding="utf-8")
        self.assertEqual(committed, self.exporter.render(json.loads(committed)))


if __name__ == "__main__":
    unittest.main()
