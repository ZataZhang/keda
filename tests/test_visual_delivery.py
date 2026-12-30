"""在真实 Git 目录与本机命令边界验证视觉门禁。"""

import base64
import json
import sys
from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import AppConfig, ValidationConfig
from backend.core.use_cases.agent_runner_structured_evidence import EvidenceUpload
from backend.core.use_cases.agent_runner_validation_publication import build_evidence_comment
from backend.core.use_cases.run_verifier_agent import (
    VerifierUnavailableError,
    check_visual_review_scope,
)
from backend.infrastructure.process_runner import SubprocessRunner
from tests.support.agent_runner import create_commit, init_git_repo, run_git


@pytest.mark.parametrize(
    "scenario",
    [
        "private",
        "publish",
        "preview",
        "skip",
        "withdraw",
        "bad_read",
        "incident",
        "security",
        "during",
        "task",
        "styles",
        "no_reference",
    ],
)
def test_delivery_visual_adapter(tmp_path: Path, scenario: str) -> None:
    """缓存仅接受相同输入，缺失能力、撤权、预览、跳过或错图均不放行。"""
    repo = init_git_repo(tmp_path / "app")
    (repo / "design").mkdir()
    image = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    (repo / "design/base.png").write_bytes(image)
    (repo / ".kedacode-visual-review.toml").write_text(
        'schema_version=1\n[[states]]\npage_id="orders"\nstate="dialog"\nreference="design/base.png"\n',
        encoding="utf-8",
    )
    if scenario == "no_reference":
        (tmp_path / "actual.png").write_bytes(image)
        manifest = repo / ".kedacode-visual-review.toml"
        manifest.write_text(
            manifest.read_text(encoding="utf-8").split("reference=")[0], encoding="utf-8"
        )
    run_git(repo, "add", ".")
    create_commit(repo, "baseline")
    run_git(repo, "switch", "-c", "candidate")
    (repo / "ui").mkdir()
    (repo / "ui/view").write_text("view", encoding="utf-8")
    if scenario == "styles":
        (repo / "global.css").write_text(".button {display:none}", encoding="utf-8")
    (repo / "design/base.png").write_bytes(b"changed")
    run_git(repo, "add", ".")
    candidate = create_commit(repo, "implementation")
    script = tmp_path / "adapter.py"
    script.write_text(
        """
import json,sys,hashlib
from pathlib import Path
stage,scenario=sys.argv[1:]
request=json.load(sys.stdin)
if stage=="capture":
    if scenario=="during":
        (Path(__file__).parent/"app/.git/kc-visual.toml").unlink()
    Path(request["output"]).write_bytes(Path(request["reference"] or Path(__file__).with_name("actual.png")).read_bytes())
    request.update(entry="component" if scenario=="preview" else "application",full_viewport=True,safe_to_send=scenario!="security")
    print(json.dumps(request))
else:
    with Path(__file__).with_name("calls").open("a",encoding="utf-8") as stream:
        print(request["model"],file=stream)
    if scenario=="incident":sys.exit(2)
    read={key:hashlib.sha256(Path(path).read_bytes()).hexdigest() for key,path in request["images"].items()}
    if scenario=="no_reference":read["reference"]=None
    if scenario=="bad_read":read["actual"]="wrong"
    print(json.dumps(dict(fidelity="PASS" if read.get("reference") else None,quality="NON-BLOCKING",observation="local advice",findings=[],read=read)))
""",
        encoding="utf-8",
    )
    commands = "".join(
        f"{stage}={json.dumps([sys.executable,str(script),stage,scenario])}\n"
        for stage in ("capture", "review")
    )
    policy = repo / ".git/kc-visual.toml"
    policy.write_text(
        commands
        + f'publish_images={str(scenario in ("publish","withdraw","no_reference")).lower()}\nmodel="test"\n[environment]\nviewport=[1,1]\ndpr=1\ntheme="light"\nlocale="en"\nfixture="x"\n',
        encoding="utf-8",
    )
    evidence = repo / "evidence"
    config = AppConfig(
        validation=ValidationConfig(
            visual_review_mode="required",
            frontend_paths=("other" if scenario in ("task", "styles") else "ui",),
        )
    )

    def gate():
        check_visual_review_scope(
            repo,
            config,
            SubprocessRunner(),
            evidence_dir=evidence,
            skipped=scenario == "skip",
            issue_body="<!-- kc:visual-state orders/dialog -->" if scenario == "task" else "",
        )

    calls = tmp_path / "calls"
    if scenario in ("preview", "during", "bad_read", "incident", "skip", "security"):
        with pytest.raises(VerifierUnavailableError):
            gate()
        assert calls.exists() == (scenario in ("bad_read", "incident"))
        assert not list(evidence.glob("*.png"))
        return
    gate()
    gate()
    assert calls.read_text(encoding="utf-8") == "test\n"
    if scenario == "withdraw":
        from backend.core.use_cases.visual_upload import filter_visual_uploads

        def uploaded(mode="required"):
            return filter_visual_uploads(
                [path.name for path in evidence.iterdir()],
                repo,
                evidence,
                (mode, SubprocessRunner()),
            )

        assert len(uploaded()) == 3
        assert not uploaded("off")
        old = (evidence / "visual-review.json").read_bytes()
        (evidence / "visual-review-initial.json").write_bytes(old)
        assert "visual-review-initial.json" not in uploaded()
        with pytest.raises(VerifierUnavailableError):
            check_visual_review_scope(
                repo, config, SubprocessRunner(), evidence_dir=evidence, skipped=True
            )
        assert not uploaded()
        gate()
        assert len(uploaded()) == 3
        policy.write_text(
            policy.read_text(encoding="utf-8").replace(
                "publish_images=true", "publish_images=false"
            ),
            encoding="utf-8",
        )
        assert not uploaded()
        gate()
        assert not uploaded()
        policy.unlink()
        assert not uploaded()
        with pytest.raises(VerifierUnavailableError):
            gate()
        return
    report = (evidence / "visual-review.json").read_text(encoding="utf-8")
    assert json.loads(report)["verdict"] == "NON-BLOCKING"
    comment = build_evidence_comment(
        upload=EvidenceUpload("evidence", "a" * 40, tuple(p.name for p in evidence.iterdir())),
        worktree_path=repo,
        config=config,
        pr_url="https://github.com/example/app/pull/12",
        head_sha=candidate,
        evidence_dir=evidence,
    )
    assert "Visual review · NON-BLOCKING" in comment
    if scenario == "no_reference":
        from backend.core.use_cases.visual_upload import filter_visual_uploads

        image = next(evidence.glob("*-actual.png"))
        forged = image.with_name(image.name.replace("-actual.png", "-reference.png"))
        forged.write_bytes(image.read_bytes())
        paths = filter_visual_uploads(
            [f.name for f in evidence.iterdir()], repo, evidence, ("required", SubprocessRunner())
        )
        assert sorted(paths) == sorted(["visual-review.json", image.name])
        assert "![actual]" in comment and "![reference]" not in comment
    elif scenario == "publish":
        assert "![reference]" in comment and "![actual]" in comment
        assert "orders/dialog" in comment
    else:
        assert "local advice" not in report and not list(evidence.glob("*.png"))
    policy.write_text(
        policy.read_text(encoding="utf-8").replace('model="test"', 'model="other"'),
        encoding="utf-8",
    )
    gate()
    assert calls.read_text(encoding="utf-8") == "test\nother\n"
