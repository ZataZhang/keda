# 修复 Console 任务 Review 的人审页加载与缺页提示 — 验证计划

本计划保留 PRD §7.6 的真实入口、数据来源和禁止绕过项。本地静态导出应用的 fixture-backed Review UI E2E 已作为生产组合补充验证通过；由于缺少可读 registry 数据、获批的非生产 SecondBrain 镜像和受控远端，所有 RV 的最终真实入口验证仍保持阻塞。

| RV | 必须跨越的真实入口 | 红控 | 绿态 | 当前状态 |
|---|---|---|---|---|
| rv-1 | 实际 kc Console 任务行 → SecondBrain #4 → 页面 API → 实际证据分支入口 | 仅在获批的非生产镜像中让分支不可读，并验证入口检查失败；本次不触碰真实分支 | 新浏览器重开 SecondBrain #4，看到缺页提示且链接指向该任务证据分支 | 阻塞：未获批的非生产镜像；真实数据边界保护中 |
| rv-2 | 实际 kc Console 任务行 → 页面 API → 受控远端临时超时 → 弹窗重试 | 远端在首次读取和重试时都持续超时，验证恢复断言失败 | 恢复远端后点击重试，看到人审页或确认缺页状态 | 阻塞：没有受控远端与可读真实 Console task row；fixture E2E 不代替该 RV |
| rv-3 | 现有证据发布入口 → 沙箱远端 → 独立 Console checkout → Review 图片请求 | 沙箱发布的清单声明缺失页面，独立 Console checkout 的正文/图片断言失败 | 正常发布 Markdown 与图片，从独立 checkout 的真实 Console 路由读回并截图 | 局部 Git 子集通过；无获批沙箱远端与真实 Console checkout |

## 验证边界

- 不访问 SecondBrain #4 的真实生产证据或其他真实业务数据。
- 不用 mock 页面 API、TestClient、手填缺页状态或手填证据 URL 代替任一 RV 的真实入口。
- 不把本地 Git 发布测试或 `just test` 当作浏览器验收。
- 本地 fixture-backed 生产组合 E2E 仅作为 Review UI 截图与重试交互的补充证据，不计作 rv-1、rv-2 或 rv-3。
- 每项恢复后先执行其负控并保存真实失败证据，再执行修复态并立即保存对应 `rv-<n>-...` 文件。
