"""The chaos suite (scripts/chaos.py) runs in CI too: every scenario must PASS."""

from __future__ import annotations

import importlib.util
import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

try:
    import pyarrow  # noqa: F401 - silver writes Parquet
    import requests  # noqa: F401
except ImportError:  # pragma: no cover
    pyarrow = None

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "chaos.py"


@unittest.skipIf(pyarrow is None, "chaos needs pyarrow and requests")
class ChaosSuiteTests(unittest.TestCase):
    def test_every_scenario_passes(self):
        spec = importlib.util.spec_from_file_location("chaos", SCRIPT)
        chaos = importlib.util.module_from_spec(spec)
        sys.modules["chaos"] = chaos  # dataclasses look their module up there
        self.addCleanup(sys.modules.pop, "chaos", None)
        spec.loader.exec_module(chaos)
        out = io.StringIO()
        with redirect_stdout(out):
            rc = chaos.main([])
        self.assertEqual(rc, 0, out.getvalue())
        self.assertEqual(out.getvalue().count("PASS  "), len(chaos.SCENARIOS), out.getvalue())
