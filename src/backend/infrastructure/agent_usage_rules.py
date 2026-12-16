"""声明式用量规则。样本和运行共用同一套计数与完整性检查。"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

import tomlkit

from backend.core.shared.models.agent_runner import TokenUsage
from backend.infrastructure.config.settings_sources import resolve_config_toml_path
from backend.infrastructure.config.toml_section_editor import update_toml_table_keys

_METRICS = ("input", "output", "cache_read", "cache_write", "reasoning")
_SESSION = {
    "root",
    "directory",
    "state",
    "id_field",
    "cwd_field",
    "records",
    "time_field",
    "time_unit",
}
_PATH = re.compile(r"[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+){0,15}")
_MODEL = re.compile(r"[a-zA-Z0-9._:/-]{1,128}")
MAX_BYTES = 16 * 1024 * 1024


def usage_template(name: str) -> dict:
    """生成可编辑的采集模板，模板名不参与运行时选择。"""
    if name not in {"stdout-jsonl", "session-jsonl", "kimi"}:
        raise ValueError("template: stdout-jsonl | session-jsonl | kimi")
    kimi = name == "kimi"
    rule = {
        "version": 1,
        "source": "stdout_jsonl" if name == "stdout-jsonl" else "session_jsonl",
        "aggregation": "sum",
        "input_includes": [] if kimi else ["cache_read"],
        "match": {"type": "usage.record", "agentId": "main", "usageScope": "turn"}
        if kimi
        else {"type": "step.done"},
        "fields": {
            "model": "model",
            "input": "usage.inputOther",
            "output": "usage.output",
            "cache_read": "usage.inputCacheRead",
            "cache_write": "usage.inputCacheCreation",
        }
        if kimi
        else {
            "model": "model",
            "input": "usage.in",
            "output": "usage.out",
            "cache_read": "usage.hit",
            "cache_write": "usage.write",
            "reasoning": "usage.think",
        },
    }
    if name != "stdout-jsonl":
        rule["session"] = {
            "root": "~/.kimi-code/sessions" if kimi else "~/.mycli/sessions",
            "directory": "*/{session_id}" if kimi else "{session_id}",
            "state": "state.json",
            "id_field": "id",
            "cwd_field": "cwd",
            "records": "agents/main/wire.jsonl" if kimi else "events.jsonl",
            "time_field": "time",
            "time_unit": "unix_ms",
        }
        if not kimi:
            rule["session_id_field"] = "session_id"
    return rule


def _valid_path(value: object) -> bool:
    return isinstance(value, str) and len(value) <= 256 and bool(_PATH.fullmatch(value))


def _validate_session(session: dict) -> None:
    if (
        not isinstance(session, dict)
        or set(session) != _SESSION
        or not all(isinstance(v, str) and v for v in session.values())
    ):
        raise ValueError("invalid session fields")
    if session["directory"] not in {"*/{session_id}", "{session_id}"} or session[
        "time_unit"
    ] not in {"unix_ms", "unix_s"}:
        raise ValueError("invalid session.directory or time_unit")
    if not all(_valid_path(session[k]) for k in ("id_field", "cwd_field", "time_field")):
        raise ValueError("invalid session field path")
    root = Path(session["root"]).expanduser()
    if (
        not root.is_absolute()
        or ".." in root.parts
        or root.resolve() in {Path.home().resolve(), *Path.home().resolve().parents}
        or len(root.parts) < 3
    ):
        raise PermissionError("session.root requires a dedicated absolute directory")
    for key in ("state", "records"):
        if any(
            not re.fullmatch(r"[a-zA-Z0-9_.-]+", part) or part in {".", ".."}
            for part in session[key].split("/")
        ):
            raise PermissionError("session files must stay inside the session directory")


def validate_rule(rule: dict) -> dict:
    """拒绝未知选项、可执行表达式、无效映射和不受限的文件来源。"""
    if not isinstance(rule, dict) or type(rule.get("version")) is not int or rule["version"] != 1:
        raise ValueError("expected version = 1")
    allowed = {"version", "source", "aggregation", "match", "fields", "input_includes"}
    if rule.get("source") == "session_jsonl":
        allowed.update(("session", "session_id_field"))
        _validate_session(rule.get("session"))
        if "session_id_field" in rule and not _valid_path(rule["session_id_field"]):
            raise ValueError("invalid session_id_field")
    elif rule.get("source") != "stdout_jsonl":
        raise ValueError("source: stdout_jsonl | session_jsonl")
    if rule.keys() - allowed or rule.get("aggregation") not in ("sum", "last", "delta"):
        raise ValueError("unknown option or invalid aggregation")
    match = rule.get("match")
    if (
        not isinstance(match, dict)
        or not match
        or not all(_valid_path(k) and type(v) in (str, int, bool) for k, v in match.items())
    ):
        raise ValueError("expected exact [match] fields")
    fields = rule.get("fields")
    if (
        not isinstance(fields, dict)
        or not {"input", "output"} <= fields.keys()
        or fields.keys() - {*_METRICS, "model"}
        or not all(map(_valid_path, fields.values()))
        or len(set(fields.values())) != len(fields)
    ):
        raise ValueError("invalid [fields]: provide distinct input and output paths")
    includes = rule.get("input_includes", [])
    if (
        not isinstance(includes, list)
        or any(k not in ("cache_read", "cache_write") or k not in fields for k in includes)
        or len(set(includes)) != len(includes)
    ):
        raise ValueError("invalid input_includes")
    return rule


def rule_digest(rule: dict) -> str:
    """以稳定字段顺序生成规则指纹。"""
    return hashlib.sha256(json.dumps(rule, sort_keys=True).encode()).hexdigest()[:16]


def saved_rule(agent: str) -> dict | None:
    """只从全局配置读取指定执行器的规则，仓库配置不参与。"""
    path = resolve_config_toml_path()
    if not path.is_file():
        return None
    rules = (
        tomllib.loads(path.read_text(encoding="utf-8"))
        .get("agent_runner", {})
        .get("usage_rules", {})
    )
    if not isinstance(rules, dict):
        raise ValueError("invalid usage_rules")
    return validate_rule(rules[agent]) if agent in rules else None


def save_rule(agent: str, rule: dict | None) -> None:
    """在全局配置写锁内原子替换或移除当前规则。"""
    update_toml_table_keys(
        resolve_config_toml_path(),
        ("agent_runner", "usage_rules"),
        {agent: validate_rule(rule) if rule is not None else None},
    )


def rule_text(rule: dict) -> str:
    """导出可直接编辑的 TOML。"""
    return tomlkit.dumps(rule)


def field_at(record: object, path: str) -> object:
    """只允许对象键路径，不解释脚本。"""
    for key in path.split("."):
        if not isinstance(record, dict):
            return None
        record = record.get(key)
    return record


@dataclass(frozen=True)
class UsageSample:
    """归一化统计和可公开的采集诊断。"""

    usage: TokenUsage
    model: str | None
    matched: int
    ignored: int
    missing: list[str]

    def report(self) -> dict:
        """只输出计数、模型和缺失字段。"""
        return {
            "model": self.model,
            "matched": self.matched,
            "ignored": self.ignored,
            "missing": self.missing,
            "token_usage": {**asdict(self.usage), "total_tokens": self.usage.total_tokens},
        }


def _counts(record: dict, fields: dict, line: int) -> dict[str, int]:
    counts = {}
    for key in _METRICS:
        value = field_at(record, fields[key]) if key in fields else None
        if value is None and (key not in fields or key == "reasoning"):
            continue
        if type(value) is not int or not 0 <= value <= 2**53 - 1:
            raise ValueError(f"line {line}: invalid {fields[key]}")
        counts[key] = value
    return counts


def parse_usage(rule: dict, text: str, window: tuple[float, float] | None = None) -> UsageSample:
    """过滤 JSONL 后按规则汇总，拒绝混合型号和不完整计数。"""
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError("size_limit")
    fields = rule["fields"]
    mode = rule["aggregation"]
    model = None
    matched = ignored = 0
    totals = {}
    baseline = {}
    for line, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        try:
            record = json.loads(raw)
        except json.JSONDecodeError:
            if raw.lstrip().startswith("{"):
                raise ValueError(f"line {line}: invalid JSON") from None
            ignored += 1
            continue
        if not isinstance(record, dict) or any(
            type(actual := field_at(record, k)) is not type(v) or actual != v
            for k, v in rule["match"].items()
        ):
            ignored += 1
            continue
        if window:
            session = rule["session"]
            stamp = field_at(record, session["time_field"])
            if type(stamp) not in (int, float) or not 0 <= stamp < 2**53:
                raise ValueError("invalid_time")
            scale = 1000 if session["time_unit"] == "unix_ms" else 1
            if not window[0] <= stamp / scale <= window[1]:
                ignored += 1
                continue
        if "model" in fields:
            name = field_at(record, fields["model"])
            if not isinstance(name, str) or not _MODEL.fullmatch(name):
                raise ValueError(f"line {line}: invalid {fields['model']}")
            if model and model != name:
                raise ValueError("mixed_models")
            model = name
        counts = _counts(record, fields, line)
        if counts["input"] < sum(counts[k] for k in rule.get("input_includes", [])):
            raise ValueError(f"line {line}: invalid cache subtotal")
        if counts.get("reasoning", 0) > counts["output"]:
            raise ValueError(f"line {line}: invalid reasoning")
        if mode == "delta" and any(counts[k] < totals[k] for k in totals.keys() & counts.keys()):
            raise ValueError("counter_reset")
        if not matched:
            baseline = counts.copy()
        if mode == "sum" and matched:
            totals = {k: totals[k] + counts[k] for k in totals.keys() & counts.keys()}
        else:
            totals = counts
        matched += 1
    if not matched:
        raise ValueError("no_match")
    if mode == "delta":
        if matched < 2:
            raise ValueError("missing_baseline")
        totals = {k: totals[k] - baseline[k] for k in totals.keys() & baseline.keys()}
    uncached = totals["input"] - sum(totals[k] for k in rule.get("input_includes", []))
    if (
        uncached < 0
        or totals.get("reasoning", 0) > totals["output"]
        or sum(totals.values()) > 2**53 - 1
    ):
        raise ValueError("invalid_subtotal")
    usage = TokenUsage(
        input_tokens=uncached,
        output_tokens=totals["output"],
        cache_read_input_tokens=totals.get("cache_read", 0),
        cache_creation_input_tokens=totals.get("cache_write", 0),
        reasoning_tokens=totals.get("reasoning"),
    )
    return UsageSample(usage, model, matched, ignored, sorted(set(_METRICS) - totals.keys()))
