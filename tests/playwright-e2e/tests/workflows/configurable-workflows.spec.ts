import { execFile, spawn, type ChildProcess } from "node:child_process";
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { promisify } from "node:util";
import { expect, test, type Browser, type BrowserContext, type Page } from "@playwright/test";

const fixtureRoot = process.env.KC_WORKFLOW_GOAL_RV_DIR;
const evidenceRoot = process.env.KC_WORKFLOW_GOAL_EVIDENCE_DIR;
const repositoryRoot = process.env.KC_WORKFLOW_GOAL_REPO_DIR;
const implementationRoot = process.env.KC_WORKFLOW_GOAL_IMPLEMENTATION_ROOT;
const apiRoot = process.env.KC_WORKFLOW_GOAL_API_ROOT;
const executeFile = promisify(execFile);

type DefinitionPayload = {
  definition: {
    revision: string;
    nodes: { parameters: { goal?: { objective?: string } } }[];
  };
};

type GoalPayload = {
  driver: string;
  requested_strategy: string;
  capabilities: { managed: { actual_version: string } };
  stop_reasons: string[];
  session_id: string;
};

type RunPayload = {
  run: { revision: string; state: string };
  executions: {
    state: string;
    checkpoint?: { live_session?: { session_id?: string } };
    outputs: { goal?: GoalPayload };
  }[];
};

type RunListPayload = { runs: { run_id: string }[] };
type ControlPayload = { receipt: { status: string } };

test.skip(
  !fixtureRoot || !evidenceRoot || !repositoryRoot || !implementationRoot || !apiRoot,
  "需要运行中的隔离工作流 CLI、仓库和 Console fixture",
);
test.use({ storageState: { cookies: [], origins: [] } });

function negative(item: string): boolean {
  return process.env.KC_WORKFLOW_GOAL_NEGATIVE === item;
}

async function phase(item: string): Promise<Record<string, string>> {
  return JSON.parse(await readFile(join(fixtureRoot!, item, "phase.json"), "utf8")) as Record<string, string>;
}

async function runCli(args: string[], allowedCodes = [0, 1, 5]) {
  const completed = await executeFile(
    "uv",
    ["run", "--project", implementationRoot!, "kc", ...args],
    {
      cwd: repositoryRoot,
      env: process.env,
      timeout: 300_000,
      maxBuffer: 16 * 1024 * 1024,
    },
  ).catch((error: Error & { code?: number; stdout?: string; stderr?: string }) => {
    if (typeof error.code === "number" && allowedCodes.includes(error.code)) return error;
    throw error;
  });
  return completed.stdout!.trim();
}

async function runShow(runId: string): Promise<RunPayload> {
  const output = await runCli(["workflow", "run-show", runId, "--repo", ".", "--json"]);
  return JSON.parse(output) as RunPayload;
}

function nestedCommand(value: unknown): string | undefined {
  if (Array.isArray(value)) {
    for (const child of value) {
      const command = nestedCommand(child);
      if (command) return command;
    }
  } else if (value && typeof value === "object") {
    for (const [key, child] of Object.entries(value)) {
      if (key === "command" && typeof child === "string") return child;
      const command = nestedCommand(child);
      if (command) return command;
    }
  }
  return undefined;
}

async function api<T>(path: string): Promise<T> {
  const response = await fetch(`${apiRoot}${path}`);
  if (response.status !== 200) throw new Error(await response.text());
  return (await response.json()) as T;
}

async function selectWorkflow(page: Page, facts: Record<string, string>) {
  await page.goto("/app/workflows/");
  await page.getByLabel("工作流仓库").selectOption(facts.repo_id);
  const row = page.getByRole("row").filter({ hasText: facts.workflow_id }).first();
  await row.getByRole("button", { name: facts.workflow_id, exact: true }).click();
  await page.getByRole("button", { name: "撰写周报", exact: true }).click();
  await expect(page.getByRole("heading", { name: "撰写周报", exact: true })).toBeVisible();
}

async function openRun(page: Page, runId: string, repoId: string) {
  await page.goto(`/app/workflows/?repo=${encodeURIComponent(repoId)}&tab=runs&run=${encodeURIComponent(runId)}`);
  await expect(page.getByText(runId, { exact: true }).first()).toBeVisible();
}

async function saveGoal(page: Page) {
  const responsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "PATCH" &&
      new URL(response.url()).pathname.replace(/\/$/, "") ===
        "/api/v1/agent-runner/workflows/goal-demo/nodes/write",
  );
  await page.getByRole("button", { name: "保存新版本", exact: true }).click();
  return responsePromise;
}

async function capture(page: Page, filename: string) {
  await page.screenshot({ path: join(evidenceRoot!, filename), fullPage: true, animations: "disabled" });
}

