# clusterx-monitor-server

The Server is the read-only Monitor service for the elastic GPU queue selected by
the configured Clusterx profile. It collects queue data, evaluates resource
and group policy, stores aggregate history, exposes the HTTP API, and can
optionally serve a built Web directory.

## Elastic inventory

The production collector requires an ELASTIC GPU queue. The v5 snapshot
combines queue quotas, TrainingJob workers, queue-scoped AID/AIR inventory
and workload UID telemetry. AID container addresses do not identify hosts.
A single unambiguous telemetry match is required to display an AID placement.

The same workspace's CPU-only SPOT development machines on cluster-cpu
appear in the inventory with `cpu_spot=true`. Only matching workspace paths
and CPU queues in the same region are eligible. Instance counts include
running development machines on both queues. CPU SPOT tasks are excluded
from GPU wait checks, quota pressure and GPU ranking activity totals.
The dashboard returns separate `queues.elastic` and `queues.spot` balances.
The SPOT quota must match one CPU queue in the workspace. Missing or ambiguous
metadata leaves the balance and the estimated machine count null.
The estimate uses both resource balances and the zero-GPU development limits.
Inference CPU, memory and activity thresholds are optional under `inference`.
They default to off.
The AIR LWS request sums container resources across all replicas, counting
the leader once per group. Running service totals use the requested shape,
which may differ from actual allocation while scaling.

Read `capacity.total_gpu`, `allocated_gpu`, and `remaining_gpu` as quota
counters. The optional `capacity.pool` comes from the cluster linked by the
configured queue. The collector checks the cluster identity, reads the node
count and paginates the cluster node summaries once per poll. It matches the
queue's single machine type and discards all node identifiers. The shared pool view exposes only aggregate counts. A missing, incomplete or inconsistent
inventory yields null without interrupting queue data. The optional read has
an eight-second budget across all pages.

`total_gpu` counts physical cards on matching nodes. `remaining_gpu` sums
unallocated devices on ready, running, unbound nodes without disabled scheduling
or reported GPU faults. `whole_nodes` counts those with all GPUs unallocated.
Neither measure guarantees placement. The queue metadata's
`cluster_capacity.resource_capacities` describes the oversubscribed budget for
assigning quotas to queues. It is reported separately as `quota_total_gpu`
and `quota_remaining_gpu` and is never used to diagnose waiting tasks.
For WAITING and PARTIAL tasks, `wait_check` compares the remaining request
with the local GPU, CPU and memory counters and the shared pool GPU counter.
It excludes assigned workers and suppresses comparisons when attribution is
incomplete. Each comparison is independent. Totals cannot establish the cause
of scheduling delay, physical placement, dispatch order or another team's quota
compliance. Checks are advisory and do not generate policy alerts or email.
Single-role training jobs requesting every GPU on a node also get a
whole-node comparison. It is a necessary GPU condition, not a placement plan.

Worker assignments count even before a training job leaves PENDING. Each task appears
once. Sum `total_gpu` across both workload lists to reconcile its allocation.

| Stage | Snapshot list | GPU accounting |
| --- | --- | --- |
| WAITING | pending_workloads | Unassigned request |
| PARTIAL | pending_workloads | Assigned GPUs count towards group usage. Only the gap contributes to pressure |
| STARTING | workloads | Fully assigned, still initializing |
| RUNNING | workloads | Assigned resources and live telemetry |
| TERMINATING | workloads | Training workers still holding GPUs during shutdown. No waiting demand |

GPU targets are advisory. `burst` means a group is sharing capacity above its
target. `coordinate` requires other groups to have unmet demand crossing
the configured job count and wait threshold. The alert requests coordination
and takes no scheduling action. Incomplete attribution suppresses coordination
and makes readiness fail. A temporary telemetry gap is reported separately.

Keep `node_allocation.enabled` false and omit node lists. Use multiples of
eight for numeric GPU targets. Snapshots expose configured
member accounts to dashboard viewers, including those with no tasks. The
default group includes only currently observed unlisted accounts. Its
optional `remainder` target is the nonnegative difference between the queue
quota and explicit targets. Excess targets produce a warning and are never
rescaled automatically. Use a separate history database for each queue.

## Configuration

`serve` requires protected Clusterx, resource-policy, group-policy and admin
configuration paths:

```bash
clusterx-monitor serve \
  --clusterx-config ~/.config/clusterx.yaml \
  --policy-config config/resource-policy.local.json \
  --group-config config/groups.local.yaml \
  --auth-config config/admin.local.yaml \
  --history-db ~/.clusterx-monitor/elastic-history.sqlite3 \
  --host 127.0.0.1 --port 8765
```

The resource and group files are hot-reloaded as a complete last-known-good
pair. Initial missing or invalid files enter authenticated `setup-required`
mode. The Web administrator uses revision checks, atomic replacement, backups,
CSRF protection and audit records. Administrator passwords are stored as
Argon2id hashes.

Initialize or rotate the administrator credentials interactively:

```bash
clusterx-monitor admin init \
  --auth-config config/admin.local.yaml \
  --username clusterx-admin
```

Keep credentials and private group membership files mode `600`. The service
supports `--allowed-host` for non-loopback access and `--allowed-origin` when
the Web is deployed separately. Put HTTPS and authentication at a trusted
reverse proxy before exposing the service beyond its controlled network.

## API-only and bundled Web modes

The installed Server is API-only by default. To serve a Web build from the same
process, add:

```bash
--static-dir /path/to/web-dist
```

For separate deployment, publish the Web archive with Nginx or another static
server and set its `config.js` API endpoint. See [deploy/README.md](../deploy/README.md)
for Docker and systemd templates.

