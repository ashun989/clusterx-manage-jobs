"""Client contract tests against synthetic Monitor v6 payloads."""

import contextlib
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest import TestCase, mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client/src"))
from clusterx_monitor_cli import (
    monitor_cli as cli,
    clusterx_exec as wrapper,
    pt,
    advice,
)


def sample():
    return dict(
        snapshot_id="one",
        generated_at=datetime.now(timezone.utc).isoformat(),
        interval_s=60,
        queues=dict(
            elastic=dict(
                cluster="pt",
                name="p",
                complete=True,
                gpu=dict(remaining=32),
                cpu=dict(remaining=300),
                memory=dict(remaining=3000),
            ),
            spot=dict(complete=True, fits=3),
        ),
        capacity=dict(
            total_gpu=400, pool=dict(remaining_gpu=15, gpu_per_node=8, whole_nodes=1)
        ),
        groups=[
            dict(group="team", gpu_quota=16, allocated_gpu=12),
            dict(group="default", gpu_quota=384, allocated_gpu=0),
        ],
        users=[
            dict(user="a", group="team", usage={"machines": 0}),
            dict(user="idle", group="team", usage={"machines": 0}),
        ],
        tasks=[
            dict(
                workload_id="job1",
                workload_name="one",
                stage="PARTIAL",
                type="trainingJob",
                queue_key="elastic",
                user="a",
                group="team",
                wait_check=dict(
                    state="fragmented",
                    comparisons=[dict(resource="whole_nodes", shortfall=1)],
                ),
            ),
            dict(
                workload_id="spot1",
                workload_name="two",
                stage="RUNNING",
                type="aid",
                queue_key="spot",
                user="a",
                group="team",
            ),
        ],
        alerts=[
            dict(subject_type="group", subject="team", severity="warning"),
            dict(subject_type="workload", subject="job1", severity="error"),
        ],
    )


