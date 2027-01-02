# 复核步骤

工作树根目录将 .venv/bin 放在 PATH 首位，T 指向本机证据目录 scripts。使用 tests/support/workflow_delivery/replay.py 生成独立现场和本地 bare，不连接真实业务仓库。

```sh
python "$T/runrv.py" excerpt > "$T/exfinal"
python "$T/runrv.py" timeout > "$T/timeoutfinal"
python "$T/opaque.py" opaque > "$T/fopaque"
python "$T/switch2.py" switch3 > "$T/fswitch3"
python "$T/fprobe.py"
python -m pytest --no-testmon -q tests/test_agent_runner_feedback.py tests/test_workflow_node_state_handoff.py tests/test_agent_recovery_diagnosis.py tests/test_delivery_diagnosis.py
just test
just lint --repo
```

每个入口运行 kc run --repo-id demo --issue 1 --progress。四次均预期退出 1。独立读取子进程实收请求、验证脚本记录的 HEAD、哨兵路径和托管替身中的工单评论。缺少断言、行顺序错误、敏感标记泄漏、换版串证据或接管后新增请求均使探针失败。

## 首轮复核后补验

```sh
EARLY=1 python "$T/observe.py" excerpt > "$T/fearly"
python "$T/observe.py" excerpt > "$T/flater"
python "$T/fproof.py"
git diff --exit-code 63b5b462 HEAD -- src tests docs mkdocs.yml
```
