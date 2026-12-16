# Clusterx CLI Reference

Source snapshot: Feishu document revision 135, Clusterx `2026.10.19`. This is a
sanitized operational reference cross-checked against installed dynamic help.
Always prefer the installed CLI when it differs from this snapshot.

```bash
clusterx --version
clusterx <command> --help
```

## Installation and configuration

Clusterx runs from a Linux cluster development machine. The authoritative
Feishu document may contain a temporary signed wheel URL; never copy, persist,
or publish that URL. Maintainers use the repository-only installation helper,
while installed Skill users obtain Clusterx through the current internal
distribution channel.

The first invocation initializes configuration. Inspect it with
`clusterx config --show`. The native configuration path is
`~/.config/clusterx.yaml`; required SSP fields include subscription, resource
group, region, workspace, cluster, access-key ID and secret. Queue, image,
RDMA, storage credentials, `tmpdir`, and mounts are conditional or optional.
The selected file and symlink target must have mode `600`.

The `tmpdir` must be mounted at the same absolute path on the development
machine and submitted task because Clusterx writes its generated launch script
there.

## Command map

```text
clusterx config
clusterx get-job
clusterx get-node
clusterx list
clusterx log
clusterx run
clusterx stats
clusterx stop
```

Run Clusterx through `clusterx-exec` so configuration precedence is
preserved and stdout/stderr are redacted.

## `clusterx run`

The positional argument is the command to run. The verified option surface is:

| Option | Meaning | Snapshot default |
| --- | --- | --- |
| `--job-name`, `-J` | SSP job name | `clusterx-root` |
| `--num-nodes`, `-N` | Node count | `1` |
| `--gpus-per-task` | GPUs per task/node | `0` |
| `--cpus-per-task` | CPUs per task/node | `4` |
| `--memory-per-task` | Memory per task in GB | `10` |
| `--include`, `--exclude` | Hostname placement filters | unset |
| `--priority` | `1=NORMAL`, `2=HIGH`, `3=HIGHEST` | `1` |
| `--retry` | Maximum retries | no retry |
| `--no-env` | Do not inherit the current environment | `False` |
| `--environment`, `-e` | Repeatable SSP `KEY=VALUE` setting | unset |
| `--queue`, `--partition`, `-q`, `-p` | Queue | config/default |
| `--cluster-name`, `-C` | Cluster override | config |
| `--machine-type` | Machine specification | unset |
| `--enable-privileged` | Host-root privileged mode | `False` |
| `--sp-block` | A3 logical supernode chip count | unset |
| `--image` | Container image | config/default |
| `--mount`, `--empty-mount` | Repeatable volume mount | config/default |
| `--mount-access-mode`, `--access-mode` | Default mode for mounts without an explicit mode | config/type default |
| `--shm-size-gib` | Shared memory | `64` |
| `--storage-ak-id`, `--storage-ak-secret` | Storage credentials | config/default |

When `CLUSTERX_MONITOR_URL` is configured, the wrapper can read the public
training resource policy. Elastic queues have no fixed group node assignment.
Never infer `--include` or `--exclude` from observed worker placement.

Clusterx `2026.10.19` joins positional command tokens without shell quoting.
Never submit `bash -c`, `bash -lc`, `sh -c`, or equivalent command-string forms.
Invoke an absolute runner script and pass settings through repeated
`-e KEY=VALUE` arguments.

SSP job names must contain 1–32 Unicode characters. Do not add privileged mode
unless the user explicitly requested it. Validate and redact mount JSON before
showing a preview.

When the user explicitly requested submission and the preview matches that
request, execute it directly. Do not ask for a redundant confirmation.

### Training CPU policy and memory

When `CLUSTERX_MONITOR_URL` is set, `clusterx-exec` reads the public policy
from the Monitor and uses its effective values when available. Otherwise it
falls back to `CLUSTERX_RESOURCE_POLICY` or the bundled policy; an explicit
`--resource-policy` always takes precedence. A policy response is effective
when it has a policy object and either `valid` or `using_last_known_good` is
true. Query failure or an invalid response uses the local fallback and is
reported on stderr.

For a GPU task, the inclusive per-task CPU limit is:

```text
cpus_per_task <= gpus_per_task * cpu_per_gpu
```

For a 0-GPU task it is:

```text
cpus_per_task <= zero_gpu_max_cpu_per_node
```

Memory limits use `memory_gib_per_gpu` for GPU tasks and
`zero_gpu_max_memory_gib_per_node` for 0-GPU tasks. Unitless
`--memory-per-task` values are interpreted as GiB by the wrapper; explicit
memory suffixes are normalized to GiB for comparison. Node count never
multiplies per-task limits. The wrapper option `--resource-policy` overrides
Monitor policy, followed by `CLUSTERX_RESOURCE_POLICY` and the bundled policy.

