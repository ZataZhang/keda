#!/usr/bin/env bash
set -euo pipefail

# git_worktree_merge.sh
# Purpose:
#   Merge a feature branch into a base branch (default: main), then push.
#
# Parameters:
#   1) <feature_branch>            Required. Branch to be merged.
#   2) [base_branch]               Optional. Target branch. Default: main.
#   3) --remote <name>             Optional. Remote name. Default: zata.
#   4) -d, --delete, --delete-only Optional flag. Skip merge/push, only cleanup.
#   5) --cleanup                   Optional flag. After successful merge/push:
#                                  remove worktree and delete local feature branch.
#   6) --delete-remote             Optional flag. Delete remote feature branch.
#                                  Note: effective only when --cleanup is enabled.
#                                  Also works with -d/--delete/--delete-only.
#   7) --worktree-path <path>      Optional. Worktree path used by cleanup.
#                                  Default: auto-detect by <feature_branch>,
#                                           fallback: $(dirname repo_root)/<feature_branch>
#   8) -h, --help                  Show help and exit.
#   9) --prune [--dry-run] [--yes] [--force] [--base <branch>]
#                                  Batch cleanup mode: remove local branches already
#                                  contained in <base branch> plus their worktrees.
#                                  Upstream-gone branches with unique commits need --force.
#  10) --doctor [<branch>] [--gc] [--yes]
#                                  Worktree / orphan-database cleanup-check mode.
#
# Preconditions:
#   - Must run inside a Git repository.
#   - Merge mode requires relevant feature/base worktrees to be clean.
#   - Merge mode requires local feature/base branches to exist.
#
resolve_worktree_path_by_branch() {
    local target_branch="$1"
    local target_branch_ref="refs/heads/$target_branch"
    local resolved_worktree_path=""
    resolved_worktree_path="$(
        git worktree list --porcelain | awk -v target_branch_ref="$target_branch_ref" '
            $1 == "worktree" {
                current_worktree_path = $2
            }
            $1 == "branch" {
                if ($2 == target_branch_ref) {
                    print current_worktree_path
                    exit
                }
            }
        '
    )"
    printf '%s' "$resolved_worktree_path"
}

