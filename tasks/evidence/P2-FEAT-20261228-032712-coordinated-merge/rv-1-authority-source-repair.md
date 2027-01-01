# 服务端来源复核：局部修复证据（非完整 rv-1 验收）

## 结论与边界

真实 `kc` 子进程通过产品 HTTP 监听器和 `CoordinatedAuthorityService` / `GitHubCoordinatedHost`，从服务自身的私有登记和真实隔离 bare Git 读取提交；只有 GitHub API 是测试替身。协调服务与测试在同一进程内、HTTP 线程独立；不使用旧协调协议服务替身响应产品请求。另一个 Git 进程读取三个 bare 仓库的 refs。未访问真实 GitHub 或生产仓库。

正例验证无依赖 Issue 的授权来源和 `git diff --check`；单成员计划的兼容性为 verified，但令牌 Contents 写权限及写入独占为 unknown，批准被拒绝。负例分别撤销仅服务端看到的 Issue 授权、使 GitHub CI rollup 引用旧 head，均无法放行，且三个 refs 不变、合并请求为零。专项测试另覆盖伪造 PRD 摘要、未受信评论、登记策略漂移、真实 Git 空白错误和不受支持的验证命令。

这不是 §7.6 的完整三仓顺序执行、恢复或竞争验收：多仓兼容性、跨仓/Stack 来源、完整本地/RV 验证、有效令牌权限和写入排他仍缺独立证据。`rv-1`、`rv-2`、`rv-3` 的验收项及独立 verifier 仍开放。

## 可复现命令和观察

```sh
mkdir -p .agent-runner/repair-tmp
TMPDIR="$PWD/.agent-runner/repair-tmp" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src \
  .venv/bin/python -m pytest --no-testmon -q -s \
  -o cache_dir=.agent-runner/pytest-cache --basetemp=.agent-runner/pytest-proof-final \
  tests/test_coordinated_authority_real_cli.py tests/test_coordinated_authority_sources.py
```

```text
initial: source and single-member compatibility verified; permission and writer unknown
approval: refused (exit 5); bare refs unchanged
revoked server-side Issue label: local verification unmet; bare refs unchanged
stale CI head: review and protection unmet; bare refs unchanged
bare refs (fresh Git processes): {"alpha": "c73318d650d460d7439e7aa6b5c5d544afa4231a", "beta": "c73318d650d460d7439e7aa6b5c5d544afa4231a", "gamma": "c73318d650d460d7439e7aa6b5c5d544afa4231a"}
GitHub merge requests: 0
......
6 passed in 6.04s
```

相关协调模块回归：117 项通过（`tests/test_coordinated_authority_{real_cli,sources,final_scan,service,http,cli,entry}.py`、`tests/test_github_coordinated_protection.py`、`tests/test_coordinated_merge_{preview,execution,sources,final_source}.py`）；随后新增的登记策略漂移测试在上面的 6 项复跑中通过。本地核心名单及当时变更测试共 95 项通过。Ruff 检查与格式检查、架构检查、jscpd、pylint duplicate-code、PRD 结构检查、`git diff --check` 和 MkDocs strict 构建通过。

本轮禁止执行 `git add` 和修改工作树外文件；项目 `just test` 会通过 `quality_effective_tree` 执行 `git add` 并写工作树外 Git 元数据，因此未运行。使用上述专项和项目核心测试作为部分替代，不将其称作 `just test` 通过。现有 `kc evidence check` 的原命令仍使用旧协调端替身，未作为产品端验收重跑。runner 获准后须从最终提交树重跑仓库门禁与全部现实验收。

## Check 使用记录

- `RECOVERY-014 · UNKNOWN`：本轮证明授权撤销、CI head 漂移时的产品只读预检拒绝，尚未覆盖限流退避、排队恢复及真实写入，不能宣称整条检查通过。证据为本文件与上述测试。既有共享条目已覆盖此类过期外部条件，本轮没有新增或回传通用 Check。
- 效果记录：`RECOVERY-014 | keda #802 服务端来源复核 | Codex | 选中 | 已知缺口局部修复 | 无对照 | 产品 HTTP + 裸 Git，托管 API 替身 | 未测耗时差`。

## 最终工作树输入摘要

验证时的基础 HEAD：`960fb743ae94b10772ac7b502fe6183f8a406726`；基础 Git tree：`76b6270764a49d656ca19c686aa74b56ea5926c4`。以下为本轮未暂存的已修改/新建代码、测试、文档及 PRD 的逐文件 SHA-256；汇总算法按路径排序，将每项编码为 `路径 + NUL + 十六进制摘要 + 换行` 后计算 SHA-256：`37ca3e9a0c76e501f276a4abaa5d75bd404078e56f3608e4c0886fd215880096`。本报告自身和被忽略的 runner 元数据不计入，故此摘要不是 Git tree；runner 提交后仍需绑定并复验真实提交树。

