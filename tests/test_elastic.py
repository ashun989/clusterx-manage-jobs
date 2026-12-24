from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server/src"))
from clusterx_monitor.elastic import ElasticCollector, normalize, pages, quota, scoped
from clusterx_monitor.models import PolicyConfig
from clusterx_monitor.sharing import evaluate
from clusterx_monitor.store import SnapshotStore


NOW = datetime.now(timezone.utc)
RESOURCE = dict(accelerate_device_count=8, cpu_count=112, memory_gib=960)


def job(uid, owner, replicas=2):
    return dict(
        uid=uid,
        name=uid,
        ownership=dict(creator_name=owner),
        spec=dict(
            queue=dict(id="/queues/q"),
            vc_job=dict(tasks=[dict(replicas=replicas, resource_spec=RESOURCE)]),
        ),
        status=dict(create_time=(NOW - timedelta(minutes=15)).isoformat()),
    )


def workers(n):
    return [
        dict(
            uid=str(i),
            name="pod" + str(i),
            host_ip="10.1.1." + str(i + 1),
            resource=RESOURCE,
            phase="RUNNING",
        )
        for i in range(n)
    ]


def raw():
    cluster = Mock(cfg={})
    return dict(
        generated_at=NOW.isoformat(),
        snapshot_id="test",
        queue_mode="elastic",
        warnings=[],
        resources={"DEVICE": dict(total=32, allocated=16, unallocated=16)},
        pending_complete=True,
        telemetry_available=False,
        workloads=[
            normalize(
                cluster, job("first", "A"), "trainingJob", "RUNNING", NOW, workers(2)
            ),
            normalize(cluster, job("second", "B"), "trainingJob", "PENDING", NOW),
        ],
    )


POLICY = PolicyConfig(
    groups={
        "alpha": {"gpu_quota": 8, "members": ["a"]},
        "beta": {"gpu_quota": 16, "members": ["b"]},
        "default": {"gpu_quota": "remainder"},
    }
)


def sharing_raw():
    d = raw()
    d["resources"].update(
        CPU=dict(unit="core", total=448, allocated=224, unallocated=224),
        MEMORY=dict(unit="GiB", total=3840, allocated=1920, unallocated=1920),
    )
    d["shared_pool"] = dict(remaining_gpu=32, whole_nodes=4, gpu_per_node=8)
    return d


