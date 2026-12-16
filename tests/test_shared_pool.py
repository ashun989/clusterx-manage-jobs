from copy import deepcopy
import unittest

from test_elastic import POLICY, raw, workers, job, NOW, Mock
from clusterx_monitor.capacity import allocation_quota, cluster_inventory
from clusterx_monitor.elastic import pages
from clusterx_monitor.elastic import normalize
from clusterx_monitor.sharing import evaluate


def properties(total="2200", left="100"):
    cards = dict(resource_type="DEVICE", unit="card", total=total, unallocated=left)
    return dict(
        machine_type_allocation=[
            dict(
                machine_type="private-other-info",
                cluster_capacity=dict(
                    total=0, remaining=0, resource_capacities=[cards]
                ),
            )
        ]
    )


def snapshot(replicas=18, assigned=0, pool=124, queue=165, cpu=2198, memory=18840):
    data = raw()
    data.update(queue="test", interval_s=60)
    data["resources"] = dict(
        DEVICE=dict(total=400, allocated=400 - queue, unallocated=queue),
        CPU=dict(unit="core", unallocated=cpu),
        MEMORY=dict(unit="GiB", unallocated=memory),
    )
    data["shared_pool"] = (
        dict(total_gpu=2000, remaining_gpu=pool) if pool is not None else None
    )
    data["workloads"] = [
        normalize(
            Mock(cfg={}),
            job("test", "A", replicas),
            "trainingJob",
            "PENDING",
            NOW,
            workers(assigned),
        )
    ]
    return data


class PoolTest(unittest.TestCase):
    def test_allocation_quota_is_separate(self):
        prop = properties()
        self.assertEqual(
            allocation_quota(prop), dict(total_gpu=2200, remaining_gpu=100)
        )
        self.assertEqual(allocation_quota(properties(left="0"))["remaining_gpu"], 0)
        for value in (None, "", False, "1.5", -1, "NaN", 2201):
            self.assertIsNone(allocation_quota(properties(left=value)))
        self.assertIsNone(allocation_quota({}))
        duplicate = deepcopy(prop)
        duplicate["machine_type_allocation"] *= 2
        self.assertIsNone(allocation_quota(duplicate))
        caps = prop["machine_type_allocation"][0]["cluster_capacity"][
            "resource_capacities"
        ]
        caps *= 2
        self.assertIsNone(allocation_quota(prop))

    def check(self, **kwargs):
        result = evaluate(snapshot(**kwargs), POLICY)
        task = result["pending_workloads"][0]
        self.assertFalse(task["policy_findings"])
        expected = (
            ["sharing.bottleneck"] if task["wait_check"]["state"] in {"pool", "both"} else []
        )
        self.assertEqual([a["code"] for a in result["alerts"]], expected)
        return task["wait_check"]

    def test_local_vs_pool_is_per_task(self):
        r = self.check()
        self.assertEqual(r["state"], "pool")
        self.assertEqual([v["shortfall"] for v in r["comparisons"]], [0, 20, 0, 0])
        self.assertEqual(self.check(queue=140)["state"], "both")
        self.assertEqual(
            self.check(pool=144, queue=144, cpu=2016, memory=17280)["state"],
            "no_shortfall",
        )
        self.assertEqual(self.check(pool=144, cpu=2015)["state"], "queue")
        self.assertEqual(self.check(pool=144, memory=17279)["state"], "queue")
        self.assertEqual(self.check(pool=0)["state"], "pool")
        self.assertEqual(self.check(pool=None)["state"], "unknown")
        self.assertEqual(self.check(pool=None, queue=100)["state"], "queue")

    def test_partial_counts_assigned_workers_once(self):
        r = self.check(assigned=3)
        self.assertEqual(r["state"], "no_shortfall")
        self.assertEqual(
            [v["needed"] for v in r["comparisons"]], [120, 120, 1680, 14400]
        )
        data = snapshot(assigned=3)
        data["pending_complete"] = False
        result = evaluate(data, POLICY)
        self.assertEqual(
            result["pending_workloads"][0]["wait_check"],
            dict(state="unknown", comparisons=[]),
        )
        self.assertEqual(result["capacity"]["pool"]["remaining_gpu"], 124)

    def test_physical_nodes_and_overcommit_never_mix(self):
        prop = properties()
        prop["cluster"] = {"id": "/clusters/c"}

        def node(uid, free, disabled=False):
            return dict(
                uid=str(uid),
                host_ip="sensitive",
                machine_type="private-other-info",
                scheduling_state=dict(scheduling_disabled=disabled),
                kubernetes_node_status={"state": "READY"},
                queue=None,
                state="RUNNING",
                summary_data=[
                    dict(
                        resource_type="DEVICE",
                        unit="device",
                        total="8",
                        allocated=str(8 - free),
                        unallocated=str(free),
                        fault="0",
                    )
                ],
            )

        client = Mock()

        def read(rows, expected=250):
            client._make_management_request.side_effect = [
                dict(
                    properties=dict(
                        node_status=dict(total=expected),
                        capacity_oversubscription_ratio=1.1,
                    )
                ),
                dict(nodes=rows[:100], total_size=len(rows), next_page_token="page"),
                dict(nodes=rows[100:200], total_size=len(rows), next_page_token="more"),
                dict(nodes=rows[200:], total_size=len(rows)),
            ]
            return cluster_inventory(client, "/clusters/c/queues/current", prop, pages)

        rows = [node(i, 8 if i < 52 else 4 if i < 60 else 0) for i in range(250)]
        pool = read(rows)
        self.assertEqual(
            (
                pool["nodes"],
                pool["total_gpu"],
                pool["allocated_gpu"],
                pool["remaining_gpu"],
                pool["whole_nodes"],
            ),
            (250, 2000, 1552, 448, 52),
        )
        self.assertNotIn("sensitive", repr(pool))
        self.assertNotIn("private-other-info", repr(pool))
        self.assertEqual(
            (pool["quota_total_gpu"], pool["quota_remaining_gpu"]), (2200, 100)
        )
        data = snapshot()
        data["shared_pool"] = pool
        self.assertEqual(
            evaluate(data, POLICY)["pending_workloads"][0]["wait_check"]["state"],
            "unknown",  # GPU-only inventory cannot confirm CPU or memory fit
        )
        rows[0] = node(0, 8, True)
        rows[1]["queue"] = {"name": "reserved"}
        self.assertEqual(read(rows)["remaining_gpu"], 432)
        self.assertIsNone(read(rows, expected=251))
        rows[2]["kubernetes_node_status"]["state"] = "NOT_READY"
        rows[3]["summary_data"][0]["fault"] = "1"
        self.assertEqual(read(rows)["remaining_gpu"], 416)
        rows[4]["uid"] = "5"
        with self.assertRaisesRegex(RuntimeError, "duplicate nodes"):
            read(rows)
        rows[4]["uid"] = "4"
        rows[0] = node(0, 8)
        rows[0]["summary_data"][0]["allocated"] = "3"
        self.assertIsNone(read(rows))

    def test_fragmentation_is_separate_from_total_gpu_shortage(self):
        data = snapshot(replicas=3, assigned=1)
        data["shared_pool"] = dict(remaining_gpu=20, gpu_per_node=8, whole_nodes=1)
        r = evaluate(data, POLICY)["pending_workloads"][0]["wait_check"]
        self.assertEqual(r["state"], "fragmented")
        self.assertEqual(
            r["comparisons"][-1],
            dict(resource="whole_nodes", needed=2, remaining=1, shortfall=1),
        )