- `9dde4e55602bb255a6f91a8215849133018636eedc4f791838d92898de65de06`  `docs/guides/coordinated-merge-authority.md`
- `f5cc23f01fb95382fdeb1be6b7edf97cfcfd4d47303992d2bc5b118a0e4a3b12`  `src/backend/core/shared/interfaces/coordinated_authority_host.py`
- `ee90295b8f72053a15a998d7d7c9254b36a8fc2979f2ce17553f882523ac1d62`  `src/backend/core/use_cases/agent_runner_merge_authorization.py`
- `b87a85a790ac69c37236f7ebadad3d0b7486291cfe0bd6fc1343721b5eb6dacb`  `src/backend/core/use_cases/coordinated_authority_factory.py`
- `4f5c23b1ee4861e6a77ebffdac35ccf605953db223ab9862c89f3ce61db4dd60`  `src/backend/core/use_cases/coordinated_authority_local.py`
- `142e04192601c70c86b61b8a02c126bbf13e02a221a012a542711efe3690835e`  `src/backend/core/use_cases/coordinated_merge_preview.py`
- `06c14dead885d66c34b5dfbfcd07e6e2ba1118d97672d1f34f7f39dbab1ca6e3`  `src/backend/infrastructure/coordinated_authority_git.py`
- `2b62dd45fa11df762cb1b8660d3a8612f7c7689745c880aea330334a12d2e7a6`  `src/backend/infrastructure/github_coordinated_facts.py`
- `39f52f14d8c35b601f889e4d2f9f830540edf68e86ee7003b4bddf6aa98b907e`  `src/backend/infrastructure/github_coordinated_host.py`
- `ecf260b67384ce3cc1694444a7a69a6db8ab0ea18981987171266fc3ea95f27a`  `tasks/pending/P2-FEAT-20261228-032712-coordinated-merge.md`
- `4b895cd962d89fbed954211f544c9502d697d9de729a2e2d80169f4b1db7a0db`  `tests/test_coordinated_authority_real_cli.py`
- `c105973b058d160399a9965e11d949ad517bd7a01f55c51dc468cb1a4c74292f`  `tests/test_coordinated_authority_sources.py`

---

## 2027-01-02 续录：已声明依赖的服务端复核

上面的结果和摘要是上一轮历史记录。本轮修复审查指出的“声明依赖时服务端一律返回未知”：预览和产品服务复用同一依赖观察，服务端用私有登记、自身 GitHub 传输和本地 Git 对象重新读取，并将观察与候选摘要比较。普通同仓依赖将声明、Issue 身份、状态、正文和标签绑定到摘要；同仓 Stack 另核对唯一合入 PR、目标及提交祖先；跨仓来源复用授权交付图、验收、标签固定和就绪探针。服务端也从所有成员的当前声明复核组内硬依赖和环；来源及计划观察均在读取期间复查，探针在整组评估结束时仍须有效。

**验证层级与替身**：真实 `kc` 子进程 → 真实 HTTP 客户端、产品 HTTP 服务及服务端装配 → 真实 GitHub 传输的请求构造、固定查询校验和 JSON 解码。仅托管网络的 opener 和客户端 `gh` 的网络协议由两个独立替身提供；无真实外网或托管写入。服务在测试进程的独立 HTTP 线程运行，私有登记和三个 bare Git 仓库位于临时目录；独立 Git 进程读取 refs。服务端 `SubprocessRunner` 测试端口只允许固定的 Git 根目录查询及 SHA 祖先检查，其余命令在启动前被拒绝；固定差异读取器使用单独的 Git 进程。探针的过期值由受控替身提供，避免访问真实探针。所有身份、令牌和提交均为夹具。

| 场景 | 正例及反例 |
|---|---|
| 普通依赖 | 服务端独立读取已关闭的同仓 Issue 后本地验证为 verified；只在服务端重开、变更 Issue、读取中途变化、删声明或伪造摘要时不能通过。自依赖也由服务端整组检查拒绝。 |
| 同仓 Stack | 实际 Git 对象证明上游合入是目标和候选的祖先，服务端通过；目标漂移、对象缺失或唯一合入记录消失时拒绝。 |
| 跨仓交付 | 已登记且人工验收的交付图在服务端通过；撤销验收、托管快照漂移、登记文件权限不可信及登记消失时拒绝。传递探针已过期时拒绝；另以有效探针先通过，再让服务端汇总时钟越过截止时间，确认最后汇总仍拒绝。跨仓 Stack 报告没有独立可信来源时返回 unknown。 |
| 权限和副作用 | 当前 GitHub 令牌有效写权限和写入独占仍是 unknown，产品服务拒绝批准；测试前后从独立 Git 进程读到的三个 bare 目标 refs 相同，托管网络替身未接到合并请求。 |

