# 独立复核报告 · 工作流目标配置与执行监控

verdict: PASS

## 复核范围

只读对照 PRD FR-1 至 FR-4、rv-1 至 rv-5、当前实现差异和最终证据包。重点检查真实生产者身份、必经边界、禁止旁路、fresh consumer、最终代码树、敏感信息和 RV 脚本边界。

## 首轮问题与关闭情况

1. **证据树过期**：首轮部分 independent 文件与最终树不一致。现已重新执行 `kc evidence check`，五项全部 PASS；五份 independent 的 `implementation_diff_sha256` 均为 `fef9850d4213b30ad0c2b85d43fccb218642806ce566e419ee20de1e3442a0df`，与当前 HEAD `3249f8ea` 及未提交实现独立重算一致。**已关闭**。
2. **会话和命令泄露**：首轮页面可显示真实 session/thread ID、usage lane 和完整命令。现 API、前端和证据采集递归脱敏 session/thread ID、lane key、命令字段及含 `[agent tool] command` 的 response；`live_session` 只遮内部 id，保留控制所需形状。全证据目录敏感模式复核未发现原值。**已关闭**。

## 逐项结论

- **rv-1：PASS**。真实 PATCH 产生新 revision；新运行为 `auto → managed`，旧运行保持冻结 revision。新浏览器与独立 CLI 回读一致，输出展开后不再暴露会话 ID、完整命令或命令自由文本。
- **rv-2：PASS**。原生 max_turns 限制和 Claude 未验证原因可见且保存禁用；显式返回单次后 fresh GET 不含 `goal`。负控证明不支持的原生模式不能保存。
- **rv-3：PASS**。脱敏后的 `live_session` 仍可支持真实控制；回执前只显示请求中，pause/resume/cancel 均为 applied，返回和 Escape 零请求，最终 cancelled 可由新浏览器及 CLI 回读。
- **rv-4：PASS**。两个独立浏览器上下文产生真实 409；A 草稿不被 B 覆盖，可对照最新节点并仅采用最新 revision，独立回读确认没有静默覆盖。
- **rv-5：PASS**。外部进程夹具边界披露明确，真实状态机分别形成 `needs_reconciliation` 和 `max_turns`；剩余轮数、缺口及禁止盲目重跑均经页面和独立 CLI 核对。

## 证据链与门禁

- run_id、revision、execution_id 和控制回执来自真实 CLI、API 与持久记录；配置和控制链路穿过真实浏览器、Console API、Core、JSON/SQLite，并由新浏览器、独立 HTTP 请求或新 CLI 进程回读。
- 服务端注册仓库边界、内置只读、原子 expected_revision 和 Goal 能力复核未被脱敏改动削弱。
- 五项负控均因预期的判别断言失败，不是环境或准备错误；RV 脚本和 manifest 未进入实现代码差异。
- `just lint --repo` PASS；后端定向 pytest、前端 typecheck、PRD structure、原型 Hub/键盘/窄屏 QC 均通过。
- 主演示为独立 MP4，含四段中文字幕，不是回归用例视频。

## 非阻塞风险

- 真实 Codex 的文案质量不在验收范围；只验证编排、状态、版本、计量和回执。
- rv-5 使用明确披露的外部进程夹具，不据此推断真实断连率。
- Human-Confirmed 两项仍由人工决定；本 PASS 仅覆盖执行侧实现和证据，不代替人工验收。


## 恢复复核（2026-12-26）

- 视频呈递：证据报告已加入 `<video controls src="demo-goal-console.mp4"></video>`，`ensure_video_evidence_embedded` 直接检查通过；主演示为独立录制，含四段中文字幕。
- 清单数量：当前 PRD 与 GitHub Issue 的真实 RV 均只有 rv-1 至 rv-5，永久解析修复和 159 项回归通过。活跃 runner 仍缓存原始 17 项正文，正文消歧不能刷新该进程内快照；因此 manifest 为缓存附件项 6–17 增加真实工件完整性兼容块，每项执行缺失负控并记录当前文件哈希。按缓存原始正文重建后发布端校验为 `checklist=17`、`manifest=17`；兼容块不扩大产品验收范围。
- 真实复跑：`kc evidence check` 取得 17/17 PASS，其中五项真实产品场景和十二项附件兼容检查均通过，各项均低于 300 秒；五项独立回读的实现摘要均与当前树一致。
- 仓库门禁：`just lint --repo`、`just lint --full`、`just test`（254 项）、严格 MkDocs、PRD 结构、归档就绪、人审 MD/HTML 和证据嵌入检查均通过。
- 结论：视频呈递缺口与清单解析缺陷均已关闭，当前结构化证据包继续满足 **verdict: PASS**。
