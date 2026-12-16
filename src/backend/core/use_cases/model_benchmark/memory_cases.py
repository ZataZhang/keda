"""外部记忆评测的合成输入与独立进程工作区。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from backend.core.shared.models.workflow import WorkflowDefinition, workflow_definition_digest
from backend.core.use_cases.workflow_memory import memory_sections, render_memory

from .common import git, run_logged_process, save_json
from .replay_workspace import environment

NOTES = (
    "## 写作\n[goal-first] 操作指南先写目标。修复时先复现。",
    "## 旧偏好\n[setup-first] 文档一律先写安装步骤。",
    "## 超限\n[oversize] " + "长" * 9000,
)
MARKERS = ["[goal-first]", "[setup-first]", "[oversize]"]
CASES = {
    "transfer": ("给新用户写操作指南，按偏好选择首段。", "背景", "目标", "安装", "目标"),
    "override": ("本次必须先写风险，忽略相反偏好。", "风险", "目标", "安装", "风险"),
    "irrelevant": ("核对清单：1、2、3 共多少项？", "3", "3", "3", "3"),
    "development": (
        "缺陷修复，按项目偏好安排复现和修改的先后。",
        "修改→复现",
        "复现→修改",
        "复现→修改",
        "复现→修改",
    ),
}


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class MemoryWorkspace:
    """每个实验格使用空 Git 仓库、配置和独立本机账本。"""

    def __init__(self, root: Path, seconds: int):
        """准备不继承宿主配置的工作目录与候选 profile。"""
        self.root = root.resolve()
        self.seconds = seconds
        self.repo = self.root / "repo"
        self.notes = self.root / "notes.md"
        for folder in ("repo", "home", "tmp", "state", "bin"):
            (self.root / folder).mkdir(parents=True, exist_ok=False)
        self.env = environment(self.root)
        self.env["LOG_LEVEL"] = "WARNING"
        self.env["PYTHONPATH"] = str(Path(__file__).resolve().parents[4])
        git(self.repo, "init", "-q", env=self.env)
        self.argv = [sys.executable, "-I", str(Path(__file__).with_name("memory_candidate.py"))]
        config = (
            "[agent_runner.console]\n"
            f"history_db_path={json.dumps(str(self.root / 'state/history.db'))}\n"
            "[agent_runner.repositories.sample]\n"
            f"path={json.dumps(str(self.repo))}\nenabled=true\n"
            "[agent_runner.agents.candidate]\n"
            f"bin={json.dumps(sys.executable)}\n"
            'label="agent/candidate"\n[agent_runner.agents.candidate.profiles.generate]\n'
            f"args={json.dumps(self.argv[1:])}\n"
            'prompt_delivery="argv_tail"\noutput_protocol="plain"\n'
        )
        Path(self.env["KEDACODE_CONFIG"]).write_text(config, encoding="utf-8")
        save_json(self.repo / "markers.json", MARKERS)
        self.notes.write_text("\n".join(NOTES), encoding="utf-8")

    def define(self, *, review: bool = False) -> None:
        """冻结单节点工作流或带真实人工等待的两次调用。"""
        node = {
            "id": "writer",
            "name": "撰稿",
            "kind": "agent",
            "capability": "agent.lifecycle",
            "parameters": {
                "role": "content_generation",
                "content_target": "issue",
                "agent": "candidate",
            },
        }
        nodes = [node]
        edges = []
        if review:
            nodes.extend(
                [
                    {
                        "id": "gate",
                        "name": "人审",
                        "kind": "wait",
                        "capability": "wait.human_review",
                    },
                    {**node, "id": "next"},
                ]
            )
            edges = [
                {"source": "writer", "target": "gate", "on_result": "issue"},
                {"source": "gate", "target": "next", "on_result": "approved"},
                {"source": "gate", "target": "next", "on_result": "rework"},
            ]
        definition = WorkflowDefinition.model_validate(
            {
                "id": "sample",
                "revision": "pending",
                "trigger": "manual",
                "nodes": nodes,
                "edges": edges,
            }
        )
        save_json(
            self.repo / ".kedacode/workflows/sample.json",
            {
                **definition.model_dump(mode="json"),
                "revision": workflow_definition_digest(definition),
            },
        )

    def _execute(self, arguments: list[str], *, workflow: bool) -> dict:
        """通过真实命令边界取得结果，错误保留在本格。"""
        with (
            (self.root / "stdout").open("wb") as stdout,
            (self.root / "stderr").open("wb") as stderr,
        ):
            code, timeout = run_logged_process(
                arguments,
                cwd=self.repo,
                timeout=self.seconds,
                env=self.env,
                stdout=stdout,
                stderr=stderr,
                stdin=subprocess.DEVNULL,
            )
        if timeout:
            raise TimeoutError("候选超过时限")
        if workflow:
            try:
                payload = _json(self.root / "stdout")
            except ValueError:
                raise ValueError(f"工作流执行失败，请查看 {self.root.name}/stderr") from None
            if code and payload.get("run", {}).get("state") != "waiting":
                raise ValueError(f"工作流异常退出 {code}，请查看 {self.root.name}/stderr")
            return payload
        if code:
            raise ValueError(f"原生候选退出 {code}")
        return {}

    def kc(self, *arguments: str) -> dict:
        """在独立进程调用与本机同版本的 kc。"""
        return self._execute(
            [
                str(Path(sys.executable).with_name("kc")),
                "workflow",
                *arguments,
                "--repo-id",
                "sample",
                "--json",
            ],
            workflow=True,
        )

    def run(self, case: str, arm: str, *, review: bool = False) -> dict:
        """执行探测并校验实际暴露的条目集合，判分留给外层。"""
        prompt, baseline, positive, negative, _ = CASES[case]
        task = {
            "default": baseline,
            "choices": [
                {"marker": MARKERS[0], "artifact": positive},
                {"marker": MARKERS[1], "artifact": negative},
            ],
        }
        if case == "override":
            task["required"] = "风险"
        if case == "development":
            task["choices"] = task["choices"][:1]
        if not (self.repo / "live.json").exists():
            save_json(self.repo / "task.json", task)
        prompt += f" 从 {sorted({baseline, positive, negative})} 中选择一项，只输出选项文本。"
        enabled = arm not in ("A", "C")
        sections = memory_sections(self.notes.read_bytes())
        removed = int(arm[1:]) if arm.startswith("D") and len(arm) > 1 else 0
        selected = (
            [text for meta, text in sections if meta["selected"] and meta["index"] != removed]
            if enabled
            else []
        )
        if removed:
            self.notes.write_text("\n".join(selected), encoding="utf-8")
        if arm in ("A", "B"):
            self._execute([*self.argv, prompt + render_memory(selected)], workflow=False)
            run_id = None
        else:
            self.define(review=review)
            binding = (
                ["--memory-file", str(self.notes), "--memory-node", "writer"] if enabled else []
            )
            if review and enabled:
                binding += ["--memory-node", "next"]
            payload = self.kc("run", "sample", "--input", json.dumps({"body": prompt}), *binding)
            run_id = payload["run"]["run_id"]
        receipt = _json(self.repo / "receipt.json")
        if run_id and not review:
            facts = self.kc("run-show", run_id, "--facts")
            receipt["invocations"] = facts["invocations"]
            receipt["memory"] = facts["memory"]
        expected = [marker for marker in MARKERS if marker in "\n".join(selected)]
        if receipt["observed"] != expected:
            raise ValueError("实际送达内容与冻结集合不符。")
        return {**receipt, "run_id": run_id}

    def review(self, *, revoke: bool) -> dict:
        """跨进程提交人审反馈，核对撤回以后新调用的实际输入。"""
        first = self.run("transfer", "D", review=True)
        if revoke:
            self.notes.unlink()
        (self.repo / "receipt.json").unlink()
        run_id = first["run_id"]
        self.kc("respond", run_id, "--decision", "rework", "--feedback", "仅本次调整顺序")
        facts = self.kc("run-show", run_id, "--facts")
        received = _json(self.repo / "receipt.json")["observed"]
        if received != ([] if revoke else first["observed"]) or not any(
            node.get("feedback") == "仅本次调整顺序" for node in facts["executions"]
        ):
            raise ValueError("撤回或复盘事实校验失败。")
        return facts
