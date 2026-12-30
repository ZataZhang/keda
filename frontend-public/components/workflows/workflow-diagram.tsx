"use client"
import { type ReactNode, useId, useState } from "react"
import { Bot, Wrench, Hourglass, Layers, ChevronDown, ChevronRight } from "lucide-react"
import type { WorkflowDefinitionView } from "@/lib/api/types"
import {
  layoutWorkflowDefinition,
  type WorkflowEdgeLayout,
} from "@/components/agent-runner/workflow-graph-layout"

type Transition = WorkflowDefinitionView["edges"][number]
type Positions = Record<string, [number, number]>
type Wire = [string, number, number, "main" | "branch" | "return"]
type Step = { node: string; status: number; caption: string; index: number }
export type Playback = {
  nodes: Map<string, Step>
  current: Step
  steps: Step[]
  jump: (index: number) => void
  path: Set<string>
}
/** 复合键避免带短横线的节点 ID 冲突。 */
export const transitionKey = (source: string, target: string) => JSON.stringify([source, target])
const short = (label: string, limit: number) =>
  label.length > limit ? label.slice(0, limit - 1) + "…" : label

/** 自定义与旧版定义沿用生命周期页的拓扑排序与反馈通道。 */
function autoWire(edge: Transition, positions: Positions, route: WorkflowEdgeLayout): Wire {
  const [x, y] = positions[edge.source],
    [tx, ty] = positions[edge.target]
  const start = x + width,
    sy = y + height / 2,
    end = ty + height / 2
  const lane = route.routeY
  const d =
    lane === undefined
      ? `M${start} ${sy} C${start + 54} ${sy} ${tx - 54} ${end} ${tx} ${end}`
      : `M${start} ${sy}h18V${lane}H${tx - 18}V${end}H${tx}`
  return [
    d,
    (start + tx) / 2,
    lane ?? (sy + end) / 2 + route.labelOffsetY,
    route.route === "feedback" ? "return" : route.route === "exception" ? "branch" : "main",
  ]
}
const results: Record<string, string> = {
  retry: "重试",
  reuse: "复用",
  claimed: "已认领",
  success: "成功",
  passed: "通过",
  supervise: "接续监督",
  confirmed: "已确认",
  failed: "失败",
  approved: "批准",
  blocked: "阻塞",
  changed: "有变更",
  repairable: "可修复",
  ready: "就绪",
  created: "已创建",
  completed: "完成",
  wait_for_checks: "仍需等待",
  unchanged_success: "仍通过",
  repair_ci: "修复 CI",
  repair_review: "修复审查问题",
  rebase: "变基",
  resolve_conflict: "解决冲突",
  repaired: "已修复",
  marked: "已标记",
  issue: "Issue",
  prd: "PRD",
}
const width = 194,
  height = 80