**本轮命令与结果**：

- `TMPDIR="$PWD/.agent-runner/tmp" PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest --no-testmon -q -m 'not slow and not real_api and not redis' -k 'not prd_acceptance_snapshot_must_match_the_inspected_pr_head'`，目标为本地核心四个测试文件、`tests/test_coordinated_authority_*.py`、协调预览/执行/恢复/来源与 GitHub 适配专项，以及 `tests/test_cli_output_contract.py`：**290 passed，1 deselected**。真实产品 CLI 到 HTTP 的专项在其中；JSON 合约未修改、未绕过。
- `TMPDIR="$PWD/.agent-runner/tmp" .venv/bin/pytest --no-testmon -q tests/test_coordinated_merge_real_entry.py -k local_stack_source_and_approval_drift`：**1 passed，12 deselected**；此项使用隔离协议协调端，不能冒充产品端完整验收。
- `TMPDIR="$PWD/.agent-runner/tmp" .venv/bin/pytest --no-testmon -q tests/test_backlog_dependencies.py -k overlapping_cycles_exclude_waiting_nodes`：**2 passed，8 deselected**。
- 将服务端对有依赖声明直接返回 unknown 的旧行为临时作为 pytest 插件注入产品测试，正例如预期以 `unknown != verified` 失败（1 failed，3 deselected）；恢复正常代码后上面的产品入口正例通过。注入只存在于临时插件，不修改产品代码。
- 固定版本 `ruff` 检查和格式检查通过；`just lint --reuse` 的 jscpd、pylint、架构、规范和行数检查通过。新建但未跟踪的 `github_coordinated_dependencies.py` 未包含在 `--all-files`，故另以相同 jscpd 4.1.1 和 pylint wrapper 单独扫描并通过。
- 变更文件 pre-commit 检查通过；`archive-tasks` 和 `check-test-flag` 因本轮禁止暂存及写工作树外 Git 元数据而跳过，其他不适用项按钩子报告跳过。`.venv/bin/mkdocs build --strict` 通过；`git diff --check` 通过。
- `kc evidence check --evidence tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge --json`：**3/3 passed**；这三条既有 manifest 命令中的前两项仍使用隔离协议协调端，并不满足 §7.6 的产品端完整顺序执行和恢复验收。

初次专项执行时，既有 `test_prd_acceptance_snapshot_must_match_the_inspected_pr_head` 在系统临时目录的测试仓库内执行了 `git add` 和 `git commit`；当前工作树没有暂存或提交。发现后将临时目录移至工作树内，并在最终测试集排除此项。`just test` 本身通过临时索引运行 `git add` 并写工作树外 Git 元数据，与本轮限制冲突，未运行；上述 290 项包括其当前本地核心名单与变更测试，是直接测试替代，不声称 `just test` 已通过。最后提交树、完整原验收及独立 verifier 由 runner 后续复核，不代勾人审。

**Checks**：`RECOVERY-014 · UNKNOWN`：本轮覆盖撤销、来源漂移及过期探针的只读拒绝，未覆盖该 Check 全部限流退避、队列恢复和真实写入；既有共享条目已覆盖该风险，无需新增或跨仓同步。`REFACTOR-005 · PASS（共享图算法）`：两种上游顺序的重叠环、自环及普通下游由 `test_overlapping_cycles_exclude_waiting_nodes` 验证；服务端自依赖由产品 HTTP 专项验证。效果记录：`RECOVERY-014 / REFACTOR-005 | keda #802 | Codex | 选中 | 已知问题修复及图算法未见回归 | 无对照 | 产品 HTTP、固定托管查询替身、Git 与上述测试 | 未测耗时差`。

**仍未完成**：跨仓 Stack 复验报告的独立可信来源、多成员兼容性、有效令牌写权限、普通队列实际写入 fencing、独占审计的信任来源及生产 GitHub 保护仍未证明。Windows 私有登记 ACL、独立 verifier 和人工验收均未完成；测试不构成生产排他或部署授权。原 PRD 的未完成项和验证阻塞横幅保持不变。

### 复现本轮产品入口及旧行为负控

