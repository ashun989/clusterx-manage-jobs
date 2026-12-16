"""Optional contract checks against the externally installed Clusterx runtime."""
import importlib.metadata
import json
import unittest
from unittest import mock


try:
    CURRENT_VERSION = importlib.metadata.version("clusterx")
except importlib.metadata.PackageNotFoundError:
    CURRENT_VERSION = None


@unittest.skipUnless(CURRENT_VERSION == "2026.10.19", "requires the tested external Clusterx 2026.10.19")
class ClusterxSdkTests(unittest.TestCase):
    def setUp(self):
        from clusterx.launcher.ssp.ssp import SSPCluster
        self.cluster = object.__new__(SSPCluster)
        self.cluster.cfg = {}

    def test_mount_precedence_and_defaults(self):
        from clusterx.launcher.ssp.ssp import resolve_access_mode
        from clusterx.launcher.ssp.constants import (
            VOLUME_ACCESS_MODE_READ_ONLY as RO,
            VOLUME_ACCESS_MODE_READ_WRITE as RW,
            VOLUME_ACCESS_MODE_UNSPECIFIED as UNSPECIFIED,
        )
        self.cluster.cfg['mount_access_mode'] = 'rw'
        self.assertEqual(self.cluster._resolve_default_access_mode('ro'), 'ro')
        self.assertEqual(self.cluster._resolve_default_access_mode(None), RW)
        self.assertEqual(resolve_access_mode({'type': 'PV_AFS', 'access_mode': 'rw'}, 'ro'), RW)
        self.assertEqual(resolve_access_mode({'type': 'PV_AFS'}, 'ro'), RO)
        self.assertEqual(resolve_access_mode({'type': 'PV_AFS'}), RW)
        self.assertEqual(resolve_access_mode({'type': 'PV_OCEANSTOR'}), RW)
        self.assertIsNone(resolve_access_mode({'type': 'PV_AOSS'}))
        self.assertEqual(resolve_access_mode({'type': 'PV_AFS', 'access_mode': 'unspecified'}, 'ro'), UNSPECIFIED)
        self.assertEqual(resolve_access_mode({'type': 'PV_AFS', 'access_mode': ''}, 'ro'), RO)
        self.assertEqual(resolve_access_mode({'type': 'PV_AFS', 'access_mode': None}, 'ro'), RO)
        for value in ('typo', False, 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                resolve_access_mode({'type': 'PV_AFS', 'access_mode': value})
            self.cluster.cfg['mount_access_mode'] = value
            with self.assertRaises(ValueError):
                self.cluster._resolve_default_access_mode(None)

    def test_mount_shorthand_json_and_invalid_positions(self):
        from clusterx.launcher.ssp.constants import VOLUME_ACCESS_MODE_READ_ONLY as RO
        mounts = self.cluster._parse_volume_mounts('PV_AFS:volume:/fixture::ro')
        self.assertNotIn('subdir', mounts[0])
        self.assertEqual(mounts[0]['access_mode'], RO)
        mounts = self.cluster._parse_volume_mounts(r'PV_AFS:volume:/fixture:part\:one\,two:ro')
        self.assertEqual(mounts[0]['subdir'], 'part:one,two')
        mount = {'type': 'PV_AFS', 'id': 'volume', 'mount_path': '/fixture', 'access_mode': 'ro'}
        parsed = self.cluster._parse_volume_mounts(json.dumps(mount))
        self.assertEqual(self.cluster._apply_volume_access_modes(parsed)[0]['access_mode'], RO)
        for value in ('PV_AFS:volume:/fixture:ro', 'PV_AFS:volume:/fixture::typo', 'PV_AFS:volume:/fixture:part::ro'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.cluster._parse_volume_mounts(value)

    def test_native_cli_preserves_json_mount_with_separator(self):
        from cyclopts import App
        from clusterx.launcher.ssp.constants import VOLUME_ACCESS_MODE_READ_ONLY as RO
        app = App()
        app.command(name='run', obj=self.cluster.run_cli)
        value = json.dumps({'type':'PV_AFS','id':'volume','mount_path':'/fixture','access_mode':'ro'}) + ','
        for option in ('--mount-access-mode', '--access-mode'):
            _, bound, _ = app.parse_args(
                ['run', option, 'rw', '--mount', value, 'bash', '/runner.sh'],
                exit_on_error=False, print_error=False,
            )
            params = bound.arguments['run_params']
            mounts = self.cluster._parse_volume_mounts(','.join(params.mount))
            resolved = self.cluster._apply_volume_access_modes(mounts, params.mount_access_mode)
            self.assertEqual(resolved[0]['access_mode'], RO)

    def test_gpu_tiers_reach_native_parser_per_node(self):
        from pathlib import Path
        import sys
        from cyclopts import App
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client/src"))
        self.addCleanup(sys.path.pop, 0)
        from clusterx_monitor_cli import clusterx_exec as wrapper
        policy = wrapper._load_training_policy(wrapper.DEFAULT_RESOURCE_POLICY)
        app = App()
        app.command(name="run", obj=self.cluster.run_cli)
        for gpu in (1, 2, 4, 8):
            args, tail = wrapper._run_options([
                "run", "--no-env", "-N", "3", f"--gpus-per-task={gpu}", "bash", "/runner.sh",
            ])
            planned, _, _ = wrapper._plan_training(args, policy)
            _, bound, _ = app.parse_args(planned + tail, exit_on_error=False, print_error=False)
            params = bound.arguments["run_params"]
            self.assertEqual((params.num_nodes, params.gpus_per_task, params.cpus_per_task,
                              params.memory_per_task), (3, gpu, 14 * gpu, 120 * gpu))

    def test_monitor_node_and_training_pagination_use_actual_sdk(self):
        from clusterx.launcher.ssp.api import SSPAPIClient
        from clusterx_monitor.clusterx import _list_training_jobs_page
        from clusterx_monitor.capacity import cluster_inventory
        from clusterx_monitor.elastic import pages
        client = SSPAPIClient('https://example.invalid', 's', 'g', 'r', 'w', 'placeholder', 'placeholder')
        self.cluster.client = client
        def node(uid):
            return dict(uid=uid,machine_type="gpu",state="RUNNING",scheduling_state={"scheduling_disabled":False},
                kubernetes_node_status={"state":"READY"},summary_data=[dict(resource_type="DEVICE",unit="card",total=8,allocated=0,unallocated=8,fault=0)])
        with mock.patch.object(client, '_make_management_request', side_effect=[
            {'properties':{'node_status':{'total':2}}},
            {'nodes': [node("one")], 'total_size': 2, 'next_page_token': 'cursor'},
            {'nodes': [node("two")], 'total_size': 2},
        ]) as request:
            props=dict(cluster={"id":"cluster"},machine_type_allocation=[{"machine_type":"gpu"}])
            pool=cluster_inventory(client, "cluster/queues/q", props, pages)
            self.assertEqual(pool["total_gpu"],16)
            self.assertEqual(request.call_args.kwargs['params']['page_token'], 'cursor')
        with mock.patch.object(client, '_make_request', return_value={'training_jobs': [], 'total_size': 0}) as request:
            _list_training_jobs_page(self.cluster, 'queue', 'RUNNING', None)
            self.assertEqual(request.call_args.args[0], 'GET')
            _list_training_jobs_page(self.cluster, 'queue', 'RUNNING', 'cursor')
            self.assertEqual(request.call_args.kwargs['params']['page_token'], 'cursor')

    def test_monitor_realtime_log_and_prometheus_imports(self):
        from clusterx.launcher.ssp.prometheus_stats import build_cache_path, get_query_token
        self.assertTrue(callable(build_cache_path) and callable(get_query_token))
        self.cluster.client = mock.Mock()
        self.cluster.client.get_realtime_worker_log.return_value = 'log'
        self.assertEqual(self.cluster.get_log('job', worker='worker', lines=20), 'log')
        self.cluster.client.get_realtime_worker_log.assert_called_once_with('job', 'worker', lines=20)
