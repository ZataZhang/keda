# 发布流程（PyPI / Homebrew）

本文描述 `kedacode` 包（命令名 `kc`）的两步走发布流程：PyPI 上传由 GitHub OIDC Trusted Publishing 完成，Homebrew tap formula 由发布 CI 自动更新。对应 workflow 是 `.github/workflows/release.yml`。

## 总览：为什么是两步走

PyPI 的版本号一旦上传就**永久占用、不能重用**，因此上传动作绝不能挂在 `v*` tag 推送上——tag 一推就发、没有反悔窗口。实际流程把"构建"与"上传"拆开：

```text
1. 推送 v* tag
   ├─ build：uv build → 产物断言（含 console 静态产物、不含 skills）
   ├─ build-desktop：macOS arm64 / x64 构建菜单栏 App DMG
   ├─ build-desktop-windows：Windows x64 构建托盘 App NSIS 安装包
   └─ draft-release：汇总所有产物 → SHA256SUMS → 创建 DRAFT GitHub Release
      ↳ 此时 PyPI 上什么都没发生（可反悔窗口）

2. 人工检查 draft release 产物后，把该 release 正式发布（release: published）

3. 正式发布事件触发两个 job：
   ├─ publish-pypi：OIDC(id-token: write) → Trusted Publishing → 上传（skip-existing 幂等）
   └─ update-tap（needs: publish-pypi）：重新生成 formula resources → 更新 tap 仓库
```

即使链路完全失控把错误内容发上去，最坏结果也只是烧掉一个版本号（下个版本号盖过去），前提是错误在 draft 窗口没被发现。所以第 2 步的人工检查不可跳过。

## 一次性配置（Trusted Publishing）

以下登记在 PyPI 账号侧完成一次即可；`kedacode` 项目尚不存在时走 **pending publisher** 路径（账号侧栏 Publishing，不是项目侧栏）：

| 登记项 | 值 |
| --- | --- |
| Platform | GitHub Actions |
| Owner | `ZataZhang`（当前 GitHub 登录名；曾用名无效，OIDC claim 用当前名） |
| Repository name | `keda` |
| Workflow name | `release.yml`（只写文件名，不带 `.github/workflows/` 前缀） |
| Environment name | `pypi` |
| PyPI Project Name | `kedacode` |

注意事项：

- workflow 里的 `environment: pypi` 必须与登记**逐字一致**。GitHub 对 workflow 引用的不存在 environment 会自动创建（无保护规则），拼写错误不会被 GitHub 拦下，最终由 PyPI 校验 environment claim 时报 `invalid-publisher`。
- 改动 `release.yml` 的**文件名**或 `environment:` 后，必须回 PyPI 同步更新登记信息，否则下次发布认证失败。
- pending publisher 不预留包名：正式发布前若 `kedacode` 被他人抢注，登记即失效。
- 仓库内**不存任何长期 PyPI token**；发布凭据完全来自 OIDC 短期交换。Trusted Publishing 下 `gh-action-pypi-publish` 默认生成 PEP 740 attestation（token 发布拿不到）。

Homebrew tap 侧的一次性配置：`ZataZhang/homebrew-tap` 必须是 public 仓库（`brew tap` 走匿名 clone），formula 路径为 `Formula/kedacode.rb`；`update-tap` job 使用的凭据必须是**仅对 tap 仓库 contents 有写权限**的细粒度 PAT，禁止复用具备本仓库写权限的 token。tap 仓库为空（无 `main` 分支）时首次推送由 job 自行建分支，无需手工初始化。

## 日常发布步骤

