from __future__ import annotations
from typing import Any
from clusterx_monitor.gateway import ClusterxGateway as Gateway

class ClusterxGateway(Gateway):
    def list_queue_nodes(self, cluster_name: str, queue: str) -> list[dict[str, Any]]:
        import reserved_fixtures.collector as collector
        return self._call("list_queue_nodes", lambda: collector._list_queue_nodes(self.cluster, cluster_name, queue))

    def list_node_pods(self, cluster_name: str, queue: str, node_id: str) -> list[dict[str, Any]]:
        import reserved_fixtures.collector as collector
        return self._call("list_node_pods", lambda: collector._list_node_pods(self.cluster, cluster_name, queue, node_id))

    def running_training_lifecycle(self, queue: str) -> tuple[dict[str, dict[str, Any]], bool]:
        import reserved_fixtures.collector as collector
        return self._call("running_training_lifecycle", lambda: collector._running_training_lifecycle(self.cluster, queue))

    def running_aid_lifecycle(self) -> tuple[dict[str, dict[str, Any]], bool]:
        import reserved_fixtures.collector as collector
        return self._call("running_aid_lifecycle", lambda: collector._running_aid_lifecycle(self.cluster))

    def running_air_lifecycle(self) -> tuple[dict[str, dict[str, Any]], bool]:
        import reserved_fixtures.collector as collector
        return self._call("running_air_lifecycle", lambda: collector._running_air_lifecycle(self.cluster))

    def pending_workloads(self, queue: str) -> tuple[list[dict[str, Any]], bool]:
        import reserved_fixtures.collector as collector
        return self._call("pending_workloads", lambda: collector._pending_workloads(self.cluster, queue))
