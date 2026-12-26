"""在独立进程中读取隔离回放持久化的恢复预算与任务结果。"""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from backend.core.use_cases.workflow_bound_steps import resolve_delivery_recovery_budget


def main() -> None:
    """读取夹具仓库的工作流预算及按写入顺序排列的运行记录。"""
    database = Path.home() / ".kedacode" / "console.db"
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as connection:
        outcomes = [
            row[0]
            for row in connection.execute(
                "SELECT outcome FROM run_records WHERE repo_id = ? AND issue_number = ? ORDER BY id",
                ("demo", 1),
            )
        ]
    # 刻意让回退值与夹具上限不同，避免缺少持久记录时仍然通过。
    budget = resolve_delivery_recovery_budget(
        repository_id="demo", issue_number=1, default_max_attempts=0
    )
    print(
        json.dumps(
            {
                "used": budget.used_attempts,
                "limit": budget.max_attempts,
                "remaining": budget.max_attempts - budget.used_attempts,
                "outcomes": outcomes,
            }
        )
    )


if __name__ == "__main__":
    main()
