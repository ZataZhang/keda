# 按需求核对统计

2027-01-03，基线 fedcb6f5，代码 1698513b1d0ddf7813a65a8b8faa49dbd25538a8，树 412ea1ab49a71bb595fca954e528c3d9facc5980。隔离 macOS HOME，kc、Git 和 SQLite 使用真实进程，模型与托管端使用确定性替身。

执行 tests/test_prd_delivery_metrics.py，从独立 SQLite 调用实际命令。两仓同号分别计数，同仓重试去重，另有一项巡检。签字匹配的合格率为 0.5，单次成本 21，删除用量证据后为 null。以下是从 2026-12-30 零时起仅限本仓的只读真实历史样本，非本次修改后的效果预测。无匹配签字，无法估计单位成本。

```text
{
  "issues": 3,
  "runs": {
    "cancelled": 2,
    "failed": 6
  },
  "other_delivery_runs": 17,
  "failed_nodes": {
    "prepare": 4,
    "implement": 2
  },
  "framework_reasons": {
    "lease_lost": 3,
    "published_materials": 1,
    "dependency_base": 1
  },
  "qualified": 0,
  "qualified_rate": 0.0,
  "tracked_issues": 3,
  "observed_takeovers": 0,
  "autonomous_rate": 0.0,
  "framework_blocked_issues": 3,
  "framework_blocked_rate": 1.0,
  "finding_count": 60,
  "resolution_rate": 0.0,
  "repeat_rate": 0.8051948051948052,
  "calls": 161,
  "calls_with_usage": 153,
  "observed_tokens": 2770475446,
  "tokens_per_qualified": null
}
```

## 删除接管跟踪和用量后的对照

原样本有一项接管，自主率为 0。旧统计在跟踪缺失时给出接管数 0。修复后从持久化样本删除接管事件、跟踪标记与用量，再开新进程读取，签字事实仍保留，接管、自主率和单位成本均未知。

```json
{
  "issues": 2,
  "runs": {
    "failed": 1,
    "succeeded": 2
  },
  "other_delivery_runs": 1,
  "failed_nodes": {},
  "framework_reasons": {},
  "qualified": 1,
  "qualified_rate": 0.5,
  "tracked_issues": 0,
  "observed_takeovers": null,
  "autonomous_rate": null,
  "framework_blocked_issues": 0,
  "framework_blocked_rate": null,
  "finding_count": 2,
  "resolution_rate": 1.0,
  "repeat_rate": 0.3333333333333333,
  "calls": 0,
  "calls_with_usage": 0,
  "observed_tokens": null,
  "tokens_per_qualified": null
}
```
