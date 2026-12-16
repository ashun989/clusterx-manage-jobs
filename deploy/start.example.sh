#!/usr/bin/env bash
# Install under the protected state directory as start.sh and customize paths.
set -euo pipefail
umask 077
export PT_MONITOR_STATE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PT_MONITOR_PROJECT="$(cd "$PT_MONITOR_STATE/../.." && pwd)"
export PT_MONITOR_PYTHON=/opt/monitor/bin/python
export PT_MONITOR_GROUP_CONFIG="$PT_MONITOR_STATE/groups.local.yaml"
export CLUSTERX_CONFIG="$HOME/.config/clusterx/clusterx.yaml"
export CLUSTERX_MONITOR_NOTIFICATIONS_DIR="$HOME/.config/pt-monitor/notifications"
export PT_MONITOR_HOST=0.0.0.0 PT_MONITOR_PORT=8765
export PT_MONITOR_PUBLIC_URL=http://monitor.example:8765
export PYTHONDONTWRITEBYTECODE=1
release=$(cat "$PT_MONITOR_STATE/release")
[[ "$release" =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ ]]
export PT_MONITOR_RELEASE="$PT_MONITOR_PROJECT/.clusterx-monitor/releases/$release"
exec bash "$PT_MONITOR_STATE/monitor-control" "${1:-start}" "${@:2}"
