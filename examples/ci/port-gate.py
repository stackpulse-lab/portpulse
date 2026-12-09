#!/usr/bin/env python3
"""Post-deploy port gate: run `portpulse check` and render a CI-friendly summary.

Designed for self-hosted runners, deployment VMs and containers, where the
ports a service *should* own are known in advance (the baseline). The gate
turns PortPulse's JSON report into:

  * a GitHub Actions job summary (`$GITHUB_STEP_SUMMARY`, or `--summary FILE`),
  * one `::error` annotation per drift class (GitHub ignores them elsewhere),
  * a pass-through exit code: 0 clean, 4 drift, 2 usage/input error.

PortPulse itself is the source of truth; this script never reads sockets on
its own, never kills processes and never mutates the host.

Usage:
    python3 examples/ci/port-gate.py --baseline baseline/ports.json
    python3 examples/ci/port-gate.py --baseline ports.json --summary gate.md
    python3 examples/ci/port-gate.py --baseline ports.json \
        --cmd "python3 -m portpulse" --proc-root /proc

Exit codes:
    0  baseline matches, nothing to do
    2  bad arguments, unreadable baseline or unparsable PortPulse output
    4  drift detected (missing / unexpected / changed / conflict)
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_DRIFT = 4

MAX_ROWS = 10


def _fmt_socket(item: Dict[str, object]) -> str:
    return "`%s %s:%s` process=%s user=%s" % (
        item.get("proto"),
        item.get("address"),
        item.get("port"),
        item.get("process") or "-",
        item.get("user") or "-",
    )


def _fmt_change(item: Dict[str, object]) -> str:
    before = item.get("before") or {}
    after = item.get("after") or {}
    fields = ", ".join(item.get("fields") or [])
    return "`%s %s:%s` %s: %s/%s -> %s/%s" % (
        item.get("proto"),
        item.get("address"),
        item.get("port"),
        fields,
        before.get("process") or "-",
        before.get("user") or "-",
        after.get("process") or "-",
        after.get("user") or "-",
    )


def _section(title: str, rows: Sequence[str]) -> List[str]:
    if not rows:
        return []
    lines = ["", "### %s (%d)" % (title, len(rows))]
    for row in rows[:MAX_ROWS]:
        lines.append("- " + row)
    if len(rows) > MAX_ROWS:
        lines.append("- ... and %d more (see the job log)" % (len(rows) - MAX_ROWS))
    return lines


def render_summary(payload: Dict[str, object], baseline: str, exit_code: int) -> str:
    counts = payload.get("counts") or {}
    verdict = "PASS" if exit_code == EXIT_OK else "FAIL"
    lines = [
        "## PortPulse gate: %s" % verdict,
        "",
        "Baseline: `%s` · host: `%s`" % (baseline, payload.get("host") or "unknown"),
        "",
        "| expected | current | missing | unexpected | changed | conflicts |",
        "| --- | --- | --- | --- | --- | --- |",
        "| %s | %s | %s | %s | %s | %s |"
        % tuple(
            counts.get(key, 0)
            for key in ("expected", "current", "missing", "unexpected", "changed", "conflicts")
        ),
    ]
    lines += _section("Missing (expected but not listening)", [_fmt_socket(i) for i in payload.get("missing") or []])
    lines += _section("Unexpected (new listener)", [_fmt_socket(i) for i in payload.get("unexpected") or []])
    lines += _section("Changed (same port, new owner)", [_fmt_change(i) for i in payload.get("changed") or []])
    conflicts = [_fmt_socket(i) if isinstance(i, dict) else str(i) for i in payload.get("conflicts") or []]
    lines += _section("Conflicts (duplicate / overlapping binds)", conflicts)
    if exit_code == EXIT_OK:
        lines += ["", "No drift detected. Safe to continue."]
    else:
        lines += [
            "",
            "Remediate the drift above or refresh the baseline after an intentional change.",
        ]
    return "\n".join(lines) + "\n"


def _annotation(payload: Dict[str, object]) -> List[str]:
    out = []
    counts = payload.get("counts") or {}
    for key, label in (
        ("missing", "missing listener"),
        ("unexpected", "unexpected listener"),
        ("changed", "changed owner"),
        ("conflicts", "port conflict"),
    ):
        count = int(counts.get(key) or 0)
        if count:
            out.append("::error title=PortPulse %s::%d %s(s) vs baseline" % (label, count, label))
    return out


def _write_summary(text: str, target: Optional[str]) -> None:
    path = target or os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(text)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run portpulse check and render a CI summary.")
    parser.add_argument("--baseline", required=True, help="baseline manifest written by portpulse baseline")
    parser.add_argument("--proc-root", default=None, help="alternate procfs root (default: /proc)")
    parser.add_argument("--summary", default=None, help="append Markdown here (default: $GITHUB_STEP_SUMMARY)")
    parser.add_argument(
        "--cmd",
        default="%s -m portpulse" % shlex.quote(sys.executable),
        help='portpulse command to invoke (default: "<python> -m portpulse")',
    )
    parser.add_argument("--proto", choices=("tcp", "udp"), default=None, help="limit the check to one protocol")
    parser.add_argument("--port", type=int, action="append", default=[], help="limit the check to this port (repeatable)")
    args = parser.parse_args(argv)

    cmd = shlex.split(args.cmd) + ["check", "--json", "--baseline", args.baseline]
    if args.proc_root:
        cmd += ["--proc-root", args.proc_root]
    if args.proto:
        cmd += ["--proto", args.proto]
    for port in args.port:
        cmd += ["--port", str(port)]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print("port gate: cannot run %s: %s" % (" ".join(cmd), exc), file=sys.stderr)
        _write_summary(
            "## PortPulse gate: ERROR\n\nCould not run `%s`: `%s`\n" % (" ".join(cmd), exc),
            args.summary,
        )
        return EXIT_USAGE

    if proc.returncode not in (EXIT_OK, EXIT_DRIFT):
        print("port gate: portpulse exited %d" % proc.returncode, file=sys.stderr)
        if proc.stderr.strip():
            print(proc.stderr.strip(), file=sys.stderr)
        _write_summary(
            "## PortPulse gate: ERROR\n\n`portpulse check` exited %d.\n\n```\n%s\n```\n"
            % (proc.returncode, (proc.stderr or proc.stdout).strip()[:2000]),
            args.summary,
        )
        return EXIT_USAGE

    try:
        payload = json.loads(proc.stdout)
    except ValueError:
        print("port gate: portpulse did not return JSON", file=sys.stderr)
        _write_summary(
            "## PortPulse gate: ERROR\n\nUnparsable JSON from `portpulse check`.\n", args.summary
        )
        return EXIT_USAGE

    summary = render_summary(payload, args.baseline, proc.returncode)
    _write_summary(summary, args.summary)

    counts = payload.get("counts") or {}
    print(
        "port gate: %s (expected=%s current=%s missing=%s unexpected=%s changed=%s conflicts=%s)"
        % (
            "PASS" if proc.returncode == EXIT_OK else "FAIL",
            counts.get("expected", 0),
            counts.get("current", 0),
            counts.get("missing", 0),
            counts.get("unexpected", 0),
            counts.get("changed", 0),
            counts.get("conflicts", 0),
        )
    )
    if proc.returncode == EXIT_DRIFT:
        for line in _annotation(payload):
            print(line)
        if not args.summary and not os.environ.get("GITHUB_STEP_SUMMARY"):
            print(summary)
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
