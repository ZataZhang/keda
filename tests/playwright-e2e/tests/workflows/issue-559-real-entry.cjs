// 真实用户流程：真实 Console 路由与 SQLite，仅 GitHub CLI 传输使用受控响应。
const assert = require('node:assert/strict')
const { spawn, spawnSync, execFileSync } = require('node:child_process')
const fs = require('node:fs')
const net = require('node:net')
const path = require('node:path')
const { chromium } = require('../../node_modules/playwright')

const root = path.resolve(__dirname, '../../../..')
const evidenceDirectory = path.join(root, 'tasks/evidence/issue-559')
const scratchParent = path.join(root, '.agent-runner')
const targetEndpoint = 'repos/fixture/keda/issues/559'
const prEndpoint = 'repos/fixture/keda/pulls/777'
const negative = process.argv.includes('--negative')

function run(command, args, options) {
  const result = spawnSync(command, args, { ...options, encoding: 'utf8' })
  if (result.status !== 0) throw new Error(`${command} failed: ${result.stderr || result.stdout}`)
  return result.stdout
}

async function unusedPort() {
  const server = net.createServer()
  await new Promise((resolve, reject) => server.listen(0, '127.0.0.1', resolve).on('error', reject))
  const port = server.address().port
  await new Promise((resolve) => server.close(resolve))
  return port
}

async function waitForConsole(baseUrl, processHandle) {
  for (let attempt = 0; attempt < 120; attempt += 1) {
    if (processHandle.exitCode !== null) throw new Error(`Console exited with ${processHandle.exitCode}`)
    try {
      const response = await fetch(`${baseUrl}/api/v1/agent-runner/console/version`)
      if (response.ok) return
    } catch {}
    await new Promise((resolve) => setTimeout(resolve, 250))
  }
  throw new Error('isolated Console did not start')
}

function prepareFixture(directory) {
  const repo = path.join(directory, 'repo')
  const bin = path.join(directory, 'bin')
  fs.mkdirSync(repo)
  fs.mkdirSync(bin)
  const gitPath = execFileSync('which', ['git'], { encoding: 'utf8' }).trim()
  const gitEnv = { ...process.env, GIT_CONFIG_NOSYSTEM: '1', GIT_CONFIG_GLOBAL: '/dev/null' }
  run(gitPath, ['init', '--quiet', '--template=', repo], { env: gitEnv })
  run(gitPath, ['-C', repo, 'config', 'remote.origin.url', 'https://github.com/fixture/keda.git'], { env: gitEnv })
  run(gitPath, ['-C', repo, 'config', 'remote.origin.fetch', '+refs/heads/*:refs/remotes/origin/*'], { env: gitEnv })
  const ghPath = path.join(bin, 'gh')
  fs.copyFileSync(path.join(__dirname, 'issue-559-fixture-gh.cjs'), ghPath)
  fs.chmodSync(ghPath, 0o755)
  // 证据分支后台读取不应接触网络；其余 Git 调用使用真正的 Git。
  fs.writeFileSync(path.join(bin, 'git'), `#!/usr/bin/env node\nconst c=require('node:child_process');const a=process.argv.slice(2);if(a.includes('ls-remote'))process.exit(0);const p=c.spawnSync(${JSON.stringify(gitPath)},a,{stdio:'inherit'});process.exit(p.status ?? 1);\n`, { mode: 0o755 })
  const config = path.join(directory, 'config.toml')
  const database = path.join(directory, 'console.db')
  const quote = JSON.stringify
  fs.writeFileSync(config, `[app]\nlog_dir = ${quote(path.join(directory, 'logs'))}\n[agent_runner.console]\nhistory_db_path = ${quote(database)}\nprocess_registry_path = ${quote(path.join(directory, 'processes.json'))}\nprocess_log_dir = ${quote(path.join(directory, 'process-logs'))}\n[agent_runner.repositories.fixture]\npath = ${quote(repo)}\ndisplay_name = "fixture"\nenabled = true\n`)
  fs.writeFileSync(path.join(directory, 'mode'), 'success')
  fs.writeFileSync(path.join(directory, 'gh-calls.jsonl'), '')
  const env = {
    ...gitEnv,
    KEDACODE_CONFIG: config,
    KC_GITHUB_API_BUDGET_PATH: path.join(directory, 'github-api-budget.json'),
    RV559_FIXTURE_DIRECTORY: directory,
    PATH: `${bin}${path.delimiter}${process.env.PATH}`,
    TMPDIR: directory,
    PYTHONDONTWRITEBYTECODE: '1',
  }
  run(path.join(root, '.venv/bin/python'), [path.join(__dirname, 'issue-559-seed.py'), database, repo], { cwd: repo, env })
  return { repo, env }
}

