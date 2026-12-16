# clusterx-monitor-cli

The user-side Monitor and Clusterx command-line client. Install this package
on a cluster development machine; the Clusterx CLI itself remains an external
runtime dependency. It provides `clusterx-monitor-cli`, `clusterx-exec`,
`clusterx-preflight`, and `clusterx-redact` as independently installable
entrypoints.

## Installation

```bash
python3 -m pip install --upgrade /path/to/clusterx_monitor_cli-<version>-py3-none-any.whl
clusterx-monitor-cli --version
```

Build locally with `python3 -m build client` from the repository root.
For a source checkout, `python3 -m pip install --upgrade ./client` also works.
Install the matching Skill archive into the agent's skills directory and
check its VERSION. Keep the previous directory until validation succeeds.
Use `status --format json` to verify the service version and snapshot.
Run `clusterx-preflight --json` on the development machine to see client
version, Monitor compatibility, target match, freshness and active policy.

The Clusterx CLI remains an external prerequisite and is not installed by this
package.

The tested Clusterx baseline is `2026.10.19`; `clusterx-preflight` rejects a
different version. Mount permissions use `--mount-access-mode` / `--access-mode`
and per-mount `access_mode`; an explicit per-mount value wins over global
defaults. The wrapper preserves those arguments and does not rewrite mounts.

## Monitor CLI

Set the shared service URL with `--endpoint` or `CLUSTERX_MONITOR_URL`:

```bash
export CLUSTERX_MONITOR_URL=https://monitor.example
clusterx-monitor-cli status --format json
export CLUSTERX_USER=alice
clusterx-monitor-cli overview --fail-on stale
clusterx-monitor-cli queues
clusterx-monitor-cli pool
clusterx-monitor-cli me --format json
clusterx-monitor-cli groups --format json
clusterx-monitor-cli users --group research
clusterx-monitor-cli tasks --type inference
clusterx-monitor-cli tasks --queue spot
clusterx-monitor-cli pending --mine
clusterx-monitor-cli diagnose <job-id>
clusterx-monitor-cli alerts --mine
clusterx-monitor-cli usage --days 7 --user alice --queue elastic
clusterx-monitor-cli usage --hours 24 --group research --queue spot --format json
```

The Monitor CLI reads the cached PT API. Use JSON for all fields.
The default history scope is elastic. Report coverage and sample start.
A partial placement contributes only its missing cards to waiting demand.
Shared-pool inventory and group soft targets cannot predict job start.
`nodes` shows observed Worker placements. Use `tasks --mine` to filter
your tasks. Fixed node ownership is retired.

## Exit codes

0 means success, 2 invalid input, 3 unavailable service, 4 a matching
`--fail-on` condition. Use `--fail-on stale` when checking capacity.
The client never scans the platform as a fallback.

## Clusterx wrapper

Use the wrapper for configuration precedence, public resource-policy checks,
and secret-safe output:

```bash
clusterx-preflight --cwd <project> --tmpdir <shared-tmpdir>
clusterx-exec --cwd <project> -- list
clusterx-exec --cwd <project> -- get-job <job-id> --workers
clusterx-exec --cwd <project> -- log <job-id> --worker <worker-name>
clusterx-exec --cwd <project> --cluster-user <name> --preview -- run <arguments>
clusterx-exec --cwd <project> -- run <arguments>
```

The preview validates resources without invoking Clusterx. A live run repeats
validation and preserves explicit placement and mount flags. Supply `--cluster-user`
or `CLUSTERX_USER` for projected group allocation. Missing capacity or soft
target excess is advisory. The wrapper skips estimates for unverified targets.

Training resource checks use the effective Monitor policy when
`CLUSTERX_MONITOR_URL` is configured and the public policy is available. An
explicit `--resource-policy` always wins; otherwise the local environment
policy and then the bundled policy are used when Monitor is unavailable. The
wrapper hard-checks both CPU and memory per task before invoking Clusterx.

For P training on `n2ls.ie.i60b`, choose 1, 2, 4 or 8 GPUs per node.
`clusterx-preflight --json` lists the effective tiers in
`checks.training_policy.tiers`. Client 6 fills missing CPU and memory
at 14 cores and 120 GiB per GPU and rejects explicit mismatches.
Use integer GiB or an equivalent value such as `120GiB`.
Zero-GPU training retains its separate upper limits.

```bash
clusterx-exec --preview -- run -N 2 --gpus-per-task 4 bash /shared/train.sh
```

The preview reports the per-node tier, auto-filled flags and total request
of 8 GPUs, 112 cores and 960 GiB. Remove `--preview` for an authorized run.

Use explicit placement filters only when the platform provides suitable hostnames.

## Build and test

```bash
python3 -m build client
pytest -q
```

See [docs/release.md](../docs/release.md) for the combined artifact build.

## PT resource planning

```bash
clusterx-monitor-cli capacity
clusterx-monitor-cli pool --format json
clusterx-monitor-cli plan --nodes 4 --gpus-per-node 8
clusterx-monitor-cli availability --nodes 4 --gpus-per-node 8 --days 7
```

Use the matching server for these read-only requests. Historical rates count valid samples. Capacity is advisory and uses one physical host per requested node.
