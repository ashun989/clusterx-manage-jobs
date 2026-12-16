# Monitor Web

The Web package is the read-only Monitor dashboard plus the authenticated
administrator editor for the local resource and group policies.

## Using the dashboard

我的用量 lists all configured accounts by group and current default-group
accounts. Idle members can see their group's usage and remaining soft target.
Click a group to browse members and their usage. 仅活跃成员 limits the list to
accounts with tasks, including those still waiting for GPUs.
The selection is a local viewing preference. The mailbox session controls
subscriptions independently. Filter by group, account, stage or free text.
Expand a task for worker placements, per-card metrics, logs and email settings.
The overview shows recent GPU assignments. Historical analysis includes 7-day,
30-day and custom ranges. Exports include queue-wide group and member tables
and the selected object's chart series. Subgroup history starts with v4.
Task links use the UID of the current task. Logs are fetched only on request.

The two overview cards use separate platform quota counters. The CPU spot
estimate divides the remaining CPU and memory by the respective zero-GPU
limits and rounds the lower value down. Select 查看开发机 for job requests.
Resource history starts at v5 deployment. The chart and CSV show actual
coverage. The GPU ranking uses the existing history.
The notification center can auto-follow a selected account after mailbox
verification. This is opt-in, with a maximum of 100 follows per mailbox.
Only events enabled for that workload type can produce mail. The task type filter also includes inference deployments and all
development instances. Following a task and enabling mail are distinct states.

The shared-pool tile shows unallocated GPUs on eligible nodes of the same
machine type, physical card count and fully GPU-free nodes. Expand it to see
the separate oversubscribed quota budget and the local queue limits. Only
the node counters are used for shared GPU and whole-node comparisons. Queueing hints
on waiting tasks compare the outstanding request against the current snapshot.
They do not identify other tenants, trigger mail or predict a start time.

Soft targets allow groups to share idle capacity. The dashboard reports an
advisory if other groups have waited beyond the configured threshold with
outstanding GPU demand. Only authenticated administrators can save changes
to local group membership and targets.

## Configuration

The generated `dist/config.js` contains the API endpoint configuration. For a
separate static deployment, set `apiBaseUrl` to the Monitor Server URL:

```js
window.__CLUSTERX_MONITOR_CONFIG__ = {
  apiBaseUrl: "https://monitor.example",
};
```

You can also set `developer` in the deployed `config.js` to display contact
details in the footer. These fields are visible to every dashboard visitor.
Keep real values in the private deployment configuration, outside Git.

```js
window.__CLUSTERX_MONITOR_CONFIG__.developer = {
  name: "Example",
  feishuOpenId: "ou_example",
  email: "dev@example.org",
};
```

Prepend a release to [CHANGELOG.md](CHANGELOG.md) when publishing the Web package.
Use a `## x.y.z · YYYY-MM-DD` heading, a short summary, and one paragraph of detail
separated by blank lines. The build checks the most recent heading against
`VERSION` and includes only the newest three entries in the dashboard.
The footer links to the public repository even without a configured contact.

When the Web origin differs from the API origin, configure the Server with the
same origin using one or more `--allowed-origin` options.

## Build

Run `npm ci` and `npm run build`. Serve `dist` with the v5 service on the same
origin for cookie-based verification and subscriptions.

## Development

```bash
npm test -- --run
npm run build
```

The Web component version is maintained in `VERSION` and `package.json`; use
the repository version checker to validate their consistency.

## Local development without Clusterx

Run `npm run dev` and open the printed URL with `?demo=1`. This development-only
mode uses synthetic fixtures, disables mail and admin access, and makes no
requests to the queue. Regenerate `src/generated.ts` after editing the API by
running `python scripts/generate_dashboard_types.py` from the repository root
with the server dependencies installed. The generator uses an isolated npm
command so it does not constrain the app's TypeScript version.
