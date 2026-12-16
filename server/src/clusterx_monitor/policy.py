from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import stat
from threading import RLock
from typing import Any, Iterable

import yaml
from pydantic import ValidationError

from .auth import _atomic_write
from .models import GroupConfig, PolicyConfig


STATUS_DEFINITIONS = {
    "compliant": {"description": "All applicable policy checks are within their inclusive limits.", "propagation": "Does not raise the status of a parent object."},
    "warning": {"description": "A policy finding needs attention but is not currently a violation.", "propagation": "Remains visible on the affected workload and propagates to its user summary."},
    "burst": {"description": "A group is above quota while no qualifying pending pressure is active.", "propagation": "Propagates from a group to its current users, but is not a violation."},
    "violation": {"description": "A policy rule is violated, or a group is above quota while pending pressure is active.", "propagation": "Workload findings propagate to the user; user findings remain user-scoped; quota findings propagate from group to user."},
    "unknown": {"description": "The available inventory or telemetry is insufficient to reach a policy conclusion.", "propagation": "A group quota unknown state propagates to its users; missing history alone does not."},
    "pending": {"description": "The workload is queued and is not evaluated as a running workload.", "propagation": "Pending jobs contribute to pressure only after the configured wait and count thresholds."},
}


SNAPSHOT_SCHEMA_VERSION = 2


