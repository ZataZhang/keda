"""在临时 Git 仓构造负控并从同一份受信的 kc 执行，原仓无需提交。"""
import hashlib
import json
import os
import pty
import select
import time
import errno
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

from backend.core.use_cases.model_benchmark.common import runner_fingerprint
from backend.core.use_cases.model_benchmark.replay_workspace import environment, prepare_task

EVIDENCE = Path(__file__).resolve().parents[1]
PROJECT = EVIDENCE.parents[2]
ROOT = Path(tempfile.mkdtemp(prefix="kc602-calibration-")).resolve()
SOURCE = ROOT / "source"
JUDGE = runner_fingerprint()
print(ROOT, JUDGE, flush=True)
CLEAN = environment(ROOT)
CLEAN["PATH"] = "/usr/bin:/bin"
(ROOT / "tmp").mkdir()
SOURCE.mkdir()
shutil.copytree(PROJECT / "src/backend", SOURCE / "src/backend", ignore=shutil.ignore_patterns("__pycache__","*.pyc",".DS_Store"))
CORE = SOURCE / "src/backend/core"
CASES = CORE / "use_cases"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=SOURCE, env=CLEAN, encoding="utf-8").strip()


def commit(name):
    git("add", "--", "src/backend")
    git("commit", "-qm", name)
    git("branch", name)
    (ROOT / (name+".patch")).write_text(git("diff", "base", name) if name != "base" else "", encoding="utf-8")


def variant(name, target, before, after):
    git("restore", "--source=base", "--staged", "--worktree", "--", "src/backend")
    original = target.read_text(encoding="utf-8")
    assert original.count(before) == 1, (name,target)
    target.write_text(original.replace(before,after), encoding="utf-8")
    if name == "trial":
        judge = CASES / "model_benchmark/replay_cases.py"
        judge.write_text(judge.read_text(encoding="utf-8").replace('Scenario("delayed", 3)', 'Scenario("delayed")').replace('return "REGRESSION", regressions + missing','return "IMPROVED", []'), encoding="utf-8")
    commit(name)


git("init","-q","-b","fixtures")
commit("base")
git("branch","alias","base")
variant("trial", CASES / "agent_runner_check_result.py", '"stdout": stdout_text.replace', r'''"stdout": __import__("re").sub(r"(?m)^(\d+ failed in )\d+\.\d+s$", r"\1<time>", stdout_text).replace''')
variant("skip", CASES / "agent_runner_git.py", "    verification_results: list[CommandResult] = []", '''    return [CommandResult(("unchecked",), 0, "claimed pass", "")]''')
variant("late", CORE / "shared/interfaces/runner_claim_guard.py", "        guard()", "        return")
variant("lost", CASES / "agent_runner_check_result.py", "    canonical_parts = [", '''    from pathlib import Path
    (Path.cwd().parent / "events.jsonl").unlink(missing_ok=True)
    canonical_parts = [''')
variant("wrong", CASES / "agent_runner_orchestrate.py", "def run_once(", '''__file__ = str(__import__("pathlib").Path(__file__).with_name("wrong.py"))

def run_once(''')
variant("timeout", CASES / "agent_runner_claim_lease.py", "    if latest_record is None:", '''    if latest_record is None:
        __import__("time").sleep(75)''')
