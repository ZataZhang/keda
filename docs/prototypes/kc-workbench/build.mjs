import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { build } from "../../../frontend-admin/node_modules/vite/dist/node/index.js";
import { readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL(".", import.meta.url));
const app = resolve(root, "../../../frontend-public");
const archive = execFileSync("uv", ["run", "--no-sync", "python", "evaluation_catalog.py"], {
  cwd: root,
  encoding: "utf8",
});
// 构建时读取本地静态能力注册表，不访问运行账本。
const capabilities = execFileSync(
  "uv",
  [
    "run",
    "--no-sync",
    "python",
    "-c",
    [
      "import json",
      "from backend.engines.agent_runner.workflow_capabilities import workflow_capability_catalog",
      "print(json.dumps([entry.model_dump(mode='json') for entry in workflow_capability_catalog().values()]))",
    ].join("\n"),
  ],
  { cwd: root, encoding: "utf8" },
);
await build({
  root,
  configFile: false,
  publicDir: false,
  resolve: {
    alias: {
      "@": app,
      ...Object.fromEntries(
        ["react-dom", "react", "lucide-react"].map((name) => [name, resolve(app, "node_modules", name)]),
      ),
    },
  },
  define: {
    __CAPABILITIES__: capabilities.trim(),
    __EVALUATION_ARCHIVE__: archive.trim(),
    "process.env.NODE_ENV": '"production"',
  },
  build: {
    outDir: "assets",
    emptyOutDir: false,
    lib: {
      entry: resolve(root, "workbench.jsx"),
      name: "Workbench",
      formats: ["iife"],
      fileName: () => "workbench.js",
    },
  },
});
// 清理第三方内嵌样式的空白行，确保静态产物可重复提交。
const bundle = resolve(root, "assets/workbench.js");
const source = await readFile(bundle, "utf8");
await writeFile(bundle, source.replace(/^[ \t]+$/gm, ""), "utf8");

// 静态预览地址会被反复打开，按内容更新资源地址，避免浏览器混用不同版本。
const entry = resolve(root, "index.html");
const html = await readFile(entry, "utf8");
const resources = /(?:href|src)="((?!\.\.\/)[\w./-]+\.(?:css|js))(?:\?v=[a-f0-9]+)?"/g;
let updated = html;
for (const [attribute, path] of html.matchAll(resources)) {
  const digest = createHash("sha256")
    .update(await readFile(resolve(root, path)))
    .digest("hex")
    .slice(0, 12);
  updated = updated.replace(attribute, attribute.split('"')[0] + '"' + path + "?v=" + digest + '"');
}
if (updated !== html) await writeFile(entry, updated, "utf8");