class ElasticTests(unittest.TestCase):
    def test_roster_includes_idle_members_without_changing_accounting(self):
        policy = PolicyConfig(
            groups={
                **POLICY.groups,
                "beta": {"gpu_quota": 16, "members": ["b", " Idle "]},
            }
        )
        original = evaluate(raw(), POLICY)
        result = evaluate(raw(), policy)
        self.assertEqual(result["groups"][1]["members"], ["b", "idle"])
        users = {u["user"]: u for u in result["users"]}
        self.assertEqual(users["b"]["waiting_gpu"], 16)
        self.assertEqual(users["idle"]["group"], "beta")
        for key in ("allocated_gpu", "waiting_gpu", "workload_count"):
            self.assertEqual(users["idle"][key], 0)
        for key in ("capacity", "pending_pressure", "telemetry", "alerts"):
            self.assertEqual(result[key], original[key])

    def test_empty_groups_and_dynamic_default_members(self):
        r = raw()
        r["workloads"][0]["user"] = "guest"
        r["workloads"][1]["user"] = "unknown"
        result = evaluate(r, POLICY)
        groups = {g["group"]: g for g in result["groups"]}
        self.assertEqual(groups["alpha"]["members"], ["a"])
        self.assertEqual(groups["alpha"]["allocated_gpu"], 0)
        self.assertEqual(groups["default"]["members"], ["guest"])
        self.assertEqual(groups["unattributed"]["members"], [])
        self.assertFalse(result["pending_complete"])
        r["workloads"] = []
        result = evaluate(r, POLICY)
        self.assertEqual([u["user"] for u in result["users"]], ["a", "b"])
        self.assertTrue(all(u["workload_count"] == 0 for u in result["users"]))

    def test_coordinated_demand_is_capped_once_sorted_and_scoped(self):
        r = sharing_raw()
        r["resources"]["DEVICE"] = dict(total=64, allocated=48, unallocated=16)

        def add(uid, owner, replicas, allocated, minutes):
            w = normalize(
                Mock(cfg={}),
                job(uid, owner, replicas),
                "trainingJob",
                "PENDING" if allocated < replicas else "RUNNING",
                NOW,
                workers(allocated),
            )
            w["queue_age_seconds"] = minutes * 60
            r["workloads"].append(w)

        add("part", "b", 2, 1, 22)
        add("big", "c", 3, 3, 0)
        add("old", "d", 1, 0, 31)
        add("small", "d", 1, 0, 9)
        add("over", "c", 1, 0, 50)
        p = PolicyConfig(
            groups={
                **POLICY.groups,
                "gamma": dict(gpu_quota=8, members=["c"]),
                "delta": dict(gpu_quota=16, members=["d"]),
            }
        )
        s = evaluate(r, p)
        notices = [a for a in s["alerts"] if a["kind"] == "sharing"]
        self.assertEqual(len(notices), 1)
        event = notices[0]["sharing"]
        self.assertEqual(event["excess_groups"], ["gamma", "alpha"])
        self.assertEqual(
            [
                (v["group"], v["waiting_gpu"], v["longest_seconds"])
                for v in event["demand"]
            ],
            [("delta", 8, 1860), ("beta", 8, 1320)],
        )
        self.assertIn("16 卡", notices[0]["message"])
        self.assertIn("24 卡", notices[0]["message"])
        self.assertEqual(s["groups"][0]["coordinate_with"], ["delta", "beta"])
        r["workloads"] = [t for t in r["workloads"] if t["user"] not in {"b", "d"}]
        self.assertFalse(any(a["kind"] == "sharing" for a in evaluate(r, p)["alerts"]))

    def test_physical_shortage_is_not_a_return_request(self):
        for free, whole, reason in [(6, 0, "共享池 GPU"), (22, 1, "节点碎片")]:
            r = sharing_raw()
            r["shared_pool"].update(remaining_gpu=free, whole_nodes=whole)
            s = evaluate(r, POLICY)
            (a,) = s["alerts"]
            self.assertEqual(a["code"], "sharing.bottleneck")
            self.assertIn(reason, a["message"])
            self.assertEqual(a["sharing"]["excess_groups"], [])
            self.assertEqual(s["groups"][0]["status"], "burst")

    def test_mixed_limits_share_one_remaining_budget(self):
        r = sharing_raw()
        r["shared_pool"].update(remaining_gpu=8, whole_nodes=1)
        r["workloads"].append(
            normalize(Mock(cfg={}), job("third", "b", 1), "trainingJob", "PENDING", NOW)
        )
        alerts = evaluate(r, POLICY)["alerts"]
        self.assertEqual(
            [a["code"] for a in alerts], ["sharing.coordinate", "sharing.bottleneck"]
        )
        self.assertEqual(
            [a["sharing"]["demand"][0]["waiting_gpu"] for a in alerts], [8, 8]
        )

    def test_no_pressure_when_room_is_zero_or_evidence_is_incomplete(self):
        for target in (0, None):
            p = PolicyConfig(
                groups={**POLICY.groups, "beta": dict(gpu_quota=target, members=["b"])}
            )
            self.assertFalse(evaluate(sharing_raw(), p)["alerts"])
        r = sharing_raw()
        r["pending_complete"] = False
        self.assertFalse(evaluate(r, POLICY)["alerts"])
        r = sharing_raw()
        r["workloads"][1]["queue_age_seconds"] = 600
        self.assertEqual(len(evaluate(r, POLICY)["alerts"]), 1)
        r["workloads"][1]["queue_age_seconds"] = 599
        self.assertFalse(evaluate(r, POLICY)["alerts"])
        self.assertFalse(evaluate(raw(), POLICY)["alerts"])
        r = sharing_raw()
        del r["shared_pool"]
        r["resources"]["DEVICE"]["unallocated"] = 0
        self.assertFalse(evaluate(r, POLICY)["alerts"])
        r = sharing_raw()
        r["workloads"][0]["user"] = "b"
        self.assertFalse(evaluate(r, POLICY)["alerts"])
        r = sharing_raw()
        limit = POLICY.model_copy(
            update={
                "pending_pressure": POLICY.pending_pressure.model_copy(
                    update={"min_jobs": 2}
                )
            }
        )
        self.assertFalse(evaluate(r, limit)["alerts"])

    def test_other_group_pressure_is_advisory(self):
        s = evaluate(sharing_raw(), POLICY)
        self.assertEqual(s["groups"][0]["status"], "coordinate")
        self.assertEqual(s["groups"][0]["coordinate_with"], ["beta"])
        self.assertEqual(s["groups"][-1]["gpu_quota"], 8)
        self.assertEqual(s["capacity"]["waiting_gpu"], 16)
        self.assertEqual(
            [a["severity"] for a in s["alerts"] if a["kind"] == "sharing"], ["warning"]
        )

    def test_same_group_or_short_wait(self):
        for field, value in [("user", "a"), ("queue_age_seconds", 599)]:
            r = sharing_raw()
            r["workloads"][1][field] = value
            self.assertEqual(evaluate(r, POLICY)["groups"][0]["status"], "burst")

    def test_incomplete_does_not_trigger_coordination_or_ready(self):
        r = raw()
        r["pending_complete"] = False
        s = evaluate(r, POLICY)
        self.assertEqual(s["groups"][0]["status"], "unknown")
        self.assertFalse(any(a["kind"] == "sharing" for a in s["alerts"]))
        store = SnapshotStore()
        store.publish(s)
        self.assertFalse(store.status(60)["ready"])

    def test_starting_is_not_waiting(self):
        r = raw()
        w = workers(18)
        w[-1]["phase"] = "INITIALIZING"
        t = normalize(
            Mock(cfg={}), job("second", "b", 18), "trainingJob", "PENDING", NOW, w
        )
        r["workloads"][1] = t
        r["resources"]["DEVICE"] = dict(total=384, allocated=160, unallocated=224)
        s = evaluate(r, POLICY)
        self.assertEqual((t["stage"], t["worker_phases"]["RUNNING"]), ("STARTING", 17))
        self.assertEqual(s["capacity"]["waiting_gpu"], 0)
        self.assertEqual(s["capacity"]["attributed_gpu"], 160)
        self.assertFalse(s["pending_workloads"])
        self.assertEqual(s["groups"][0]["status"], "burst")

    def test_aid_request_without_gpu_telemetry(self):
        for gpu, cpu, memory, violations in (
            (0, 8, 24, set()),
            (0, 8, 25, {"memory_limit"}),
            (0, 9, 24, {"cpu_limit"}),
            (0, 9, 25, {"memory_limit", "cpu_limit"}),
            (1, 14, 240, set()),
            (1, 15, 241, {"memory_limit", "cpu_limit"}),
        ):
            data = raw()
            aid = job("dev", "A", 1)
            aid["spec"]["vc_job"]["tasks"][0]["resource_spec"] = dict(
                accelerate_device_count=gpu, cpu_count=cpu, memory_gib=memory
            )
            data["workloads"] = [normalize(Mock(cfg={}), aid, "aid", "RUNNING", NOW)]
            result = evaluate(data, POLICY)
            row = result["workloads"][0]
            self.assertEqual(row["placements"], [])
            self.assertEqual(
                {a["code"].split(".")[-1] for a in result["alerts"]}, violations
            )
            for alert in result["alerts"]:
                self.assertIn("上限", alert["message"])
                self.assertTrue(alert["observed"] and alert["limit"])

    def test_partial_counts_only_gap(self):
        row = normalize(
            Mock(cfg={}), job("partial", "a"), "trainingJob", "PENDING", NOW, workers(1)
        )
        self.assertEqual(
            (row["stage"], row["total_gpu"], row["waiting_gpu"]), ("PARTIAL", 8, 8)
        )

    def test_scoping_and_ambiguous_rows(self):
        row = {
            "current_properties": {
                "workload_properties": {"queue": {"id": "/queues/cpu"}}
            }
        }
        self.assertFalse(scoped(row, "/queues/q", "q"))
        self.assertIsNone(scoped({}, "/queues/q", "q"))
        self.assertIsNone(scoped(dict(row, queue="q"), "/queues/q", "q"))
        with self.assertRaises(RuntimeError):
            quota({"type": "RESERVED"})

    def test_truncated_or_repeated_worker_page(self):
        for token in [None, "repeat"]:
            with self.assertRaises(RuntimeError):
                list(
                    pages(
                        lambda _: dict(
                            workers=workers(1), total_size=2, next_page_token=token
                        ),
                        "workers",
                    )
                )

    def test_releasing_workers_count_until_freed_without_waiting_demand(self):
        c = Mock(cfg={})
        c._get_queue_id.return_value = "/queues/q"
        c.client._make_management_request.return_value = dict(
            properties=dict(
                type="ELASTIC",
                quota=[
                    dict(resource_type="DEVICE", total=32, allocated=8, unallocated=24)
                ],
            )
        )
        c.client.list_training_jobs.side_effect = [
            dict(training_jobs=[]),
            dict(training_jobs=[job("ending", "a")]),
            dict(training_jobs=[job("ending", "a"), job("freed", "b")]),
        ]

        def fetch(name, **kwargs):
            items = workers(2)
            items[0]["phase"] = "TERMINATING" if name == "ending" else "TERMINATED"
            items[1]["phase"] = "TERMINATED"
            return dict(workers=items)

        c.client.list_training_job_workers.side_effect = fetch
        collector = ElasticCollector(c, "q", "cluster-p")
        with (
            patch(
                "clusterx_monitor.clusterx._workspace_resource_lifecycle",
                return_value=([], True),
            ),
            patch.object(collector.gateway, "query_gpu_telemetry", return_value=[]),
            patch.object(collector.gateway, "query_workload_history", return_value={}),
        ):
            result = evaluate(collector.collect(), POLICY)
        self.assertIn(
            'state="TERMINATING"',
            c.client.list_training_jobs.call_args.kwargs["filter_str"],
        )
        self.assertTrue(result["pending_complete"])
        self.assertEqual(result["capacity"]["waiting_gpu"], 0)
        self.assertEqual(result["capacity"]["attributed_gpu"], 8)
        self.assertEqual(result["groups"][0]["allocated_gpu"], 8)
        self.assertEqual(result["users"][0]["allocated_gpu"], 8)
        self.assertEqual(result["users"][1]["workload_count"], 0)
        self.assertEqual([w["stage"] for w in result["workloads"]], ["TERMINATING"])
        self.assertEqual(result["workloads"][0]["policy_status"], "terminating")

    def test_queue_inventory_no_bound_nodes(self):
        c = Mock(cfg={})
        c._get_queue_id.return_value = "/queues/q"
        c.client._make_management_request.return_value = dict(
            properties=dict(
                type="ELASTIC",
                advanced_settings={"dequeue_strategy": "BALANCED"},
                machine_type_allocation=[
                    dict(
                        cluster_capacity=dict(
                            resource_capacities=[
                                dict(
                                    resource_type="DEVICE",
                                    unit="card",
                                    total="1024",
                                    unallocated="80",
                                )
                            ]
                        )
                    )
                ],
                quota=[
                    dict(
                        resource_type="DEVICE",
                        total="384",
                        allocated="17",
                        unallocated="367",
                    )
                ],
            )
        )
        c.client.list_training_jobs.side_effect = [
            dict(training_jobs=[], total_size=0),
            dict(training_jobs=[job("first", "a")], total_size=1),
            dict(training_jobs=[], total_size=0),
        ]
        c.client.list_training_job_workers.return_value = dict(
            workers=workers(2), total_size=2
        )
        aid = dict(
            name="dev",
            uid="aid",
            current_properties=dict(
                host_ip="10.120.1.1",
                ownership=dict(creator_name="B"),
                workload_properties=dict(
                    queue=dict(id="/queues/q"),
                    base_spec=dict(accelerate_device_count=1, cpu="14", memory="120Gi"),
                ),
            ),
        )
        collector = ElasticCollector(c, "q", "cluster-p")
        metric = dict(
            Hostname="host-10-1-1-1",
            exported_pod="dev-0",
            UUID="card",
            monitor_metric="gpu-compute-util",
            label_resource_compute_sensecore_cn_workload_uid="aid",
        )
        with (
            patch(
                "clusterx_monitor.clusterx._workspace_resource_lifecycle",
                side_effect=[([], True), ([], True), ([aid], True), ([], True)],
            ),
            patch.object(
                collector.gateway,
                "query_gpu_telemetry",
                return_value=[dict(metric=metric, value=[0, "32"])],
            ),
            patch.object(collector.gateway, "query_workload_history", return_value={}),
        ):
            s = evaluate(collector.collect(), POLICY)
        self.assertEqual(s["scheduling"]["strategy"], "BALANCED")
        c.client.list_queue_nodes.assert_not_called()
        self.assertEqual(s["capacity"]["attributed_gpu"], 17)
        # A queue allocation budget is not an inventory of physical cards.
        self.assertIsNone(s["capacity"]["pool"])
        c.client._make_management_request.assert_called_once_with("GET", "/queues/q")
        self.assertEqual(len(s["workloads"]), 2)
        self.assertEqual(s["workloads"][1]["telemetry"]["gpu_compute_util_avg_pct"], 32)
        self.assertEqual(s["workloads"][1]["total_memory_gib"], 120)
        self.assertEqual(
            s["workloads"][1]["placements"][0]["node"],
            s["workloads"][0]["placements"][0]["node"],
        )


