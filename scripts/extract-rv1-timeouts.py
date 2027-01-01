"""从仓库测试记录中仅摘取与 rv-1 相关的两个 CLI 超时。"""

import re
import sys
from pathlib import Path

source = Path(sys.argv[1]).read_text(encoding="utf-8")
markers = (
    "test_cli_refuses_unproven_product_authority_without_remote_writes",
    "test_real_cli_and_product_factory_scan_private_registered_git",
)
sections = re.split(r"(?m)^_{5,} (test_[^ ]+) _{5,}\n", source)
found = {}
for index in range(1, len(sections), 2):
    name = sections[index]
    if name in markers:
        found[name] = sections[index + 1].split("=========================== short test summary", 1)[0]
if set(found) != set(markers):
    raise SystemExit("Expected both rv-1 timeout sections")
for name in markers:
    cleaned = re.sub(
        r"(?m)^.*FIXTURE_COORD_TOKEN.*$",
        "            [fixture credential assignment redacted]",
        found[name],
    )
    print(f"--- {name} ---\n{cleaned.rstrip()}\n")
