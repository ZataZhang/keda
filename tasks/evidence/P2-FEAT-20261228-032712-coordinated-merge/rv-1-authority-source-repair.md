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