async function rowOrder(page) {
  return page.locator('[data-testid^="runtime-task-row-fixture-"]').evaluateAll((rows) =>
    rows.map((row) => Number(row.getAttribute('data-testid').split('-').at(-1))))
}

async function expectRows(page, expected, phase) {
  try {
    await page.waitForFunction((numbers) => {
      const rows = [...document.querySelectorAll('[data-testid^="runtime-task-row-fixture-"]')]
      return JSON.stringify(rows.map((row) => Number(row.getAttribute('data-testid').split('-').at(-1)))) === JSON.stringify(numbers)
    }, expected, { timeout: 12000 })
  } catch {
    assert.deepEqual(await rowOrder(page), expected, `${phase}: rendered task order`)
  }
}

async function layoutView(page) {
  const header = page.getByTestId('runtime-task-table-head')
  const handle = page.getByRole('separator', { name: '调整状态列宽' })
  const bounds = await handle.boundingBox()
  assert.ok(bounds, 'status width handle is visible')
  return {
    header: await header.innerText(),
    width: Number(await handle.getAttribute('aria-valuenow')),
    x: bounds.x,
    field: await page.getByTestId('runtime-task-sort-field').inputValue(),
    direction: await page.getByTestId('runtime-task-sort-direction').innerText(),
  }
}

async function assertLayout(page, expected, phase) {
  const actual = await layoutView(page)
  assert.ok(actual.header.includes('最近阶段') && actual.header.includes('任务与标题'), `${phase}: rendered columns exist`)
  assert.equal(actual.header.includes('上次结果'), expected.custom ? false : true, `${phase}: rendered outcome column`)
  assert.equal(actual.header.indexOf('最近阶段') < actual.header.indexOf('任务与标题'), expected.custom, `${phase}: rendered column order`)
  assert.equal(actual.field, expected.custom ? 'title' : 'status', `${phase}: rendered sort field`)
  assert.equal(actual.direction, expected.custom ? '降序' : '升序', `${phase}: rendered sort direction`)
  assert.ok(Math.abs(actual.width - expected.width) <= 1, `${phase}: rendered width ${actual.width} vs ${expected.width}`)
  assert.ok(Math.abs(actual.x - expected.x) <= 1, `${phase}: rendered boundary ${actual.x} vs ${expected.x}`)
  await expectRows(page, expected.custom ? [560, 561, 559, 562, 563] : [560, 561, 563, 562, 559], phase)
}

async function closeDetail(page) {
  await page.keyboard.press('Escape')
  await page.getByTestId('runtime-task-detail-sheet').waitFor({ state: 'detached' })
}

async function customizeLayout(page) {
  await page.getByTestId('runtime-row-fields-trigger').click()
  await page.getByTestId('runtime-row-field-outcome').uncheck()
  await page.getByRole('button', { name: '前移最近阶段' }).click()
  await page.keyboard.press('Escape')
  await page.getByTestId('runtime-row-fields-menu').waitFor({ state: 'detached' })
  await page.getByTestId('runtime-task-sort-field').selectOption('title')
  await page.getByTestId('runtime-task-sort-direction').click()
  const handle = page.getByRole('separator', { name: '调整状态列宽' })
  await handle.focus()
  await page.keyboard.press('ArrowRight')
  await page.keyboard.press('ArrowRight')
}

