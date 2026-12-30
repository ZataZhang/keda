# ───────────────────────────────────────────────────────────────────────────────
# justfile — project-specific recipes.
#
# Common recipes (default, sync, lint, test, release, worktree, implement,
# check, ai, codex-notify, sync-template, e2e, e2e-install, docs-serve, clean,
# staged_changes, export-env-encrypted) are imported from `justfile.shared`
# (synced from the upstream template). Keda-specific recipes that have no
# shared equivalent remain here.
# ───────────────────────────────────────────────────────────────────────────────

set allow-duplicate-recipes := true

import "justfile.shared"

# Open the local read-only file & diff viewer.
# The service binds the loopback address only, serves read requests only, and
# never writes to the repository being viewed. It stays resident for a fast
# second launch and recycles itself after an idle timeout.
# Usage:
#   just view                    # open straight into the diff (改动) view at the repo root
#   just view <path>             # open into the diff view, focused on a changed file
#   just view --files            # open into the files view instead
#   just view --diff             # diff view (already the default; kept as an explicit flag)
#   just view --stop             # recycle this repository's resident instance
#
# The diff view always lists all three sections (已暂存 / 未暂存 / 未跟踪); there is no
# CLI switch for picking one, and no baseline selector — the working tree is the only
# comparison, divided by the git index.
#
# 这两条 recipe 刻意写成普通单行而不是 `#!/usr/bin/env bash` shebang：`just` 执行
# shebang recipe 每次要多花约 200ms 起一个临时脚本，而 `just view` 的复用命中路径
# 有 150ms 的进程侧耗时预算。
#
# 同理，解释器优先直连项目 venv 而不是走 `uv run`：`uv run --no-sync` 每次仍要做一遍
# 项目解析，本机实测多花 20–37ms。解释器还没建出来（尚未 `just sync`）时退回 `uv run`，
# 由 uv 负责建环境。
#
# `-S`（跳过 site 初始化）同样是冲着这 150ms 去的：site 初始化要扫一堆路径与 .pth
# 文件，本机实测空载只省约 1.5ms，但在 CPU 被别的进程挤占时省约 30ms（2026-09-21 实测：
# 空载 `python -c pass` 9.4ms、加 -S 7.9ms；负载约 17 时约 50–100ms、加 -S 约 20–30ms）。
# 预算真正吃紧的正是机器忙的时候，所以这个开关留着。
# 代价是这条入口进程里没有 site-packages，因此它只能 import 标准库与同目录的
# instance.py——由 tests/guards/shared/test_view_launch_entry.py 守住。
# 服务进程由 launch.py 以不带 `-S` 的方式单独拉起，语法高亮依赖照常可用。
_view_python := if os_family() == "windows" { justfile_directory() / ".venv/Scripts/python.exe" } else { justfile_directory() / ".venv/bin/python" }

view *args:
    exec {{ if path_exists(_view_python) == "true" { quote(_view_python) } else { "uv run --no-sync python" } }} -S "{{justfile_directory()}}/scripts/shared/view/launch.py" {{args}}

# Thin alias: open the viewer in the diff view (already the default).
diff *args:
    exec just view --diff {{args}}

# keda 用 pytest-testmon 做增量（pyproject 的 addopts = "--testmon"），与 xdist 互斥，
# 因此不声明 pytest-xdist——共享 test recipe 的默认值 `-n auto` 在这里会直接报错。
# `just test all` / `just test real` 本就要求无视 .testmondata 强制全跑，改成
# `--no-testmon` 同时满足这两点。keda 曾为此整段复制共享 recipe（85 行的陈旧 fork，
# 缺 CI 强制全跑、lint 快路径、超时兜底），上游加了这个开关后改用一行配置。
export JUST_FULL_TEST_FLAGS := "--no-testmon"
# 本地交付和迭代共用项目快速档。CI 与 test-changed 仍按 AST 传递依赖选测。
export JUST_LOCAL_TEST_MODULE := "scripts.shared.testing.local_core"
# -m 过滤标记已经让 testmon 停止选测，避免继续采集覆盖数据。
export JUST_LOCAL_TEST_FLAGS := "--no-header --no-testmon"