RULE_CATALOG = [
    {"code": "quota.development.instances_per_user", "category": "quota", "applies_to": "user", "title": "Development instances per-user limit", "description": "A known user may have at most the configured number of active aid development instances; equality is compliant."},
    {"code": "resource.development.gpu_limit", "category": "resource-shape", "applies_to": "aid", "title": "Development GPU limit", "description": "Development instances may use zero or one GPU; more GPUs are a violation."},
    {"code": "resource.development.cpu_limit", "category": "resource-shape", "applies_to": "aid", "title": "Development CPU per-node limit", "description": "CPU is checked per development instance against the separate zero-GPU and one-GPU limits."},
    {"code": "resource.development.memory_limit", "category": "resource-shape", "applies_to": "aid", "title": "Development memory per-node limit", "description": "Memory is checked per development instance against the separate zero-GPU and one-GPU limits."},
    {"code": "resource.development.cpu_unknown", "category": "resource-shape", "applies_to": "aid", "title": "Development CPU unavailable", "description": "Missing CPU attribution is unknown and never treated as zero."},
    {"code": "resource.development.memory_unknown", "category": "resource-shape", "applies_to": "aid", "title": "Development memory unavailable", "description": "Missing memory attribution is unknown and never treated as zero."},
    {"code": "resource.development.placement_unknown", "category": "resource-shape", "applies_to": "aid", "title": "Development placement unavailable", "description": "Missing placement attribution is unknown and never treated as zero."},
    {"code": "runtime.development.one_gpu_limit", "category": "runtime", "applies_to": "aid", "title": "One-GPU development runtime limit", "description": "Only one-GPU development instances have a runtime limit; equality is compliant."},
    {"code": "resource.training.tier", "category": "resource-shape", "applies_to": "trainingJob", "title": "GPU training tier", "description": "Match the machine's exact GPU, CPU and GiB request per task."},
    {"code": "resource.training.cpu_ratio", "category": "resource-shape", "applies_to": "trainingJob", "title": "Training CPU-to-GPU ratio", "description": "Each task/node may request at most GPU count times cpu_per_gpu; zero-GPU tasks use a separate limit."},
    {"code": "resource.training.memory_ratio", "category": "resource-shape", "applies_to": "trainingJob", "title": "Training memory-to-GPU ratio", "description": "Each task/node may request at most GPU count times memory_gib_per_gpu; zero-GPU tasks use a separate limit."},
    {"code": "resource.training.cpu_unknown", "category": "resource-shape", "applies_to": "trainingJob", "title": "Training CPU unavailable", "description": "Missing CPU attribution is unknown and never treated as zero."},
    {"code": "resource.training.memory_unknown", "category": "resource-shape", "applies_to": "trainingJob", "title": "Training memory unavailable", "description": "Missing memory attribution is unknown and never treated as zero."},
    {"code": "resource.training.placement_unknown", "category": "resource-shape", "applies_to": "trainingJob", "title": "Training placement unavailable", "description": "Missing placement attribution is unknown and never treated as zero."},
    {"code": "quota.gpu", "category": "quota", "applies_to": "group", "title": "Group GPU quota", "description": "Usage above quota is burst without pending pressure and violation with active pressure; equality is compliant."},
    {"code": "quota.cpu", "category": "quota", "applies_to": "group", "title": "Group CPU quota", "description": "CPU usage is checked only when the group explicitly configures cpu_quota."},
    {"code": "quota.memory", "category": "quota", "applies_to": "group", "title": "Group memory quota", "description": "Memory usage is checked only when the group explicitly configures memory_quota_gib."},
    {"code": "quota.cpu.unknown", "category": "quota", "applies_to": "group", "title": "Group CPU quota unavailable", "description": "A configured quota with missing CPU usage is unknown and never treated as zero."},
    {"code": "quota.memory.unknown", "category": "quota", "applies_to": "group", "title": "Group memory quota unavailable", "description": "A configured quota with missing memory usage is unknown and never treated as zero."},
    {"code": "utilization.low_gpu_activity", "category": "utilization", "applies_to": "GPU workload", "title": "Historical low GPU activity", "description": "Historical compute, capacity/time-weighted memory, or enabled sample-weighted per-GPU power percentage is at or below its inclusive threshold."},
    {"code": "node.idle", "category": "node-classification", "applies_to": "node", "title": "Idle node", "description": "The schedulable node has no allocated GPU, CPU, or memory."},
    {"code": "node.gpu_full", "category": "node-classification", "applies_to": "node", "title": "GPU-full node", "description": "All GPUs are allocated."},
    {"code": "node.fragmented", "category": "node-classification", "applies_to": "node", "title": "Fragmented node", "description": "The node is partially allocated and its free GPU capacity remains usable for the configured standard planning profile."},
    {"code": "node.cpu_memory_blocked", "category": "node-classification", "applies_to": "node", "title": "CPU/memory-blocked node", "description": "Raw free GPUs exceed the number usable for the configured standard planning profile; smaller explicit requests may still fit."},
    {"code": "attribution.resource_excess", "category": "attribution", "applies_to": "node", "title": "Inconsistent resource attribution", "description": "Pod-attributed resources exceed node allocated resources; the node and touching workloads are excluded from planning."},
    {"code": "quota.pending_pressure", "category": "quota", "applies_to": "queue", "title": "Pending pressure", "description": "Pressure becomes active when the configured number of queue-scoped pending workloads individually reach the wait threshold; 0-GPU jobs count. Missing source coverage or queue timestamps make pressure unknown."},
    {"code": "placement.outside_owned_pool", "category": "placement", "applies_to": "running workload", "title": "Outside owned node pool", "description": "A running workload uses another group's node while its remaining GPU quota can cover all GPU placed on foreign nodes; the finding becomes a violation when the owner group has active pending pressure."},
    {"code": "placement.quota_borrowed", "category": "placement", "applies_to": "running workload", "title": "Insufficient-quota borrowed node", "description": "A running workload uses another group's node while its remaining GPU quota cannot cover all GPU placed on foreign nodes; the finding becomes a violation when the owner group has active pending pressure, and borrowing does not waive quota findings."},
    {"code": "placement.owner_unknown", "category": "placement", "applies_to": "running workload", "title": "Node owner unknown", "description": "At least one running placement references a node without an effective owner while node allocation is enabled."},
    {"code": "placement.assignment_stale", "category": "placement", "applies_to": "node allocation", "title": "Stale node assignment", "description": "A configured node is not present in the current queue inventory."},
    {"code": "placement.assignment_capacity_insufficient", "category": "placement", "applies_to": "group", "title": "Assigned node capacity insufficient", "description": "The effective nodes assigned to a group have less GPU capacity than its finite quota."},
]


def _load_mapping(path: Path, label: str) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{label} root must be a mapping")
    return payload


