import { useState } from "react";
import { Button } from "@/components/ui/button";
import { ApiRequestError } from "@/lib/api/client";
import { previewRecovery, type RecoveryPreviewPlan } from "@/lib/api/console";
import type { RuntimeTaskEntry } from "@/lib/api/types";

const actions: Record<string, string> = {
  resume_evidence: "复查本地证据",
  resume_supervision: "接续监督",
  resume_publish: "接续发布流程",
  repair_code: "修复代码",
  request_human: "请人工核对",
  wait: "等待",
  reconcile: "核对执行状态",
};

/** 只展示工作流实际提供的版本，避免将当前 PR 版本当成历史成功版本。 */
function known(value?: string) {
  return value && value !== "unknown" ? value : "尚未核实";
}

/** 按需核对单项计划。父级在目标或快照变化时重新挂载，迟到响应不会写入新任务。 */
export function RecoveryPreview({ task }: { task: RuntimeTaskEntry }) {
  const [result, setResult] = useState<RecoveryPreviewPlan | string | null>(null);
  const [pending, setPending] = useState(false);

  /** 只在用户明确点击后请求，重复预览先清除上一次结果。 */
  async function loadPlan() {
    setPending(true);
    setResult(null);
    try {
      const plans = await previewRecovery(task.repo_id, [task.issue_number]);
      setResult(plans.find((plan) => plan.issue_number === task.issue_number) ?? "尚未核实");
    } catch (error) {
      setResult(error instanceof ApiRequestError && [404, 405].includes(error.status ?? 0)
        ? "当前版本不支持预览或仓库不可用"
        : "无法核实恢复计划，请检查访问权限和连接。");
    } finally {
      setPending(false);
    }
  }

  const budget = typeof result === "object" && result?.remaining_budget;
  return (
    <section className="space-y-2 break-words" aria-label="只读恢复计划">
      <Button type="button" variant="outline" size="sm" disabled={pending} onClick={loadPlan}>
        {pending ? "核对中…" : "预览恢复计划"}
      </Button>
      <div aria-live="polite">
        {typeof result === "string" ? result : result && (
          <>
            <p>工作流建议：{actions[result.action ?? ""] ?? "尚未核实"} · {result.reason}</p>
            <p>记录节点：{known(result.trusted_progress)}</p>
            <p>记录提交：{known(result.recorded_commit)}</p>
            <p>工作树提交：{known(result.observed_commit)}</p>
            <p>远端提交：{known(result.remote_commit)}</p>
            <p>监督修复额度：{budget && budget !== "unknown"
              ? `已用 ${budget.used}/${budget.limit}，剩余 ${budget.remaining}`
              : "尚未核实"}</p>
            <p>执行影响：{known(result.impact)}</p>
            {!result.safe && <p>不可批量执行：{result.skip_reason || result.reason}</p>}
            <p>仅预览，未认领或派发。</p>
          </>
        )}
      </div>
    </section>
  );
}
