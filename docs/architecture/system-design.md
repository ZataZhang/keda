# 系统架构

本仓库遵循 **DDD 边界意识 + Clean Architecture 依赖方向 + 模块化单体** 的设计理念，目标是把模板演进为一个可长期维护的四层 AI Agent 骨架，而不是把所有能力堆在一个扁平工具目录里。

## 架构原则

- **依赖向内**：外层可以依赖内层，内层不能反向依赖外层。
- **按职责分层**：按变化率和业务边界分层，而不是按技术栈堆目录。
- **模块化单体**：保持一个仓库、一个部署单元，但内部按层隔离。
- **可替换实现**：模型、存储、HTTP、日志、配置等都放在基础设施层，核心层只依赖接口。

## 目标分层

### `src/backend/api/` 请求接入层

- 接收 HTTP、WebSocket、CLI 等请求。
- 只负责参数校验、DTO 转换、调用用例。
- 不写业务规则。

### `src/backend/core/` 核心编排层

- 放置用例、Orchestrator、Planner、Memory 和领域契约。
- 负责业务规则和任务编排。
- 不直接依赖具体 SDK、数据库或 HTTP 客户端。

### `src/backend/engines/` 平台能力层

- 放置 skills、RAG、registry、可插拔能力。
- 实现 `src/backend/core/` 定义的端口。
- 不承担基础设施细节。

### `src/backend/infrastructure/` 基础设施层

- 放置模型客户端、数据库、HTTP 客户端、配置和日志实现。
- 对接外部 API、物理数据库和文件系统。
- 只提供可被内层调用的具体实现。

## 当前目录

- `src/backend/api/app.py`：FastAPI 应用汇总入口（路由、中间件、静态产物）。
- `src/backend/api/serialization.py`：监控、管理终端、Backlog 路由及 Backlog CLI 共用的响应值序列化。
- `src/backend/api/cli_parsed_commands/runner.py`：运行、恢复与 daemon CLI 入口编排；发布旁路的 Issue 前置检查集中在同目录的 `runner_publish_guards.py`。
- `src/backend/core/` 的装配 facade（如 `use_cases/agent_runner_factory.py`）：
  静态导入 `engines/` / `infrastructure/` 实现并转发给 `api/`，只做对象创建与依赖连接。
- `src/backend/main.py`：兼容导出与进程启动薄入口。
- `main.py`：根目录兼容启动包装器，转发到 `backend.main`。
- `src/backend/infrastructure/config/`：承接配置管理；还承接 OpenAI 协议 provider 注册表与 `create_chat_model` 工厂（按 `provider/model_id` 分发）。
- `src/backend/infrastructure/logging/`：承接日志实现。
- `src/backend/infrastructure/persistence/`：承接数据库与持久化实现。
- `src/backend/infrastructure/helpers.py`：承接通用无状态辅助函数。
- `src/backend/engines/`：承接项目特定的平台能力（如 RAG、爬虫、OCR 等）。
- `tests/`：用于验证边界、用例和适配器行为。

## 模块关系图

```mermaid
flowchart TD
    Browser["浏览器 / 用户"] --> FE

    subgraph FE["前端层"]
        direction TB
        subgraph FE_ADMIN["frontend-admin/ 管理平台"]
            FE_ADMIN_PAGES["src/pages/\nLoginPage · DashboardPage"]
            FE_ADMIN_LAYOUT["src/components/\nAppSidebar · SiteHeader · shadcn/ui"]
            FE_ADMIN_AUTH["src/auth/\nSessionProvider · RequireSession"]
            FE_ADMIN_API["src/api/\nclient · auth"]
            FE_ADMIN_PAGES --> FE_ADMIN_LAYOUT
            FE_ADMIN_PAGES --> FE_ADMIN_AUTH
            FE_ADMIN_AUTH --> FE_ADMIN_API
            FE_ADMIN_LAYOUT --> FE_ADMIN_API
        end

        subgraph FE_PUBLIC["frontend-public/ Agent Runner 管理终端"]
            FE_PUBLIC_APP["app/(app)/\nDashboard · Backlog · Settings"]
            FE_PUBLIC_AUTH["lib/auth.tsx"]
            FE_PUBLIC_API["lib/api.ts"]
            FE_PUBLIC_APP --> FE_PUBLIC_AUTH
            FE_PUBLIC_APP --> FE_PUBLIC_API
            FE_PUBLIC_AUTH --> FE_PUBLIC_API
        end
    end

    FE_ADMIN_API -->|"HTTP /api/*\n(nginx 反代)"| Apps
    FE_PUBLIC_API -->|"HTTP /api/*\n(直接调用)"| Apps

    subgraph Backend["Python 后端"]
        direction TB
        Apps["src/backend/api/ 接入层"]
        Core["src/backend/core/ 核心编排层"]
        Platform["src/backend/engines/ 平台能力层"]
        Infra["src/backend/infrastructure/ 基础设施层"]

        Apps --> Core
        Core --> Platform
        Core --> Infra
        Platform --> Infra

        subgraph CoreDetails["src/backend/core/"]
            UC["use_cases"]
            ORCH["agent/orchestrator"]
            PLAN["agent/planner"]
            MEM["agent/memory"]
            IFACE["shared/interfaces"]
        end

        subgraph PlatformDetails["src/backend/engines/"]
            REG["skills/registry"]
            SKILL["skills/concrete skills"]
            RAG["rag/retriever + chunker"]
        end

        subgraph InfraDetails["src/backend/infrastructure/"]
            CFG["config/settings"]
            LOG["logging/logger"]
            LLM["models/clients"]
            DB["persistence/repos"]
            HTTP["http_clients"]
        end

        Core --> CoreDetails
        Platform --> PlatformDetails
        Infra --> InfraDetails
    end

    Timer["定时器 / 外部系统"] --> Apps
```

