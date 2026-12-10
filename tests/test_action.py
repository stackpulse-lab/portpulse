"""Regression tests for the composite GitHub Action (action.yml).

The Action must stay a thin wrapper around examples/ci/port-gate.py: same exit
codes, same job summary, and inputs that actually reach PortPulse. Parsing is
text/regex based on purpose: the suite stays stdlib-only (no PyYAML), matching
the rest of the project and the CI matrix.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from proc_fixture import make_proc, socket_line

ROOT = Path(__file__).resolve().parent.parent
ACTION = ROOT / "action.yml"
GATE = ROOT / "examples" / "ci" / "port-gate.py"

INPUT_BLOCK = re.compile(r"^inputs:\n(.*?)^outputs:", re.S | re.M)
INPUT_SPEC = re.compile(r"^  ([a-z][a-z0-9-]*):\n((?:    .*\n)+)", re.M)
ENV_BLOCK = re.compile(r"^      env:\n((?:        .*\n)+)^      run:", re.S | re.M)
RUN_BLOCK = re.compile(r"^      run: \|\n((?:        .*\n|\n)+)", re.M)
WITH_KEY = re.compile(r"^\s{10}([a-z][a-z0-9-]*):", re.M)


def _text() -> str:
    return ACTION.read_text(encoding="utf-8")


def _inputs() -> dict:
    text = _text()
    block = INPUT_BLOCK.search(text)
    assert block is not None, "action.yml has no inputs block"
    return {name: body for name, body in INPUT_SPEC.findall(block.group(1))}


def _run_script() -> str:
    match = RUN_BLOCK.search(_text())
    assert match is not None, "action.yml has no composite run block"
    return textwrap.dedent(match.group(1)).replace("\n      ", "\n")


def _version() -> str:
    sys.path.insert(0, str(ROOT / "src"))
    try:
        import portpulse
    finally:
        sys.path.pop(0)
    return portpulse.__version__


def _build_proc(root: str, ports) -> None:
    lines = []
    processes = []
    for port, inode, name in ports:
        lines.append(socket_line(port, uid=1000, inode=inode))
        processes.append({"pid": inode, "name": name, "uid": 1000, "inodes": [inode]})
    make_proc(root, tcp=lines, processes=processes)


class ActionMetadataTests(unittest.TestCase):
    def test_marketplace_metadata(self) -> None:
        text = _text()
        self.assertIn('using: "composite"', text)
        description = re.search(r'^description: "(.+)"$', text, re.M).group(1)
        self.assertLessEqual(len(description), 125, "Marketplace limits descriptions to 125 chars")
        name = re.search(r'^name: "(.+)"$', text, re.M).group(1)
        self.assertTrue(name.strip())
        self.assertIn('  icon: "shield"', text)
        self.assertIn('  color: "purple"', text)

    def test_baseline_is_the_only_required_input(self) -> None:
        inputs = _inputs()
        required = [name for name, body in inputs.items() if "required: true" in body]
        self.assertEqual(required, ["baseline"])
        for name, body in inputs.items():
            if name != "baseline":
                self.assertIn("required: false", body, name)
        self.assertIn("${{ steps.gate.outputs.exit-code }}", _text())

    def test_every_input_reaches_the_run_step(self) -> None:
        text = _text()
        match = ENV_BLOCK.search(text)
        self.assertIsNotNone(match)
        env_text = match.group(1)
        for name in _inputs():
            self.assertIn("inputs.%s" % name, env_text, name)
        self.assertIn("github.action_path", env_text)

    def test_action_wraps_the_documented_gate_script(self) -> None:
        run = _run_script()
        self.assertIn("$GITHUB_ACTION_PATH/examples/ci/port-gate.py", run)
        self.assertIn("$GITHUB_OUTPUT", run)
        self.assertIn("PP_FAIL", run)
        self.assertTrue(GATE.is_file())


class ActionBehaviourTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.good = str(self.base / "proc-good")
        _build_proc(self.good, [(8080, 1000, "web")])
        self.baseline = str(self.base / "ports.json")
        subprocess.run(
            [sys.executable, "-m", "portpulse", "baseline", "--proc-root", self.good, "--write", self.baseline],
            check=True,
            capture_output=True,
            env=dict(os.environ, PYTHONPATH=str(ROOT / "src")),
        )
        self.script = self.base / "step.sh"
        self.script.write_text(_run_script(), encoding="utf-8")

    def _run(self, proc_root: str, fail: str = "true"):
        output = self.base / "github-output"
        output.write_text("", encoding="utf-8")
        env = dict(os.environ)
        env.update(
            {
                "GITHUB_ACTION_PATH": str(ROOT),
                "GITHUB_OUTPUT": str(output),
                "GITHUB_STEP_SUMMARY": str(self.base / "summary.md"),
                "PYTHONPATH": str(ROOT / "src"),
                "PP_BASELINE": self.baseline,
                "PP_PROC_ROOT": proc_root,
                "PP_PROTO": "",
                "PP_PORT": "",
                "PP_FAIL": fail,
            }
        )
        proc = subprocess.run(["bash", str(self.script)], capture_output=True, text=True, env=env, timeout=120)
        return proc, output.read_text(encoding="utf-8")

    def test_clean_host_passes_and_sets_output(self) -> None:
        proc, output = self._run(self.good)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("exit-code=0", output)

    def test_unexpected_port_fails_step(self) -> None:
        drifted = str(self.base / "proc-extra")
        _build_proc(drifted, [(8080, 1000, "web"), (9999, 2000, "debug")])
        proc, output = self._run(drifted)
        self.assertEqual(proc.returncode, 4, proc.stderr)
        self.assertIn("exit-code=4", output)
        summary = (self.base / "summary.md").read_text(encoding="utf-8")
        self.assertIn("PortPulse gate: FAIL", summary)

    def test_fail_on_drift_false_keeps_job_green(self) -> None:
        drifted = str(self.base / "proc-extra2")
        _build_proc(drifted, [(8080, 1000, "web"), (9999, 2000, "debug")])
        proc, output = self._run(drifted, fail="false")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("::warning title=PortPulse port gate", proc.stdout)
        self.assertIn("exit-code=4", output)


class ActionDocsTests(unittest.TestCase):
    def test_workflows_are_valid_and_use_real_inputs(self) -> None:
        version = _version()
        inline_path = ROOT / "examples" / "workflows" / "port-gate.yml"
        action_path = ROOT / "examples" / "workflows" / "port-gate-action.yml"
        for path in (inline_path, action_path):
            text = path.read_text(encoding="utf-8")
            for token in ("on:", "jobs:", "actions/checkout@v4", "self-hosted"):
                self.assertIn(token, text, path.name)
        inline = inline_path.read_text(encoding="utf-8")
        self.assertIn("portpulse-cli==%s" % version, inline)

        action_wf = action_path.read_text(encoding="utf-8")
        self.assertIn("stackpulse-lab/portpulse@v%s" % version, action_wf)
        keys = WITH_KEY.findall(action_wf)
        self.assertTrue(keys)
        for key in keys:
            self.assertIn(key, _inputs(), "workflow passes unknown input %r" % key)

    def test_readme_and_docs_document_the_action(self) -> None:
        version = _version()
        tag = "stackpulse-lab/portpulse@v%s" % version
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        docs = (ROOT / "docs" / "ci-gate.md").read_text(encoding="utf-8")
        workflow = (ROOT / "examples" / "workflows" / "port-gate-action.yml").read_text(encoding="utf-8")
        for text in (readme, docs, workflow):
            self.assertIn(tag, text)
        self.assertEqual(readme.count("actions/checkout@v4"), 2, "both language sections need checkout")
        self.assertIn("fail-on-drift", docs)
        self.assertIn("`v%s`" % version, readme)
        self.assertIn("portpulse@v%s" % version, workflow)


if __name__ == "__main__":
    unittest.main()
