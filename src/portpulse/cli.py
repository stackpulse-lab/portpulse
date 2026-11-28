"""PortPulse command line interface.

Commands:
  list      show listening sockets (or every socket with --all)
  baseline  write a baseline manifest of current listening sockets
  check     compare a baseline manifest with the current host
  version   print the version
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Dict, List, Optional, Sequence

from . import __version__, procnet
from .baseline import (
    BaselineError,
    compare,
    load_manifest,
    write_manifest,
)
from .sockets import PortEntry, build_snapshot, filter_entries

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_DRIFT = 4

UNATTRIBUTED_HINT = "run as root for full attribution"


def _render_table(entries: Sequence[PortEntry]) -> str:
    headers = ["PROTO", "ADDRESS", "PORT", "STATE", "PID", "PROCESS", "USER", "CMD"]
    rows: List[List[str]] = []
    for entry in entries:
        rows.append(
            [
                entry.proto,
                entry.address,
                str(entry.port),
                entry.state,
                str(entry.pid) if entry.pid else "-",
                entry.process or "-",
                entry.user or "-",
                entry.cmdline or "-",
            ]
        )
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))
    lines = ["  ".join(header.ljust(widths[i]) for i, header in enumerate(headers)).rstrip()]
    lines.append("  ".join("-" * widths[i] for i in range(len(headers))))
    for row in rows:
        lines.append("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip())
    return "\n".join(lines)


def _list_payload(snapshot, entries: Sequence[PortEntry]) -> Dict[str, object]:
    payload = snapshot.to_dict()
    payload["count"] = len(entries)
    payload["sockets"] = [entry.to_dict() for entry in entries]
    payload["unattributed"] = sum(1 for entry in entries if not entry.pid)
    return payload


def _cmd_list(args: argparse.Namespace) -> int:
    snapshot = build_snapshot(proc_root=args.proc_root, include_all=args.all)
    entries = filter_entries(snapshot.entries, proto=args.proto, ports=args.port, process=args.process)
    if args.json:
        json.dump(_list_payload(snapshot, entries), sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
        return EXIT_OK

    if not entries:
        print("no sockets matched (proc root: %s)" % args.proc_root)
        return EXIT_OK
    print(_render_table(entries))
    counts: Dict[str, int] = {}
    for entry in entries:
        counts[entry.proto] = counts.get(entry.proto, 0) + 1
    breakdown = " ".join("%s=%d" % (proto, counts[proto]) for proto in sorted(counts))
    unattributed = sum(1 for entry in entries if not entry.pid)
    summary = "%d %s (%s)" % (
        len(entries),
        "socket" if len(entries) == 1 else "sockets",
        breakdown,
    )
    if unattributed:
        summary += "; unattributed=%d (%s)" % (unattributed, UNATTRIBUTED_HINT)
    if snapshot.conflicts and not args.all:
        summary += "; conflicts=%d" % len(snapshot.conflicts)
    print(summary)
    for conflict in snapshot.conflicts:
        print("conflict: %s" % conflict.describe())
    return EXIT_OK


def _cmd_baseline(args: argparse.Namespace) -> int:
    snapshot = build_snapshot(proc_root=args.proc_root)
    entries = filter_entries(snapshot.entries, proto=args.proto, ports=args.port)
    manifest = write_manifest(args.write, entries, snapshot.host, snapshot.taken_at)
    if args.json:
        json.dump(
            {
                "ok": True,
                "written": args.write,
                "host": manifest["host"],
                "generated_at": manifest["generated_at"],
                "count": len(manifest["ports"]),
            },
            sys.stdout,
            indent=2,
            ensure_ascii=False,
        )
        sys.stdout.write("\n")
        return EXIT_OK
    print(
        "baseline written: %d socket(s) -> %s (host: %s)"
        % (len(manifest["ports"]), args.write, manifest["host"])
    )
    if not manifest["ports"]:
        print("warning: baseline is empty; check will flag every later listener", file=sys.stderr)
    return EXIT_OK


def _describe_entry(item: Dict[str, object]) -> str:
    return "%s %s:%s process=%s user=%s" % (
        item.get("proto"),
        item.get("address"),
        item.get("port"),
        item.get("process") or "-",
        item.get("user") or "-",
    )


def _cmd_check(args: argparse.Namespace) -> int:
    manifest = load_manifest(args.baseline)
    snapshot = build_snapshot(proc_root=args.proc_root)
    entries = filter_entries(snapshot.entries, proto=args.proto, ports=args.port)
    report = compare(manifest, entries, snapshot.conflicts)

    if args.json:
        payload = report.to_dict()
        payload["baseline"] = args.baseline
        payload["host"] = snapshot.host
        json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
        return EXIT_DRIFT if report.drifted else EXIT_OK

    if not report.drifted:
        print(
            "baseline matches: %d expected / %d current socket(s)"
            % (report.expected_count, report.current_count)
        )
        return EXIT_OK

    print(
        "drift detected: %d expected / %d current socket(s)"
        % (report.expected_count, report.current_count)
    )
    for item in report.missing:
        print("missing:    %s" % _describe_entry(item))
    for item in report.unexpected:
        print("unexpected: %s" % _describe_entry(item))
    for change in report.changed:
        print(
            "changed:    %s %s:%s fields=%s before=%s/%s after=%s/%s"
            % (
                change.current.get("proto"),
                change.current.get("address"),
                change.current.get("port"),
                ",".join(change.fields),
                change.expected.get("process"),
                change.expected.get("user"),
                change.current.get("process"),
                change.current.get("user"),
            )
        )
    for conflict in report.conflicts:
        describe = getattr(conflict, "describe", None)
        print("conflict:   %s" % (describe() if describe else conflict))
    return EXIT_DRIFT


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="portpulse",
        description="Zero-dependency listening-port inventory, process attribution and drift checks.",
    )
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_common(sub: argparse.ArgumentParser) -> None:
        sub.add_argument(
            "--proc-root",
            default="/proc",
            help="alternate procfs root (default: /proc)",
        )
        sub.add_argument("--json", action="store_true", help="emit machine-readable JSON")
        sub.add_argument("--proto", choices=("tcp", "udp"), help="only this protocol")
        sub.add_argument(
            "--port",
            type=int,
            action="append",
            metavar="N",
            help="only this port (repeatable)",
        )

    list_parser = subparsers.add_parser("list", help="show sockets on this host")
    add_common(list_parser)
    list_parser.add_argument("--all", action="store_true", help="include non-listening sockets")
    list_parser.add_argument("--process", help="filter by process name or command line")
    list_parser.set_defaults(func=_cmd_list)

    baseline_parser = subparsers.add_parser(
        "baseline", help="write a baseline manifest of listening sockets"
    )
    add_common(baseline_parser)
    baseline_parser.add_argument("--write", required=True, metavar="FILE", help="manifest output path")
    baseline_parser.set_defaults(func=_cmd_baseline)

    check_parser = subparsers.add_parser("check", help="compare current sockets with a baseline")
    add_common(check_parser)
    check_parser.add_argument("--baseline", required=True, metavar="FILE", help="baseline manifest")
    check_parser.set_defaults(func=_cmd_check)

    version_parser = subparsers.add_parser("version", help="print the version")
    version_parser.set_defaults(func=lambda _args: _print_version())
    return parser


def _print_version() -> int:
    print("portpulse %s" % __version__)
    return EXIT_OK


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (procnet.ProcNetError, BaselineError, OSError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