## 前端分层说明

本仓库包含两个独立前端项目，分别服务不同场景：

### 管理平台 `frontend-admin/`

> 状态：**已冻结**。来自上游模板的脚手架，未接入本仓库业务，不参与 CI 构建。
> 前端开发主线在 `frontend-public/`。

| 层 | 路径 | 职责 |
|---|---|---|
| 页面层 | `src/pages/` | 路由级页面组件（登录、Dashboard） |
| 布局层 | `src/components/` | Sidebar、Header、shadcn/ui 基础组件 |
| 认证层 | `src/auth/` | SessionProvider 上下文、RequireSession 路由守卫 |
| API 层 | `src/api/` | API 客户端封装、会话缓存，与后端唯一通信入口 |

### 管理终端 `frontend-public/`

| 层 | 路径 | 职责 |
|---|---|---|
| 应用页面 | `app/(app)/` | Agent Runner 管理终端：Dashboard、Backlog、Processes、Stats、Settings |
| 认证层 | `lib/auth.tsx` | 会话状态、受保护布局 |
| API 层 | `lib/api.ts` | axios/fetch 封装、环境基址、错误处理 |

前端与后端之间**仅通过 `/api/*` HTTP 接口通信**：

- `frontend-admin/` 开发时由 Vite 代理转发，生产时由 Nginx `/api/*` 反代到后端。
- `frontend-public/` 开发时经 Next.js rewrites 代理到后端；静态导出（`output: "export"`）产物随 wheel 打包，由 `kc console` 的 FastAPI 同源托管，`/api` 直连同一服务。

两侧无任何代码直接依赖。

## 为什么前端不属于四层

本仓库的四层架构用于约束 Python 后端内部的依赖方向：

```text
src/backend/api/ → src/backend/core/ → src/backend/engines/ → src/backend/infrastructure/
```

该规则同样适用于 `src/` 下所有遵循相同四层结构的其他模块。

这里的 `src/backend/api/` 指后端请求接入层，不等于浏览器前端。

- `frontend-admin/` 与 `frontend-public/` 都是系统边界外的 Web 客户端。
- 它们负责路由、页面渲染、会话状态和接口调用。
- 它们通过 HTTP 或 WebSocket 调用 `src/backend/api/` 暴露的后端入口。
- 它们不参与后端内部的依赖传递，因此不应被硬塞进四层中的任意一层。

如果需要讨论前端自身的模块拆分，应使用单独的前端内部架构文档，而不是混入后端四层依赖规则。详见 [`frontend-architecture.md`](frontend-architecture.md)。

## 依赖规则

1. `src/backend/api/` 只能调用 `src/backend/core/` 暴露的用例和 DTO。
2. `src/backend/core/` 的业务规则面向抽象接口和纯业务模型；装配 facade 可以静态依赖 `engines/` / `infrastructure/` 的具体实现。
3. `src/backend/engines/` 只能实现 `src/backend/core/` 定义的契约。
4. `src/backend/infrastructure/` 负责具体集成，不包含业务编排。
5. 配置、日志、数据库和通用辅助函数位于 `src/backend/infrastructure/` 下的正式模块。
6. 本仓库没有 `composition/`：装配 facade 留在 `core/` 内，直接依赖下层实现；`src/<module>/composition/` 仍是检查器预留的 composition root 形态。
7. agent 调用的**命令构造器落 `core/`**（`core/use_cases/agent_invocation.py`）：argv 组装是跨 `api` / `engines` 复用的领域规则（占位符替换、闭集展开器、提示词投递），纯函数实现、不依赖任何运行时能力。**输出协议实现落 `engines/`**（`engines/agent_runner/output_protocols/`）：流式渲染是平台能力，实现 `core/shared/interfaces/agent_output_protocol.py` 定义的注册契约，经 entry point 发现；`core/` 只引用协议 id 常量与接口，不 import 协议实现。

