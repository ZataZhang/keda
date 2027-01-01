"""将证据门禁原始输出按 RV 项分离，避免不同项目的日志混入。"""

import re
import sys
from pathlib import Path

evidence_dir = Path(__file__).resolve().parent.parent
output = Path(sys.argv[1]).read_text(encoding="utf-8")
matches = list(re.finditer(r"(?m)^(FAILED|PASSED|ERROR)\s+item\s+([1-3])\b", output))
if {int(match.group(2)) for match in matches} != {1, 2, 3}:
    raise SystemExit("Expected one status for each of the three RV items")
for index, match in enumerate(matches):
    end = matches[index + 1].start() if index + 1 < len(matches) else len(output)
    section = output[match.start() : end]
    section = re.sub(r"(?m)^Result:.*\n?", "", section).rstrip() + "\n"
    target = evidence_dir / f"rv-{match.group(2)}-gate-failure.txt"
    target.write_text(section, encoding="utf-8")
    print(f"{target.name}: {match.group(1)}")
