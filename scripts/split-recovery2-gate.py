"""按检查项分离本轮结构化证据自检，保留旧结果。"""

import re
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
content = Path(sys.argv[1]).read_text(encoding="utf-8")
matches = list(re.finditer(r"(?m)^(FAILED|PASSED|ERROR)\s+item\s+([1-3])\b", content))
if len(matches) != 3 or {int(match.group(2)) for match in matches} != {1, 2, 3}:
    raise SystemExit("Expected one status for each RV item")
for index, match in enumerate(matches):
    end = matches[index + 1].start() if index + 1 < len(matches) else len(content)
    section = re.sub(r"(?m)^Result:.*\n?", "", content[match.start() : end])
    section = re.sub(
        r"(?m)^.*FIXTURE_COORD_TOKEN.*$", "            [fixture credential redacted]", section
    )
    target = root / f"rv-{match.group(2)}-gate-recovery2.txt"
    target.write_text(section.rstrip() + "\n", encoding="utf-8")
    print(f"{target.name}: {match.group(1)}")
