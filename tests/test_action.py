"""Regression tests for the composite GitHub Action (action.yml).

The Action must stay a thin wrapper around examples/ci/port-gate.py: same exit
codes, same job summary, and inputs that actually reach PortPulse.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from proc_fixture import make_proc, socket_line

ROOT = Path(__file__).resolve().parent.parent
ACTION = ROOT / "action.yml"
GATE = ROOT / "examples" / "ci" / "port-gate.py"


def _action() -> dict:
    return yaml.safe_load(ACTION.read_text(encoding="utf-8"))


def _build_proc(root: str, ports) -> None:
    lines = []
    processes = []
    for port, inode, name in ports:
        lines.append(socket_line(port, uid=1000, inode=inode))
        processes.append({"pid": inode, "name": name, "uid": 1000, "inodes": [inode]})
    make_proc(root, tcp=lines, processes=processes)


class ActionMetadataTests(unittest.TestCase):
    def test_marketplace_metadata(self) -> None:
        action = _action()
        self.assertEqual(action["runs"]["using"], "composite")
        self.assertTrue(action["name"].strip())
        description = action["description"]
        self.assertLessEqual(len(description), 125, "Marketplace limits descriptions to 125 chars")
        self.assertIn(action["branding"]["icon"], ("shield", "lock", "terminal", "activity", "check-circle"))
        self.assertTrue(action["branding"]["color"])

    def test_baseline_is_the_only_required_input(self) -> None:
        action = _action()
        required = [name for name, spec in action["inputs"].items() if spec.get("required")]
        self.assertEqual(required, ["baseline"])
        self.assertEqual(action["outputs"]["exit-code"]["value"], "${{ steps.gate.outputs.exit-code }}")

    def test_every_input_reaches_the_run_step(self) -> None:
        action = _action()
        step = action["runs"]["steps"][0]
        env = step["env"]
        rendered = " ".join(str(value) for value in env.values())
        for name in action["inputs"]:
            self.assertIn("inputs.%s" % name, rendered, name)
        self.assertEqual(step["id"], "gate")

    def test_action_wraps_the_documented_gate_script(self) -> None:
        run = _action()["runs"]["steps"][0]["run"]
        self.assertIn("$GITHUB_ACTION_PATH/examples/ci/port-gate.py", run)
        self.assertIn("github.action_path", _action()["runs"]["steps"][0]["env"]["PYTHONPATH"])
        self.assertIn("$GITHUB_OUTPUT", run)
        self.assertIn("fail-on-drift", " ".join(_action()["inputs"]))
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
        self.script.write_text(_action()["runs"]["steps"][0]["run"], encoding="utf-8")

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
        action = _action()
        inputs = set(action["inputs"])
        version = action["runs"]["steps"][0]["env"]["PYTHONPATH"]  # sanity: rendered expression
        self.assertIn("github.action_path", version)
        for name in ("port-gate.yml", "port-gate-action.yml"):
            path = ROOT / "examples" / "workflows" / name
            workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
            steps = workflow["jobs"]["port-gate"]["steps"]
            uses = [step.get("uses", "") for step in steps]
            self.assertIn("actions/checkout@v4", uses, name)
        published = yaml.safe_load((ROOT / "examples" / "workflows" / "port-gate-action.yml").read_text(encoding="utf-8"))
        action_step = [s for s in published["jobs"]["port-gate"]["steps"] if s.get("uses", "").startswith("stackpulse-lab/portpulse@")]
        self.assertEqual(len(action_step), 1)
        for key in (action_step[0].get("with") or {}):
            self.assertIn(key, inputs)
        inline = (ROOT / "examples" / "workflows" / "port-gate.yml").read_text(encoding="utf-8")
        from portpulse import __version__

        self.assertIn("portpulse-cli==%s" % __version__, inline)

    def test_readme_and_docs_document_the_action(self) -> None:
        from portpulse import __version__

        tag = "stackpulse-lab/portpulse@v%s" % __version__
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        docs = (ROOT / "docs" / "ci-gate.md").read_text(encoding="utf-8")
        workflow = (ROOT / "examples" / "workflows" / "port-gate-action.yml").read_text(encoding="utf-8")
        for text in (readme, docs, workflow):
            self.assertIn(tag, text)
        self.assertIn("uses: stackpulse-lab/portpulse@v%s" % __version__, readme)
        self.assertEqual(readme.count("actions/checkout@v4"), 2, "both language sections need checkout")
        self.assertIn("fail-on-drift", docs)
        self.assertIn("`v%s`" % __version__, readme)
        self.assertIn("portpulse@v%s" % __version__, workflow)


if __name__ == "__main__":
    unittest.main()