async function newOperatorContext(
  browser: Browser,
  baseURL: string,
  options: { width?: number; dark?: boolean } = {},
): Promise<BrowserContext> {
  return browser.newContext({
    baseURL,
    viewport: { width: options.width ?? 1440, height: 1200 },
    colorScheme: options.dark ? "dark" : "light",
  });
}

function startDetachedWorkflow(facts: Record<string, string>): ChildProcess {
  const child = spawn(
    "uv",
    [
      "run",
      "--project",
      implementationRoot!,
      "kc",
      "workflow",
      "run",
      facts.workflow_id,
      "--repo-id",
      facts.repo_id,
      "--json",
    ],
    { cwd: repositoryRoot, env: process.env, detached: true, stdio: "ignore" },
  );
  child.unref();
  return child;
}

function stopDetachedWorkflow(child: ChildProcess) {
  if (child.pid) {
    try {
      process.kill(-child.pid, "SIGTERM");
    } catch {
      // 运行已经自然结束时无需额外清理。
    }
  }
}

test("rv-1 编辑自动策略，独立回读新旧运行版本与实际驱动", async ({ page, browser, baseURL }) => {
  test.setTimeout(300_000);
  const facts = await phase("rv1");
  await selectWorkflow(page, facts);
  await page.getByLabel("目标策略").selectOption("auto");
  await page.getByLabel("目标说明").fill("按本周合并记录写周报，列出来源并给出可核对缺口。");
  await page.getByLabel("预期产物").fill("reports/weekly.md");
  await expect(page.getByRole("button", { name: "保存新版本", exact: true })).toBeEnabled();
  const savedResponse = await saveGoal(page);
  expect(savedResponse.status()).toBe(200);
  const saved = (await savedResponse.json()) as DefinitionPayload;
  const savedRevision = saved.definition.revision;
  expect(savedRevision).not.toBe(facts.old_revision);
  await expect(page.getByText(`已保存新版本 ${savedRevision.slice(0, 12)}`, { exact: false })).toBeVisible();
  if (negative("rv-1")) {
    expect(savedRevision, "负控：错误要求保存后 revision 不变").toBe(facts.old_revision);
  }

  await runCli([
    "workflow",
    "run",
    facts.workflow_id,
    "--repo-id",
    facts.repo_id,
    "--json",
  ]);
  const runs = await api<RunListPayload>(`/workflow-runs?repo_id=${encodeURIComponent(facts.repo_id)}&workflow_id=${facts.workflow_id}`);
  const newRunId = runs.runs[0].run_id;
  const newRun = await runShow(newRunId);
  expect(newRun.run.revision).toBe(savedRevision);
  const newGoal = newRun.executions[0].outputs.goal!;
  expect(newGoal.driver).toBe("managed");
  expect(newGoal.requested_strategy).toBe("auto");
  expect(newGoal.capabilities.managed.actual_version).toBe("0.180.0");

  const fresh = await newOperatorContext(browser, baseURL!);
  const freshPage = await fresh.newPage();
  await openRun(freshPage, newRunId, facts.repo_id);
  await expect(freshPage.getByTestId("workflow-goal-usage")).toContainText("实际驱动 managed");
  await expect(freshPage.getByTestId("workflow-goal-usage")).toContainText("请求策略 auto");
  await expect(freshPage.getByTestId("workflow-goal-usage")).toContainText("缺口");
  await expect(freshPage.getByText(savedRevision.slice(0, 12), { exact: false }).first()).toBeVisible();
  await freshPage.getByText("节点输出与产物", { exact: true }).click();
  await expect(freshPage.locator("body")).not.toContainText(newGoal.session_id);
  const fullCommand = nestedCommand(newRun.executions[0].outputs);
  if (fullCommand) await expect(freshPage.locator("body")).not.toContainText(fullCommand);
  await expect(freshPage.locator("body")).not.toContainText("[agent tool] command");
  await expect(freshPage.locator("body")).toContainText("[已脱敏]");
  await capture(freshPage, "rv-1-version.png");
  await freshPage.getByTestId("workflow-goal-usage").scrollIntoViewIfNeeded();
  await capture(freshPage, "rv-1-review.png");
  await openRun(freshPage, facts.old_run_id, facts.repo_id);
  await expect(freshPage.getByText(facts.old_revision.slice(0, 12), { exact: false }).first()).toBeVisible();
  await capture(freshPage, "rv-1-old-run.png");
  const oldRun = await runShow(facts.old_run_id);
  expect(oldRun.run.revision).toBe(facts.old_revision);
  await fresh.close();
});

