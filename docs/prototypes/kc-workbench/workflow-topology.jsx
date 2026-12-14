import { WorkflowDiagram as Diagram } from "@/components/workflows/workflow-diagram";
import React, { useState, useRef, useEffect } from "react";
import { Bot, Wrench, Hourglass, Minus, Plus, Maximize, Minimize, Scan, ArrowLeft } from "lucide-react";
import { Panel } from "./shared";
import { byId, kinds, builtinFlows, builtinNames } from "./workflow-model";
import { states, duration } from "./samples";
function NodeInfo({ flow, node, open, close }) {
  const entry = byId[node.capability];
  return (
    <Panel title="节点详情" close={close}>
      <section className="wf-cap">
        <h2>{node.name}</h2>
        <a href={"#nodes/" + entry.id}>
          {kinds[node.kind]} · {entry.id} ↗
        </a>
        <p>{entry.description}</p>
        <p>
          重试预算 {node.retry_budget} 次
          {node.max_activations && " · 最多激活 " + node.max_activations + " 次"}
        </p>
        {["target", "source"].map((side, i) => {
          const edges = flow.edges.filter((edge) => edge[side] === node.id);
          return (
            <section key={side}>
              <h3>
                {i ? "下游条件" : "上游来源"} · {edges.length}
              </h3>
              {edges.map((edge) => {
                const neighbor = flow.nodes.find((n) => n.id === (i ? edge.target : edge.source));
                return (
                  <button
                    className="graph-hop"
                    key={edge.source + edge.on_result}
                    onClick={() => open(neighbor.id)}
                  >
                    <span>{neighbor.name}</span>
                    <code>{edge.on_result}</code>
                  </button>
                );
              })}
            </section>
          );
        })}
        <h3>输入绑定</h3>
        {Object.entries(node.inputs).map(([field, binding]) => (
          <p key={field}>
            <code>
              {field} ←{" "}
              {binding.node ? binding.node + "." + binding.output : binding.source || JSON.stringify(binding)}
            </code>
          </p>
        ))}
        <h3>恢复策略</h3>
        <code>{entry.recovery}</code>
      </section>
    </Panel>
  );
}

export function Topology({ flow, initial, replay, scope = "" }) {
  const [zoom, scale] = useState(1),
    [full, expand] = useState(false),
    [active, open] = useState(initial || "");
  const viewport = useRef(null),
    drag = useRef(null);
  const node = flow.nodes.find((n) => n.id === active);
  const compact = window.innerWidth < 700;
  const increment = compact ? 1 : 0.25;
  function resize(next) {
    const box = viewport.current;
    const center = [
      (box.scrollLeft + box.clientWidth / 2) / box.scrollWidth,
      (box.scrollTop + box.clientHeight / 2) / box.scrollHeight,
    ];
    scale(next);
    requestAnimationFrame(() =>
      box.scrollTo(
        box.scrollWidth * center[0] - box.clientWidth / 2,
        box.scrollHeight * center[1] - box.clientHeight / 2,
      ),
    );
  }
  useEffect(() => {
    const escape = (e) => {
      if (e.key === "Escape" && !document.querySelector("dialog[open]")) expand(false);
    };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, []);
  return (
    <section className={"topology" + (full ? " expanded" : "")}>
      <div className="bar">
        {replay ? (
          <>
            <div className="actions replay-tools">
              <button disabled={!replay.current.index} onClick={() => replay.jump(replay.current.index - 1)}>
                上一步
              </button>
              <select
                aria-label="回放阶段"
                value={replay.current.index}
                onChange={(e) => replay.jump(Number(e.target.value))}
              >
                {replay.steps.map((step) => (
                  <option key={step.index} value={step.index}>
                    {step.index + 1} / {replay.steps.length} · {step.name}
                  </option>
                ))}
              </select>
              <button
                disabled={replay.current.index === replay.steps.length - 1}
                onClick={() => replay.jump(replay.current.index + 1)}
              >
                下一步
              </button>
            </div>
          </>
        ) : (
          <>
            {" "}
            <a href={"#workflows" + (scope ? "/repo" + scope : "")}>
              <ArrowLeft /> 工作流
            </a>
            <select
              aria-label="内置工作流"
              value={flow.id}
              onChange={(e) => (location.hash = "workflows/graph/" + e.target.value)}
            >
              {builtinFlows.map((f) => (
                <option key={f.id} value={f.id}>
                  {builtinNames[f.id]}
                </option>
              ))}
            </select>
            <span>
              {flow.revision} · {flow.nodes.length} 个节点 · {flow.edges.length} 条条件
            </span>
          </>
        )}
        <div className="actions">
          <button
            aria-label="缩小"
            disabled={zoom <= (compact ? 1 : 0.5)}
            onClick={() => resize(Math.max(0.5, zoom - increment))}
          >
            <Minus />
          </button>
          <span>{zoom * 100}%</span>
          <button
            aria-label="放大"
            disabled={zoom >= (compact ? 6 : 3)}
            onClick={() => resize(zoom + increment)}
          >
            <Plus />
          </button>
          <button aria-label="适应画布" onClick={() => resize(1)}>
            <Scan />
          </button>
          <button aria-label={full ? "退出全屏" : "全屏"} onClick={() => expand(!full)}>
            {full ? <Minimize /> : <Maximize />}
          </button>
        </div>
      </div>
      <div
        className="graph-window"
        onDoubleClick={(e) => {
          if (!e.target.closest(".graph-block")) resize(zoom === 1 ? (compact ? 4 : 1.5) : 1);
        }}
        ref={viewport}
        onPointerDown={(e) => {
          if (e.pointerType === "touch" || e.target.closest(".graph-block") || e.button !== 0) return;
          const box = e.currentTarget;
          box.setPointerCapture(e.pointerId);
          drag.current = [e.clientX + box.scrollLeft, e.clientY + box.scrollTop];
        }}
        onPointerMove={(e) => {
          if (drag.current)
            e.currentTarget.scrollTo(drag.current[0] - e.clientX, drag.current[1] - e.clientY);
        }}
        onLostPointerCapture={() => (drag.current = null)}
      >
        <div style={{ width: zoom * 100 + "%" }}>
          <Diagram flow={flow} open={open} replay={replay&&{...replay,steps:replay.steps.map(step=>({...step,caption:states[step.status]})),nodes:new Map([...replay.nodes].map(([key,step])=>[key,{...step,caption:states[step.status]+" · "+duration(step.seconds)}]))}} />
        </div>
      </div>
      {replay ? (
        <p>示例阶段按内置定义映射。需求解读和编码实现合并到「实现」。无记录的节点无法判断是否执行。</p>
      ) : (
        <p>内置定义 · 点击节点查看条件与输入。放大后可拖动画布。相同起止点的多条条件合并显示。</p>
      )}
      {node && <NodeInfo flow={flow} node={node} open={open} close={() => open("")} />}
    </section>
  );
}
