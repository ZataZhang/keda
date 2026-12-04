import type { RuntimeTaskEntry } from "@/lib/api/types";

const LOOP_LABEL_PREFIX = "loop/";

/** 从 Issue 标签中提取定时任务标识（形如 `loop/<id>`）；非定时任务返回 `null`。 */
export function extractLoopId(labels: readonly string[]): string | null {
  for (const label of labels) {
    if (label.startsWith(LOOP_LABEL_PREFIX) && label.length > LOOP_LABEL_PREFIX.length) {
      return label.slice(LOOP_LABEL_PREFIX.length);
    }
  }
  return null;
}

/** 判断看板任务是否由 `kc loop` 定时触发创建。 */
export function isLoopRuntimeTask(task: Pick<RuntimeTaskEntry, "labels">): boolean {
  return extractLoopId(task.labels) !== null;
}

/** 判断任务是否等待新一轮认领；此时运行字段属于历史，不代表本轮进度。 */
export function isQueuedRuntimeTask(task: RuntimeTaskEntry): boolean {
  return (
    task.status === "waiting" &&
    (task.waiting_reason === "queued" || isDependencyWaitingRuntimeTask(task) ||
      (!task.waiting_reason && task.labels.includes("agent/ready")))
  );
}

/** 判断任务是否尚未执行并在等待上游依赖。 */
export function isDependencyWaitingRuntimeTask(task: RuntimeTaskEntry): boolean {
  return task.status === "waiting" && task.waiting_reason === "dependency";
}