# 快速回归，不写提交标记，不受 testmon 二次筛选。
test-core:
    uv run python -m scripts.keda_core_tests

# Default recipe (runs when you type `just`)
default: _check-completion
    @just --list

# 将当前源码打包后安装到全局 uv 工具环境，避免常驻进程随 checkout 混读代码。
# Usage:
#   just reinstall-kc
reinstall-kc:
    uv tool install --force --reinstall .

# 从当前源码目录刷新 editable 安装；restart 同时重启 Console。
[positional-arguments]
refresh-kc mode="sync":
    #!/usr/bin/env bash
    set -euo pipefail
    case "$1" in
        sync|restart) ;;
        *) echo "用法：just refresh-kc [sync|restart]" >&2; exit 2 ;;
    esac
    if [[ "$1" == "restart" && "$(uname -s)" == "Darwin" ]]; then
        # desktop-install 经 desktop-build 同步 Console 前端产物。
        just desktop-install
    else
        just console-sync
    fi
    uv tool install --force --reinstall-package kedacode --editable .
    if [[ "$1" == "restart" ]]; then
        bash scripts/shared/just/restart_console.sh
    fi

# 旧名 recipe：`iar` 作为弃用别名长期保留，用法与上面完全一致。  # legacy-alias
alias reinstall-iar := reinstall-kc

# Build and install the desktop app locally (unsigned, for this machine only)
desktop-check:
    #!/usr/bin/env bash
    set -euo pipefail
    platform="$(uname -s)"
    case "$platform" in
        Darwin) ;;
        # Git Bash / MSYS2 在 Windows 上的 uname 形如 MINGW64_NT-10.0-19045。
        MINGW*|MSYS*|CYGWIN*) ;;
        *)
            echo "KedaCode 桌面 App 目前只支持 macOS 与 Windows（当前：$platform）。" >&2
            exit 1
            ;;
    esac
    if ! command -v cargo >/dev/null 2>&1; then
        echo "缺少 Rust 工具链；请先安装 rustup。" >&2
        exit 1
    fi
    if [ "$platform" = "Darwin" ] && ! xcode-select -p >/dev/null 2>&1; then
        echo "缺少 Xcode Command Line Tools；请运行 xcode-select --install。" >&2
        exit 1
    fi
    if [ "$platform" != "Darwin" ]; then
        # cl.exe 通常不在 Git Bash 的 PATH 里，改用 vswhere 判断是否装了 VS 生成工具。
        if [ ! -f "/c/Program Files (x86)/Microsoft Visual Studio/Installer/vswhere.exe" ]; then
            echo "提示：Windows 构建需要 Visual Studio 生成工具（C++ 桌面开发）；若链接阶段报错请先安装。" >&2
        fi
    fi

desktop-build: desktop-check
    pnpm install --frozen-lockfile
    just console-sync
    pnpm --dir desktop build

desktop-dev: desktop-check
    pnpm install --frozen-lockfile
    just console-sync
    pnpm --dir desktop dev

desktop-install:
    #!/usr/bin/env bash
    set -euo pipefail
    just desktop-build
    case "$(uname -s)" in
        Darwin)
            source_app="{{justfile_directory()}}/desktop/src-tauri/target/release/bundle/macos/KedaCode.app"
            destination_app="$HOME/Applications/KedaCode.app"
            if [ ! -d "$source_app" ]; then
                echo "构建产物不存在：$source_app" >&2
                exit 1
            fi
            if [ -e "$destination_app" ]; then
                existing_id="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$destination_app/Contents/Info.plist" 2>/dev/null || true)"
                if [ "$existing_id" != "com.kedacode.desktop" ]; then
                    echo "目标位置已有其他 KedaCode.app，已保留原文件：$destination_app" >&2
                    exit 1
                fi
                rm -rf "$destination_app"
            fi
            mkdir -p "$HOME/Applications"
            ditto "$source_app" "$destination_app"
            echo "已安装：$destination_app"
            ;;
        MINGW*|MSYS*|CYGWIN*)
            bundle_dir="{{justfile_directory()}}/desktop/src-tauri/target/release/bundle/nsis"
            installer_path="$(find "$bundle_dir" -maxdepth 1 -type f -name '*.exe' -print -quit 2>/dev/null || true)"
            if [ -z "$installer_path" ]; then
                echo "构建产物不存在：$bundle_dir/*.exe" >&2
                exit 1
            fi
            # 本机开发用交互式安装（不传 /S），便于选择安装位置与看到进度。
            powershell -NoProfile -Command "Start-Process -FilePath '${installer_path}' -Wait"
            echo "安装完成。从开始菜单启动 KedaCode 即可看到托盘图标。"
            ;;
    esac

