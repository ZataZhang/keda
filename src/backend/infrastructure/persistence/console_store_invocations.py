"""通用 Agent 调用观测账本（``agent_invocation_events`` 表）的持久化切片。

从 :mod:`backend.infrastructure.persistence.console_store` 拆出，职责单一：
建表/索引 DDL、行映射与 ``IInvocationEventStore`` 鸭子类型实现。身份是
``repo_id + issue_number + run_id``，刻意不含 ``prd_path`` 之类 PRD 必填字段，
因此无 PRD 的 Issue 同样能落调用事实。

与 PRD 生命周期账本同为旁路观测：追加式不可变，重复 ``event_key`` 幂等命中；
读取故障降级为空列表，读取侧据此显式披露"历史不完整"，不回填推测的执行器或
模型。
"""

from __future__ import annotations

import json
import logging
import socket
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TypeAlias

from backend.infrastructure.persistence.console_store_history import RunRecord, _run_record_from_row

_logger = logging.getLogger(__name__)

RunInvocationLookup: TypeAlias = tuple[str, int, str, str, str | None]


@dataclass(frozen=True)
class InvocationEventRecord:
    """一条追加式 Agent 调用观测事件（与 core 同构）。"""

    run_id: str
    event_key: str
    event_type: str
    invocation_id: str
    repo_id: str
    issue_number: int | None
    phase: str
    role: str
    agent: str
    occurred_at: str
    detail_json: str


# schema v8 -> v9（附加式）：通用 Agent 调用观测账本。旧库升级后本表为空：
# 读取侧据此显式披露"历史不完整"，不回填推测的执行器或模型。
CREATE_INVOCATION_EVENTS = """
CREATE TABLE IF NOT EXISTS agent_invocation_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    event_key TEXT NOT NULL,
    event_type TEXT NOT NULL,
    invocation_id TEXT NOT NULL,
    repo_id TEXT NOT NULL,
    issue_number INTEGER,
    phase TEXT NOT NULL,
    role TEXT NOT NULL,
    agent TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    UNIQUE (run_id, event_key)
)
"""

CREATE_INVOCATION_EVENT_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_agent_invocation_events_run "
    "ON agent_invocation_events (run_id, occurred_at, id)",
    "CREATE INDEX IF NOT EXISTS idx_agent_invocation_events_issue "
    "ON agent_invocation_events (repo_id, issue_number, occurred_at, id)",
)

_INVOCATION_EVENT_COLUMNS = (
    "run_id, event_key, event_type, invocation_id, repo_id, issue_number, "
    "phase, role, agent, occurred_at, detail_json"
)


# 先按会话标识或旧窗口选会话，再读取其完整事件。旧窗口多查最后一秒，由 core
# 确认精确的边界及唯一归属；日期粗范围使用索引并容纳带偏移的时间表示。
# 整次执行已显式绑定到其他记录的会话不参与兼容匹配。
_SCOPED_EVENTS_SQL = """
, sessions AS (
    SELECT repo_id, issue_number, run_id FROM requested WHERE run_id IS NOT NULL
    UNION
    SELECT e.repo_id, e.issue_number, e.run_id
    FROM requested AS w JOIN agent_invocation_events AS e USING (repo_id, issue_number)
    WHERE w.run_id IS NULL AND e.event_type = 'invocation_started'
      AND e.occurred_at >= date(w.started_at, '-1 day')
      AND e.occurred_at < date(w.finished_at, '+2 days')
      AND julianday(e.occurred_at) >= julianday(w.started_at)
      AND julianday(e.occurred_at) < julianday(w.finished_at, '+1 second')
      AND NOT EXISTS (
          SELECT 1 FROM run_records AS r INDEXED BY idx_run_records_invocation_run
          WHERE r.invocation_run_id = e.run_id
            AND r.repo_id = e.repo_id AND r.issue_number = e.issue_number
      )
)
SELECT e.* FROM sessions
JOIN agent_invocation_events AS e INDEXED BY idx_agent_invocation_events_run
USING (run_id, repo_id, issue_number)
ORDER BY julianday(e.occurred_at), e.id
"""

_LEGACY_PEERS_SQL = """
SELECT DISTINCT r.* FROM requested AS w JOIN run_records AS r USING (repo_id, issue_number)
WHERE w.run_id IS NULL AND r.invocation_run_id IS NULL
  AND julianday(r.started_at) < julianday(w.finished_at, '+1 second')
  AND julianday(r.finished_at, '+1 second') > julianday(w.started_at)
"""


