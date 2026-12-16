#!/usr/bin/env python3
"""Read, verify, and clean up file and object storage in one smoke task."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import Callable, TypeVar


PAYLOAD_BYTES = 1024 * 1024
SAFE_LABEL = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
T = TypeVar("T")


def payload() -> bytes:
    block = hashlib.sha256(b"clusterx-storage-smoke").digest()
    return (block * ((PAYLOAD_BYTES // len(block)) + 1))[:PAYLOAD_BYTES]


def retry(action: Callable[[], T], attempts: int = 10) -> T:
    error: OSError | None = None
    for attempt in range(attempts):
        try:
            return action()
        except OSError as exc:
            error = exc
            if attempt + 1 < attempts:
                time.sleep(2)
    raise RuntimeError("eventual-consistency retry exhausted") from error


def parse_target(value: str) -> tuple[str, str, Path]:
    try:
        storage_type, alias, raw_path = value.split(":", 2)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "target must use TYPE:ALIAS:PATH"
        ) from exc
    if storage_type not in {"file", "object"}:
        raise argparse.ArgumentTypeError("target type must be file or object")
    if not SAFE_LABEL.fullmatch(alias):
        raise argparse.ArgumentTypeError(
            "target alias must contain lowercase letters, digits, and hyphens"
        )
    path = Path(raw_path)
    if not path.is_absolute():
        raise argparse.ArgumentTypeError("target path must be absolute")
    return storage_type, alias, path


def parse_target_access(value: str) -> tuple[str, str]:
    alias, separator, mode = value.partition("=")
    if not separator or not SAFE_LABEL.fullmatch(alias) or mode not in {"ro", "rw"}:
        raise argparse.ArgumentTypeError("target access must use ALIAS=ro|rw")
    return alias, mode


def check_read_only(directory: Path, expected: str) -> None:
    """Read a development-machine fixture, then verify a fresh write is denied."""
    with (directory / "payload.bin").open("rb") as stream:
        actual = hashlib.sha256(stream.read(PAYLOAD_BYTES + 1)).hexdigest()
    if actual != expected:
        raise RuntimeError("read-only fixture SHA-256 mismatch")
    probe = directory / "write-probe.bin"
    try:
        with probe.open("xb"):
            pass
    except OSError as exc:
        if exc.errno not in {errno.EROFS, errno.EACCES, errno.EPERM}:
            raise
    else:
        probe.unlink()
        raise RuntimeError("read-only target unexpectedly accepted a write")


def remove_empty_parents(target_root: Path, directory: Path) -> None:
    run_root = directory.parent
    smoke_root = run_root.parent
    if directory.exists():
        directory.rmdir()
    if run_root.exists() and not any(run_root.iterdir()):
        run_root.rmdir()
    if smoke_root.exists() and not any(smoke_root.iterdir()):
        smoke_root.rmdir()
    if smoke_root.parent != target_root:
        raise RuntimeError("invalid cleanup boundary")


def check_target(
    storage_type: str,
    alias: str,
    target_root: Path,
    run_id: str,
    access_mode: str = "rw",
) -> dict[str, object]:
    data = payload()
    expected = hashlib.sha256(data).hexdigest()
    directory = target_root / ".clusterx-smoke" / run_id / alias
    path = directory / "payload.bin"
    if access_mode == "ro":
        check_read_only(directory, expected)
        return {
            "ok": True, "storage_type": storage_type, "alias": alias,
            "access_mode": "ro", "bytes": len(data), "sha256": expected,
            "read_verified": True, "write_denied": True,
            "cleanup": False, "cleanup_owner": "development-machine",
        }
    directory.mkdir(parents=True, exist_ok=False)
    try:
        with path.open("wb") as stream:
            stream.write(data)
            stream.flush()
            if storage_type == "file":
                os.fsync(stream.fileno())
        read_bytes = path.read_bytes
        actual = (
            retry(lambda: hashlib.sha256(read_bytes()).hexdigest())
            if storage_type == "object"
            else hashlib.sha256(read_bytes()).hexdigest()
        )
        if actual != expected:
            raise RuntimeError("read-back SHA-256 mismatch")
    finally:
        if storage_type == "object":
            if path.exists():
                retry(path.unlink)
            retry(lambda: remove_empty_parents(target_root, directory))
        else:
            if path.exists():
                path.unlink()
            remove_empty_parents(target_root, directory)

    return {
        "ok": True,
        "storage_type": storage_type,
        "alias": alias,
        "access_mode": "rw",
        "bytes": len(data),
        "sha256": expected,
        "cleanup": True,
        "cleanup_owner": "job",
    }


def run(
    targets: list[tuple[str, str, Path]],
    run_id: str,
    target_access: list[tuple[str, str]] | None = None,
) -> dict[str, object]:
    if not SAFE_LABEL.fullmatch(run_id):
        raise ValueError(
            "run ID must contain lowercase letters, digits, and hyphens"
        )
    target_types = {storage_type for storage_type, _, _ in targets}
    if target_types != {"file", "object"}:
        raise ValueError("at least one file and one object target are required")
    aliases = [alias for _, alias, _ in targets]
    if len(set(aliases)) != len(aliases):
        raise ValueError("target aliases must be unique")
    modes: dict[str, str] = {}
    for alias, mode in target_access or []:
        if alias not in aliases or alias in modes or mode not in {"ro", "rw"}:
            raise ValueError("invalid, unknown or duplicate target access")
        modes[alias] = mode

    results: list[dict[str, object]] = []
    for storage_type, alias, target_root in targets:
        mode = modes.get(alias, "rw")
        try:
            result = check_target(storage_type, alias, target_root, run_id, mode)
        except Exception as exc:
            result = {
                "ok": False,
                "storage_type": storage_type,
                "alias": alias,
                "access_mode": mode,
                "cleanup_owner": "development-machine" if mode == "ro" else "job",
                "error_type": type(exc).__name__,
            }
        results.append(result)

    return {
        "ok": all(bool(result["ok"]) for result in results),
        "kind": "storage-access",
        "run_id": run_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "targets": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument(
        "--target",
        action="append",
        required=True,
        type=parse_target,
        help="Runtime-only storage target in TYPE:ALIAS:PATH form",
    )
    parser.add_argument(
        "--target-access", action="append", type=parse_target_access,
        help="Per-target access expectation ALIAS=ro|rw; defaults to rw",
    )
    parser.add_argument("--result-file", type=Path, help="Optional shared JSON result path")
    args = parser.parse_args()
    try:
        result = run(args.target, args.run_id, args.target_access)
    except Exception as exc:
        result = {
            "ok": False,
            "kind": "storage-access",
            "run_id": args.run_id,
            "error_type": type(exc).__name__,
        }
    if args.result_file:
        temporary = args.result_file.with_name(args.result_file.name + ".tmp")
        try:
            with temporary.open("x", encoding="utf-8") as stream:
                os.chmod(temporary, 0o600)
                json.dump(result, stream, ensure_ascii=False, sort_keys=True)
                stream.write("\n")
            temporary.replace(args.result_file)
        except Exception as exc:
            result["ok"] = False
            result["result_error_type"] = type(exc).__name__
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