const layout: Record<string, Positions> = {
  delivery: {
    claim: [40, 90],
    implement: [320, 90],
    check: [600, 90],
    verifier: [880, 90],
    gate: [1160, 90],
    fix: [600, 268],
    repair_evidence: [880, 268],
    closeout: [1160, 268],
    review: [1160, 498],
    publish: [880, 498],
    wait_for_ci: [600, 498],
    supervisor: [320, 498],
    recheck: [600, 746],
    human_input: [880, 746],
    repair_pr: [40, 498],
  },
  discussion: {
    claim: [140, 185],
    wait_for_discussion: [450, 185],
    deliberate: [760, 185],
    wait_for_rework: [1070, 185],
    content_issue: [1070, 420],
    create_issue: [760, 420],
    content_prd: [450, 420],
    create_prd: [140, 420],
  },
}
// 语义来自随包定义。为跨行与逆向连线保留独立通道，避免覆盖节点。
const lanes: Record<string, Wire> = {
  "implement-check": ["M417 90V54H636V90", 527, 54, "main"],
  "gate-check": ["M1257 90V42H697V90", 978, 42, "return"],
  "check-fix": ["M658 170V268", 658, 217, "branch"],
  "fix-check": ["M748 268V170", 748, 217, "return"],
  "verifier-repair_evidence": ["M977 170V268", 977, 217, "branch"],
  "gate-closeout": ["M1257 170V268", 1257, 217, "branch"],
  "repair_evidence-check": ["M977 348V382H561V153H600", 812, 382, "return"],
  "closeout-check": ["M1257 348V414H539V131H600", 1080, 414, "return"],
  "review-check": ["M1210 498V446H517V110H600", 846, 446, "return"],
  "gate-review": ["M1354 130H1396V472H1303V498", 1396, 302, "main"],
  "wait_for_ci-recheck": ["M770 578V746", 770, 704, "branch"],
  "recheck-repair_pr": ["M600 786H83V578", 342, 786, "branch"],
  "supervisor-wait_for_ci": ["M417 578V618H661V578", 535, 618, "return"],
  "repair_pr-wait_for_ci": ["M137 578V660H735V578", 359, 660, "return"],
}
/** 内置布局优先使用预留的回路通道。 */
function lineFor(edge: Transition, positions: Positions, routes = lanes): Wire {
  const [x, y] = positions[edge.source],
    [tx, ty] = positions[edge.target]
  const manual = routes[edge.source + "-" + edge.target]
  if (manual) return manual
  if (x !== tx && y !== ty) return autoWire(edge, positions, { edgeIndex: 0, route: "main", labelOffsetY: 0 })
  if (x === tx)
    return [
      "M" + (x + width / 2) + " " + (y + height) + "V" + ty,
      x + width / 2,
      (y + height + ty) / 2,
      "main",
    ]
  const start = x + (tx > x ? width : 0),
    end = tx + (tx > x ? 0 : width)
  return [
    "M" + start + " " + (y + height / 2) + "H" + end,
    (start + end) / 2,
    y + height / 2,
    edge.target === "repair_pr" ? "branch" : "main",
  ]
}

// 系统交付图采用紧凑列距，开发子图折行并给每条返修边预留独立通道。
const stageLayouts: Record<string, { positions: Positions; view: number[]; routes: Record<string, Wire> }> = {
  delivery: {
    positions: {
      claim: [22, 97],
      prepare: [278, 97],
      reuse: [534, 97],
      existing: [790, 22],
      implement: [790, 172],
      publish: [1046, 97],
    },
    view: [1262, 274],
    routes: {},
  },
  "commit-stages": {
    positions: {
      prepare: [24, 106],
      implement: [302, 106],
      check: [580, 106],
      prd: [858, 106],
      evidence: [858, 308],
      commit: [580, 308],
      verifier: [302, 308],
    },
    view: [1076, 412],
    routes: {
      "implement-implement": ["M336 106V76H387V106", 361, 76, "return"],
      "check-implement": ["M677 106V48H428V106", 552, 48, "return"],
      "prd-implement": ["M955 106V20H468V106", 772, 20, "return"],
      "evidence-implement": ["M895 308V218H468V186", 760, 218, "return"],
      "commit-implement": ["M677 308V249H428V186", 552, 249, "return"],
      "verifier-implement": ["M362 308V186", 362, 249, "return"],
    },
  },
  "pr-supervision": {
    positions: { handoff: [24, 24], supervisor: [302, 24], repair_pr: [580, 24], wait_for_ci: [302, 200], recheck: [580, 200], human_input: [858, 200] },
    view: [1076, 360],
    routes: {
      "handoff-recheck": ["M121 104V324H677V280", 248, 324, "main"],
      "supervisor-wait_for_ci": ["M358 104V200", 344, 148, "return"],
      "wait_for_ci-supervisor": ["M446 200V104", 456, 128, "main"],
      "repair_pr-wait_for_ci": ["M618 104V174H480V200", 555, 174, "return"],
      "recheck-repair_pr": ["M738 200V104", 738, 152, "branch"],
    },
  },
  publication: {
    positions: { push: [24, 24], review: [302, 24], publish: [580, 24] },
    view: [798, 128],
    routes: {},
  },
}

export type DiagramBranch = {
  expanded: boolean
  toggle: () => void
  content: ReactNode
}

const headerHeight = 48