function callsSince(directory, start) {
  return fs.readFileSync(path.join(directory, 'gh-calls.jsonl'), 'utf8').trim().split('\n').filter(Boolean).slice(start).map(JSON.parse)
}

function assertGitHubCalls(calls, expected, phase) {
  const endpoints = calls.map((args) => args.find((arg) => arg.startsWith('repos/'))).filter(Boolean)
  assert.deepEqual(endpoints, expected, `${phase}: exact GitHub Issue/PR access`)
  for (const args of calls) {
    const endpoint = args.find((arg) => arg.startsWith('repos/'))
    assert.ok(endpoint || ['--version', 'api rate_limit', 'api user'].includes(args.join(' ')), `${phase}: unexpected gh call ${JSON.stringify(args)}`)
    if (endpoint) assert.ok(args.includes('GET'), `${phase}: only GitHub reads are permitted`)
  }
  return endpoints
}

async function main() {
  fs.mkdirSync(scratchParent, { recursive: true })
  const directory = fs.mkdtempSync(path.join(scratchParent, 'rv559-'))
  let processHandle
  let browser
  let completed = false
  let consoleOutput = ''
  try {
    const { repo, env } = prepareFixture(directory)
    const port = await unusedPort()
    const baseUrl = `http://127.0.0.1:${port}`
    processHandle = spawn(path.join(root, '.venv/bin/kc'), ['console', '--port', String(port), '--no-browser'], { cwd: repo, env, stdio: ['ignore', 'pipe', 'pipe'] })
    processHandle.stdout.on('data', (chunk) => { consoleOutput += chunk })
    processHandle.stderr.on('data', (chunk) => { consoleOutput += chunk })
    await waitForConsole(baseUrl, processHandle)
    if (process.argv.includes('--serve')) {
      console.log(`RV559_READY ${baseUrl}/app/dashboard/`)
      await new Promise((resolve) => {
        process.stdin.once('data', resolve)
        process.once('SIGTERM', resolve)
        process.once('SIGINT', resolve)
      })
      process.stdin.pause()
      completed = true
      return
    }
    browser = await chromium.launch({ headless: true })
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, timezoneId: 'UTC' })
    const requests = []
    const errors = []
    page.on('pageerror', (error) => errors.push(error.message))
    page.on('request', (request) => {
      const url = new URL(request.url())
      if (/\/issues\/\d+\/refresh\/?$/.test(url.pathname) || /\/agent-runner\/issues\/\d+\/?$/.test(url.pathname) || /\/overview\/(per-repo|jobs)(\/|$)/.test(url.pathname) || (url.pathname.endsWith('/overview') && request.method() === 'POST')) {
        requests.push(`${request.method()} ${url.pathname}`)
      }
    })
    const initialStats = page.waitForResponse((response) => response.url().includes('/console/stats/overview'))
    await page.goto(`${baseUrl}/app/dashboard/`)
    await initialStats
    await page.getByTestId('runtime-task-list').waitFor()
    await expectRows(page, [560, 561, 559, 563, 562], 'first entry')
    const initialLayout = await layoutView(page)
    assert.ok(initialLayout.header.indexOf('任务与标题') < initialLayout.header.indexOf('最近阶段'))
    assert.ok(initialLayout.header.includes('上次结果'))
    const apiSummary = await (await page.request.get(`${baseUrl}/api/v1/agent-runner/console/runtime/tasks?refresh_evidence=false`)).json()
    assert.deepEqual(apiSummary.tasks.map((task) => task.issue_number), [560, 561, 559, 563, 562], 'fixture backend priority and recency')
    const olderStart = apiSummary.tasks.find((task) => task.issue_number === 562)
    const newerStart = apiSummary.tasks.find((task) => task.issue_number === 563)
    assert.equal(olderStart.last_observed_at, null)
    assert.equal(newerStart.last_observed_at, null)
    assert.ok(olderStart.started_at < newerStart.started_at && olderStart.finished_at > newerStart.finished_at)
    await page.getByTestId('runtime-task-sort-direction').click()
    await expectRows(page, [563, 562, 559, 560, 561], 'status descending preserves recency within each status')
    await page.getByTestId('runtime-task-sort-direction').click()
    await expectRows(page, [560, 561, 559, 563, 562], 'status ascending restores backend order')
    await page.getByTestId('runtime-task-sort-field').selectOption('time')
    await expectRows(page, [560, 561, 559, 563, 562], 'time ascending uses displayed finished_at')
    const earlierFinishLabel = await page.getByTestId('runtime-task-row-fixture-563').locator('[data-field=time] [title]').getAttribute('title')
    const laterFinishLabel = await page.getByTestId('runtime-task-row-fixture-562').locator('[data-field=time] [title]').getAttribute('title')
    assert.ok(earlierFinishLabel < laterFinishLabel, 'rendered recent-time labels follow finish order')

    await page.getByTestId('runtime-task-row-fixture-559').getByRole('button', { name: /fixture#559/ }).click()
    const detail = page.getByTestId('runtime-task-detail-sheet')
    await detail.getByRole('button', { name: '状态与操作', exact: true }).click()
    await detail.getByTestId('runtime-task-detail').getByText('Xray - before sync', { exact: true }).waitFor()
    assert.ok((await page.getByTestId('runtime-task-row-fixture-559').innerText()).includes('PR #777 · draft'))
    assert.equal(await detail.getByTestId('runtime-detail-pr-link').innerText(), 'PR #777 · draft')
    let callCount = callsSince(directory, 0).length
    let responsePromise = page.waitForResponse((response) => response.url().endsWith('/repositories/fixture/issues/559/refresh') && response.request().method() === 'POST')
    await page.getByTestId('dashboard-refresh-selected-issue').click()
    assert.equal((await responsePromise).status(), 200)
    await detail.getByTestId('runtime-task-detail').getByText('Xray - after sync', { exact: true }).waitFor({ timeout: 15000 })
    await page.getByTestId('runtime-task-row-fixture-559').getByText('Xray - after sync', { exact: true }).waitFor()
    assert.ok(!(await page.getByTestId('runtime-task-row-fixture-559').innerText()).includes('draft'), 'known PR update rendered')
    assert.equal(await detail.getByTestId('runtime-detail-pr-link').innerText(), 'PR #777')
    const observedReads = {
      success: assertGitHubCalls(callsSince(directory, callCount), [targetEndpoint, prEndpoint], 'success'),
    }

    for (const [mode, expected] of [['failure-pr', [targetEndpoint, prEndpoint]], ['failure-issue', [targetEndpoint]]]) {
      fs.writeFileSync(path.join(directory, 'mode'), mode)
      callCount = callsSince(directory, 0).length
      responsePromise = page.waitForResponse((response) => response.url().endsWith('/repositories/fixture/issues/559/refresh') && response.request().method() === 'POST')
      await page.getByTestId('dashboard-refresh-selected-issue').click()
      assert.equal((await responsePromise).status(), 502)
      await detail.getByRole('alert').filter({ hasText: '同步失败，保留上次数据' }).waitFor()
      assert.ok(await detail.getByTestId('runtime-task-detail').getByText('Xray - after sync', { exact: true }).isVisible(), `${mode}: detail retains confirmed title`)
      assert.ok(await page.getByTestId('runtime-task-row-fixture-559').getByText('Xray - after sync', { exact: true }).count(), `${mode}: row retains confirmed title`)
      assert.equal(await detail.getByTestId('runtime-detail-pr-link').innerText(), 'PR #777')
      const afterFailure = await (await page.request.get(`${baseUrl}/api/v1/agent-runner/console/runtime/tasks?refresh_evidence=false`)).json()
      const retained = afterFailure.tasks.find((task) => task.issue_number === 559)
      assert.equal(retained.issue_title, 'Xray - after sync')
      assert.equal(retained.pr_is_draft, false)
      observedReads[mode] = assertGitHubCalls(callsSince(directory, callCount), expected, mode)
    }
    assert.deepEqual(requests, Array(3).fill('POST /api/v1/agent-runner/repositories/fixture/issues/559/refresh'), 'all browser refresh and scan requests')
    await closeDetail(page)
    await customizeLayout(page)
    const customLayout = { ...(await layoutView(page)), custom: true }
    assert.ok(customLayout.width >= initialLayout.width + 32, 'custom width applied in rendered table')
    await assertLayout(page, customLayout, 'customized')
    if (!negative) await page.screenshot({ path: path.join(evidenceDirectory, 'rv-1-dashboard-layout.png'), fullPage: true })
    if (negative) await page.evaluate(() => localStorage.clear())
    await page.reload()
    await page.getByTestId('runtime-task-list').waitFor()
    await assertLayout(page, customLayout, negative ? 'negative after clearing preferences' : 'hard reload')
    if (negative) throw new Error('negative control unexpectedly passed')
    await page.goto(`${baseUrl}/app/processes/`)
    await page.getByRole('heading', { name: '托管进程' }).waitFor()
    await page.goto(`${baseUrl}/app/dashboard/`)
    await page.getByTestId('runtime-task-list').waitFor()
    await assertLayout(page, customLayout, 'route re-entry')
    await page.getByTestId('runtime-row-fields-trigger').click()
    await page.getByRole('button', { name: '恢复默认布局' }).click()
    await page.keyboard.press('Escape')
    await page.getByTestId('runtime-row-fields-menu').waitFor({ state: 'detached' })
    await assertLayout(page, { ...initialLayout, custom: false }, 'restore default')
    await page.reload()
    await page.getByTestId('runtime-task-list').waitFor()
    await assertLayout(page, { ...initialLayout, custom: false }, 'default after reload')
    assert.deepEqual(errors, [], 'browser page errors')
    await page.screenshot({ path: path.join(evidenceDirectory, 'rv-1-dashboard-default.png'), fullPage: true })
    console.log('PASS: real Console UI, refresh route, GitHub CLI adapter and isolated SQLite; controlled GitHub transport only.')
    console.log('Initial backend/rendered order: 560,561,559,563,562; recent time uses finished_at: 563 before 562.')
    console.log('Success: Issue #559 and known PR #777 only; updated title and PR status appeared in row and open detail.')
    console.log('Issue and PR failures: HTTP 502 retained the last confirmed row, detail and SQLite-backed summary.')
    console.log(`GitHub reads by refresh: ${JSON.stringify(observedReads)}`)
    console.log(`Browser refresh/scan requests: ${JSON.stringify(requests)}`)
    console.log(`Rendered status width: default ${initialLayout.width}px, custom ${customLayout.width}px; columns and title-descending rows survived reload and route re-entry; restore returned backend order.`)
    console.log('Visual evidence: real user flow, Chromium 1440x1000, UTC, application theme; GitHub CLI and evidence branch network are controlled.')
    completed = true
  } finally {
    if (browser) await browser.close()
    if (processHandle && processHandle.exitCode === null) {
      processHandle.kill('SIGTERM')
      await new Promise((resolve) => processHandle.once('exit', resolve))
    }
    if (!completed && !negative && consoleOutput.includes('Traceback')) {
      process.stderr.write(consoleOutput.split('\n').slice(-80).join('\n'))
    }
    fs.rmSync(directory, { recursive: true, force: true })
  }
}

main().catch((error) => {
  console.error(error.stack || String(error))
  process.exitCode = 1
})