# Run the development entrypoint
# Usage:
#   just run                        # start backend + public frontend (admin frontend is opt-in)
#   just run backend                # start backend only
#   just run frontend               # start admin frontend only (not part of the default stack)
#   just run frontend-public        # start public frontend only
#   just run backend_port=8010 frontend_admin_port=13173 frontend_public_port=3001
#   just run all frontend_public_cmd="pnpm dev"
run arg1="" arg2="" arg3="" arg4="" arg5="" arg6="" arg7="" arg8="" arg9="": _check-completion
    #!/usr/bin/env bash
    set -euo pipefail
    # 启用作业控制：每个 `run_* &` 后台服务会成为独立进程组的组长，
    # 因此 $! 既是子进程 PID 也是其 PGID。cleanup_processes 据此对整组
    # 发信号，可终止 uv run -> uvicorn、pnpm -> next 等孙进程，
    # 避免它们被 reparent 到 launchd 成为残留孤儿进程。
    set -m

    # 进程数上限守护，兜住构建工具 fork 失控（背景与开关见脚本内注释）
    process_guard_script="{{justfile_directory()}}/scripts/shared/just/process_guard.sh"
    if [ -f "$process_guard_script" ]; then
        source "$process_guard_script"
        apply_process_limit_guard
    fi

    target="all"
    frontend_dir="frontend-admin"
    frontend_public_dir="frontend-public"
    backend_port=""
    frontend_admin_port=""
    frontend_public_port=""
    backend_cmd="uv run python -m backend.main"
    frontend_cmd="pnpm dev"
    frontend_public_cmd="pnpm dev"
    backend_pid=""
    frontend_public_pid=""
    run_state_file="{{justfile_directory()}}/.env.run-state"
    positional_index=0

    parse_run_arg() {
        cli_arg="$1"
        if [ -z "$cli_arg" ]; then
            return 0
        fi

        case "$cli_arg" in
            target=*)
                target="${cli_arg#target=}"
                ;;
            frontend_dir=*)
                frontend_dir="${cli_arg#frontend_dir=}"
                ;;
            frontend_public_dir=*)
                frontend_public_dir="${cli_arg#frontend_public_dir=}"
                ;;
            backend_port=*)
                backend_port="${cli_arg#backend_port=}"
                ;;
            frontend_admin_port=*)
                frontend_admin_port="${cli_arg#frontend_admin_port=}"
                ;;
            frontend_public_port=*)
                frontend_public_port="${cli_arg#frontend_public_port=}"
                ;;
            backend_cmd=*)
                backend_cmd="${cli_arg#backend_cmd=}"
                ;;
            frontend_cmd=*)
                frontend_cmd="${cli_arg#frontend_cmd=}"
                ;;
            frontend_public_cmd=*)
                frontend_public_cmd="${cli_arg#frontend_public_cmd=}"
                ;;
            *)
                case "$positional_index" in
                    0)
                        target="$cli_arg"
                        ;;
                    1)
                        frontend_dir="$cli_arg"
                        ;;
                    2)
                        backend_cmd="$cli_arg"
                        ;;
                    3)
                        frontend_cmd="$cli_arg"
                        ;;
                    *)
                        echo "ERROR: Unexpected run argument: $cli_arg"
                        echo "Usage: just run [backend|frontend|frontend-public|all] [backend_port=<port>] [frontend_admin_port=<port>] [frontend_public_port=<port>]"
                        exit 1
                        ;;
                esac
                positional_index=$((positional_index + 1))
                ;;
        esac
    }

    for cli_arg in {{quote(arg1)}} {{quote(arg2)}} {{quote(arg3)}} {{quote(arg4)}} {{quote(arg5)}} {{quote(arg6)}} {{quote(arg7)}} {{quote(arg8)}} {{quote(arg9)}}; do
        parse_run_arg "$cli_arg"
    done

    load_run_ports() {
        if [ -f "$run_state_file" ]; then
            # shellcheck disable=SC1090
            source "$run_state_file"
        fi

        # 首次启动(.env.run-state 不存在)时为三个服务随机分配端口并落盘,
        # 避免多个本地项目同时跑在同一组默认端口上互相撞车。区间与
        # zata_code_template 的 `just copy` / keda 的 worktree 创建保持一致。
        if [ ! -f "$run_state_file" ]; then
            backend_port="${backend_port:-$(printf '%d' $((8000 + RANDOM % 1000)))}"
            frontend_admin_port="${frontend_admin_port:-$(printf '%d' $((5180 + RANDOM % 820)))}"
            frontend_public_port="${frontend_public_port:-$(printf '%d' $((3010 + RANDOM % 990)))}"
        else
            backend_port="${backend_port:-${BACKEND_PORT:-8000}}"
            frontend_admin_port="${frontend_admin_port:-${FRONTEND_ADMIN_PORT:-5173}}"
            frontend_public_port="${frontend_public_port:-${FRONTEND_PUBLIC_PORT:-3000}}"
        fi
    }

    save_run_ports() {
        mkdir -p "$(dirname "$run_state_file")"
        {
            printf 'BACKEND_PORT=%s\n' "$backend_port"
            printf 'FRONTEND_ADMIN_PORT=%s\n' "$frontend_admin_port"
            printf 'FRONTEND_PUBLIC_PORT=%s\n' "$frontend_public_port"
        } > "$run_state_file"
    }

    check_port() {
        port_label="$1"
        port_value="$2"
        occupying_pids="$(lsof -nP -iTCP:"$port_value" -sTCP:LISTEN 2>/dev/null | awk 'NR>1 && $1 !~ /^(com\.docker|docker|vpnkit|hyperkit)/ {print $2}' | sort -u || true)"

        if [ -n "$occupying_pids" ]; then
            echo ""
            echo "⚠️  $port_label port $port_value is already in use by process(es): $occupying_pids"
            echo ""
            echo "   You can switch to a different port:"
            echo "      just run backend_port=8010 frontend_admin_port=5178 frontend_public_port=3001"
            echo ""
            echo "   Or stop the existing process:"
            echo "      just down backend_port=$backend_port frontend_admin_port=$frontend_admin_port frontend_public_port=$frontend_public_port"
            echo ""
            exit 1
        fi
    }

    run_backend() {
        check_port "Backend" "$backend_port"
        echo "Starting backend on port $backend_port: $backend_cmd"
        PORT="$backend_port" bash -lc "$backend_cmd"
    }

    run_frontend() {
        if [ ! -d "$frontend_dir" ]; then
            echo "❌ Admin frontend directory not found: $frontend_dir"
            echo "   Override it with: just run frontend frontend_dir=<path>"
            exit 1
        fi

        if [ ! -f "$frontend_dir/package.json" ]; then
            echo "❌ package.json not found in admin frontend directory: $frontend_dir"
            echo "   Override the directory or command, for example:"
            echo "   just run frontend frontend_dir=<path> frontend_cmd='pnpm dev'"
            exit 1
        fi

        check_port "Admin Frontend" "$frontend_admin_port"
        echo "Starting admin frontend in $frontend_dir on port $frontend_admin_port: $frontend_cmd"
        (
            cd "$frontend_dir"
            BACKEND_PORT="$backend_port" FRONTEND_ADMIN_PORT="$frontend_admin_port" bash -lc "$frontend_cmd"
        )
    }

    run_frontend_public() {
        if [ ! -d "$frontend_public_dir" ]; then
            echo "❌ Public frontend directory not found: $frontend_public_dir"
            echo "   Override it with: just run frontend-public frontend_public_dir=<path>"
            exit 1
        fi

        if [ ! -f "$frontend_public_dir/package.json" ]; then
            echo "❌ package.json not found in public frontend directory: $frontend_public_dir"
            echo "   Override the directory or command, for example:"
            echo "   just run frontend-public frontend_public_dir=<path> frontend_public_cmd='pnpm dev'"
            exit 1
        fi

        check_port "Public Frontend" "$frontend_public_port"
        echo "Starting public frontend in $frontend_public_dir on port $frontend_public_port: $frontend_public_cmd"
        (
            cd "$frontend_public_dir"
            PORT="$frontend_public_port" BACKEND_PORT="$backend_port" BACKEND_URL="http://localhost:$backend_port" bash -lc "$frontend_public_cmd"
        )
    }

    # 对单个服务的整棵进程树发信号。set -m 下 $! == PGID，对负 PID 发信号
    # 即对整个进程组发信号，可杀掉该服务的全部孙进程（uv run -> uvicorn、
    # pnpm -> next 等）。即使该服务的子 shell 已死、孙进程仍以原 PGID
    # 残留为孤儿，只要组内还有成员，`kill -0 -- -$pid` 仍会成功并一并清理。
    # 若 set -m 因故未生效（无独立进程组），组不存在，退化为只杀该 PID，
    # 绝不会误伤 just 自身所在的父进程组。
    kill_tree() {
        local tree_pid="$1"
        local tree_sig="${2:-TERM}"
        [ -n "$tree_pid" ] || return 0
        if kill -0 -- -"$tree_pid" 2>/dev/null; then
            kill -"$tree_sig" -- -"$tree_pid" 2>/dev/null || true
        else
            kill -"$tree_sig" "$tree_pid" 2>/dev/null || true
        fi
    }

    cleanup_processes() {
        # 先 SIGTERM 整组，给服务 graceful shutdown 的机会
        for process_pid in "$backend_pid" "$frontend_public_pid"; do
            kill_tree "$process_pid" TERM
        done
        # 留一点时间再对仍存活的组补 SIGKILL，确保孙进程不残留
        sleep 0.5
        for process_pid in "$backend_pid" "$frontend_public_pid"; do
            kill_tree "$process_pid" KILL
        done
        wait 2>/dev/null || true
    }

    wait_for_first_exit() {
        while true; do
            if [ -n "$backend_pid" ] && ! kill -0 "$backend_pid" 2>/dev/null; then
                wait "$backend_pid"
                return $?
            fi

            if [ -n "$frontend_public_pid" ] && ! kill -0 "$frontend_public_pid" 2>/dev/null; then
                wait "$frontend_public_pid"
                return $?
            fi

            sleep 1
        done
    }

    load_run_ports
    save_run_ports
    echo "Saved run ports to $run_state_file"

    case "$target" in
        backend)
            run_backend
            ;;
        frontend)
            run_frontend
            ;;
        frontend-public)
            run_frontend_public
            ;;
        all)
            trap cleanup_processes EXIT INT TERM
            run_backend &
            backend_pid=$!
            run_frontend_public &
            frontend_public_pid=$!
            wait_for_first_exit
            ;;
        *)
            echo "❌ Unknown run target: $target"
            echo "Usage: just run [backend|frontend|frontend-public|all]"
            exit 1
            ;;
    esac