def load_policy(path: str | Path, group_path: str | Path) -> PolicyConfig:
    policy_path = Path(path)
    groups_path = Path(group_path)
    try:
        mode = stat.S_IMODE(groups_path.resolve(strict=True).stat().st_mode)
    except OSError as error:
        raise ValueError(f"private group configuration is unavailable: {error}") from error
    if mode & 0o077:
        raise ValueError("private group configuration permissions must be 600")

    policy_payload = _load_mapping(policy_path, "resource policy")
    group_payload = _load_mapping(groups_path, "group policy")
    if "groups" in policy_payload:
        raise ValueError("resource policy must not contain private groups")
    unexpected = set(group_payload) - {"schema_version", "node_allocation", "groups"}
    if unexpected:
        raise ValueError("group policy contains unsupported fields: " + ", ".join(sorted(unexpected)))
    if group_payload.get("schema_version") != policy_payload.get("schema_version"):
        raise ValueError("resource and group policy schema versions do not match")
    merged = {
        **policy_payload,
        "node_allocation": (
            group_payload.get("node_allocation")
            or policy_payload.get("node_allocation")
            or {"enabled": False}
        ),
        "groups": group_payload.get("groups"),
    }
    return PolicyConfig.model_validate(merged)


class ConfigConflictError(ValueError):
    pass


def _default_resource_mapping() -> dict[str, Any]:
    payload = PolicyConfig(groups={
        "default": GroupConfig(gpu_quota="remainder", members=()),
    }).model_dump(mode="json")
    payload.pop("groups")
    payload.pop("node_allocation")
    return payload


def _default_group_mapping() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "node_allocation": {"enabled": False},
        "groups": {"default": {"gpu_quota": "remainder", "members": []}},
    }


def _serialized_group(group: GroupConfig) -> dict[str, Any]:
    value = group.model_dump(mode="json", exclude_none=True)
    if not group.nodes:
        value.pop("nodes", None)
    return value


MISSING_CONFIG = b"clusterx-monitor:missing-config:v1"


def _bytes_revision(payload: bytes | None) -> str:
    return hashlib.sha256(payload if payload is not None else MISSING_CONFIG).hexdigest()


def _parse_config_text(kind: str, text: str) -> dict[str, Any]:
    try:
        payload = json.loads(text) if kind == "resource" else yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as error:
        raise ValueError(str(error)) from error
    if not isinstance(payload, dict):
        raise ValueError(f"{kind} configuration root must be a mapping")
    return payload


