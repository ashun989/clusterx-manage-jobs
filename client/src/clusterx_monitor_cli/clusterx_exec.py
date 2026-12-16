#!/usr/bin/env python3
"""Run Clusterx with the resolved global or project configuration."""

from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
from importlib.resources import files as resource_files
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Mapping

import requests
import yaml

if __package__:
    from . import advice, pt
else:
    import advice, pt

try:
    from .config_resolver import inspect_config, resolve_config
    from .redact import redact
except ImportError:  # pragma: no cover - supports direct local script execution
    from config_resolver import inspect_config, resolve_config
    from redact import redact


SHELL_INTERPRETERS = {"bash", "dash", "ksh", "sh", "zsh"}
try:
    DEFAULT_RESOURCE_POLICY = Path(
        resource_files("clusterx_monitor_cli_assets").joinpath("resource-policy.json")
    )
except (ModuleNotFoundError, FileNotFoundError):
    DEFAULT_RESOURCE_POLICY = (
        Path(__file__).resolve().parents[1]
        / "clusterx_monitor_cli_assets"
        / "resource-policy.json"
    )
DEFAULT_IDENTITY_CONFIG = Path(
    "~/.config/clusterx-manage-jobs/identity.yaml"
).expanduser()
MONITOR_URL_ENV = "CLUSTERX_MONITOR_URL"
CLUSTERX_USER_ENV = "CLUSTERX_USER"


def _resource_option(clusterx_args: list[str], name: str, default: str) -> str:
    value = default
    index = 1
    while index < len(clusterx_args):
        argument = clusterx_args[index]
        if argument == "--":
            break
        if argument == name:
            if index + 1 >= len(clusterx_args):
                raise ValueError(f"{name} requires a value")
            value = clusterx_args[index + 1]
            index += 2
            continue
        prefix = name + "="
        if argument.startswith(prefix):
            value = argument[len(prefix) :]
        index += 1
    return value


def _training_limits(payload: object) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    if not isinstance(payload, dict):
        raise ValueError("resource policy must be an object")
    try:
        training = payload["training"]
        if not isinstance(training, dict):
            raise TypeError("training must be an object")
        cpu_per_gpu = Decimal(str(training["cpu_per_gpu"]))
        memory_gib_per_gpu = Decimal(str(training.get("memory_gib_per_gpu", 120)))
        zero_gpu_max_cpu = Decimal(str(training["zero_gpu_max_cpu_per_node"]))
        zero_gpu_max_memory = Decimal(
            str(training.get("zero_gpu_max_memory_gib_per_node", 240))
        )
    except (KeyError, TypeError, InvalidOperation) as error:
        raise ValueError(f"cannot load resource policy: {error}") from error
    for name, value in (
        ("cpu_per_gpu", cpu_per_gpu),
        ("memory_gib_per_gpu", memory_gib_per_gpu),
        ("zero_gpu_max_cpu_per_node", zero_gpu_max_cpu),
        ("zero_gpu_max_memory_gib_per_node", zero_gpu_max_memory),
    ):
        if not value.is_finite() or value <= 0:
            raise ValueError(f"resource policy {name} must be positive")
    return cpu_per_gpu, memory_gib_per_gpu, zero_gpu_max_cpu, zero_gpu_max_memory


def _load_training_policy(path: Path) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"cannot load resource policy: {error}") from error
    return _training_limits(payload)


