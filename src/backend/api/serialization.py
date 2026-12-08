"""API 响应共用的序列化辅助函数。"""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import Any


def serialize_api_value(response_value: Any) -> Any:
    """递归转换 API 响应中的 dataclass、Enum 与容器。

    Args:
        response_value (Any): 待转换的响应值。

    Returns:
        Any: dataclass 与容器转换后的值；未支持的类型原样返回。
    """
    if is_dataclass(response_value) and not isinstance(response_value, type):
        return {
            str(field_name): serialize_api_value(field_value)
            for field_name, field_value in asdict(response_value).items()
        }
    if isinstance(response_value, Enum):
        return response_value.value
    if isinstance(response_value, (list, tuple)):
        return [serialize_api_value(element_value) for element_value in response_value]
    if isinstance(response_value, dict):
        return {
            str(mapping_key): serialize_api_value(mapping_value)
            for mapping_key, mapping_value in response_value.items()
        }
    return response_value