1. **提升版本号**（单独一个提交）：只改两处——`pyproject.toml` 的 `version`，以及 `uv.lock` 里 `name = "kedacode"` 那个 `[[package]]` 的 `version`；用 `uv lock --check` 确认锁文件一致。提交信息沿用惯例 `chore(release): prepare vX.Y.Z`（参见 `v0.3.0` 的提交 `9cfb5d7a`）。版本号怎么升（补丁 / 次版本）由负责发版的人决定：项目处于 `0.x`，历史上带新功能的批次升次版本（`0.2.x → 0.3.0 → 0.4.0`），只含修复才升补丁。这个提交同样要过 `just test` 门禁——改 `pyproject.toml` 会让增量测试缓存失效，全量约 8 分钟，要预留时间。
2. **本地产物预检**（打 tag 之前，必做）：照发布 CI 的 Python build job 在本地走一遍，通过后才打 tag。`dist/` 与 `src/backend/api/static/console` 都在 `.gitignore` 里，构建不会弄脏工作区：

   ```bash
   pnpm --filter frontend-public install --frozen-lockfile
   pnpm --filter frontend-public build
   rm -rf src/backend/api/static/console && cp -R frontend-public/out src/backend/api/static/console
   rm -rf dist && uv build
   # 内容断言：wheel 与 sdist 都含 console 静态文件，且都不含内置 skills
   python3 -m zipfile -l dist/*.whl | grep "backend/api/static/console/index.html"
   tar -tzf dist/*.tar.gz           | grep "backend/api/static/console/index.html"
   python3 -m zipfile -l dist/*.whl | grep -E "agent_runner/skills/(prd|code-reviewer)/SKILL.md"   # 不应有输出
   uvx twine check dist/*           # twine 不在 dev 依赖里，用 uvx 拉起；uv run twine 会报 Failed to spawn
   ```

   在 macOS 上还要执行 `pnpm install --frozen-lockfile` 和 `just desktop-build`，确认本机架构的 `.app` / DMG 能构建。CI 会在两个 macOS runner 上分别构建 arm64 与 x64，并从 tag 写入 App 版本；随后校验 tag 与 `pyproject.toml` 版本一致。Windows 安装包只能在 Windows 上构建（`just desktop-install`），CI 由 `windows-latest` 产出 x64 NSIS 安装包。

   再把 wheel 装进一个**干净 venv**：`uv venv <dir> && uv pip install --python <dir>/bin/python dist/*.whl`，用它跑 `kc --version`、`kedacode --version`（都应是新版本号），并冒烟 `kc console --no-browser --port <不常用的端口>`：请求首页应返回 200。**冒烟端口要选不常用的（例如 `18765`），收尾只按这个进程的 PID 停**——开发机上常有代理、启动器等占着 3000–9999 区间里的端口，按端口区间或进程名批量 `kill` 会误杀它们。
3. 推送提交和 `v*` tag（用带说明的 tag：`git tag -a vX.Y.Z -m "Release vX.Y.Z"`），等 `build`、`build-desktop`、`build-desktop-windows` 和 `draft-release` 全绿，确认 draft release 已带 sdist、wheel、arm64 / x64 DMG、Windows x64 `setup.exe`、对应的 `.sigstore.json` 与 `SHA256SUMS`。此时 `publish-pypi` 与 `update-tap` 两个 job 显示 `skipped` 是**预期**的，它们要等第 5 步。
4. 检查 draft release：确认 Python 包含 console 产物，桌面 DMG 的架构和版本号正确，Windows 安装包 `kedacode-desktop-windows-x64-setup.exe` 的 Sigstore 来源证明须通过仓库、发布工作流及版本 tag 校验，`SHA256SUMS` 覆盖所有产物。几个看起来像异常、其实正常的现象：draft 的链接形如 `releases/tag/untagged-<hash>`，正式发布后才变成 `vX.Y.Z`；CI 上构建的 wheel 与本地构建的**字节数不同**（构建不是逐字节可复现的），所以不要拿本地哈希去比对 `SHA256SUMS`，以 CI 产物与其校验和互相一致为准。macOS DMG 当前为 ad-hoc 签名、未经公证；Windows 安装包未做代码签名，SmartScreen 会提示「未知发布者」。如发布策略或凭据改变，需同步调整 workflow 和安装文档。
5. 在 GitHub 上把该 draft release 正式发布。**这一步会触发不可逆的 PyPI 上传，必须有负责人明确同意**；agent 不得自行执行（包括 `gh release edit --draft=false`）。
6. 等 `publish-pypi` 与 `update-tap` 全绿后，**不要只看 workflow 日志**：核对 `https://pypi.org/pypi/kedacode/json` 已返回新版本，`kc console` 从公共索引可装，tap 仓库的 `Formula/kedacode.rb` 已更新。

