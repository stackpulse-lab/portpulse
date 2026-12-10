# Changelog

All notable changes to PortPulse are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
the project adheres to [Semantic Versioning](https://semver.org/).

## [0.2.1] - 2026-12-10

### Fixed

- `tests/test_action.py` no longer imports PyYAML. The suite parses
  `action.yml` and the example workflows with the standard library, so the
  Python 3.9-3.13 CI matrix and the pre-publish test job run without extra
  dependencies. Action behaviour and CLI are unchanged from 0.2.0.

## [0.2.0] - 2026-12-10

### Added

- Composite GitHub Action (`action.yml`, "PortPulse Port Gate") so a
  self-hosted workflow can gate a deploy with `uses:
  stackpulse-lab/portpulse@v0.2.0` and a `baseline` input, instead of
  hand-wiring the wrapper script. Inputs: `baseline` (required), `proc-root`,
  `proto`, `port`, `fail-on-drift`; output `exit-code` (`0 / 2 / 4`).
  `fail-on-drift: "false"` keeps the job green while still publishing the job
  summary and a warning annotation.
- `examples/workflows/port-gate-action.yml`: copy-paste workflow using the
  Action, and `tests/test_action.py` covering Marketplace metadata, input
  wiring, the shell step end-to-end (clean `0`, drift `4`, downgraded `0`) and
  README/docs/workflow sync.

### Changed

- `examples/workflows/port-gate.yml` pins `portpulse-cli==0.2.0`; docs and both
  README language sections document the Action alongside the CLI wrapper.

### Notes

- Behaviour of the CLI is unchanged; this release packages the existing
  post-deploy gate for reusable distribution.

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
