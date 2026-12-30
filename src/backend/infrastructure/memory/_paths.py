"""记忆存储共用的文件名规则。"""


def normalize_segment(value: str) -> str:
    """沿用记忆文件的命名规则，保留字母、数字、连字符、下划线和点。"""
    cleaned = (value or "").strip() or "default"
    return "".join(char if char.isalnum() or char in ("-", "_", ".") else "_" for char in cleaned)