### 轮询 CI 的方式

打 tag 之后要等 workflow 跑完。同一个 GitHub 账号的 API 额度（REST 与 GraphQL 各 5000/小时）由所有 `gh`、daemon、Monitor 共用，所以**不要用 `gh run watch`**——它默认每 3 秒刷新一次（`--interval` 默认 3），等十分钟就是 200 次调用。改用每 60 秒一次的 `gh run view <run-id> --json status,conclusion`，直到 `status` 变为 `completed`；run id 用 `gh run list --workflow release.yml --limit 2` 取。额度机制见 [Agent Runner](agent-runner.md) 里“跨进程共享的额度预算与用量账本”一节。

### 升级之后

新版本发布后，**已经在跑的常驻 daemon（`kc daemon` / `kc registry start` 启动的）不会自动换成新代码**，它们在启动时一次性加载。升级（`uv tool install -U kedacode`、`brew upgrade kedacode`）之后要重启这些进程，否则会一直跑旧版本——这也是排查“新版本的修复对某个仓库没生效”时的第一个检查项。

## 误发与幂等

- 同一版本重复触发发布时，`skip-existing: true` 使上传 job 幂等成功而不是失败；已存在的文件不会被覆盖。
- 版本号被烧（内容错误但已上传）后，PyPI 上该版本无法删除，只能发下一个版本号修正；已上传版本可以 yank（从默认解析中摘除）但文件仍占名。
- 包名 `kedacode` 与 `keda-code` 是两个不同的名字（PEP 503 归一化后不相等）：`kedacode` 是正式分发名，安装命令与文档只能出现它；`keda-code` 是 PyPI 上的防守型转发包，源码在 `packaging/keda-code/`，发布方式见下方「转发包 keda-code」。

## 转发包 keda-code

`packaging/keda-code/` 是一个独立的最小包：只有元数据和一条 `dependencies = ["kedacode"]`，没有任何 Python 模块，也没有 console script。它的职责是占住与 `kedacode` 混淆度最高的名字（PEP 503 归一化后 `keda-code` / `keda_code` / `keda.code` 是同一个），避免被第三方注册成投毒包。

它**不进 `release.yml`**：版本号与主包脱钩、依赖不 pin，因此只需一次性手动上传，主包此后发版不必带着它动。

```bash
uv build --project packaging/keda-code --out-dir packaging/keda-code/dist
uvx twine check packaging/keda-code/dist/*
uvx twine upload packaging/keda-code/dist/*
```

上传用一次性 API token 即可，不要给它配 Trusted Publisher——多一套 OIDC 登记就多一处要跟着用户名/仓库名变更维护的配置，而这个包一辈子只发一次。

## 安装冒烟测试

每次 `Install smoke` 都构建包含 Console 的 wheel。PR 比较合并结果与目标提交，main 推送比较推送前后的提交。检查所有路径，包括删除和改名前的路径，多种改动同时出现时取覆盖范围最大的一档。

| 变更或事件 | 安装检查 | macOS 任务数 |
|---|---|---|
| 仅文档、任务、测试、根目录 `README.md` / `mkdocs.yml`，或 `frontend-public/` 的 `app/`、`components/`、`lib/` | Linux wheel 安装及 Console 首页探活 | 0 |
| 常规代码，例如 Runner 业务逻辑 | Linux 可编辑安装、旧 Python 兼容检查，以及 Linux 和 Windows 的 wheel 安装与探活 | 0 |
| 安装脚本、打包配置、依赖锁、CLI 入口、随包模板、Console 构建配置、安装工作流，或无法归类的新路径 | 常规代码的检查，加上在同一台 Mac 上依次执行的三项安装检查 | 1 |
| 比较基线不可读、每日 UTC 19:23、手动运行或推送版本标签 | 完整矩阵，三平台验证 wheel，Linux 和 macOS 分别验证可编辑安装及旧 Python 兼容性 | 3 |
| 正式发布 | 保留完整矩阵，三平台从公共 PyPI 安装已发布版本并探活 | 3 |

