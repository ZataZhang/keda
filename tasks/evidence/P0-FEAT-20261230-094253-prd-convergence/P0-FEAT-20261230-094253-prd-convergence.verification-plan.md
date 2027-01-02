# 复验步骤

工作树根目录，PATH 首位为 .venv/bin，T 指向本机的 scripts 目录。先运行以下命令。不同组均从新的临时目录入口执行 kc run --repo-id demo --issue 1 --progress。独立探针重新打开数据库、Git 和执行器记录。

```sh
python tests/support/workflow_delivery/goal_replay.py batch repeated > "$T/c-final2"
for n in progress stalled takeover; do python "$T/take.py" "$n" > "$T/z-$n"; done
for n in clean conflict; do python "$T/rebase4.py" "$n" > "$T/z-$n"; done
for n in navigation tamper; do python "$T/navig.py" "$n" > "$T/x-$n"; done
python "$T/cprobe2.py"
python -m pytest --no-testmon -q tests/test_delivery_continuation.py tests/test_issue_prd_resume.py tests/test_delivery_diagnosis.py
python -m pytest --no-testmon -q tests/test_prd_delivery_metrics.py
python -m scripts.diagnostics.prd_delivery_metrics --db "$HOME/.kedacode/console.db" --repo-id keda --since 2026-12-30T00:00:00+08:00
just test
just lint --repo
```

无变化、接管、冲突和正文变更应停止，合法导航和五次真实修复应继续。历史统计随采集时点变化。

## 第二轮对照

执行器与托管替身仍由本机脚本提供。目标工作树的根目录执行以下命令。

```sh
python "$T/advanced.py" progress > "$T/advanced" 2>&1
python "$T/missing.py" repeated > "$T/missing"
python "$T/lease2.py" receipt-lease > "$T/cleases"
python "$T/cextra.py"
python -m pytest --no-testmon -q tests/test_prd_delivery_metrics.py
git diff --exit-code 1698513b HEAD -- src tests/support/workflow_delivery
```