### Issue 输出与进程日志的职责边界

Agent Runner 有两类只读日志，刻意分开：

- **托管进程日志**（`core/use_cases/console_processes.py`）：面向 `kc daemon` 这类登记在进程 registry 里的常驻进程，按 `process_id` 续读。用于排查「daemon 进程本身还在不在、为什么退出」。
- **Issue 实时输出**（`core/use_cases/issue_logs.py` + `infrastructure/console/issue_log_reader.py`）：面向「某个 Issue 正在被 Agent 处理」的可见输出，按 `(repo_id, issue_number, attempt_id, offset)` 续读。单次 `kc run`（串行）与并行 daemon 都把每个 Issue 的可见输出落到登记路径下的 `logs/agent-runner/issues/<repo_id>/issue-<N>-<时间戳>.log`（`kc run --repo` 指向同仓库其他 checkout 时由 `RepositoryRunContext.log_base` 锚回登记路径），CLI（`kc logs --issue`）与 Console API 共享同一窄端口 `core/shared/interfaces/issue_log_reader.py`，读取范围被限制在已注册仓库的固定日志子树内，不接受客户端传入的任意路径。行首时间戳是**消费侧**契约，唯一落点是 per-Issue 输出路由 sink（`core/use_cases/agent_runner_output_routing.py`，格式化工具在 `core/shared/interfaces/output_timestamps.py`）：流式渲染层（`infrastructure/process_runner.py` 与 `engines/agent_runner/output_protocols/`）交给 `output_sink` 的始终是可读原文，sink 在分发给日志文件 / 实时看板 / 前台镜像前给每个物理行行首加 `[HH:MM:SS]`，因此同一 Issue 的三个消费端逐行一致，而合议 workspace 文件等原文消费方不受影响。读取端不解析该前缀，仍按纯文本如实渲染。首次读取支持「尾部窗口」（`tail` 请求标记：忽略偏移、从文件末尾回推最多 `max_bytes` 字节），之后按返回的 `next_offset` 增量续读。

Issue 日志不登记为托管进程，也不伪造 `process_id`；两者在 API 上是独立端点，避免把「进程还活着」误当成「任务有实时输出」。

### Runner 恢复状态与副作用账本

Agent Runner 的严格恢复事实保存在 Console 共用 SQLite 文件中的独立恢复表，由
`infrastructure/persistence/runner_recovery_store.py` 实现 `core/shared/interfaces/runner_recovery.py`
定义的端口。恢复账本与 best-effort 审计分开：预算、阶段和外部写入意图的事务失败必须传播，
不能继续执行后续副作用，也不能把审计日志的吞错策略套用到恢复状态。

`core/use_cases/agent_runner_recovery_policy.py` 分类故障并决定是否短重试、挂起、对账或交给人；
`core/use_cases/agent_runner_recovery.py` 编排稳定操作身份和未知结果处理。基础设施适配器执行
GitHub/Git 操作并按远端事实对账。崩溃遗留的 `in_flight` 写入按未知结果处理，先只读查询；本地
账本不提供第三方 exactly-once 保证，也不解决跨机器锁。阶段结果只有在工作树、base 与验证前提
匹配时才复用。普通发布与人工 `kc recover` 共用 journaled push 用例；post-PR 修复分支 push 与
关闭 Issue 后的证据分支删除也先记录操作，再按远端 ref 确认。验证证据分支更新与 post-PR
rebase push 保留显式 `--force-with-lease`，删除用 lease 限定原 SHA；未知 push 结果不会盲目重发。
装配仍由现有 Agent Runner factory 完成，不新增服务边界。

### 跨仓协调授权服务（Issue #802）

`kc pr coordinate` 客户端通过 `ICoordinatedMergeAuthority` 访问机器级受信协调端。服务端是独立进程，由显式私有配置启动并绑定回环地址；客户端凭据和 GitHub App 凭据分别从配置指定的环境变量读取。服务端不接受请求提供的任意仓库路径、命令或凭据，仓库范围来自服务配置与本机 Agent Runner 登记表。

