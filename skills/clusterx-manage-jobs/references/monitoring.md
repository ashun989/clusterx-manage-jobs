# PT Monitor queries

Set `CLUSTERX_MONITOR_URL` to the team's service origin. Pass `--endpoint` before the command to override it. Use an explicit `--user` or the user's configured `CLUSTERX_USER` for personal requests. Never use the Linux login as a substitute. Prefer JSON and summarize only the requested scope.

| Request | Arguments after `clusterx-monitor-cli` |
| --- | --- |
| Quota and freshness | `overview --format json --fail-on stale` |
| P elastic and CPU spot | `queues --format json` |
| Anonymous shared GPU counts | `pool --format json` |
| Current member, group, requests, alerts and 1/7 day history | `me --format json` |
| Group targets and all configured members including idle accounts | `groups --format json` and `users --group <group> --format json` |
| Training, inference, development | `tasks --type training --format json`, substituting `inference` or `dev` |
| CPU-only development | `tasks --queue spot --format json` |
| Active warnings | `alerts --mine --format json` |
| Unmet demand | `pending --format json` and `diagnose <job-id> --format json` |
| Personal GPU and CPU history | `usage --mine --days 7 --format json` and repeat with `--queue spot` |
| Policy | `policy --format json` |

Each live view reads a cached snapshot. Exit status `0` means success, `2` invalid input, `3` service unavailable, `4` a requested failure condition, and `130` interruption. Check freshness and each queue's completeness. Treat unknown balances as unknown. Resources without clear ownership are never claimed as releasable.

Report the group soft target, current allocation and excess separately. The default group's remainder is already included in `groups`. The soft targets may exceed the queue total. `sharing.coordinate` is one queue-wide advisory. Count only eligible outstanding GPUs up to each group's unused soft target. Use `sharing.demand` and `sharing.excess_groups` for details. A separate `sharing.bottleneck` identifies physical shortages. Neither event assigns responsibility or sends email.

CPU spot machines do not consume P GPU quota. To estimate how many more machines a person could request, compare the queue's `fits` with their remaining instance allowance across both queues. Use the lower value and identify the limiting factor. The `me` result exposes it as `development.additional_standard_machines`. If data is incomplete, report the known bounds only.

History defaults to the elastic queue. Select `--queue spot` for CPU-only development. Use 1–744 hours or 1–31 days. Report the first effective sample, covered duration and units. Distinguish an idle period with valid coverage from absent samples. The average observed wait is the age of tasks still pending at sampling time. GPU compute, memory and power telemetry have separate coverage counts. During warming-up, defer low activity conclusions. Filter with `tasks --finding-category utilization --finding-code utilization.low_gpu_activity --format json`.

For elastic GPU waits, check the fresh snapshot's `scheduling.strategy`, `blocked_tasks`, `blocked_gpu` and `blocker_ids`. Inspect the referenced tasks and each task's `wait_check.comparisons` for outstanding resource gaps. Report `policy_wait` as an inference. BALANCED defers lower priorities while higher priorities wait. STRONG_PRIORITY also enforces FIFO within a priority. HIGH_UTILIZATION permits backfill. Never assume a dispatch order from a stale or incomplete sample or from unknown priority or strategy data.
