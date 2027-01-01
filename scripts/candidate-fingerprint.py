"""记录产品、测试及文档改动的输入摘要，不修改 Git 索引。"""

import hashlib
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[4]
pathspec = ["src", "tests", "docs", "mkdocs.yml"]
commands = (
    ["git", "diff", "--name-only", "-z", "HEAD", "--", *pathspec],
    ["git", "ls-files", "--others", "--exclude-standard", "-z", "--", *pathspec],
)
paths = set()
for command in commands:
    paths.update(
        entry.decode("utf-8")
        for entry in subprocess.check_output(command, cwd=root).split(b"\0")
        if entry
    )
fingerprint = hashlib.sha256()
for name in sorted(paths):
    path = root / name
    content = path.read_bytes()
    for part in (name.encode("utf-8"), content):
        fingerprint.update(len(part).to_bytes(8, "big"))
        fingerprint.update(part)
head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
tree = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=root, text=True).strip()
print(f"HEAD={head}")
print(f"HEAD_tree={tree}")
print(f"candidate_changed_files={len(paths)}")
print(f"candidate_files_sha256={fingerprint.hexdigest()}")
print("The candidate file digest excludes PRD/evidence and is not a Git tree.")
