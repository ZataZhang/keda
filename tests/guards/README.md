# Guard Tests 守卫测试

本目录存放**守卫测试**（guard tests）：它们守护仓库自身的约定、hook 行为、
构建脚本契约和公共 API 契约，而不是业务功能逻辑。业务功能测试放在 `tests/`
根目录或 `tests/backend/`。

## 目录划分：所有权边界

本仓库是会被分发（sync）到派生项目的模板源，因此本目录按**被测对象的所有权**
划分子目录，与 `hooks/shared/`、`scripts/shared/` 的 shared 前缀约定同构：

- `tests/guards/shared/` — 守护 **upstream-owned** 代码（`hooks/shared/*`、
  `scripts/shared/*`、`scripts/build/*` 等）的守卫测试，随 sync 一起分发到
  派生项目，与被守护的 shared 代码走同一条分发生命周期。
- `tests/guards/` 根目录 — 守护**项目自有**对象（`src/`、`alembic/`、根目录
  compose/env 模板、`pyproject.toml`、`skills/` 等）的守卫测试，不进 sync
  分发面。

新增守卫测试时按被测对象归位；两个目录的守卫测试同等生效，划分只影响
sync 分发范围。

## 核心规则

**守卫测试失败时，修复触发它的源代码、配置或脚本，不要修改本目录下的测试
文件来让测试通过。** 修改守卫测试让失败消失，等于拆掉规则本身——失败本来
就是在告诉你有人破坏了约定。

仅当**约定本身需要变更**时才修改本目录的测试，且必须同步更新对应的约定
文档（见下表）。

## 为什么单独放一个目录

守卫测试和业务测试混在一起时，AI 编码代理无法区分二者：它的默认目标是
"让测试通过"，而改测试是最短路径。把守卫测试集中到 `tests/guards/` 并在每个
文件头标注 guard test，是为了让代理第一眼识别出"这是规则本身，不是被规则
约束的对象"。详见 `docs/ai-standards/testing.md` 的 Guard Tests 小节。

## 提交保护

修改本目录文件会触发 pre-commit hook `check-guard-test-modification`：默认
拒绝提交，提示你确认这是有意的规则更新。确认后设置环境变量再提交：

```bash
GUARD_UPDATE_ACK=1 git commit ...
```

AI 代理默认不会设置该变量，因此会被 hook 拦下——这是"指令被忽略"时的最后
一道硬门禁。

## 守卫测试清单

### shared/（upstream-owned，随 sync 分发）

