"use client";

// PRD 详情的 CI/CD 标签页：原始 checks 状态 + 问题卡 + 单次手动修复。
// 自动修复由工作流连线决定，页面不再提供全局或单 PRD 策略开关。

import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { fetchPrdCiDelivery, requestPrdCiRepair } from "@/lib/api/backlog";
import type { BacklogCiDelivery, CiDeliveryStatus } from "@/lib/api/types";
import { formatLocalDateTime } from "@/lib/utils";

export const PRD_CI_TAB_ID = "ci-delivery";

const STATUS_LABELS: Record<CiDeliveryStatus, string> = {
  no_pr: "暂无 PR",
  pending: "等待 CI/CD",
  success: "CI 通过",
  failure: "检查未通过",
  unavailable: "状态未知（未验证）",
};

const STATUS_VARIANTS: Record<CiDeliveryStatus, "default" | "secondary" | "destructive" | "outline"> = {
  no_pr: "outline",
  pending: "secondary",
  success: "default",
  failure: "destructive",
  unavailable: "outline",
};

interface PrdCiViewProps {
  repoId: string;
  prdPath: string;
  issueNumber: number | null;
}

type PrdCiDeliveryState = {
  requestKey: string;
  delivery: BacklogCiDelivery;
};

/**
 * 渲染单个 PRD 的 CI/CD 交付尾段：状态、问题卡与显式单次修复。
 *
 * @param props.repoId - 仓库标识。
 * @param props.prdPath - PRD 仓库相对路径。
 * @param props.issueNumber - 关联 GitHub Issue；无 Issue 时手动修复禁用。
 * @returns CI/CD 标签页内容。
 */
export function PrdCiView({ repoId, prdPath, issueNumber }: PrdCiViewProps) {
  const [loadedDelivery, setLoadedDelivery] = useState<PrdCiDeliveryState | null>(null);
  const [repairPending, setRepairPending] = useState(false);
  const requestKey = JSON.stringify([repoId, prdPath]);
  const delivery =
    loadedDelivery?.requestKey === requestKey ? loadedDelivery.delivery : null;

  const loadDelivery = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const loaded = await fetchPrdCiDelivery({ repoId, prdPath, signal });
        setLoadedDelivery({ requestKey, delivery: loaded });
      } catch (error) {
        if (signal?.aborted) {
          return;
        }
        toast.error(error instanceof Error ? error.message : "加载 CI/CD 状态失败。");
      }
    },
    [repoId, prdPath, requestKey],
  );

  useEffect(() => {
    const controller = new AbortController();
    const initialLoad = window.setTimeout(
      () => void loadDelivery(controller.signal),
      0,
    );
    const timer = setInterval(() => void loadDelivery(controller.signal), 30000);
    return () => {
      window.clearTimeout(initialLoad);
      controller.abort();
      clearInterval(timer);
    };
  }, [loadDelivery]);

  async function handleManualRepair() {
    setRepairPending(true);
    try {
      const result = await requestPrdCiRepair({ repoId, prdPath });
      if (result.requested) {
        toast.success(result.detail);
      } else {
        toast.warning(result.detail);
      }
      await loadDelivery();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "请求修复失败。");
    } finally {
      setRepairPending(false);
    }
  }

  if (!delivery) {
    return (
      <div className="space-y-2" data-testid="prd-ci-loading">
        <Skeleton className="h-6 w-48" />
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-2/3" />
      </div>
    );
  }

  return (
    <div className="space-y-3 text-sm" data-testid="prd-ci-view">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={STATUS_VARIANTS[delivery.status]} data-testid="prd-ci-status">
          {STATUS_LABELS[delivery.status]}
        </Badge>
        <span className="text-xs text-slate-500">
          第 {delivery.round_count}/{delivery.max_rounds} 轮 · 最近同步{" "}
          {formatLocalDateTime(delivery.last_synced_at)}
        </span>
        {delivery.pr_url ? (
          <Button size="sm" variant="outline" asChild>
            <a href={delivery.pr_url} target="_blank" rel="noreferrer" data-testid="prd-ci-pr-link">
              查看 GitHub 检查
            </a>
          </Button>
        ) : null}
      </div>

      {delivery.exhausted ? (
        <p className="text-xs text-red-600" data-testid="prd-ci-exhausted">
          {delivery.exhausted_reason}
        </p>
      ) : null}

      <div className="space-y-2" data-testid="prd-ci-problems">
        {delivery.problems.length === 0 ? (
          <p className="text-xs text-slate-500">
            {delivery.status === "failure"
              ? "GitHub 只返回了汇总状态；请到 GitHub 查看失败详情。"
              : "暂无失败检查。"}
          </p>
        ) : (
          delivery.problems.map((problem, index) => (
            <div
              key={`${problem.name}-${index}`}
              className="rounded-md border border-slate-200 p-2 dark:border-slate-800"
              data-testid="prd-ci-problem"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="truncate text-xs font-medium" title={problem.name}>
                  {problem.name}
                </span>
                {problem.url ? (
                  <a
                    href={problem.url}
                    target="_blank"
                    rel="noreferrer"
                    className="shrink-0 text-xs text-slate-500 underline"
                  >
                    查看
                  </a>
                ) : null}
              </div>
              <p className="mt-1 text-xs text-slate-500">{problem.summary}</p>
            </div>
          ))
        )}
      </div>

      {delivery.status === "failure" || delivery.status === "unavailable" ? (
        <Button
          size="sm"
          variant="outline"
          disabled={repairPending || issueNumber === null}
          onClick={() => void handleManualRepair()}
          data-testid="prd-ci-manual-repair"
        >
          {repairPending ? "请求中…" : "立即修复此问题（一次）"}
        </Button>
      ) : null}
    </div>
  );
}
