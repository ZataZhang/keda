"""只在隔离样例中把上游查询映射到本机 alpha 仓库。"""

import json
import os
import runpy
import subprocess
import sys
from pathlib import Path

root = Path(os.environ["RV_SCENE_ROOT"])
args = sys.argv[1:]
if args[:2] == ["issue", "create"]:
    state_path = root / "forge-state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    issue = state["issue"]
    issue["body"] = Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
    issue["title"] = args[args.index("--title") + 1]
    issue["labels"] = [
        {"name": args[index + 1]} for index, flag in enumerate(args) if flag == "--label"
    ]
    state_path.write_text(json.dumps(state), encoding="utf-8")
    print(issue["html_url"])
elif args[:2] == ["api", "graphql"] and "--input" in args:
    query = json.load(sys.stdin)
    variables = query["variables"]
    assert variables["id"] == "A" and variables["number"] == 17

    def commit(ref):
        return subprocess.check_output(
            ["git", "rev-parse", ref], cwd=root / "alpha", text=True
        ).strip()

    merged = commit("main")
    pr = dict(
        merged=True, baseRefName="main", baseRepository=dict(id="A"), mergeCommit=dict(oid=merged)
    )
    upstream = dict(
        number=17,
        closed=True,
        stateReason="COMPLETED",
        body="",
        comments=dict(nodes=[]),
        closedByPullRequestsReferences=dict(pageInfo=dict(hasNextPage=False), nodes=[pr]),
    )
    node = dict(
        id="A",
        nameWithOwner="org/alpha",
        visibility="PUBLIC",
        viewerPermission="READ",
        issue=upstream,
    )
    if variables["published"]:
        assert variables["ref"] == "refs/tags/v2.1.0"
        oid = commit(variables["ref"])
        node["versionRef"] = dict(
            target={
                "__typename": "Tag",
                "oid": oid,
                "target": {"__typename": "Commit", "oid": commit(variables["ref"] + "^{}")},
            }
        )
        node["release"] = dict(
            tagName="v2.1.0", isDraft=False, isPrerelease=False, tag=dict(target=dict(oid=oid))
        )
    print(json.dumps({"data": {"node": node}}))
else:
    runpy.run_path(os.environ["RV_GH_TRANSPORT"])