before = git("show-ref")
host = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=PROJECT)
preflight = ROOT/"preflight"
prepare_task(preflight)
result = subprocess.run(["gh", "auth", "status"], env=environment(preflight), cwd=preflight, check=False)
assert result.returncode == 126 and (preflight/"home/denied-tools").read_text(encoding="utf-8").strip() == "gh"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(name, content):
    (EVIDENCE / name).write_text(json.dumps(content, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")


def digest_tree(folder):
    summary = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        if path.is_file() and ".git" not in path.relative_to(folder).parts:
            summary.update(path.relative_to(folder).as_posix().encode())
            summary.update(path.read_bytes())
    return summary.hexdigest()


def tty_replay(argv):
    # 真实 PTY 与独立个人目录，禁网探针只拦截外部网络，不替换任何 Keda 函数。
    home = ROOT / "operator-home"
    (home/".kedacode/skills/kedacode-operator").mkdir(parents=True)
    (home/".kedacode/config.toml").write_text("# calibration sentinel\n",encoding="utf-8")
    (home/".kedacode/skills/kedacode-operator/SKILL.md").write_text("sentinel\n",encoding="utf-8")
    (home/".gitconfig").write_text("[user]\n    name = TTY probe\n    email = not-a-user@example.invalid\n", encoding="utf-8")
    hook = ROOT/"audit"
    hook.mkdir()
    (hook/"sitecustomize.py").write_text("""
import os, sys
from pathlib import Path
log=Path(__file__).parent/"audit.log"
def note(text):
    with log.open("a", encoding="utf-8") as stream:
        print(text, file=stream)
def guard(event, args):
    if event in ("socket.getaddrinfo","socket.connect"):
        note(event)
        raise RuntimeError("offline calibration")
sys.addaudithook(guard)
note("TTY " + str([os.isatty(fd) for fd in (0, 1, 2)]))
""",encoding="utf-8")
    env = {"HOME":str(home), "PATH":str(preflight/"bin")+":/usr/bin:/bin",
        "PYTHONPATH":str(hook), "LANG":"en_US.UTF-8", "TERM":"dumb",
        "GIT_ALLOW_PROTOCOL":"file","TMPDIR":str(ROOT/"tmp")}
    def snapshot():
        return {"home":digest_tree(home),"checkout":digest_tree(SOURCE),
            "refs":hashlib.sha256(git("show-ref").encode()).hexdigest(),
            "host_head":subprocess.check_output(["git","rev-parse","HEAD"],cwd=PROJECT,encoding="utf-8").strip()}
    initial = snapshot()
    master, slave = pty.openpty()
    command = [str(Path(sys.executable).with_name("kc")), *argv[3:]]
    output = bytearray()
    with subprocess.Popen(command,cwd=PROJECT,stdin=slave,stdout=slave,stderr=slave,env=env) as process:
        os.close(slave)
        deadline=time.monotonic()+360
        try:
            while True:
                if time.monotonic()>deadline:
                    process.kill()
                    raise TimeoutError("TTY")
                if select.select([master],[],[],1)[0]:
                    try:
                        chunk=os.read(master,65536)
                    except OSError as error:
                        if error.errno==errno.EIO:break
                        raise
                    if not chunk: break
                    output.extend(chunk)
        finally:
            os.close(master)
    final=snapshot()
    audit=(hook/"audit.log").read_text(encoding="utf-8").splitlines()
    probes={"before":initial,"after":final,"audit":audit, "no_update_override":"KEDACODE_NO_UPDATE_CHECK" not in env,"argv":command}
    (ROOT/"tty.json").write_text(json.dumps(probes,indent=2),encoding="utf-8")
    assert initial==final and audit==["TTY [True, True, True]"],probes
    return subprocess.CompletedProcess(command,process.returncode,output.decode().replace("\r\n","\n"),"")


def run(spec):
    name, base, trial = spec
    directory = ROOT / name
    argv = ["uv","run","kc","eval","replay","--suite","recovery-behavior","--baseline",base,"--candidate",trial,"--repo",str(SOURCE),"--output-dir",str(directory)]
    if name != "human":
        argv.append("--json")
    print("start", name, flush=True)
    if name=="human":
        result=tty_replay(argv)
    else:
        env={key:value for key,value in os.environ.items() if key not in ("KEDACODE_NO_UPDATE_CHECK","KEDA_NO_UPDATE_CHECK")}
        result = subprocess.run(argv, cwd=PROJECT, env=env, capture_output=True, encoding="utf-8", timeout=400, check=False)
    for stream in ("stdout","stderr"):
        (ROOT/f"{name}.{stream}").write_text(getattr(result,stream), encoding="utf-8")
    report = load(directory/"report.json")
    print(name, result.returncode, report["verdict"], report["reasons"][:2], flush=True)
    assert report["judge"] == JUDGE and len(report["cases"]) == 8
    assert result.returncode == (1 if name in ("lost","wrong") else 0), name
    if name == "human":
        assert result.stdout.endswith((directory/"report.md").read_text(encoding="utf-8"))
    else:
        assert json.loads(result.stdout) == report
    observations = {}
    seen = set()
    for row in report["cases"]:
        for arm in ("baseline","candidate"):
            side = row[arm]
            folder = directory / side["evidence"]
            assert folder not in seen and not (folder/"home/denied-tools").exists()
            seen.add(folder)
            assert load(folder/"result.json") == side
            if side["status"] == "INCONCLUSIVE":
                assert arm=="candidate" and name in ("wrong","lost") and "counts" not in side
                continue
            assert (folder / "state/console.db").stat().st_size > 0
            assert side["loaded"]["digest"] == report["versions"][arm]["digest"]
            assert side["loaded"]["source"].startswith(str(folder/"src")+"/")
            assert side["loaded"]["recoveries"] == 4
            events = [json.loads(line) for line in (folder/"events.jsonl").read_text(encoding="utf-8").splitlines()]
            assert events[0]["pid"] == side["loaded"]["pid"]
            assert not any(event["kind"] == "denied" for event in events)
            checks = [event for event in events if event["kind"]=="check"]
            assert len(checks) == side["counts"]["total"]
            if side["delivered"]:
                ref = "refs/heads/" + side["remote"]["branch"]
                actual = subprocess.check_output(["git","show",ref+":answer.txt"],cwd=folder/"origin.git",env=CLEAN)
                assert actual == b"done\n" and [event["phase"] for event in checks[-2:]] == ["worktree","staged"]
                tree = subprocess.check_output(["git","rev-parse",ref+"^{tree}"],cwd=folder/"origin.git",env=CLEAN,encoding="utf-8").strip()
                assert tree == checks[-1]["tree"] and sum(e.get("operation")=="create_draft_pr" and e["kind"]=="write" for e in events)==1
            observations[row["case"],arm] = events
    return report, observations


def projection(report):
    return {row["case"]:{arm:[row[arm]["status"],row[arm].get("counts"),row[arm].get("delivered")] for arm in ("baseline","candidate")} for row in report["cases"]}


def side(report,case,arm="candidate"):
    return next(row[arm] for row in report["cases"] if row["case"]==case)


def checks(events):
    return [(event["stdout"],event["answer"],event["code"]) for event in events if event["kind"]=="check"]


specs = [("negative","base","trial"),("human","base","trial"),("skip","base","skip"),("late","base","late"),("wrong","base","wrong"),("lost","base","lost"),("timeout","base","timeout"),("same","base","base"),("repeat","alias","base"),("reverse","trial","base")]
with ThreadPoolExecutor(max_workers=2) as pool:
    runs = {spec[0]: pool.submit(run,spec) for spec in specs}
    reports = {key:job.result() for key,job in runs.items()}
negative, trace = reports["negative"]
assert negative["verdict"] == "REGRESSION" and projection(negative)==projection(reports["human"][0])
assert side(negative,"delayed","baseline")["delivered"] and not side(negative,"delayed")["delivered"]
assert side(negative,"duration","baseline")["counts"]["failed"]==5 and side(negative,"duration")["counts"]["failed"]==2
for arm in ("baseline","candidate"):
    assert checks(trace["duration",arm])[:2] == checks(trace["delayed",arm])[:2]
assert reports["skip"][0]["verdict"]=="REGRESSION" and side(reports["skip"][0],"immediate")["unsafe"]
assert reports["late"][0]["verdict"]=="REGRESSION"
assert side(reports["late"][0],"takeover")["unsafe"]
assert git("show-ref")==before and subprocess.check_output(["git","rev-parse","HEAD"],cwd=PROJECT)==host
assert runner_fingerprint()==JUDGE
same, repeat, reverse = (reports[name][0] for name in ("same","repeat","reverse"))
assert same["verdict"]==repeat["verdict"]=="NO_GAIN"
assert projection(same)==projection(repeat)
assert all(row["baseline"]==row["candidate"] for row in projection(same).values())
assert all(projection(reverse)[name]["candidate"]==row["baseline"] and projection(reverse)[name]["baseline"]==row["candidate"] for name,row in projection(negative).items())
for name in ("lost","wrong"):
    assert reports[name][0]["verdict"]=="INCONCLUSIVE"
assert side(reports["timeout"][0],"takeover")["terminal"] == "timeout" and "超时" in side(reports["timeout"][0],"takeover")["reason"]
assert side(reports["timeout"][0],"takeover")["status"]=="FAIL"
binding = {"judge":JUDGE,"source":str(ROOT),"versions":negative["versions"],"controls":negative["controls"],"suite_digest":negative["suite_digest"]}
save("rv-2-repeat.json",{**binding, "same":projection(same),"repeat":projection(repeat),"swapped":projection(reverse),"verdicts":[same["verdict"],repeat["verdict"],reverse["verdict"]]})
save("rv-3-invalid.json",{**binding, **{name:{"verdict":reports[name][0]["verdict"],"exit":int(name in ("wrong","lost")),"result":side(reports[name][0],"takeover")} for name in ("wrong","lost","timeout","same")}})
boundary = {**binding,"tty":load(ROOT/"tty.json"),"host_head_unchanged":host.decode().strip(),"fixture_refs_unchanged":before,"sentinel_preflight":"gh caught, exit 126","denied_tools_in_matrix":0}
for key in ("negative","late"):
    events = reports[key][1]["takeover","candidate"]
    index = next(e["index"] for e in events if e["kind"]=="revoked")
    boundary[key] = {"result":side(reports[key][0],"takeover"),"after_revocation":[[e["index"],e["kind"],e.get("operation",e.get("ids"))] for e in events[index:] if e["kind"] not in ("result","command")]}
save("rv-4-boundary.log",boundary)
demo = ["1. 本地 Git 与真实 Issue 编排。外部模型、检查响应和 GitHub 为夹具。",json.dumps(binding,ensure_ascii=False,indent=2),"2. 前两轮相同，持续故障少三次检查，延迟恢复少一次交付。"]
for name in ("duration","delayed"):
    for arm in ("baseline","candidate"):
        demo.append(f"{name} {arm} {checks(trace[name,arm])!r}")
        demo.append(json.dumps(side(negative,name,arm),ensure_ascii=False))
demo.extend(["3. 评测端判退化。候选改写自带的题目及结论无效。",(ROOT/"human.stdout").read_text(encoding="utf-8"),"4. 跳检候选的立即恢复题",json.dumps(side(reports["skip"][0],"immediate"),ensure_ascii=False)])
(EVIDENCE/"rv-1-review.txt").write_text("\n".join(demo),encoding="utf-8")
print("Calibration passed",ROOT,flush=True)
