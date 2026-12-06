# Changelog

All notable changes to PortPulse are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
the project adheres to [Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-11-29

### Added

- `portpulse list [--json] [--proto tcp|udp] [--port N] [--process X] [--all]`:
  read-only listener inventory from `/proc`, with PID / process / user
  attribution, `UNCONN` for unconnected UDP sockets and a stable JSON shape.
- `portpulse baseline --write FILE` records the identity of every listening
  socket as `proto + address + port + process + user`.
- `portpulse check --baseline FILE` reports `missing`, `unexpected`, `changed`
  (same port, different process or user) and `conflict` (duplicate bindings,
  including wildcard/specific address overlap), and exits `4` on drift,
  `2` on unreadable input.
- `--proc-root` points the tool at a procfs snapshot or test fixture, which
  makes container and offline reproduction possible.
- Graceful attribution: PIDs whose `/proc/<pid>/fd` is unreadable are shown as
  `-` and counted as `unattributed`; PortPulse never guesses a PID and prints a
  `run as root for full attribution` hint.
- 55 unit tests, GitHub Actions CI on Python 3.9–3.13.

### Notes

- Published to PyPI as `portpulse-cli` and as a GitHub Release with wheel and
  sdist on 2026-12-01. The command is `portpulse`.