test("rv-2 未验证执行器与原生限制阻止保存，可显式返回单次", async ({ page }) => {
  const facts = await phase("rv2");
  await selectWorkflow(page, facts);
  await page.getByLabel("目标策略").selectOption("native");
  await expect(page.getByText("原生 Goal 无法在续轮前强制执行 max_turns", { exact: false }).first()).toBeVisible();
  const saveButton = page.getByRole("button", { name: "保存新版本", exact: true });
  await expect(saveButton).toBeDisabled();
  await capture(page, "rv-2-review.png");
  if (negative("rv-2")) {
    await expect(saveButton, "负控：错误要求不支持的原生模式可保存").toBeEnabled();
  }
  await page.getByLabel("Goal 执行器").fill("claude");
  await page.getByLabel("目标策略").selectOption("managed");
  await expect(page.getByText("OAuth 会话过期", { exact: false }).first()).toBeVisible();
  await expect(saveButton).toBeDisabled();
  await page.getByLabel("目标策略").selectOption("single");
  await expect(saveButton).toBeEnabled();
  const singleResponse = await saveGoal(page);
  expect(singleResponse.status()).toBe(200);
  const fresh = await api<DefinitionPayload>(`/workflows/goal-demo?repo_id=${encodeURIComponent(facts.repo_id)}`);
  expect(fresh.definition.nodes[0].parameters.goal).toBeUndefined();
});

test("rv-3 暂停回执后继续，取消返回零请求，确认后停止", async ({ browser, baseURL }) => {
  test.setTimeout(300_000);
  const facts = await phase("rv3");
  const context = await newOperatorContext(browser, baseURL!);
  const page = await context.newPage();
  const child = startDetachedWorkflow(facts);
  let runId = "";
  try {
    await expect
      .poll(async () => {
        const runs = await api<RunListPayload>(`/workflow-runs?repo_id=${encodeURIComponent(facts.repo_id)}&workflow_id=${facts.workflow_id}`);
        runId = runs.runs[0]?.run_id ?? "";
        return runId;
      }, { timeout: 30_000 })
      .not.toBe("");
    await openRun(page, runId, facts.repo_id);
    await expect
      .poll(async () => {
        const detail = await api<RunPayload>(`/workflow-runs/${runId}`);
        return detail.executions[0]?.checkpoint?.live_session?.session_id ?? "";
      }, { timeout: 60_000 })
      .not.toBe("");
    await page.reload();
    await expect(page.getByRole("button", { name: "请求暂停", exact: true })).toBeEnabled();
    await page.route("**/api/v1/agent-runner/workflow-runs/*/control", async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 500));
      await route.continue();
    });
    const pauseResponsePromise = page.waitForResponse(
      (response) => response.request().method() === "POST" && response.url().endsWith("/control"),
    );
    await page.getByRole("button", { name: "请求暂停", exact: true }).click();
    await expect(page.getByText("请求中，尚未显示为已生效。", { exact: true })).toBeVisible();
    if (negative("rv-3")) {
      await expect(page.getByTestId("control-pause"), "负控：错误要求回执前显示已生效").toContainText("已生效", { timeout: 100 });
    }
    const pauseResponse = await pauseResponsePromise;
    expect(((await pauseResponse.json()) as ControlPayload).receipt.status).toBe("applied");
    await expect.poll(async () => (await runShow(runId)).executions[0].state).toBe("waiting");
    await page.reload();
    await expect(page.getByText("waiting", { exact: true }).first()).toBeVisible();
    await expect(page.getByTestId("control-pause")).toContainText("已生效");
    await page.getByTestId("control-pause").scrollIntoViewIfNeeded();
    await capture(page, "rv-3-paused.png");

    await page.unroute("**/api/v1/agent-runner/workflow-runs/*/control");
    const resumeResponsePromise = page.waitForResponse(
      (response) => response.request().method() === "POST" && response.url().endsWith("/control"),
    );
    await page.getByRole("button", { name: "确认后继续", exact: true }).click();
    await expect.poll(async () => (await runShow(runId)).executions[0].state, { timeout: 60_000 }).toBe("running");

    const second = await newOperatorContext(browser, baseURL!);
    const secondPage = await second.newPage();
    await openRun(secondPage, runId, facts.repo_id);
    let cancelRequests = 0;
    secondPage.on("request", (request) => {
      if (request.method() === "POST" && request.url().endsWith("/control")) cancelRequests += 1;
    });
    await secondPage.getByRole("button", { name: "取消运行", exact: true }).click();
    await secondPage.getByRole("button", { name: "返回", exact: true }).click();
    expect(cancelRequests).toBe(0);
    await secondPage.getByRole("button", { name: "取消运行", exact: true }).click();
    await secondPage.keyboard.press("Escape");
    expect(cancelRequests).toBe(0);
    await secondPage.getByRole("button", { name: "取消运行", exact: true }).click();
    const cancelResponsePromise = secondPage.waitForResponse(
      (response) => response.request().method() === "POST" && response.url().endsWith("/control"),
    );
    await secondPage.getByRole("button", { name: "确认取消", exact: true }).click();
    expect(((await (await cancelResponsePromise).json()) as ControlPayload).receipt.status).toBe("applied");
    expect(cancelRequests).toBe(1);
    await expect.poll(async () => (await runShow(runId)).run.state).toBe("cancelled");
    await secondPage.reload();
    await expect(secondPage.getByText("已取消", { exact: true }).first()).toBeVisible();
    await expect(secondPage.getByTestId("control-pause")).toContainText("已生效");
    await expect(secondPage.getByTestId("control-resume")).toContainText("已生效");
    await expect(secondPage.getByTestId("control-cancel")).toContainText("已生效");
    await secondPage.getByTestId("control-cancel").scrollIntoViewIfNeeded();
    await capture(secondPage, "rv-3-review.png");
    await resumeResponsePromise;
    await second.close();
  } finally {
    stopDetachedWorkflow(child);
    await context.close();
  }
});

