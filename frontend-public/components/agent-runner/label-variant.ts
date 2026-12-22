import type { AnomalyType } from "@/lib/api/types";
// Maps a workflow `agent/*` label to a UI badge variant.
import type { BadgeVariant } from "@/components/ui/badge";

const LABEL_TO_VARIANT: Record<string, BadgeVariant> = {
  "agent/ready": "ready",
  "agent/running": "running",
  "agent/supervising": "supervising",
  "agent/review": "review",
  "agent/automated-review-passed": "review",
  "human/taken-over": "review",
  "human/awaiting-review": "warning",
  "agent/failed": "failed",
  "agent/blocked": "blocked",
};

/** 根据 GitHub 标签返回看板徽标样式。 */
export function variantForLabel(label: string): BadgeVariant {
  return LABEL_TO_VARIANT[label] ?? "default";
}

/** 去除 agent/ 或 human/ 前缀，返回标签的可读名称。 */
export function prettyLabel(label: string): string {
  if (label === "human/taken-over") return "人工已接管";
  if (label.startsWith("agent/") || label.startsWith("human/")) {
    return label.slice(label.indexOf("/") + 1);
  }
  return label;
}

/** 看板和监控详情共用的异常说明。 */
export const ANOMALY_DESCRIPTIONS: Record<AnomalyType, string> = {
  label_pr_mismatch: "关联 PR 已转为 Ready，Issue 标签尚未切到对应阶段",
  pr_dirty_in_review: "Issue 正在等待审核，但关联 PR 存在合并冲突",
  dirty_worktree_mismatch: "执行工作区有未提交改动，Issue 标签显示未在运行",
  event_label_mismatch: "最近一次流程记录与 Issue 当前标签不一致",
};
