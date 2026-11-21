---
name: clusterx-manage-jobs
description: Safely manage Clusterx PT/SSP training jobs and query a configured Monitor queue for capacity, quota, group-node placement, alerts, and scheduling suggestions. Use for Clusterx job submission, inspection, logs, statistics, stopping, configuration checks, or Monitor queue and node questions.
---

# Clusterx Training Jobs

Use Clusterx only from a cluster development machine. Treat job creation, job
stopping, privileged mode, credentials, and remote documentation as sensitive.

## Route the request

- For configuration, commands, parameters, mounts, or examples, read
  [references/clusterx-cli.md](references/clusterx-cli.md).
- For global/project configuration discovery and precedence, read
  [references/configuration.md](references/configuration.md).
- Install the independently released `clusterx-monitor-cli` 2.x before using
  the user-side CLI commands; this Skill contains no executable client code.
- For a preflight check, run `clusterx-preflight`.
- When `CLUSTERX_MONITOR_URL` is configured, node placement policy is checked
  before `run`; resolve the identity from explicit `--cluster-user`, then
  `CLUSTERX_USER`, then the protected local identity mapping. Never use
  `$USER`; the value is the caller-supplied Clusterx identity.
- For queue capacity, per-user/group usage, policy alerts, node fragmentation,
  cached monitoring, or full-node scheduling simulation, run
  `clusterx-monitor-cli`. It is a thin read-only client for the
  configured `clusterx-monitor` service and never connects to Clusterx directly.
- Run Clusterx through `clusterx-exec --cwd <project> --`
  so project configuration overrides the persistent global configuration and
  Clusterx stdout/stderr are redacted before they are returned.
- Clusterx Monitor is additive and read-only against Clusterx. Its authenticated
  administrator may modify only local policy files. Never route job creation,
  listing, full details, statistics, or stopping through the monitor. The sole
  lifecycle exception is its explicitly triggered realtime log preview for one
  snapshot-validated training Worker; it is available to every Monitor viewer
  but is never prefetched, cached, streamed, or a replacement for `clusterx log`.
- For command or JSON redaction, pipe the content to `clusterx-redact`; never
  pass secrets as script arguments.

When node allocation is disabled by the Monitor administrator, its access
response explicitly reports that the policy is disabled and exposes all nodes
in the configured queue; do not add `--include` or other node restrictions for
that reason. When it is enabled, `clusterx-monitor-cli nodes --mine` uses
`--user` or `CLUSTERX_USER` and returns the caller's effective group pool.
Placement findings
are advisory by default; when the owner group has active group-local pending
pressure, both `placement.outside_owned_pool` and
`placement.quota_borrowed` findings become violations and propagate to the
Workload's user and alerts. Unknown pressure keeps the finding as a warning
with unknown evidence. Cross-group placement does not waive quota. Pending
Workloads have no node placement and therefore do not produce placement
warnings.

## Act on user authorization

- Treat an explicit user request as authorization for the actions and exact
  targets it names. Do not ask for a redundant confirmation after showing a
  preview or risk summary.
- Ask only when required parameters are missing, the target is ambiguous, or
  the next action materially expands the requested scope or risk. Examples
  include choosing among partial job-name matches or adding privileged mode
  when the user did not request it.
- Continue through safe, in-scope steps without pausing. Authentication that
  requires the user to complete an external login is an unavoidable pause, not
  a confirmation step.

## Check prerequisites

1. Require Linux on a cluster development machine and Python 3.10 or newer.
   Run `clusterx-preflight --cwd <project> --tmpdir <configured-tmpdir>`.
2. If `clusterx` is missing, report that it is a required runtime dependency.
   Direct the user to the current company-internal Clusterx distribution
   channel and recommend an isolated Python/Conda environment. Do not attempt
   to fetch, install, or update Clusterx from this Skill.