test("rv-4 两浏览器并发保存，旧版本冲突且草稿不丢失", async ({ browser, baseURL }) => {
  const facts = await phase("rv4");
  const first = await newOperatorContext(browser, baseURL!, { width: 390, dark: true });
  const second = await newOperatorContext(browser, baseURL!, { width: 390, dark: true });
  const pageA = await first.newPage();
  const pageB = await second.newPage();
  await selectWorkflow(pageA, facts);
  await selectWorkflow(pageB, facts);
  await pageA.getByLabel("目标说明").fill("A 窗口保留的旧版本草稿");
  await pageB.getByLabel("目标说明").fill("B 窗口先保存的新版本");
  const savedB = await saveGoal(pageB);
  expect(savedB.status()).toBe(200);
  const latest = (await savedB.json()) as DefinitionPayload;
  const conflictA = await saveGoal(pageA);
  expect(conflictA.status()).toBe(409);
  await expect(pageA.getByLabel("目标说明")).toHaveValue("A 窗口保留的旧版本草稿");
  await expect(pageA.getByText(`服务端最新 revision：${latest.definition.revision}`, { exact: false })).toBeVisible();
  await pageA.getByText("对照最新节点与当前草稿", { exact: true }).click();
  await expect(pageA.getByText("B 窗口先保存的新版本", { exact: false }).last()).toBeVisible();
  if (negative("rv-4")) {
    await expect(pageA.getByLabel("目标说明"), "负控：错误要求冲突后草稿被覆盖").toHaveValue(
      "B 窗口先保存的新版本",
    );
  }
  await pageA.getByRole("button", { name: "保留草稿并采用最新版本", exact: true }).scrollIntoViewIfNeeded();
  await capture(pageA, "rv-4-review.png");
  await pageA.getByRole("button", { name: "保留草稿并采用最新版本", exact: true }).click();
  await expect(pageA.getByLabel("目标说明")).toHaveValue("A 窗口保留的旧版本草稿");
  const fresh = await api<DefinitionPayload>(`/workflows/goal-demo?repo_id=${encodeURIComponent(facts.repo_id)}`);
  expect(fresh.definition.revision).toBe(latest.definition.revision);
  expect(fresh.definition.nodes[0].parameters.goal!.objective).toBe("B 窗口先保存的新版本");
  await first.close();
  await second.close();
});

test("rv-5 断连待核对与轮次上限分别呈现，均无盲目重跑", async ({ page }) => {
  const facts = await phase("rv5");
  await openRun(page, facts.disconnected_run_id, facts.repo_id);
  await expect(page.getByText("待核对", { exact: true }).first()).toBeVisible();
  await expect(page.getByTestId("workflow-goal-usage")).toContainText("待核对");
  await expect(page.getByRole("button", { name: /重跑|重试/ })).toHaveCount(0);
  await expect(page.getByTestId("workflow-three-counters")).toContainText("节点内轮次");
  if (negative("rv-5")) {
    await expect(page.getByRole("button", { name: /重跑|重试/ }), "负控：错误要求待核对运行提供重跑").not.toHaveCount(0);
  }
  await page.getByTestId("workflow-goal-usage").scrollIntoViewIfNeeded();
  await capture(page, "rv-5-review.png");
  expect((await runShow(facts.disconnected_run_id)).run.state).toBe("needs_reconciliation");

  await openRun(page, facts.limited_run_id, facts.repo_id);
  await expect(page.getByTestId("workflow-goal-usage")).toContainText("max_turns");
  await expect(page.getByTestId("workflow-goal-usage")).toContainText("剩余 0 轮");
  await expect(page.getByRole("button", { name: /重跑|重试/ })).toHaveCount(0);
  await page.getByTestId("workflow-goal-usage").scrollIntoViewIfNeeded();
  await capture(page, "rv-5-limit.png");
  const limited = await runShow(facts.limited_run_id);
  expect(limited.executions[0].outputs.goal!.stop_reasons).toContain("max_turns");
});
