"""有向依赖图中可复用的环成员判定。"""

from __future__ import annotations


def detect_dependency_cycles(
    node_ids: set[str],
    upstreams: dict[str, list[str]],
    downstreams: dict[str, list[str]],
) -> set[str]:
    """区分有向图的环成员与仅被环阻塞的下游。

    Args:
        node_ids: 需要检查的节点。
        upstreams: 节点及其直接上游。
        downstreams: 节点及其直接下游。

    Returns:
        实际参与至少一个有向环的节点集合。
    """
    visited: set[str] = set()
    finished: list[str] = []
    for root_node_id in node_ids:
        if root_node_id in visited:
            continue
        visited.add(root_node_id)
        stack = [(root_node_id, iter(upstreams[root_node_id]))]
        while stack:
            node_id, neighbors = stack[-1]
            for upstream_id in neighbors:
                if upstream_id in node_ids and upstream_id not in visited:
                    visited.add(upstream_id)
                    stack.append((upstream_id, iter(upstreams[upstream_id])))
                    break
            else:
                finished.append(node_id)
                stack.pop()

    # 按完成时间逆序遍历反图，每次搜索恰好得到一个强连通分量。
    cycle_node_ids: set[str] = set()
    while finished:
        root_node_id = finished.pop()
        if root_node_id not in visited:
            continue
        visited.remove(root_node_id)
        component = [root_node_id]
        for node_id in component:
            for downstream_id in downstreams[node_id]:
                if downstream_id in visited:
                    visited.remove(downstream_id)
                    component.append(downstream_id)
        if len(component) > 1 or root_node_id in upstreams[root_node_id]:
            cycle_node_ids.update(component)
    return cycle_node_ids
