import React from "react";
import { useConsole } from "./shared";

export const number = (n) => n.toLocaleString("en-US");
export const money = (n) => "$" + n.toFixed(3);

/** 任务与统计共用示例用量和估价口径，不读取在线账单。 */
export function estimate(task, rates) {
  const input = task.total * 328,
    output = task.total * 36;
  const [read, write] = rates[task.agent];
  const inputCost = (input * read) / 1e6,
    outputCost = (output * write) / 1e6;
  return { input, output, inputCost, outputCost, cost: inputCost + outputCost };
}

export function TaskCost({ task }) {
  const { rates } = useConsole();
  const { input, output, inputCost, outputCost, cost } = estimate(task, rates);
  return (
    <div className="cost-detail">
      <div className="summary">
        <b>估算成本</b>
        <strong>{money(cost)}</strong>
      </div>
      <div className="cost-strip" aria-hidden="true">
        <i style={{ width: cost ? (inputCost / cost) * 100 + "%" : 0 }} />
        <i style={{ width: cost ? (outputCost / cost) * 100 + "%" : 0 }} />
      </div>
      <table>
        <thead>
          <tr>
            <th>用量</th>
            <th>Token</th>
            <th>单价 / 百万</th>
            <th>估算成本</th>
          </tr>
        </thead>
        <tbody>
          {[
            ["输入", input, inputCost],
            ["输出", output, outputCost],
          ].map(([label, count, amount], i) => (
            <tr key={label}>
              <td>
                <i />
                {label}
              </td>
              <td>{number(count)}</td>
              <td>{money(rates[task.agent][i])}</td>
              <td>{money(amount)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p>{task.agent} · 示例用量按当前设置估算，非真实账单。</p>
      <a href="#stats">查看统计与成本 →</a>
    </div>
  );
}
