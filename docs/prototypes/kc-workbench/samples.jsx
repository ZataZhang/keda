import { CircleCheck, CircleAlert, CircleDashed, CircleDot } from "lucide-react";
import { metadata } from "./task-table";
const states = ["待我处理", "进行中", "审查中", "已完成"];
const icons = [CircleAlert, CircleDashed, CircleDot, CircleCheck];
const tasks = [
  [599, "刷新修复后的交付证据", 0, "Codex", [12, 92, 58, 49, 9], "e471ad2"],
  [612, "同步仓库运行状态", 1, "Codex", [9, 68], "3ac824f"],
  [607, "回放 Runner 恢复场景", 2, "Claude", [21, 138, 79, 32], "97a300b"],
  [604, "优化长日志的增量读取", 1, "Claude", [16, 73, 46], "b5a101d"],
  [608, "避免重复检查相同提交", 3, "Codex", [17, 86, 71, 66, 8], "58c48fe"],
  [601, "保留失败任务的检查点", 3, "Claude", [6, 103, 57, 29, 4], "1bf8c67"],
  [596, "补齐跨仓库交接测试", 3, "Codex", [11, 93, 78, 25, 7], "5da60cc"],
  [594, "更新桌面端安装说明", 3, "Claude", [8, 31, 12, 18, 3], "95bea03"],
].map(([id, title, state, agent, times, sha]) => ({
  id,
  ...metadata(id),
  title,
  state,
  agent,
  times,
  sha,
  total: times.reduce((sum, t) => sum + t),
  Icon: icons[state],
}));
const phases = ["需求解读", "编码实现", "自动化测试", "独立审查", "刷新证据"];
const tabs = ["执行过程", "日志", "交付证据", "成本"];
const duration = (seconds) =>
  seconds < 60
    ? seconds + "s"
    : Math.floor(seconds / 60) + "m " + String(seconds % 60).padStart(2, "0") + "s";

export { tasks, states, phases, duration, tabs, icons };

/** 任务轨迹和工作流回放共用同一组阶段与状态。 */
export function taskSteps({ times, state }) {
  let elapsed = 0;
  return times.map((seconds, index) => {
    const start = elapsed;
    elapsed += seconds;
    const status = index === times.length - 1 ? state : 3;
    return { seconds, index, start, status, Mark: icons[status] };
  });
}
