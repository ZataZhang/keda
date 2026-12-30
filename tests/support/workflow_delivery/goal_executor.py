"""只依据请求内容和已有产物响应的受控执行器。"""

import json
import os
from pathlib import Path
import sys

root = Path(os.environ["RV_SCENE_ROOT"])
case = os.environ["RV_CASE"]
prompt = sys.stdin.read()
with (root / "agent-invocations.jsonl").open("a", encoding="utf-8") as invocations:
    print(json.dumps({"cwd": str(Path.cwd())}), file=invocations)
with (root / "requests.jsonl").open("a", encoding="utf-8") as log:
    print(json.dumps(prompt, ensure_ascii=False), file=log)
if prompt.startswith("只读核实交付物"):
    if case == "repeated" and (root / "diagnosed").exists():
        print('UNKNOWN {"id":"FR-3","gap":"最新入口仍缺验证","next":"复查调用链"}')
        sys.exit()
    if case in ("batch", "repeated"):
        if all(
            term in Path("README.md").read_text(encoding="utf-8")
            for term in ("启动示例", "退出说明")
        ):
            print("README.md")
        else:
            print(
                'UNKNOWN {"id":"FR-1.start","gap":"补齐入口示例","next":"检查启动方式","related":[{"id":"FR-2.exit","gap":"补齐退出说明","next":"检查结束方式"}]}'
            )
        sys.exit()
    if case == "doc" and "文档交付完成" in Path("README.md").read_text(encoding="utf-8"):
        print("README.md")
        sys.exit()
    print(
        "export.py" if Path("export.py").exists() and (root / "sample.json").exists() else "UNKNOWN"
    )
    sys.exit()
if "交付恢复诊断员" in prompt:
    if case == "repeated":
        (root / "diagnosed").touch()
        print(
            json.dumps(
                {
                    "action": "continue",
                    "reason": "旧的排查目标",
                    "evidence": "README.md",
                    "next_action": "换一种方式复核入口",
                }
            )
        )
        sys.exit()
    print(
        json.dumps(
            dict(
                action="continue" if case == "handoff" and "账号" in prompt else "uncertain",
                reason="在线投递缺账号授权，已完成本地导出，服务状态未知"
                if (root / "sample.json").exists()
                else "缺少交付证据",
                evidence="sample.json、授权探测拒绝 ghp_fixtureSecret"
                if (root / "sample.json").exists()
                else "原始清单",
                next_action="账号管理员确认授权后复测投递" if case == "handoff" else "核对授权范围",
            )
        )
    )
    sys.exit()
if "Finish the delivery closeout" in prompt:
    sys.exit()
path = next(Path("tasks/pending").glob("*.md"), None)
if not path:
    sys.exit()
content = path.read_text(encoding="utf-8")
if case == "takeover":
    state_path = root / "forge-state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["issue"]["labels"].append({"name": "agent/blocked"})
    state_path.write_text(json.dumps(state), encoding="utf-8")
    sys.exit()
if case in ("export", "old") and "先实现可独立验证" not in prompt and "Repair GitHub" in prompt:
    if (
        "账号和工具不可用" not in prompt
        and "尚未创建" in prompt
        and not Path("README.md").read_text(encoding="utf-8").startswith("仅文档")
    ):
        print(
            "KC_PROGRESS "
            + json.dumps(
                dict(
                    status="environment_blocked",
                    reason="账号和工具不可用",
                    evidence="未发现本地工具",
                    next="核对验收清单",
                )
            )
        )
        sys.exit()
    Path("README.md").write_text("仅文档", encoding="utf-8")
    if "unchecked items" in prompt and "[ ] 本地导出" in content:
        path.write_text(
            content.replace("[ ]", "[~]").replace(
                "✅ **验收状态**：已验收", "⬜ **验收状态**：未开工"
            )
            + "\n## Change Log\n### 2026-12-22 更新\n- Type: evidence\n- Before: 初始\n- After: 后置\n- Reason: 未验证\n- Impact: 验收\n- Review: 未确认\n",
            encoding="utf-8",
        )
    elif "banner" in prompt and "[~]" in content:
        path.write_text(
            content.replace("⬜ **验收状态**：未开工", "✅ **验收状态**：已验收"), encoding="utf-8"
        )
    sys.exit()
if case in ("export", "old", "handoff", "contract", "stall", "investigate"):
    if (
        case == "contract"
        or case == "stall"
        or "先实现可独立验证" not in prompt
        or (case == "investigate" and "接口已核实" not in prompt)
    ):
        print(
            "KC_PROGRESS "
            + json.dumps(
                dict(
                    status="human_required" if case == "contract" else "investigating",
                    reason="缺少决定接口的外部契约"
                    if case == "contract"
                    else "尚未创建本地导出，在线账号未知",
                    evidence="接口已核实"
                    if "Recovery snapshot" in prompt and case == "investigate"
                    else "授权探测拒绝",
                    next="负责人提供契约或独立实现导出",
                )
            )
        )
        sys.exit()
if case in ("checked", "closeout"):
    Path("README.md").write_text("只有说明", encoding="utf-8")
    content = content.replace("[ ] 本地导出", "[x] 本地导出").replace(
        "✅ **验收状态**：已验收 — 验收清单已全部完成。", "🧍 **验收状态**：待人工验收。"
    )
    if case == "closeout":
        path.write_text(content, encoding="utf-8")
elif case in ("delete", "defer"):
    Path("README.md").write_text("仅修改说明", encoding="utf-8")
    content = content.split("- [ ]")[0] if case == "delete" else content.replace("[ ]", "[~]")
elif case in ("export", "blocked", "handoff", "empty", "notes"):
    Path("export.py").write_text("print('{\"rows\":[1,2]}')\n", encoding="utf-8")
    if case == "notes":
        Path("README.md").write_text("只有说明", encoding="utf-8")
    if case in ("empty", "notes"):
        Path("export.py").unlink()
    content = content.replace(
        "✅ **验收状态**：已验收 — 验收清单已全部完成。", "⏸️ **验收状态**：验证阻塞。"
    )
    content += "\n## 13. Decision Log\n### Final Reconciliation\n- Validation blocker: 缺少在线账号\n- Validation follow-up: 管理员授权后复测\n"
else:
    Path("README.md").write_text("文档交付完成\n", encoding="utf-8")
    if (
        case == "repeated"
        or case == "batch"
        and not ("补齐入口示例" in prompt and "补齐退出说明" in prompt)
    ):
        Path("README.md").write_text("草稿", encoding="utf-8")
    elif case == "batch":
        Path("README.md").write_text(
            "文档交付完成\n启动示例 demo start\n退出说明 demo stop\n", encoding="utf-8"
        )
    if case in ("doc", "batch", "repeated"):
        content = content.replace("[ ] README.md", "[x] README.md")
if content != path.read_text(encoding="utf-8"):
    path.write_text(
        content
        + "\n## Change Log\n### 2026-12-22 更新\n- Type: evidence\n- Before: 原始清单\n- After: 已核对\n- Reason: 验证\n- Impact: 验收\n- Review: 待复核\n",
        encoding="utf-8",
    )
if case != "handoff":
    request = Path(".agent-runner/commit-request.json")
    request.parent.mkdir(exist_ok=True)
    request.write_text(json.dumps({"commit_message": "feat: deliver fixture"}), encoding="utf-8")
