# PT troubleshooting

1. Run `clusterx-monitor-cli status --format json` and inspect snapshot readiness, freshness and errors. On missing or stale measurements report what cannot be determined. Avoid inferring capacity from local device counts.
2. For a known task, run `clusterx-monitor-cli diagnose <job-id> --format json`. If the snapshot lacks the task, check `clusterx-exec --cwd <project> -- get-job <job-id> --workers` for training jobs. A missing task alone cannot establish completion.
3. Compare `stage`, assigned GPUs and unmet demand. A PENDING job with all cards assigned may be initializing. For partial placement, use the remaining request. CPU spot waits use CPU and memory only.
4. Explain `queue`, `pool` or `both` using the reported shortfalls. A full-node request may be `fragmented` even with many idle cards. The shared pool is an anonymous physical inventory. Its oversubscribed budget, unused GPU count and queue headroom are different quantities. Never add them or identify another team as the cause. `no_shortfall` does not guarantee placement. Other constraints and scheduler priorities may apply.
5. For proposed training, inspect the [validated preview](submission.md). Report estimated group use if all requested cards are allocated. Unknown, stale or mismatched targets cannot establish available capacity.
6. If Monitor is down, report the failure and avoid expensive platform-wide inventory scans. Independently requested training operations can continue with the selected fallback policy. Preserve explicit placement filters.
