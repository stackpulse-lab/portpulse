"""Regression tests for the documented CI port gate (examples/ci/port-gate.py)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from proc_fixture import make_proc, socket_line

ROOT = Path(__file__).resolve().parent.parent
GATE = ROOT / "examples" / "ci" / "port-gate.py"


def _build_proc(root: str, ports) -> None:
    """ports: list of (port, inode, process_name)."""
    lines = []
    processes = []
    for port, inode, name in ports:
        lines.append(socket_line(port, uid=1000, inode=inode))
        processes.append({"pid": inode, "name": name, "uid": 1000, "inodes": [inode]})
    make_proc(root, tcp=lines, processes=processes)


class PortGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.good = str(self.base / "proc-good")
        _build_proc(self.good, [(8080, 1000, "web")])
        self.baseline = str(self.base / "ports.json")
        subprocess.run(
            [
                sys.executable,
                "-m",
                "portpulse",
                "baseline",
                "--proc-root",
                self.good,
                "--write",
                self.baseline,
            ],
            check=True,
            capture_output=True,
            env=dict(os.environ, PYTHONPATH=str(ROOT / "src")),
        )

    def _run(self, proc_root: str, extra=()):
        summary = self.base / "summary.md"
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        env.pop("GITHUB_STEP_SUMMARY", None)
        proc = subprocess.run(
            [
                sys.executable,
                str(GATE),
                "--baseline",
                self.baseline,
                "--proc-root",
                proc_root,
                "--summary",
                str(summary),
                *extra,
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
        )
        return proc, (summary.read_text(encoding="utf-8") if summary.exists() else "")

    def test_clean_host_passes(self) -> None:
        proc, summary = self._run(self.good)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("PASS", summary)
        self.assertIn("No drift detected", summary)
        self.assertIn("port gate: PASS", proc.stdout)

    def test_unexpected_listener_fails_with_details(self) -> None:
        drifted = str(self.base / "proc-extra")
        _build_proc(drifted, [(8080, 1000, "web"), (9999, 2000, "debug")])
        proc, summary = self._run(drifted)
        self.assertEqual(proc.returncode, 4, proc.stderr)
        self.assertIn("FAIL", summary)
        self.assertIn("Unexpected (new listener)", summary)
        self.assertIn("9999", summary)
        self.assertIn("::error title=PortPulse unexpected listener", proc.stdout)

    def test_changed_owner_is_reported(self) -> None:
        drifted = str(self.base / "proc-changed")
        _build_proc(drifted, [(8080, 3000, "hijack")])
        proc, summary = self._run(drifted)
        self.assertEqual(proc.returncode, 4, proc.stderr)
        self.assertIn("Changed (same port, new owner)", summary)
        self.assertIn("web", summary)
        self.assertIn("hijack", summary)

    def test_missing_baseline_is_usage_error(self) -> None:
        summary = self.base / "summary-missing.md"
        proc = subprocess.run(
            [
                sys.executable,
                str(GATE),
                "--baseline",
                str(self.base / "nope.json"),
                "--proc-root",
                self.good,
                "--summary",
                str(summary),
            ],
            capture_output=True,
            text=True,
            env=dict(os.environ, PYTHONPATH=str(ROOT / "src")),
            timeout=120,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("ERROR", summary.read_text(encoding="utf-8"))

    def test_github_step_summary_env_is_used(self) -> None:
        summary = self.base / "env-summary.md"
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), GITHUB_STEP_SUMMARY=str(summary))
        proc = subprocess.run(
            [sys.executable, str(GATE), "--baseline", self.baseline, "--proc-root", self.good],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("PortPulse gate", summary.read_text(encoding="utf-8"))

    def test_docs_and_workflow_stay_in_sync(self) -> None:
        docs = (ROOT / "docs" / "ci-gate.md").read_text(encoding="utf-8")
        workflow = (ROOT / "examples" / "workflows" / "port-gate.yml").read_text(encoding="utf-8")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for text in (docs, readme):
            self.assertIn("examples/ci/port-gate.py", text)
        self.assertIn("self-hosted", workflow)
        self.assertIn("examples/ci/port-gate.py", workflow)
        self.assertIn("GITHUB_STEP_SUMMARY", docs)
        # every documented exit code must be the one the gate actually uses
        for code in ("0", "2", "4"):
            self.assertIn("`%s`" % code, docs)
        self.assertTrue((ROOT / "examples" / "ci" / "port-gate.py").is_file())
        self.assertTrue((ROOT / "examples" / "workflows" / "port-gate.yml").is_file())
        # README links must resolve
        for link in ("docs/ci-gate.md", "examples/workflows/port-gate.yml", "examples/ci/port-gate.py"):
            self.assertTrue((ROOT / link).is_file(), link)

    def test_summary_counts_are_json_derived(self) -> None:
        drifted = str(self.base / "proc-counts")
        _build_proc(drifted, [(8080, 1000, "web"), (9999, 2000, "debug")])
        proc, summary = self._run(drifted)
        self.assertEqual(proc.returncode, 4)
        self.assertIn("| 1 | 2 | 0 | 1 | 0 | 0 |", summary)
        # raw JSON still carries the machine-readable report
        raw = subprocess.run(
            [sys.executable, "-m", "portpulse", "check", "--json", "--baseline", self.baseline,
             "--proc-root", drifted],
            capture_output=True, text=True, env=dict(os.environ, PYTHONPATH=str(ROOT / "src")),
        )
        payload = json.loads(raw.stdout)
        self.assertEqual(payload["counts"]["unexpected"], 1)


if __name__ == "__main__":
    unittest.main()
