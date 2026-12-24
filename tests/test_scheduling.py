"""Dispatch constraints remain independent of per-job capacity checks."""

from copy import deepcopy
from datetime import timedelta
from unittest import TestCase
from unittest.mock import Mock

from test_elastic import NOW, POLICY, evaluate, job, normalize, sharing_raw
from clusterx_monitor.scheduling import dequeue_strategy


def sample(strategy="BALANCED"):
    d = sharing_raw()
    d["dequeue_strategy"] = strategy
    d["resources"]["DEVICE"].update(total=400, allocated=262, unallocated=138)
    d["resources"]["CPU"]["unallocated"] = 1932
    d["resources"]["MEMORY"]["unallocated"] = 16560
    d["shared_pool"].update(remaining_gpu=341, whole_nodes=36)
    d["workloads"] = []
    for i, gpu in enumerate([144] + [8] * 6 + [4] * 5 + [1] * 3 + [2] * 2):
        j = job(str(i), "a" if not i else "b", max(1, gpu // 8))
        j["spec"]["priority"] = 1 if i else 3
        j["status"]["create_time"] = (NOW - timedelta(minutes=60 - i)).isoformat()
        n = min(gpu, 8)
        j["spec"]["vc_job"]["tasks"][0]["resource_spec"] = dict(
            accelerate_device_count=n, cpu_count=14 * n, memory_gib=120 * n
        )
        d["workloads"].append(normalize(Mock(cfg={}), j, "trainingJob", "PENDING", NOW))
    return d


class SchedulingTests(TestCase):
    def test_balanced_and_released(self):
        d = sample()
        s = evaluate(d, POLICY)
        self.assertEqual(
            s["scheduling"],
            dict(
                strategy="BALANCED",
                status="available",
                blocker_ids=["0"],
                blocked_tasks=16,
                blocked_gpu=75,
            ),
        )
        head, *others = s["pending_workloads"]
        self.assertNotIn("policy_wait", head)
        self.assertEqual(head["wait_check"]["comparisons"][0]["shortfall"], 6)
        for task in others:
            self.assertEqual(task["wait_check"]["state"], "no_shortfall")
            self.assertEqual(
                task["policy_wait"],
                dict(
                    strategy="BALANCED",
                    source="inferred",
                    reason="higher_priority",
                    blocker_id="0",
                ),
            )
        d["workloads"][0].update(stage="STARTING", waiting_gpu=0)
        s = evaluate(d, POLICY)
        self.assertEqual(s["scheduling"]["blocked_tasks"], 0)
        self.assertFalse(any(t.get("policy_wait") for t in s["pending_workloads"]))

    def test_no_assumptions_on_missing_or_incomplete_data(self):
        for value in (None, [], {}, {"dequeue_strategy": 3}):
            self.assertIsNone(dequeue_strategy({"advanced_settings": value}))
        for strategy, complete, status in [
            (None, True, "unknown_strategy"),
            ("NEW", True, "unknown_strategy"),
            ("BALANCED", False, "incomplete"),
            ("HIGH_UTILIZATION", True, "available"),
        ]:
            s = evaluate(dict(sample(strategy), pending_complete=complete), POLICY)
            self.assertEqual(s["scheduling"]["status"], status)
            self.assertEqual(s["scheduling"]["blocked_tasks"], 0)
        d = sample()
        d["workloads"][1]["priority"] = None
        self.assertEqual(
            evaluate(d, POLICY)["scheduling"]["status"], "unknown_priority"
        )

    def test_multiple_leaders_strict_fifo_and_ties(self):
        d = sample()
        d["workloads"][1]["priority"] = "HIGHEST"
        d["workloads"].reverse()
        s = evaluate(d, POLICY)
        self.assertEqual(s["scheduling"]["blocker_ids"], ["0", "1"])
        self.assertEqual(s["scheduling"]["blocked_gpu"], 67)
        d["dequeue_strategy"] = "STRONG_PRIORITY"
        s = evaluate(d, POLICY)
        self.assertEqual(s["scheduling"]["blocker_ids"], ["0"])
        self.assertEqual(s["pending_workloads"][-2]["policy_wait"]["reason"], "fifo")
        d["workloads"][-2]["create_time"] = d["workloads"][-1]["create_time"]
        self.assertEqual(evaluate(d, POLICY)["scheduling"]["blocked_tasks"], 15)

    def test_partial_only_counts_gap_and_excludes_spot_and_sharing(self):
        d = sharing_raw()
        d["dequeue_strategy"] = "BALANCED"
        d["workloads"][1]["priority"] = "NORMAL"
        spot = deepcopy(d["workloads"][1])
        spot.update(
            cpu_spot=True,
            queue_key="spot",
            priority="HIGHEST",
            workload_id="spot",
            waiting_gpu=0,
        )
        d["workloads"].append(spot)
        self.assertEqual(evaluate(d, POLICY)["scheduling"]["blocked_tasks"], 0)
        high = job("lead", "a", 3)
        high["spec"]["priority"] = 2
        d["workloads"].append(
            normalize(Mock(cfg={}), high, "trainingJob", "PENDING", NOW)
        )
        d["workloads"][1].update(stage="PARTIAL", waiting_gpu=8, total_gpu=8)
        s = evaluate(d, POLICY)
        self.assertEqual(s["scheduling"]["blocked_gpu"], 8)
        self.assertFalse(
            any(a.get("code") == "sharing.coordinate" for a in s["alerts"])
        )
        self.assertNotIn("policy_wait", s["pending_workloads"][1])