_WORKFLOW_FAMILY_SQL = """
WITH roots AS (
    SELECT * FROM workflow_runs WHERE run_id IN (SELECT value FROM json_each(?))
), direct AS (
SELECT p.repository_id, p.issue_number, p.run_id AS root, c.run_id,
       c.created_at, c.workflow_id, c.state, c.current_commit,
       json_extract(c.trigger_inputs_json, '$.branch') AS branch,
       p.created_at AS root_start, p.updated_at AS root_end,
       p.workflow_id AS root_kind, p.state AS root_state
FROM workflow_runs c JOIN roots p
  ON p.run_id = json_extract(c.trigger_inputs_json, '$.parent_run_id')
 AND p.repository_id = c.repository_id
 AND p.issue_number = json_extract(c.trigger_inputs_json, '$.issue_number')
WHERE c.issue_number IS NULL AND c.workflow_id IN ('commit-stages','diagnosis','publication','pr-supervision')
  AND json_extract(c.invocation_overrides_json, '$.workflow_selection_source') = 'builtin_default'
), supervision AS (
    SELECT d.repository_id, d.issue_number, d.root, s.run_id, s.created_at,
           json_extract(s.trigger_inputs_json, '$.external_id') AS pr,
           json_extract(s.trigger_inputs_json, '$.delivery_run_id') AS origin,
           d.current_commit AS published,
           coalesce(json_extract(s.trigger_inputs_json, '$.published_head'),
               (SELECT json_extract(e.outputs_json, '$.head_sha')
                FROM workflow_node_executions e WHERE e.run_id=s.run_id
                  AND e.node_id='supervisor' AND e.activation_index=1),
               s.current_commit) AS initial_head
    FROM direct d JOIN workflow_runs s
      ON s.repository_id=d.repository_id AND s.issue_number=d.issue_number
     AND s.workflow_id='pr-supervision'
     AND json_extract(s.invocation_overrides_json, '$.workflow_selection_source')
         = 'publication_recovery'
     AND json_extract(s.trigger_inputs_json, '$.pr_branch')=d.branch
     AND json_extract(s.trigger_inputs_json, '$.issue_number')=d.issue_number
     AND json_type(s.trigger_inputs_json, '$.external_id')='integer'
    WHERE d.workflow_id='publication' AND d.state='succeeded'
      AND d.root_kind='delivery' AND d.root_state='succeeded'
      AND NOT EXISTS (SELECT 1 FROM direct sub WHERE sub.root=d.root AND sub.workflow_id='pr-supervision')
      AND d.branch<>'' AND s.created_at>=d.root_end
      AND coalesce(json_extract(s.trigger_inputs_json, '$.delivery_run_id'), d.root)=d.root
      AND NOT EXISTS (
          SELECT 1 FROM workflow_runs newer
          WHERE newer.repository_id=d.repository_id AND newer.issue_number=d.issue_number
            AND newer.workflow_id='delivery' AND newer.run_id<>d.root
            AND newer.created_at BETWEEN d.root_start AND s.created_at
      )
), handoff AS (
    SELECT root, min(pr) AS pr, min(created_at) AS first_seen FROM supervision
    WHERE pr>0 AND (origin=root OR (published<>'' AND initial_head=published))
    GROUP BY root HAVING count(DISTINCT pr)=1
), children AS (
SELECT repository_id, issue_number, root, run_id, created_at FROM direct
UNION
SELECT s.repository_id, s.issue_number, s.root, s.run_id, s.created_at
FROM supervision s JOIN handoff h USING (root, pr)
WHERE s.created_at>=h.first_seen
)
"""


class WorkflowChildrenMixin:
    """按交付引擎写入的根运行关系批量读取子运行。"""

    def workflow_children(self, roots: Sequence[str]) -> dict[tuple[str, int, str], list[str]]:
        """仅关联同仓库、同工单的内置子图，旧数据库没有工作流表时保持原查询。

        Args:
            roots: 不含账本前缀的根运行编号。

        Returns:
            仓库、工单和根运行对应的子运行编号。
        """
        children: dict[tuple[str, int, str], list[str]] = {}
        if not roots:
            return children
        with self._connection() as connection:
            if not connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='workflow_runs'"
            ).fetchone():
                return children
            # 新运行按父子关系关联，旧版监督在主运行结束后独立接管。先核对发布分支与初始提交，再按同一 PR 接续。
            for row in connection.execute(
                _WORKFLOW_FAMILY_SQL
                + """
                SELECT * FROM children
                ORDER BY created_at, run_id
            """,
                (json.dumps(list(roots)),),
            ):
                children.setdefault((row[0], row[1], row[2]), []).append(row[3])
        return children


