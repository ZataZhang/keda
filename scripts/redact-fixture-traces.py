"""去掉 pytest 堆栈中测试专用凭据的赋值行。"""

import re
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
for name in sys.argv[1:]:
    if Path(name).name != name or not name.startswith("rv-1-"):
        raise SystemExit("Expected rv-1 evidence filename")
    path = root / name
    content = path.read_text(encoding="utf-8")
    content = re.sub(
        r"(?m)^.*FIXTURE_COORD_TOKEN.*$",
        "            [fixture credential assignment redacted]",
        content,
    )
    path.write_text(content, encoding="utf-8")
