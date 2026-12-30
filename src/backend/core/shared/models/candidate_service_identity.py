"""受管回环服务的可持久化进程身份。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CandidateServiceHandle:
    """受管回环服务进程的身份凭证与监听地址。

    Attributes:
        pid: 服务主进程 PID。
        process_group: 独立进程组 ID。
        process_started_at: 进程创建时刻（防 PID 复用误杀）。
        argv: 就绪后经核实的实际参数列表。
        url: 已核实的回环服务根 URL。
        port: 动态分配的回环端口。
        log_path: 服务日志文件绝对路径。
    """

    pid: int
    process_group: int
    process_started_at: float
    argv: tuple[str, ...]
    url: str
    port: int
    log_path: str

    def to_dict(self) -> dict[str, Any]:
        """序列化为 JSON 字典。

        Returns:
            dict[str, Any]: 进程身份凭证字段。
        """
        return {
            "pid": self.pid,
            "process_group": self.process_group,
            "process_started_at": self.process_started_at,
            "argv": list(self.argv),
            "url": self.url,
            "port": self.port,
            "log_path": self.log_path,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> CandidateServiceHandle:
        """从 JSON 字典恢复进程身份凭证。

        Args:
            payload: 落盘的进程凭证字典。

        Returns:
            CandidateServiceHandle: 恢复后的进程凭证。
        """
        return cls(
            pid=int(payload["pid"]),
            process_group=int(payload["process_group"]),
            process_started_at=float(payload["process_started_at"]),
            argv=tuple(str(part) for part in payload.get("argv", ())),
            url=str(payload["url"]),
            port=int(payload["port"]),
            log_path=str(payload["log_path"]),
        )