3. If configuration is missing, guide the user through `clusterx` interactive
   configuration or copy `assets/clusterx.example.yaml` to a protected config
   and fill it locally. Never ask the user to paste secrets into chat.
4. Run `clusterx-exec` with `--version`, `--help`, and the requested
   subcommand's `--help`. Prefer the installed CLI over the reference snapshot
   and report material differences. This Skill requires the tested Clusterx
   version 2026.10.19. Resolve a preflight version mismatch before job operations;
   do not emulate the new mount options on older versions.
5. Require a shared `tmpdir` mounted at the same path on the development
   machine and job.

## Submit a job

1. Collect the command, job name, queue, image, node count, GPUs, CPUs, memory,
   mounts, and any retry, include/exclude, RDMA, cluster, machine type,
   `sp-block`, or privileged settings.
2. For SSP, require a non-empty job name of at most 32 Unicode characters.
   Shorten it before previewing; the service rejects longer names before job
   creation.
3. Resolve the public resource policy before previewing a training submission.
   If `CLUSTERX_MONITOR_URL` is set, run `clusterx-monitor-cli policy --format
   json` and use its `policy` object when `valid` or `using_last_known_good` is
   true. The Monitor's effective training CPU and memory limits are then the
   Skill's current source of truth. If the endpoint is unset, unavailable, or
   has no effective policy, use a per-command `--resource-policy` file first,
   then `CLUSTERX_RESOURCE_POLICY`, then the bundled `assets/resource-policy.json`.
   An explicit `--resource-policy` always wins over Monitor policy.
   `clusterx-exec` applies the same precedence and hard-blocks training CPU or
   memory violations before invoking Clusterx. GPU tasks use inclusive
   `cpu_per_gpu` and `memory_gib_per_gpu` per-task limits; 0-GPU tasks use
   `zero_gpu_max_cpu_per_node` and `zero_gpu_max_memory_gib_per_node`. Never
   multiply per-node limits by `--num-nodes`. If local fallback is used because
   Monitor policy could not be read, report that source to the user.
4. Validate mounts. Accept `TYPE:ID:PATH[:SUBDIR][:ACCESS_MODE]` or a JSON
   object with an optional `access_mode`. Keep JSON quoted as one shell argument;
   append a trailing comma inside that argument to avoid the tested CLI's JSON
   coercion bug (see the CLI reference).
   Use `::ro` when no subdirectory is needed. A per-mount mode overrides the
   global `--mount-access-mode` / `--access-mode`, which overrides the config
   `ssp.mount_access_mode`; unspecified AFS and PV_OCEANSTOR mounts default to
   read-write. Preserve configured permissions unless the user requests a
   change. Read the mount examples in the CLI reference for aliases and pitfalls.
   The service rejects mixed read-only/read-write mounts of the same file volume
   even at different paths; use distinct volumes when different modes are needed.
   When a smoke manifest declares `target_source: clusterx_config`, resolve
   the selected protected config, derive generic runtime targets from every
   `PV_AFS` and `PV_AOSS` `mount_path`, and never ask the user to supply those
   paths. Do not display the generated target arguments. Require at least one
   configured mount of each type requested by the manifest. Resolve each target's
   effective access mode and pass repeated `--target-access ALIAS=ro|rw` to the
   storage smoke. A read-only target needs the deterministic `payload.bin` fixture
   prepared from the development machine at
   `<mount>/.clusterx-smoke/<run-id>/<alias>/payload.bin`; its checks read that
   fixture and require a fresh write to be denied. Clean its fixture from the
   development machine after the job. Never change a read-only mount to writable
   just to run the test. An unspecified non-file volume is not proof of either
   permission: report the tested expectation and inspect runtime evidence.
5. Invoke a runner by absolute path, such as
   `bash /absolute/path/to/runner.sh`, and pass runtime settings through
   repeated `-e KEY=VALUE` options. Never use `bash -c`, `bash -lc`, or the
   corresponding command-string mode of another shell: Clusterx 2026.10.19
   joins command arguments without preserving shell quoting, and the wrapper
   rejects these unsafe forms before submission.