### A3 logical supernodes

Use `--sp-block S` only when the selected cluster and queue provide A3
resources. Let `N` be chips per node and `M` be node count: all values must be
positive; for one node `S=N`; for multiple nodes `N` divides `S` and `S`
divides `N*M`.

## SSP node statistics and pagination

With no `--scope`, `--metric`, or `--job`, `stats` queries one page of nodes
bound to the configured or explicitly selected queue:

```bash
clusterx stats --page-size 100
clusterx stats --page-size 100 --page-token <next-page-token>
```

`--page-size` accepts 1–100 and defaults to 100. Pagination is manual: the
first response prints `total_size` and, when another page exists, an opaque
`next_page_token`. Pass that exact cursor through `--page-token`; do not expose
it in reports. Clusterx does not automatically retrieve subsequent pages.

## SSP Prometheus statistics

```bash
clusterx stats --scope queue --metric all
clusterx stats --scope job --job <exact-job-name> --metric all
```

Supported scopes are workspace, cluster, queue, and job. `--minutes` selects a
positive lookback and defaults to 5. Depending on scope, metrics include CPU,
memory, GPU count/utilization/memory, total and per-device power, bandwidth,
and temperature. Inspect live `stats --help` before constructing a query.
Node-list pagination options do not change Prometheus queries.

## Monitoring service client

Set `CLUSTERX_MONITOR_URL` to the shared v3 service origin. Run
`clusterx-monitor-cli overview --format json` for quota and telemetry,
`clusterx-monitor-cli groups` for sharing and `clusterx-monitor-cli workloads --user alice`
for active and waiting tasks. Alerts are available with `clusterx-monitor-cli alerts`.
The service observes one elastic GPU queue. A worker with an assignment
counts towards the group's usage even if the job is still initializing.
Only the unmet request counts towards waiting demand. No physical node pool
or scheduling plan is available. Use the dashboard to manage subscriptions.

Each query reads a cached snapshot. Exit status `0` means success, `2`
invalid input, `3` service unavailable, `4` a matching `--fail-on` condition,
and `130` interruption. Use `--fail-on stale` to check snapshot freshness.

GPU compute, memory and power telemetry have separate coverage counts.
A missing measurement is unknown. During the warming-up interval, historical
utilization checks are deferred. Query low activity with
`clusterx-monitor-cli workloads --finding-category utilization --finding-code utilization.low_gpu_activity --format json`.
Resources without clear ownership are never claimed as releasable. The
legacy `min-workloads` planning strategy is unavailable for elastic queues.

## Query and stop

Use `list`, `get-job`, `get-node`, `log`, and `stats` as read-only operations.
For Worker discovery use `get-job <job-id> --workers` and inspect live `--page-size`
and pagination help. Use `--scope queue` for queue metrics and
`--scope job --job <exact-job-name>` for workload metrics. Queue and job stats
include CPU, memory, GPU utilization, GPU memory,
power, bandwidth, and temperature metrics depending on scope.

Before `stop`, resolve and display the exact job ID/name. Batch filters are only
allowed when the user explicitly requested that exact batch scope. SSP may
return empty `nodes` and `nodes_ip`; do not invent placement information when
these fields are absent.

### Job details and Workers

Use `clusterx get-job <job-id> --workers` for SSP Worker discovery. Live help
provides page size/token, skip, request ID, filter, and ordering controls.
Worker filters cover name, phase, Pod IP, and host IP; do not expose pagination
tokens or infrastructure addresses unless required by the request.

### Stopping jobs

Clusterx can stop an exact job or select jobs with regex, group, user,
partition, and status filters. Batch stopping is destructive: use filters only
for the exact batch scope requested by the user and list resolved matches
first. Never broaden an exact-job request into a filter.

### SSP realtime and historical logs

Clusterx 2026.8.19 no longer discovers every Pod implicitly. Realtime logs
require one exact Worker returned by `get-job --workers`:

```bash
clusterx get-job <job-id> --workers
clusterx log <job-id> --worker <worker-name> --lines 200
```

If multiple Workers exist, select the one requested instead of guessing.
`--streaming` remains unimplemented for SSP and falls back to the current
realtime response.

Passing any of `--msg`, `--start`, `--end`, or `--hours` selects historical
log search. `--worker` is then an optional filter:

```bash
clusterx log <job-id> --hours 6
clusterx log <job-id> \
  --start 2026-08-18T00:00:00Z --end 2026-08-18T12:00:00Z
clusterx log <job-id> --worker <worker-name> --msg error --hours 24
```

Use explicit ISO 8601 offsets or `Z` to avoid timezone ambiguity. Historical
`--page-size` accepts 1–1000 and defaults to 1000; `--max-pages` defaults to 10
and must be at least 1. The monitor data plane returns at most 10,000 rows for
the same query, so narrow the time range or add Worker/message filters when a
result is truncated. An empty historical result does not prove the task did not
run; check `get-job` independently.