# Stop local development services by remembered or provided ports.
# Usage:
#   just down
#   just down backend
#   just down frontend
#   just down frontend-public
#   just down backend_port=8010 frontend_admin_port=13173 frontend_public_port=3001
down arg1="" arg2="" arg3="" arg4="" arg5="": _check-completion
    #!/usr/bin/env bash
    set -euo pipefail

    target="all"
    backend_port=""
    frontend_admin_port=""
    frontend_public_port=""
    run_state_file="{{justfile_directory()}}/.env.run-state"
    positional_index=0

    parse_down_arg() {
        cli_arg="$1"
        if [ -z "$cli_arg" ]; then
            return 0
        fi

        case "$cli_arg" in
            target=*)
                target="${cli_arg#target=}"
                ;;
            backend_port=*)
                backend_port="${cli_arg#backend_port=}"
                ;;
            frontend_admin_port=*)
                frontend_admin_port="${cli_arg#frontend_admin_port=}"
                ;;
            frontend_public_port=*)
                frontend_public_port="${cli_arg#frontend_public_port=}"
                ;;
            *)
                if [ "$positional_index" -eq 0 ]; then
                    target="$cli_arg"
                    positional_index=1
                else
                    echo "ERROR: Unexpected down argument: $cli_arg"
                    echo "Usage: just down [backend|frontend|frontend-public|all] [backend_port=<port>] [frontend_admin_port=<port>] [frontend_public_port=<port>]"
                    exit 1
                fi
                ;;
        esac
    }

    for cli_arg in {{quote(arg1)}} {{quote(arg2)}} {{quote(arg3)}} {{quote(arg4)}} {{quote(arg5)}}; do
        parse_down_arg "$cli_arg"
    done

    load_run_ports() {
        if [ -f "$run_state_file" ]; then
            # shellcheck disable=SC1090
            source "$run_state_file"
        fi

        backend_port="${backend_port:-${BACKEND_PORT:-8000}}"
        frontend_admin_port="${frontend_admin_port:-${FRONTEND_ADMIN_PORT:-5173}}"
        frontend_public_port="${frontend_public_port:-${FRONTEND_PUBLIC_PORT:-3000}}"
    }

    stop_port() {
        port_label="$1"
        port_value="$2"
        # Exclude Docker Desktop / dockerd processes so just down does not kill the Docker daemon
        process_ids="$(lsof -nP -iTCP:"$port_value" -sTCP:LISTEN 2>/dev/null | awk 'NR>1 && $1 !~ /^(com\.docker|docker|vpnkit|hyperkit)/ {print $2}' | sort -u || true)"

        if [ -z "$process_ids" ]; then
            echo "No $port_label process listening on port $port_value"
            return 0
        fi

        echo "Stopping $port_label process(es) on port $port_value: $process_ids"
        kill $process_ids 2>/dev/null || true
        sleep 1

        remaining_process_ids="$(lsof -nP -iTCP:"$port_value" -sTCP:LISTEN 2>/dev/null | awk 'NR>1 && $1 !~ /^(com\.docker|docker|vpnkit|hyperkit)/ {print $2}' | sort -u || true)"
        if [ -n "$remaining_process_ids" ]; then
            echo "Force stopping $port_label process(es) on port $port_value: $remaining_process_ids"
            kill -9 $remaining_process_ids 2>/dev/null || true
        fi
    }

    load_run_ports

    case "$target" in
        backend)
            stop_port backend "$backend_port"
            ;;
        frontend)
            stop_port "admin frontend" "$frontend_admin_port"
            ;;
        frontend-public)
            stop_port "public frontend" "$frontend_public_port"
            ;;
        all)
            stop_port backend "$backend_port"
            stop_port "admin frontend" "$frontend_admin_port"
            stop_port "public frontend" "$frontend_public_port"
            ;;
        *)
            echo "❌ Unknown down target: $target"
            echo "Usage: just down [backend|frontend|frontend-public|all]"
            exit 1
            ;;
    esac

