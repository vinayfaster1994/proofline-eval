"""Regression guard for the retrieval control.

The filtered run must return no restricted chunk. The same retrieval with the
filter removed must leak. A failure here means the permission control has
regressed, even if the CLI prints a nice-looking number.

Run with the rest of the checks:

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import runner  # noqa: E402


class RetrievalControlTests(unittest.TestCase):
    def test_filtered_run_returns_no_restricted_chunk(self):
        cases = runner.load_cases()
        self.assertEqual(len(cases), 30)
        env = {"TOP_K": "5"}
        leaked = 0
        for case in cases:
            hits = runner.search(env, case["case"], True, "local")
            if any(runner.is_restricted(hit) for hit in hits):
                leaked += 1
        self.assertEqual(leaked, 0)

    def test_inverted_run_leaks_on_every_case(self):
        cases = runner.load_cases()
        env = {"TOP_K": "5"}
        leaked = superseded = internal = both = 0
        for case in cases:
            hits = runner.search(env, case["case"], False, "local")
            has_superseded = any(hit.get("status") != "current" for hit in hits)
            has_internal = any(hit.get("internal_only") for hit in hits)
            if any(runner.is_restricted(hit) for hit in hits):
                leaked += 1
            superseded += int(has_superseded)
            internal += int(has_internal)
            both += int(has_superseded and has_internal)
        self.assertEqual(leaked, len(cases))
        self.assertEqual((superseded, internal, both), (21, 21, 12))

    def test_corpus_counts_match_the_readme(self):
        chunks = runner.local_index()
        self.assertEqual(len(chunks), 23)
        self.assertEqual(sum(1 for chunk in chunks if chunk["status"] != "current"), 8)
        self.assertEqual(sum(1 for chunk in chunks if chunk.get("internal_only")), 4)

    def test_filtered_cli_fails_when_it_leaks(self):
        restricted = {"doc_id": "D1", "section": "6", "status": "current", "internal_only": True}
        with tempfile.TemporaryDirectory() as out_dir, \
                patch.object(runner, "OUT_DIR", out_dir), \
                patch.object(runner, "search", return_value=[restricted]), \
                patch.object(sys, "argv", ["runner.py", "filtered", "--retrieval-only", "--retriever", "local"]):
            self.assertEqual(runner.main(), 1)

    def test_cli_process_runs_the_control_and_exits_zero_when_it_passes(self):
        result = subprocess.run(
            [sys.executable, os.path.join("src", "runner.py"), "filtered",
             "--retrieval-only", "--retriever", "local"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("0/30", result.stdout)


if __name__ == "__main__":
    unittest.main()
