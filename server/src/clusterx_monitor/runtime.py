from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any, TYPE_CHECKING


from .elastic import ElasticCollector
from .policy import PolicyManager
from .store import SnapshotStore, SQLiteHistoryStore

if TYPE_CHECKING:
    from .collector import ClusterCollector
    from .notifications.store import Store as NotificationStore

logger = logging.getLogger("clusterx_monitor")


class MonitorRuntime:
    def __init__(
        self,
        collector: ClusterCollector | ElasticCollector,
        policy: PolicyManager,
        *,
        history_db: str | Path | None = None,
        history_retention_days: int = 30,
        history_max_points: int = 100_000,
        history_max_db_mib: int = 256,
    ) -> None:
        self.collector = collector
        self.policy = policy
        self.notifications: NotificationStore | None = None
        self.history_init_error: str | None = None
        persistent_history = None
        if history_db is not None:
            try:
                persistent_history = SQLiteHistoryStore(
                    history_db,
                    retention_days=history_retention_days,
                    max_points=history_max_points,
                    max_db_mib=history_max_db_mib,
                )
            except Exception as error:
                self.history_init_error = (
                    f"{type(error).__name__}: history storage unavailable"
                )
                logger.exception(
                    "sqlite history initialization failed; using memory history"
                )
        self.snapshots = SnapshotStore(
            capacity=5, persistent_history=persistent_history
        )
        self.snapshots.history_error = self.history_init_error
        self.stop_event = asyncio.Event()
        self.config_changed = asyncio.Event()
        self.snapshot_event = asyncio.Condition()
        self.collecting = False
        self._inflight = None
        self.skipped_refreshes = 0
        self.collection_deadline_seconds = 90.0
        self.metrics: dict[str, float] = {
            "collection_success_total": 0,
            "collection_failure_total": 0,
            "collection_timeout_total": 0,
            "collection_duration_seconds": 0,
            "refresh_skipped_total": 0,
            "realtime_log_requests_total": 0,
            "realtime_log_failures_total": 0,
        }

    def _apply_policy(self, raw: dict[str, Any], policy=None) -> dict[str, Any]:
        from .sharing import evaluate

        if raw.get("queue_mode") != "elastic":
            from .reserved import apply_policy as evaluate
        snapshot = evaluate(raw, policy or self.policy.policy)
        snapshot["interval_s"] = (policy or self.policy.policy).refresh_seconds
        config_error = self.policy.error
        snapshot["policy_config"] = {
            "valid": config_error is None,
            "using_last_known_good": config_error is not None,
            "error": config_error,
        }
        if config_error:
            snapshot.setdefault("alerts", []).append(
                {
                    "severity": "warning",
                    "kind": "policy-config",
                    "subject": "policy-config",
                    "message": f"invalid policy configuration; using last-known-good: {config_error}",
                    "code": "configuration.last_known_good",
                    "category": "configuration",
                    "subject_type": "configuration",
                    "tags": ["configuration", "last-known-good"],
                    "finding_categories": ["configuration"],
                    "finding_codes": ["configuration.last_known_good"],
                    "finding_tags": ["configuration", "last-known-good"],
                }
            )
        if self.policy.audit_error:
            snapshot.setdefault("alerts", []).append(
                {
                    "severity": "warning",
                    "kind": "audit",
                    "subject": "admin-audit",
                    "message": f"administrator audit log is degraded: {self.policy.audit_error}",
                    "code": "configuration.audit_degraded",
                    "category": "configuration",
                    "subject_type": "configuration",
                    "tags": ["configuration", "audit", "degraded"],
                    "finding_categories": ["configuration"],
                    "finding_codes": ["configuration.audit_degraded"],
                    "finding_tags": ["configuration", "audit", "degraded"],
                }
            )
        return snapshot

    async def _collect(self, policy) -> dict[str, Any]:
        def invoke() -> dict[str, Any]:
            kwargs = {
                "telemetry_minutes": policy.telemetry_lookback_minutes,
                "historical_window_hours": policy.low_utilization.window_hours,
                "historical_refresh_minutes": policy.low_utilization.refresh_minutes,
                "deadline_seconds": self.collection_deadline_seconds,
            }
            try:
                return self.collector.collect(**kwargs)
            except TypeError as error:
                if "deadline_seconds" not in str(error):
                    raise
                kwargs.pop("deadline_seconds")
                return self.collector.collect(**kwargs)

        # wait_for cannot cancel an SDK call already executing in a thread.
        # Keep its handle so no second writer can mutate the collector cache.
        self._inflight = asyncio.create_task(asyncio.to_thread(invoke))
        return await asyncio.wait_for(
            asyncio.shield(self._inflight), timeout=self.collection_deadline_seconds
        )

    async def publish_snapshot(self, snapshot, policy) -> None:
        await asyncio.to_thread(self.snapshots.publish, snapshot)
        if self.notifications is not None and self.notifications.advertised:
            try:
                await asyncio.to_thread(self.notifications.observe, snapshot, policy)
            except Exception as error:
                logger.warning(
                    "subscription observation failed: %s", type(error).__name__
                )
        async with self.snapshot_event:
            self.snapshot_event.notify_all()

    async def refresh(self) -> None:
        if self._inflight is not None and self._inflight.done():
            if not self._inflight.cancelled():
                self._inflight.exception()
            self._inflight = None
        if self.collecting or self._inflight is not None:
            self.skipped_refreshes += 1
            self.metrics["refresh_skipped_total"] += 1
            return
        self.collecting = True
        started = time.monotonic()
        try:
            self.policy.reload()
            if not self.policy.configured:
                return
            policy = self.policy.policy
            policy_revision = self.policy.policy_revision
            raw = await self._collect(policy)
            self.policy.reload()
            if policy_revision != self.policy.policy_revision:
                self.config_changed.set()
                return
            snapshot = self._apply_policy(raw, policy)
            await self.publish_snapshot(snapshot, policy)
            self.metrics["collection_success_total"] += 1
        except asyncio.TimeoutError:
            self.metrics["collection_timeout_total"] += 1
            self.metrics["collection_failure_total"] += 1
            self.snapshots.record_failure("collection deadline exceeded")
            logger.warning(
                "collection deadline exceeded", extra={"event": "collection_timeout"}
            )
        except RuntimeError as error:
            if "queue node allocation changed" in str(error):
                try:
                    policy = self.policy.policy
                    policy_revision = self.policy.policy_revision
                    raw = await self._collect(policy)
                    self.policy.reload()
                    if policy_revision != self.policy.policy_revision:
                        self.config_changed.set()
                        return
                    raw.setdefault("warnings", []).append(
                        "node allocation changed during the first collection; one retry was used"
                    )
                    await self.publish_snapshot(self._apply_policy(raw, policy), policy)
                    self.metrics["collection_success_total"] += 1
                    return
                except Exception as retry_error:
                    self.snapshots.record_failure(retry_error)
                    self.metrics["collection_failure_total"] += 1
                    logger.exception("collection retry failed")
            else:
                self.snapshots.record_failure(error)
                self.metrics["collection_failure_total"] += 1
                logger.exception("collection failed")
        except Exception as error:
            self.snapshots.record_failure(error)
            self.metrics["collection_failure_total"] += 1
            logger.exception("collection failed")
        finally:
            self.metrics["collection_duration_seconds"] = time.monotonic() - started
            self.collecting = False

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time()
        while not self.stop_event.is_set():
            await self.refresh()
            interval = (
                self.policy.policy.refresh_seconds if self.policy.configured else 2
            )
            deadline += interval
            now = loop.time()
            if now > deadline:
                skipped = int((now - deadline) // interval) + 1
                deadline += skipped * interval
                self.skipped_refreshes += skipped
            stop_task = asyncio.create_task(self.stop_event.wait())
            config_task = asyncio.create_task(self.config_changed.wait())
            done, pending = await asyncio.wait(
                {stop_task, config_task},
                timeout=max(0, deadline - now),
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            if config_task in done and self.config_changed.is_set():
                self.config_changed.clear()
                deadline = loop.time()

    async def close(self) -> None:
        self.stop_event.set()
        async with self.snapshot_event:
            self.snapshot_event.notify_all()

    def request_config_refresh(self) -> None:
        self.config_changed.set()