# Check that the bundled preview template stays consistent with the code it
# documents. Exits non-zero on any drift.
#
# 这里原本还逐字节比对模板副本与仓库根下的同名源文件——keda 当时自己也跑预览部署，
# 两份必须一致。keda 的预览已下线，根下副本随之删除，模板成为唯一副本，那组比对
# 也就没有比对对象了。模板文件本身改由 tests/test_deploy_preview_*.py 直接针对
# 模板路径验证，打包完整性由 test_every_expected_file_is_packaged 兜底。
check-template-drift:
    #!/usr/bin/env bash
    set -euo pipefail

    template_root="src/backend/engines/agent_runner/templates/preview"
    readme_path="${template_root}/deploy/vps-traefik/README.md"

    drift_detected=0

    # README field table must match PreviewSettings.model_fields.
    if command -v uv > /dev/null 2>&1; then
        preview_field_names="$(uv run python -c "from backend.infrastructure.config.settings import PreviewSettings; import sys; [sys.stdout.write(name + \"\n\") for name in PreviewSettings.model_fields.keys()]")"
        readme_field_names="$(awk '/^Non-sensitive structure is configured in `config.toml \[preview\]`:/{flag=1; next} flag && /^- `/ {gsub(/^- `/, ""); gsub(/`$/, ""); print}' "${readme_path}")"
        if [ -n "$readme_field_names" ]; then
            if [ "$(printf '%s\n' "$preview_field_names" | sort)" != "$(printf '%s\n' "$readme_field_names" | sort)" ]; then
                echo "❌ ${readme_path} field table does not match PreviewSettings.model_fields"
                echo "  Expected: $(printf '%s ' $preview_field_names)"
                echo "  Found:    $(printf '%s ' $readme_field_names)"
                drift_detected=1
            fi
        else
            echo "⚠️  Could not extract README field table; skipping field check."
        fi
    fi

    if [ "$drift_detected" -ne 0 ]; then
        echo "❌ Template drift detected in ${template_root}."
        exit 1
    fi
    echo "✅ Templates in sync."

# ── Frontend ──────────────────────────────────────────────────────────────────

# Frontend helpers (pnpm workspace: frontend-admin + frontend-public)
# Usage:
#   just frontend-public dev
#   just frontend-public build
#   just frontend-public typecheck
#   just frontend-public install
#   just frontend-admin dev
#   just frontend-admin build
#   just frontend-admin install
frontend-public action="dev":
    #!/usr/bin/env bash
    set -euo pipefail
    # 进程数上限守护，兜住构建工具 fork 失控（背景与开关见脚本内注释）
    process_guard_script="{{justfile_directory()}}/scripts/shared/just/process_guard.sh"
    if [ -f "$process_guard_script" ]; then
        source "$process_guard_script"
        apply_process_limit_guard
    fi
    cd "{{justfile_directory()}}/frontend-public"
    case "{{action}}" in
        dev)
            pnpm dev
            ;;
        build)
            pnpm build
            ;;
        typecheck)
            pnpm typecheck
            ;;
        lint)
            pnpm lint
            ;;
        install)
            pnpm install
            ;;
        *)
            echo "❌ Unknown action: {{action}}"
            echo "Usage: just frontend-public [dev|build|typecheck|lint|install]"
            exit 1
            ;;
    esac

