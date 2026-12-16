# clusterx-monitor-cli

The user-side Monitor and Clusterx command-line client. Install this package
on a cluster development machine; the Clusterx CLI itself remains an external
runtime dependency. It provides `clusterx-monitor-cli`, `clusterx-exec`,
`clusterx-preflight`, and `clusterx-redact` as independently installable
entrypoints.

## Installation

```bash
python3 -m pip install clusterx-monitor-cli
```

The Clusterx CLI remains an external prerequisite and is not installed by this
package.

## Monitor CLI

Set the shared service URL with `--endpoint` or `CLUSTERX_MONITOR_URL`:

```bash
export CLUSTERX_MONITOR_URL=https://monitor.example
clusterx-monitor-cli status --format json
clusterx-monitor-cli overview
clusterx-monitor-cli groups --format json
clusterx-monitor-cli workloads --user alice --format json
clusterx-monitor-cli alerts
clusterx-monitor-cli usage --hours 24 --group research --format json
```

The elastic service exposes GPU targets and observed worker placements.
`remaining_gpu` is quota headroom. There is no fixed group node inventory.
Use the task's `stage` and `waiting_gpu` to distinguish initialization
from a resource shortage. Group status `coordinate` is advisory.

Monitor CLI only reads the Server API. Service-unavailable and stale-snapshot
conditions are reported through the CLI exit status and never trigger a direct
Clusterx fallback.

## Clusterx wrapper

Use the wrapper for configuration precedence, public resource-policy checks,
and secret-safe output:

```bash
clusterx-preflight --cwd <project> --tmpdir <shared-tmpdir>
clusterx-exec --cwd <project> -- list
clusterx-exec --cwd <project> -- get-job <job-id> --workers
clusterx-exec --cwd <project> -- log <job-id> --worker <worker-name>
clusterx-exec --cwd <project> --cluster-user <name> -- run <arguments>
```

The wrapper leaves explicit placement arguments unchanged. Elastic users do not need a node owner identity.

Training resource checks use the effective Monitor policy when
`CLUSTERX_MONITOR_URL` is configured and the public policy is available. An
explicit `--resource-policy` always wins; otherwise the local environment
policy and then the bundled policy are used when Monitor is unavailable. The
wrapper hard-checks both CPU and memory per task before invoking Clusterx.

Use explicit placement filters only when the platform provides suitable hostnames.

## Build and test

```bash
python3 -m build client
pytest -q
```

See [docs/release.md](../docs/release.md) for the combined artifact build.
