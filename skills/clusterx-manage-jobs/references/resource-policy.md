# Resource checks

Use `clusterx-preflight --cwd <project> --json` to check the policy source, target match and service health. For a matched deployment, `clusterx-monitor-cli policy --format json` exposes effective limits when `valid` or `using_last_known_good` is true. Report fallback when applicable.

Training limits resolve in this order, with the first applicable source winning.

1. Explicit wrapper `--resource-policy`
2. Effective Monitor policy
3. `CLUSTERX_RESOURCE_POLICY`
4. Bundled defaults in [resource-policy.json](../assets/resource-policy.json)

Use `training` for each training task. Positive GPU count multiplies the per-GPU CPU and memory limits. Zero-GPU training uses its own per-node limits. Check inclusive limits before multiplying by node count for the job total. Soft group targets and insufficient current headroom generate advisories.

Use `development` for development machines. Check zero-GPU and one-GPU limits separately, count running instances across both queues, and apply the runtime limit only to one-GPU machines. Inference uses its own optional `inference` thresholds. Null means disabled. Running inference shapes are estimates while scaling. Only the training wrapper blocks invalid training requests. Monitor findings are advisory.
