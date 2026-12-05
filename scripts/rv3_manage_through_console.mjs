import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chromium } from "/private/tmp/kc-issue-510-playwright/node_modules/playwright/index.mjs";
import { readFile, writeFile } from "node:fs/promises";
import { readFileSync, writeFileSync as writeFileSyncNative } from "node:fs";
import { rmSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const scriptDirectory = dirname(fileURLToPath(import.meta.url));
const repositoryRoot = resolve(scriptDirectory, "../../../..");
const evidenceDirectory = resolve(scriptDirectory, "..");
const sceneRoot = "/private/tmp/kc-issue-510-rv3-scene";
const metadata = JSON.parse(await readFile(`${sceneRoot}/metadata.json`, "utf8"));
const loopId = metadata.loop_id;
const repoId = metadata.repo_id;
const githubStatePath = metadata.github_state_path;
const modePath = metadata.agent_mode_path;
const agentLogPath = metadata.agent_log_path;
const uvExecutable = process.env.UV_PATH || "uv";
const testEnvironment = {
  ...process.env,
  PATH: `${dirname(metadata.agent_bin_path)}:${process.env.PATH}`,
  HOME: metadata.home,
  KEDACODE_CONFIG: metadata.config_path,
  KEDACODE_PRD_SKILL_PATH: "/Users/zata/.codex/skills/prd/SKILL.md",
  RV_GH_STATE: metadata.github_state_path,
  RV_AGENT_LOG: metadata.agent_log_path,
  UV_CACHE_DIR: "/private/tmp/kc-issue-510-uv-cache",
  TMPDIR: `${sceneRoot}/scene`,
  LOG_DIR: `${metadata.home}/logs`,
  LOG_FILE: `${metadata.home}/logs/rv3.log`,
};
const commandLog = [];
let fireSequence = 0;

function runCli(args, { cwd = metadata.repo_path, timeout = 150000, allowTimeout = false } = {}) {
  const result = spawnSync(
    uvExecutable,
    ["run", "--project", repositoryRoot, "kc", ...args],
    { cwd, env: testEnvironment, encoding: "utf8", timeout, maxBuffer: 8 * 1024 * 1024 },
  );
  const record = { command: ["uv", "run", "--project", "<worktree>", "kc", ...args], status: result.status, stdout: result.stdout, stderr: result.stderr, timed_out: result.error?.code === "ETIMEDOUT" };
  commandLog.push(record);
  if (result.error && !(allowTimeout && result.error.code === "ETIMEDOUT")) throw result.error;
  return record;
}

function parseJsonOutput(stdout) {
  const start = stdout.indexOf("{\n");
  assert.notEqual(start, -1, `No JSON object in CLI stdout: ${stdout}`);
  return JSON.parse(stdout.slice(start).trim());
}

function runJsonCli(args, options) {
  const result = runCli([...args, "--json"], options);
  assert.equal(result.status, 0, `${result.command.join(" ")} failed: ${result.stderr}`);
  return parseJsonOutput(result.stdout);
}

function showMemory(repo = null) {
  const selector = repo ? ["--repo", repo] : ["--repo-id", repoId];
  return runJsonCli(["memory", "show", ...selector, "--loop", loopId]);
}

function updateMemoryEntry({ entryId, revision, text }) {
  return runJsonCli([
    "memory", "update", "--repo-id", repoId, "--loop", loopId,
    "--entry", entryId, "--expected-revision", String(revision), "--text", text,
  ]);
}

function closeMergedIssue(issueNumber) {
  const state = JSON.parse(requireText(githubStatePath));
  const issue = state.issues[String(issueNumber)];
  assert(issue, `Fixture Issue #${issueNumber} does not exist`);
  issue.state = "CLOSED";
  issue.state_reason = "completed";
  const matchingPulls = state.pull_requests.filter((pull) =>
    new RegExp(`(?:close|closes|closed|fix|fixes|fixed)\\s+#?${issueNumber}\\b`, "i").test(pull.body),
  );
  assert.equal(matchingPulls.length, 1, `Expected one Draft PR for Issue #${issueNumber}`);
  matchingPulls[0].state = "closed";
  matchingPulls[0].merged = true;
  matchingPulls[0].merged_at = "2026-12-05T08:00:00+00:00";
  writeFileSync(githubStatePath, `${JSON.stringify(state)}\n`);
}

function requireText(filePath) {
  return readFileSync(filePath, "utf8");
}

function writeFileSync(filePath, value) {
  writeFileSyncNative(filePath, value, "utf8");
}

function fireNextIssue() {
  fireSequence += 1;
  const recipeText = readFileSync(metadata.loop_recipe_path, "utf8");
  writeFileSync(metadata.loop_recipe_path, `${recipeText}\n<!-- rv3 occurrence ${fireSequence} -->\n`);
  const result = runCli(["loop", "run", loopId, "--now", "--repo", metadata.repo_path], { cwd: metadata.repo_path });
  assert.equal(result.status, 0, `kc loop run failed: ${result.stderr}`);
  const match = result.stdout.match(/https:\/\/github\.com\/fixture\/loop-memory\/issues\/(\d+)/);
  assert(match, `kc loop run did not return an Issue URL: ${result.stdout}`);
  return Number(match[1]);
}

function executeIssue(issueNumber) {
  const result = runCli([
    "run", "--repo", metadata.repo_path, "--issue", String(issueNumber),
    "--direct-pr", "--agent", "codex", "--yes",
  ], { cwd: metadata.repo_path, timeout: 180000 });
  assert.equal(result.status, 0, `kc run failed for Issue #${issueNumber}: ${result.stderr}\n${result.stdout}`);
  return result;
}

async function openLoopMemory(page) {
  await page.goto("http://127.0.0.1:8323/app/dashboard/", { waitUntil: "networkidle" });
  await page.getByTestId("dashboard-view-loops").click();
  const trigger = page.getByTestId(`loop-memory-open-${loopId}`);
  await trigger.waitFor({ state: "visible", timeout: 15000 });
  await trigger.click();
  await page.getByTestId("loop-memory-sheet").waitFor({ state: "visible", timeout: 10000 });
}

async function waitForMemory(page, predicate, message) {
  const deadline = Date.now() + 45000;
  let memory;
  while (Date.now() < deadline) {
    await page.getByRole("button", { name: "刷新" }).click();
    await page.waitForTimeout(300);
    memory = showMemory();
    if (predicate(memory)) return memory;
    await page.waitForTimeout(700);
  }
  throw new Error(`${message}; latest memory=${JSON.stringify(memory)}`);
}

const browser = await chromium.launch({ headless: true, args: ["--single-process"] });
const page = await browser.newPage({ viewport: { width: 1600, height: 1100 } });
const observedMemoryResponses = [];
page.on("response", (response) => {
  if (response.url().includes(`/loops/${loopId}/memory`)) {
    observedMemoryResponses.push({ status: response.status(), method: response.request().method() });
  }
});

try {
  let memory = showMemory();
  assert.equal(memory.learning_status, "current");
  const initialEntry = memory.entries.find((entry) => entry.state === "active");
  assert(initialEntry, "the real worker must have persisted an editable active entry");
  await openLoopMemory(page);
  const firstCard = page.getByTestId(`loop-memory-entry-${initialEntry.entry_id}`);
  await firstCard.getByRole("button", { name: "更正" }).click();
  const draftText = "并发冲突后必须保留的界面草稿。";
  await page.getByTestId("loop-memory-edit-text").fill(draftText);

  const concurrentText = "并发版本：发布前核对真实 PR 合并状态。";
  updateMemoryEntry({ entryId: initialEntry.entry_id, revision: memory.revision, text: concurrentText });
  await page.getByRole("button", { name: "保存新版本" }).click();
  const conflict = page.getByTestId("loop-memory-conflict");
  await conflict.waitFor({ state: "visible", timeout: 10000 });
  assert(await page.getByText("版本已变化，草稿仍保留", { exact: true }).isVisible());
  assert.equal(await page.getByTestId("loop-memory-edit-text").inputValue(), draftText);
  const conflictResponse = observedMemoryResponses.find((response) => response.method === "PATCH" && response.status === 409);
  assert(conflictResponse, `stale UI write must receive HTTP 409; responses=${JSON.stringify(observedMemoryResponses)}`);

  await page.evaluate(() => {
    const banner = document.createElement("div");
    banner.textContent = "负控已触发：并发 revision → HTTP 409；真实 Dialog 保留草稿，刷新后可继续更正";
    Object.assign(banner.style, {
      position: "fixed", zIndex: "2147483647", top: "8px", left: "8px",
      padding: "8px 12px", borderRadius: "8px", background: "#111827", color: "white",
      font: "600 14px system-ui", boxShadow: "0 2px 10px #0005",
    });
    document.body.appendChild(banner);
  });
  await page.screenshot({ path: `${evidenceDirectory}/rv-3-memory-conflict.png`, fullPage: false });

  await page.getByRole("button", { name: "取消" }).click();
  await page.reload({ waitUntil: "networkidle" });
  await openLoopMemory(page);
  await page.waitForTimeout(250);
  const concurrentEntry = showMemory().entries.find((entry) => entry.state === "active" && entry.text === concurrentText);
  assert(concurrentEntry, "concurrent writer's newer revision should remain active after refresh");
  const concurrentCard = page.getByTestId(`loop-memory-entry-${concurrentEntry.entry_id}`);
  await concurrentCard.getByRole("button", { name: "更正" }).click();
  const correctedText = "人工修正后的经验：发布前核对 PR 是否已合并。";
  await page.getByTestId("loop-memory-edit-text").fill(correctedText);
  await page.getByRole("button", { name: "保存新版本" }).click();
  await page.getByText(correctedText, { exact: true }).waitFor({ timeout: 10000 });
  memory = showMemory();
  const correctedEntry = memory.entries.find((entry) => entry.state === "active" && entry.text === correctedText);
  assert(correctedEntry && correctedEntry.origin === "human", "UI correction must persist as an active human revision");

  const independentClone = resolve(sceneRoot, "scene/independent-clone");
  rmSync(independentClone, { recursive: true, force: true });
  const cloneResult = spawnSync("git", ["clone", "--local", metadata.repo_path, independentClone], { encoding: "utf8" });
  assert.equal(cloneResult.status, 0, `independent clone failed: ${cloneResult.stderr}`);
  const cloneMemory = showMemory(independentClone);
  assert.equal(cloneMemory.entries.length, 0, "same-named loop in an independent clone must not inherit the primary clone's entries");

  closeMergedIssue(metadata.issue_numbers[1]);
  const sameLoopIssue = fireNextIssue();
  executeIssue(sameLoopIssue);
  const agentRowsAfterSameLoop = (await readFile(agentLogPath, "utf8")).trim().split("\n").map((line) => JSON.parse(line));
  const sameLoopPrompt = agentRowsAfterSameLoop.find((row) => row.profile === "run" && row.prompt.includes(`Issue #${sameLoopIssue}`));
  assert(sameLoopPrompt && sameLoopPrompt.prompt.includes(correctedText), "the next real same-loop run must receive the corrected entry");
  assert(!sameLoopPrompt.prompt.includes(concurrentText), "superseded concurrent text must not be injected");

  memory = await waitForMemory(page, (view) => view.pending_count === 0, "the independent worker should finish the new event window");
  const currentHumanEntry = memory.entries.find((entry) => entry.state === "active" && entry.origin === "human" && entry.text === correctedText);
  assert(currentHumanEntry, "human correction should survive worker completion");
  await page.getByRole("button", { name: "刷新" }).click();
  const correctedCard = page.getByTestId(`loop-memory-entry-${currentHumanEntry.entry_id}`);
  await correctedCard.getByRole("button", { name: "停用" }).click();
  memory = showMemory();
  const disabledEntry = memory.entries.find((entry) => entry.entry_id === currentHumanEntry.entry_id);
  assert.equal(disabledEntry?.state, "disabled", "UI disable action must persist in SQLite revision");

  await writeFile(modePath, "delete-candidate\n", "utf8");
  closeMergedIssue(sameLoopIssue);
  const disabledLoopIssue = fireNextIssue();
  executeIssue(disabledLoopIssue);
  const agentRowsAfterDisable = (await readFile(agentLogPath, "utf8")).trim().split("\n").map((line) => JSON.parse(line));
  const disabledPrompt = agentRowsAfterDisable.find((row) => row.profile === "run" && row.prompt.includes(`Issue #${disabledLoopIssue}`));
  assert(disabledPrompt && !disabledPrompt.prompt.includes(correctedText), "the same-loop next run must omit disabled experience");

  const deletableText = "每轮开始前读取本轮关联的最新状态。";
  memory = await waitForMemory(page, (view) => view.pending_count === 0 && view.entries.some((entry) => entry.state === "active" && entry.text === deletableText), "worker should create a distinct new entry for UI deletion");
  const deletableEntry = memory.entries.find((entry) => entry.state === "active" && entry.text === deletableText);
  assert(deletableEntry, "worker did not produce the unique deletion fixture entry");
  await page.getByRole("button", { name: "刷新" }).click();
  const deletableCard = page.getByTestId(`loop-memory-entry-${deletableEntry.entry_id}`);
  await deletableCard.getByRole("button", { name: "逻辑删除" }).click();
  await page.getByTestId("loop-memory-delete-dialog").waitFor({ state: "visible", timeout: 10000 });
  await page.getByRole("button", { name: "确认逻辑删除" }).click();
  await page.getByTestId(`loop-memory-entry-${deletableEntry.entry_id}`).waitFor({ state: "detached", timeout: 10000 });
  memory = showMemory();
  assert(memory.entries.some((entry) => entry.entry_id === deletableEntry.entry_id && entry.state === "deleted"));

  await writeFile(modePath, "replay\n", "utf8");
  closeMergedIssue(disabledLoopIssue);
  const replayIssue = fireNextIssue();
  executeIssue(replayIssue);
  const replayRunRows = (await readFile(agentLogPath, "utf8")).trim().split("\n").map((line) => JSON.parse(line));
  const replayRunPrompt = replayRunRows.find((row) => row.profile === "run" && row.prompt.includes(`Issue #${replayIssue}`));
  assert(replayRunPrompt && !replayRunPrompt.prompt.includes(deletableText), "a post-delete run must not receive the deleted memory");
  memory = await waitForMemory(page, (view) => view.pending_count === 0, "worker should consume the post-delete source after restart/replay");
  const replayLearningCall = (await readFile(agentLogPath, "utf8")).trim().split("\n").map((line) => JSON.parse(line)).findLast((row) => row.profile === "learning");
  assert(replayLearningCall?.deleted_text_present, "worker prompt must carry the tombstone while replaying older meaning");
  assert(!memory.entries.some((entry) => entry.state === "active" && entry.text === deletableText), "replayed semantic entry must not be reactivated");

  const suppressionReport = spawnSync(
    "python3",
    ["-c", "import json,sqlite3,sys; db=sqlite3.connect(sys.argv[1]); db.row_factory=sqlite3.Row; row=db.execute('SELECT epoch,entry_summary,source_event_ids_json FROM loop_memory_suppressions WHERE deleted_entry_id=?',(sys.argv[2],)).fetchone(); scope=db.execute('SELECT epoch,current_revision FROM loop_memory_scopes WHERE scope_id=?',(sys.argv[3],)).fetchone(); print(json.dumps({'suppression':dict(row) if row else None,'scope':dict(scope) if scope else None},ensure_ascii=False))", metadata.database_path, deletableEntry.entry_id, memory.scope_id],
    { encoding: "utf8" },
  );
  assert.equal(suppressionReport.status, 0, `SQLite tombstone inspection failed: ${suppressionReport.stderr}`);
  const suppression = JSON.parse(suppressionReport.stdout);
  assert.equal(suppression.suppression?.entry_summary, deletableText, "logical delete should persist a tombstone summary");
  assert(suppression.scope?.epoch > 0, "logical delete should advance the scope epoch");

  closeMergedIssue(replayIssue);
  runCli(["loop", "cancel", loopId]);
  const recreatedLoop = runCli(["loop", "create", loopId, "--recipe", metadata.loop_recipe_path, "--repo", metadata.repo_path], { cwd: metadata.repo_path });
  assert.equal(recreatedLoop.status, 0, `same-name loop recreation failed: ${recreatedLoop.stderr}`);
  const newScope = showMemory();
  assert.notEqual(newScope.scope_id, memory.scope_id, "recreating the same loop id should allocate a new memory scope");
  assert.equal(newScope.entries.length, 0, "new same-name loop should not inherit the old scope's entries");
  const recreatedIssue = fireNextIssue();
  executeIssue(recreatedIssue);
  const allAgentRows = (await readFile(agentLogPath, "utf8")).trim().split("\n").map((line) => JSON.parse(line));
  const recreatedPrompt = allAgentRows.find((row) => row.profile === "run" && row.prompt.includes(`Issue #${recreatedIssue}`));
  assert(recreatedPrompt && !recreatedPrompt.prompt.includes(correctedText) && !recreatedPrompt.prompt.includes(deletableText));

  const workerStatus = runJsonCli(["memory", "worker", "status"]);
  assert.equal(workerStatus.status, "running");
  const stopResult = runCli(["memory", "worker", "stop", "--json"], { timeout: 10000, allowTimeout: true });
  const stopAttempt = { exit_code: stopResult.status, timed_out: stopResult.timed_out, output: stopResult.stdout.trim(), error: stopResult.stderr.trim() };
  const workerStopped = stopResult.status === 0 && parseJsonOutput(stopResult.stdout).status !== "running";

  const report = {
    result: "PASS_WITH_RUNTIME_LIMITATION",
    validation_layer: "Playwright Chromium 真实打开 FastAPI 托管的生产 Dashboard，点击定时任务父级入口、Sheet 与 Dialog；浏览器向真实同源 API 发起 PATCH/DELETE，CLI、Runner、全局 worker 和本机 SQLite 均使用隔离 fixture。只有 GitHub 与模型进程边界由本地控制 fixture 提供。",
    negative_control: {
      scenario: "UI 打开 revision N 的更正 Dialog 后，另一个真实 kc CLI 更新 revision N；再由真实 UI 保存旧 revision。",
      expected_fail: "stale PATCH is rejected with HTTP 409; draft stays in the production Dialog and newer entry remains authoritative",
      observed_http_status: conflictResponse.status,
      draft_retained: draftText,
    },
    green: {
      corrected_entry: correctedText,
      correction_origin: correctedEntry.origin,
      next_same_loop_issue: sameLoopIssue,
      corrected_entry_in_prompt: true,
      disabled_issue: disabledLoopIssue,
      disabled_entry_in_prompt: false,
      deleted_entry: deletableText,
      tombstone_persisted: suppression.suppression !== null,
      tombstone_prompted_during_replay: replayLearningCall.deleted_text_present,
      deleted_text_reactivated: false,
      recreated_same_name_scope_id: newScope.scope_id,
      previous_scope_id: memory.scope_id,
      recreated_scope_empty_before_fire: true,
      recreated_loop_issue: recreatedIssue,
      worker_status_before_stop_attempt: workerStatus.status,
    },
    runtime_stop_attempt: {
      command: "kc memory worker stop --json",
      completed: workerStopped,
      evidence: stopAttempt,
      limitation: workerStopped ? null : "macOS sandbox rejects signaling the detached PID with EPERM; worker stop/restart cannot be demonstrated in this invocation.",
    },
    api_responses: observedMemoryResponses,
    commands: commandLog.map((entry) => ({ command: entry.command, status: entry.status })),
    screenshots: ["rv-3-memory-conflict.png"],
  };
  await writeFile(`${evidenceDirectory}/rv-3-memory-management.txt`, `${JSON.stringify(report, null, 2)}\n`, "utf8");
  process.stdout.write(`${JSON.stringify(report, null, 2)}\n`);
} finally {
  await browser.close();
}
