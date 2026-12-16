# KedaCode

[简体中文](README.md) · **English** · [Discussions](https://github.com/ZataZhang/keda/discussions) · [Releases](https://github.com/ZataZhang/keda/releases) · [Roadmap (中文)](ROADMAP.md)

Turn a GitHub issue into a draft pull request using Claude Code or Codex on your machine. KedaCode runs the agent in a separate Git worktree. You can inspect progress, add a missing requirement and review the resulting changes and test evidence.

**Try a single issue first.** You can run it from the terminal or ask your main agent to use `kc`. For a quick edit that needs no handoff, working directly with your agent may be simpler.

## Install

With Python 3.11+ and [uv](https://docs.astral.sh/uv/), run:

```sh
uv tool install kedacode
kc --version
kc --help
kc console
```

The local Console shows registered repositories, logs and run history. The distribution includes the web UI. You can also install with `pipx install kedacode` or, on macOS, `brew install ZataZhang/tap/kedacode`.

macOS and Linux support single runs, the daemon and local evaluation. Native Windows supports setup, single runs, the Console and the tray app. Daemon, preview, container commands and live evaluation require macOS or Linux. See the [installation guide (中文)](docs/getting-started/installation.md).

## Run an issue

In a local clone of a GitHub repository you control, install Git, [GitHub CLI](https://cli.github.com/) and an authorized agent CLI. Check GitHub access and preview setup first.

```sh
gh auth status
kc init --dry-run
```

If necessary, sign in with `gh auth login -h github.com`. Review the plan before running `kc init`. It writes repository settings, updates ignore rules, registers the repository, installs user-level skills and attempts to sync GitHub labels. Skip initialization for an existing setup.

```sh
kc init
kc agent setup --local --dry-run --json
kc issue list --state open
kc run --issue 42 --dry-run
```

Replace 42 with a trusted issue number. Check the selected agent, permissions and verification commands. If you want to select Codex for this checkout, run `kc agent setup --local --agent codex --yes` and preview again. A worktree shares your machine's permissions. Review untrusted issue text before running it.

**The next command can incur model costs, update GitHub issues, push a branch and open a draft PR.**

```sh
kc run --issue 42 --progress
```

For a queue, preview eligible issues with `kc run --all-ready --dry-run`. Selecting an issue by number bypasses the ready-label requirement. Other claim checks still apply.

## Add a requirement mid-run

Suppose the issue asks for download links and you remember that production uses a different storage provider. In another terminal, inspect the log and record the extra check.

```sh
kc logs --issue 42
kc handoff --issue 42 --message "Verify downloads against both MinIO and OSS."
```

To request a different agent, use `kc handoff --issue 42 --agent codex --message "Verify both providers and attach the results."` instead. The receipt confirms that the instruction was recorded on the issue. The current call continues. Codex takes over only if a later eligible implementation call reads the instruction. A handoff alone starts no review.

If publishing failed after implementation, inspect the existing work before trying `kc recover --issue 42`. See [delivery and recovery (中文)](docs/guides/agent-runner.md).

## How we evaluate KedaCode

We compare cost per accepted delivery at comparable acceptance rates. Failed attempts, retries and rework count toward model cost. We track elapsed time and manual intervention separately. As models improve, we want to remove steps that no longer earn their cost.

In a [fixed replay](tasks/archive/P1-BUG-20261214-132704-recover-checks-by-progress.md), a persistent failure took three checks instead of five. A run that recovered on the third check could still finish. Live savings need separate measurement. Explore [paired evaluations](docs/dev/evaluation-ablation.md) and [behavior replay](docs/architecture/runner-behavior-eval.md) in Chinese.

## Get involved

[Ask a question](https://github.com/ZataZhang/keda/discussions/categories/q-a) · [Suggest an idea](https://github.com/ZataZhang/keda/discussions/categories/ideas) · [Share a workflow](https://github.com/ZataZhang/keda/discussions/categories/show-and-tell) · [Report a bug](https://github.com/ZataZhang/keda/issues/new/choose)

We welcome contributions in English and Chinese. Read the [contributing guide](CONTRIBUTING.md), [code of conduct](CODE_OF_CONDUCT.md) and [private security reporting instructions](SECURITY.md).

[Apache License 2.0](LICENSE). KedaCode is independent of the CNCF KEDA autoscaler.