class PolicyManager:
    """Hot-reload a policy atomically, retaining the last valid version."""

    def __init__(
        self, path: str | Path, group_path: str | Path, *,
        allow_unconfigured: bool = False, audit_path: str | Path | None = None,
    ) -> None:
        self.path = Path(path)
        self.group_path = Path(group_path)
        self._lock = RLock()
        self._policy: PolicyConfig | None = None
        self._mtimes_ns: tuple[int, int] | None = None
        self.error: str | None = None
        self.audit_error: str | None = None
        self.audit_path = Path(audit_path).expanduser().resolve() if audit_path else self.path.parent / "admin-audit.local.jsonl"
        if not self.reload(force=True) and not allow_unconfigured:
            raise ValueError(f"initial policy configuration is invalid: {self.error}")

    @property
    def configured(self) -> bool:
        with self._lock:
            return self._policy is not None

    @property
    def policy(self) -> PolicyConfig:
        with self._lock:
            if self._policy is None:
                raise RuntimeError(f"no valid policy loaded: {self.error}")
            return self._policy

    @property
    def policy_revision(self) -> str | None:
        with self._lock:
            if self._policy is None:
                return None
            payload = json.dumps(
                self._policy.model_dump(mode="json"), ensure_ascii=False,
                sort_keys=True, separators=(",", ":"),
            ).encode("utf-8")
            return hashlib.sha256(payload).hexdigest()

    def reload(self, *, force: bool = False) -> bool:
        try:
            mtimes_ns = (self.path.stat().st_mtime_ns, self.group_path.stat().st_mtime_ns)
            if not force and mtimes_ns == self._mtimes_ns:
                return False
            policy = load_policy(self.path, self.group_path)
        except (OSError, ValueError, ValidationError, yaml.YAMLError) as error:
            with self._lock:
                self.error = str(error)
            return False
        with self._lock:
            self._policy = policy
            self._mtimes_ns = mtimes_ns
            self.error = None
        return True

    def public_status(self, *, known_users: Iterable[str] | None = None) -> dict[str, Any]:
        with self._lock:
            policy = self._policy.model_dump(mode="json") if self._policy else None
            if policy is not None:
                normalized_known_users = {
                    str(user).strip().lower() for user in (known_users or ()) if str(user).strip()
                }
                explicit_members = {
                    member
                    for name, group in self._policy.groups.items()
                    if name != "default"
                    for member in group.members
                }
                policy["groups"] = {
                    name: {
                        "gpu_quota": group.gpu_quota,
                        "cpu_quota": group.cpu_quota,
                        "memory_quota_gib": group.memory_quota_gib,
                        "nodes": list(group.nodes),
                        "member_count": (
                            len(normalized_known_users - explicit_members)
                            if name == "default" and known_users is not None
                            else len(group.members)
                        ),
                    }
                    for name, group in self._policy.groups.items()
                }
            return {
                "valid": self._policy is not None and self.error is None,
                "using_last_known_good": self._policy is not None and self.error is not None,
                "error": self.error,
                "audit_error": self.audit_error,
                "policy": policy,
                "training_tiers": self._policy.training.tiers() if self._policy else [],
                "status_definitions": STATUS_DEFINITIONS,
                "rule_catalog": RULE_CATALOG,
                "evaluation_behavior": {
                    "configuration_error": "Missing or invalid initial files enter authenticated setup-required mode. A later hot-reload error keeps the complete last-known-good resource and group policy.",
                    "pending_pressure_unavailable": "An incomplete pending inventory or any unavailable queue timestamp makes pending pressure unknown instead of inactive.",
                    "historical_telemetry_unavailable": "The snapshot is still published, historical low-utilization evaluation is skipped, and a telemetry warning is emitted.",
                    "historical_scope": "Only currently running GPU trainingJob, aid, and air workloads are evaluated; no completed-workload history is stored.",
                    "development_instance_limit": "Only active aid workloads with known owners count toward the per-user development instance limit; the finding remains user-scoped.",
                    "group_quotas": "GPU, CPU, and memory quotas are independent; an omitted or null resource quota is unlimited. Numeric GPU quotas must be multiples of 8. The default group's members are the current known users left after explicit group assignment.",
                    "node_allocation": "When enabled, each queue node has one public group owner; unassigned nodes effectively belong to default. Placement findings are advisory by default, but become violations when the owner group has active group-local pending pressure. Pending workloads do not receive node placement findings. Workload placement context is authoritative for ownership and issue display.",
                    "default_group": "When default.gpu_quota is remainder, its effective quota is max(0, current bound GPU capacity minus all other explicit group GPU quotas).",
                    "planning_profile": "Node effective/blocked capacity and omitted plan CPU/memory use the configurable standard planning profile; training ratios remain submission limits.",
                    "cluster_access": "Monitoring and planning are read-only against Clusterx; authenticated administrators may write only the configured local policy files.",
                },
            }

    @staticmethod
    def _raw_file(path: Path) -> bytes | None:
        return path.read_bytes() if path.is_file() else None

    def _effective_resource_mapping(self) -> dict[str, Any]:
        if self._policy is None:
            return _default_resource_mapping()
        payload = self._policy.model_dump(mode="json")
        payload.pop("groups")
        payload.pop("node_allocation")
        return payload

    def _effective_group_mapping(self) -> dict[str, Any]:
        if self._policy is None:
            return _default_group_mapping()
        return {
            "schema_version": self._policy.schema_version,
            "groups": {
                name: _serialized_group(group)
                for name, group in self._policy.groups.items()
            },
            "node_allocation": self._policy.node_allocation.model_dump(mode="json"),
        }

    def _admin_file(self, kind: str, path: Path) -> dict[str, Any]:
        raw = self._raw_file(path)
        if raw is None:
            fallback = (
                self._effective_resource_mapping() if kind == "resource"
                else self._effective_group_mapping()
            )
            text = (
                json.dumps(fallback, ensure_ascii=False, indent=2) + "\n"
                if kind == "resource" else
                yaml.safe_dump(fallback, sort_keys=False, allow_unicode=True)
            )
            return {
                "format": "json" if kind == "resource" else "yaml",
                "text": text,
                "revision": _bytes_revision(None),
                "parse_error": "configuration file is missing",
            }
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as error:
            text = raw.decode("utf-8", errors="replace")
            parse_error: str | None = f"configuration is not valid UTF-8: {error}"
        else:
            try:
                _parse_config_text(kind, text)
                parse_error = None
            except ValueError as error:
                parse_error = str(error)
        return {
            "format": "json" if kind == "resource" else "yaml",
            "text": text,
            "revision": _bytes_revision(raw),
            "parse_error": parse_error,
        }

    def _backup_info(self, kind: str) -> dict[str, Any]:
        destination = self.path if kind == "resource" else self.group_path
        backup = destination.with_name(destination.name + ".bak")
        if not backup.is_file() or backup.is_symlink():
            return {"available": False, "revision": None, "updated_at": None}
        raw = backup.read_bytes()
        return {
            "available": True,
            "revision": _bytes_revision(raw),
            "updated_at": datetime.fromtimestamp(backup.stat().st_mtime, timezone.utc).isoformat(),
        }

    def audit_records(self, limit: int = 50) -> list[dict[str, Any]]:
        path = self.audit_path
        if not path.is_file() or path.is_symlink():
            return []
        with path.open("rb") as stream:
            size = stream.seek(0, os.SEEK_END)
            start = max(0, size - 262_144)
            stream.seek(start)
            data = stream.read()
        if start:
            _, _, data = data.partition(b"\n")
        records: list[dict[str, Any]] = []
        for line in data.splitlines():
            try:
                value = json.loads(line)
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if isinstance(value, dict):
                records.append(value)
        return records[-max(1, min(limit, 200)):][::-1]

    def admin_config(self) -> dict[str, Any]:
        with self._lock:
            return {
                "configured": self._policy is not None,
                "effective_config_valid": self._policy is not None and self.error is None,
                "resource": self._admin_file("resource", self.path),
                "groups": self._admin_file("groups", self.group_path),
                "validation_error": self.error,
                "audit_error": self.audit_error,
                "backups": {
                    "resource": self._backup_info("resource"),
                    "groups": self._backup_info("groups"),
                },
                "audit": self.audit_records(),
            }

    def _audit(
        self, *, actor: str, kind: str, before: str, after: str,
        action: str = "update",
    ) -> None:
        path = self.audit_path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.is_symlink():
            raise ValueError("refusing to write audit log through a symlink")
        # Keep operational audit storage bounded. Rotate before appending so a
        # single large update cannot exceed the configured capacity.
        if path.is_file() and (
            path.stat().st_size >= 10 * 1024 * 1024
            or (datetime.now(timezone.utc).timestamp() - path.stat().st_mtime) >= 30 * 86_400
        ):
            for index in (2, 1):
                source = path.with_name(path.name + f".{index}")
                destination = path.with_name(path.name + f".{index + 1}")
                if source.exists() and not source.is_symlink():
                    source.replace(destination)
            path.replace(path.with_name(path.name + ".1"))
        record = json.dumps({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "actor": actor,
            "kind": kind,
            "action": action,
            "before_revision": before,
            "after_revision": after,
        }, ensure_ascii=False, sort_keys=True) + "\n"
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(descriptor, record.encode("utf-8"))
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def _valid_disk_component(self, kind: str) -> dict[str, Any] | None:
        path = self.path if kind == "resource" else self.group_path
        raw = self._raw_file(path)
        if raw is None:
            return None
        try:
            value = _parse_config_text(kind, raw.decode("utf-8"))
            if kind == "resource":
                if "groups" in value:
                    raise ValueError("resource policy must not contain private groups")
                PolicyConfig.model_validate({**value, "groups": _default_group_mapping()["groups"]})
            else:
                unexpected = set(value) - {"schema_version", "node_allocation", "groups"}
                if unexpected:
                    raise ValueError("group policy contains unsupported fields")
                PolicyConfig.model_validate({
                    **_default_resource_mapping(),
                    "node_allocation": value.get("node_allocation", {"enabled": False}),
                    "groups": value.get("groups"),
                })
            return value
        except (UnicodeDecodeError, ValueError, ValidationError):
            return None

    def update_config(
        self, kind: str, text: str, expected_revision: str, *, actor: str,
        action: str = "update",
    ) -> dict[str, Any]:
        if kind not in {"resource", "groups"}:
            raise ValueError("unsupported configuration kind")
        if not isinstance(text, str):
            raise ValueError("configuration text must be a string")
        with self._lock:
            destination = self.path if kind == "resource" else self.group_path
            current_bytes = self._raw_file(destination)
            before = _bytes_revision(current_bytes)
            if not hmac.compare_digest(str(expected_revision), before):
                raise ConfigConflictError("configuration changed after it was loaded")
            payload = _parse_config_text(kind, text)
            if kind == "resource":
                if "groups" in payload:
                    raise ValueError("resource policy must not contain private groups")
                candidate_resource = payload
                candidate_groups = (
                    self._valid_disk_component("groups")
                    or self._effective_group_mapping()
                )
            else:
                unexpected = set(payload) - {"schema_version", "node_allocation", "groups"}
                if unexpected:
                    raise ValueError("group policy contains unsupported fields: " + ", ".join(sorted(unexpected)))
                candidate_resource = (
                    self._valid_disk_component("resource")
                    or self._effective_resource_mapping()
                )
                candidate_groups = payload
            merged = {
                **candidate_resource,
                "node_allocation": candidate_groups.get("node_allocation", {"enabled": False}),
                "groups": candidate_groups.get("groups"),
            }
            validated = PolicyConfig.model_validate(merged)
            if kind == "resource":
                normalized = validated.model_dump(mode="json")
                normalized.pop("groups")
                normalized.pop("node_allocation")
                content = json.dumps(normalized, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
            else:
                normalized = {
                    "schema_version": validated.schema_version,
                    "node_allocation": validated.node_allocation.model_dump(mode="json"),
                    "groups": {
                        name: _serialized_group(group)
                        for name, group in validated.groups.items()
                    },
                }
                content = yaml.safe_dump(normalized, sort_keys=False, allow_unicode=True).encode("utf-8")
            if destination.is_file():
                _atomic_write(destination.with_name(destination.name + ".bak"), destination.read_bytes())
            _atomic_write(destination, content)
            after = _bytes_revision(content)
            self.reload(force=True)
            if self._policy is None:
                self.error = "setup requires both valid resource and group configurations"
            try:
                self._audit(
                    actor=actor, kind=kind, before=before, after=after,
                    action=action,
                )
                self.audit_error = None
            except (OSError, ValueError) as error:
                self.audit_error = str(error)
            return self.admin_config()

    def rollback_config(
        self, kind: str, expected_revision: str, backup_revision: str, *, actor: str,
    ) -> dict[str, Any]:
        if kind not in {"resource", "groups"}:
            raise ValueError("unsupported configuration kind")
        with self._lock:
            destination = self.path if kind == "resource" else self.group_path
            before = _bytes_revision(self._raw_file(destination))
            if not hmac.compare_digest(str(expected_revision), before):
                raise ConfigConflictError("configuration changed after it was loaded")
            backup = destination.with_name(destination.name + ".bak")
            if not backup.is_file() or backup.is_symlink():
                raise ValueError("configuration backup is unavailable")
            raw = backup.read_bytes()
            if not hmac.compare_digest(str(backup_revision), _bytes_revision(raw)):
                raise ConfigConflictError("configuration backup changed after it was loaded")
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as error:
                raise ValueError("configuration backup is not valid UTF-8") from error
            return self.update_config(
                kind, text, expected_revision, actor=actor, action="rollback",
            )