/** 把展开组占用的空间和入口、出口一起纳入主图布局。坐标均为同一画布的逻辑像素。 */
function expandedDelivery(develop: boolean, publish: boolean, hasSupervision: boolean, supervise: boolean): (typeof stageLayouts)[string] {
  const commit = stageLayouts["commit-stages"]
  const release = stageLayouts.publication
  const left = 88,
    rail = 40,
    top = 180
  const entryX = left + commit.positions.prepare[0]
  const entryY = top + headerHeight + commit.positions.prepare[1] + height / 2
  const exitX = develop ? left + commit.positions.verifier[0] : 366
  const exitY = develop ? top + headerHeight + commit.positions.verifier[1] + height / 2 : top + height / 2
  const releaseTop = top + (develop ? headerHeight + commit.view[1] : height) + 52
  const targetX = left + release.positions.push[0]
  const targetY = releaseTop + (publish ? headerHeight + release.positions.push[1] : 0) + height / 2
  const reuseX = 644 + width / 2
  const releaseEnd = releaseTop + (publish ? headerHeight + release.view[1] : height)
  const reviewTop = releaseEnd + 76
  const reviewY = reviewTop + (supervise ? headerHeight + 24 : 0) + height / 2
  const releaseX = publish ? left + release.positions.publish[0] : targetX
  const reviewEnd = reviewTop + (supervise ? headerHeight + stageLayouts["pr-supervision"].view[1] : height)
  return {
    positions: {
      claim: [left, 24],
      prepare: [366, 24],
      reuse: [644, 24],
      existing: [922, 24],
      implement: [develop ? left : exitX, top],
      publish: [publish ? left : targetX, releaseTop],
      ...(hasSupervision ? { supervise: [supervise ? left : targetX, reviewTop] as [number, number] } : {}),
    },
    view: [left + commit.view[0] + 24, (hasSupervision ? reviewEnd : releaseEnd) + 24],
    routes: {
      "publish-supervise": [
        `M${releaseX + width / 2} ${targetY + height / 2}V${releaseEnd + 24}H${rail}V${reviewY + 16}H${targetX}`,
        releaseX, releaseEnd + 24, "main",
      ],
      "existing-supervise": [
        `M1116 64H1176V${releaseEnd + 52}H66V${reviewY - 20}H${targetX}`,
        948, releaseEnd + 52, "main",
      ],
      "reuse-implement": develop
        ? [`M${reuseX} 104V142H${rail}V${entryY}H${entryX}`, 492, 142, "main"]
        : [`M${reuseX} 104V${exitY}H${exitX + width}`, 650, exitY, "main"],
      "implement-publish": [
        `M${exitX} ${exitY}H${rail}V${targetY}H${targetX}`,
        rail,
        (exitY + targetY) / 2,
        "main",
      ],
    },
  }
}