resolve_git_common_dir() {
    local resolved_git_common_dir=""
    resolved_git_common_dir="$(git rev-parse --git-common-dir)"
    if [[ "$resolved_git_common_dir" != /* ]]; then
        resolved_git_common_dir="$(git rev-parse --show-toplevel)/$resolved_git_common_dir"
    fi
    printf '%s' "$resolved_git_common_dir"
}

run_worktree_doctor() {
    # Worktree doctor / cleanup-check mode.
    # When called without arguments: scan all registered worktrees for obvious inconsistencies.
    # When called with a feature branch: focus on that branch's expected worktree path.
    local doctor_feature_branch="${1:-}"

    if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        echo "❌ Current directory is not inside a Git repository."
        exit 1
    fi

    local repo_root=""
    repo_root="$(git rev-parse --show-toplevel)"
    cd "$repo_root"

    local git_common_dir=""
    git_common_dir="$(resolve_git_common_dir)"

    local worktrees_dir="$git_common_dir/worktrees"

    echo "🩺 Worktree cleanup doctor"
    echo "   Repository root: $repo_root"
    echo "   Git common dir : $git_common_dir"
    echo

    if [[ -z "$doctor_feature_branch" ]]; then
        # Global scan: registered worktrees whose directories are missing.
        if [[ ! -d "$worktrees_dir" ]]; then
            echo "No '.git/worktrees' directory found. No registered worktrees to inspect."
            return 0
        fi

        echo "Scanning registered worktrees for missing directories..."

        local found_issue="false"
        local current_worktree_path=""
        local current_branch_name=""

        while IFS= read -r line; do
            case "$line" in
                worktree\ *)
                    current_worktree_path="${line#worktree }"
                    ;;
                branch\ refs/heads/*)
                    current_branch_name="${line#branch refs/heads/}"
                    if [[ -n "$current_worktree_path" ]]; then
                        if [[ ! -d "$current_worktree_path" ]]; then
                            found_issue="true"
                            echo "⚠️ Metadata present but directory missing for branch '$current_branch_name':"
                            echo "   - registered worktree path: $current_worktree_path"
                        fi
                    fi
                    current_worktree_path=""
                    current_branch_name=""
                    ;;
            esac
        done < <(git worktree list --porcelain)

        if [[ "$found_issue" == "false" ]]; then
            echo "✅ No obvious stale worktrees with missing directories were found."
        else
            echo
            echo "You can clean up metadata-only entries using:"
            echo "  git worktree prune"
        fi
    else
        # Branch-specific scan: examine the expected worktree path and metadata state.
        local resolved_cleanup_worktree_path=""
        resolved_cleanup_worktree_path="$(resolve_worktree_path_by_branch "$doctor_feature_branch")"
        if [[ -z "$resolved_cleanup_worktree_path" ]]; then
            resolved_cleanup_worktree_path="$(dirname "$repo_root")/$doctor_feature_branch"
        fi

        echo "Checking worktree for feature branch '$doctor_feature_branch'..."
        echo "   Expected worktree path: $resolved_cleanup_worktree_path"

        local dir_exists="false"
        if [[ -d "$resolved_cleanup_worktree_path" ]]; then
            dir_exists="true"
            echo "   - Worktree directory exists on disk."
        else
            echo "   - Worktree directory does NOT exist on disk."
        fi

        local has_metadata="false"
        local metadata_dir_for_branch=""
        if [[ -d "$worktrees_dir" ]]; then
            local entry_path=""
            for metadata_dir_for_branch in "$worktrees_dir"/*; do
                [[ -d "$metadata_dir_for_branch" ]] || continue
                if [[ -f "$metadata_dir_for_branch/gitdir" ]]; then
                    entry_path="$(dirname "$(cat "$metadata_dir_for_branch/gitdir" 2>/dev/null || echo "")")"
                    if [[ "$entry_path" == "$resolved_cleanup_worktree_path" ]]; then
                        has_metadata="true"
                        break
                    fi
                fi
            done
        fi

        if [[ "$has_metadata" == "true" ]]; then
            echo "   - Metadata entry exists under: $metadata_dir_for_branch"
        else
            echo "   - No metadata entry under '.git/worktrees' for this path."
        fi

        echo
        echo "Diagnosis:"
        if [[ "$dir_exists" == "true" && "$has_metadata" == "false" ]]; then
            echo "   ➜ Residual worktree directory detected (metadata already removed)."
            echo "     You can remove it manually if you're sure it's safe:"
            echo "       rm -rf \"$resolved_cleanup_worktree_path\""
        elif [[ "$dir_exists" == "false" && "$has_metadata" == "true" ]]; then
            echo "   ➜ Metadata exists but directory is missing."
            echo "     You can clean it up with:"
            echo "       git worktree prune"
        elif [[ "$dir_exists" == "true" && "$has_metadata" == "true" ]]; then
            echo "   ➜ Worktree appears consistent (directory + metadata present)."
            echo "     If 'git worktree remove' fails, rerun this doctor to inspect the state."
        else
            echo "   ➜ No worktree directory or metadata found for this branch/path."
        fi
    fi
}

run_worktree_database_gc() {
    # 盘点（以及可选删除）worktree 孤儿数据库。
    # 默认 dry run 只列出候选孤儿库；传入 "true" 作为第一个参数时附加
    # --gc 进入删除流程（仍逐个确认，auto_yes 为 "true" 时跳过确认）。
    local gc_enabled="$1"
    local auto_yes="$2"

    if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        echo "❌ Current directory is not inside a Git repository."
        exit 1
    fi

    local repo_root=""
    repo_root="$(git rev-parse --show-toplevel)"

    local gc_arguments=("$repo_root")
    if [[ "$gc_enabled" == "true" ]]; then
        gc_arguments+=("--gc")
    fi
    if [[ "$auto_yes" == "true" ]]; then
        gc_arguments+=("--yes")
    fi

    uv run python "$repo_root/scripts/shared/worktree/gc_worktree_databases.py" "${gc_arguments[@]}"
}

classify_prunable_branches() {
    # 把本地分支按「已合并 / 远端保留提交 / 需 --force / 受保护」分类。
    #
    # 为什么要分组：``git merge-base --is-ancestor`` 只能确认已合并的分支。
    # squash merge 之后远端分支被删、本地提交却不在 base 的祖先链上，git 无法
    # 区分「squash 合过了」和「PR 直接关掉没合」；后者强删会丢工作，因此这组必须
    # 由人确认后再走 --force。
    #
    # 参数：1) base 分支名  2) 当前检出分支名
    # 输出：全局数组 prune_candidates / remote_copy_candidates / force_candidates / protected_branches
    local base_branch_name="$1"
    local current_branch_name="$2"

    local branch_name=""
    local branch_upstream=""
    local branch_track=""
    local branch_oid=""
    local remote_ref_candidate=""
    local remote_ref=""
    local mirror_candidate=""

    while IFS=$'\x1f' read -r branch_name branch_upstream branch_track branch_oid; do
        [[ -n "$branch_name" ]] || continue

        # 受保护：base 本身、主干分支、当前检出分支都不能删。
        if [[ "$branch_name" == "$base_branch_name" ]]; then
            protected_branches+=("$branch_name|base 分支")
            continue
        fi
        if [[ "$branch_name" == "main" || "$branch_name" == "master" ]]; then
            protected_branches+=("$branch_name|主干分支")
            continue
        fi
        if [[ -n "$current_branch_name" && "$branch_name" == "$current_branch_name" ]]; then
            protected_branches+=("$branch_name|当前检出分支")
            continue
        fi

        if git merge-base --is-ancestor "$branch_name" "$base_branch_name" >/dev/null 2>&1; then
            prune_candidates+=("$branch_name")
            continue
        fi

        # 有活动 upstream 的分支可能仍在协作中，即使它与某个远端 ref 同提交也保留。
        # upstream 缺失或已删除时，若本地提交被远端跟踪 ref 原样保留，则仅清本地 ref。
        if [[ -n "$branch_upstream" && "$branch_track" != "[gone]" ]]; then
            continue
        fi

        remote_ref=""
        while IFS= read -r remote_ref_candidate; do
            [[ "$remote_ref_candidate" == */HEAD ]] && continue
            remote_ref="$remote_ref_candidate"
            break
        done < <(
            git for-each-ref \
                --format='%(refname:short)' \
                --contains="$branch_oid" \
                refs/remotes
        )

        if [[ -n "$remote_ref" ]]; then
            if git worktree list --porcelain | grep -Fx "branch refs/heads/$branch_name" >/dev/null; then
                protected_branches+=("$branch_name|仍由 worktree 检出")
            else
                mirror_candidate="$branch_name"$'\t'"$remote_ref"$'\t'"$branch_oid"
                remote_copy_candidates+=("$mirror_candidate")
            fi
            continue
        fi

        if [[ -z "$branch_upstream" ]]; then
            protected_branches+=("$branch_name|无 upstream 且无远端副本，需人工核验")
            continue
        fi

        if [[ "$branch_track" == "[gone]" ]]; then
            force_candidates+=("$branch_name")
        fi
    done < <(
        git for-each-ref \
            --format='%(refname:short)%1f%(upstream:short)%1f%(upstream:track)%1f%(objectname)' \
            refs/heads
    )
}

