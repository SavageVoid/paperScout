"""The demo corpus manifest is complete and still covers every eval set.

The dump itself is a release asset, not in the repo, so this checks what can be
checked offline: the manifest is well formed, and the papers the committed eval
sets expect are exactly the ones the dump was built for. If a golden set gains a
paper, this fails until the demo is re-exported (scripts/demo_export.py) and the
new asset is published.
"""

from __future__ import annotations

import importlib.util
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "demo" / "manifest.json"


def load_exporter():
    spec = importlib.util.spec_from_file_location("demo_export", ROOT / "scripts" / "demo_export.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DemoManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        cls.exporter = load_exporter()

    def test_has_every_field_the_loader_reads(self):
        for key in ("asset", "url", "sha256", "n_papers", "model_fp"):
            with self.subTest(key=key):
                self.assertIn(key, self.manifest)

    def test_checksum_and_url_are_pinned(self):
        self.assertRegex(self.manifest["sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(
            self.manifest["url"],
            f"https://github.com/SavageVoid/paperScout/releases/download/"
            f"demo-data-{self.manifest['version']}/{self.manifest['asset']}",
        )

    def test_counts_add_up(self):
        m = self.manifest
        self.assertEqual(m["n_papers"], m["n_expected"] + m["n_distractors"])
        self.assertLess(m["n_papers"], m["corpus_n_papers_at_export"])

    def test_built_with_the_measured_model(self):
        env = {}
        for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
            if line.startswith("EMBED_") and "=" in line:
                key, value = line.split("=", 1)
                env[key] = value
        self.assertEqual(self.manifest["model_id"], env["EMBED_MODEL_ID"])
        self.assertEqual(self.manifest["model_revision"], env["EMBED_MODEL_REVISION"])

    def test_covers_the_papers_the_eval_sets_expect(self):
        ids, _ = self.exporter.expected_ids()
        self.assertEqual(len(ids), self.manifest["n_expected"])
        self.assertEqual(
            self.exporter.ids_digest(ids),
            self.manifest["expected_ids_sha256"],
            "the eval sets now expect different papers: re-run scripts/demo_export.py and publish the asset",
        )

    def test_dump_is_not_committed(self):
        self.assertFalse(list((ROOT / "demo").glob("*.sql*")))
        self.assertTrue(re.search(r"(?m)^data/$", (ROOT / ".gitignore").read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