const paths = { main: "主路径", branch: "异常分支", return: "回到上游" }
/** 用定义中的节点和条件绘图，记录仅影响回放高亮。 */
export function WorkflowDiagram({
  flow,
  open,
  replay,
  branches,
  embedded,
}: {
  flow: WorkflowDefinitionView
  open: (id: string) => void
  replay?: Playback
  branches?: Map<string, DiagramBranch>
  embedded?: boolean
}) {
  const [focus, highlight] = useState("")
  const markerPrefix = useId()
  const develop = !!branches?.get("implement")?.expanded
  const publish = !!branches?.get("publish")?.expanded
  const hasSupervision = flow.nodes.some((node) => node.capability === "delivery.supervise")
  const blocked = flow.id === "blocked" && (develop || publish)
  const stage = blocked || (flow.id === "delivery" && (develop || publish || hasSupervision))
      ? expandedDelivery(develop, publish, hasSupervision, !!branches?.get("supervise")?.expanded)
      : (flow.id === "pr-supervision" || flow.nodes.every((n) => n.capability.startsWith("delivery."))) && Object.hasOwn(stageLayouts, flow.id)
        ? stageLayouts[flow.id]
        : undefined
  if (blocked && stage) {
    // 解阻交付从准备直接进入提交，复用交付图的子图入口和出口。
    const { prepare, reuse, implement, publish: release } = stage.positions
    stage.positions = { claim: prepare, prepare: reuse, implement, publish: release }
    stage.routes["prepare-implement"] = stage.routes["reuse-implement"]
  }
  const compact = stage?.positions ?? layout[flow.id]
  const groups = flow.nodes.flatMap((node) => {
    const branch = branches?.get(node.id)
    if (!branch?.expanded) return []
    const child = stageLayouts[node.id === "implement" ? "commit-stages" : node.id === "supervise" ? "pr-supervision" : "publication"]
    const [x, y] = compact[node.id]
    return [{ id: node.id, x, y, w: child.view[0], h: child.view[1] + headerHeight, branch }]
  })
  const fixed =
    (stage !== undefined || Object.hasOwn(layout, flow.id)) &&
    flow.nodes.length === Object.keys(compact).length &&
    flow.nodes.every((n) => Object.hasOwn(compact, n.id)) &&
    flow.edges.every((edge) => {
      const [x, y] = compact[edge.source],
        [tx, ty] = compact[edge.target]
      return (
        (stage
          ? Object.hasOwn(stage.routes, edge.source + "-" + edge.target)
          : Object.hasOwn(lanes, edge.source + "-" + edge.target)) ||
        (stage && tx > x && tx - x <= 280 && Math.abs(ty - y) < height) ||
        (y === ty && Math.abs(x - tx) <= 310) ||
        (x === tx && ty > y && ty - y <= 240)
      )
    })
  const auto = fixed ? null : layoutWorkflowDefinition(flow)
  const positions: Positions = auto
    ? Object.fromEntries([...auto.positions].map(([id, p]) => [id, [p.x, p.y]]))
    : compact
  const view = auto ? [auto.width, auto.height] : (stage?.view ?? [1440, flow.id === "delivery" ? 866 : 700])
  const links = new Map<string, Transition & { outcomes: string[]; index: number }>()
  for (const [index, edge] of flow.edges.entries()) {
    const key = transitionKey(edge.source, edge.target)
    if (!links.has(key)) links.set(key, { ...edge, index, outcomes: [] })
    links.get(key)!.outcomes.push(edge.on_result)
  }
  const adjacent = new Set([focus])
  for (const edge of flow.edges)
    if ([edge.source, edge.target].includes(focus)) {
      adjacent.add(edge.source)
      adjacent.add(edge.target)
    }
  return (
    <svg
      viewBox={"0 0 " + view.join(" ")}
      y={embedded ? headerHeight : undefined}
      width={embedded ? view[0] : undefined}
      height={embedded ? view[1] : undefined}
      style={
        embedded
          ? undefined
          : {
              minWidth:
                fixed && stage
                  ? `calc(${view[0] * 0.69}px * var(--board-scale, 1))`
                  : auto
                    ? `calc(${Math.max(420, auto.width * 0.75)}px * var(--board-scale, 1))`
                    : undefined,
            }
      }
      className={embedded ? "embedded-map" : "topology-map"}
      aria-label={flow.id + "工作流"}
    >
      <defs>
        {Object.keys(paths).map((kind) => (
          <marker
            key={kind}
            id={markerPrefix + kind}
            markerUnits="userSpaceOnUse"
            markerWidth="10"
            markerHeight="10"
            refX="9"
            refY="5"
            orient="auto"
          >
            <path d="M0 0L10 5L0 10L2 5Z" className={"fill-" + kind} />
          </marker>
        ))}
      </defs>
      {groups.map(({ id, x, y, w, h }) => (
        <rect key={id} data-active={replay?.current.node === id} data-branch={id} x={x} y={y} width={w} height={h} rx={14} className="group-frame" />
      ))}
      {[...links].map(([key, edge]) => {
        const [d, x, centerY, kind] = auto
          ? autoWire(edge, positions, auto.edges[edge.index])
          : lineFor(edge, positions, stage?.routes)
        const y = edge.outcomes.length > 1 ? centerY - 18 : centerY
        const traced = replay?.path.has(key)
        const hot = traced || focus === edge.source || focus === edge.target
        const label =
          edge.outcomes.length > 1
            ? edge.outcomes.join(",") === "completed,failed"
              ? "完成 / 失败"
              : edge.outcomes.length + " 个条件"
            : Object.hasOwn(results, edge.on_result)
              ? results[edge.on_result]
              : short(edge.on_result, 10)
        const size = label.length * 12 + 12
        return (
          <g
            key={key}
            data-edge={edge.source + "-" + edge.target}
            className={"wire " + kind + (traced ? " traced" : "")}
            opacity={focus && !hot ? 0.36 : replay && !hot ? 0.32 : 1}
          >
            <title>{edge.outcomes.join(" / ")}</title>
            <path
              d={d}
              fill="none"
              stroke="currentColor"
              strokeWidth={hot ? 3 : 1.8}
              strokeLinejoin="round"
              markerEnd={"url(#" + markerPrefix + kind + ")"}
            />
            <rect x={x - size / 2} y={y - 11} width={size} height="22" rx="5" />
            <text x={x} y={y + 5} textAnchor="middle" fill="currentColor">
              {label}
            </text>
          </g>
        )
      })}
      {flow.nodes.map((node) => {
        const group = groups.find((group) => group.id === node.id)
        if (group)
          return (
            <g
              key={node.id}
              data-branch={node.id}
              className="inline-flow"
              transform={`translate(${group.x} ${group.y})`}
            >
              {group.branch.content}
            </g>
          )
        const [x, y] = positions[node.id]
        const recorded = replay?.nodes.get(node.id)
        const upcoming = !recorded && replay?.steps.find((step) => step.node === node.id)
        const available = recorded || upcoming
        const selected = replay?.current.node === node.id
        const branch = branches?.get(node.id)
        const activate = () => {
          if (available && !branch) replay?.jump(available.index)
          if (branch) {
            highlight("")
            branch.toggle()
          } else if (!available) open(node.id)
        }
        const Chevron = branch?.expanded ? ChevronDown : ChevronRight
        const Icon = branch ? Layers : { agent: Bot, tool: Wrench, wait: Hourglass }[node.kind]
        return (
          <g
            className={
              "graph-block " +
              node.kind +
              (replay ? (recorded ? " recorded state-" + recorded.status : " unknown") : "")
            }
            data-branch={branch ? node.id : undefined}
            aria-expanded={branch?.expanded}
            aria-current={selected ? "step" : undefined}
            key={node.id}
            transform={"translate(" + x + " " + y + ")"}
            tabIndex={0}
            role="button"
            aria-label={node.name}
            opacity={focus && !adjacent.has(node.id) ? 0.68 : 1}
            onMouseEnter={() => highlight(node.id)}
            onMouseLeave={() => highlight("")}
            onFocus={() => highlight(node.id)}
            onBlur={() => highlight("")}
            onClick={activate}
            onKeyDown={(e) => {
              if (["Enter", " "].includes(e.key)) {
                e.preventDefault()
                activate()
              }
            }}
          >
            <rect width={width} height={height} rx="10" className="graph-box" />
            <rect x="13" y="13" width="28" height="28" rx="7" className="kind-tile" />
            <Icon x="18" y="18" width="18" height="18" />
            {branch && <Chevron x="164" y="19" width="18" height="18" />}
            <text
              x="48"
              y="33"
              className="graph-title"
              textLength={stage && node.name.length > 9 ? 136 : undefined}
              lengthAdjust="spacingAndGlyphs"
            >
              {short(node.name, 12)}
            </text>
            <text x="15" y="62" className="graph-key">
              {recorded
                ? recorded.caption
                : replay
                  ? upcoming
                    ? "尚未回放"
                    : "无记录"
                  : branch
                    ? branch.expanded
                      ? "收起子流程"
                      : "展开子流程"
                    : short(
                        node.id +
                          (flow.loops?.find((loop) => loop.members.includes(node.id))
                            ? ` · ${flow.loops.find((loop) => loop.members.includes(node.id))?.id}`
                            : ""),
                        28,
                      )}
            </text>
          </g>
        )
      })}
      {fixed && !stage && flow.id === "delivery" && !replay && (
        <g transform="translate(45 259)">
          <text className="graph-caption" y="0">
            路径说明
          </text>
          {Object.entries(paths).map(([key, label], i) => (
            <g key={key} transform={"translate(0 " + (34 + i * 31) + ")"} className={"wire " + key}>
              <path
                d="M0 0H50"
                stroke="currentColor"
                strokeWidth="2"
                markerEnd={"url(#" + markerPrefix + key + ")"}
              />
              <text x="68" y="5" className="graph-note">
                {label}
              </text>
            </g>
          ))}
        </g>
      )}
    </svg>
  )
}
