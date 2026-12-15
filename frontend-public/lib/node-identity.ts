import type { InvocationNode } from "./api/types"

/** 旧账本的候选能力不代表曾经执行了某个工作流。 */
export function nodeSource(identity?: InvocationNode | null) {
  switch (identity?.source) {
    case "runner":
      return "原生步骤"
    case "workflow":
      return "工作流实例"
    case "inferred":
      return "阶段推断"
    default:
      return "未关联"
  }
}
