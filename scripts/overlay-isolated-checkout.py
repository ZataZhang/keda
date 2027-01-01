"""把当前候选复制到工作树内的既有隔离检出，不修改原索引。"""

import shutil
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[4]
checkout = root / ".agent-runner/issue802-check-hu768g_r"
if not (checkout / ".git").is_dir():
    raise SystemExit("Expected the existing isolated checkout inside the worktree")
paths = set()
for command in (
    ["git", "diff", "--name-only", "-z", "HEAD"],
    ["git", "ls-files", "--others", "--exclude-standard", "-z"],
):
    paths.update(
        entry.decode("utf-8")
        for entry in subprocess.check_output(command, cwd=root).split(b"\0")
        if entry
    )
for name in sorted(paths):
    source, target = root / name, checkout / name
    if not source.is_file() or source.is_symlink():
        raise SystemExit(f"Candidate file cannot be safely overlaid: {name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    if source.read_bytes() != target.read_bytes():
        raise SystemExit(f"Candidate file differs after copy: {name}")
print(f"Overlaid and compared {len(paths)} candidate files; original Git index untouched.")
