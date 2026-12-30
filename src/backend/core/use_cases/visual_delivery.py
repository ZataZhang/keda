"""在可信本机适配器与只读视觉门禁之间传递逐状态的真实图片。"""

import json
import re
import subprocess
import tempfile
import tomllib
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IProcessRunner
from backend.core.use_cases.agent_runner_verdict import (
    ValidationVerdict,
    VerifierRedVerdictError,
    VerifierUnavailableError,
)
from backend.core.use_cases.visual_review import (
    ApprovedVisualReviewer,
    VisualAssessment,
    VisualBlocker,
    VisualInput,
    VisualReadReceipt,
    decide_visual_review,
    run_visual_review,
)
from backend.core.use_cases.visual_scope_report import VisualCaptureSet, VisualScopeReport


def _save(target: Path, content: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        temporary = Path(folder) / "output"
        temporary.write_bytes(content)
        temporary.replace(target)


def _json(record: dict) -> bytes:
    return json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2).encode()


def _png(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 16_777_216:
        raise ValueError("无效截图")
    image = path.read_bytes()
    if not image.startswith(b"\x89PNG\r\n\x1a\n") or not image.endswith(b"IEND\xaeB\x60\x82"):
        raise ValueError("截图不是完整 PNG")
    return image


@dataclass
class VisualDelivery:
    """本次审查的真实工作树、持久证据目录与已冻结范围。"""

    scope: VisualScopeReport
    repo: Path
    evidence: Path
    runner: IProcessRunner

    def _call(self, command: list[str], folder: Path, request: dict) -> dict:
        if (
            not isinstance(command, list)
            or not command
            or not all(isinstance(arg, str) for arg in command)
            or not Path(command[0]).is_absolute()
            or any(
                Path(arg).is_absolute() and Path(arg).resolve().is_relative_to(self.repo.resolve())
                for arg in command
            )
        ):
            raise ValueError("只允许本机绝对路径命令")
        result = self.runner.run(
            command, cwd=folder, input_text=_json(request).decode(), timeout=180, check=False
        )
        if result.return_code or len(result.stdout) > 65536:
            raise ValueError("视觉适配器失败")
        reply = json.loads(result.stdout)
        if not isinstance(reply, dict):
            raise ValueError("无效适配器回复")
        return reply

    def _capture(self, policy: dict, folder: Path, baseline) -> VisualCaptureSet:
        screenshots = {}
        for index, state in enumerate(baseline.states):
            key = state["page_id"], state["state"]
            target = folder / f"{index}.png"
            reference = baseline.originals.get(state.get("reference_blob"))
            design = folder / f"{index}-design.png"
            if reference:
                design.write_bytes(reference)
            request = dict(
                worktree=str(self.repo.resolve()),
                candidate_sha=self.scope.candidate_sha,
                baseline=self.scope.baseline,
                state="/".join(key),
                output=str(target),
                reference=str(design) if reference else None,
                environment=policy["environment"],
            )
            for _ in range(2):
                target.unlink(missing_ok=True)
                result = self._call(policy["capture"], folder, request)
                if result.get("safe_to_send") is not True:
                    raise PermissionError("未获准传输")
                if (
                    result.get("entry") != "application"
                    or result.get("full_viewport") is not True
                    or result.get("candidate_sha") != self.scope.candidate_sha
                    or result.get("state") != request["state"]
                    or result.get("environment") != policy["environment"]
                ):
                    raise ValueError("非当前整页真实入口")
                actual = _png(target)
                if not reference or (
                    _png(design) == reference and reference[16:24] == actual[16:24]
                ):
                    screenshots[key] = actual
                    break
            if key not in screenshots:
                raise ValueError("采集尺寸不匹配")
        return VisualCaptureSet(
            self.scope.candidate_sha, sha256(_json(policy)).hexdigest(), screenshots
        )

    def _review(self, policy: dict, local: Path, report: dict, config: Path) -> dict[str, bytes]:
        baseline = self.scope._baseline_states(self.repo, self.runner)
        if (
            baseline is None
            or len(baseline.states) > 32
            or not self.scope.requested.issubset(
                {state["page_id"] + "/" + state["state"] for state in baseline.states}
            )
        ):
            raise ValueError("缺少可审查的状态")
        with tempfile.TemporaryDirectory() as folder:
            captures = self._capture(policy, Path(folder), baseline)
        batch = self.scope.build_batch(self.repo, self.runner, captures)
        number = report["round_number"]
        public_files = {}
        report.update(
            model=policy["model"],
            manifest_blob=baseline.manifest_blob,
            context_digest=captures.context_digest,
            states=[],
            cost=None,
        )

        def review(pair: VisualInput, round_number: int) -> VisualAssessment:
            # 仅使用本机授权目录的内容寻址记录。候选树中的 JSON 不具有放行能力。
            digest = sha256(_json(dict(key=asdict(pair.key), number=number))).hexdigest()
            cache = local / digest
            cache.mkdir(parents=True, exist_ok=True)
            files = {}
            for role, content in (("actual", pair.actual), ("reference", pair.reference)):
                if content:
                    image = cache / f"{role}.png"
                    _save(image, content)
                    files[role] = str(image)
            result = cache / "assessment.json"
            if result.exists():
                response = json.loads(result.read_text(encoding="utf-8"))
            else:
                with tempfile.TemporaryDirectory() as folder:
                    if (
                        config.is_symlink()
                        or not config.is_file()
                        or tomllib.loads(config.read_text(encoding="utf-8")) != policy
                        or (self.repo / "kc-visual.toml").exists()
                    ):
                        raise PermissionError("视觉审查授权已失效")
                    response = self._call(
                        policy["review"],
                        Path(folder),
                        dict(
                            images=files,
                            model=policy["model"],
                            environment=policy["environment"],
                            rules=policy.get("rules", []),
                        ),
                    )
            receipt = VisualReadReceipt(**response["read"])
            assessment = VisualAssessment(
                pair.key,
                receipt,
                response["fidelity"],
                response["quality"],
                round_number,
                tuple(VisualBlocker(**finding) for finding in response["findings"]),
            )
            observation = response["observation"]
            if not isinstance(observation, str) or not observation.strip():
                raise ValueError("缺少观察记录")
            verdict = decide_visual_review(
                self.scope.mode, frozenset({pair.key}), (assessment,), round_number
            ).verdict
            if verdict in ("PASS", "NON-BLOCKING", "BLOCKER"):
                _save(result, _json(response))
            report["states"].append(
                dict(**asdict(assessment), verdict=verdict, observation=observation, pair=digest)
            )
            report["read_receipts"].append(asdict(receipt))
            if policy.get("publish_images") is True and verdict in (
                "PASS",
                "NON-BLOCKING",
                "BLOCKER",
            ):
                for role, path in files.items():
                    public_files[f"visual-{digest}-{role}.png"] = _png(Path(path))
            return assessment

        decision = run_visual_review(
            self.scope.mode,
            batch,
            number,
            ApprovedVisualReviewer(self.scope.mode, batch.expected, number, review),
        )
        report["verdict"] = decision.verdict
        report["images_public"] = policy.get("publish_images") is True and decision.verdict in (
            "PASS",
            "NON-BLOCKING",
            "BLOCKER",
        )

        return public_files

    def run(self, *, allow_repair: bool) -> bool:
        """只从本仓 Git 元数据加载授权，回执缺失时回到保守范围判定。"""
        if not self.scope.baseline or not self.scope.candidate_sha or not self.runner.read_git_blob:
            return False
        git_dir = self.runner.run(
            ["git", "rev-parse", "--git-common-dir"], cwd=self.repo, check=False
        )
        if git_dir.return_code or not git_dir.stdout.strip():
            return False
        common = (self.repo / git_dir.stdout.strip()).resolve()
        if common.is_relative_to(self.repo.resolve()) and common != self.repo.resolve() / ".git":
            return False
        config = common / "kc-visual.toml"
        if not config.is_file() or config.is_symlink() or (common / "kc-visual").is_symlink():
            return False
        identity = f"{self.repo.resolve()}:{self.evidence}:{self.scope.baseline}"
        local = common / "kc-visual" / sha256(identity.encode()).hexdigest()
        first = local / "repair.json"
        number = 2 if first.exists() else 1
        report = dict(
            schema_version=1,
            baseline_sha=self.scope.baseline,
            candidate_sha=self.scope.candidate_sha,
            mode=self.scope.mode,
            round_number=number,
            verdict="INCONCLUSIVE",
            read_receipts=[],
        )
        try:
            policy = tomllib.loads(config.read_text(encoding="utf-8"))
            if not re.fullmatch(r"[\w./:-]{1,100}", policy["model"]):
                raise ValueError("缺少获准模型")
            if not all(
                policy["environment"].get(key)
                for key in ("viewport", "dpr", "theme", "locale", "fixture")
            ):
                raise ValueError("缺少采集条件")
            if (self.repo / "kc-visual.toml").exists():
                raise PermissionError("候选树不能覆盖本机授权")
            if number == 2:
                original = json.loads(first.read_text(encoding="utf-8"))
                if (
                    original["candidate_sha"] == self.scope.candidate_sha
                    or original["context_digest"] != sha256(_json(policy)).hexdigest()
                ):
                    raise ValueError("复验必须使用同一环境与新的候选提交")
            public_files = self._review(policy, local, report, config)
            if config.is_symlink() or tomllib.loads(config.read_text(encoding="utf-8")) != policy:
                report["verdict"] = "SECURITY"
                report["images_public"] = False
        except PermissionError:
            report["verdict"] = "SECURITY"
        except (TypeError, ValueError, KeyError, AttributeError, RecursionError):
            report["verdict"] = "INCONCLUSIVE"
        except (OSError, subprocess.SubprocessError):
            report["verdict"] = "REVIEW_INCIDENT"
        verdict = report["verdict"]
        if verdict in ("PASS", "NON-BLOCKING", "BLOCKER") and report.get("images_public"):
            for filename, image in public_files.items():
                _save(self.evidence / filename, image)
        else:
            report["images_public"] = False
        _save(local / f"{self.scope.candidate_sha}-{number}.json", _json(report))
        summary = report.copy()
        # 未批准公开时，描述及原图仅保留在 Git 元数据目录。
        if not report.get("images_public"):
            for state in summary.get("states", []):
                state.pop("observation", None)
                state.pop("blockers", None)
        _save(self.evidence / "visual-review.json", _json(summary))
        if number == 1 and verdict == "BLOCKER":
            _save(self.evidence / "visual-review-initial.json", _json(summary))
        if self.scope.mode == "required" and verdict not in ("PASS", "NON-BLOCKING"):
            message = f"Visual review {verdict} (round {number})"
            if allow_repair and verdict == "BLOCKER" and number == 1:
                try:
                    with first.open("x", encoding="utf-8") as stream:
                        json.dump(summary, stream)
                except FileExistsError:
                    raise VerifierUnavailableError(message) from None
                details = (local / f"{self.scope.candidate_sha}-{number}.json").read_text(
                    encoding="utf-8"
                )
                raise VerifierRedVerdictError(
                    message,
                    verdict=ValidationVerdict("red", findings=details),
                    verifier_agent="",
                    commit_sha=self.scope.candidate_sha,
                )
            raise VerifierUnavailableError(message)
        return True
