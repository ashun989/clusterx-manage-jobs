# Resource planning

Use the configured PT Monitor and report its sample time. No scheduler calls are needed.

- `clusterx-monitor-cli capacity --format json` returns per-node tiers and queue headroom. Standard GPU capacity converts CPU and GiB to card equivalents. It may be below nominal GPU quota.
- `clusterx-monitor-cli pool --format json` returns anonymous shapes. Count each physical host at most once for a multi-node job. Whole means every GPU is free. Usable also checks CPU and memory. No host IDs or external jobs are exposed.
- `clusterx-monitor-cli plan --nodes 4 --gpus-per-node 8 --format json` compares one request with one snapshot and includes projected soft group usage when CLUSTERX_USER or --user is supplied. Never add queue and pool counts, sum tier rows, or treat soft targets as scheduler limits. Compare per-node shortages before suggesting a smaller topology. Preserve explicit resource constraints. Wait for the user to choose a different topology.
- `clusterx-monitor-cli availability --nodes 4 --gpus-per-node 8 --days 7 --format json` reports observed sample frequency. State actual coverage and unknown samples. This does not predict waiting time.
- For partially placed tasks use `diagnose` to evaluate outstanding workers only. A shortage cannot identify outside groups or prove why the scheduler is waiting. Incomplete or stale data is unknown.
- Verified users can set or cancel one capacity watch per queue in the planning screen. A repeat watch needs another observed shortage before rearming and a 30-minute cooldown. Notifications do not reserve resources.

Before an authorized submission, recheck preflight and run the exact wrapper preview described in [submission](submission.md).
