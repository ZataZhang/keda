import {transitionKey} from "@/components/workflows/workflow-diagram";
import delivery from "../../../src/backend/engines/agent_runner/templates/workflows/delivery.json";
import discussion from "../../../src/backend/engines/agent_runner/templates/workflows/discussion.json";
import { phases, tasks, taskSteps } from "./samples";
import { estimate } from "./task-cost";

export const capabilities = __CAPABILITIES__;
export const byId = Object.fromEntries(capabilities.map((entry) => [entry.id, entry]));
export const builtinFlows = [delivery, discussion];
export const builtinNames = { delivery: "代码交付", discussion: "讨论与内容生成" };
export { delivery };
// 两个示例阶段共用同一实现节点，不能把需求解读误标为 Issue 认领。
const stageNodes = ["implement", "implement", "check", "verifier", "gate"];
export const flows = [
  {
    id: "content",
    name: "内容生成",
    version: 2,
    added: "wait.human_review",
    steps: [
      { name: "生成草稿", cap: "agent.lifecycle" },
      { name: "人工确认", cap: "wait.human_review", branch: "退回 → 生成草稿" },
      { name: "写入产物", cap: "runner.content_output" },
    ],
    diff: ["写入前增加人工确认。", "批准后写入，退回时携带反馈重新生成。"],
  },
  {
    id: "review",
    name: "PR 监督",
    version: 2,
    added: "runner.repair_pr",
    steps: [
      { name: "发布草稿", cap: "runner.publish_pr" },
      { name: "等待检查", cap: "runner.monitor_ci", branch: "未通过 → 修复 PR" },
      { name: "修复 PR", cap: "runner.repair_pr", branch: "重新检查 → 等待检查" },
    ],
    diff: ["检查未通过时允许进入修复节点。", "修复后重新等待检查，通过时直接结束。"],
  },
];
export const catalog = [
  ...builtinFlows.map((flow) => ({
    id: flow.id,
    name: builtinNames[flow.id],
    version: flow.revision,
    builtin: true,
    steps: flow.nodes.map((node) => ({ name: node.name, cap: node.capability, id: node.id })),
  })),
  ...flows,
];
export const references = (id) => catalog.filter((flow) => flow.steps.some((step) => step.cap === id));
export const kinds = { agent: "Agent", tool: "Tool", wait: "Wait" };
export const runSteps = (task) =>
  taskSteps(task).map((step) => {
    const node = stageNodes[step.index];
    return {
      ...step,
      name: phases[step.index],
      node,
      cap: delivery.nodes.find((entry) => entry.id === node).capability,
    };
  });

/** 只标记回放位置之前有阶段证据且在定义中直接相连的路径。 */
export function replayAt(steps, index) {
  const nodes = new Map(),
    path = new Set();
  for (const step of steps.slice(0, index + 1)) {
    const previous = steps[step.index - 1];
    if (previous && delivery.edges.some((edge) => edge.source === previous.node && edge.target === step.node))
      path.add(transitionKey(previous.node,step.node));
    nodes.set(step.node, { ...step, seconds: step.seconds + (nodes.get(step.node)?.seconds ?? 0) });
  }
  return { nodes, path, current: steps[index] };
}

/** 仅按已发生阶段分摊任务示例估价。 */
export const usageForStep = (task, step, rates) => (estimate(task, rates).cost * step.seconds) / task.total;
export function usage(id, rates) {
  const attempts = tasks.flatMap((task) =>
    runSteps(task)
      .filter((step) => step.cap === id)
      .map((step) => ({ task, step })),
  );
  const ended = attempts.filter(({ step }) => [0, 3].includes(step.status));
  return {
    attempts,
    ended: ended.length,
    passed: ended.filter(({ step }) => step.status === 3).length,
    seconds: attempts.reduce((sum, { step }) => sum + step.seconds, 0),
    cost: attempts.reduce((sum, { task, step }) => sum + usageForStep(task, step, rates), 0),
  };
}
