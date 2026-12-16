"""Read only the selected PT target. Never print profile values or parser errors."""

import os
import requests
import yaml

if __package__:
    from . import pt
else:
    import pt


def configured_machine(path):
    """Match the SSP SDK default without exposing any other profile data."""
    try:
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        if config.get("default") == "ssp":
            return config["ssp"].get("machine_type") or None
    except (OSError, ValueError, AttributeError, KeyError, TypeError, yaml.YAMLError):
        pass
    return None


def target_matches(path, board, cluster=None, queue=None):
    if not path:
        return None
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        if doc.get("default") != "ssp":
            return False
        profile = doc["ssp"]
        cluster = cluster or profile.get("cluster")
        queue = queue or profile.get("queue")
        primary = board["queues"]["elastic"]
        if (
            cluster
            and cluster != primary["cluster"]
            or queue
            and queue != primary["name"]
        ):
            return False
        return True if cluster and queue else None
    except (OSError, ValueError, KeyError, AttributeError, TypeError, yaml.YAMLError):
        return None


def read(endpoint, route):
    response = requests.get(
        endpoint.rstrip("/") + "/api/v1/" + route,
        timeout=(2, 4),
        proxies={"http": "", "https": ""},
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("invalid monitor response")
    return data


def inspect_target(
    endpoint, path, user, cluster=None, queue=None, *, check_version=False
):
    result = {"configured": bool(endpoint), "account_configured": bool(user)}
    if not endpoint:
        return result, None
    try:
        if check_version:
            status = read(endpoint, "status")
            version = status.get("version", "")
            result.update(server_version=version, compatible=version.startswith("6."))
            if not result["compatible"]:
                return result, None
        d = pt.prepare(read(endpoint, "dashboard"))
        match = target_matches(path, d, cluster, queue)
        result.update(
            available=True,
            target_match=match,
            stale=d["freshness"]["stale"],
            complete=d["queues"]["elastic"]["complete"],
            generated_at=d["generated_at"],
        )
        if user:
            member = next((m for m in d["users"] if m["user"] == user.lower()), None)
            result["member_found"] = bool(member)
            if member:
                result["group"] = member["group"]
        return result, d
    except (ValueError, KeyError, TypeError, AttributeError, requests.RequestException):
        result.update(available=False)
        return result, None


def policy_env(info):
    if info.get("target_match") is False or info.get("compatible") is False:
        return {**os.environ, "CLUSTERX_MONITOR_URL": ""}
    return os.environ
