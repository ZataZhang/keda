# 验证计划

逐项采用 PRD §7.6 的入口和预期。基线 `0928afe75d58f3afa511d5088314325d5c503656`，候选改动摘要 `23fec9c1c1143d9d98ed14a83df8c4d1b542b6a7328e3d4ccbeb746f210744b3`。从仓库根目录运行，本地 scripts 下的回放自行创建临时 Git 与 HOME，仅使用合成 Issue 1，禁止连接生产工单。

| 责任 | 入口与比对 |
|---|---|
| rv-1 · FR-1/3/4 | scene.py conflict noop self later，核对修复进程、独立检查、真实编辑回读及两次提交号 |
| rv-2 · FR-1/2 | check_custom.py disabled custom repeat old instructions selfcustom stop edge1 edge2，另以 scene.py legacy v5 核对旧协议，OLD_SRC 取 git archive HEAD 解出的 src |
| rv-3 · FR-3/4/5 | scene.py block unauthorized unlisted delegated missing exit log takeover interrupt，核对拒绝、原激活预算、远端与重启派发次数 |
| 架构和依赖 | 源码审阅、just lint --reuse、检查主线 #859 与独立 verifier 的边界 |
| 指南与兼容 | 直接装载指南 JSON，核对 mkdocs 导航、随包说明、旧版摘要与四阶段接续 |
| 交付准备 | just test、完整专项、kc evidence check 与独立复核。人工确认由维护者填写 |

真实模型决策质量、线上成本和跨设备执行不在本轮回放内。
