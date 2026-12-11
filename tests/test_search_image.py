"""The search image stays self-contained, non-root and in step with the embedder.

Static checks on docker/search/Dockerfile, its requirements and the day4 compose
overlay; the image itself is built and run by hand (see the Dockerfile header).
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / "docker" / "search" / "Dockerfile"
IMAGE_REQS = ROOT / "docker" / "search" / "requirements.txt"
EMBED_DOCKERFILE = ROOT / "docker" / "embed" / "Dockerfile"
DAY4 = ROOT / "docker" / "compose" / "docker-compose.day4.yml"


def requirement_lines(path: Path) -> dict[str, str]:
    """name -> full requirement line, e.g. 'fastapi' -> 'fastapi==0.162.0'."""
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        name = re.split(r"[\[<>=!~ ]", line, maxsplit=1)[0].lower()
        out[name] = line
    return out


def torch_pin(dockerfile: Path) -> str:
    found = re.search(r'"torch==([^"]+)"', dockerfile.read_text(encoding="utf-8"))
    assert found, f"no torch pin in {dockerfile}"
    return found.group(1)


class ImageRequirementsTests(unittest.TestCase):
    def test_every_requirement_matches_the_embedder_or_search_pins(self):
        # The API encodes queries; it must use the libraries the stored vectors
        # were built with, or the vectors and the queries quietly disagree.
        reference = requirement_lines(ROOT / "requirements-embed.txt")
        reference.update(requirement_lines(ROOT / "requirements-search.txt"))
        for name, line in requirement_lines(IMAGE_REQS).items():
            with self.subTest(name=name):
                self.assertIn(name, reference, f"{name} is not pinned in requirements-embed/search")
                self.assertEqual(line, reference[name])

    def test_torch_matches_the_embedder(self):
        self.assertEqual(torch_pin(DOCKERFILE), torch_pin(EMBED_DOCKERFILE))

    def test_no_test_or_lake_dependencies(self):
        names = set(requirement_lines(IMAGE_REQS))
        self.assertFalse(names & {"pytest", "pyarrow", "boto3", "httpx"}, names)


class DockerfileTests(unittest.TestCase):
    def setUp(self):
        self.text = DOCKERFILE.read_text(encoding="utf-8")

    def test_runs_the_api_by_default(self):
        self.assertIn('CMD ["python", "-m", "docpulse.search"]', self.text)

    def test_copies_the_source_in(self):
        self.assertRegex(self.text, r"(?m)^COPY .*src/ /opt/docpulse/src/")

    def test_final_user_is_not_root(self):
        users = re.findall(r"(?m)^USER\s+(\S+)", self.text)
        self.assertTrue(users, "no USER instruction")
        self.assertNotIn(users[-1], {"0", "root"})

    def test_healthcheck_is_liveness(self):
        self.assertIn("/livez", self.text)
        self.assertNotIn("/health'", self.text)


class ComposeTests(unittest.TestCase):
    def setUp(self):
        self.service = yaml.safe_load(DAY4.read_text(encoding="utf-8"))["services"]["searchapi"]

    def test_uses_the_search_image(self):
        self.assertEqual(self.service["build"]["dockerfile"], "docker/search/Dockerfile")

    def test_no_bind_mounts(self):
        for volume in self.service.get("volumes", []):
            source = volume.split(":", 1)[0] if isinstance(volume, str) else volume.get("source", "")
            with self.subTest(volume=volume):
                self.assertFalse(source.startswith((".", "/")), f"bind mount {volume!r}")

    def test_no_command_override(self):
        self.assertNotIn("command", self.service)


if __name__ == "__main__":
    unittest.main()
