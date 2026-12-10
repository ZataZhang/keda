"""数字员工服务的装配入口：绑定 SQLite 存储、Webhook 投递器与 Actor。"""

from __future__ import annotations

from backend.core.shared.interfaces.digital_employee import IDigitalEmployeeStore
from backend.core.use_cases.agent_runner_factory import get_agent_runner_settings
from backend.core.use_cases.digital_employee_actor import EmployeeActor
from backend.core.use_cases.digital_employees import DigitalEmployeeService
from backend.infrastructure.persistence.console_store_employees import (
    SqliteDigitalEmployeeStore,
)
from backend.infrastructure.webhook_dispatcher import WebhookDispatcher


def create_digital_employee_store() -> SqliteDigitalEmployeeStore:
    """创建与 Console 历史共用文件的员工存储。

    Returns:
        绑定本机历史库路径的 SQLite 员工存储。
    """
    return SqliteDigitalEmployeeStore(get_agent_runner_settings().console.history_db_path)


def create_digital_employee_service(
    store: IDigitalEmployeeStore | None = None,
    *,
    background: bool = True,
) -> DigitalEmployeeService:
    """装配带 Actor 的数字员工服务。

    Args:
        store: 可选的存储替身；省略时使用本机历史库。
        background: 短生命周期进程（如 CLI）传 ``False``，改为同步处理消息。

    Returns:
        已接通 Actor 唤醒与出站 Webhook 的服务。
    """
    employee_store = store if store is not None else create_digital_employee_store()
    service = DigitalEmployeeService(employee_store, WebhookDispatcher(employee_store))
    service.bind_actor(EmployeeActor(employee_store, service, background=background))
    return service


__all__ = ["create_digital_employee_service", "create_digital_employee_store"]
