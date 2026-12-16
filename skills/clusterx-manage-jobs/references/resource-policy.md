# Resource checks

Use `clusterx-preflight --cwd <project> --json` to check the policy source, target match and service health. For a matched deployment, `clusterx-monitor-cli policy --format json` exposes effective limits when `valid` or `using_last_known_good` is true. Report fallback when applicable.

Training limits resolve in this order, with the first applicable source winning.

1. Explicit wrapper `--resource-policy`
2. Effective Monitor policy
3. `CLUSTERX_RESOURCE_POLICY`
4. Bundled defaults in [resource-policy.json](../assets/resource-policy.json)

### GPU training on P

Read `checks.training_policy.tiers` from preflight. The current PT machine
`n2ls.ie.i60b` requires an exact match per task on each node.

| GPU | CPU | Memory (GiB) |
| ---: | ---: | ---: |
| 1 | 14 | 120 |
| 2 | 28 | 240 |
| 4 | 56 | 480 |
| 8 | 112 | 960 |

Use `--gpus-per-task` for cards per node and `--num-nodes` for node count.
Omit CPU and memory when unspecified. Client 5.1 fills either missing field,
then reports `per_node`, `auto_filled` and job totals. For example, two nodes with
four GPUs each require 56 CPU and 480 GiB per node, 112 CPU and 960 GiB total.
Explicit lower or higher values and unsupported counts such as three GPUs
are rejected locally. Explain the required tier and stop if an explicit request
conflicts. Never silently increase the request or change the topology.
A platform HTTP 400 mentioning a workload spec tier is a shape error.
Compare its allowed tiers with Monitor before retrying.

Zero-GPU training uses separate per-node upper limits. Soft group targets
and insufficient current headroom generate advisories.

Use `development` for development machines. Check zero-GPU and one-GPU limits separately, count running instances across both queues, and apply the runtime limit only to one-GPU machines. Inference uses its own optional `inference` thresholds. Null means disabled. Running inference shapes are estimates while scaling. Only the training wrapper blocks invalid training requests. Monitor findings are advisory.
