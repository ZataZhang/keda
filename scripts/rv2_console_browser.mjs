import assert from "node:assert/strict";
import { chromium } from "/private/tmp/kc-issue-510-playwright/node_modules/playwright/index.mjs";
import { mkdir, writeFile } from "node:fs/promises";

const consolePort = process.env.RV2_CONSOLE_PORT || "18321";
const baseUrl = `http://127.0.0.1:${consolePort}`;
const evidenceDirectory = new URL("../", import.meta.url);
const screenshotPath = new URL("../rv-2-loop-memory.png", import.meta.url);
const reportPath = new URL("../rv-2-console-browser.txt", import.meta.url);
const browser = await chromium.launch({ headless: true, args: ["--single-process"] });
const page = await browser.newPage({ viewport: { width: 1600, height: 1100 } });
const observedResponses = [];
page.on("response", (response) => {
  if (response.url().includes("/api/v1/agent-runner/console/loops")) {
    observedResponses.push({ status: response.status(), url: response.url() });
  }
});

try {
  const navigation = await page.goto(`${baseUrl}/app/dashboard/`, { waitUntil: "networkidle" });
  assert.equal(navigation?.status(), 200, "Dashboard static production route should load from FastAPI");
  await page.getByTestId("dashboard-view-loops").click();
  const memoryButton = page.getByTestId("loop-memory-open-rv2-fixture-loop");
  await memoryButton.waitFor({ state: "visible", timeout: 15000 });
  await memoryButton.click();
  const sheet = page.getByTestId("loop-memory-sheet");
  await sheet.waitFor({ state: "visible", timeout: 10000 });
  await page.getByText("真实运行结果已保存；摘要可能稍后更新，当前轮次不会等待学习。", { exact: true }).waitFor({ timeout: 10000 });
  assert.equal(await sheet.getByText("rv2-fixture-loop", { exact: true }).count(), 1);
  assert.equal(await sheet.getByText("本机 Loop 记忆", { exact: true }).count(), 1);
  await page.waitForTimeout(700);
  const sheetBounds = await sheet.boundingBox();
  assert(sheetBounds && sheetBounds.x < 1600 && sheetBounds.x + sheetBounds.width > 0, "Loop memory Sheet must be in the visible viewport");
  assert(observedResponses.some((response) => response.status === 200 && response.url.endsWith("/loops")));
  assert(observedResponses.some((response) => response.status === 200 && response.url.endsWith("/loops/rv2-fixture-loop/memory")));

  await page.evaluate(() => {
    const banner = document.createElement("div");
    banner.textContent = "真实入口验证：生产 Dashboard → 定时任务 → Loop 记忆 Sheet → FastAPI / SQLite";
    Object.assign(banner.style, {
      position: "fixed",
      zIndex: "2147483647",
      top: "8px",
      left: "8px",
      padding: "8px 12px",
      borderRadius: "8px",
      background: "#111827",
      color: "white",
      font: "600 14px system-ui",
      boxShadow: "0 2px 10px #0005",
    });
    document.body.appendChild(banner);
  });
  await page.screenshot({ path: screenshotPath.pathname, fullPage: false });

  const report = {
    result: "PASS",
    validation_layer: "生产 Next.js 静态构建由 FastAPI StaticFiles 实际托管；Playwright Chromium 真实点击 Dashboard 定时任务入口、打开 Radix Sheet，读取同源 FastAPI 与持久 SQLite 数据；未用 TestClient、API mock 或组件预览。仅 GitHub 与 Agent 边界在 RV-2 CLI 场景中使用本机 fixture。",
    route: `${baseUrl}/app/dashboard/`,
    interactions: [
      "导航到 Dashboard 并加载实际生产静态产物",
      "点击 data-testid=dashboard-view-loops 的定时任务入口",
      "点击真实 loop 行内的记忆按钮",
      "打开父级布局中的 Sheet 并读取真实 /loops/rv2-fixture-loop/memory API",
    ],
    assertions: {
      dashboard_status: navigation?.status(),
      loop_list_loaded: true,
      loop_memory_sheet_opened: true,
      pending_event_feedback_visible: true,
      sheet_bounds: sheetBounds,
      same_origin_api_responses: observedResponses,
    },
    screenshot: "rv-2-loop-memory.png",
  };
  await mkdir(evidenceDirectory, { recursive: true });
  await writeFile(reportPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
  process.stdout.write(`${JSON.stringify(report, null, 2)}\n`);
} finally {
  await browser.close();
}
