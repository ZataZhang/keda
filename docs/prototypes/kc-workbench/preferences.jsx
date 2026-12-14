import React, { useState } from "react";
import { ArrowRight, Check, RotateCcw } from "lucide-react";
import { Tabs, usePageState, useConsole } from "./shared";
import { tasks } from "./samples";
import { estimate, money } from "./task-cost";

export const defaultRates = { Codex: [2, 10], Claude: [3, 15] };
export const defaultNames = { Codex: "Codex", Claude: "Claude" };
const sections = ["Agent 管理", "成本估算", "关于与账户"];
const costFor = (rows, rates) => rows.reduce((sum, t) => sum + estimate(t, rates).cost, 0);

function PriceImpact({ rates, proposed }) {
  const current = costFor(tasks, rates),
    next = costFor(tasks, proposed);
  return (
    <>
      <strong>单价变更影响</strong>
      <p>按全部 {tasks.length} 条示例任务的相同用量试算</p>
      <div className="price-total" role="status">
        <span>{money(current)}</span>
        <ArrowRight />
        <b>{money(next)}</b>
      </div>
      {Object.keys(rates).map((agent) => {
        const group = tasks.filter((t) => t.agent === agent);
        return (
          <div key={agent} className="price-sample">
            <strong>{agent}</strong>
            <span>{money(costFor(group, rates))}</span>
            <ArrowRight />
            <b>{money(costFor(group, proposed))}</b>
          </div>
        );
      })}
      <p>
        {money(next) === money(current)
          ? "总额不变"
          : (next > current ? "预计增加 " : "预计减少 ") + money(Math.abs(next - current))}{" "}
        · 美元
      </p>
    </>
  );
}

export function Preferences({ request }) {
  const { agents, rename, rates, price, go } = useConsole();
  const [tab, select] = usePageState("settings.tab", sections[0]),
    [names, edit] = usePageState("settings.names", agents),
    [draft, change] = usePageState("settings.rates", rates),
    [saved, note] = useState(false);
  React.useEffect(() => {
    if (sections.includes(request?.term)) {
      select(request.term);
      note(false);
    }
  }, [request]);
  const identity = tab === sections[0];
  const labels = Object.fromEntries(Object.entries(names).map(([key, value]) => [key, value.trim()]));
  const proposal = Object.fromEntries(
    Object.entries(draft).map(([key, values]) => [key, values.map(Number)]),
  );
  const invalidName = (key) =>
    !labels[key] ||
    Object.keys(labels).some(
      (other) => other !== key && labels[other].toLowerCase() === labels[key].toLowerCase(),
    );
  const invalidRate = (value) => value === "" || !Number.isFinite(+value) || +value < 0;
  const nameError = Object.keys(names).some(invalidName);
  const priceError = Object.values(draft).flat().some(invalidRate);
  const invalid = identity ? nameError : priceError;
  const changes = [
    nameError || JSON.stringify(labels) !== JSON.stringify(agents),
    priceError || JSON.stringify(proposal) !== JSON.stringify(rates),
  ];
  const dirty = changes[sections.indexOf(tab)];
  function restore(defaults) {
    if (identity) edit(defaults ? defaultNames : agents);
    else change(defaults ? defaultRates : rates);
    note(false);
  }
  return (
    <>
      <Tabs
        names={sections}
        changed={changes}
        current={tab}
        select={(name) => {
          select(name);
          note(false);
        }}
      />
      {tab === sections[2] ? (
        <>
          <h2>KedaCode Console</h2>
          <p>本地交互原型 · 示例账户</p>
          <p>未连接真实凭据或账户。刷新会清空示例运行和设置草稿，浏览器中保存的视图与主题保留。</p>
        </>
      ) : (
        <div className="preferences-layout">
          <div className="prefs">
            <div className="bar">
              <strong>{identity ? "Agent 显示名称" : "估算单价"}</strong>
              <button onClick={() => restore(true)}>
                <RotateCcw />
                恢复默认值
              </button>
            </div>
            <p>
              {identity
                ? "修改评测预设的显示名称，保留执行器标识。"
                : "单位为美元 / 百万 Token。应用后重算示例任务费用，历史评测保留创建时的价格。"}
            </p>
            {Object.keys(agents).map((key) => (
              <div className="formgrid" key={key}>
                <strong>{key}</strong>
                {identity ? (
                  <label>
                    显示名称
                    <input
                      aria-label={key + " 显示名称"}
                      aria-invalid={invalidName(key)}
                      maxLength={32}
                      value={names[key]}
                      onChange={(e) => {
                        edit({ ...names, [key]: e.target.value });
                        note(false);
                      }}
                    />
                  </label>
                ) : (
                  draft[key].map((rate, i) => (
                    <label key={i}>
                      {i ? "输出" : "输入"}
                      <input
                        aria-label={key + (i ? " 输出" : " 输入")}
                        type="number"
                        step="any"
                        min="0"
                        aria-invalid={invalidRate(rate)}
                        value={rate}
                        onChange={(e) => {
                          change({
                            ...draft,
                            [key]: draft[key].map((n, j) => (i === j ? e.target.value : n)),
                          });
                          note(false);
                        }}
                      />
                    </label>
                  ))
                )}
              </div>
            ))}
            {invalid && (
              <p className="s0" role="alert">
                {identity ? "名称不能为空或重复。" : "请输入非负单价。"}
              </p>
            )}
            <div className="bar">
              <button
                className="primary"
                disabled={invalid || !dirty}
                onClick={() => {
                  if (identity) {
                    rename(labels);
                    edit(labels);
                  } else {
                    price(proposal);
                    change(proposal);
                  }
                  note(true);
                }}
              >
                应用到原型
              </button>
              <button disabled={!dirty} onClick={() => restore(false)}>
                放弃更改
              </button>
              {dirty ? <span>有未应用的更改</span> : saved && <span role="status">已应用到本次会话</span>}
            </div>
          </div>
          <section className="settings-preview">
            {identity ? (
              <>
                <strong>评测预设预览</strong>
                <p>创建新评测时显示</p>
                {Object.entries(labels).map(([key, name]) => (
                  <div className="name-preview" key={key}>
                    <Check />
                    <b>{name || "未命名"}</b>
                    <code>{key}</code>
                  </div>
                ))}
              </>
            ) : invalid ? (
              <p>修正单价后可查看试算结果。</p>
            ) : (
              <PriceImpact rates={rates} proposed={proposal} />
            )}
            <a
              href={identity ? "#evaluations" : "#stats"}
              onClick={(e) => {
                if (identity && !e.ctrlKey && !e.metaKey && !e.shiftKey) {
                  e.preventDefault();
                  go("evaluations", "预设");
                }
              }}
            >
              {identity ? "查看评测预设" : "查看统计"} →
            </a>
            <p>离开页面会保留草稿。只有应用后才会影响其他页面，刷新后重置。</p>
          </section>
        </div>
      )}
    </>
  );
}
