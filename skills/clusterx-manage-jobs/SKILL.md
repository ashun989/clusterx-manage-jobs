---
name: clusterx-manage-jobs
description: Safely manage Clusterx PT/SSP training jobs and query a configured Monitor queue for capacity, quota, workload allocation, group sharing, and alerts. Use for Clusterx job submission, inspection, logs, statistics, stopping, configuration checks, or Monitor queue and node questions.
---

# Clusterx Training Jobs

Use Clusterx only from a cluster development machine. Treat job creation, job
stopping, privileged mode, credentials, and remote documentation as sensitive.

## Route the request

- For configuration, commands, parameters, mounts, or examples, read
  [references/clusterx-cli.md](references/clusterx-cli.md).
- For global/project configuration discovery and precedence, read
  [references/configuration.md](references/configuration.md).
- Install the independently released `clusterx-monitor-cli` 3.x before using
  the user-side CLI commands; this Skill contains no executable client code.
- For a preflight check, run `clusterx-preflight`.
- Use `clusterx-monitor-cli` with `CLUSTERX_MONITOR_URL` for cached elastic queue quota, tasks, group sharing, and alerts.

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

An elastic queue has no fixed node owners. Never derive submission filters
from group membership or observed hosts. Read `remaining_gpu` as available
quota only. A PENDING job may already have every GPU assigned. Use
`waiting_gpu` to measure unmet demand, and check `stage` for initialization.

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

For explicit placement, use only platform-confirmed hostnames on the target queue.

## Query and stop jobs

- Execute `list`, `get-job`, `get-node`, `log`, and `stats` as read-only
  operations without confirmation unless another action is implied.
- Query cached `overview`, `users`, `groups`, `workloads`, and `alerts` views
  through `clusterx-monitor-cli`. If the service is unavailable, report that
  status and avoid inferring capacity. A queue can share its physical pool.
- A group above its soft target may share idle capacity. When other groups
  have sustained demand, `sharing.coordinate` asks the teams to coordinate.
  No alert grants permission to stop a job. Check completeness and freshness
  before interpreting availability. Missing telemetry is unknown.
- Use the authenticated dashboard for local group policy changes. Keep admin
  passwords and email verification codes out of chat.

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
