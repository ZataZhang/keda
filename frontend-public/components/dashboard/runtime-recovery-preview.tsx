import { useState } from "react";
import { Button } from "@/components/ui/button";
import { formatLocalDateTime } from "@/lib/utils";
import { ApiRequestError } from "@/lib/api/client";
import { applyRecovery, previewRecovery, type RecoveryPreviewPlan } from "@/lib/api/console";
import type { RuntimeTaskEntry } from "@/lib/api/types";

const actions: Record<string, string> = {
  resume_check: "接续检查",
  repair_environment: "修复环境",
  resume_verifier: "重新独立验证",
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

/** 仅对工作流已核实的本地取证计划说明可沿用范围，其他动作不推断授权。 */
function RecoveryScope({ plan }: { plan: RecoveryPreviewPlan }) {
  const commits = [plan.recorded_commit, plan.observed_commit, plan.remote_commit]
    .filter((commit) => commit && commit !== "unknown");
  if (new Set(commits).size > 1) {
    return <p>提交不一致，请先核对版本。不能将历史成功视为当前版本已通过。</p>;
  }
  if (plan.safe && plan.action === "resume_evidence"
    && plan.recorded_commit && plan.recorded_commit !== "unknown"
    && plan.recorded_commit === plan.observed_commit) {
    return (
      <>
        <p>保留：当前提交与已有实现，不重新编写代码。</p>
        <p>重做：仅复查本地证据与脚本位置，仍需独立验证。</p>
      </>
    );
  }
  return <p>保留与重做范围尚未核实，请先核对工作流建议和执行影响。</p>;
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
    <section className="space-y-2 break-words" aria-label="恢复计划">
      <Button type="button" variant="outline" size="sm" disabled={pending} onClick={loadPlan}>
        {pending ? "核对中…" : "预览恢复计划"}
      </Button>
      <div aria-live="polite">
        {typeof result === "string" ? result : result && (
          <>
            <p>工作流建议：{actions[result.action ?? ""] ?? "尚未核实"} · {result.reason}</p>
            {result.last_success && <p>上次成功节点：{result.last_success.node} · {formatLocalDateTime(result.last_success.at)}
              {" · "}对应提交：{result.last_success.commit ?? "尚未核实"}</p>}
            <p>记录节点：{known(result.trusted_progress)}</p>
            <p>记录提交：{known(result.recorded_commit)}</p>
            <p>工作树提交：{known(result.observed_commit)}</p>
            <p>远端提交：{known(result.remote_commit)}</p>
            <p>监督修复额度：{budget && budget !== "unknown"
              ? `已用 ${budget.used}/${budget.limit}，剩余 ${budget.remaining}`
              : "尚未核实"}</p>
            <RecoveryScope plan={result} />
            <p>执行影响：{known(result.impact)}</p>
            {!result.safe && <p>不可批量执行：{result.skip_reason || result.reason}</p>}
            <p>仅预览，未认领或派发。预览不会更新续租记录。</p>
            {result.safe && result.plan_id && !task.sync_error && (
              <ConfirmRecovery key={result.plan_id} repo={task.repo_id} plans={[result]} single />
            )}
          </>
        )}
      </div>
    </section>
  );
}

/** 发送后只展示回执，未知结果须重新核对，禁止自动重发。 */
function ConfirmRecovery({ repo, plans, single = false }: {
  repo: string; plans: RecoveryPreviewPlan[]; single?: boolean;
}) {
  const [messages, setMessages] = useState<string[]>([]);
  const [pending, setPending] = useState(false);
  /** 受理与工作流最终状态分开，触发新一轮快照读取。 */
  async function confirm() {
    setPending(true);
    try {
      const rows = await applyRecovery(repo, plans, single);
      setMessages(rows.map((row) => row.status === "unknown"
        ? `#${row.issue_number} 结果未知，请核对回执，勿重复提交。`
        : `#${row.issue_number} ${row.applied ? "已受理" : "未受理"} · ${row.detail}`));
    } catch (error) {
      const status = error instanceof ApiRequestError ? error.status : 0;
      setMessages([status === 409 ? "计划已变化或无法核实，请重新预览。" :
        status === 403 ? "没有操作权限。" : "结果未知，请核对回执，勿重复提交。"]);
    } finally {
      setPending(false);
      window.dispatchEvent(new Event("kc:recovery-refresh"));
    }
  }
  return messages.length ? <div role="status">{messages.map((message) => <p key={message}>{message}</p>)}</div> : (
    <Button size="sm" type="button" disabled={pending} onClick={confirm}>
      {pending ? "正在复查…" : `确认复查 ${plans.length} 项本地证据`}
    </Button>
  );
}

/** 固定当前可见任务，只预览同一仓库中明确勾选的异常项。 */
export function BatchRecovery({ tasks }: { tasks: RuntimeTaskEntry[] }) {
  const [selected, setSelected] = useState<number[]>([]);
  const [plans, setPlans] = useState<RecoveryPreviewPlan[]>([]);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(false);
  const eligible = tasks.filter((task) => ["failed", "blocked"].includes(task.status) && !task.sync_error);
  if (eligible.length < 2 || new Set(tasks.map((task) => task.repo_id)).size !== 1) return null;
  const repo = eligible[0].repo_id;
  const safe = plans.filter((plan) => plan.safe && plan.plan_id);
  /** 过滤条件由父级键隔离，过期响应只能更新已卸载的组件。 */
  async function preview() {
    setPending(true);
    setError(false);
    try {
      const rows = await previewRecovery(repo, selected);
      if (rows.length !== selected.length || rows.some((row, i) => row.issue_number !== selected[i]))
        throw new Error("预览与选择不符");
      setPlans(rows);
    } catch {
      setError(true);
    } finally {
      setPending(false);
    }
  }
  return (
    <details className="w-full text-xs">
      <summary className="cursor-pointer py-1">批量恢复 · {repo}</summary>
      <div className="max-h-64 space-y-2 overflow-auto rounded-md border p-3">
        {!plans.length && eligible.map((task) => (
          <label key={task.issue_number} className="flex gap-2">
            <input type="checkbox" checked={selected.includes(task.issue_number)}
              disabled={pending || (selected.length >= 20 && !selected.includes(task.issue_number))}
              onChange={(event) => setSelected(event.target.checked ? [...selected, task.issue_number] :
                selected.filter((number) => number !== task.issue_number))} />
            #{task.issue_number} {task.issue_title}
          </label>
        ))}
        {error && <p role="alert">无法核实计划，请稍后重新预览。</p>}
        {!plans.length && <Button size="sm" variant="outline" disabled={!selected.length || pending} onClick={preview}>
          预览已选 {selected.length} 项
        </Button>}
        {plans.map((plan) => <p key={plan.issue_number}>#{plan.issue_number} · {plan.safe ? plan.impact : "跳过 · " + plan.reason}</p>)}
        {safe.length > 0 && <ConfirmRecovery repo={repo} plans={safe} />}
        {!pending && <Button size="sm" variant="ghost" onClick={() => { setPlans([]); setSelected([]); setError(false); }}>
          清空选择
        </Button>}
      </div>
    </details>
  );
}
