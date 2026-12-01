import { readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";

const fixtureRoot = process.env.KC_WORKFLOW_RV_DIR;
test.skip(!fixtureRoot, "需要运行中的隔离工作流 CLI 和 Console fixture");
test.use({ storageState: { cookies: [], origins: [] } });

async function openRun(page: Page, runId: string) {
  const panel = page.getByTestId("workflow-run-detail");
  await panel.getByRole("textbox", { name: "工作流运行 ID" }).fill(runId);
  const reply = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname.replace(/\/$/, "") ===
      "/api/v1/agent-runner/workflow-runs/" + runId,
  );
  await panel.getByRole("button", { name: "读取运行" }).click();
  expect((await reply).status()).toBe(200);
  return panel;
}

test("rv-1 读取 CLI 保存的节点、版本与真实执行配置", async ({ page }) => {
  const dir = join(fixtureRoot!, "rv1");
  const facts = JSON.parse(await readFile(join(dir, "phase.json"), "utf8"));
  await page.goto("/app/repositories/lifecycle/");
  const graph = page
    .getByRole("heading", { name: facts.workflow_id, exact: true })
    .locator("..")
    .locator("..");
  await expect(graph).toContainText(facts.revision);
  await graph
    .getByRole("button", { name: "查看 安全评审 节点详情", exact: true })
    .click();
  await expect(
    page.getByText("检查工作流安全边界", { exact: false }).first(),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  const panel = await openRun(page, facts.run_id);
  const execution = panel.getByTestId(
    "workflow-node-execution-security-review",
  );
  await execution.getByText("有效 Agent 配置", { exact: true }).click();
  await expect(execution).toContainText(facts.agent.model);
  await expect(execution).toContainText(facts.agent.agent);
  await writeFile(join(dir, "captured"), "");
});

test("rv-2 同一监控在新调度进程接续后完成", async ({ page }) => {
  const dir = join(fixtureRoot!, "rv2");
  const phase = async () =>
    JSON.parse(await readFile(join(dir, "phase.json"), "utf8"));
  const before = await phase();
  expect(before.state).toBe("waiting");
  await page.goto(
    new URL("/app/repositories/lifecycle/", process.env.KC_WORKFLOW_MONITOR_URL)
      .href,
  );
  const panel = await openRun(page, before.run_id);
  const monitor = panel.getByTestId("workflow-node-execution-monitor");
  await expect(monitor).toContainText("waiting");
  await monitor.getByText("等待或核对位置", { exact: true }).click();
  await expect(monitor).toContainText("observation_cursor");
  await writeFile(join(dir, "waiting-captured"), "");
  await expect
    .poll(async () => (await phase()).state, { timeout: 65000 })
    .toBe("succeeded");
  expect((await phase()).run_id).toBe(before.run_id);
  await openRun(page, before.run_id);
  await expect(monitor).toContainText("completed");
  await expect(
    panel.getByTestId("workflow-node-execution-confirm"),
  ).toContainText("succeeded");
  await writeFile(join(dir, "completed-captured"), "");
});
