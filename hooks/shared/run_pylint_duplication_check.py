#!/usr/bin/env python3
"""Run pylint duplicate-code and fail only on candidate-touching messages."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from contextlib import suppress
from importlib.metadata import version
from pathlib import Path
from tempfile import NamedTemporaryFile

from duplication_check_utils import (
    path_is_within_any_root,
    repo_root_from_hook,
    select_incremental_paths,
)

PYTHON_SUFFIXES: set[str] = {".py"}
BACKEND_ROOTS: list[Path] = [Path("src/backend")]
PYTHON_CORPUS_ROOTS: list[Path] = [Path("src/backend")]
PYLINT_DUPLICATE_REF_RE = re.compile(
    r"==(?P<module>[A-Za-z_][A-Za-z0-9_.]*):\[(?P<start>\d+):(?P<end>\d+)\]"
)


def _build_scan_targets(candidate_paths: list[Path]) -> list[str]:
    """Return paths passed to pylint."""

    scan_targets: list[str] = []
    seen_target_texts: set[str] = set()

    for root_path in PYTHON_CORPUS_ROOTS:
        root_text = root_path.as_posix()
        seen_target_texts.add(root_text)
        scan_targets.append(root_text)

    for candidate_path in candidate_paths:
        if path_is_within_any_root(candidate_path, PYTHON_CORPUS_ROOTS):
            continue
        candidate_text = candidate_path.as_posix()
        if candidate_text in seen_target_texts:
            continue
        seen_target_texts.add(candidate_text)
        scan_targets.append(candidate_text)

    return scan_targets


def _module_reference_to_path(module_reference: str) -> Path:
    """Convert a pylint duplicate module reference to a Python file path."""

    return Path(*module_reference.split(".")).with_suffix(".py")


def _referenced_paths_from_message(message_text: str) -> list[Path]:
    """Extract repository-relative file paths from a pylint message."""

    referenced_paths: list[Path] = []
    seen_paths: set[Path] = set()
    for duplicate_match in PYLINT_DUPLICATE_REF_RE.finditer(message_text):
        referenced_path = _module_reference_to_path(duplicate_match.group("module"))
        if referenced_path in seen_paths:
            continue
        seen_paths.add(referenced_path)
        referenced_paths.append(referenced_path)
    return referenced_paths


def _issue_touches_candidate(issue_entry: dict[str, object], candidate_paths: set[Path]) -> bool:
    """Return whether a pylint JSON issue references any candidate file."""

    referenced_paths = _referenced_paths_from_message(str(issue_entry.get("message", "")))
    if referenced_paths:
        return any(referenced_path in candidate_paths for referenced_path in referenced_paths)

    raw_issue_path = issue_entry.get("path")
    if isinstance(raw_issue_path, str):
        referenced_paths.append(Path(raw_issue_path))

    return any(referenced_path in candidate_paths for referenced_path in referenced_paths)


def _format_issue_message(issue_entry: dict[str, object]) -> str:
    """Format one filtered pylint duplicate-code issue."""

    message_text = str(issue_entry.get("message", "")).strip()
    referenced_paths = _referenced_paths_from_message(message_text)
    if referenced_paths:
        display_refs = ", ".join(path.as_posix() for path in referenced_paths)
        return f"- {display_refs}"

    raw_issue_path = issue_entry.get("path")
    if isinstance(raw_issue_path, str):
        return f"- {raw_issue_path}"
    return "- <unknown duplicate-code issue>"


def _parse_pylint_json(stdout_text: str) -> list[dict[str, object]]:
    """Parse pylint JSON output."""

    parsed_obj = json.loads(stdout_text)
    if not isinstance(parsed_obj, list) or not all(isinstance(issue, dict) for issue in parsed_obj):
        raise ValueError("Invalid pylint report")
    return parsed_obj


def _scan_stamp(repo_root: Path, candidates: list[Path]) -> tuple[Path, str] | None:
    """按工作树、候选和整个比较语料识别成功记录。读取不完整时放弃缓存。"""
    if os.environ.get("CI") or any(
        os.environ.get(name) == "1"
        for name in ("DUPLICATION_CHECK_FORCE", "DUPLICATION_CHECK_NO_CACHE")
    ):
        return None
    try:
        from pylint.config import find_default_config_files

        git_dir = subprocess.check_output(
            ["git", "rev-parse", "--absolute-git-dir"],
            cwd=repo_root,
            text=True,
            encoding="utf-8",
            stderr=subprocess.DEVNULL,
        ).strip()
        fingerprint = hashlib.sha256()
        fingerprint.update(
            json.dumps(
                [
                    sys.version,
                    sys.platform,
                    version("pylint"),
                    version("astroid"),
                    sorted(path.as_posix() for path in candidates),
                ]
            ).encode("utf-8")
        )
        inputs = {
            Path(__file__).resolve(),
            Path(__file__).with_name("duplication_check_utils.py").resolve(),
            *find_default_config_files(),
        }
        for name in ("pyproject.toml", "uv.lock", ".pre-commit-config.yaml"):
            if (repo_root / name).exists():
                inputs.add(repo_root / name)
        # 使用 iterdir 传播目录读取错误，避免缺少部分语料时错误命中。
        pending = [repo_root / root for root in PYTHON_CORPUS_ROOTS]
        while pending:
            source = pending.pop()
            if source.is_symlink():
                return None
            if source.is_dir():
                pending.extend(source.iterdir())
            elif source.suffix in {".py", ".pyi", ".pyw"}:
                inputs.add(source)
        for source in sorted(inputs):
            fingerprint.update(os.fsencode(source))
            fingerprint.update(b"\0")
            fingerprint.update(hashlib.sha256(source.read_bytes()).digest())
        return Path(git_dir) / "pylint-duplicate-code.ok", fingerprint.hexdigest()
    except (OSError, ImportError, ValueError, subprocess.CalledProcessError):
        return None


def main(argv: list[str] | None = None) -> int:
    """Run pylint duplicate-code for relevant Python candidates."""

    repo_root = repo_root_from_hook(Path(__file__))
    raw_path_texts = sys.argv[1:] if argv is None else argv
    candidate_paths = select_incremental_paths(
        raw_path_texts=raw_path_texts,
        repo_root=repo_root,
        allowed_suffixes=PYTHON_SUFFIXES,
        allowed_root_paths=BACKEND_ROOTS,
    )

    if not candidate_paths:
        print("No candidate Python files detected for pylint duplicate-code; skipping.")
        return 0

    scan_targets = _build_scan_targets(candidate_paths)
    if not scan_targets:
        print("No pylint scan targets resolved; skipping.")
        return 0

    stamp = _scan_stamp(repo_root, candidate_paths)
    if stamp is not None:
        cache_path, digest = stamp
        with suppress(OSError, UnicodeError):
            if cache_path.read_text(encoding="utf-8") == digest:
                print("pylint duplicate-code cache hit.")
                return 0

    pylint_process = subprocess.run(
        [
            "uv",
            "run",
            "pylint",
            "--disable=all",
            "--enable=duplicate-code",
            "--output-format=json",
            "--reports=n",
            "--score=n",
            *scan_targets,
        ],
        cwd=repo_root,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    try:
        issue_entries = _parse_pylint_json(pylint_process.stdout)
    except ValueError:
        sys.stdout.write(pylint_process.stdout)
        sys.stderr.write(pylint_process.stderr)
        return pylint_process.returncode or 1

    if pylint_process.returncode not in (0, 8):
        sys.stdout.write(pylint_process.stdout)
        sys.stderr.write(pylint_process.stderr)
        return pylint_process.returncode

    candidate_path_set = set(candidate_paths)
    relevant_issue_entries = [
        issue_entry
        for issue_entry in issue_entries
        if issue_entry.get("symbol") == "duplicate-code"
        and _issue_touches_candidate(issue_entry, candidate_path_set)
    ]

    if not relevant_issue_entries:
        # 仅复用明确通过且检查期间输入未变化的结果。原子替换，避免并发写入半份摘要。
        if stamp is not None and stamp == _scan_stamp(repo_root, candidate_paths):
            cache_path, digest = stamp
            with suppress(OSError):
                with NamedTemporaryFile(dir=cache_path.parent, delete=False) as pending:
                    pending.write(digest.encode("ascii"))
                try:
                    os.replace(pending.name, cache_path)
                finally:
                    Path(pending.name).unlink(missing_ok=True)
        print("pylint duplicate-code found no candidate-touching duplicates.")
        return 0

    print("pylint duplicate-code found duplication touching candidate files:")
    for issue_entry in relevant_issue_entries:
        print(_format_issue_message(issue_entry))
    return 1


if __name__ == "__main__":
    sys.exit(main())