## Runtime endpoints

- `/healthz`: process health;
- `/readyz`: snapshot readiness;
- `/metrics`: Prometheus text metrics;
- `/api/v1/...`: snapshots, policy, history, access and administration APIs;
- Fixed node access returns HTTP 410. The placement solver and plan routes have been removed.
- `GET /api/v1/dashboard` serves a cached board summary with an ETag.
- `GET /api/v1/task/{uid}?snapshot_id=...` pins worker and card details to a retained snapshot.
- `GET /api/v1/analytics?start=...&end=...&scope=group&name=...` accepts Unix seconds,
  a queue, group or user scope and up to 31 days. Omit name for queue scope.

- `/api/v1/events`: snapshot update stream.

- `GET /api/v1/resource-usage` uses the same time and scope parameters as
  analytics. Use `fleet=elastic` with `kind=all|trainingJob|aid|air`, or
  `fleet=spot` with `kind=all|aid`. Values are sampled allocations and requested
  shapes for running development and inference workloads. Waiting time is the
  observed age of pending requests, weighted by duration, across samples.
  Coverage excludes incomplete queue samples, absent members and gaps beyond
  two polling intervals. New counters begin at the first v5 sample.

## Build and test

```bash
python3 -m build server
pytest -q
```

The repository test suite uses simulated Clusterx gateways and does not submit
jobs to the real cluster. See [docs/development.md](../docs/development.md) and
[docs/release.md](../docs/release.md) for repository-wide checks and release
packaging.

## Email subscriptions

The dashboard is anonymous. A verified PJLab mailbox can follow any visible
workload and manage that mailbox's own subscriptions. The browser gets an
independent 30-day mailbox session. All routes below are under
`/api/v1/subscriptions` and documented in the service OpenAPI schema.

| Method and route | Behavior |
| --- | --- |
| `GET /capabilities` | Whether following is exposed, the applicable stable event codes and allowed queue thresholds. |
| `POST /challenge` | Queues an email code and returns `challenge_id`. It expires after 10 minutes and permits five verification attempts. |
| `POST /verify` | Accepts `challenge_id`, `code` and optional `target: {kind, uid}`. Sets the email session and follows the optional target with defaults. |
| `GET /account`, `PUT /account` | Read or replace the verified mailbox's optional rule for a visible account. An empty account disables it. Explicit task changes and cancellations take precedence. |
| `GET /session`, `POST /logout` | Read the masked address and the CSRF token, or close this browser session. Existing subscriptions continue. |
| `GET /` (base path) | List the current mailbox's subscriptions and preferences. |
| `GET /{kind}/{uid}`, `PUT /{kind}/{uid}`, `DELETE /{kind}/{uid}` | Read its summary, follow or update, or cancel. An empty PUT body uses the preset for a new follow and preserves existing preferences. An explicit body replaces preferences. |
| `POST /unsubscribe` | Verifies a link token and idempotently cancels its subscription. The browser displays a confirmation page before making this request. |

Write requests require the configured same origin. Session writes also require
the `X-CSRF-Token` from the email session. Responses are private and use
`Cache-Control: no-store`. The scoped cookie uses HttpOnly and SameSite Strict,
with Secure when the configured origin uses HTTPS. On the current isolated PT
HTTP endpoint, browser codes and sessions travel over plaintext HTTP. SMTP
always uses certificate-verified TLS.

Use `workload_uid` with `kind` for subscriptions. The optional additive field
represents the verified Clusterx identity and is consistent across the Pending
and running views. Preserve existing `workload_id` links. Replace settings
with a JSON body such as `{"events":["job.failed","queue.wait"],"queue_minutes":30}`.
An explicit empty events array keeps the task followed.

Training jobs default to platform-confirmed `job.failed`. Running, completed
and stopped are separate events. Pending alerts accept 30, 60 or 120 minutes
and require a complete Pending inventory. AID and AIR expose supported policy
and device signals without a default email event. GPU alerts require enough
samples and full current GPU attribution for the selected metric; they use PT's
effective low-activity policy and do not interpret missing data as idle.
Explicit platform end times and observed rule transitions are delivered only
after the corresponding preference was enabled. Duplicate events are collapsed,
and recovered conditions can trigger again.

Run the simulated HTTP, mail, lifecycle and privacy example with
`python -m pytest -q tests/test_notifications.py`. It uses temporary private
SQLite data, fake mailbox addresses and simulated SMTP. See the deployment guide
for running the background worker in simulation mode.

## V5 data flow

The PT process uses `clusterx.py` for SDK calls, `elastic.py` for inventory,
`rules.py` and `sharing.py` for policy, `runtime.py` for refresh, and
`dashboard.py` for the typed board projection. Legacy collector and reserved
evaluation are isolated for historical regression tests. No solver is installed.
The board publishes one encoded summary per snapshot. SSE clients receive a
snapshot identifier and periodic health events. Reconnects can reuse the ETag.

The local SQLite history upgrade is additive. Back up live SQLite files with the
SQLite backup API. Keep history private because it now contains account and group
identifiers and task UID transitions. No log content is stored. Usage samples
cascade when their point expires. Reading v3 points provides queue trends only.
GPU hours integrate the previous sample for up to two poll periods, clipped to
the query window. Utilization is weighted by reporting cards and sample duration.
Incomplete attribution excludes the group and user sample. The wait distribution
counts the longest observed wait per sample. These are operational estimates.
The default retention is 30 days subject to point and size limits.

To benchmark an isolated instance listening on loopback port 18765, run
`python scripts/bench_preview.py`. The script requests only local read endpoints.