### SSP job-name limit

SSP accepts 1–32 Unicode characters. Validate and shorten the name before
preview; longer names fail before creation with `invalid TrainingJob.Name`.

## Storage and safety

Simple file storage uses `TYPE:ID:MOUNT_PATH[:SUBDIR][:ACCESS_MODE]`; multiple mounts may be
comma-separated. Complex PV_AOSS mounts use one quoted JSON object containing
type, name, endpoint, mount path, subdirectory, and metadata items. Validate
JSON before submission and keep it in one shell argument.

### Mount access modes (2026.10.19)

Use `ro` (read-only), `rw` (read-write), or `unspecified`. JSON and YAML mounts
use the `access_mode` field and accept these aliases or the full SSP enums
`VOLUME_ACCESS_MODE_READ_ONLY`, `VOLUME_ACCESS_MODE_READ_WRITE`, and
`VOLUME_ACCESS_MODE_UNSPECIFIED`.

```bash
--mount 'PV_AFS:<volume-id>:<mount-path>:checkpoint:rw'
--mount 'PV_AFS:<volume-id>:<mount-path>::ro'
--mount '{"type":"PV_AFS","id":"<volume-id>","mount_path":"<mount-path>","access_mode":"ro"},'
--mount-access-mode ro
```

The trailing comma in the JSON example is intentional: with the tested
Cyclopts 4.22.2 dependency, a bare JSON object is decoded to a dict before
Clusterx's `list[str]` validation and fails with `mount.0 ... string_type`.
Keeping a trailing mount separator preserves the string; Clusterx ignores
the empty final entry. Protected YAML config mounts do not need this workaround.

Mode precedence is a mount's own value (CLI shorthand, JSON or config) > CLI
`--mount-access-mode` / `--access-mode` > config `ssp.mount_access_mode` > the
volume-type default. AFS and PV_OCEANSTOR default to read-write; other types
omit the field when no mode is resolved. Explicit `unspecified` is an enum
sent to the service, not a promise of read-only access. Blank strings and null
fall through; invalid nonblank modes, including YAML booleans, fail before
submission rather than silently granting writes.

The mode belongs in segment 5: `...:<mount-path>:ro` is invalid, not shorthand
for read-only. Use an empty fourth segment for no subdirectory. Escape colons
and commas in subdirectories as `\:` and `\,`, and quote the complete argument.
CLI mounts are appended to config mounts; a second mount at the same path is
not a permission override. A global `ro` does not override an explicit config
`rw`. Preserve existing permissions and use separate read-only input and
writable output mounts when requested.

The service rejects mounting the same OceanStor-backed file volume as both
read-only and writable in one training job (`VOLUME_ACCESS_MODE_CONFLICT`),
even at different paths. Use distinct volumes for different modes; do not
add a read-only alias of an already writable volume to test enforcement.

Storage smoke uses `--target-access ALIAS=ro|rw` (repeatable, default `rw`).
Read-only checks require a development-machine fixture, verify its SHA-256,
and require a fresh file creation to fail with a permission/read-only error.
If creation unexpectedly succeeds, the probe is removed and the check fails.
Fixture cleanup belongs to the development machine; writable checks clean up
inside the job. Use `--result-file <shared-json-path>` for retained sanitized
results. JSON records the mode and cleanup owner; a read-only target's
`cleanup: false` means external cleanup is still required.

Never display access keys, secret keys, signed URL credentials, tokens, private
keys, or mount secrets. Prefer protected configuration over inline credentials.
Do not infer real quota from `/oss` FUSE capacity.

Before `run`, verify the queue, cluster, machine type, RDMA, image, node/GPU/CPU/
memory resources, retry, priority, mounts, shared `tmpdir`, runner path, and
privileged mode. Redact the preview and capture the returned job ID for later
`get-job`, `log`, `stats`, or `stop` operations.

## Snapshot change history

| Version | Change |
| --- | --- |
| 2026.6.4 | Added privileged-mode switch |
| 2026.6.9 | Improved cluster-ID configuration and arguments |
| 2026.6.11 | Distinguished D/PT clusters and endpoints |
| 2026.6.12 | Added SSP GPU utilization, memory, power, and temperature stats |
| 2026.7.1 | Added JSON mounts for PV_AOSS and complex volumes |
| 2026.7.28 | Added queue/job SSP metrics and A3 `--sp-block` scheduling |
| 2026.8.11 | Added Worker filters, repeatable mounts, explicit environments, and batch stop filters |
| 2026.8.19 | Fixed realtime logs, added historical log search, and added paginated node statistics |
| 2026.10.19 | Added file-volume access modes, a global mount mode, and the fifth shorthand segment |