具体路径以 `.github/workflows/install-smoke.yml` 的 `Select install coverage` 步骤为准。合并执行时先用 Python 3.10 验证安装回退，再用 3.12 验证可编辑安装和重复初始化，最后用 3.11 安装 wheel。每次切换前卸载上一份工具，wheel 在源码目录外启动 Console。

若 GitHub 注解提示托管运行器容量不足，检查任务是否实际分配到机器。未开始执行时可重试受影响的任务。已有步骤报错时先查看该步骤日志。详见[同平台任务的环境隔离](../ai-standards/checks/engineering/test-selection.md#test-003)。

## 命令入口与 tap formula

wheel 提供两个完全等价的 console script，都指向 `backend.api.cli_entry:main`：主命令 `kc`，以及与安装名对齐的别名 `kedacode`。**刻意不提供 `keda` 入口**——CNCF KEDA 目前只发 YAML manifest、homebrew-core 里也还没有 `keda` formula，但它一旦发 CLI，名字必然是 `keda` 且会进 homebrew-core，届时本项目 formula 的 `bin/keda` 符号链接会与之硬冲突，用户 `brew install` 直接失败。

新增或改名 console script 时，除了 `pyproject.toml` 的 `[project.scripts]`，还要同步这几处：

1. `install.sh` 的 `TOOL_BUILT_BIN_NAMES`（wheel 实际装出来的名单，安装计划按它播报；卸载名单 `TOOL_BIN_NAMES` 由它派生并追加已停发别名的死链接，逐个清理 `~/.local/bin/`，漏掉会留死链接）。
2. `.github/workflows/install-smoke.yml` 的 5 个安装验证步骤（editable / wheel×2 / PyPI×2）。 构建出的 wheel 在 Linux、macOS 和 Windows 上用最低支持版本 Python 3.11 真实安装，并验证两个 CLI 入口及 Console 启动。
3. `.github/workflows/release.yml` 里的 formula skeleton。
4. **tap 仓库里已存在的 formula——必须手工改。** skeleton 那段外面套着 `if [ ! -f .../Formula/kedacode.rb ]`，只在 formula 缺失时才 bootstrap；`ZataZhang/homebrew-tap` 里的 formula 早已存在，而 `brew update-python-resources` 只重写 resource 块。也就是说新增的 `bin.install_symlink` 行不会被任何自动化补上，得去 tap 仓库手动加，否则 brew 装出来的用户永远拿不到新命令，而 CI 全绿。

第 4 步有**顺序要求**：formula 的 `url` 指向某个具体版本的 sdist，而 `bin.install_symlink libexec/"bin/<新命令>"` 在目标文件不存在时会让 `brew install` 直接失败。所以必须先发出包含该 console script 的新版本、等 `update-tap` 把 formula 的 url/sha 刷到这个版本之后，再去 tap 加符号链接行——顺序反了会让所有 brew 用户装不上。

## 排错

- `invalid-publisher: valid token, but no corresponding publisher`：OIDC 令牌本身有效，但与 PyPI 登记信息对不上——逐字核对 Owner / Repository / Workflow / Environment 五项，最常见是 environment 名拼写或 Owner 用了旧用户名。
- `publish-pypi` 报 OIDC 令牌拒签：检查 job 是否声明 `permissions: id-token: write` 与 `environment: pypi`。
- `update-tap` 首推失败：确认 tap 仓库为 public、凭据为仅限该仓库 contents 写入的细粒度 PAT，且 job 使用 `git push -u origin main` 建分支（空仓库 clone 后没有可提交分支）。
