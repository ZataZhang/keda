"""Loop memory worker 常驻进程的有限轮询调度。"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping

from backend.core.shared.interfaces.loop_memory import ILoopMemoryStore
from backend.core.shared.models.agent_runner import AppConfig
from backend.core.use_cases.loop_memory_worker import (
    SafeMemoryGenerator,
    process_one_loop_memory_job,
)

_logger = logging.getLogger(__name__)


def run_loop_memory_worker_forever(
    *,
    store: ILoopMemoryStore,
    load_configs: Callable[[], Mapping[str, AppConfig]],
    generate: SafeMemoryGenerator,
    poll_interval_seconds: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """单进程串行消费本机 loop memory 队列，异常在进程内退避后继续。

    Args:
        store: 本机共享 SQLite 存储。
        load_configs: 每轮重新读取已启用仓库及其配置，确保已移除/禁用仓库不再被执行。
        generate: 强只读安全生成入口，未找到安全执行器时返回 ``None``。
        poll_interval_seconds: 空闲时的队列轮询间隔。
        sleep: 可注入等待函数；生产环境使用普通进程内休眠。
    """
    while True:
        try:
            configs_by_repo = load_configs()
            result = process_one_loop_memory_job(
                store=store,
                configs_by_repo=configs_by_repo,
                generate=generate,
            )
        except Exception:  # noqa: BLE001 - 独立 worker 捕获单轮错误并保留进程。
            _logger.exception("Loop memory worker cycle failed; the queue will be retried.")
            sleep(min(60.0, poll_interval_seconds * 2))
            continue
        if result in {"idle", "deferred", "failed"}:
            sleep(poll_interval_seconds)
        else:
            # 避免队列持续有任务时空转，同时保持全局并发上限为一。
            sleep(0.1)


__all__ = ["run_loop_memory_worker_forever"]