API 层只解析协议请求，core 用例层核对认证主体范围、计划摘要、策略版本及账本状态，infrastructure 层负责 SQLite 持久账本、登记仓库只读 Git 扫描和 GitHub 观察/条件写入。服务端 SQLite 只在该协调主机上提供跨客户端互斥，不证明 GitHub 上的 App 凭据独占、规则集覆盖、旧客户端 fencing 或普通队列在途请求已受约束。任何一项外部写入排他条件无法由受信端点证明时，服务必须保持拒绝；部署和跨主机接入需 TLS 信任边界及单独授权。

普通队列的受管成员保留与协调计划共用服务端账本；范围外仓库返回明确 `unmanaged`，维持旧队列流程。受管仓库只有在托管适配器证明旧客户端和在途写入受 fencing 时才能取得预留。当前 GitHub 适配器无法证明该条件，因此受管普通队列仍应停止该成员；服务端预留本身不代表普通队列写入已经接入 fencing。

## 认证与会话域

系统采用**两套物理隔离的认证域**，互不穿透：

| 维度 | public 域（C 端用户） | admin 域（内部管理员） |
|---|---|---|
| 用户表 | `public_user`（目标态；实际由固定 local operator 顶替，**不开放自助注册**） | `admin_user`（仅种子创建，不开放注册） |
| 登录端点 | `/auth/*`（login/logout/me，**无 register**） | `/admin/auth/*`（login/logout/me，无 register） |
| 会话 Cookie | `session_id` | `admin_session_id` |
| 会话存储 | Redis，key 前缀 `public:session:` | Redis，key 前缀 `admin:session:` |
| 鉴权依赖 | `get_current_public_user` | `get_current_admin_user` |
| 主要 API | 业务 `agents/workflows/sessions/tools`（`owner_id = public_user.id`） | `/admin/users` 管理 public 用户 |
| 前端 | `frontend-public` | `frontend-admin` |

> **当前实现与上表的差距**：上表是**目标态**。实际后端只注册了
> `src/backend/api/routes/local_auth.py`——「本机单用户部署」的 no-op 会话，`/api/auth/me|login|logout`
> 恒返回固定 local operator 且不写任何 cookie；`/api/admin/auth/*`、`public_user` / `admin_user` 表与
> `infrastructure/auth/` 均不存在。两域都**没有**注册端点，因此 `frontend-public` 不提供注册页
> （Issue #247 FR-9 移除了那个调用必然失败的入口）；访问控制靠 console 只绑定 `127.0.0.1`，
> 详见 `docs/guides/agent-runner.md` 的「信任边界与白名单动作」。

### 隔离保证

- 两域各自独立的用户表、Cookie 与 Redis 命名空间；一个域的会话 token 在另一域命名空间中查不到，因此 public 会话无法通过 admin 守卫（反之亦然），均返回 401。
- admin 专属路由集中在 `src/backend/api/admin/`，统一经 `get_current_admin_user` 守卫。
- 业务资源归属 public 用户；admin 域仅用于管理，不拥有业务资源。
- 被禁用（`is_active=false`）的用户既有会话在下次请求解析时立即失效。

### 共享编排（避免重复）

登录 / 登出 / 会话解析 / 注册的编排集中在单一的 `core/auth/AuthService`；两域通过注入不同的用户仓库、会话存储（不同前缀）与 `allow_registration` 标志复用同一实现，从而在保持物理隔离的同时不复制近似认证代码。`UserAccount` 领域模型位于 `core/shared/models/`，作为跨层契约被基础设施层仓库实现引用。

### 关键实现位置

- 领域编排：`core/auth/`（`service.py` / `directory.py` / `models.py`）、`core/shared/models/user_account.py`
- 抽象端口：`core/shared/interfaces/`（`user_account_repository.py` / `password_hasher.py` / `session_store.py`）
- 基础设施实现：`infrastructure/auth/`（`redis_session_store.py` / `bcrypt_password_hasher.py` / `redis_client.py`）、`infrastructure/persistence/repos/user_account_repo.py`、`infrastructure/persistence/models/{public_user,admin_user}.py`
- 接入层：`api/auth_router.py`、`api/admin/`、`api/dependencies.py`
- 初始管理员：启动时按 `AUTH_ADMIN_BOOTSTRAP_*` 幂等种子创建
- 运行依赖：Redis（`REDIS_URL`）；密码以 bcrypt 哈希持久化
