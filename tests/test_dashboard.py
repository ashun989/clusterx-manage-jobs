from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from fastapi import FastAPI
from test_elastic import raw, POLICY, evaluate
from test_monitor_api import TestClient
from clusterx_monitor.dashboard import router
from clusterx_monitor.store import SnapshotStore, SQLiteHistoryStore
from clusterx_monitor.usage import report
from clusterx_monitor.clusterx import _attach_telemetry
from clusterx_monitor.notifications.rules import snapshot_signals


class DashboardTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.history = SQLiteHistoryStore(Path(directory.name) / "test.db")
        self.store = SnapshotStore(persistent_history=self.history)
        self.ts = int(datetime.now(timezone.utc).timestamp()) - 3600
        self.start = datetime.fromtimestamp(self.ts, timezone.utc)
        app = FastAPI()
        app.include_router(router(SimpleNamespace(snapshots=self.store)))
        self.api = TestClient(app)

    def publish(self, seconds=0, complete=True, empty=False):
        r = raw()
        r.update(
            snapshot_id=str(seconds),
            queue="q",
            generated_at=(self.start + timedelta(seconds=seconds)).isoformat(),
            interval_s=60,
            pending_complete=complete,
        )
        if empty:
            r["workloads"] = []
        self.store.publish(evaluate(r, POLICY))

    def test_priority_diagnosis_is_pinned(self):
        from test_scheduling import sample
        r = sample()
        r.pop("shared_pool")
        r.update(snapshot_id="p", queue="q", interval_s=60)
        self.store.publish(evaluate(r, POLICY))
        data = self.api.get("/api/v1/dashboard").json()
        self.assertEqual(data["scheduling"]["blocked_tasks"], 16)
        self.publish()
        detail = self.api.get("/api/v1/task/1?snapshot_id=p").json()
        self.assertEqual(detail["policy_wait"], data["tasks"][1]["policy_wait"])
        self.assertEqual(detail["policy_wait"]["blocker_id"], "0")

    def test_board_and_pinned_detail(self):
        self.assertEqual(self.api.get("/api/v1/dashboard").status_code, 503)
        self.publish()
        response = self.api.get("/api/v1/dashboard")
        data = response.json()
        self.assertEqual(len(data["tasks"]), 2)
        self.assertIsNone(data["capacity"]["pool"])
        waiting = next(t for t in data["tasks"] if t["stage"] == "WAITING")
        self.assertEqual(waiting["wait_check"]["state"], "unknown")
        pinned = self.api.get("/api/v1/task/second?snapshot_id=0").json()
        self.assertEqual(pinned["wait_check"], waiting["wait_check"])
        self.assertNotIn("gpus", data["tasks"][0])
        self.assertNotIn("placements", data["tasks"][0])
        self.assertEqual(
            self.api.get(
                "/api/v1/dashboard", headers={"If-None-Match": response.headers["etag"]}
            ).status_code,
            304,
        )
        self.publish(60, empty=True)
        self.assertEqual(
            self.api.get("/api/v1/task/first?snapshot_id=60").status_code, 404
        )
        detail = self.api.get("/api/v1/task/first?snapshot_id=0").json()
        self.assertEqual(len(detail["placements"]), 2)
        self.assertEqual(detail["events"][0]["stage"], "RUNNING")
        self.assertEqual(
            self.api.get("/api/v1/dashboard").json()["users"][0]["workload_count"], 0
        )

    def summary(self, scope="queue", name="", start=0, end=300):
        return self.api.get(
            "/api/v1/analytics",
            params=dict(
                scope=scope, name=name, start=self.ts + start, end=self.ts + end
            ),
        )

    def test_card_hours_clip_gap_and_exclude_partial(self):
        self.publish()
        self.publish(60, False)
        self.publish(240)
        self.assertEqual(self.summary("user", "a").json()["covered_seconds"], 120)
        self.assertEqual(
            self.summary("group", "alpha", 30).json()["totals"]["hours"], 0.4
        )
        self.assertEqual(self.summary("user", "b").json()["totals"]["hours"], 0)
        data = self.summary().json()
        self.assertEqual(data["partial_samples"], 1)
        self.assertEqual(data["covered_seconds"], 240)
        self.assertIsNone(data["totals"]["utilization"])
        self.assertEqual(self.summary("group", "alpha", 10, 0).status_code, 422)
        self.assertEqual(self.summary("user", "").status_code, 422)
        self.assertEqual(self.summary("queue", "bad").status_code, 422)

    def test_legacy_queue_remains_unattributed(self):
        snap = evaluate(raw(), POLICY)
        snap.update(generated_at=self.start.isoformat())
        self.store.publish(snap)
        self.publish(60)
        report = self.summary(start=75, end=120).json()
        self.assertEqual(report["queue_since"], self.ts)
        self.assertEqual(report["breakdown_since"], self.ts + 60)
        self.assertEqual(report["first"], self.ts + 75)
        self.assertEqual(self.summary(end=120).json()["covered_seconds"], 120)
        self.assertEqual(
            self.summary("group", "alpha", end=120).json()["covered_seconds"], 60
        )
        self.store.persistent_history = None
        self.assertEqual(
            len(
                self.store.history(
                    since=(self.start + timedelta(seconds=1)).isoformat()
                )["points"]
            ),
            1,
        )
        self.assertEqual(self.summary().status_code, 503)

    def test_duplicate_counter_does_not_drop_healthy_cards(self):
        rows = {"u": {"total_gpu": 2, "placements": [dict(node="n", pod="p", gpu=2)]}}

        def signal(uuid, name, value):
            return dict(
                metric=dict(
                    Hostname="h",
                    exported_pod="p",
                    UUID=uuid,
                    monitor_metric=name,
                    label_resource_compute_sensecore_cn_workload_uid="u",
                ),
                value=[0, value],
            )

        warnings = _attach_telemetry(
            rows,
            [
                signal("a", "gpu-compute-util", 10),
                signal("a", "gpu-compute-util", 11),
                signal("a", "gpu-power", 50),
                signal("b", "gpu-compute-util", 60),
                signal("b", "gpu-compute-util", 60),
            ],
            {"h": "n"},
        )
        self.assertTrue(warnings)
        self.assertEqual(len(rows["u"]["gpus"]), 2)
        self.assertIsNone(rows["u"]["gpus"][0]["gpu_compute_util_pct"])
        self.assertEqual(rows["u"]["gpus"][1]["gpu_compute_util_pct"], 60)

    def test_transitions_do_not_emit_running_signals(self):
        for stage in ("STARTING", "TERMINATING"):
            self.assertFalse(
                snapshot_signals(
                    {"stage": stage, "type": "trainingJob"}, {}, POLICY, self.ts, False
                )
            )