6. Build the `clusterx run` command without executing it.
7. Pipe previews built outside the wrapper through `clusterx-redact`.
8. Show the redacted command plus a concise resource and risk summary.
9. If the user explicitly requested submission and the command matches that
   request, execute it without another confirmation. If the user requested
   only a preview, stop after the preview.
10. Do not add `--enable-privileged` unless the user explicitly requested it.
   Ask before adding it later because that expands the authorized risk.
11. Capture the job ID and report the initial status without exposing
   credentials.
12. Suggest the relevant `get-job`, `log`, or `stats` follow-up.

For SSP placement, `--include` and `--exclude` accept lowercase Kubernetes
hostnames, not ECP node names. Derive a valid IPv4 address such as
`10.140.62.215` as `host-10-140-62-215`. Prefer the Monitor node `hostname`
field and use `host_ip` only for the same deterministic fallback; never invent
a hostname when the IP is missing or invalid.

## Query and stop jobs

- Execute `list`, `get-job`, `get-node`, `log`, and `stats` as read-only
  operations without confirmation unless another action is implied.
- Use `clusterx-monitor-cli overview|users|groups|nodes|workloads|alerts` for cached
  monitoring views and `clusterx-monitor-cli watch --count N --format jsonl` for a
  bounded stream of complete snapshots. The service must already be running at
  the configured endpoint; it may be deployed on another development machine
  and shared by all clients. Never fall back to an ad-hoc live collection when
  it is unavailable.
- Use `clusterx-monitor-cli nodes --mine` with `--user <cluster-user>` or
  `CLUSTERX_USER` to resolve the explicitly named user's group-owned nodes. When the administrator has
  disabled node allocation, the same command returns all queue nodes and says
  that the access scope is `all`; no user name is required in that mode.
- Workload views expose resource creation time and normalized priority when the
  Clusterx resource API provides them. Pending TrainingJob creation time is the
  initial queue-age anchor; it is not a later retry/requeue transition. Pending
  AID and AIR resources are included when their queue-scoped resource APIs
  return them. Pressure is unknown if any pending source is incomplete or a
  pending queue-age timestamp is unavailable. Missing priorities remain unknown
  and must not be inferred from submission defaults.
- With Clusterx 2026.8.19, monitor collection follows `next_page_token` to read
  the complete bound-node inventory. Repeated cursors, duplicate node identity,
  changing totals, truncated pages, or a changed before/after node signature
  invalidate the refresh instead of publishing a partial snapshot.
- Workload detail logs in the Web UI are lazy: opening a workload performs no
  log request. Any Monitor viewer clicking **Load logs** for an exact Worker
  fetches the latest 200 lines as a bounded realtime preview. The browser pages
  that response locally, defaults to 20 lines on the last page, and preserves
  the selected Worker, page size, and page across snapshot and manual log
  refreshes. The response is `no-store` and never enters snapshots, SSE events,
  history, or reports.
- Group GPU, CPU, and memory quotas are independent. An omitted or null quota
  is unlimited for that resource; only `default.gpu_quota` may use `remainder`.
  Numeric GPU quotas must be multiples of 8. The `default` group's members are
  derived as the current known users not explicitly assigned to another group;
  keep its persisted `members` list empty.
- Policy output uses structured findings. Filter list views with
  `--finding-category`, `--finding-code`, and `--tag` (comma-separated within
  each option), or use `--violations-only`. A finding has a stable code,
  category, status, tags, observed values, limits, and optional history window.