class ClientTest(TestCase):
    def setUp(self):
        self.board = sample()

    def run_cli(self, *args, who="a", expected=0):
        def fetch(endpoint, method, path, **kw):
            if path.endswith("/planning/estimate"):
                self.assertEqual(method, "POST")
                return kw["json"]
            self.assertEqual(method, "GET")
            if path.endswith("/capacity"):
                return {"standard_gpu": 21}
            if path.endswith("/planning/history"):
                return kw["params"]
            if path.endswith("/pool"):
                return {
                    "pool": self.board["capacity"]["pool"],
                    "generated_at": self.board["generated_at"],
                }
            if path.endswith("/dashboard"):
                return self.board
            if path.endswith("/policy"):
                return dict(
                    valid=True, policy=dict(development=dict(max_instances_per_user=2))
                )
            if path.endswith("/resource-usage"):
                return {**kw["params"], "covered_seconds": 30, "hours": {"cpu": 0}}
            raise AssertionError(path)

        out = io.StringIO()
        with (
            mock.patch.object(cli, "_request", side_effect=fetch),
            mock.patch.dict(os.environ, {"CLUSTERX_USER": who}),
            mock.patch.object(sys, "argv", ["client", *args, "--format", "json"]),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            try:
                status = cli.main()
            except SystemExit as e:
                status = e.code
            self.assertEqual(status, expected)
        return json.loads(out.getvalue()) if out.getvalue() else None

    def test_sharing_alert_scopes(self):
        a = dict(
            subject="sharing.coordinate",
            subject_type="queue",
            sharing=dict(excess_groups=["team"], demand=[dict(group="waiting")]),
        )
        self.board["alerts"] = [a]
        self.assertEqual(pt.alerts(self.board, "idle"), [a])
        self.assertEqual(pt.alerts(self.board, group="waiting"), [a])
        self.assertEqual(pt.alerts(self.board, group="unrelated"), [])
        self.assertEqual(pt.alerts(self.board, user="unknown"), [])
        self.board["freshness"] = {"stale": True}
        self.assertEqual(pt.alerts(self.board), [])

    def test_planning(self):
        self.assertEqual(self.run_cli("capacity")["standard_gpu"], 21)
        spec = ["--nodes", "2", "--gpus-per-node", "4"]
        self.assertEqual(self.run_cli("plan", *spec), dict(gpu=4, nodes=2, user="a"))
        self.assertEqual(
            self.run_cli("availability", *spec, "--days", "7"),
            dict(gpu=4, nodes=2, days=7),
        )
        self.run_cli("plan", "--nodes", "0", expected=2)
        self.run_cli("availability", "--days", "31", expected=2)

    def test_balances_and_scoped_views(self):
        self.assertEqual(self.run_cli("overview")["group_targets"]["difference_gpu"], 0)
        self.assertEqual(self.run_cli("groups")[0]["remaining_gpu"], 4)
        self.assertEqual(self.run_cli("queues")["queues"]["spot"]["fits"], 3)
        self.assertEqual(self.run_cli("pool")["pool"]["whole_nodes"], 1)
        self.assertEqual(
            [
                t["workload_id"]
                for t in self.run_cli("tasks", "--queue", "spot", "--type", "dev")
            ],
            ["spot1"],
        )
        self.assertEqual(len(self.run_cli("alerts", "--mine")), 2)
        self.assertEqual(len(self.run_cli("alerts", "--mine", who="idle")), 1)

    def test_schedule_inference_preserves_resource_evidence(self):
        self.board["tasks"][0]["policy_wait"] = dict(
            reason="higher_priority",
            blocker_id="head",
            strategy="BALANCED",
            source="inferred",
        )
        self.board["scheduling"] = dict(strategy="BALANCED")
        result = self.run_cli("diagnose", "one")
        self.assertEqual(result["policy_wait"]["blocker_id"], "head")
        self.assertEqual(result["state"], "fragmented")
        self.assertIn("高优先级阻塞", self.run_cli("pending")[0]["reason"])
        self.board["generated_at"] = "2020-01-01T00:00:00Z"
        self.assertIsNone(self.run_cli("diagnose", "one")["policy_wait"])

    def test_diagnose_and_stale(self):
        self.assertEqual(self.run_cli("diagnose", "one")["state"], "fragmented")
        self.assertEqual(len(self.run_cli("pending")), 1)
        self.board["freshness"] = dict(stale=True)
        d = self.run_cli("diagnose", "job1", "--fail-on", "stale", expected=4)
        self.assertEqual((d["state"], d["comparisons"]), ("unknown", []))
        self.board["tasks"][1]["workload_name"] = "one"
        self.run_cli("diagnose", "one", expected=2)

    def test_personal_and_usage(self):
        self.run_cli("me", who="", expected=2)
        info = self.run_cli("me", who="Idle")
        self.assertEqual(info["tasks"], [])
        self.assertEqual(info["group"]["gpu_quota"], 16)
        self.assertEqual(info["history"]["7d"]["spot"]["covered_seconds"], 30)
        self.assertEqual(info["development"]["additional_standard_machines"], 2)
        r = self.run_cli(
            "usage", "--mine", "--days", "7", "--queue", "spot", "--type", "dev"
        )
        self.assertEqual(
            (r["name"], r["scope"], r["kind"], r["fleet"], r["end"] - r["start"]),
            ("a", "user", "aid", "spot", 604800),
        )
        self.run_cli("usage", "--queue", "spot", "--type", "training", expected=2)

    def test_preview_is_read_only_and_reports_shortfalls(self):
        with tempfile.TemporaryDirectory() as d:
            config = Path(d) / "profile.yaml"
            config.write_text("default: ssp\nssp: {cluster: pt, queue: p}\n")
            config.chmod(0o600)
            args = [
                "exec",
                "--config",
                str(config),
                "--preview",
                "--",
                "run",
                "-N",
                "2",
                "--gpus-per-task",
                "8",
                "--cpus-per-task",
                "112",
                "--memory-per-task",
                "960",
                "bash",
                "/runner.sh",
            ]
            out = io.StringIO()
            with (
                mock.patch.dict(
                    os.environ,
                    dict(
                        CLUSTERX_USER="a",
                        CLUSTERX_MONITOR_URL="https://example.invalid",
                        CLUSTERX_RESOURCE_POLICY="",
                    ),
                ),
                mock.patch.object(advice, "read", return_value=self.board),
                mock.patch.object(
                    wrapper,
                    "_load_monitor_training_policy",
                    return_value=wrapper._load_training_policy(
                        wrapper.DEFAULT_RESOURCE_POLICY
                    ),
                ),
                mock.patch.object(wrapper.subprocess, "run") as execute,
                mock.patch.object(sys, "argv", args),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(wrapper.main(), 0)
                summary = json.loads(out.getvalue())
                self.assertEqual(
                    (summary["projected_gpu"], summary["shared_gpu"]), (28, 12)
                )
                self.assertEqual(summary["shortfalls"]["whole_nodes"], 1)
                self.assertEqual(summary["shortfalls"]["pool_gpu"], 1)
                args[args.index("112")] = "113"
                self.assertEqual(wrapper.main(), 2)
                execute.assert_not_called()
            self.assertFalse(advice.target_matches(config, self.board, queue="other"))
            self.assertTrue(advice.target_matches(config, self.board))
            self.assertFalse(
                advice.policy_env({"target_match": False})["CLUSTERX_MONITOR_URL"]
            )

    def test_missing_capacity_remains_unknown(self):
        b = pt.prepare(self.board)
        b["capacity"]["pool"] = None
        self.assertIsNone(pt.estimate(b, "a", 1, 8, 80, 320)["shortfalls"]["pool_gpu"])
        b["queues"]["elastic"]["complete"] = False
        self.assertNotIn("shortfalls", pt.estimate(b, "a", 1, 8, 80, 320))
        self.assertEqual(pt.diagnosis(b, b["tasks"][0])["state"], "unknown")


class TrainingTiers(TestCase):
    def setUp(self):
        self.policy = wrapper._load_training_policy(wrapper.DEFAULT_RESOURCE_POLICY)

    def test_tiers_and_argv(self):
        for gpu, cpu, mem in [(1, 14, 120), (2, 28, 240), (4, 56, 480), (8, 112, 960)]:
            base = ["-N", "3", "-e", "X=y", "--no-env", "--mount", "a", "--mount", "b"]
            runner = ["bash", "train.sh", "--gpus-per-task", "3", "--num-nodes", "9"]
            opts, tail = wrapper._run_options(
                ["run", *base, f"--gpus-per-task={gpu}", *runner]
            )
            result, tier, filled = wrapper._plan_training(opts, self.policy)
            self.assertEqual(tail, runner)
            self.assertEqual(result[7:], base)
            self.assertEqual(
                tier,
                dict(machine_type="n2ls.ie.i60b", gpu=gpu, cpu=cpu, memory_gib=mem),
            )
            self.assertEqual(filled, ["--cpus-per-task", "--memory-per-task"])
            self.assertEqual(
                wrapper._summary(result, None, None, {}),
                dict(nodes=3, gpu=3 * gpu, cpu=3 * cpu, memory_gib=3 * mem),
            )

    def test_actual_binary_receives_preview_values(self):
        with tempfile.TemporaryDirectory() as temp:
            cfg = Path(temp) / "test.yaml"
            cfg.write_text("default: ssp\nssp: {}\n")
            cfg.chmod(0o600)
            tail = ["--", "bash", "/runner.sh", "--cpus-per-task", "9"]
            args = [
                "exec",
                "--config",
                str(cfg),
                "--",
                "run",
                "--gpus-per-task=2",
                "--memory-per-task=240GiB",
                *tail,
            ]
            with (
                mock.patch.dict(
                    os.environ,
                    {"CLUSTERX_MONITOR_URL": "", "CLUSTERX_RESOURCE_POLICY": ""},
                ),
                mock.patch.object(
                    wrapper.shutil, "which", return_value="/bin/clusterx"
                ),
                mock.patch.object(
                    wrapper.subprocess,
                    "run",
                    return_value=mock.Mock(returncode=0, stdout="", stderr=""),
                ) as call,
                mock.patch.object(sys, "argv", args),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(wrapper.main(), 0)
                self.assertEqual(
                    call.call_args.args[0],
                    [
                        "/bin/clusterx",
                        "run",
                        "--gpus-per-task",
                        "2",
                        "--cpus-per-task",
                        "28",
                        "--memory-per-task",
                        "240",
                        *tail,
                    ],
                )
                call.reset_mock()
                for option in (
                    "--cpus-per-task=8",
                    "--gpus-per-task=2",
                    "--machine-type=other",
                ):
                    args.insert(5, option)
                    self.assertEqual(wrapper.main(), 2)
                    args.pop(5)
                call.assert_not_called()

    def test_explicit_mismatch_and_cpu_only(self):
        for opt in (
            "--cpus-per-task=8",
            "--memory-per-task=64",
            "--memory-per-task=120GB",
        ):
            with self.assertRaisesRegex(ValueError, "14 CPU / 120 GiB"):
                wrapper._plan_training(["run", "--gpus-per-task=1", opt], self.policy)
        for gpu in ("3", "16", "0.5", "-1"):
            with self.assertRaises(ValueError):
                wrapper._plan_training(["run", "--gpus-per-task", gpu], self.policy)
        with self.assertRaises(ValueError):
            wrapper._plan_training(["run", "--gpus-per-task=1"], self.policy, "other")
        zero = ["run", "--cpus-per-task=8", "--memory-per-task=64"]
        self.assertEqual(wrapper._plan_training(zero, self.policy), (zero, None, []))

    def test_policy_controls_supported_counts_and_ratio(self):
        data = json.loads(wrapper.DEFAULT_RESOURCE_POLICY.read_text())
        data["training"].update(
            cpu_per_gpu=12, memory_gib_per_gpu=100, gpu_counts_per_node=[2, 4]
        )
        p = wrapper._training_limits(data)
        _, tier, filled = wrapper._plan_training(
            ["run", "--gpus-per-task=2", "--cpus-per-task=24"], p
        )
        self.assertEqual((tier["memory_gib"], filled), (200, ["--memory-per-task"]))
        for invalid in ([], [1, 1], [0], [1, True], [2, 1]):
            data["training"]["gpu_counts_per_node"] = invalid
            with self.assertRaises(ValueError):
                wrapper._training_limits(data)
