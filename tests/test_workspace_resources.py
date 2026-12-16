import unittest
from unittest.mock import Mock, patch

from test_elastic import POLICY, NOW, raw
from clusterx_monitor.elastic import normalize, ElasticCollector
from clusterx_monitor.workspace import cpu_spot
from clusterx_monitor.sharing import evaluate
from clusterx_monitor.usage import sample
from clusterx_monitor.notifications.rules import snapshot_signals

QID = "/regions/test/clusters/cluster-p/queues/current"
WS = "/regions/test/workspaces/current"


def aid(name="dev", memory="32Gi"):
    return dict(
        name=name,
        uid=name,
        id=WS + "/aids/" + name,
        current_properties=dict(
            ownership=dict(creator_name="B"),
            workload_properties=dict(
                priority="NORMAL",
                queue=dict(
                    type="SPOT", id="/regions/test/clusters/cluster-cpu/queues/test"
                ),
                base_spec=dict(cpu="8", memory=memory),
            ),
        ),
    )


class WorkspaceTest(unittest.TestCase):
    def test_workspace_boundary(self):
        row = aid()
        self.assertTrue(cpu_spot(row, QID, WS))
        self.assertFalse(cpu_spot(row, QID, WS + "2"))
        self.assertFalse(cpu_spot(row, QID.replace("test", "another"), WS))
        props = row["current_properties"]["workload_properties"]
        props["queue"]["type"] = "ELASTIC"
        self.assertFalse(cpu_spot(row, QID, WS))
        props["queue"]["type"] = "SPOT"
        props["base_spec"]["accelerate_device_count"] = 1
        self.assertFalse(cpu_spot(row, QID, WS))

    def test_real_shape_collection_and_notification(self):
        c = Mock(cfg={})
        c._get_queue_id.return_value = QID
        c.client._get_base_path.return_value = WS
        c.client._make_management_request.return_value = dict(
            properties=dict(
                type="ELASTIC",
                quota=[
                    dict(resource_type="DEVICE", total=16, allocated=0, unallocated=16)
                ],
            )
        )
        c.client.list_training_jobs.return_value = dict(training_jobs=[], total_size=0)
        foreign = aid("different")
        foreign["id"] = WS + "2/aids/different"
        collector = ElasticCollector(c, "current", "cluster-p")
        with (
            patch(
                "clusterx_monitor.clusterx._workspace_resource_lifecycle",
                side_effect=[
                    ([], True),
                    ([], True),
                    ([aid(), foreign], True),
                    ([], True),
                ],
            ),
            patch.object(collector.gateway, "query_gpu_telemetry", return_value=[]),
            patch.object(collector.gateway, "query_workload_history", return_value={}),
        ):
            snapshot = evaluate(collector.collect(), POLICY)
        self.assertTrue(snapshot["pending_complete"])
        self.assertEqual(snapshot["capacity"]["attributed_gpu"], 0)
        (row,) = snapshot["workloads"]
        self.assertTrue(row["cpu_spot"])
        self.assertEqual(
            (
                row["requested_gpu"],
                row["total_cpu"],
                row["total_memory_gib"],
                row["priority"],
            ),
            (0, 8, 32, "NORMAL"),
        )
        self.assertEqual(
            snapshot["alerts"][0]["code"], "resource.development.memory_limit"
        )
        self.assertEqual(
            snapshot_signals(row, snapshot, POLICY, NOW.timestamp(), False)[
                "policy.resources"
            ]["level"],
            1,
        )

    def test_pending_spot_never_changes_gpu_pressure_or_history(self):
        data = raw()
        data["workloads"] = data["workloads"][:1]
        base = evaluate(data, POLICY)
        row = normalize(Mock(cfg={}), aid(), "aid", "PENDING", NOW, spot=True)
        row["queue_age_seconds"] = 7200
        data["workloads"].append(row)
        result = evaluate(data, POLICY)
        self.assertEqual(result["capacity"], base["capacity"])
        self.assertEqual(result["pending_pressure"], base["pending_pressure"])
        self.assertTrue(result["pending_complete"])
        self.assertEqual(sample(result)[:3], sample(base)[:3])
        self.assertNotIn("wait_check", result["pending_workloads"][0])
        self.assertEqual(result["pending_workloads"][0]["stage"], "WAITING")

    def test_development_limit(self):
        data = raw()
        data["workloads"] = [
            normalize(
                Mock(cfg={}), aid(str(i), "24Gi"), "aid", "RUNNING", NOW, spot=True
            )
            for i in range(POLICY.development.max_instances_per_user + 1)
        ]
        result = evaluate(data, POLICY)
        self.assertEqual(
            {a["code"] for a in result["alerts"]},
            {"resource.development.instances_per_user"},
        )
        data["workloads"].pop()
        self.assertFalse(evaluate(data, POLICY)["alerts"])

    def test_lws_sizes_include_leader(self):
        def pod(gpu):
            return dict(
                containers=[
                    dict(
                        resource=dict(
                            accelerate_device_count=gpu, cpu_count=16, memory_gib=32
                        )
                    )
                ]
            )

        template = dict(leader=pod(1), worker=pod(2), size=3)
        spec = dict(lws=dict(replicas=2, leader_worker_template=template))
        item = dict(uid="air", name="inference", spec=spec)

        def read(state):
            return normalize(Mock(cfg={}), item, "air", state, NOW)

        running = read("RUNNING")
        self.assertEqual(
            (
                running["requested_gpu"],
                running["total_cpu"],
                running["total_memory_gib"],
            ),
            (10, 96, 192),
        )
        self.assertEqual(running["placements"], [])
        self.assertEqual(read("PENDING")["waiting_gpu"], 10)
        template["size"] = 1
        self.assertEqual(read("RUNNING")["requested_gpu"], 2)
        spec["lws"]["replicas"] = 0
        self.assertEqual(read("RUNNING")["requested_gpu"], 0)
        del spec["lws"]["replicas"]
        self.assertIsNone(read("RUNNING")["requested_gpu"])