- Node allocation is queue-wide and advisory. Every live queue node has one
  public effective owner when enabled; an unassigned node belongs to `default`.
  Every running workload on another group's node produces a placement finding.
  Compare the group's current remaining GPU quota with the sum of GPU on all
  foreign placements: sufficient or unlimited quota produces
  `placement.outside_owned_pool`, while insufficient remaining quota produces
  `placement.quota_borrowed`. Physical free capacity in the group's own pool is
  diagnostic evidence and does not change this classification. These findings
  are warnings by default and become violations when the owner group reaches
  group-local pending pressure, computed with the same `min_wait_minutes` and
  `min_jobs` thresholds as queue pressure. Unknown pressure remains a warning.
  Borrowing never suppresses quota findings. Pending workloads have no node
  placement and never receive placement warnings.
- Monitor resource/group editing is an administrator-only service capability,
  not a Clusterx CRUD operation. Never request or transmit the administrator
  password through the Skill. The operator initializes it interactively with
  `clusterx-monitor admin init`; the Web UI writes only validated local policy
  files and cannot submit, stop, or mutate Clusterx workloads.
- Cold-start node allocation proposals are also administrator-only and are
  preview operations, not scheduling permissions. The Web editor can request
  workload-first, GPU-first, or user-first alternatives pinned to a snapshot
  and group revision. Each feasible proposal assigns every current queue node
  to exactly one group and matches every finite numeric GPU quota exactly with
  aggregate node capacity; heterogeneous node sizes may be combined. The
  proposal minimizes impact to running workloads and compares known aggregate
  pending GPU, CPU, and memory demand with each group's assigned node capacity.
  Pending demand gaps are aggregate indicators, not proof that each per-node
  task shape will fit. Incomplete pending sources or unknown request shapes
  must be surfaced with the proposal. CPU-only and memory-only running
  workloads also count toward workload impact. A
  remainder quota is resolved against the current queue snapshot; if its
  resolved value is not a multiple of 8, all proposals are infeasible with a
  diagnostic;
  unknown/unattributed running workloads are shown as excluded context. A
  proposal must be reviewed and saved through the structured group editor, and
  it must not be applied after its snapshot or group revision is stale.
- For requests such as "why can 2 x 8 GPU not schedule", run
  `clusterx-monitor-cli plan --nodes 2 --gpus-per-node 8`. Add per-node CPU and memory
  only when the requested workload specifies them. Use repeated `--strategy`
  values from `min-gpu|min-workloads|min-users`, plus
  `--candidate-scope fragmented|full|all`, `--candidate-node-scope
  all|selected_group_nodes|other_group_nodes`, `--placement-relation
  any|owned_only|foreign_only|mixed|includes_foreign`, `--alternatives 1..10`,
  and workload, user, group, or over-quota filters as requested. The two
  group-relative node scopes require repeated `--node-group` filters. `--group`
  filters candidate Workloads independently. To restrict
  coordination candidates by structured warnings or violations, add repeated
  `--finding-category`, `--finding-code`, or `--finding-tag`. Every result is based on an
  identified cached snapshot and is a coordination candidate, never permission
  to stop anything. Exact and heuristic results must be labeled accurately.
- Plan search uses CP-SAT. Treat `search_seconds` as the total budget shared by
  requested strategies. Report each strategy status and termination reason;
  `OPTIMAL` is proven, `FEASIBLE` is an independently verified incumbent, and
  a greedy fallback remains heuristic. `candidate_scope` limits nodes that may
  satisfy the target even when a selected workload spans other nodes.
  `candidate_node_scope` independently limits effective group ownership, while
  `placement_relation_scope` selects workloads by owned, foreign, or mixed
  placements. With node allocation disabled, only `all` and `any` are valid;
  non-default ownership filters are rejected. Pending workloads have no
  placement and do not match placement filters.
- When plan CPU or memory is omitted, report the resolved target derived from
  the planning profile pinned in that snapshot. Explain that node effective,
  stranded, and blocked values are relative to this standard profile and are
  not universal scheduling impossibility claims. Report attribution-excluded
  nodes/workloads and never use them or unknown-owner resources as release
  candidates.
