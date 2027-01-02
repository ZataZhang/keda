// 只在离线原型构建中注入新增入口，锚点失效时停止，避免静默偏离真实看板。
import { build } from "../../../frontend-admin/node_modules/vite/dist/node/index.js";
import { fileURLToPath } from "node:url";
import { resolve } from "node:path";
import { readFile, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
const root = fileURLToPath(new URL(".", import.meta.url));
const app = resolve(root, "../../../frontend-public");
const require = createRequire(resolve(app, "package.json"));
const tw = require("@tailwindcss/postcss");
const postcss = createRequire(require.resolve("@tailwindcss/postcss"))(
  "postcss",
);
const from = resolve(app, "app/globals.css");
const css =
  (await readFile(from, "utf8")).replace(
    '"tailwindcss";',
    '"tailwindcss" source(none);',
  ) +
  '\n@source "../components";\n@source "../app";\n@source "../../docs/prototypes/runner-watchboard/decisions.jsx";';
const result = await postcss([tw({ base: app, optimize: true })]).process(css, {
  from,
});
await writeFile(
  resolve(root, "assets/decisions.css"),
  result.css.trim() +
    "\n" +
    (await readFile(resolve(root, "../assets/prototype-chrome.css"), "utf8")),
);
function swap(code, before, after) {
  if (!code.includes(before)) throw Error("请核对看板源码变化：" + before);
  return code.replace(before, after);
}
const plugin = {
  name: "offline-decisions",
  enforce: "pre",
  async load(id) {
    if (!id.startsWith(app + "/components/") || !id.endsWith(".tsx")) return;
    let source = await readFile(id, "utf8");
    if (id.endsWith("/runtime-task-list.tsx")) {
      source = swap(
        source,
        'if (statusFilter === "active")',
        'if (statusFilter === "decision") return task.needsDecision; if (statusFilter === "active")',
      );
      source = swap(
        source,
        '<option value="all">全部 · {tasks.length}</option>',
        '<option value="all">全部 · {tasks.length}</option><option value="decision">待我决定 · {tasks.filter(t=>t.needsDecision).length}</option>',
      );
      source = swap(
        source,
        "STATUS_PRESENTATION[statusFilter]?.label",
        'statusFilter==="decision" ? "待我决定" : STATUS_PRESENTATION[statusFilter]?.label',
      );
      // 将模拟筛选紧接在表格与分栏之后，真实批量恢复在此原型内不可用。
      const batch = source.match(/<BatchRecovery[\s\S]*?\/>/);
      if (!batch) throw Error("请核对批量恢复入口");
      source = swap(source, batch[0], "");
      const views =
        '{viewButtons && <div className="flex gap-1">{viewButtons}</div>}';
      source = swap(
        source,
        views,
        views +
          '<DecisionFilter active={statusFilter==="decision"} count={tasks.filter(t=>t.needsDecision).length} onClick={()=>setStatusFilter(statusFilter==="decision"?"active":"decision")}/>',
      );
      source = swap(
        source,
        "<MatchedText text={identity} query={query} />",
        '<MatchedText text={identity} query={query} />{task.needsDecision && <span className="ml-2 font-medium text-primary">{task.actionLabel}</span>}',
      );
      source += '\nimport {DecisionFilter} from "decision-controls";';
    }
    if (id.endsWith("/task-workspace.tsx")) {
      source = source
        .replaceAll('select("执行过程")', 'select("状态与操作")')
        .replace(
          'useState<TaskPanel>("执行过程")',
          'useState<TaskPanel>("状态与操作")',
        )
        .replaceAll("disabled={syncing}", "disabled");
    }
    if (id.endsWith("/task-inspector.tsx")) {
      source = swap(
        source,
        "onClick={() => select(name)}",
        'disabled={name!=="状态与操作" && name!=="执行过程"} onClick={() => select(name)}',
      );
      // 只保留真实详情头和页签，隐藏依赖在线接口的内容。
      const start = source.indexOf('      {panel === "状态与操作" ? (');
      if (start < 0) throw Error("请核对详情面板");
      source =
        source.slice(0, start) +
        '      {panel === "状态与操作" ? children : <p className="text-sm text-muted-foreground">{task.trace}</p>}\n    </article>\n  )\n}';
      source = swap(
        source,
        "aria-pressed={name === panel}",
        "aria-pressed={name === panel} ref={node=>{if(node && name===panel){const tabs=node.parentElement; tabs.scrollLeft=Math.max(0,node.offsetLeft-tabs.offsetLeft-tabs.clientWidth+node.offsetWidth+8)}}}",
      );
    }
    if (id.endsWith("/app-shell.tsx"))
      source = swap(source, "<UpdateBanner />", "");
    if (id.endsWith("/app-sidebar.tsx"))
      source = swap(
        source,
        "<ConsoleSearch pages={navItems} collapsed={collapsed} />",
        '<button disabled className="mb-3 w-full rounded-md border p-2 text-left text-xs text-muted-foreground">{collapsed?"⌘":"搜索　　　　⌘ K"}</button>',
      );
    return source;
  },
};
await build({
  root,
  configFile: false,
  publicDir: false,
  plugins: [plugin],
  resolve: {
    alias: {
      "@": app,
      "decision-controls": resolve(root, "decision-controls.jsx"),
      "next/link": resolve(root, "offline-link.jsx"),
      "next/image": resolve(root, "offline-image.jsx"),
      "next/navigation": resolve(root, "offline-route.js"),
      ...Object.fromEntries(
        ["react-dom", "react", "next-themes", "lucide-react"].map((name) => [
          name,
          resolve(app, "node_modules", name),
        ]),
      ),
    },
  },
  define: { "process.env.NODE_ENV": '"production"' },
  build: {
    outDir: "assets",
    emptyOutDir: false,
    lib: {
      entry: resolve(root, "decisions.jsx"),
      name: "Decisions",
      formats: ["iife"],
      fileName: () => "decisions.js",
    },
  },
});
