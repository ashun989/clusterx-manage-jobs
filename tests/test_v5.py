"""PT v5 queue separation, time coverage, and notification ownership."""

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from test_elastic import POLICY, NOW, raw, evaluate
from test_workspace_resources import WS, QID, aid
from test_notifications import EMAIL, SCOPE, fixture, follow, workload, policy, snapshot
from clusterx_monitor.elastic import normalize
from clusterx_monitor.store import SQLiteHistoryStore, SnapshotStore
from clusterx_monitor.resource_history import report
from clusterx_monitor.queues import read_spot
from clusterx_monitor.models import activity_policy
from clusterx_monitor.notifications import account
from clusterx_monitor.notifications.http import Watch


def board(ts, complete=True):
    src = raw()
    src.update(
        interval_s=60,
        queue="q",
        cluster="p",
        snapshot_id=str(ts),
        generated_at=datetime.fromtimestamp(ts, timezone.utc).isoformat(),
        spot_complete=complete,
        spot_quota=dict(
            name="spot",
            cpu=dict(total=168, allocated=74, remaining=94),
            memory=dict(total=336, allocated=232, remaining=104),
        ),
    )
    src["workloads"].append(
        normalize(Mock(cfg={}), aid(), "aid", "RUNNING", NOW, spot=True)
    )
    return evaluate(src, POLICY)


class QueueTests(TestCase):
    def test_quota_identity_even_without_development_machines(self):
        cid = "/regions/test/clusters/cluster-cpu"
        rid = cid + "/queues/test"
        props = dict(
            type="SPOT",
            workspace={"id": WS},
            cluster={"id": cid},
            quota=[
                dict(
                    resource_type="CPU",
                    unit="core",
                    total=168,
                    allocated=0,
                    unallocated=168,
                ),
                dict(
                    resource_type="MEMORY",
                    unit="GiB",
                    total=336,
                    allocated=0,
                    unallocated=336,
                ),
            ],
        )
        client = Mock()
        q = dict(id=rid, name="spot", properties=props)
        client._make_management_request.return_value = dict(queues=[q])
        self.assertEqual(read_spot(client, QID, WS, set())["cpu"]["remaining"], 168)
        self.assertIsNone(read_spot(client, QID, WS + "other", set()))
        client._make_management_request.return_value = dict(queues=[q, q])
        self.assertIsNone(read_spot(client, QID, WS, set()))
        client._make_management_request.return_value = q
        self.assertEqual(read_spot(client, QID, WS, {rid})["memory"]["total"], 336)
        props["quota"][1]["unit"] = "MB"
        self.assertIsNone(read_spot(client, QID, WS, {rid}))

    def test_separate_quota_and_violations(self):
        b = board(int(NOW.timestamp()))
        spot = b["queues"]["spot"]
        self.assertEqual((spot["fits"], spot["violations"], spot["running"]), (4, 1, 1))
        self.assertEqual(b["queues"]["elastic"]["running"], 1)
        self.assertEqual(b["capacity"]["attributed_gpu"], 16)
        member = next(u for u in b["users"] if u["user"] == "b")
        self.assertEqual(member["usage"]["spot_memory"], 32)
        self.assertEqual(member["usage"]["machines"], 1)

    def test_history_ignores_incomplete_samples_and_caps_unobserved_intervals(self):
        with TemporaryDirectory() as tmp:
            history = SQLiteHistoryStore(Path(tmp) / "stats.db")
            store = SnapshotStore(persistent_history=history)
            ts = int(NOW.timestamp()) - 3600
            for offset in (0, 60, 180):
                store.publish(board(ts + offset, offset != 60))
            with closing(history._connect()) as db:
                r = report(db, ts, ts + 600, "user", "b", "spot", "aid")
                self.assertEqual(r.covered_seconds, 180)
                self.assertEqual(r.partial_samples, 1)
                self.assertEqual(r.hours["cpu"], 0.4)
                self.assertEqual(r.hours["violations"], 0.05)
                self.assertEqual(r.peak["memory"], 32)
                self.assertEqual(r.peak["gpu"], 0)
                self.assertEqual(
                    report(db, ts, ts + 60, "group", "alpha", "spot", "aid").hours[
                        "cpu"
                    ],
                    0,
                )
                self.assertEqual(
                    report(db, ts, ts + 60, "user", "missing", "spot", "aid").hours, {}
                )
                self.assertEqual(
                    report(
                        db, ts, ts + 60, "group", "alpha", "elastic", "trainingJob"
                    ).peak["gpu"],
                    16,
                )

    def test_inference_defaults_independent(self):
        cfg = activity_policy(POLICY, "air")
        self.assertIsNone(cfg.gpu_compute_threshold_pct)
        self.assertIsNone(cfg.gpu_memory_threshold_pct)
        self.assertIsNone(cfg.gpu_power_threshold_pct)
        self.assertIsNotNone(
            activity_policy(POLICY, "trainingJob").gpu_compute_threshold_pct
        )

    def test_auto_follow_preserves_manual_follows_and_explicit_unfollow(self):
        with TemporaryDirectory() as tmp:
            store, clock = fixture(Path(tmp))
            a, b, c, d = [
                dict(workload(k), user="other" if k == "d" else "a") for k in "abcd"
            ]
            s = snapshot(clock[0], running=[a, b, c, d])
            store.observe(s, policy())
            self.assertFalse(store.follows(EMAIL, SCOPE))
            follow(store, a, "job.completed")
            account.save(store, EMAIL, SCOPE, Watch(account="a", events=["job.failed"]))
            store.observe(s, policy())
            store.unfollow(EMAIL, SCOPE, "trainingJob", "b")
            store.observe(s, policy())

            def prefs():
                return {x["uid"]: x["events"] for x in store.follows(EMAIL, SCOPE)}

            self.assertEqual(prefs(), {"a": ["job.completed"], "c": ["job.failed"]})
            account.save(store, EMAIL, SCOPE, Watch(account="", events=[]))
            self.assertEqual(prefs(), {"a": ["job.completed"]})