class TrainingSpecs(unittest.TestCase):
    def test_exact_per_role_not_job_total(self):
        from clusterx_monitor.dashboard import task_fields
        from clusterx_monitor.models import TrainingConfig
        from clusterx_monitor.notifications.rules import snapshot_signals

        cfg = POLICY.training
        self.assertEqual([t["gpu"] for t in cfg.tiers()], [1, 2, 4, 8])
        src = raw()
        result = evaluate(src, POLICY)
        self.assertEqual(result["training_tiers"], cfg.tiers())
        self.assertFalse(task_fields(result["workloads"][0])["resource_violation"])
        for counts in ([], [1, 1], [0, 2], [True]):
            with self.assertRaises(ValueError):
                TrainingConfig(gpu_counts_per_node=counts)
        for gpu, cpu, mem, violation in (
            (1, 8, 64, True),
            (2, 28, 239, True),
            (3, 42, 360, True),
            (4, 56, 480, False),
            (0, 8, 64, False),
            (0, 15, 64, True),
            (1, None, 120, False),
        ):
            with self.subTest(shape=(gpu, cpu, mem)):
                spec = job("multi", "A")
                spec["spec"]["vc_job"]["tasks"].append(
                    dict(
                        replicas=2,
                        resource_spec=dict(
                            accelerate_device_count=gpu,
                            cpu_count=cpu,
                            memory_gib=mem,
                            machine_types=[cfg.machine_type],
                        ),
                    )
                )
                src["workloads"] = [
                    normalize(
                        Mock(cfg={}), spec, "trainingJob", "RUNNING", NOW, workers(2)
                    )
                ]
                board = evaluate(src, POLICY)
                row = board["workloads"][0]
                self.assertEqual(task_fields(row)["resource_violation"], violation)
                if gpu and violation:
                    self.assertIn("resource.training.tier", row["finding_codes"])
                    self.assertIn("训练规格不匹配", task_fields(row)["issues"][0])
                    signals = snapshot_signals(
                        row, board, POLICY, NOW.timestamp(), False
                    )
                    self.assertIn(
                        "resource.training.tier", str(signals["policy.resources"])
                    )
