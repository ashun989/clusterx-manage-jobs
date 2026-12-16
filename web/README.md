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
Queue charts show assigned cards over 1, 6 or 24 hours. Historical coverage
begins when this queue's history database is created.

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

When the Web origin differs from the API origin, configure the Server with the
same origin using one or more `--allowed-origin` options.

## Build

Run `npm ci` and `npm run build`. Serve `dist` with the v3 API on the same
origin for cookie-based verification and subscriptions.

## Development

```bash
npm test -- --run
npm run build
```

The Web component version is maintained in `VERSION` and `package.json`; use
the repository version checker to validate their consistency.