prune_single_branch() {
    # 清理单个分支：自我调用 ``-d`` / ``-D`` 删除流程。
    #
    # 逐分支起子进程而不是直接调用 ``cleanup_feature_branch``：后者内部用
    # ``return 1`` 表示失败，在 ``set -euo pipefail`` 下会连带终止整个批量循环，
    # 一个分支失败就让后面的分支一个都不处理。子进程把失败收敛成退出码，
    # 调用方据此继续处理剩余分支并汇总。
    local target_branch="$1"
    local branch_delete_flag="$2"
    local base_branch_name="$3"
    local target_repo_root="$4"
    local prune_script_path="$5"

    echo
    echo "── $target_branch"
    cd "$target_repo_root"
    bash "$prune_script_path" "$target_branch" "$base_branch_name" "$branch_delete_flag"
}

run_worktree_prune() {
    # 批量清理已并入 base 的本地分支及其 worktree，也清理远端仍保留本地提交的分支别名。
    #
    # 参数：1) dry-run 2) 跳过确认 3) 纳入 gone-but-unmerged 组 4) base 分支覆盖值
    local prune_dry_run="$1"
    local prune_auto_yes="$2"
    local prune_force="$3"
    local prune_base_branch="$4"

    if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        echo "❌ Current directory is not inside a Git repository."
        exit 1
    fi

    local repo_root=""
    repo_root="$(git rev-parse --show-toplevel)"
    cd "$repo_root"

    local prune_script_path=""
    prune_script_path="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")"

    local base_branch="$prune_base_branch"
    if [[ -z "$base_branch" ]]; then
        base_branch="${KODA_WORKTREE_BASE_BRANCH:-main}"
    fi

    if ! git show-ref --verify --quiet "refs/heads/$base_branch"; then
        echo "❌ Base branch not found: $base_branch"
        exit 1
    fi

    local current_branch=""
    current_branch="$(git symbolic-ref --short -q HEAD || true)"

    echo "🧹 Worktree prune"
    echo "   Repository root: $repo_root"
    echo "   Base branch    : $base_branch"
    echo

    local prune_candidates=()
    local remote_copy_candidates=()
    local force_candidates=()
    local protected_branches=()

    classify_prunable_branches "$base_branch" "$current_branch"

    local branch_name=""
    local worktree_path=""

    if [[ ${#prune_candidates[@]} -gt 0 ]]; then
        echo "待清理（已并入 ${base_branch}）："
        for branch_name in "${prune_candidates[@]}"; do
            worktree_path="$(resolve_worktree_path_by_branch "$branch_name")"
            if [[ -n "$worktree_path" ]]; then
                echo "   • $branch_name  (worktree: $worktree_path)"
            else
                echo "   • $branch_name"
            fi
        done
        echo
    fi

    if [[ ${#remote_copy_candidates[@]} -gt 0 ]]; then
        echo "待清理（本地提交可由远端跟踪引用到达，仅删除本地分支）："
        echo "   提示：候选依据本地 remote-tracking refs；执行前先运行 git fetch --all --prune 刷新。"
        local mirror_candidate=""
        local mirror_branch=""
        local mirror_remote_ref=""
        local mirror_oid=""
        for mirror_candidate in "${remote_copy_candidates[@]}"; do
            IFS=$'\t' read -r mirror_branch mirror_remote_ref mirror_oid <<< "$mirror_candidate"
            echo "   • $mirror_branch  (远端保留: $mirror_remote_ref 包含提交 ${mirror_oid:0:8})"
        done
        echo
    fi

    if [[ ${#force_candidates[@]} -gt 0 ]]; then
        echo "需 --force 才清理（upstream 已删除，但本地仍有独有提交）："
        for branch_name in "${force_candidates[@]}"; do
            echo "   • $branch_name  (独有提交 $(git rev-list --count "$base_branch..$branch_name"))"
        done
        echo "   这类分支通常是 squash merge 后远端被删；git 无法自动确认内容已并入 base，"
        echo "   请人工核对后再加 --force（--force 会强制删除，包括未合并的提交）。"
        echo
    fi

    if [[ ${#protected_branches[@]} -gt 0 ]]; then
        echo "受保护，不处理："
        for branch_name in "${protected_branches[@]}"; do
            echo "   • ${branch_name%%|*}  (${branch_name##*|})"
        done
        echo
    fi

    local has_default_target="false"
    if [[ ${#prune_candidates[@]} -gt 0 || ${#remote_copy_candidates[@]} -gt 0 ]]; then
        has_default_target="true"
    fi

    local has_force_target="false"
    if [[ "$prune_force" == "true" && ${#force_candidates[@]} -gt 0 ]]; then
        has_force_target="true"
    fi

    if [[ "$has_default_target" == "false" && "$has_force_target" == "false" ]]; then
        echo "✅ 没有可清理的分支。"
        exit 0
    fi

    if [[ "$prune_dry_run" == "true" ]]; then
        echo "🔍 --dry-run：仅列出计划，未做任何变更。"
        exit 0
    fi

    if [[ "$prune_auto_yes" != "true" ]]; then
        local confirmation_reply=""
        printf '继续删除以上分支及其 worktree？[y/N] '
        if ! read -r confirmation_reply; then
            echo
            echo "ℹ️ 未读取到确认输入，已取消。"
            exit 0
        fi
        case "$confirmation_reply" in
            y|Y|yes|YES) ;;
            *)
                echo "ℹ️ 已取消，未做任何变更。"
                exit 0
                ;;
        esac
    fi

    local deleted_branches=()
    local failed_branches=()

    if [[ ${#prune_candidates[@]} -gt 0 ]]; then
        for branch_name in "${prune_candidates[@]}"; do
            if prune_single_branch "$branch_name" "-d" "$base_branch" "$repo_root" "$prune_script_path"; then
                deleted_branches+=("$branch_name")
            else
                failed_branches+=("$branch_name")
            fi
        done
    fi

    if [[ ${#remote_copy_candidates[@]} -gt 0 ]]; then
        local mirror_candidate=""
        local mirror_remote_ref=""
        local expected_mirror_oid=""
        local actual_local_oid=""
        for mirror_candidate in "${remote_copy_candidates[@]}"; do
            IFS=$'\t' read -r branch_name mirror_remote_ref expected_mirror_oid <<< "$mirror_candidate"
            if git worktree list --porcelain | grep -Fx "branch refs/heads/$branch_name" >/dev/null; then
                echo "❌ $branch_name 已在 worktree 中检出，未删除；请重新预览。"
                failed_branches+=("$branch_name")
                continue
            fi

            actual_local_oid="$(git rev-parse --verify "refs/heads/$branch_name" 2>/dev/null || true)"
            if [[ "$actual_local_oid" != "$expected_mirror_oid" ]] || \
                ! git merge-base --is-ancestor "$expected_mirror_oid" "refs/remotes/$mirror_remote_ref" >/dev/null 2>&1; then
                echo "❌ $branch_name 或远端引用 $mirror_remote_ref 已变化，未删除；请重新预览。"
                failed_branches+=("$branch_name")
                continue
            fi

            if git branch -D -- "$branch_name"; then
                echo "✅ 已删除本地分支 ${branch_name}；远端引用 ${mirror_remote_ref} 保留。"
                deleted_branches+=("$branch_name")
            else
                failed_branches+=("$branch_name")
            fi
        done
    fi

    if [[ "$prune_force" == "true" && ${#force_candidates[@]} -gt 0 ]]; then
        for branch_name in "${force_candidates[@]}"; do
            if prune_single_branch "$branch_name" "-D" "$base_branch" "$repo_root" "$prune_script_path"; then
                deleted_branches+=("$branch_name")
            else
                failed_branches+=("$branch_name")
            fi
        done
    fi

    echo
    echo "📦 Prune summary"
    if [[ ${#deleted_branches[@]} -gt 0 ]]; then
        echo "   ✅ 已清理 ${#deleted_branches[@]} 个分支：${deleted_branches[*]}"
    fi
    if [[ ${#failed_branches[@]} -gt 0 ]]; then
        echo "   ❌ 失败 ${#failed_branches[@]} 个分支：${failed_branches[*]}"
    fi
    if [[ "$prune_force" != "true" && ${#force_candidates[@]} -gt 0 ]]; then
        echo "   ⏭️  跳过 ${#force_candidates[@]} 个需 --force 的分支：${force_candidates[*]}"
    fi

    if [[ ${#failed_branches[@]} -gt 0 ]]; then
        echo "❌ Prune flow finished with failures."
        exit 1
    fi

    echo "✅ Prune flow completed successfully."
}

usage() {
    cat <<'EOF'
Usage:
  git_worktree_merge.sh <feature_branch> [base_branch] [--remote <name>] [-d|--delete|--delete-only] [--cleanup] [--delete-remote] [--worktree-path <path>]
  git_worktree_merge.sh --doctor [<feature_branch>] [--gc] [--yes]
  git_worktree_merge.sh --prune [--dry-run] [--yes] [--force] [--base <branch>]

Arguments:
  <feature_branch>       Required. The feature branch to merge.
  [base_branch]          Optional. The target branch. Defaults to main.

Options:
  --remote <name>       Remote name to pull/push. Default: zata.
  -d, --delete, --delete-only
                        Skip merge/push and only run cleanup for the feature branch.
  -D, --force-delete     Force delete: skip merge/push, force-remove worktree and force-delete
                        local branch (bypasses dirty/unmerged checks).
  -r, --rebase           Rebase-merge: rebase <feature_branch> onto the latest [base_branch], then
                        fast-forward merge (--ff-only) for linear history without a merge commit.
                        Requires the feature branch to be checked out in a worktree. On rebase
                        conflict the rebase is aborted and the branch is left untouched.
                        Worktree and branch are preserved unless --cleanup is also passed.
  --cleanup              Remove worktree and delete local feature branch after merge succeeds.
  --delete-remote        Delete <remote>/<feature_branch> (works with --cleanup/-d/--delete/--delete-only).
  --worktree-path <path> Explicit worktree path to remove during cleanup.
                         Default: auto-detect by <feature_branch>, fallback parent_of_repo_root/<feature_branch>
  --doctor               Doctor / cleanup-check mode. Without arguments, scans all registered worktrees
                         for missing directories. With <feature_branch>, inspects the state of the
                         expected worktree path and its metadata under .git/worktrees.
                         Additionally scans for orphan worktree databases; add --gc to
                         interactively drop them (--yes skips per-database confirmation).
  --prune                Batch cleanup mode. Scans local branches and removes the ones
                         already contained in <base_branch>, together with their worktrees.
                         Branches whose upstream was deleted but that still carry unique
                         commits are only listed (likely squash-merged, but git cannot
                         confirm) and require --force to be deleted.
                         --dry-run  list the plan without touching anything
                         --yes      skip the y/N confirmation
                         --force    also delete upstream-gone branches with unique commits
                         --base     base branch to compare against (default: main, or
                                    KODA_WORKTREE_BASE_BRANCH when set)
  -h, --help             Show this help message.

Checks before merge:
  - Current directory must be in a Git repository.
  - Relevant feature/base worktrees must be clean.
  - Local <feature_branch> and [base_branch] must exist.
  - If [base_branch] is already checked out in another worktree, that worktree is reused.

Examples:
  ./scripts/shared/worktree/merge.sh feature-login
  ./scripts/shared/worktree/merge.sh feature-login main --cleanup
  ./scripts/shared/worktree/merge.sh feature-login main -r
  ./scripts/shared/worktree/merge.sh feature-login -d
  ./scripts/shared/worktree/merge.sh feature-login --delete
  ./scripts/shared/worktree/merge.sh feature-login main --remote zata --cleanup
  ./scripts/shared/worktree/merge.sh feature-login main --cleanup --delete-remote
  ./scripts/shared/worktree/merge.sh --doctor
  ./scripts/shared/worktree/merge.sh --doctor feature-login
  ./scripts/shared/worktree/merge.sh --doctor --gc
  ./scripts/shared/worktree/merge.sh --doctor --gc --yes
  ./scripts/shared/worktree/merge.sh --prune --dry-run
  ./scripts/shared/worktree/merge.sh --prune
  ./scripts/shared/worktree/merge.sh --prune --yes --force
EOF
}

if [[ $# -ge 1 && ( "$1" == "-h" || "$1" == "--help" ) ]]; then
    usage
    exit 0
fi

if [[ $# -ge 1 && ( "$1" == "--doctor" || "$1" == "--cleanup-check" ) ]]; then
    shift
    doctor_feature_branch=""
    doctor_gc_enabled="false"
    doctor_auto_yes="false"
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --gc)
                doctor_gc_enabled="true"
                ;;
            --yes)
                doctor_auto_yes="true"
                ;;
            -h|--help)
                usage
                exit 0
                ;;
            *)
                doctor_feature_branch="$1"
                ;;
        esac
        shift
    done
    run_worktree_doctor "$doctor_feature_branch"
    run_worktree_database_gc "$doctor_gc_enabled" "$doctor_auto_yes"
    exit 0
fi

if [[ $# -ge 1 && "$1" == "--prune" ]]; then
    shift
    prune_dry_run="false"
    prune_auto_yes="false"
    prune_force="false"
    prune_base=""
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --dry-run)
                prune_dry_run="true"
                ;;
            --yes)
                prune_auto_yes="true"
                ;;
            --force)
                prune_force="true"
                ;;
            --base)
                if [[ $# -lt 2 ]]; then
                    echo "❌ --base requires a branch name."
                    exit 1
                fi
                prune_base="$2"
                shift
                ;;
            -h|--help)
                usage
                exit 0
                ;;
            *)
                echo "❌ Unknown prune option: $1"
                usage
                exit 1
                ;;
        esac
        shift
    done
    run_worktree_prune "$prune_dry_run" "$prune_auto_yes" "$prune_force" "$prune_base"
    exit 0
fi

if [[ $# -lt 1 ]]; then
    usage
    exit 1
fi

feature_branch="$1"
shift
base_branch="main"
remote_name="zata"
delete_only_mode="false"
force_delete_mode="false"
rebase_mode="false"
cleanup_mode="false"
delete_remote_branch="false"
worktree_path=""

if [[ $# -gt 0 && "$1" != -* ]]; then
    base_branch="$1"
    shift
fi

while [[ $# -gt 0 ]]; do
    case "$1" in
        --cleanup)
            cleanup_mode="true"
            ;;
        -d|--delete|--delete-only)
            delete_only_mode="true"
            cleanup_mode="true"
            ;;
        -D|--force-delete)
            force_delete_mode="true"
            delete_only_mode="true"
            cleanup_mode="true"
            ;;
        -r|--rebase)
            rebase_mode="true"
            ;;
        --remote)
            if [[ $# -lt 2 ]]; then
                echo "❌ --remote requires a remote name."
                exit 1
            fi
            remote_name="$2"
            shift
            ;;
        --delete-remote)
            delete_remote_branch="true"
            ;;
        --worktree-path)
            if [[ $# -lt 2 ]]; then
                echo "❌ --worktree-path requires a path value."
                exit 1
            fi
            worktree_path="$2"
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "❌ Unknown option: $1"
            usage
            exit 1
            ;;
    esac
    shift
done

if [[ "$feature_branch" == "$base_branch" ]]; then
    echo "❌ feature_branch and base_branch cannot be the same: $feature_branch"
    exit 1
fi

if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    echo "❌ Current directory is not inside a Git repository."
    exit 1
fi

repo_root="$(git rev-parse --show-toplevel)"
cd "$repo_root"

preflight_check_worktree_permissions() {
    # Scan a worktree directory for potential permission problems before attempting removal.
    local target_worktree_path="$1"

    if [[ -z "$target_worktree_path" || ! -d "$target_worktree_path" ]]; then
        return 0
    fi

    local current_user_name=""
    current_user_name="$(id -un 2>/dev/null || whoami)"

    echo "🔎 Preflight: scanning worktree for files not owned by '$current_user_name' or not user-writable:"
    echo "   $target_worktree_path"

    # First, check if there is at least one suspicious path.
    if find "$target_worktree_path" \( ! -user "$current_user_name" -o ! -perm -u+w \) -print -quit 2>/dev/null | grep -q .; then
        echo "⚠️ Found paths that may cause 'Permission denied' during removal:"
        # Re-run to list all problematic paths, indented for readability.
        find "$target_worktree_path" \( ! -user "$current_user_name" -o ! -perm -u+w \) -print 2>/dev/null | sed 's/^/    /'
        echo "   Consider fixing ownership/permissions (chown/chmod) before retrying removal."
    else
        echo "✅ No obvious ownership/permission issues detected in worktree."
    fi
}

diagnose_failed_worktree_remove() {
    # After a failed 'git worktree remove', check .git/worktrees metadata vs the on-disk directory.
    local target_worktree_path="$1"

    local git_common_dir=""
    git_common_dir="$(resolve_git_common_dir)"

    local worktrees_dir="$git_common_dir/worktrees"
    local dir_exists="false"

    if [[ -d "$target_worktree_path" ]]; then
        dir_exists="true"
    fi

    local has_metadata="false"
    local metadata_dir_for_branch=""

    if [[ -d "$worktrees_dir" ]]; then
        local entry_path=""
        for metadata_dir_for_branch in "$worktrees_dir"/*; do
            [[ -d "$metadata_dir_for_branch" ]] || continue
            if [[ -f "$metadata_dir_for_branch/gitdir" ]]; then
                entry_path="$(dirname "$(cat "$metadata_dir_for_branch/gitdir" 2>/dev/null || echo "")")"
                if [[ "$entry_path" == "$target_worktree_path" ]]; then
                    has_metadata="true"
                    break
                fi
            fi
        done
    fi

    echo "🔍 Post-failure diagnostics for worktree: $target_worktree_path"

    if [[ "$dir_exists" == "true" && "$has_metadata" == "false" ]]; then
        echo "   ➜ It looks like .git/worktrees metadata has already been removed, but the directory remains."
        echo "     You can remove the residual directory manually if you're sure it's safe:"
        echo "       rm -rf \"$target_worktree_path\""
    elif [[ "$dir_exists" == "false" && "$has_metadata" == "true" ]]; then
        echo "   ➜ Metadata exists under '.git/worktrees', but the worktree directory is gone."
        echo "     You can clean up metadata-only entries using:"
        echo "       git worktree prune"
    elif [[ "$dir_exists" == "true" && "$has_metadata" == "true" ]]; then
        echo "   ➜ Both the worktree directory and metadata still exist."
        echo "     A typical next step is to fix filesystem permissions in:"
        echo "       $target_worktree_path"
        echo "     and then retry:"
        echo "       git worktree remove \"$target_worktree_path\""
    else
        echo "   ➜ No worktree directory or metadata found for this path."
        echo "     Nothing to clean up, but the previous failure may have been unrelated to worktree state."
    fi
}

ensure_worktree_clean() {
    local target_worktree_path="$1"
    local worktree_label="$2"
    local status_output=""

    if [[ -z "$target_worktree_path" || ! -d "$target_worktree_path" ]]; then
        echo "❌ Worktree path does not exist for $worktree_label:"
        echo "   $target_worktree_path"
        exit 1
    fi

    status_output="$(git -C "$target_worktree_path" status --porcelain)"
    if [[ -n "$status_output" ]]; then
        echo "❌ $worktree_label working tree is not clean:"
        echo "   $target_worktree_path"
        printf '%s\n' "$status_output" | sed 's/^/   /'
        exit 1
    fi
}

enter_base_worktree_for_merge() {
    local target_base_worktree_path="$1"
    local current_checked_out_branch=""

    current_checked_out_branch="$(git symbolic-ref --short -q HEAD || true)"
    if [[ "$current_checked_out_branch" == "$base_branch" ]]; then
        echo "🚀 Updating $base_branch from $remote_name..."
        return 0
    fi

    if [[ -n "$target_base_worktree_path" ]]; then
        if [[ ! -d "$target_base_worktree_path" ]]; then
            echo "❌ Base branch worktree metadata exists, but the directory is missing:"
            echo "   $target_base_worktree_path"
            echo "   Try: git worktree prune"
            exit 1
        fi
        echo "🚀 Using existing $base_branch worktree and updating from $remote_name:"
        echo "   $target_base_worktree_path"
        cd "$target_base_worktree_path"
    else
        echo "🚀 Switching to $base_branch and updating from $remote_name..."
        git checkout "$base_branch"
    fi

    current_checked_out_branch="$(git symbolic-ref --short -q HEAD || true)"
    if [[ "$current_checked_out_branch" != "$base_branch" ]]; then
        echo "❌ Expected to be on '$base_branch', but current branch is '${current_checked_out_branch:-detached HEAD}'."
        exit 1
    fi
}

leave_feature_worktree_for_cleanup() {
    local current_checked_out_branch=""
    local existing_base_worktree_path=""

    current_checked_out_branch="$(git symbolic-ref --short -q HEAD || true)"
    if [[ "$current_checked_out_branch" != "$feature_branch" ]]; then
        return 0
    fi

    existing_base_worktree_path="$(resolve_worktree_path_by_branch "$base_branch")"
    if [[ -n "$existing_base_worktree_path" ]]; then
        if [[ ! -d "$existing_base_worktree_path" ]]; then
            echo "❌ Base branch worktree metadata exists, but the directory is missing:"
            echo "   $existing_base_worktree_path"
            echo "   Try: git worktree prune"
            exit 1
        fi
        echo "↪ Leaving current feature worktree via existing $base_branch worktree:"
        echo "   $existing_base_worktree_path"
        cd "$existing_base_worktree_path"
        return 0
    fi

    if git show-ref --verify --quiet "refs/heads/$base_branch"; then
        git checkout "$base_branch"
    else
        echo "❌ Cannot cleanup checked-out branch '$feature_branch' because base branch '$base_branch' does not exist."
        exit 1
    fi
}

cleanup_feature_branch() {
    local resolved_cleanup_worktree_path="$worktree_path"
    local cleanup_worktree_branch=""

    if [[ -z "$resolved_cleanup_worktree_path" ]]; then
        resolved_cleanup_worktree_path="$(resolve_worktree_path_by_branch "$feature_branch")"
        if [[ -z "$resolved_cleanup_worktree_path" ]]; then
            resolved_cleanup_worktree_path="$(dirname "$repo_root")/$feature_branch"
        fi
    fi

    leave_feature_worktree_for_cleanup

    echo "🧹 Cleanup enabled."
    local branch_delete_flag="-d"
    if [[ "$force_delete_mode" == "true" ]]; then
        branch_delete_flag="-D"
        echo "💪 Force mode enabled."
    fi

    if git worktree list --porcelain | grep -Fq "worktree $resolved_cleanup_worktree_path"; then
        if [[ ! -d "$resolved_cleanup_worktree_path" ]]; then
            echo "❌ Registered worktree path is missing on disk:"
            echo "   $resolved_cleanup_worktree_path"
            diagnose_failed_worktree_remove "$resolved_cleanup_worktree_path"
            return 1
        fi
        cleanup_worktree_branch="$(git -C "$resolved_cleanup_worktree_path" symbolic-ref --short -q HEAD || true)"
        if [[ "$cleanup_worktree_branch" != "$feature_branch" ]]; then
            echo "⚠️ Worktree path is not checked out on '$feature_branch', skipped:"
            echo "   $resolved_cleanup_worktree_path"
        else
            if [[ "$force_delete_mode" != "true" ]]; then
                preflight_check_worktree_permissions "$resolved_cleanup_worktree_path"
            fi
            if [[ "$force_delete_mode" == "true" ]]; then
                if ! git worktree remove --force "$resolved_cleanup_worktree_path"; then
                    echo "❌ git worktree remove failed for: $resolved_cleanup_worktree_path"
                    diagnose_failed_worktree_remove "$resolved_cleanup_worktree_path"
                    echo "❌ Aborting cleanup because worktree removal failed."
                    return 1
                fi
            else
                if ! git worktree remove "$resolved_cleanup_worktree_path"; then
                    echo "❌ git worktree remove failed for: $resolved_cleanup_worktree_path"
                    diagnose_failed_worktree_remove "$resolved_cleanup_worktree_path"
                    echo "❌ Aborting cleanup because worktree removal failed."
                    return 1
                fi
            fi
            echo "✅ Removed worktree: $resolved_cleanup_worktree_path"
        fi
    else
        echo "⚠️ Worktree not found, skipped: $resolved_cleanup_worktree_path"
    fi

    if git show-ref --verify --quiet "refs/heads/$feature_branch"; then
        git branch "$branch_delete_flag" "$feature_branch"
        echo "✅ Deleted local branch: $feature_branch"
    else
        echo "⚠️ Local branch not found, skipped: $feature_branch"
    fi

    if [[ "$delete_remote_branch" == "true" ]]; then
        if ! git remote get-url "$remote_name" >/dev/null 2>&1; then
            echo "❌ Remote not found: $remote_name"
            exit 1
        fi

        if git push "$remote_name" --delete "$feature_branch"; then
            echo "✅ Deleted remote branch: $feature_branch"
        else
            echo "⚠️ Remote branch delete failed or branch not found on remote: $feature_branch"
        fi
    fi
}

if [[ "$delete_only_mode" == "true" ]]; then
    echo "🗑️ Delete-only mode enabled. Skipping merge and push."
    cleanup_feature_branch
    echo "✅ Delete-only flow completed successfully."
    exit 0
fi

if ! git show-ref --verify --quiet "refs/heads/$feature_branch"; then
    echo "❌ Local feature branch not found: $feature_branch"
    exit 1
fi

if ! git show-ref --verify --quiet "refs/heads/$base_branch"; then
    echo "❌ Local base branch not found: $base_branch"
    exit 1
fi

if ! git remote get-url "$remote_name" >/dev/null 2>&1; then
    echo "❌ Remote not found: $remote_name"
    exit 1
fi

feature_worktree_path="$(resolve_worktree_path_by_branch "$feature_branch")"
base_worktree_path="$(resolve_worktree_path_by_branch "$base_branch")"
current_checked_out_branch="$(git symbolic-ref --short -q HEAD || true)"

if [[ -n "$feature_worktree_path" ]]; then
    ensure_worktree_clean "$feature_worktree_path" "Feature branch '$feature_branch'"
fi

if [[ -n "$base_worktree_path" ]]; then
    ensure_worktree_clean "$base_worktree_path" "Base branch '$base_branch'"
elif [[ "$current_checked_out_branch" != "$feature_branch" && "$current_checked_out_branch" != "$base_branch" ]]; then
    ensure_worktree_clean "$repo_root" "Current worktree"
fi

enter_base_worktree_for_merge "$base_worktree_path"
ensure_worktree_clean "$(pwd)" "Base branch '$base_branch'"
git pull --ff-only "$remote_name" "$base_branch"
merge_dir="$(pwd)"

if [[ "$rebase_mode" == "true" ]]; then
    if [[ -z "$feature_worktree_path" ]]; then
        echo "❌ Rebase mode requires the feature branch to be checked out in a worktree:"
        echo "   $feature_branch"
        echo "   Create one with: just worktree $feature_branch"
        echo "   Or use a plain merge: just worktree -m $feature_branch $base_branch"
        exit 1
    fi
    echo "🔁 Rebasing $feature_branch onto $base_branch..."
    echo "   $feature_worktree_path"
    cd "$feature_worktree_path"
    if ! git rebase "$base_branch"; then
        echo "❌ Rebase hit a conflict. Aborting to keep the branch untouched."
        git rebase --abort
        echo "   Resolve the conflict manually in the worktree above, then rerun:"
        echo "   git -C \"$feature_worktree_path\" rebase $base_branch && just worktree -r $feature_branch $base_branch"
        exit 1
    fi
    cd "$merge_dir"
    echo "🔀 Fast-forward merging $feature_branch into $base_branch..."
    git merge --ff-only "$feature_branch"
else
    echo "🔀 Merging $feature_branch into $base_branch..."
    git merge "$feature_branch"
fi

echo "📤 Pushing $base_branch to $remote_name..."
git push "$remote_name" "$base_branch"

if [[ "$cleanup_mode" == "true" ]]; then
    cleanup_feature_branch
fi

echo "✅ Merge flow completed successfully."