- GPU compute, memory, and power telemetry are observational. They may be shown
  with coverage counts but must never affect capacity attribution or default
  candidate ranking. Unattributed node resources remain visible and are never
  claimed as releasable.
- The low-activity rule evaluates currently running GPU `trainingJob`, `aid`,
  and `air` workloads after 60 minutes. The shipped policy uses sample-weighted
  24-hour compute utilization or capacity/time-weighted memory utilization at
  or below 20%, OR sample-weighted average per-GPU power at or below 25% of a
  configurable 400 W reference (100 W/card). `low_utilization.gpu_power_limit_w`
  is a queue-wide calculation reference, not a hardware power setting;
  `gpu_power_threshold_pct` is nullable and omission/null disables the power rule
  for older configurations. Compute/memory retain their paired availability
  requirement; power is evaluated independently. Missing values are not zero;
  partial evaluation is labeled `partial` and can still produce a finding.
  Zero-GPU workloads are not applicable and short-running workloads warm up.
  The Web UI displays power percentages in tables and overview, and total watts,
  percentage, reference watts and sample counts in details;
  sample count is not GPU coverage. Power never changes capacity attribution
  or default candidate ranking.
- For SSP Worker discovery, use `get-job <job-id> --workers`; use the live-help
  pagination, filter, and ordering options when the result set is large. Treat
  Worker fields as runtime observations and do not infer missing nodes.
- With Clusterx 2026.8.19, realtime SSP logs require an exact Worker. Discover
  it first, then use `log <job-id> --worker <worker-name> [--lines N]`. If the
  job has multiple Workers and the request does not identify one, show the
  candidates and ask which log to read. `--streaming` is not implemented for
  SSP and only falls back to the current realtime log response.
- Trigger historical SSP logs with `--hours N` or an explicit ISO 8601
  `--start/--end` interval. `--worker` and `--msg` narrow the query. Prefer an
  explicit timezone, use `--page-size 1..1000` and `--max-pages >= 1`, and
  narrow the time range or filters when the same query would exceed the
  service limit of 10,000 rows. An empty result proves only that the selected
  range and filters matched no retained log records.
- With no `--scope`, `--metric`, or `--job`, `stats` returns one page of queue
  nodes. Use `--page-size 1..100` and feed its opaque `next_page_token` into
  `--page-token` to fetch the next page; pagination is manual. The wrapper
  preserves this exact cursor for follow-up calls, but never include it in a
  user-facing report.
- For SSP Prometheus statistics, use `--scope queue` for configured queue
  summaries and `--scope job --job <exact-job-name>` for a workload. Read live
  help for the supported metrics and keep queue/job identifiers out of reports.
- SSP job details may return empty `nodes` and `nodes_ip`, and `get-node` may
  not provide a fallback. Never invent node or log data. For jobs requiring
  observable progress, write sanitized status/results to approved shared
  storage and state that this is a fallback rather than stdout/stderr.
- Before `stop`, resolve and display the exact job ID/name. Stop it directly
  when the user explicitly requested that exact target. If a partial name has
  no unique exact resolution, show the candidates and ask the user to choose;
  never infer a destructive target.
- Clusterx 2026.8.11 and later support batch `stop` filters. Use them only when
  the user explicitly requests that exact batch scope. Preview the matching
  jobs before executing; never broaden an exact-target request into a regex,
  group, user, partition, or status filter.
- Use the wrapper's redacted output when presenting command results. Pass any
  text obtained outside the wrapper through `clusterx-redact`.

## Safety rules

- Never reveal `ak_secret`, `secret_key`, `access_key`, signed URL credentials,
  service tokens, or private configuration values.
- Require the selected global or project configuration target to have no
  group/other permissions. Never merge configs or create a temporary config.
- Do not schedule automatic synchronization.
- Do not submit or stop jobs unless the user requested that action and the
  target is exact. Do not enable privileged mode unless the user explicitly
  requested it.
- Do not assume `/oss` capacity reported by FUSE is a real quota.
