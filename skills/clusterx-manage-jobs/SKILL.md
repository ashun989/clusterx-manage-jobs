---
name: clusterx-manage-jobs
description: Manage PT/SSP Clusterx training jobs and inspect PT Monitor GPU quotas, shared capacity, CPU spot development machines, inference deployments, usage, alerts and queue delays. Use for training previews, submissions, exact stops, Worker logs, mount permissions, preflight and resource questions.
---

# Clusterx on PT

Use the standalone Client v6 with a v6 server. Check `clusterx-monitor-cli --version` if the installed client is uncertain. The Skill includes no executable client. Codex and Antigravity can use the same files.

## Plan P training

Read [planning](references/planning.md) for questions about whole hosts, fragmentation, how many nodes fit, historic availability and capacity reminders. Use the same target and account as the proposed run. A plan is read-only and grants no permission to submit or to subscribe.

## Choose the data source

- For quota, resource availability, accounts, history, cached tasks or alerts, follow [monitoring](references/monitoring.md). Query the configured Monitor from a machine with access. A read-only Monitor question needs no Clusterx login.
- For pending jobs or missing data, follow [troubleshooting](references/troubleshooting.md). Report observation time and uncertainty.
- For a training preview or submission, follow [submission](references/submission.md) and [resource policy](references/resource-policy.md). Check the per-node training tiers in preflight. For GPU jobs, let the wrapper fill omitted CPU and memory. Run the preview with the same arguments as the proposed run.
- For project configuration, installation, identity and mount precedence, see [configuration](references/configuration.md). Keep credentials and private configuration values out of chat.
- For current job state, Worker discovery, historical logs, stats or stopping, see [Clusterx CLI](references/clusterx-cli.md). Use `clusterx-exec --cwd <project> -- <command>` on a Linux development machine. Consult installed help for command details. Pass external previews through `clusterx-redact` on stdin.

## Scope

Do not ask for a redundant confirmation when the user has authorized the precise operation. If a submission is explicitly requested and matches the validated preview, execute it without another confirmation. For a preview alone, stop after the summary. Do not add privileged mode or change storage access without explicit authorization.

Resolve the exact target before stopping a job. Stop it directly when the user requested that exact target. If the name is ambiguous, ask which ID to use. Preview the matching set for a requested batch `stop` and keep the requested scope. Check the actual job state before retrying an uncertain creation or stop.

Monitor observes resources. Its alerts never authorize stopping a task. Keep mailbox verification and administrator edits in the Web dashboard. Never derive placement filters from group membership or observed Worker hosts.
