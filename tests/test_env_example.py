""".env.example must carry the embedding operating point that the published numbers used.

A fresh clone gets its .env from .env.example (`make init`). If the EMBED_* lines go
missing, the stack silently falls back to the code defaults (all-MiniLM-L6-v2) and
builds a different system from the one EVAL.md measured.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from docpulse.embed.config import DEFAULT_MODEL_ID, EmbeddingSettings

ENV_EXAMPLE = Path(__file__).resolve().parents[1] / ".env.example"

OPERATING_POINT_KEYS = (
    "EMBED_MODEL_ID",
    "EMBED_MODEL_REVISION",
    "EMBED_DIM",
    "EMBED_QUERY_PREFIX",
    "EMBED_MAX_CHARS",
)


def parse_env_file(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value
    return env


class EnvExampleOperatingPointTests(unittest.TestCase):
    def setUp(self):
        self.env = parse_env_file(ENV_EXAMPLE)

    def test_every_operating_point_key_is_set(self):
        for key in OPERATING_POINT_KEYS:
            with self.subTest(key=key):
                self.assertIn(key, self.env)
                self.assertTrue(self.env[key].strip(), f"{key} is empty in .env.example")

    def test_model_is_the_measured_one_not_the_code_default(self):
        self.assertNotEqual(self.env["EMBED_MODEL_ID"], DEFAULT_MODEL_ID)
        self.assertEqual(self.env["EMBED_MODEL_ID"], "BAAI/bge-small-en-v1.5")

    def test_revision_is_a_pinned_commit(self):
        self.assertRegex(self.env["EMBED_MODEL_REVISION"], re.compile(r"^[0-9a-f]{40}$"))

    def test_settings_built_from_the_example_use_its_values(self):
        settings = EmbeddingSettings.from_env(self.env)
        self.assertEqual(settings.model_id, self.env["EMBED_MODEL_ID"])
        self.assertEqual(settings.model_revision, self.env["EMBED_MODEL_REVISION"])
        self.assertEqual(settings.dim, int(self.env["EMBED_DIM"]))
        self.assertEqual(settings.max_chars, int(self.env["EMBED_MAX_CHARS"]))

    def test_a_model_change_is_never_allowed_by_default(self):
        self.assertNotIn("EMBED_ALLOW_MODEL_CHANGE", self.env)


if __name__ == "__main__":
    unittest.main()