class InvocationEventStoreMixin(WorkflowChildrenMixin):
    """为 :class:`SqliteConsoleStore` 补齐调用观测账本的读写方法。

    依赖宿主的 ``_connect()`` 与 ``_db_path`` 属性（鸭子类型，不引入继承耦合
    之外的状态）。
    """

    def local_recovery_claims(self) -> dict[tuple[str, int], tuple[str, str, str, int, str]]:
        """只列出本机持有且仍在运行的恢复或交付主图，同工单有多个候选时不猜测归属。

        Returns:
            以仓库和工单为键的主图编号、开始时间、工单网址、持锁进程号及图名。
        """
        with self._connection() as connection:
            return {
                (row[0], row[1]): (row[2], row[3], row[4], row[5], row[6])
                for row in connection.execute(
                    """
                    SELECT r.repository_id, r.issue_number, r.run_id, r.created_at,
                           json_extract(r.trigger_inputs_json, '$.url'), c.owner_pid, r.workflow_id
                    FROM workflow_run_claims c JOIN workflow_runs r USING (run_id)
                    WHERE c.owner_host = ? AND r.state = 'running'
                      AND r.issue_number IS NOT NULL
                      AND json_extract(r.trigger_inputs_json, '$.parent_run_id') IS NULL
                      AND (
                        (r.workflow_id IN ('blocked', 'recovery') AND
                         json_extract(r.invocation_overrides_json, '$.workflow_selection_source') = 'builtin_default')
                        OR (r.workflow_id = 'delivery' AND EXISTS (
                            SELECT 1 FROM workflow_node_executions e
                            WHERE e.run_id = r.run_id AND e.state = 'running'
                        ))
                      )
                    GROUP BY r.repository_id, r.issue_number HAVING count(*) = 1
                    """,
                    (socket.gethostname(),),
                )
            }

    def workflow_check_states(
        self, roots: Sequence[str]
    ) -> dict[tuple[str, int, str], tuple[str, str, str]]:
        """批量读取主运行及旧版发布交接后的最终状态。

        Args:
            roots: 看板中仍显示活动的工作流编号。

        Returns:
            按仓库、工单和根运行编号索引的状态、更新时间与工作流名称。
        """
        # 仅成功结束的旧主流程委托独立监督。新版子图可由父流程重试，以父流程为准。
        with self._connection() as connection:
            return {
                (row[0], row[1], row[2]): (row[3], row[4], row[5])
                for row in connection.execute(
                    _WORKFLOW_FAMILY_SQL
                    + """
                    SELECT r.repository_id, r.issue_number, r.run_id,
                           w.state, w.updated_at, w.workflow_id
                    FROM roots r JOIN workflow_runs w ON w.run_id = coalesce((
                        SELECT c.run_id FROM children c JOIN workflow_runs s ON s.run_id=c.run_id
                        WHERE c.root=r.run_id AND s.workflow_id='pr-supervision'
                          AND s.issue_number IS NOT NULL
                        ORDER BY c.created_at DESC, c.run_id DESC LIMIT 1
                    ), r.run_id)
                    WHERE r.issue_number IS NOT NULL AND w.state IN ('failed','needs_reconciliation')
                    """,
                    (json.dumps(list(roots)),),
                )
            }

    def pending_recovery_handoffs(self) -> set[tuple[str, int]]:
        """读取守护进程会暂停的恢复记录，兼容尚未初始化恢复表的旧库。"""
        with self._connection() as connection:
            if not connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='runner_recovery_runs'"
            ).fetchone():
                return set()
            return {
                (row[0], row[1])
                for row in connection.execute(
                    """
                    SELECT repository_id, issue_number FROM runner_recovery_runs
                    WHERE recovery_state = 'needs_human'
                      AND run_key = 'repo:' || repository_id || ':issue:' || issue_number
                    """
                )
            }

    def latest_issue_reconciliations(
        self, issues: Sequence[tuple[str, int]]
    ) -> dict[tuple[str, int], tuple[str, str, str]]:
        """按仓库与工单批量读取最近一轮仍处于待核对状态的根工作流。

        仅当该工单最新一轮根工作流（不含子图）本身为 ``needs_reconciliation`` 时返回，
        避免旧待核对覆盖后续新启动的运行。

        Args:
            issues: 需要检查的 ``(repo_id, issue_number)`` 列表。

        Returns:
            以 ``(repo_id, issue_number)`` 为键的 ``(run_id, created_at, updated_at)``。
        """
        unique_issues = list(dict.fromkeys(issues))
        if not unique_issues:
            return {}
        with self._connection() as connection:
            return {
                (row[0], row[1]): (row[2], row[3], row[4])
                for row in connection.execute(
                    """
                    WITH targets AS (
                        SELECT json_extract(value, '$[0]') AS repository_id,
                               CAST(json_extract(value, '$[1]') AS INTEGER) AS issue_number
                        FROM json_each(?)
                    ),
                    ranked AS (
                        SELECT r.repository_id, r.issue_number, r.run_id, r.state,
                               r.created_at, r.updated_at,
                               ROW_NUMBER() OVER (
                                   PARTITION BY r.repository_id, r.issue_number
                                   ORDER BY r.created_at DESC, r.rowid DESC
                               ) AS rn
                        FROM workflow_runs r
                        JOIN targets t
                          ON t.repository_id = r.repository_id
                         AND t.issue_number = r.issue_number
                        WHERE json_extract(r.trigger_inputs_json, '$.parent_run_id') IS NULL
                    )
                    SELECT repository_id, issue_number, run_id, created_at, updated_at
                    FROM ranked
                    WHERE rn = 1 AND state = 'needs_reconciliation'
                    """,
                    (json.dumps([[repo, num] for repo, num in unique_issues]),),
                )
            }

    def issue_workflow_history(self, repo_id: str, issue_number: int) -> list[dict[str, str]]:
        """读取本机该工单的工作流时间范围及状态，不返回配置或触发参数。"""
        with self._connection() as connection:
            if not connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='workflow_runs'"
            ).fetchone():
                return []
            rows = connection.execute(
                """
                SELECT r.run_id, workflow_id, created_at, updated_at, state,
                       coalesce((
                         SELECT json_extract(n.value, '$.name')
                         FROM workflow_node_executions e
                         JOIN json_each(r.frozen_definition_json, '$.nodes') n
                           ON json_extract(n.value, '$.id') = e.node_id
                         WHERE e.run_id=r.run_id AND e.state='failed' AND r.state='failed'
                         ORDER BY e.updated_at DESC LIMIT 1
                       ), '') AS failed_node,
                       CASE WHEN EXISTS (
                         SELECT 1 FROM workflow_node_executions e
                         WHERE e.run_id=r.run_id AND e.node_id='reuse'
                           AND e.state='succeeded' AND e.result='reuse'
                       ) THEN 'reuse' ELSE '' END AS reuse_result
                FROM workflow_runs r WHERE repository_id=? AND issue_number=?
                AND json_extract(trigger_inputs_json, '$.parent_run_id') IS NULL
                ORDER BY created_at DESC, run_id
                """,
                (repo_id, issue_number),
            )
            return [dict(row) for row in rows]

    def workflow_steps(self, repo_id: str, issue_number: int, root: str) -> list[dict[str, object]]:
        """只读取节点名称和时间状态，不把触发参数、提示词或运行配置带入时间线。

        Args:
            repo_id: 仓库编号。
            issue_number: 当前工单号。
            root: 本轮主运行编号。

        Returns:
            主运行及所属子图的节点尝试，未启动的待办不算执行记录。
        """
        children = self.workflow_children([root]).get((repo_id, issue_number, root), [])
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT r.run_id, r.workflow_id, r.created_at AS run_started_at,
                       e.node_id, e.activation_index, e.execution_id,
                       json_extract(n.value,'$.name') AS name,
                       CASE WHEN a.state='unknown' THEN NULL ELSE e.result END AS result,
                       a.attempt_id, a.attempt_index, a.started_at,
                       CASE WHEN e.state='waiting' AND json_extract(n.value,'$.capability') IN ('delivery.supervise','runner.monitor_ci','runner.repair_pr')
                            THEN NULL ELSE a.finished_at END AS finished_at,
                       CASE WHEN json_extract(n.value,'$.capability') IN ('delivery.supervise','runner.monitor_ci','runner.repair_pr')
                            THEN e.state
                            WHEN a.state='unknown' AND EXISTS (
                                SELECT 1 FROM workflow_node_attempts later
                                WHERE later.execution_id=e.execution_id AND later.attempt_index>a.attempt_index
                            ) THEN 'interrupted'
                            WHEN e.state='needs_reconciliation' AND (a.state='unknown' OR a.state IS NULL)
                            THEN e.state ELSE coalesce(a.state,e.state) END AS state,
                       e.updated_at, json_extract(e.checkpoint_json,'$.reconciliation_reason') AS reason
                FROM workflow_runs r JOIN workflow_node_executions e USING (run_id)
                JOIN json_each(r.frozen_definition_json, '$.nodes') n
                  ON json_extract(n.value,'$.id') = e.node_id
                LEFT JOIN workflow_node_attempts a USING (execution_id)
                WHERE r.repository_id=? AND ((r.run_id=? AND r.issue_number=?)
                    OR r.run_id IN (SELECT value FROM json_each(?)))
                  AND (a.started_at IS NOT NULL OR e.state='needs_reconciliation')
                  -- 每轮轮询成功只表示检查请求完成。时间线展示最新观察，回放仍保留全部尝试。
                  AND (json_extract(n.value,'$.capability') NOT IN ('delivery.supervise','runner.monitor_ci','runner.repair_pr')
                       OR a.attempt_index IS NULL OR a.attempt_index = (
                           SELECT max(last.attempt_index) FROM workflow_node_attempts last
                           WHERE last.execution_id=e.execution_id
                       ))
                ORDER BY coalesce(a.started_at,e.updated_at), e.rowid, a.attempt_index
            """,
                (repo_id, root, issue_number, json.dumps(children)),
            )
            return [dict(row) for row in rows]

    def append_invocation_event(self, event_record: InvocationEventRecord) -> bool:
        """追加一条调用观测事件，按 ``(run_id, event_key)`` 幂等；失败时抛出异常。"""
        with self._connection() as connection:
            cursor = connection.execute(
                "INSERT OR IGNORE INTO agent_invocation_events "
                f"({_INVOCATION_EVENT_COLUMNS}) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    event_record.run_id,
                    event_record.event_key,
                    event_record.event_type,
                    event_record.invocation_id,
                    event_record.repo_id,
                    event_record.issue_number,
                    event_record.phase,
                    event_record.role,
                    event_record.agent,
                    event_record.occurred_at,
                    event_record.detail_json,
                ),
            )
            connection.commit()
            return cursor.rowcount > 0

    def list_invocation_events(self, *, run_id: str) -> list[InvocationEventRecord]:
        """按发生顺序列出某个 run 的全部调用事件；表缺失时降级为空列表。"""
        query = (
            f"SELECT {_INVOCATION_EVENT_COLUMNS} FROM agent_invocation_events "
            "WHERE run_id = ? ORDER BY occurred_at ASC, id ASC"
        )
        return self._read_invocation_events(query, (run_id,))

    def list_issue_invocation_events(
        self, *, repo_id: str, issue_number: int, limit: int = 500
    ) -> list[InvocationEventRecord]:
        """按发生顺序列出某个 Issue 最近 ``limit`` 条调用事件（跨 run）。

        旧库没有这张表时降级为空列表而不是抛出：读取侧据此显式披露历史不完整，
        不回填推测字段。
        """
        query = (
            f"SELECT {_INVOCATION_EVENT_COLUMNS} FROM ("
            f"SELECT id, {_INVOCATION_EVENT_COLUMNS} FROM agent_invocation_events "
            "WHERE repo_id = ? AND issue_number = ? ORDER BY id DESC LIMIT ?"
            ") ORDER BY occurred_at ASC, id ASC"
        )
        return self._read_invocation_events(query, (repo_id, issue_number, max(1, limit)))

    def find_runs_for_invocation_lookup(
        self, lookup: RunInvocationLookup, *, open_window: bool = False
    ) -> list[RunRecord]:
        """查找详情端点指定的运行记录，接受等价的 ISO 时区表示。"""
        query = (
            "SELECT * FROM run_records WHERE repo_id = ? AND issue_number = ? "
            "AND julianday(started_at) = julianday(?) "
        )
        if not open_window:
            query += " AND julianday(finished_at) = julianday(?)"
        params = lookup[:3] if open_window else lookup[:4]
        with self._connection() as connection:
            return [_run_record_from_row(row) for row in connection.execute(query, params)]

    def read_run_invocation_events(
        self, lookups: Sequence[RunInvocationLookup]
    ) -> tuple[list[InvocationEventRecord], list[RunRecord]]:
        """批量读取指定会话和旧运行候选会话，保留完整配对事件。"""
        distinct_lookups = list(dict.fromkeys(lookups))
        invocation_events: dict[tuple[str, int | None, str, str], InvocationEventRecord] = {}
        legacy_runs: dict[int | None, RunRecord] = {}
        batch_size = 150  # 每个窗口五个参数，低于 SQLite 的旧版默认绑定上限。
        with self._connection() as connection:
            connection.execute("BEGIN")
            for batch_start in range(0, len(distinct_lookups), batch_size):
                batch = distinct_lookups[batch_start : batch_start + batch_size]
                values_sql = ", ".join("(?, ?, ?, ?, ?)" for _ in batch)
                requested = (
                    "WITH requested(repo_id, issue_number, started_at, finished_at, run_id) AS "
                    f"(VALUES {values_sql}) "
                )
                bound_values = tuple(value for lookup in batch for value in lookup)
                for event_row in connection.execute(requested + _SCOPED_EVENTS_SQL, bound_values):
                    event = _row_to_invocation_event(event_row)
                    event_identity = (
                        event.repo_id,
                        event.issue_number,
                        event.run_id,
                        event.event_key,
                    )
                    invocation_events[event_identity] = event
                if any(lookup[-1] is None for lookup in batch):
                    for run_row in connection.execute(requested + _LEGACY_PEERS_SQL, bound_values):
                        peer = _run_record_from_row(run_row)
                        legacy_runs[peer.record_id] = peer
        return list(invocation_events.values()), list(legacy_runs.values())

    def list_invocation_events_in_window(
        self, *, repo_id: str | None, since: str, before: str
    ) -> list[InvocationEventRecord]:
        """读取区间内调用，排除仅属于区间前开始的跨界运行的事件。"""
        query = (
            f"SELECT {_INVOCATION_EVENT_COLUMNS} FROM agent_invocation_events "
            "WHERE event_type = 'invocation_finished' AND occurred_at >= ? AND occurred_at < ? "
            "AND (NOT EXISTS (SELECT 1 FROM run_records r "
            "WHERE r.repo_id = agent_invocation_events.repo_id "
            "AND r.issue_number = agent_invocation_events.issue_number "
            "AND r.started_at < ? AND r.finished_at >= agent_invocation_events.occurred_at) "
            "OR EXISTS (SELECT 1 FROM run_records r "
            "WHERE r.repo_id = agent_invocation_events.repo_id "
            "AND r.issue_number = agent_invocation_events.issue_number "
            "AND r.started_at >= ? AND r.started_at <= agent_invocation_events.occurred_at "
            "AND r.finished_at >= agent_invocation_events.occurred_at))"
        )
        params: tuple[object, ...] = (since, before, since, since)
        if repo_id is not None:
            query += " AND repo_id = ?"
            params += (repo_id,)
        return self._read_invocation_events(query, params)

    def _read_invocation_events(
        self, query: str, params: tuple[object, ...]
    ) -> list[InvocationEventRecord]:
        """执行一次调用事件查询；表缺失等读取故障降级为空列表（旁路观测语义）。"""
        try:
            with self._connection() as connection:
                event_rows = connection.execute(query, params).fetchall()
        except sqlite3.Error as exc:
            _logger.warning(
                "Failed to read agent invocation events from %s: %s", self._db_path, exc
            )
            return []
        return [_row_to_invocation_event(event_row) for event_row in event_rows]


def _row_to_invocation_event(event_row: sqlite3.Row) -> InvocationEventRecord:
    """把一条 ``agent_invocation_events`` 行还原为同构 dataclass。"""
    return InvocationEventRecord(
        run_id=event_row["run_id"],
        event_key=event_row["event_key"],
        event_type=event_row["event_type"],
        invocation_id=event_row["invocation_id"],
        repo_id=event_row["repo_id"],
        issue_number=(
            int(event_row["issue_number"]) if event_row["issue_number"] is not None else None
        ),
        phase=event_row["phase"],
        role=event_row["role"],
        agent=event_row["agent"],
        occurred_at=event_row["occurred_at"],
        detail_json=event_row["detail_json"],
    )
