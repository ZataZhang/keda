"""为静态原型提取公开开发题和仓库文档中的实测表格，不读取判分资料。"""

import json
import re
from pathlib import Path

import yaml

_ROOT = Path(__file__).resolve().parents[3]


def _catalog() -> list[dict]:
    suites = []
    for path in sorted((_ROOT / "tasks/evaluation-suites").glob("*.yaml")):
        suite = yaml.safe_load(path.read_text(encoding="utf-8"))
        # 只传递仓库标识，不把本地路径或样例占位路径打包到页面。
        repo_path = suite["repo_path"]
        repo_name = "keda" if repo_path == "." else Path(repo_path).name
        if repo_path == "/absolute/path/to/your/repo":
            repo_name = None
        public_cases = [
            {
                "id": case["id"],
                "prompt": case["prompt"],
                "recipe": case["check_recipe"],
                "base": case.get("base_ref", suite.get("base_ref")),
            }
            for case in suite["cases"]
            if case.get("split", "dev") == "dev"
        ]
        suites.append(
            {
                "id": suite["id"],
                "version": suite["version"],
                "repo": repo_name,
                "title": suite["title"],
                "file": path.name,
                "cases": public_cases,
                "hidden": len(suite["cases"]) - len(public_cases),
            }
        )
    return sorted(suites, key=lambda suite: -len(suite["cases"]))


def _measurements() -> list[dict]:
    report = (_ROOT / "docs/dev/evaluation-ablation.md").read_text(encoding="utf-8")
    measurements = []
    for line in report.split("## 实测记录", 1)[1].splitlines():
        if not re.match(r"^\| \d{4}-\d\d-\d\d ", line):
            continue
        date, subject, preset, *scores, notes = [
            cell.strip().replace("`", "") for cell in line.strip("|").split("|")
        ]
        suite, version, _, case_id = subject.split()
        measurements.append(
            dict(
                date=date,
                suite=suite,
                version=version,
                caseId=case_id,
                preset=preset,
                scores=scores,
                notes=notes,
            )
        )
    return measurements


if __name__ == "__main__":
    print(json.dumps({"suites": _catalog(), "records": _measurements()}, ensure_ascii=False))
