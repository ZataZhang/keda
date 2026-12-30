"""在最后上传边界只放行与本机批准记录逐字一致的受管视觉材料。"""

import json
import re
import subprocess
import tomllib
from hashlib import sha256
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IProcessRunner
from backend.core.use_cases.visual_delivery import _json

_MANAGED = re.compile(
    r"visual-(?:review(?:-initial)?\.json|[0-9a-f]{64}-(?:actual|reference)\.png)"
)


def filter_visual_uploads(
    paths: list[str], repo: Path, evidence: Path, context: tuple[str, IProcessRunner | None]
) -> list[str]:
    """复查当前提交和本机授权，过期、撤权或被替换时不发布受管材料。"""
    managed = {name for name in paths if _MANAGED.fullmatch(Path(name).name)}
    ordinary = sorted(set(paths) - managed)
    mode, runner = context
    if not managed or mode == "off" or runner is None:
        return ordinary
    try:
        result = runner.run(["git", "rev-parse", "--git-common-dir", "HEAD"], cwd=repo, check=False)
        location, head = result.stdout.strip().splitlines()
        common = (repo / location).resolve()
        policy_path = common / "kc-visual.toml"
        if (
            result.return_code
            or policy_path.is_symlink()
            or (common / "kc-visual").is_symlink()
            or (repo / "kc-visual.toml").exists()
        ):
            return ordinary
        policy = tomllib.loads(policy_path.read_text(encoding="utf-8"))
        if policy.get("publish_images") is not True:
            return ordinary
        context_digest = sha256(_json(policy)).hexdigest()
        name = "visual-review.json"
        report = json.loads((evidence / name).read_text(encoding="utf-8"))
        if report["candidate_sha"] != head:
            return ordinary
        identity = f"{repo.resolve()}:{evidence.resolve()}:{report['baseline_sha']}"
        local = common / "kc-visual" / sha256(identity.encode()).hexdigest()
        allowed = set()
        for current in (name, "visual-review-initial.json"):
            if current not in managed:
                continue
            if current != name:
                if report["round_number"] != 2:
                    break
                report = json.loads((local / "repair.json").read_text(encoding="utf-8"))
            sha = report["candidate_sha"]
            if not re.fullmatch(r"[0-9a-f]{40,64}", sha) or report["round_number"] not in (1, 2):
                return ordinary
            record = (local / f"{sha}-{report['round_number']}.json").read_bytes()
            if (evidence / current).read_bytes() != record:
                continue
            trusted = json.loads(record)
            if (
                trusted["mode"] != mode
                or trusted["context_digest"] != context_digest
                or not trusted["images_public"]
            ):
                return ordinary
            allowed.add(current)
            for state in trusted["states"]:
                for role in ("actual", "reference"):
                    if role == "reference" and state["key"]["reference_digest"] is None:
                        continue
                    image = f"visual-{state['pair']}-{role}.png"
                    if (
                        image not in managed
                        or sha256((evidence / image).read_bytes()).hexdigest()
                        != state["key"][role + "_digest"]
                    ):
                        return ordinary
                    allowed.add(image)
        return sorted([*ordinary, *allowed]) if name in allowed else ordinary
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        RecursionError,
        subprocess.SubprocessError,
    ):
        return ordinary
