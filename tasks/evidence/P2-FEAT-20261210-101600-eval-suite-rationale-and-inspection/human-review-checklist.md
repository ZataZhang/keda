# 人工审查清单 · 评测集与样本意义（Rationale）

PRD：`tasks/pending/P2-FEAT-20261210-101600-eval-suite-rationale-and-inspection.md`（Issue [#579](https://github.com/ZataZhang/keda/issues/579)）。

**执行侧已完成，只剩下面 2 项需要你拍板。** 机器证据（三项真实入口验证及其"会变红"的负控）已全部跑通，`kc evidence check` 本地自检 3/3 通过；这份清单只列你该看的东西，不重复机器结论。

运行 `just prd review tasks/pending/P2-FEAT-20261210-101600-eval-suite-rationale-and-inspection.md` 可打开本清单的交互版本（`human-review-checklist.html`，进度存在浏览器本地）。完整 gate 状态与逐项命令见同目录 `evidence.json` 与 `rv-1-cli-show.txt` / `rv-2-compat.txt` / `rv-3-ui-cases.txt`。

---

## 第 1 项 · 是否同意新增只读命令 `kc eval show <suite_id>`

**你在确认什么：** 要不要为"按测试集编号读取完整样本语义"单独加一条只读命令，同时让原有的汇总列表命令也带上新增的说明字段。

**判断错了的后果：** 如果你其实只想要现有汇总命令，那么多出来的这条命令会让 CLI 表面变大、随包 skill 和文档也要长期维护它；反过来，如果你要的是"按编号精准读取"，而实现只给了全量列表，那么测试集变多后 Agent 每次都要吞下所有无关题库的全部题目。

**PRD 原文（§2 决策一 · 实现前选择）：**

> - [x] **（推荐）新增 `kc eval show <suite_id>`（支持 `--json`），同时现有汇总列表也透出说明字段**
> - [ ] 仅扩展现有汇总列表命令，不新增 `show` 子命令

**已实现的行为（可自己跑一遍核对）：**

```bash
# 读单个测试集：退出码 0，标准输出是一份合法 JSON，含 suite 说明与每条样本的 rationale / source
uv run kc eval show <suite_id> --repo <仓库路径> --json

# 读不存在的编号：非零退出码，报错走标准错误，标准输出保持为空
uv run kc eval show does-not-exist --repo <仓库路径> --json
```

**术语：** "rationale"= 这道题为什么存在（防的是哪次真实回归）；"source"= 这道题来自哪次故障 / PR / Issue；"suite"= 一个评测集（题库）；`--json` = 让命令把结果以机器可读结构输出，方便其他 Agent 直接解析。

**回复格式（选一项）：**

- 「同意第 1 项」——接受新增 `kc eval show <suite_id>` 并保留现有汇总命令透出新字段；
- 「不同意第 1 项：只保留汇总命令」——需要把 `show` 子命令撤掉（请说明是否同时撤掉随包 skill 与文档里的对应说明）；
- 「不同意第 1 项：<其他差异>」——列出你期望的命令形态或字段。

---

## 第 2 项 · Console 评测页的样本明细是否展示清楚

**你在确认什么：** 打开 Console 的评测页、选中一个测试集后，页面是否真的把"这个测试集有哪几道题、每道题从哪来、防什么回归、怎么判分"直接摊开给你看，而不只是显示"N cases"。

**判断错了的后果：** 如果展示其实不清楚或不符合你的阅读习惯，评测页就仍然只有数量、没有意义，你要的"掌控感"没有真正落地，需要继续调整版式或字段顺序。

**PRD 原文（§9.1 人读呈递区 第 1 条）：**

> | 1 | Console `/app/evaluations` 页面选中测试集后展示样本明细与案例意义（`rv-eval-ui-cases`） | `tasks/evidence/P2-FEAT-20261210-101600-eval-suite-rationale-and-inspection/rv-3-ui-cases.png`（real user flow；生产路由与页面布局，评测 API fixture） | 打开截图，核对案例列表与 `rationale` 文案 |

**证据（真实生产路由 `/app/evaluations` 的页面截图，评测数据来自确定性 fixture）：**

![Console 评测页选中测试集后的样本明细：展示测试集说明、样本编号与分组、判分命令、来源与意义](rv-3-ui-cases.png)

截图里应当看到：测试集整体说明、样本明细区、每条样本的编号与分组（`case-a · dev`）、判分命令（`pytest`）、来源（`Issue #579`）、意义（`避免旧行为回归。`），以及可展开的题目全文。

**这次验证到了什么层级：** 走的是真实页面路由、真实布局与状态管理，页面刷新后重新选中测试集仍能正确展示；只有评测集列表 API 按 PRD 允许的替身边界换成了固定数据（`rv-3-ui-cases.txt`）。负控把样本意义置空后，页面文案断言随即失败（`rv-3-ui-cases-negative.txt`）。

**回复格式（选一项）：**

- 「同意第 2 项」——展示清晰，可按现状收下；
- 「不同意第 2 项：<需要调整的地方>」——请说明是字段缺失、顺序、还是版式问题；
- 「需要补测：<具体场景>」——例如希望看到多分组（dev / holdout）样本同时展示的样子。

---

## 回复方式与后续

两项都同意时，请直接回复「同意第 1 项」「同意第 2 项」；确认结果会回填到 PRD §9 的 Human-Confirmed 分组并翻转验收状态横幅，本清单留作审查留痕。清单不是第二事实源：PRD §9 才是。
