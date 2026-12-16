"""Generate both release assets from the tracked PT default policy."""

from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
TARGETS = (
    "client/src/clusterx_monitor_cli_assets/resource-policy.json",
    "skills/clusterx-manage-jobs/assets/resource-policy.json",
)


def sync(check=False):
    data = json.loads(
        (ROOT / "config/resource-policy.defaults.json").read_text(encoding="utf-8")
    )
    if set(data) != {
        "schema_version",
        "refresh_seconds",
        "telemetry_lookback_minutes",
        "pending_pressure",
        "development",
        "training",
        "inference",
        "planning",
        "low_utilization",
    }:
        raise ValueError(
            "Unexpected policy fields. Keep private settings outside release assets."
        )
    expected = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    for relative in TARGETS:
        p = ROOT / relative
        if check:
            if p.read_text(encoding="utf-8") != expected:
                raise SystemExit(
                    "Stale " + relative + ". Run scripts/sync_resource_policy.py"
                )
        else:
            p.write_text(expected, encoding="utf-8")


if __name__ == "__main__":
    sync("--check" in sys.argv)
