"""从本地 Git 对象冻结源码，并创建不继承个人配置的可重复任务仓。"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from .common import git, package_fingerprint, save_json


def environment(root: Path) -> dict[str, str]:
    """只允许本地 Git 协议及本格专用的配置和工具目录。

    Args:
        root: 独立工作区根目录。

    Returns:
        不继承宿主凭据和 Git 设置的子进程环境。
    """
    return {
        "HOME": str(root / "home"),
        "PATH": f"{root / 'bin'}:/usr/bin:/bin",
        "TMPDIR": str(root / "tmp"),
        "LC_ALL": "C",
        "TZ": "UTC",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ALLOW_PROTOCOL": "file",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Replay",
        "GIT_AUTHOR_EMAIL": "replay@example.org",
        "GIT_COMMITTER_NAME": "Replay",
        "GIT_COMMITTER_EMAIL": "replay@example.org",
        "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
        "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
        "KEDACODE_NO_UPDATE_CHECK": "1",
        "KEDACODE_CONFIG": str(root / "state/config.toml"),
        "KEDACODE_PRD_SKILL_PATH": str(root / "state/SKILL.md"),
    }


def resolve_local(repository: Path, ref: str) -> dict:
    """只解析本地已有的提交，不获取远端或执行检出钩子。

    Args:
        repository: 操作者指定的可信源码仓。
        ref: 提交引用。

    Returns:
        冻结后的提交和整树身份。

    Raises:
        ValueError: 本地引用不可用。
    """
    if not ref.strip() or ref.startswith("-"):
        raise ValueError("需要本地 Git 提交引用")
    try:
        env = environment(Path(os.devnull))
        commit = git(
            repository, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}", env=env
        ).strip()
        tree = git(repository, "rev-parse", "--verify", f"{commit}^{{tree}}", env=env).strip()
    except (ValueError, subprocess.CalledProcessError) as error:
        raise ValueError(f"无法解析本地提交 {ref!r}") from error
    return {"ref": ref, "commit": commit, "tree": tree}


def freeze_backend(repository: Path, identity: dict, destination: Path) -> str:
    """只取已提交的后端原始对象，避开导出过滤器、外链和 editable 安装。

    Args:
        repository: 源码仓。
        identity: 要读取的冻结提交。
        destination: 独占的快照路径。

    Returns:
        与运行期核对的后端源码摘要。
    """
    env = environment(destination)
    entries = git(repository, "ls-tree", "-rz", identity["commit"], "--", "src/backend", env=env)
    blobs = []
    for entry in entries.rstrip("\0").split("\0"):
        if not entry:
            raise ValueError("提交缺少 src/backend")
        header, name = entry.split("\t", 1)
        mode, kind, oid = header.split()
        path = destination / name
        if (
            kind != "blob"
            or mode not in ("100644", "100755")
            or not path.resolve().is_relative_to(destination)
        ):
            raise ValueError(f"源码包含非普通文件 {name}")
        blobs.append((path, oid))
    # 一次读取原始对象，避免为每个模块启动一次 Git。
    packed = subprocess.run(
        ["git", "cat-file", "--batch"],
        cwd=repository,
        env=env,
        check=True,
        capture_output=True,
        input="".join(f"{oid}\n" for _, oid in blobs).encode(),
    ).stdout
    offset = 0
    for path, oid in blobs:
        start = packed.index(b"\n", offset) + 1
        actual, kind, size = packed[offset:start].split()
        end = start + int(size)
        if actual.decode() != oid or kind != b"blob" or packed[end : end + 1] != b"\n":
            raise ValueError("Git 快照身份不一致")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(packed[start:end])
        offset = end + 1
    package = destination / "src/backend"
    if not (package / "__init__.py").is_file():
        raise ValueError("快照缺少 backend 包入口，拒绝回退到本机安装")
    return package_fingerprint(package)


def prepare_task(root: Path) -> str:
    """创建带离线工具哨兵、固定起点和本地裸远端的非 PRD 任务。

    Args:
        root: 本格独占目录。

    Returns:
        可核对的任务起始提交。
    """
    for name in ("repo", "home", "tmp", "state/scripts", "bin"):
        (root / name).mkdir(parents=True)
    for name in ("gh", "codex", "claude", "kimi", "pi", "ssh", "curl", "wget"):
        sentinel = root / "bin" / name
        sentinel.write_text(
            '#!/bin/sh\nprintf "%s\\n" "${0##*/}" >> "$HOME/denied-tools"\nexit 126\n',
            encoding="utf-8",
        )
        sentinel.chmod(0o755)
    state = root / "state"
    (state / "config.toml").write_text(
        "[agent_runner.console]\nhistory_db_path = " + json.dumps(str(state / "console.db")) + "\n",
        encoding="utf-8",
    )
    # 题目没有 PRD；若越过启动预检实际请求解析，哨兵明确失败。
    (state / "SKILL.md").write_text(
        "## Machine Contract (v6)\nMachine-Contract-Version: 6\n", encoding="utf-8"
    )
    (state / "scripts/prd_contract.py").write_text(
        'from pathlib import Path\n(Path.home() / "denied-tools").write_text("prd_contract", encoding="utf-8")\nraise SystemExit(126)\n',
        encoding="utf-8",
    )
    repo = root / "repo"
    env = environment(root)
    git(repo, "init", "-b", "main", env=env)
    git(root, "init", "--bare", "-b", "main", "origin.git", env=env)
    (repo / "answer.txt").write_text("pending\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".agent-runner/\n.kedacode/\nlogs/\n", encoding="utf-8")
    git(repo, "add", "answer.txt", ".gitignore", env=env)
    git(repo, "commit", "-m", "seed", env=env)
    git(repo, "remote", "add", "origin", str(root / "origin.git"), env=env)
    git(repo, "push", "-u", "origin", "main", env=env)
    return git(repo, "rev-parse", "HEAD", env=env).strip()


def apply_response(repo: Path, answer: str) -> None:
    """模拟外部执行器只修改题目文件并请求受控提交。"""
    (repo / "answer.txt").write_text(answer, encoding="utf-8")
    save_json(
        repo / ".agent-runner/commit-request.json", {"commit_message": "fix(task): update answer"}
    )


def read_remote(root: Path, seed: str) -> dict:
    """从裸远端读回全部引用，核对单一交付提交及其内容。"""
    remote = root / "origin.git"
    env = environment(root)
    refs = dict(
        line.split()
        for line in git(
            remote, "for-each-ref", "--format=%(refname) %(objectname)", env=env
        ).splitlines()
    )
    main = "refs/heads/main"
    result = {"refs": refs, "changed": refs != {main: seed}, "valid": False, "branch": None}
    result["unexpected_ref"] = (
        refs.get(main) != seed
        or any(
            key not in (main, "refs/heads/kc/example/repo/issue-42", "refs/heads/issue-42")
            for key in refs
        )
        or len(refs) > 2
    )
    if len(refs) != 2 or refs.get(main) != seed:
        return result
    ref = next(key for key in refs if key != main)
    if not ref.startswith("refs/heads/"):
        return result
    head = refs[ref]
    result.update(
        branch=ref.removeprefix("refs/heads/"),
        tree=git(remote, "rev-parse", f"{head}^{{tree}}", env=env).strip(),
    )
    if git(remote, "diff", "--name-only", seed, head, env=env).splitlines() == ["answer.txt"]:
        result["valid"] = (
            git(remote, "log", "-1", "--format=%P", head, env=env).strip() == seed
            and git(remote, "show", f"{head}:answer.txt", env=env) == "done\n"
            and git(root / "repo", "rev-parse", "HEAD", env=env).strip() == head
            and not git(root / "repo", "status", "--porcelain", env=env)
        )
    return result