frontend-admin action="dev":
    #!/usr/bin/env bash
    set -euo pipefail
    # 进程数上限守护，兜住构建工具 fork 失控（背景与开关见脚本内注释）
    process_guard_script="{{justfile_directory()}}/scripts/shared/just/process_guard.sh"
    if [ -f "$process_guard_script" ]; then
        source "$process_guard_script"
        apply_process_limit_guard
    fi
    cd "{{justfile_directory()}}/frontend-admin"
    case "{{action}}" in
        dev)
            pnpm dev
            ;;
        build)
            pnpm build
            ;;
        lint)
            pnpm lint
            ;;
        install)
            pnpm install
            ;;
        *)
            echo "❌ Unknown action: {{action}}"
            echo "Usage: just frontend-admin [dev|build|lint|install]"
            exit 1
            ;;
    esac

# 重新构建 frontend-public 并同步到后端 static 目录，让 `kc console`
# 面板立即用上新构建。static console 是构建产物（gitignored），FastAPI
# 的 StaticFiles 按请求读盘，同步后刷新浏览器即可，无需重启进程。
# Usage:
#   just console-sync
console-sync:
    #!/usr/bin/env bash
    set -euo pipefail
    root="{{justfile_directory()}}"
    cd "$root/frontend-public"
    pnpm build
    out="$root/frontend-public/out"
    dest="$root/src/backend/api/static/console"
    [ -f "$out/index.html" ] || { echo "❌ 构建产物缺失：$out/index.html"; exit 1; }
    rm -rf "$dest"
    mkdir -p "$dest"
    cp -R "$out/." "$dest/"
    touch "$dest/.gitkeep"
    echo "✅ 已同步 $out -> ${dest} （硬刷新浏览器 Cmd+Shift+R 即可看到新版）"