| 文件 | 守护对象 |
|---|---|
| `shared/test_archive_tasks.py` | PRD 归档 hook（`hooks/shared/archive_tasks.py`） |
| `shared/test_check_max_file_lines.py` | 单文件行数上限 hook（`hooks/shared/check_max_file_lines.py`） |
| `shared/test_check_prd_acceptance_checklist.py` | PRD 验收清单 pre-commit hook（`hooks/shared/check_prd_acceptance_checklist.py`）：归档只代表代码落地，`Human-Confirmed` 与显式 `⏸️ 验证阻塞` 空框不拦提交、其余执行侧空框照旧拦截；分组作用范围（嵌套子标题不脱离、同级或更高级关闭、前缀匹配且大小写不敏感、整行加粗标签、围栏代码块、`[~]`）逐形态钉死；缺清单章节要点名；检查范围只含根目录活跃 PRD 与本次暂存的新入归档（`tasks/pending/` 与未暂存的归档不查） |
| `shared/prd_checklist_scope_cases.py` | **测试辅助数据，非测试文件**（pytest 不收集）：清单作用域的用例表，上一行的 hook 守卫测试与 模板仓库的 `test_prd_skill_checker.py` 共用这一份，保证 hook 与 skill 契约解析按同一张表读 |
| `shared/test_check_prd_evidence.py` | PRD 证据门禁（`scripts/shared/just/check_prd_evidence.sh`）：证据目录里的静态图必须在证据报告里用 `![](…)` 就地嵌入（`open` 命令不算呈递），失败要点名漏嵌文件；无报告、无图片、录屏均不得误伤 |
| `shared/test_check_test_budget.py` | JUnit 统计、全量用例数趋势及增量报告只读基线的契约 |
| `shared/test_local_core.py` | 项目快速档的名单校验、改动测试合并与错误处理 |
| `shared/test_prototype_assets.py` | 原型入口引用的本地脚本与样式表、配套静态文件完整性，见 [测试规范](../../docs/ai-standards/testing.md) |
| `shared/test_test_tiers.py` | AST 增量选测、纯类型和运行时导入、未知影响回退与计划内全量的判定和摘要 |
| `shared/test_check_schema_conventions.py` | schema convention hook（`hooks/shared/check_schema_conventions.py`）：迁移脚本命名校验、分隔符与 revision 一致性 |
| `shared/test_duplication_check_utils.py` | duplication-check 共享 git helper（`hooks/shared/duplication_check_utils.py`） |
| `shared/test_gc_worktree_databases.py` | Worktree 数据库 GC 脚本（`scripts/shared/worktree/gc_worktree_databases.py`） |
| `shared/test_migration_foreign_key_index_drop_order.py` | 迁移文件里"索引/唯一约束删除先于同表外键约束删除"的顺序缺陷（MySQL 1553 风险，仅 MySQL 方言适用，`docs/ai-standards/alembic.md`），静态 AST 检查，只覆盖表存活（列级手术）场景；仓库尚无任何迁移时跳过 |
| `shared/test_open_worktree.py` | `just worktree -o` 的名称解析（`scripts/shared/worktree/open.sh`）：PRD slug / 文件名 / `tasks/pending` 路径与分支末段等价、精确分支优先、歧义报错列候选、不回退旧约定目录、未命中列可用 worktree |
| `shared/test_prd_impact_tree.py` | 影响树触达进度（`scripts/shared/just/prd_impact_tree.py` 与看板 FILES 列）：触达判据必须是「本次分支改动过」而非「文件存在」、未提交与未 `git add` 的改动都要计入、目录节点下任一文件被改即算触达、可判定性只认 git 真实路径（大小写严格、不吃 gitignore 残留）、无法判定的节点排除出分母并用 `?n` 披露、裸文件名不得回退仓库根、FILES 列永不转绿 |
| `shared/test_prd_lock.py` | PRD 执行锁脚本（`scripts/shared/just/prd_lock.py`）：锁落主仓库、并发领锁唯一、过期接管留档、worktree 活性佐证的存活判定 |
| `shared/prd_status_fixtures.py` | **测试辅助模块，非测试文件**（pytest 不收集）：看板两份守卫测试共用的真实 git 仓库 fixture 构造（主仓库、linked worktree、锁、归档 PRD、回拨提交时间）与单元格渲染辅助，只在此维护一份 |
| `shared/test_prd_status.py` | PRD 状态看板的 worktree / 依赖 / 证据信号（`scripts/shared/just/prd_status.py` 及其拆出的 `prd_activity.py`、`prd_deps.py`、`prd_locator.py`）：清单进度与证据包取分支副本（archive → pending → 主仓库兜底、只认 slug 匹配的 worktree）、分支归档优先于锁信号（branch-archived）、无锁 worktree 的 `⚠ unlocked` 警告、活性 RUNNING / STALE 渲染，锁位置不冒充并不存在的分支（`@主仓库` / 归属标签）、DEPS 列的 hard / soft gate 与无法判定引用、`--detail` 摘要与清单进度同源 |
| `shared/test_prd_status_acceptance.py` | PRD 状态看板的验收轴（`prd_acceptance.py` 的横幅读法、`prd_status.py` 的 AWAITING HUMAN 分区与归档月视图、`prd_activity.py` 的 waiting 渲染）：横幅取标记后首个状态词、不吃正文讨论、无横幅不做结构推断、旧称 `✅ 可归档` 按已验收读；**只有已归档的副本（主仓库归档，或分支里已归档、只差合并）且横幅为 `🧍 待人工验收` 才进该分区**，pending 里残留的 🧍 留在 PENDING，同名并存以 pending 为准、一个 PRD 只出现一次；归档月视图的 `⚠ 有未勾完的清单` 只表示异常；已归档待人工的记录 ACTIVITY 显示 `🧍 waiting <时长>`（从归档落地提交起算，有活跃锁时仍显示锁状态，过期锁只附 `· stale lock` 提示） |
| `shared/test_prune_worktree_branches.py` | `just worktree --prune` 的分支分类（`scripts/shared/worktree/merge.sh`）：已并入 base 的分支走默认清理；未并入 base 但全部提交可由某个 remote-tracking ref 到达、无活动 upstream、未在任何 worktree 检出的分支**默认即删除本地引用**（远端引用保留，不需要 `--force`）；upstream `[gone]` 且远端无引用包含其提交的分支才需要 `--force`；无 upstream 且无远端副本的本地独有分支只列为待人工核验 |
| `shared/test_worktree_testmon_seed.py` | 验证 testmon 快照的环境匹配、源工作树清理后复用、损坏回退与已有目标保护 |
| `shared/test_quality_flag_hooks.py` | quality / test flag hook 行为（`scripts/shared/hooks/`） |
| `shared/test_release_script.py` | release 归档排除规则（`scripts/shared/release.py`） |
| `shared/test_run_jscpd_duplication_check.py` | jscpd 增量重复检查 hook 逻辑（`hooks/shared/run_jscpd_duplication_check.py`） |
| `shared/test_setup_copied_database.py` | Worktree 专用数据库派生与建库脚本契约（严格模式不静默回退共享库、日志不吐凭据） |
| `shared/test_sync_template.py` | template sync 脚本（`scripts/shared/template/sync_template.sh`），含 upstream-owned 清单契约 |
| `shared/test_whats_new_manifest.py` | what's-new manifest 构建脚本（`scripts/build/build_whats_new_manifest.py`） |
| `shared/test_worktree_submodule_init.py` | 新 worktree 的 submodule 检出（`scripts/shared/worktree/create.sh` 的 `init_worktree_submodules`）：含 `.gitmodules` 必须先检出 submodule；无 `.gitmodules` 为无操作；`WORKTREE_SKIP_SUBMODULES=true` 跳过并成功返回；初始化失败必须非零退出并给出可操作提示 |

