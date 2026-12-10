# Port baseline as a deployment gate

`portpulse check` answers one question with an exit code: **does this host
still listen on exactly the ports we expect, from the processes we expect?**
That makes it usable as a gate after a deploy, on a self-hosted CI runner, or
inside a container image smoke test.

This page documents the pattern; the runnable pieces live in
[`examples/ci/port-gate.py`](../examples/ci/port-gate.py) and
[`examples/workflows/port-gate.yml`](../examples/workflows/port-gate.yml).

## When this fits (and when it does not)

| Fits | Does not fit |
| --- | --- |
| Long-lived VMs / bare metal with a known service set | Laptops, where dev servers come and go |
| Container images that must expose only 8080 | Hosts that legitimately bind ephemeral ports |
| Catching "the debug port was left enabled" | Replacing a real firewall / security audit |
| Post-deploy smoke on a self-hosted runner | GitHub-hosted runners (they only see the runner's own ports) |

PortPulse is read-only: it never opens sockets, never signals processes, and
never edits firewall rules. It reports; your pipeline decides.

## 1. Capture the baseline on a known-good host

```bash
# on the host (or in the image) right after a good deploy
portpulse baseline --write baseline/ports.json

# narrow it down if the host has unrelated services
portpulse baseline --write baseline/ports.json --proto tcp --port 8080 --port 9090

portpulse check --baseline baseline/ports.json   # exit 0, "baseline matches"
```

Commit `baseline/ports.json` next to the deploy manifests. The file contains
`proto`, `address`, `port`, `process` and `user` for each listener — no payload
data, no credentials.

The manifest is **host-specific**: `process` comes from `/proc/<pid>/comm`
(15 characters) and `user` from the socket owner. Bind the baseline to the
same host role and the same runtime user you deploy with, otherwise every
comparison will report `changed`.

## 2. Gate the pipeline

The repository ships a composite Action, so a self-hosted workflow only needs
`checkout` plus one `uses:` step:

```yaml
jobs:
  port-gate:
    runs-on: self-hosted
    steps:
      - uses: actions/checkout@v4
      - uses: stackpulse-lab/portpulse@v0.2.0
        with:
          baseline: baseline/ports.json
```

Inputs: `baseline` (required), `proc-root`, `proto`, `port`,
`fail-on-drift`; output `exit-code` carries `0 / 2 / 4`. Set
`fail-on-drift: "false"` to keep the job green while still publishing the
summary. The Action runs the same wrapper as the CLI path below, so both give
identical summaries and exit codes.

```bash
python3 examples/ci/port-gate.py --baseline baseline/ports.json
```

The wrapper runs `portpulse check --json`, appends a Markdown table to
`$GITHUB_STEP_SUMMARY` (or `--summary FILE`), emits one `::error` annotation
per drift class, and passes PortPulse's exit code through:

| Exit | Meaning | Typical action |
| --- | --- | --- |
| `0` | baseline matches | deploy continues |
| `2` | bad arguments, unreadable baseline, unparsable output | fix the pipeline, do not ignore |
| `4` | drift: `missing` / `unexpected` / `changed` / `conflict` | inspect the artifact, then fix or intentionally refresh the baseline |

In GitHub Actions, a `4` fails the step. Keep the raw JSON as an artifact
(`portpulse check --json ...`) so the on-call engineer sees the exact
`sockets`/`conflicts` entries without re-running anything.

For containers, run the gate **inside** the container after the process starts,
or point it at a procfs snapshot:

```bash
docker run --rm --entrypoint sh my-image -c \
  'python3 -m portpulse check --json --baseline /app/baseline/ports.json'
```

## 3. Keep the baseline honest

- **Refresh only after an intentional change.** Regenerating the baseline to
  make a red pipeline green is the same as deleting the test.
- **One baseline per host role** (`web-1`, `worker-1`), not one for the fleet,
  unless the port sets really are identical.
- **Scope noisy hosts.** `--proto tcp --port 8080` keeps node-exporter and
  systemd socket activation out of the picture.
- **Upgrades change `process`.** A rename from `python3` to `gunicorn` is
  `changed`, not `unexpected`; update the baseline in the same PR as the
  service rename.
- **Unattributed sockets are not failures.** As an unprivileged user, PortPulse
  shows `-` for processes it cannot attribute and reports `unattributed` in
  `list`. Run the gate as root (or in the container) when attribution matters.

## Troubleshooting

**Every port is `missing`.** The gate is probably reading a different procfs
(`--proc-root`), or it runs in a sidecar/network namespace that does not own
the service's sockets.

**`changed` for a port nobody touched.** Compare `user` and `process`: systemd
socket activation, a restart under a different unit user, or a container
entrypoint can all change the owner without changing the bind.

**`unexpected` for `:22` or a metrics port.** The base image differs from the
host where the baseline was captured. Either scope the check with `--port`, or
capture the baseline for that image.

**Baseline written on a laptop matches nothing in CI.** Expected: ephemeral
ports, IPv4/IPv6 dual binds and process names differ. Capture the baseline
where the gate runs.
