"""Capacity from queue headroom, distinct hosts, time series and verified watches."""

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from contextlib import closing
from unittest import TestCase
import tempfile

from fastapi import FastAPI
from test_monitor_api import TestClient
from test_notifications import fixture, EMAIL, SCOPE, policy, iso
from test_elastic import raw, evaluate, POLICY
from clusterx_monitor import planner
from clusterx_monitor.dashboard import router
from clusterx_monitor.store import SnapshotStore, SQLiteHistoryStore
from clusterx_monitor.notifications import capacity
from clusterx_monitor.notifications.worker import message


def board(complete=True):
    d = raw()
    d.update(
        cluster="c",
        queue="q",
        interval_s=60,
        pending_complete=complete,
        generated_at=datetime.now(timezone.utc).isoformat(),
    )
    d["resources"] = {
        key: dict(unit=unit, total=total, allocated=total - left, unallocated=left)
        for key, unit, total, left in (
            ("DEVICE", "device", 400, 15),
            ("CPU", "core", 5488, 98),
            ("MEMORY", "GiB", 47040, 840),
        )
    }
    d["shared_pool"] = dict(
        nodes=245,
        total_gpu=1960,
        allocated_gpu=1739,
        remaining_gpu=221,
        unallocated_gpu=221,
        eligible_nodes=245,
        whole_nodes=27,
        gpu_per_node=8,
        oversubscription_ratio=None,
        quota_total_gpu=None,
        quota_remaining_gpu=None,
        fragmented_gpu=5,
        fragmented_nodes=3,
        busy_nodes=215,
        bins=[
            dict(size=8, gpu=g, cpu=14 * g, memory_gib=120 * g, count=n)
            for g, n in ((8, 27), (2, 2), (1, 1), (0, 215))
        ],
    )
    return evaluate(d, POLICY)


class PlanningTests(TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)

    def test_intersection_and_soft_target(self):
        snap = board()
        inv = snap["planning"]
        self.assertEqual([t["pool_nodes"] for t in inv["tiers"]], [30, 29, 27, 27])
        self.assertEqual([t["fits"] for t in inv["tiers"]], [7, 3, 1, 0])
        self.assertEqual((inv["standard_gpu"], inv["total_standard_gpu"]), (7, 392))
        self.assertEqual(inv["constraints"], ["cpu", "memory"])
        r = planner.estimate(snap, 8, 4, "a")
        self.assertEqual([i["shortfall"] for i in r["checks"]], [17, 350, 3000, 0, 0])
        self.assertEqual(r["group"]["after"], 48)
        self.assertIn({"gpu": 4, "nodes": 1}, r["alternatives"])
        self.assertTrue(planner.estimate(snap, 4, 1, "a")["fits"])
        self.assertFalse(planner.estimate(snap, 4, 2)["fits"])
        self.assertIsNone(planner.estimate(board(False), 1, 1)["fits"])

    def test_physical_host_shape_and_unknown(self):
        b = board()
        bins = b["capacity"]["pool"]["bins"]
        bins[0]["cpu"] = 12
        inv = planner.inventory(b)
        self.assertEqual(inv["blocked_nodes"], 27)
        self.assertEqual(inv["usable_whole"], 0)
        self.assertEqual(inv["tiers"][1]["pool_nodes"], 2)
        self.assertIn("host_resources", inv["tiers"][1]["limits"])
        bins[0]["cpu"] = None
        self.assertIsNone(planner.inventory(b)["tiers"][1]["fits"])

    def test_snapshot_routes_heatmap_and_expiry(self):
        db = SQLiteHistoryStore(self.dir / "history.db")
        store = SnapshotStore(persistent_history=db)
        app = FastAPI()
        app.include_router(router(SimpleNamespace(snapshots=store)))
        c = TestClient(app)
        root = "/api/v1"
        self.assertEqual(c.get(root + "/pool").status_code, 503)
        b = board()
        store.publish(b)
        self.assertIsNone(store.history_error)
        self.assertNotIn("bins", c.get(root + "/dashboard").json()["capacity"]["pool"])
        self.assertEqual(c.get(root + "/pool").json()["pool"]["bins"][0]["count"], 27)
        self.assertEqual(c.get(root + "/capacity").json()["standard_gpu"], 7)
        self.assertEqual(len(c.get(root + "/planning/tiers").json()["tiers"]), 4)
        for payload, status in [
            ({"gpu": 1, "nodes": 2}, 200),
            ({"gpu": 3, "nodes": 1}, 422),
            ({"gpu": 1, "nodes": 1, "snapshot_id": "other"}, 409),
            ({"gpu": True, "nodes": 1}, 422),
        ]:
            self.assertEqual(
                c.post(root + "/planning/estimate", json=payload).status_code, status
            )
        extra = board(False)
        extra["snapshot_id"] = "missing"
        store.publish(extra)
        params = dict(gpu=2, nodes=3, days=1)
        data = c.get(root + "/planning/history", params=params).json()
        self.assertEqual(
            (data["samples"], data["known"], data["hits"], data["rate"]), (2, 1, 1, 1)
        )
        self.assertEqual(sum(p["known"] for p in data["cells"]), 1)
        with closing(db._connect()) as conn, conn:
            conn.execute("DELETE FROM history_points")
            self.assertEqual(
                conn.execute("SELECT count(*) FROM pt_capacity").fetchone()[0], 0
            )
        self.assertIsNone(
            c.get(root + "/planning/history", params=params).json()["rate"]
        )
        store.record_failure("late")
        self.assertEqual(c.get(root + "/capacity").status_code, 503)

    def test_observation_continuity_repeat_and_cancellation(self):
        store, clock = fixture(self.dir)
        b = board()

        def tick(seconds=60, ok=True):
            clock[0] += seconds
            b["generated_at"] = iso(clock[0])
            b["planning"]["tiers"][0]["fits"] = 7 if ok else 0
            store.observe(b, policy().model_copy(update={"refresh_seconds": 60}))

        def watch(**kw):
            capacity.save(
                store, EMAIL, SCOPE, capacity.Watch(gpu=1, nodes=1, minutes=1, **kw)
            )

        watch(account="a")
        tick()
        tick()
        self.assertIsNone(store.claim())  # above the selected group's target
        watch(quiet=True)
        tick()
        tick()
        self.assertIsNone(store.claim())
        watch(repeat=True)
        tick()
        tick(180)
        self.assertIsNone(store.claim())
        tick()
        item = store.claim()
        self.assertEqual(item["email"], EMAIL)
        self.assertIn("训练资源", str(message(store, item, EMAIL)["Subject"]))
        store.finish(item, "sent")
        tick()
        tick(60, False)
        tick()
        tick()
        self.assertIsNone(store.claim())
        tick(1800)
        tick()
        second = store.claim()
        self.assertTrue(store.may_send(second))
        capacity.save(store, EMAIL, SCOPE, None)
        self.assertFalse(store.may_send(second))
        watch()
        tick()
        tick()
        once = store.claim()
        store.finish(once, "sent")
        tick(60, False)
        tick(1800)
        tick()
        self.assertIsNone(store.claim())
        key = once["ref"]
        self.assertTrue(
            store.unsubscribe(key + "." + store.digest("pt-unsubscribe", key))
        )
        self.assertIsNone(capacity.current(store, EMAIL, SCOPE))