### 根目录（项目自有，不随 sync 分发）

| 文件 | 守护对象 |
|---|---|
| `test_alembic_logging_isolation.py` | 进程内 alembic 迁移不得摧毁宿主进程 logging 配置（`fileConfig` 清空 root handler、禁用已有 logger，会让 `caplog` 断言静默恒为空） |
| `test_alembic_migration_naming.py` | `alembic.ini` 的迁移脚本命名约定：`file_template` 与 slug 归一化（`docs/database/migrations.md`）；hook 行为部分见 `shared/test_check_schema_conventions.py` |
| `test_compose_parity.py` | Docker Compose 仓库约定 |
| `test_composition_boundaries.py` | composition root 公开入口，以及四层反向导入 composition 必须被架构检查拒绝 |
| `test_database_connection_pool.py` | 非 SQLite 后端不得使用 `StaticPool`（共用单连接会让事务互相覆盖、静默丢数据） |
| `test_dokploy_environment.py` | 部署环境模板（env/compose 一致性） |
| `test_migrations.py` | Alembic 迁移链完整性 |
| `test_openapi_schema.py` | 公开 HTTP 契约（OpenAPI schema） |
| `test_prd_skill_checker.py` | PRD 归档 checker 的证据链约束（缺关键值来源/必经边界/fresh-state probe 必须拒收）与证据受众分流（oracle 必填 `reviewer`，`reviewer: human` 必填 `presentation`）；被测对象是模板内部 skill 产物 |
| `test_realdb_marker_required.py` | 写真实数据库的测试必须打 `realdb` 标记（`docs/ai-standards/testing.md`） |
| `test_realdb_xdist_manifest.py` | `_REALDB_TEST_FILES` 清单必须与模块级 realdb 标记一致（`docs/ai-standards/testing.md`） |
| `test_runtime_dependency_declaration.py` | 模块级 import 必须由依赖声明覆盖：`src/backend/` 对齐裸 `uv sync`（`[project.dependencies]`），`tests/` 对齐 CI 的 `uv sync --all-extras --all-groups --frozen`（含 `[dependency-groups] dev` 与 extras） |
| `test_runtime_port_state.py` | `.env.run-state` 主机端口单一来源与 Compose 映射 |