def _load_monitor_training_policy(
    endpoint: str,
) -> tuple[Decimal, Decimal, Decimal, Decimal] | None:
    try:
        response = requests.get(
            endpoint.rstrip("/") + "/api/v1/policy",
            timeout=(3, 5),
            proxies={"http": "", "https": ""},
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            return None
        effective_policy = payload.get("policy")
        if not isinstance(effective_policy, dict):
            return None
        if not payload.get("valid") and not payload.get("using_last_known_good"):
            return None
        return _training_limits(effective_policy)
    except (requests.RequestException, ValueError):
        return None


def _resolve_training_policy(
    explicit_path: str | None,
    *,
    environment: Mapping[str, str] | None = None,
) -> tuple[tuple[Decimal, Decimal, Decimal, Decimal], str]:
    env = os.environ if environment is None else environment
    if explicit_path:
        return _load_training_policy(Path(explicit_path)), "explicit --resource-policy"

    endpoint = env.get(MONITOR_URL_ENV, "").strip()
    if endpoint:
        remote = _load_monitor_training_policy(endpoint)
        if remote is not None:
            return remote, "Monitor"

    local_path = env.get("CLUSTERX_RESOURCE_POLICY", "").strip()
    if local_path:
        return _load_training_policy(Path(local_path)), "CLUSTERX_RESOURCE_POLICY"
    return _load_training_policy(DEFAULT_RESOURCE_POLICY), "bundled default"


def _memory_gib(value: str) -> Decimal:
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([kmgtpe]i?b?|b)?\s*", value, re.I)
    if not match:
        raise ValueError(
            "--memory-per-task must be a non-negative number with an optional memory unit"
        )
    amount = Decimal(match.group(1))
    unit = (match.group(2) or "").lower()
    decimal_prefixes = {
        "k": 1,
        "kb": 1,
        "m": 2,
        "mb": 2,
        "g": 3,
        "gb": 3,
        "t": 4,
        "tb": 4,
        "p": 5,
        "pb": 5,
        "e": 6,
        "eb": 6,
    }
    binary_prefixes = {
        "ki": 1,
        "kib": 1,
        "mi": 2,
        "mib": 2,
        "gi": 3,
        "gib": 3,
        "ti": 4,
        "tib": 4,
        "pi": 5,
        "pib": 5,
        "ei": 6,
        "eib": 6,
    }
    if unit in decimal_prefixes:
        amount *= Decimal(1000) ** decimal_prefixes[unit] / (Decimal(1024) ** 3)
    elif unit in binary_prefixes:
        amount *= Decimal(1024) ** (binary_prefixes[unit] - 3)
    elif unit not in {"", "b"}:
        raise ValueError(f"unsupported --memory-per-task unit: {unit}")
    elif unit == "b":
        amount /= Decimal(1024) ** 3
    if not amount.is_finite() or amount < 0:
        raise ValueError("--memory-per-task must be a non-negative finite value")
    # An unqualified numeric value is interpreted as GiB, as specified by the
    # Monitor policy-facing wrapper contract.
    if not unit:
        amount = Decimal(match.group(1))
    return amount


def _validate_training_resources(
    clusterx_args: list[str],
    limits: tuple[Decimal, Decimal, Decimal, Decimal],
) -> str | None:
    if not clusterx_args or clusterx_args[0] != "run":
        return None
    try:
        gpu_text = _resource_option(clusterx_args, "--gpus-per-task", "0")
        cpu_text = _resource_option(clusterx_args, "--cpus-per-task", "4")
        memory_text = _resource_option(clusterx_args, "--memory-per-task", "10")
        gpus = Decimal(gpu_text)
        cpus = Decimal(cpu_text)
        memory = _memory_gib(memory_text)
    except (ValueError, InvalidOperation) as error:
        return f"invalid Clusterx training resources: {error}"
    if not gpus.is_finite() or gpus < 0 or gpus != gpus.to_integral_value():
        return "invalid Clusterx training resources: --gpus-per-task must be a non-negative integer"
    if not cpus.is_finite() or cpus < 0:
        return (
            "invalid Clusterx training resources: --cpus-per-task must be non-negative"
        )
    cpu_per_gpu, memory_per_gpu, zero_gpu_max_cpu, zero_gpu_max_memory = limits
    maximum = zero_gpu_max_cpu if gpus == 0 else gpus * cpu_per_gpu
    if cpus > maximum:
        rule = (
            "zero_gpu_max_cpu_per_node" if gpus == 0 else "gpus_per_task × cpu_per_gpu"
        )
        return (
            f"refusing Clusterx run: {cpus:g} CPU exceeds the per-task limit "
            f"{maximum:g} for {gpus:g} GPU ({rule})"
        )
    memory_maximum = zero_gpu_max_memory if gpus == 0 else gpus * memory_per_gpu
    if memory > memory_maximum:
        rule = (
            "zero_gpu_max_memory_gib_per_node"
            if gpus == 0
            else "gpus_per_task × memory_gib_per_gpu"
        )
        return (
            f"refusing Clusterx run: {memory:g} GiB memory exceeds the per-task limit "
            f"{memory_maximum:g} GiB for {gpus:g} GPU ({rule})"
        )
    return None


def _unsafe_shell_command(clusterx_args: list[str]) -> tuple[str, str] | None:
    """Return a shell and command-string option that Clusterx cannot preserve."""
    if not clusterx_args or clusterx_args[0] != "run":
        return None

    for index, argument in enumerate(clusterx_args[:-1]):
        shell = Path(argument).name
        if shell not in SHELL_INTERPRETERS:
            continue
        for option in clusterx_args[index + 1 :]:
            if not option.startswith("-") or option == "--":
                break
            flags = option.lstrip("-")
            if "c" in flags:
                return shell, option
    return None


def _configured_cluster_user(
    endpoint: str, explicit: str | None, path: Path
) -> str | None:
    if explicit is not None and explicit.strip():
        return explicit.strip()
    configured = os.environ.get(CLUSTERX_USER_ENV, "").strip()
    if configured:
        return configured
    if not path.is_file():
        return None
    if path.is_symlink():
        raise ValueError(
            f"cluster user identity configuration must not be a symlink: {path}"
        )
    mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        raise ValueError(
            f"cluster user identity configuration permissions are unsafe: {path}; require 600"
        )
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        raise ValueError(
            "cluster user identity configuration must have schema_version 1"
        )
    users = payload.get("cluster_users")
    if not isinstance(users, dict):
        raise ValueError(
            "cluster user identity configuration must contain cluster_users"
        )
    value = users.get(endpoint.rstrip("/"))
    return str(value).strip() if value is not None and str(value).strip() else None


def _option(args, names, default=None):
    value = default
    for i, arg in enumerate(args[1:], 1):
        if arg == "--":
            break
        for name in names:
            if arg == name:
                if i + 1 >= len(args):
                    raise ValueError(f"{name} requires a value")
                value = args[i + 1]
            elif arg.startswith(name + "="):
                value = arg[len(name) + 1 :]
            elif len(name) == 2 and arg.startswith(name):
                value = arg[2:]
    return value


def _summary(args, board, user, info):
    nodes = int(_option(args, ("--num-nodes", "-N"), "1"))
    if nodes <= 0:
        raise ValueError("--num-nodes must be positive")
    gpu = int(Decimal(_resource_option(args, "--gpus-per-task", "0")))
    cpu = float(_resource_option(args, "--cpus-per-task", "4"))
    memory = float(_memory_gib(_resource_option(args, "--memory-per-task", "10")))
    result = dict(
        nodes=nodes, gpu=gpu * nodes, cpu=cpu * nodes, memory_gib=memory * nodes
    )
    if board and info.get("target_match") is True:
        try:
            result = pt.estimate(
                board, user.lower() if user else None, nodes, gpu, cpu, memory
            )
            result["generated_at"] = board["generated_at"]
        except (KeyError, TypeError, AttributeError):
            result["advisory"] = "Monitor 数据不完整，跳过余量估算"
    elif info.get("configured"):
        result["advisory"] = "Monitor 不可用或目标队列未匹配，跳过余量估算"
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", help="Explicit Clusterx YAML path")
    parser.add_argument("--cwd", help="Project directory used for local discovery")
    parser.add_argument(
        "--resource-policy",
        help="Explicit local resource policy; overrides Monitor and environment policies",
    )
    parser.add_argument("--cluster-user", help="Clusterx account for group estimates")
    parser.add_argument(
        "--identity-config",
        default=str(DEFAULT_IDENTITY_CONFIG),
        help="local cluster user identity mapping",
    )
    parser.add_argument(
        "--preview",
        action="store_true",
        help="Validate a run and return a JSON resource summary without invoking Clusterx",
    )
    parser.add_argument("clusterx_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()

    clusterx_args = args.clusterx_args
    if clusterx_args[:1] == ["--"]:
        clusterx_args = clusterx_args[1:]
    if not clusterx_args:
        parser.error("pass Clusterx arguments after --")

    unsafe_shell = _unsafe_shell_command(clusterx_args)
    if unsafe_shell is not None:
        shell, option = unsafe_shell
        print(
            "refusing unsafe Clusterx run command: "
            f"{shell} {option} loses command-string argument boundaries because "
            "Clusterx joins command arguments without shell quoting; invoke an "
            "absolute runner script instead (for example, "
            "'bash /absolute/path/runner.sh') and pass environment variables "
            "with repeated '-e KEY=VALUE' options",
            file=sys.stderr,
        )
        return 2

    if args.preview and clusterx_args[0] != "run":
        parser.error("--preview applies to run only")
    selection = resolve_config(explicit=args.config, cwd=args.cwd)
    inspection = inspect_config(selection)
    if not inspection["exists"]:
        print(
            f"Clusterx config not found ({selection.source}): {selection.path}",
            file=sys.stderr,
        )
        return 2
    if not inspection["permissions_safe"]:
        print(
            f"Clusterx config permissions are unsafe: {selection.path}; require 600",
            file=sys.stderr,
        )
        return 2

    if clusterx_args[0] == "run":
        endpoint = os.environ.get(MONITOR_URL_ENV, "").strip()
        try:
            user = (
                _configured_cluster_user(
                    endpoint, args.cluster_user, Path(args.identity_config).expanduser()
                )
                if endpoint
                else None
            )
        except (OSError, ValueError, yaml.YAMLError):
            user = None
            print(
                "warning: identity unavailable, skipping group estimate",
                file=sys.stderr,
            )
        try:
            cluster = _option(clusterx_args, ("--cluster-name", "-C"))
            queue = _option(clusterx_args, ("--queue", "--partition", "-q", "-p"))
            info, board = advice.inspect_target(
                endpoint, selection.path, user, cluster, queue
            )
            limits, source = _resolve_training_policy(
                args.resource_policy, environment=advice.policy_env(info)
            )
            print(f"resource policy source: {source}", file=sys.stderr)
            if endpoint and source not in ("Monitor", "explicit --resource-policy"):
                print(
                    "warning: Monitor policy unavailable, invalid or unmatched; using local resource policy",
                    file=sys.stderr,
                )
            error = _validate_training_resources(clusterx_args, limits)
            if error:
                raise ValueError(error)
            summary = _summary(clusterx_args, board, user, info)
            summary["policy_source"] = source
            if args.preview:
                print(json.dumps(summary, ensure_ascii=False))
                return 0
            print(
                "resource estimate: " + json.dumps(summary, ensure_ascii=False),
                file=sys.stderr,
            )
        except (ValueError, InvalidOperation, OverflowError) as error:
            print(redact(str(error)), file=sys.stderr)
            return 2
    binary = shutil.which("clusterx")
    if not binary:
        print("clusterx is not installed or not on PATH", file=sys.stderr)
        return 2
    print(
        f"Clusterx config: {selection.source} ({selection.path})",
        file=sys.stderr,
    )
    env = os.environ.copy()
    env["CLUSTERX_CFG_PATH"] = str(selection.path)
    completed = subprocess.run(
        [binary, *clusterx_args],
        env=env,
        text=True,
        capture_output=True,
        errors="replace",
    )
    sys.stdout.write(redact(completed.stdout))
    sys.stderr.write(redact(completed.stderr))
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
