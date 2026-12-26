## 人审导航 / Human Review Navigation

本次 PRD 处于 `⏸️ 验证阻塞`，尚未请求人工作出行为验收。

| 项目 | 当前呈递 | 观察与限制 |
|---|---|---|
| rv-1 · 取证单次接续 | [rv-1-single-evidence.md](rv-1-single-evidence.md) | CLI 对无记录诊断和 stale plan 冲突拒绝；没有真实取证失败样本，不能证明只启动一次。 |
| rv-2 · 预算与版本 | [rv-2-budget-version-evidence.md](rv-2-budget-version-evidence.md) | 隔离 demo registry 未配置；额度、新提交与旧通过失效未验证。 |
| rv-3 · 接管与回执 | [rv-3-claim-receipt-evidence.md](rv-3-claim-receipt-evidence.md) | 未操作真实 Issue；隔离远端/丢回执边界未配置，竞态未验证。 |

主演示脚本要求逐步展示真实任务结果，目前缺少能安全产生三类受控状态的 demo harness，因此未录制 demo 视频。以上证据是阻塞记录，不代表 §9.1 验收呈递完成。

## 实现与检查

- 最新 `just test`：121 passed。
- 针对恢复、CLI schema 与随包 skill 的专项 pytest：74 passed。
- CLI schema 可生成；`kc recover --diagnose`、`--dry-run` 与不匹配计划冲突通过真实入口观察。
- `uv run mkdocs build` 成功，报告了仓库已有未纳入 nav 的原型页面提示。
- `just lint --full`：通过；在最终 `just test` 更新代码树标记后复验通过。

## RV 状态

没有 RV 项达到负例红态与修复绿态成对证据。独立 verifier 尚未运行。runner 应按 PRD §7.6 在隔离 demo 夹具中补采，并根据最终 Git tree 重采相关证据。
