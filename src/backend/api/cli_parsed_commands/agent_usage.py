"""管理全局用量规则，离线试算不执行外部工具。"""

import sys
import tomllib
from pathlib import Path

from backend.api.cli_exit_codes import ExitCode
from backend.api.cli_output import OUTPUT_FORMAT_JSON, CliError, emit_json
from backend.api.cli_parsed_commands.agent_lifecycle import _write_or_fail
from backend.api.cli_parsed_commands.agent_onboarding_commands import _confirm_global_write
from backend.api.cli_parsed_context import ParsedCommandContext
from backend.core.use_cases.agent_runner_factory import agent_usage_rules as rules, build_app_config


def _read_sample(path: str) -> str:
    if path == "-":
        text = sys.stdin.read(rules.MAX_BYTES + 1)
    else:
        with Path(path).expanduser().open(encoding="utf-8") as stream:
            text = stream.read(rules.MAX_BYTES + 1)
    if len(text) > rules.MAX_BYTES:
        raise ValueError("size_limit")
    return text


def _handle(ctx: ParsedCommandContext) -> dict:
    parsed = ctx.parsed
    action = parsed.command.split()[-1]
    name = parsed.name
    if action == "template":
        return {"template": name, "rule": rules.usage_template(name)}
    if name not in build_app_config().agents:
        raise CliError("Unknown agent", code=ExitCode.NOT_FOUND, suggestion="kc agent list")
    rule_path = getattr(parsed, "rule", None)
    try:
        current = rules.saved_rule(name) if not (action == "test" and rule_path) else None
    except (ValueError, PermissionError):
        if action not in {"reset", "set"}:
            raise
        current = None
    rule = (
        rules.validate_rule(tomllib.loads(_read_sample(rule_path).removeprefix("\ufeff")))
        if rule_path
        else current
    )
    if action == "reset":
        rule = None
    if action == "test":
        if rule is None:
            raise ValueError("No saved rule. Pass --rule FILE.")
        sample = rules.parse_usage(rule, _read_sample(parsed.sample))
        return {
            **sample.report(),
            "warnings": ["session_identity_not_checked"]
            if rule["source"] == "session_jsonl"
            else [],
        }
    written = False
    if getattr(parsed, "write", False) and _confirm_global_write(
        parsed,
        as_json=ctx.output_format == OUTPUT_FORMAT_JSON,
        question=f"{action} global usage rule for {name}? [Y/n] ",
    ):
        _write_or_fail(lambda: rules.save_rule(name, rule))
        written = True
    return {
        "agent": name,
        "action": action,
        "written": written,
        "previous_digest": rules.rule_digest(current) if current else None,
        "mode": "custom" if rule else "auto",
        "rule": rule,
        "digest": rules.rule_digest(rule) if rule else None,
    }


def run_agent_usage_command(ctx: ParsedCommandContext) -> int:
    """输出 TOML 模板、试算报告或配置预览。"""
    try:
        result = _handle(ctx)
    except PermissionError as exc:
        raise CliError(str(exc), code=ExitCode.PERMISSION) from exc
    except (OSError, ValueError, RuntimeError, RecursionError) as exc:
        raise CliError(str(exc), code=ExitCode.USAGE, suggestion="kc agent usage --help") from exc
    if ctx.output_format == OUTPUT_FORMAT_JSON:
        emit_json(result)
    elif "template" in result:
        sys.stdout.write(rules.rule_text(result["rule"]))
    elif "token_usage" in result:
        print(f"命中 {result['matched']} 条，忽略 {result['ignored']} 条")
        print(f"模型  {result['model'] or '未上报'}")
        for label, key, field in (
            ("非缓存输入", "input_tokens", "input"),
            ("输出", "output_tokens", "output"),
            ("其中推理", "reasoning_tokens", "reasoning"),
            ("缓存读取", "cache_read_input_tokens", "cache_read"),
            ("缓存写入", "cache_creation_input_tokens", "cache_write"),
            ("总 Token", "total_tokens", "total"),
        ):
            count = "未上报" if field in result["missing"] else f"{result['token_usage'][key]:,}"
            print(f"{label}  {count}")
        if result["warnings"]:
            print("仅试算样本，未验证会话归属和调用时间。")
    else:
        if result["action"] != "show":
            print(
                f"原规则 {result['previous_digest'] or 'default'} → {result['digest'] or 'default'}"
            )
        print(f"{result['agent']} · {result['mode']} · {result['digest'] or 'default'}")
        if result["rule"]:
            print(rules.rule_text(result["rule"]))
        if result["action"] != "show":
            print("已保存" if result["written"] else "仅预览，使用 --write 保存。")
    return 0