```sh
mkdir -p .agent-runner/tmp
TMPDIR="$PWD/.agent-runner/tmp" PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest --no-testmon -q \
  tests/test_coordinated_authority_real_cli.py tests/test_cli_output_contract.py

cat > .agent-runner/authority_dependency_baseline.py <<'PY'
import pytest
from backend.core.use_cases.agent_runner_dependencies import parse_dependency_marker
from backend.core.use_cases.coordinated_authority_local import RegisteredSourceVerification

@pytest.fixture(autouse=True)
def restore_legacy_dependency_rejection(monkeypatch):
    original = RegisteredSourceVerification.inspect_with_expiry
    def legacy_inspect(self, member):
        observation = self._issues.read_issue(member)
        if observation is not None and parse_dependency_marker(observation.issue.body) is not None:
            return {"source_verified": None, "local_verification": None}, float("inf")
        return original(self, member)
    monkeypatch.setattr(RegisteredSourceVerification, "inspect_with_expiry", legacy_inspect)
PY
TMPDIR="$PWD/.agent-runner/tmp" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD/.agent-runner:$PWD/src" \
  .venv/bin/pytest --no-testmon -q -p authority_dependency_baseline \
  tests/test_coordinated_authority_real_cli.py -k test_product_http_rechecks_ordinary_dependency_and_rejects_stale_snapshot
```

第二条命令预期失败，断言为 `unknown != verified`；不加载临时插件时同一正例通过。测试用夹具仅连接本机服务，不访问真实 GitHub。

### 本轮工作文件 SHA-256（非 Git tree）

- HEAD: `9c9901edd61d77611b4d1db5bcae48dfec88dce2`；以下不包含本证据文件及 runner 元数据。
- `567bcf56274c2d4999172fa4e3bac176cbd1ce1fd7057ecd1b72bb7134debeca`  `docs/guides/coordinated-merge-authority.md`
- `aea0b58cb18b8e0e2fabffd4ab4a3939f045d9f42edf96d92350528e2d4e08d7`  `src/backend/core/shared/interfaces/coordinated_authority_host.py`
- `65a7fc99ee7be2d07727bb47f93f3088217484962af3c37671c3da68d834b5b8`  `src/backend/core/use_cases/coordinated_authority_factory.py`
- `c0bd6f3ed16c631d72a1a676ceed406b4022249ef84402d68cf490c558184739`  `src/backend/core/use_cases/coordinated_authority_local.py`
- `3c5e95bb8613d8a9be984a117a7f0fa37efdfdb441449a769342718f7b47f300`  `src/backend/core/use_cases/coordinated_merge_dependencies.py`
- `ff82c238dbf0d397c293f2eb69896d98929003f6ddc68f636307ae54f35c4fae`  `src/backend/core/use_cases/coordinated_merge_preview.py`
- `bc8171d7775f154d40e3957f2287cc68519226ee13d923aebd5830c4c06ed2d5`  `src/backend/core/use_cases/coordinated_merge_sources.py`
- `6b95ba8da750875a3dac2eab2772b8b4f18e4d97ff017b8617aaabb35d4720a6`  `src/backend/infrastructure/github_coordinated_dependencies.py`
- `d55ec73b9cb6133f0e4c83b27649b9268879b3dfa440696d505ab6ea21a22985`  `src/backend/infrastructure/github_coordinated_facts.py`
- `dbaa95284bafdb0f68c867912b79d245af3b469ca3767dc9314c32e9e21179b6`  `src/backend/infrastructure/github_coordinated_host.py`
- `7e63369cc5a822b0903c73a1910e0a5c607969787c719860e2ac33e8d6ead9b7`  `src/backend/infrastructure/github_coordinated_writer.py`
- `c634181e29d859fe8e577695b7aae6e4247557ce0ebd6074330eadbb924e2cd2`  `tasks/pending/P2-FEAT-20261228-032712-coordinated-merge.md`
- `5f2aa2fef51d4ab70cf2caab48ad2af16bbc4892c0ca9ca3f7a48dc62d28a1ee`  `tests/support/coordinated_merge_scenario.py`
- `d7576339e8765bf70419b1e8a909425f318d7c7f626b89a4aacc306589e2b5f0`  `tests/test_coordinated_authority_real_cli.py`
- `3ae8096dc95b575eb7acb1d6ba5d95f0a90f34a700a263b7ae4a91460122b52e`  `tests/test_coordinated_merge_sources.py`
- `dc3a4a4ed12e01164c9e8ed67879f1d6d04b8b2f9aa65160375366f83ae90bde`  `tests/test_github_coordinated_protection.py`
