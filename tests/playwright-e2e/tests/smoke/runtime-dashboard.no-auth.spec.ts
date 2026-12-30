/**
 * 值守看板与桌面小窗的前端回归（mocked API）。
 *
 * 分工：`workflows/*-real-entry.no-auth.spec.ts` 走真实后端与真实入口交付验收证据；
 * **本 spec 用 `page.route` 顶替读端点**，只为稳定锁住前端渲染契约——默认视图是任务看板、
 * 状态文字与颜色同现、筛选/搜索可用、结构化调用默认展开、来源不可用如实披露。
 * 验证层级：production composition；从 /app/dashboard 与 /app/companion 真实页面入口操作，
 * 保留生产布局、主题、Dialog/Portal 与筛选交互，仅替换后端读响应和本地会话。
 * Chromium，默认 1440×1200 浅色，另覆盖 440×900 深色与 380×760 小窗、长文本和历史筛选。
 * 截图断言活动默认、历史缺失阶段降噪与详情边界；这里断言的都不是真实运行数据。
 */
import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

const TASKS_ENDPOINT = '**/api/v1/agent-runner/console/runtime/tasks'

/** 在任务抽屉中切换到操作面板。 */
async function openTaskActions(page: Page) {
  await page.getByTestId('runtime-task-detail-sheet').getByRole('button', { name: '状态与操作', exact: true }).click()
}
const COMPANION_STATUS_ENDPOINT =
  '**/api/v1/agent-runner/console/desktop-companion/status'
const PROGRESS_ENDPOINT =
  '**/api/v1/agent-runner/backlog/prds/*/progress'
const ATTEMPTS_ENDPOINT = '**/api/v1/agent-runner/console/runs/attempts**'

const RUNNING_TASK = {
  repo_id: 'keda-main',
  issue_number: 21,
  task_key: 'keda-main#21',
  repo_display_name: 'Keda Main',
  issue_title: 'Running Issue',
  issue_url: 'https://example.test/21',
  pr_url: 'https://example.test/pr/21',
  pr_number: 21,
  pr_is_draft: true,
  status: 'running',
  status_reason: '当前监控标签：agent/running',
  anomaly_types: [],
  pipeline_stage: 'implementation',
  phase: 'implement',
  agent: 'codex',
  preset: 'default',
  model: 'gpt-5.1-codex',
  attempt_number: 1,
  prd_path: 'tasks/pending/P1-FEAT-20260611-000000-demo.md',
  started_at: '2026-06-11T09:35:00+00:00',
  finished_at: null,
  duration_seconds: 1800,
  last_outcome: null,
  labels: ['agent/running'],
}

const FAILED_TASK = {
  repo_id: 'keda-main',
  issue_number: 19,
  task_key: 'keda-main#19',
  repo_display_name: 'Keda Main',
  issue_title: 'Broken Issue',
  issue_url: 'https://example.test/19',
  status: 'failed',
  status_reason: '当前监控标签：agent/failed',
  anomaly_types: [],
  pipeline_stage: null,
  phase: 'publish',
  agent: 'claude',
  preset: null,
  model: null,
  attempt_number: 2,
  prd_path: null,
  started_at: '2026-06-11T08:00:00+00:00',
  finished_at: '2026-06-11T08:10:00+00:00',
  duration_seconds: 600,
  last_outcome: 'failed',
  labels: ['agent/failed'],
}

/** 组装任务摘要响应体；默认两个分桶各一条，便于同时验证筛选与计数。 */
function tasksPayload(overrides: Record<string, unknown> = {}) {
  return {
    generated_at: '2026-06-11T10:05:00+00:00',
    tasks: [RUNNING_TASK, FAILED_TASK],
    status_counts: {
      running: 1,
      waiting: 0,
      blocked: 0,
      failed: 1,
      completed: 0,
      closed: 0,
      unknown: 0,
    },
    unavailable_sources: [],
    missing_repo_ids: [],
    sync_status: 'ready',
    scanned_at: '2026-06-11T10:00:00+00:00',
    truncated: false,
    ...overrides,
  }
}

/** 组装 companion 快照响应体；hint 与后端映射表同源，这里按状态给出手工副本。 */
function companionPayload(overrides: Record<string, unknown> = {}) {
  return {
    status: 'idle',
    console_origin: 'http://127.0.0.1:8765',
    console_session: 'fixture-session',
    focus_ticket: 0,
    close_ticket: 0,
    detail: null,
    hint: '桌面小窗未开启。',
    window_exists: false,
    companion_url: null,
    ...overrides,
  }
}

/**
 * 顶替看板与小窗的全部读端点。
 *
 * @param page - Playwright 页面对象。
 * @param options.tasks - 任务摘要覆盖项。
 * @param options.companion - companion 快照覆盖项。
 * @param options.progress - PRD progress 响应；不传则返回不可比较的终态。
 * @returns 路由注册完成的 Promise。
 */
async function mockBoardApi(
  page: Page,
  options: {
    tasks?: Record<string, unknown>
    companion?: Record<string, unknown>
    progress?: Record<string, unknown>
  } = {},
): Promise<void> {
  await page.route('**/api/auth/me', (route) =>
    route.fulfill({
      json: { user_id: 'local-operator', display_name: 'operator', email: 'operator@localhost' },
    }),
  )
  await page.route(TASKS_ENDPOINT, (route) =>
    route.fulfill({ json: tasksPayload(options.tasks) }),
  )
  await page.route(COMPANION_STATUS_ENDPOINT, (route) =>
    route.fulfill({ json: companionPayload(options.companion) }),
  )
  await page.route(PROGRESS_ENDPOINT, (route) =>
    route.fulfill({
      json:
        options.progress ??
        {
          prd_path: RUNNING_TASK.prd_path,
          worktree_status: 'not_applicable',
          impact_status: 'terminal_archive',
          impact: null,
        },
    }),
  )
  await page.route(ATTEMPTS_ENDPOINT, (route) =>
    route.fulfill({
      json: {
        attempts: [],
        invocations: [
          {
            invocation_id: 'inv-1',
            phase: 'implement',
            role: 'executor',
            executor: 'codex',
            outcome: 'completed',
            duration_seconds: 120,
            started_at: '2026-06-11T08:01:00+00:00',
            finished_at: '2026-06-11T08:03:00+00:00',
          },
        ],
      },
    }),
  )
  // 小窗页面复用的日志端点：给一个空窗口，避免真实后端被打穿。
  await page.route('**/api/v1/agent-runner/console/repositories/*/issues/*/logs*', (route) =>
    route.fulfill({ json: { status: 'no_attempt', content: '', next_offset: 0, attempt_id: null, truncated: false } }),
  )
}

test.describe('runtime board (mocked API)', () => {
  test('桌面端取消人工接管后不写标签，刷新仍可独立使用', async ({ page }) => {
    await mockBoardApi(page)
    await page.route(TASKS_ENDPOINT + '*', route =>
      route.fulfill({ json: tasksPayload({ tasks: [FAILED_TASK] }) }))
    let writes = 0
    await page.route('**/repositories/keda-main/issues/19/labels', route => {
      writes++
      return route.fulfill({ json: { labels: FAILED_TASK.labels } })
    })
    await page.route('**/repositories/keda-main/issues/19/refresh', route => route.fulfill({ json: {} }))
    await page.goto('/app/dashboard')
    await page.getByTestId('runtime-task-row-keda-main-19').getByText('Broken Issue').click()
    // 桌面宿主将原生确认改为异步。两种入口都模拟用户取消。
    await page.evaluate(() => {
      Object.assign(window, {
        isTauri: true,
        confirm: async () => false,
        __TAURI_INTERNALS__: { invoke: async () => '取消' },
      })
    })
    const takeover = page.getByRole('button', { name: '人工接管', exact: true })
    const refresh = page.getByTestId('dashboard-refresh-selected-issue')
    await takeover.click()
    const synced = page.waitForResponse('**/repositories/keda-main/issues/19/refresh')
    await refresh.click()
    await synced
    await expect(refresh).toBeEnabled()
    expect(writes).toBe(0)
    const [controlBox, refreshBox] = await Promise.all([takeover.boundingBox(), refresh.boundingBox()])
    expect(refreshBox!.x - controlBox!.x - controlBox!.width).toBeGreaterThanOrEqual(16)
  })

  test('人工接管保留失败状态，交还后回到失败筛选', async ({ page }) => {
    await mockBoardApi(page)
    let labels = [...FAILED_TASK.labels]
    await page.route(TASKS_ENDPOINT + '*', route =>
      route.fulfill({ json: tasksPayload({ tasks: [{ ...FAILED_TASK, labels }] }) }))
    await page.route('**/repositories/keda-main/issues/19/labels', route => {
      const { add, remove } = route.request().postDataJSON()
      labels = [...labels.filter(label => !remove.includes(label)), ...add]
      return route.fulfill({ json: { labels } })
    })
    await page.route('**/repositories/keda-main/issues/19/refresh', route => route.fulfill({ json: {} }))
    page.on('dialog', dialog => dialog.accept())
    await page.goto('/app/dashboard')
    const row = page.getByTestId('runtime-task-row-keda-main-19')
    const filter = page.getByTestId('runtime-status-filter')
    await row.getByText('Broken Issue').click()
    await page.getByRole('button', { name: '人工接管', exact: true }).click()
    await expect(page.getByText('原状态 · 失败')).toBeVisible()
    await page.keyboard.press('Escape')
    await filter.selectOption('taken_over')
    await expect(row).toContainText('人工已接管')
    await expect(filter.locator('option[value=failed]')).toContainText('0')
    await row.getByText('Broken Issue').click()
    await page.getByRole('button', { name: '交还 Keda', exact: true }).click()
    await expect(page.getByRole('button', { name: '人工接管', exact: true })).toBeVisible()
    await page.keyboard.press('Escape')
    await filter.selectOption('failed')
    await expect(row).toContainText('失败')
    expect(labels).toEqual(['agent/failed'])
  })

  test('desktop sidebar stays visible while the long task list scrolls', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 720 })
    const longTasks = Array.from({ length: 40 }, (_, index) => ({
      ...RUNNING_TASK, issue_number: 500 + index, task_key: `keda-main#${500 + index}`,
      issue_title: `Long list task ${index + 1}`,
    }))
    await mockBoardApi(page, { tasks: { tasks: longTasks } })
    await page.goto('/app/dashboard')
    await expect(page.getByTestId(/runtime-task-row-keda-main-/)).toHaveCount(40)
    const sidebar = page.getByRole('complementary')
    const main = page.getByRole('main')
    const sidebarBefore = await sidebar.boundingBox()
    await main.hover()
    await page.mouse.wheel(0, 10000)
    await expect.poll(() => main.evaluate((element) => element.scrollTop)).toBeGreaterThan(1000)
    await expect(page.getByTestId('runtime-task-row-keda-main-539')).toBeInViewport()
    await expect(sidebar.getByRole('link', { name: 'Dashboard', exact: true })).toBeInViewport()
    await expect(sidebar.getByRole('link', { name: 'Settings', exact: true })).toBeInViewport()
    const sidebarAfter = await sidebar.boundingBox()
    expect(sidebarAfter!.y).toBe(sidebarBefore!.y)
    expect(sidebarAfter!.height).toBe(720)
    expect(await page.evaluate(() => window.scrollY)).toBe(0)
    await page.screenshot({ path: '/tmp/keda-sidebar-long-list-fixed.png', animations: 'disabled' })

    await sidebar.getByRole('button', { name: '收起导航栏', exact: true }).click()
    await expect(sidebar).toHaveCSS('width', '60px')
    await expect(sidebar.getByRole('link', { name: 'Settings', exact: true })).toBeInViewport()
    await expect(page.getByTestId('runtime-task-row-keda-main-539')).toBeInViewport()
    await page.screenshot({ path: '/tmp/keda-sidebar-collapsed-fixed.png', animations: 'disabled' })
  })

  test('1060px 看板两种侧栏宽度均能直接访问关联列与搜索', async ({ page }) => {
    await page.setViewportSize({ width: 1060, height: 950 })
    await mockBoardApi(page)
    await page.goto('/app/dashboard/')
    const sidebar = page.getByRole('complementary')
    const table = page.getByTestId('runtime-task-table-scroll')
    await expect(sidebar).toHaveCSS('width', '60px')
    for (const width of [60, 184]) {
      if (width === 184) await sidebar.getByRole('button', { name: '展开导航栏' }).click()
      await expect(sidebar).toHaveCSS('width', width + 'px')
      await expect(page.getByTestId('runtime-task-pr-copy')).toBeInViewport()
      await expect.poll(() => table.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
      await expect(page.getByTestId('runtime-task-search')).toBeVisible()
    }
    await page.reload()
    await expect(sidebar).toHaveCSS('width', '184px')
    await expect(page.getByRole('heading', { name: '任务中心' })).toBeVisible()
  })

  test('short desktop windows scroll only the sidebar menu and keep its controls visible', async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 320 })
    await mockBoardApi(page)
    await page.goto('/app/dashboard')
    const sidebar = page.getByRole('complementary')
    const menu = sidebar.getByRole('navigation')
    const main = page.getByRole('main')
    await expect(menu).toHaveCSS('overflow-y', 'auto')
    await expect(sidebar).toHaveCSS('width', '60px')
    await menu.hover()
    await page.mouse.wheel(0, 1000)
    await expect.poll(() => menu.evaluate((element) => element.scrollTop)).toBeGreaterThan(0)
    await expect(sidebar.getByRole('link', { name: 'Settings', exact: true })).toBeInViewport()
    await expect(sidebar.getByRole('button', { name: '选择配色风格', exact: true })).toBeInViewport()
    await expect(sidebar.getByRole('button', { name: '展开导航栏', exact: true })).toBeInViewport()
    expect(await main.evaluate((element) => element.scrollTop)).toBe(0)
    expect(await page.evaluate(() => window.scrollY)).toBe(0)
    await page.screenshot({ path: '/tmp/keda-sidebar-short-window-fixed.png', animations: 'disabled' })
  })

  test('manual refresh reconciles closed tasks before the next periodic poll', async ({ page }) => {
    await page.clock.install()
    await page.clock.pauseAt(new Date())
    await mockBoardApi(page)
    let scanCompleted = false
    let runtimeReads = 0
    await page.route(TASKS_ENDPOINT, (route) => {
      runtimeReads += 1
      return route.fulfill({ json: tasksPayload({ tasks: [{ ...FAILED_TASK,
        status: scanCompleted ? 'closed' : 'failed', phase: null }] }) })
    })
    await page.route('**/api/v1/agent-runner/overview/snapshots', (route) => route.fulfill({ json: {
      repositories: [], missing_repo_ids: [], sync_status: 'ready',
      scanned_at: scanCompleted ? '2026-10-26T02:47:54+00:00' : '2026-10-26T02:03:19+00:00',
    } }))
    await page.route('**/api/v1/agent-runner/overview/per-repo', (route) => route.fulfill({
      json: { jobs_by_repo: { 'keda-main': 'scan-closed' } },
    }))
    await page.route('**/api/v1/agent-runner/overview/jobs/scan-closed', (route) => {
      scanCompleted = true
      return route.fulfill({ json: { job_id: 'scan-closed', status: 'completed', error: null } })
    })
    await page.goto('/app/dashboard')
    await expect(page.getByTestId('runtime-task-row-keda-main-19')).toBeVisible()
    const readsBeforeRefresh = runtimeReads
    await page.getByRole('button', { name: /^立即远端同步/ }).click()
    await expect(page.getByTestId('runtime-task-row-keda-main-19')).toHaveCount(0)
    await expect(page.getByTestId('runtime-status-filter').locator('option[value=closed]')).toContainText('1')
    expect(runtimeReads).toBe(readsBeforeRefresh + 1)
    await page.getByTestId('runtime-status-filter').selectOption('closed')
    await expect(page.getByTestId('runtime-task-row-keda-main-19')).toContainText('已关闭')
  })

  test('active default keeps unknown tasks and makes history explicitly available', async ({ page }) => {
    const closed = { ...FAILED_TASK, issue_number: 18, status: 'closed', phase: null,
      status_reason: 'GitHub Issue 已关闭；关闭原因未记录', labels: ['agent/running'] }
    const completed = { ...FAILED_TASK, issue_number: 17, status: 'completed', phase: null,
      last_outcome: 'completed', status_reason: '运行账本终态：completed' }
    const unknown = { ...RUNNING_TASK, issue_number: 16, status: 'unknown', phase: 'implementation_complete',
      finished_at: '2026-06-11T10:00:00+00:00', duration_seconds: 1500, last_outcome: 'completed',
      status_reason: '监控标签仍标记运行，但最近运行已结束；当前执行状态待核实' }
    await mockBoardApi(page, { tasks: { tasks: [RUNNING_TASK, { ...FAILED_TASK, phase: 'agent' }, unknown, closed, completed] } })
    await page.goto('/app/dashboard')
    await expect(page.getByTestId('runtime-status-filter')).toHaveValue('active')
    await expect(page.getByTestId('runtime-status-filter').locator('option[value=active]')).toContainText('3')
    await expect(page.getByTestId('runtime-task-row-keda-main-18')).toHaveCount(0)
    const unknownRow = page.getByTestId('runtime-task-row-keda-main-16')
    await expect(unknownRow).toContainText('最近运行已结束')
    await unknownRow.click()
    await openTaskActions(page)
    await page.getByTestId('runtime-task-history-toggle').click()
    await expect(page.getByTestId('runtime-task-history')).toContainText('上次运行耗时：25m')
    await page.keyboard.press('Escape')
    await expect(unknownRow).not.toContainText('接下来进入')
    await expect(page.getByTestId('runtime-task-row-keda-main-19')).not.toContainText('正在处理')
    await page.screenshot({ path: '/tmp/keda-runtime-active-fixed.png', fullPage: true, animations: 'disabled' })

    await page.getByTestId('runtime-status-filter').selectOption('all')
    await expect(page.getByTestId(/runtime-task-row-keda-main-/)).toHaveCount(5)
    const closedRow = page.getByTestId('runtime-task-row-keda-main-18')
    await expect(closedRow).toContainText('关闭原因未记录')
    await closedRow.click()
    await openTaskActions(page)
    await page.getByTestId('runtime-task-history-toggle').click()
    await expect(page.getByTestId('runtime-task-history')).toContainText('上次运行结果：失败')
    await page.keyboard.press('Escape')
    await expect(closedRow.getByTestId('runtime-task-phase')).toHaveCount(0)
    await expect(closedRow.getByTestId('runtime-task-phase-description')).toHaveCount(0)
    await page.getByTestId('runtime-status-filter').selectOption('closed')
    await expect(closedRow).toBeVisible()
    await closedRow.click()
    await openTaskActions(page)
    await expect(page.getByTestId('runtime-task-detail')).toContainText('关闭原因未记录')
    await page.screenshot({ path: '/tmp/keda-runtime-history-detail-fixed.png', fullPage: true, animations: 'disabled' })
    const sheet = page.getByTestId('runtime-task-detail-sheet')
    await expect(sheet).toBeVisible()
    const sheetBounds = await sheet.boundingBox()
    expect(sheetBounds!.x + sheetBounds!.width).toBeLessThanOrEqual(1440)
  })

  test('history-only board explains the empty active view and filters search together', async ({ page }) => {
    await mockBoardApi(page, { tasks: { tasks: [{ ...FAILED_TASK, status: 'closed', phase: null }] } })
    await page.goto('/app/dashboard')
    await expect(page.getByTestId('runtime-task-empty')).toContainText('当前没有活动任务')
    await page.getByTestId('runtime-status-filter').selectOption('closed')
    await page.getByTestId('runtime-task-search').fill('Broken')
    await expect(page.getByTestId('runtime-task-row-keda-main-19')).toBeVisible()
    await page.getByTestId('runtime-task-search').fill('no-match')
    await expect(page.getByTestId('runtime-task-empty')).toContainText('没有符合筛选条件')
  })

  test('long pipeline stage and status remain readable on a narrow dark board', async ({ page }) => {
    await page.setViewportSize({ width: 440, height: 900 })
    await page.addInitScript(() => localStorage.setItem('theme', 'dark'))
    await mockBoardApi(page, {
      tasks: {
        tasks: [{
          ...FAILED_TASK,
          pipeline_stage: 'implementation',
          phase: 'implementation_complete',
          issue_title: '很长的任务标题，用于验证窄屏布局中的阶段说明、状态来源与外链布局',
        }],
      },
    })
    await page.goto('/app/dashboard')
    const row = page.getByTestId('runtime-task-row-keda-main-19')
    await expect(page.locator('html')).toHaveClass(/dark/)
    await row.click()
    await openTaskActions(page)
    await expect(page.getByTestId('runtime-task-current').getByTestId('runtime-task-phase')).toContainText('最近阶段：实现')
    await page.keyboard.press('Escape')
    await expect(row).not.toContainText('接下来进入')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy()
    const pillHeight = await page.getByTestId('runtime-task-issue-link').evaluate((link) => link.getBoundingClientRect().height)
    expect(pillHeight).toBeGreaterThan(0)
    await page.screenshot({ path: '/tmp/keda-runtime-narrow-dark-fixed.png', fullPage: true, animations: 'disabled' })
  })

  test('default view is the task board with readable status labels', async ({ page }) => {
    await mockBoardApi(page)
    await page.goto('/app/dashboard')

    await expect(page.getByTestId('runtime-task-list')).toBeVisible()
    await expect(
      page.getByTestId('runtime-task-row-keda-main-21'),
    ).toContainText('运行中')
    await expect(
      page.getByTestId('runtime-task-row-keda-main-19'),
    ).toContainText('失败')
    // 行内直接给出 Issue / PR 入口：有 PR 时两个都在，无 PR 时只有 Issue。
    await expect(page.getByTestId('runtime-task-issue-link')).toHaveCount(2)
    await expect(page.getByTestId('runtime-task-pr-link')).toHaveCount(1)
    await expect(page.getByTestId('runtime-task-pr-link')).toContainText('PR #21 · draft')
    await expect(page.getByTestId('runtime-task-pr-link')).toHaveAttribute(
      'href',
      'https://example.test/pr/21',
    )
    const issuePill = page.getByTestId('runtime-task-issue-link').first()
    const prPill = page.getByTestId('runtime-task-pr-link')
    const issueStyle = await issuePill.evaluate((element) => ({ height: element.getBoundingClientRect().height,
      color: getComputedStyle(element).color, border: getComputedStyle(element.parentElement!).borderColor }))
    const prHeight = await prPill.evaluate((element) => element.getBoundingClientRect().height)
    expect(issueStyle.height).toBe(prHeight)
    expect(issueStyle.color).not.toBe('')
    expect(issueStyle.border).not.toBe('')
    // 默认视图不再铺仓库卡片：仓库级动作收在「仓库监控」一侧。
    await expect(page.getByTestId('dashboard-repo-header')).toHaveCount(0)
  })

  test('task rows show the original run context and let readers choose visible details', async ({ page }) => {
    await mockBoardApi(page, { tasks: { tasks: [{
      ...FAILED_TASK,
      issue_title: '[Feature] 企业级 MCP 治理——组织空间允许名单与治理策略',
      pipeline_stage: 'verifier',
      labels: ['type/feature', 'status/backlog', 'priority/P1'],
    }] } })
    await page.goto('/app/dashboard')

    const title = page.getByTestId('runtime-task-row-keda-main-19')
    const metadata = page.getByTestId('runtime-task-row-metadata')
    await expect(title).toContainText('企业级 MCP 治理')
    await expect(page.getByTestId('runtime-task-row-phase')).toHaveText('校验')
    await expect(page.getByTestId('runtime-task-row-outcome')).toHaveText('失败')
    await expect(metadata).toContainText('最近执行：claude')
    await expect(metadata).toContainText('开始：')
    await expect(metadata).toContainText('priority/P1')
    await page.screenshot({ path: '/tmp/keda-runtime-detail-selection.png', fullPage: true, animations: 'disabled' })

    await page.getByTestId('runtime-row-fields-trigger').click()
    await page.getByTestId('runtime-row-field-labels').click()
    await expect(metadata).not.toContainText('priority/P1')
    await expect(metadata).toContainText('最近执行：claude')
    await page.getByRole('checkbox', { name: 'Agent 执行器与上一项同列' }).check()
    await page.getByRole('button', { name: '前移开始时间' }).click()
    await page.getByTestId('runtime-row-field-phase').click()
    await expect(page.getByTestId('runtime-task-row-phase')).toHaveCount(0)
    await page.keyboard.press('Escape')
    const headers = page.getByTestId('runtime-task-table-head')
    await expect(headers.getByRole('separator', { name: '调整执行机器、Agent 执行器列宽' })).toBeVisible()
    await page.reload()
    await expect(headers.getByRole('separator', { name: '调整执行机器、Agent 执行器列宽' })).toBeVisible()
    const names = await headers.getByRole('separator').evaluateAll(handles => handles.map(handle => handle.getAttribute('aria-label')))
    expect(names).toContain('调整执行机器、Agent 执行器列宽')
    expect(names.indexOf('调整开始时间列宽')).toBeLessThan(names.indexOf('调整执行耗时列宽'))
    await page.getByTestId('runtime-row-fields-trigger').click()
    await page.getByRole('checkbox', { name: '开始时间与上一项同列' }).check()
    await page.getByRole('checkbox', { name: '执行耗时与上一项同列' }).check()
    await page.keyboard.press('Escape')
    const agent = metadata.locator('[data-field="agent"]')
    const started = metadata.locator('[data-field="started"]')
    const duration = metadata.locator('[data-field="duration"]')
    await expect(agent).toContainText('最近执行：claude')
    await expect(started).toContainText('开始：')
    await expect(duration).toContainText('上次运行耗时：')
    const group = agent.locator('..')
    await expect(group).toContainText('执行机器：未知')
    const boxes = await Promise.all([agent, started, duration].map(field => field.boundingBox()))
    expect(boxes.every(box => box && box.x === boxes[0]!.x)).toBe(true)
    expect(boxes[0]!.y).toBeLessThan(boxes[1]!.y)
    expect(boxes[1]!.y).toBeLessThan(boxes[2]!.y)
    await page.getByTestId('runtime-row-fields-trigger').click()
    await page.getByRole('button', { name: '恢复默认布局' }).click()
    await page.keyboard.press('Escape')
    await expect(headers.getByRole('separator')).toHaveCount(12)
    await title.click()
    await expect(page.getByTestId('runtime-task-detail-sheet')).toBeVisible()
  })

  test('自适应表格给长标题留两行，保留执行器、证据与复制入口', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 })
    await mockBoardApi(page, { tasks: { tasks: [{
      ...RUNNING_TASK, agent: 'codex-nosandbox', evidence_page_available: true,
      issue_title: '优化工作台任务列表的执行器、关联链接、展示密度以及多个仓库的长标题阅读体验',
      labels: ['type/feature', 'status/backlog', 'agent/running', 'auto-merge'],
    }] } })
    await page.goto('/app/dashboard')
    const row = page.getByTestId('runtime-task-row-keda-main-21')
    const head = page.getByTestId('runtime-task-table-head')
    await expect(head.locator('[data-fields="machine agent"]')).toBeVisible()
    await expect(head.locator('[data-fields="duration started"]')).toBeVisible()
    const title = row.locator('[data-field="title"] strong')
    await expect(title).toHaveCSS('height', '40px')
    const agent = row.locator('[data-field="agent"]')
    expect(await agent.evaluate(el => el.scrollWidth <= el.clientWidth)).toBeTruthy()
    const issue = row.getByTestId('runtime-task-issue-link')
    const evidence = row.getByRole('button', { name: '查看证据' })
    const centers = await Promise.all([issue, evidence].map(async el => {
      const box = await el.boundingBox()
      return box!.y + box!.height / 2
    }))
    expect(Math.abs(centers[0] - centers[1])).toBeLessThan(2)
    await expect(row.getByTestId('runtime-task-pr-copy')).toBeVisible()
    await expect(row.getByTestId('runtime-task-issue-copy')).toBeVisible()
    await page.getByRole('button', { name: '自适应' }).click()
    await expect(head.getByRole('separator')).toHaveCount(12)
  })

  test('confirms only selected safe recovery plans and retains mixed receipts', async ({ page }) => {
    const numbers = [19, 20, 21, 22]
    const rows = numbers.map(n => ({ ...FAILED_TASK, task_key: 'keda-main#' + n, issue_number: n, status: 'blocked' }))
    await mockBoardApi(page, { tasks: { tasks: rows } })
    const plans = numbers.map(n => ({ issue_number: n, plan_id: String(n).repeat(12), safe: n !== 21,
      reason: '等待核对', impact: '只复查证据' }))
    await page.route('**/keda-main/recovery-preview', async route => {
      expect(route.request().postDataJSON().issue_numbers.sort()).toEqual(numbers)
      await route.fulfill({ json: { repo_id: 'keda-main', plans: route.request().postDataJSON().issue_numbers.map((n: number) => plans[n - 19]) } })
    })
    let calls = 0
    await page.route('**/keda-main/recovery-apply', async route => {
      calls++
      const selected = route.request().postDataJSON().plans
      expect(selected.map((row: {issue_number: number}) => row.issue_number).sort()).toEqual([19, 20, 22])
      const receipts = selected.map((row: {issue_number: number}) => ({
        ...row, status: row.issue_number === 22 ? 'unknown' : row.issue_number === 19 ? 'checked' : 'conflict', applied: row.issue_number === 19, detail: row.issue_number === 19 ? '等待验证' : '已接管',
      }))
      await route.fulfill({ json: { repo_id: 'keda-main', receipts } })
    })
    await page.goto('/app/dashboard')
    const panel = page.locator('details').filter({ hasText: '批量恢复' })
    await panel.locator('summary').click()
    for (const checkbox of await panel.getByRole('checkbox').all()) await checkbox.check()
    await panel.getByText('预览已选 4 项').click()
    await expect(panel).toContainText('跳过 · 等待核对')
    await panel.getByText('确认复查 3 项本地证据').click()
    await expect(panel).toContainText('#19 已受理')
    await expect(panel).toContainText('#20 未受理 · 已接管')
    await expect(panel.getByText('确认复查 3 项本地证据')).toHaveCount(0)
    await expect(panel).toContainText('#22 结果未知，请核对回执，勿重复提交。')
    expect(calls).toBe(1)
    await page.setViewportSize({width: 390, height: 844})
    await expect(panel).toBeVisible()
  })

  test('single recovery reloads the actual failure and ignores stale reads', async ({ page }) => {
    const task = { ...FAILED_TASK, status: 'blocked', labels: ['agent/blocked'] }
    await mockBoardApi(page, { tasks: { tasks: [task] } })
    await page.goto('/app/dashboard')
    const row = page.getByTestId('runtime-task-row-keda-main-19')
    await row.locator('[data-task-key]').first().press('Enter')
    await openTaskActions(page)
    const details = page.getByTestId('runtime-task-detail-sheet')
    const plan = { issue_number: 19, plan_id: 'f'.repeat(24), action: 'resume_evidence',
      safe: true, reason: '本地复查', impact: '不调用模型', recorded_commit: 'aaaaaaa', observed_commit: 'aaaaaaa' }
    await page.route('**/keda-main/recovery-preview', route => route.fulfill({ json: { repo_id: 'keda-main', plans: [plan] } }))
    await details.getByText('预览恢复计划').click()
    await page.route('**/keda-main/issues/19/actions', async route => {
      expect(route.request().postDataJSON()).toEqual({ action: 'apply_recovery_plan', plan_id: plan.plan_id })
      await route.fulfill({ json: { ...plan, applied: true, detail: '等待独立验证' } })
    })
    let releaseOld!: () => void
    const old = new Promise<void>(resolve => { releaseOld = resolve })
    let releaseNew!: () => void
    const fresh = new Promise<void>(resolve => { releaseNew = resolve })
    let reads = 0
    await page.route(TASKS_ENDPOINT, async route => {
      const stale = ++reads === 1
      await (stale ? old : fresh)
      const update = stale ? { status: 'completed' } : {status: 'failed', status_reason: '复查发生新失败', failure_reason: '复查发生新失败'}
      await route.fulfill({json: tasksPayload({tasks:[{...task,...update}]})})
    })
    await page.evaluate(() => window.dispatchEvent(new Event('kc:recovery-refresh')))
    await expect.poll(() => reads).toBe(1)
    await details.getByText('确认复查 1 项本地证据').click()
    await expect(details).toContainText('已受理')
    await expect.poll(() => reads).toBeGreaterThan(1)
    releaseOld()
    releaseNew()
    await expect(details).toContainText('复查发生新失败')
    await expect(row).not.toContainText('已完成')
  })

  test('separates current recovery guidance from a previous success', async ({ page }) => {
    await mockBoardApi(page, { tasks: { tasks: [{
      ...FAILED_TASK, status: 'blocked', labels: ['agent/blocked'], last_outcome: 'completed',
      recovery_summary: { owner: 'unknown', reason: '监督返工已用完两次', next_step: '核对阻塞条件和恢复计划' },
    }] } })
    await page.goto('/app/dashboard')
    const row = page.getByTestId('runtime-task-row-keda-main-19')
    await expect(row).toContainText('当前原因：监督返工已用完两次')
    await expect(row).toContainText('责任方：待核实')
    await expect(row.getByTestId('runtime-task-row-outcome')).toHaveText('上次成功')
    await row.locator('[data-task-key]').first().press('Enter')
    await openTaskActions(page)
    const details = page.getByTestId('runtime-task-detail-sheet')
    await expect(details).toContainText('监督返工已用完两次')
    await expect(details).toContainText('下一步：核对阻塞条件和恢复计划')
    await page.route('**/console/repositories/keda-main/recovery-preview', async route => {
      expect(route.request().method()).toBe('POST')
      expect(route.request().postDataJSON()).toEqual({ issue_numbers: [19] })
      await route.fulfill({ json: { repo_id: 'keda-main', plans: [{
        issue_number: 19, safe: false, action: 'request_human', reason: '监督返工已用完两次',
        recorded_commit: 'abcd1234', remote_commit: 'ef567890', remaining_budget: { used: 2, limit: 2, remaining: 0 },
      }] } })
    })
    await details.getByRole('button', { name: '预览恢复计划' }).click()
    await expect(details).toContainText('记录提交：abcd1234')
    await expect(details).toContainText('提交不一致，请先核对版本')
    await expect(details).not.toContainText('保留：当前提交')
    await expect(details).toContainText('已用 2/2，剩余 0')
    await expect(details).toContainText('仅预览，未认领或派发。')
  })

  test('mixed active tasks remain readable together', async ({ page }) => {
    await mockBoardApi(page, { tasks: { tasks: [
      { ...RUNNING_TASK, issue_title: '[Feature] 为 FreshAI POST /v1/chat/completions 增加多模态支持' },
      { ...FAILED_TASK, issue_title: '[Feature] 企业级 MCP 治理——组织空间允许名单与治理策略',
        pipeline_stage: 'verifier', labels: ['type/feature', 'status/backlog', 'priority/P1'] },
      { ...FAILED_TASK, issue_number: 18, task_key: 'keda-main#18',
        issue_title: '[Bug] 修复发布后 CI 检查失败的自动恢复流程', issue_url: 'https://example.test/18',
        status: 'blocked', pipeline_stage: 'supervisor', blocking_reason: 'CI 验证失败，等待人工处理。',
        labels: ['type/bug', 'blocked'] },
      { ...RUNNING_TASK, issue_number: 17, task_key: 'keda-main#17',
        issue_title: '[Feature] 每日科技新闻更新（2026-12-03）', issue_url: 'https://example.test/17', status: 'waiting',
        waiting_reason: 'human_review', pipeline_stage: null, last_outcome: 'completed',
        status_reason: '等待人工评审', pr_number: 17, pr_url: 'https://example.test/pr/17',
        labels: ['type/feature', 'loop/daily-tech-news', 'awaiting-review'] },
      { ...RUNNING_TASK, issue_number: 16, task_key: 'keda-main#16',
        issue_title: '[Feature] 优化任务运行记录与远端同步状态', issue_url: 'https://example.test/16', status: 'unknown',
        pr_number: 16, pr_url: 'https://example.test/pr/16',
        status_reason: '监控标签仍标记运行，但最近运行已结束；当前执行状态待核实' },
    ] } })
    await page.goto('/app/dashboard')
    await expect(page.getByTestId(/runtime-task-row-keda-main-/)).toHaveCount(5)
    await page.screenshot({ path: '/tmp/keda-runtime-multiple-tasks.png', fullPage: true, animations: 'disabled' })
  })

  test('task drawer identifies local and remote executor machines', async ({ page }) => {
    const remoteRunning = {
      ...RUNNING_TASK,
      issue_number: 22,
      task_key: 'keda-main#22',
      issue_title: 'Remote Running Issue',
      issue_url: 'https://example.test/22',
      pr_url: null,
      pr_number: null,
      agent: null,
      preset: null,
      model: null,
      attempt_number: null,
      started_at: null,
      duration_seconds: null,
      executor_host: 'host-b.local',
      executor_is_local: false,
      executor_basis: 'machine_id',
      executor_role: 'running',
      local_run_superseded: true,
    }
    const remoteFailed = {
      ...FAILED_TASK,
      agent: null,
      attempt_number: null,
      started_at: null,
      finished_at: null,
      duration_seconds: null,
      last_outcome: null,
      executor_host: 'host-b.local',
      executor_is_local: false,
      executor_basis: 'machine_id',
      executor_role: 'last_claim',
      local_run_superseded: true,
    }
    const queued = {
      ...FAILED_TASK,
      issue_number: 23,
      task_key: 'keda-main#23',
      issue_title: 'Queued Issue',
      issue_url: 'https://example.test/23',
      status: 'waiting',
      waiting_reason: 'queued',
      status_reason: '当前监控标签：agent/ready',
      agent: null,
      labels: ['agent/ready'],
    }
    await mockBoardApi(page, {
      tasks: {
        tasks: [
          {
            ...RUNNING_TASK,
            executor_host: 'host-a.local',
            executor_is_local: true,
            executor_basis: 'machine_id',
            executor_role: 'running',
            local_run_superseded: false,
          },
          remoteRunning,
          remoteFailed,
          queued,
        ],
        status_counts: { running: 2, waiting: 1, blocked: 0, failed: 1, completed: 0, closed: 0, unknown: 0 },
      },
    })
    await page.goto('/app/dashboard')

    await expect(page.getByTestId('runtime-task-origin')).toHaveCount(4)
    for (const [issue, machine, role] of [
      [21, '本机 · host-a.local', '执行机器'],
      [22, '其他机器 · host-b.local', '执行机器'],
      [19, '其他机器 · host-b.local', '最近认领'],
    ] as const) {
      await page.getByTestId(`runtime-task-row-keda-main-${issue}`).click()
      await openTaskActions(page)
      const executor = page.getByTestId('runtime-task-detail').getByTestId('runtime-task-executor')
      await expect(executor).toHaveText(machine)
      await expect(executor).toHaveAttribute('title', new RegExp(`^${role}`))
      if (issue !== 21) {
        await expect(page.getByTestId('runtime-task-local-run-superseded')).toBeVisible()
      }
      await page.keyboard.press('Escape')
      await expect(page.getByTestId('runtime-task-detail-sheet')).toBeHidden()
    }
    await page.getByTestId('runtime-status-filter').selectOption('all')
    await expect(page.getByTestId('runtime-task-row-keda-main-23')).toBeVisible()
    await page.getByTestId('runtime-status-filter').selectOption('active')
    const screenshotPath = process.env.RV_SCREENSHOT_PATH ?? '/tmp/keda-runtime-task-table.png'
    await page.getByTestId('runtime-task-list').screenshot({ path: screenshotPath, animations: 'disabled' })
  })

  test('task detail distinguishes a draft from a Ready PR with a stale label', async ({ page }) => {
    const warning = 'PR #22 已转为 Ready，Issue 当前标签仍为「运行中」（agent/running）。'
    await mockBoardApi(page, {
      tasks: {
        tasks: [
          RUNNING_TASK,
          {
            ...RUNNING_TASK,
            issue_number: 22,
            task_key: 'keda-main#22',
            issue_url: 'https://example.test/22',
            pr_url: 'https://example.test/pr/22',
            pr_number: 22,
            pr_is_draft: false,
            pr_label_warning: warning,
            anomaly_types: ['label_pr_mismatch'],
          },
        ],
      },
    })
    await page.goto('/app/dashboard')

    await page.getByTestId('runtime-task-row-keda-main-21').click()
    await openTaskActions(page)
    await expect(page.getByTestId('runtime-detail-pr-link')).toHaveText('PR #21 · draft')
    await expect(page.getByTestId('runtime-task-anomalies')).toHaveCount(0)
    await page.keyboard.press('Escape')
    await expect(page.getByTestId('runtime-task-detail-sheet')).toBeHidden()

    await page.getByTestId('runtime-task-row-keda-main-22').click()
    await openTaskActions(page)
    await expect(page.getByTestId('runtime-detail-pr-link')).toHaveText('PR #22')
    await expect(page.getByTestId('runtime-task-anomalies')).toContainText(warning)
    await expect(page.getByTestId('runtime-task-anomalies')).not.toContainText('label_pr_mismatch')
  })

  test('验收超时按本次累计次数展示，原始诊断按需展开', async ({ page }) => {
    const raw = [
      'Failed after 7 attempts.',
      '[kc-recovery-decision] action=uncertain',
      '原因：诊断后追加 1 次尝试仍失败，停止自动恢复。',
      '证据：rv_reexec · Realistic Validation item 1 timed out when keda re-ran its command (>300s): `demo serve`. Check where it stalled.',
      '下一步：排查验收超时，确认检查执行了业务断言并能自行退出。',
    ].join('\n')
    await mockBoardApi(page, { tasks: { tasks: [{ ...FAILED_TASK, last_error_summary: raw }] } })
    await page.goto('/app/dashboard')
    const row = page.getByTestId('runtime-task-row-keda-main-19')
    await expect(row).toContainText('RV-1 验收超时（300 秒） · 累计 7 次（含追加 1 次）')
    await expect(row).not.toContainText('kc-recovery-decision')
    await row.getByText('Broken Issue').click()
    await openTaskActions(page)
    const detail = page.getByTestId('recovery-details')
    await expect(detail).toContainText('验收命令 · demo serve')
    await expect(detail).toContainText('确认检查执行了业务断言')
    await expect(detail.locator('details p')).toBeHidden()
    await detail.getByText('原始诊断').click()
    await expect(detail.locator('details p')).toHaveText(raw)
    await page.getByRole('button', { name: '执行过程', exact: true }).click()
    await expect(detail).toContainText('累计 7 次（含追加 1 次）')
    await expect(detail).toContainText('验收命令 · demo serve')
  })

  test('旧追加失败不把单轮编号和旧故障当作最终结论', async ({ page }) => {
    const raw = 'Failed after 1 attempts.\n[kc-recovery-decision] action=uncertain\n原因：诊断建议的追加修复仍失败，停止自动恢复。\n证据：missing SDK\n下一步：复核日志。'
    await mockBoardApi(page, { tasks: { tasks: [{ ...FAILED_TASK, last_error_summary: raw }] } })
    await page.goto('/app/dashboard')
    const row = page.getByTestId('runtime-task-row-keda-main-19')
    await expect(row).toContainText('旧记录未确认最新原因')
    await expect(row).not.toContainText('累计 1 次')
    await expect(row).not.toContainText('missing SDK')
  })

  test('long failure details scroll inside the task drawer', async ({ page }) => {
    await mockBoardApi(page, {
      tasks: {
        tasks: [{
          ...FAILED_TASK,
          last_error_summary: 'Verifier log line\n'.repeat(160) + 'End of verifier log',
        }],
      },
    })
    await page.goto('/app/dashboard')
    await page.getByTestId('runtime-task-row-keda-main-19').click()
    await openTaskActions(page)

    const drawer = page.getByTestId('runtime-task-detail-sheet')
    const log = drawer.getByTestId('runtime-task-error-summary')
    const viewportHeight = page.viewportSize()!.height
    const closeButton = drawer.getByRole('button', { name: 'Close' })
    await expect(drawer).toBeVisible()
    await expect.poll(() => log.evaluate((element) => element.getBoundingClientRect().bottom)).toBeGreaterThan(viewportHeight)
    await drawer.hover({ position: { x: 180, y: 300 } })
    await page.mouse.wheel(0, 6000)
    await expect.poll(() => log.evaluate((element) => element.getBoundingClientRect().bottom)).toBeLessThan(viewportHeight)
    await closeButton.click()
    await expect(drawer).toBeHidden()
  })

  test('status filter narrows rows to the chosen bucket', async ({ page }) => {
    await mockBoardApi(page)
    await page.goto('/app/dashboard')

    await page.getByTestId('runtime-status-filter').selectOption('failed')
    await expect(page.getByTestId('runtime-task-row-keda-main-19')).toBeVisible()
    await expect(page.getByTestId('runtime-task-row-keda-main-21')).toHaveCount(0)
  })

  test('source column filters Loop tasks while keeping status selection', async ({ page }) => {
    const loopTask = {
      ...RUNNING_TASK,
      issue_number: 24,
      task_key: 'keda-main#24',
      issue_title: 'Scheduled Loop Issue',
      labels: ['agent/running', 'loop/nightly-check'],
      label_colors: { 'loop/nightly-check': '1d76db' },
    }
    await mockBoardApi(page, { tasks: { tasks: [RUNNING_TASK, loopTask, FAILED_TASK] } })
    await page.goto('/app/dashboard')

    await expect(page.getByTestId('runtime-task-table-head')).toBeVisible()
    await expect(page.getByTestId('runtime-task-row-keda-main-24')).toContainText('Loop · nightly-check')
    const row = page.getByTestId('runtime-task-row-keda-main-24')
    const labels = row.getByRole('button', { name: /查看全部 2 个标签/ })
    await expect(labels).toContainText('+1')
    await labels.click()
    const popup = page.getByRole('dialog', { name: '任务标签' })
    await expect(popup.getByText('loop/nightly-check', { exact: true })).toHaveCSS('background-color', 'rgb(29, 118, 219)')
    await page.keyboard.press('Escape')
    await expect(labels).toBeFocused()
    await expect(page.getByTestId('runtime-task-detail-sheet')).not.toBeAttached()
    const search = page.getByTestId('runtime-task-search')
    await search.fill('nightly-check')
    await expect(labels).toContainText('loop/nightly-check')
    await search.clear()
    const originFilter = page.getByTestId('runtime-origin-filter')
    await originFilter.selectOption('PRD')
    await expect(page.getByTestId('runtime-task-origin')).toHaveText(['PRD'])
    await originFilter.selectOption('Issue')
    await expect(page.getByTestId('runtime-task-origin')).toHaveText(['Issue'])
    await originFilter.selectOption('Loop')
    await expect(page.getByTestId('runtime-task-row-keda-main-24')).toBeVisible()
    await expect(page.getByTestId('runtime-task-row-keda-main-21')).toHaveCount(0)
    await page.getByTestId('runtime-status-filter').selectOption('failed')
    await expect(page.getByTestId('runtime-task-empty')).toContainText('没有符合筛选条件')
    await page.getByTestId('runtime-origin-filter').selectOption('all')
    await expect(page.getByTestId('runtime-task-row-keda-main-19')).toBeVisible()
  })

  test('search matches issue number, repo and title', async ({ page }) => {
    await mockBoardApi(page)
    await page.goto('/app/dashboard')

    await page.getByTestId('runtime-task-search').fill('21')
    await expect(page.getByTestId('runtime-task-row-keda-main-21')).toBeVisible()
    await expect(page.getByTestId('runtime-task-row-keda-main-19')).toHaveCount(0)

    await page.getByTestId('runtime-task-search').fill('Broken')
    await expect(page.getByTestId('runtime-task-row-keda-main-19')).toBeVisible()
    await expect(page.getByTestId('runtime-task-row-keda-main-21')).toHaveCount(0)

    await page.getByTestId('runtime-task-search').fill('nomatch')
    await expect(page.getByTestId('runtime-task-empty')).toContainText('没有符合筛选条件')
  })

  test('structured tool calls are expanded by default and load automatically', async ({
    page,
  }) => {
    await mockBoardApi(page)
    await page.goto('/app/dashboard')

    await page.getByTestId('runtime-task-row-keda-main-19').click()
    await openTaskActions(page)
    const toggle = page.getByTestId('runtime-invocation-toggle')
    await expect(toggle).toHaveAttribute('aria-expanded', 'true')
    await expect(page.getByTestId('runtime-invocation-panel')).toBeVisible()
    await expect(page.getByTestId('runtime-invocation-row')).toHaveCount(1)
  })

  test('queued tasks isolate historical failures and only load history on demand', async ({ page }) => {
    await page.clock.install()
    const queuedTask = {
      ...FAILED_TASK,
      status: 'waiting',
      waiting_reason: 'queued',
      status_reason: '当前监控标签：agent/ready',
      labels: ['agent/ready'],
      pipeline_stage: 'fix',
      preset: 'old-preset',
      model: 'old-model',
      executor_host: 'old-host',
      unclosed_invocation_executor: 'old-executor',
      last_error_summary: 'Old run requested a commit but produced no file changes.',
      failure_stage: 'fix',
      failure_reason: 'Old executor failure',
    }
    await mockBoardApi(page, { tasks: { tasks: [queuedTask] } })
    let logReads = 0
    let invocationReads = 0
    await page.route(ATTEMPTS_ENDPOINT, (route) => {
      invocationReads += 1
      return route.fulfill({ json: { attempts: [], invocations: [] } })
    })
    await page.route('**/api/v1/agent-runner/console/repositories/*/issues/*/logs*', (route) => {
      logReads += 1
      return route.fulfill({ json: {
        status: 'ok', content: 'Historical failure log', next_offset: 22,
        attempt_id: 'old-attempt.log', latest_attempt_id: 'old-attempt.log', eof: true,
      } })
    })
    await page.goto('/app/dashboard')
    const openQueuedTask = async () => {
      const row = page.getByTestId('runtime-task-row-keda-main-19')
      await expect(row).toContainText('本轮尚未开始')
      await expect(row.getByTestId('runtime-task-phase')).toHaveCount(0)
      for (const historicalLabel of ['最近执行', '上次运行结果', 'old-preset', 'old-host', 'old-executor', '开始：', '耗时']) {
        await expect(row).not.toContainText(historicalLabel)
      }
      await row.click()
      await openTaskActions(page)
      await expect(page.getByTestId('runtime-task-queued-notice')).toContainText('本轮尚未开始')
      await expect(page.getByTestId('runtime-task-history-toggle')).toHaveAttribute('aria-expanded', 'false')
      await expect(page.getByTestId('runtime-task-history')).toHaveText('查看历史运行记录')
      await expect(page.getByTestId('runtime-task-detail')).not.toContainText('上次运行结果')
      await expect(page.getByTestId('runtime-task-error-summary')).toHaveCount(0)
      await expect(page.getByTestId('runtime-task-diagnosed-failure')).toHaveCount(0)
      await expect(page.getByTestId('runtime-task-current')).not.toContainText('上次运行结果')
      await expect(page.getByTestId('runtime-task-current').getByTestId('runtime-task-phase')).toHaveCount(0)
      await expect(page.getByTestId('runtime-detail-agent')).toHaveCount(0)
      await expect(page.getByRole('heading', { name: '实时输出' })).toHaveCount(0)
      expect(logReads).toBe(0)
      expect(invocationReads).toBe(0)
    }
    await openQueuedTask()
    await page.reload()
    await openQueuedTask()
    await page.getByTestId('runtime-task-detail-sheet').screenshot({ path: '/tmp/keda-queued-history-isolation.png' })
    await page.setViewportSize({ width: 440, height: 900 })
    await expect(page.getByTestId('runtime-task-queued-notice')).toBeVisible()
    await page.getByTestId('runtime-task-detail-sheet').screenshot({ path: '/tmp/keda-queued-history-isolation-narrow.png' })

    await page.getByTestId('runtime-task-history-toggle').click()
    await expect(page.getByTestId('runtime-task-history').getByTestId('runtime-task-phase')).toHaveText('上次运行阶段：修复')
    await expect(page.getByTestId('runtime-task-history')).toContainText('执行器：claude')
    await expect(page.getByTestId('runtime-task-history')).toContainText('Preset：old-preset')
    await expect(page.getByTestId('runtime-task-error-summary')).toContainText('上次运行失败原因')
    await expect(page.getByRole('heading', { name: '历史输出' })).toBeVisible()
    await expect(page.getByTestId('prd-issue-output-content')).toContainText('Historical failure log')
    await expect(page.getByTestId('prd-issue-output-attempt')).toContainText('历史日志文件')
    await expect(page.getByTestId('prd-issue-output-toggle')).toHaveCount(0)
    await expect.poll(() => invocationReads).toBeGreaterThan(0)
    // 开发模式 StrictMode 可重复执行首次 effect；验证后续时间推进不产生轮询。
    const initialLogReads = logReads
    const initialInvocationReads = invocationReads
    await page.clock.runFor(6000)
    expect(logReads).toBe(initialLogReads)
    expect(invocationReads).toBe(initialInvocationReads)
    await page.getByTestId('runtime-task-history-toggle').click()
    await expect(page.getByTestId('runtime-task-history')).toHaveText('查看历史运行记录')
    await expect(page.getByTestId('runtime-task-detail')).not.toContainText('上次运行结果')
    await expect(page.getByTestId('runtime-task-error-summary')).toHaveCount(0)
    await page.goto('/app/companion')
    const companionRow = page.getByTestId('desktop-companion-row-keda-main-19')
    await expect(companionRow).toContainText('本轮尚未开始')
    await expect(companionRow.getByTestId('runtime-task-phase')).toHaveCount(0)
    for (const historicalLabel of ['最近执行', '上次运行结果', 'old-preset', 'old-host', '耗时']) {
      await expect(companionRow).not.toContainText(historicalLabel)
    }
  })

  test('a new run replaces the open historical output in the same task drawer', async ({ page }) => {
    await page.clock.install()
    await mockBoardApi(page)
    let currentTask: Record<string, unknown> = FAILED_TASK
    let currentLog = 'Previous run output'
    let runtimeReads = 0
    await page.route(TASKS_ENDPOINT, (route) => {
      runtimeReads += 1
      return route.fulfill({ json: tasksPayload({ tasks: [currentTask] }) })
    })
    await page.route('**/api/v1/agent-runner/overview/issue-revision', (route) =>
      route.fulfill({ json: { revision: currentTask.invocation_run_id ?? 'old-run' } }),
    )
    await page.route('**/api/v1/agent-runner/overview/snapshots', (route) => route.fulfill({ json: {
      repositories: [], missing_repo_ids: [], sync_status: 'ready', scanned_at: null,
    } }))
    await page.route('**/api/v1/agent-runner/console/repositories/*/issues/*/logs*', (route) =>
      route.fulfill({ json: {
        status: 'ok', content: currentLog, next_offset: currentLog.length,
        attempt_id: `${currentTask.invocation_run_id ?? 'old'}.log`, eof: true,
      } }),
    )
    await page.goto('/app/dashboard')
    await page.getByTestId('runtime-task-row-keda-main-19').click()
    await openTaskActions(page)
    await expect(page.getByTestId('prd-issue-output-content')).toContainText('Previous run output')
    const readsBeforeRestart = runtimeReads
    currentTask = {
      ...RUNNING_TASK, issue_number: 19, task_key: FAILED_TASK.task_key,
      invocation_run_id: 'new-run', started_at: '2026-06-11T10:00:00+00:00',
    }
    currentLog = 'New run output'
    await expect.poll(async () => {
      await page.clock.runFor(2000)
      return runtimeReads
    }).toBeGreaterThan(readsBeforeRestart)
    await expect(page.getByRole('heading', { name: '实时输出' })).toBeVisible()
    await expect(page.getByTestId('runtime-task-history')).toHaveCount(0)
    await expect(page.getByTestId('prd-issue-output-content')).toContainText('New run output')
    await expect(page.getByTestId('prd-issue-output-content')).not.toContainText('Previous run output')
    await expect(page.getByTestId('prd-issue-output-attempt')).toContainText('new-run.log')
  })

  test('structured calls refresh before the run finishes', async ({ page }) => {
    await mockBoardApi(page)
    let invocationFinished = false
    await page.route(ATTEMPTS_ENDPOINT, (route) => {
      expect(new URL(route.request().url()).searchParams.has('finished_at')).toBe(false)
      return route.fulfill({
        json: {
          attempts: [],
          invocations: [{
            invocation_id: 'inv-live',
            phase: 'implementation',
            role: 'implementer',
            executor: 'codex',
            outcome: invocationFinished ? 'ok' : 'unclosed',
            duration_seconds: invocationFinished ? 15 : null,
            requested_model: 'gpt-6-luna',
            reported_model: invocationFinished ? 'gpt-6-luna-20261126' : null,
          }],
        },
      })
    })
    await page.goto('/app/dashboard')
    await page.getByTestId('runtime-task-row-keda-main-21').click()
    await openTaskActions(page)
    const row = page.getByTestId('runtime-invocation-row')
    await expect(row).toContainText('未闭合')
    await expect(row).toContainText('KC 下发：gpt-6-luna')
    invocationFinished = true
    await expect(row).toContainText('15s', { timeout: 10_000 })
    await expect(row).toContainText('执行器报告：gpt-6-luna-20261126')
  })

  test('unreadable PRD link says so instead of drawing an empty bar', async ({ page }) => {
    await mockBoardApi(page)
    await page.goto('/app/dashboard')

    // 默认选中运行任务；这里显式点开无 PRD 的失败任务。
    await page.getByTestId('runtime-task-row-keda-main-19').click()
    await openTaskActions(page)
    await expect(page.getByTestId('runtime-impact-no-prd')).toContainText('未关联 PRD')
    await expect(page.getByTestId('runtime-impact-bar')).toHaveCount(0)
  })

  test('degraded sources and pending first sync are disclosed, not folded into empty', async ({
    page,
  }) => {
    await mockBoardApi(page, {
      tasks: {
        tasks: [],
        status_counts: {
          running: 0,
          waiting: 0,
          blocked: 0,
          failed: 0,
          completed: 0,
          closed: 0,
          unknown: 0,
        },
        unavailable_sources: ['run_history'],
        sync_status: 'pending_first_sync',
        scanned_at: null,
      },
    })
    await page.goto('/app/dashboard')

    await expect(page.getByTestId('runtime-degraded')).toBeVisible()
    await expect(page.getByTestId('runtime-source-partial')).toContainText('运行历史不可用')
    await expect(page.getByTestId('runtime-task-empty')).toBeVisible()
  })

  test('missing helper keeps the web board usable', async ({ page }) => {
    await mockBoardApi(page, {
      companion: {
        status: 'not_installed',
        hint: '桌面运行时缺失：源码环境执行 `uv sync` 并重启 Console，网页看板不受影响。',
      },
    })
    await page.goto('/app/dashboard')

    await expect(page.getByTestId('dashboard-companion-hint')).toContainText('桌面运行时缺失')
    await expect(page.getByTestId('runtime-task-list')).toBeVisible()
  })

  test('switching to the monitor view hides the task board', async ({ page }) => {
    await mockBoardApi(page)
    await page.goto('/app/dashboard')

    await expect(page.getByTestId('runtime-task-list')).toBeVisible()
    await page.getByTestId('dashboard-view-monitor').click()
    // 仓库卡片这一侧读的是快照端点（本 spec 不顶替），因此只断言看板确实让位。
    await expect(page.getByTestId('runtime-task-list')).toHaveCount(0)
    await expect(page.getByTestId('dashboard-open-companion')).toHaveCount(0)
  })
})

test.describe('desktop companion page (mocked API)', () => {
  test('stale running labels remain visible as unknown in the companion', async ({ page }) => {
    await mockBoardApi(page, { tasks: { tasks: [{ ...FAILED_TASK, status: 'unknown',
      status_reason: '监控标签仍标记运行，但最近运行已结束；当前执行状态待核实' }],
      status_counts: { running: 0, waiting: 0, blocked: 0, failed: 0, completed: 0, closed: 0, unknown: 1 } } })
    await page.goto('/app/companion')
    await expect(page.getByTestId('desktop-companion-count-unknown')).toHaveText('状态未知 1')
    await expect(page.getByTestId('desktop-companion-row-keda-main-19')).toContainText('当前执行状态待核实')
  })

  test('shows only six pipeline nodes beside blocked status in a narrow window', async ({ page }) => {
    await page.setViewportSize({ width: 380, height: 760 })
    const pipelineStages = ['verifier', 'implementation', 'review', null, 'future_phase']
    await mockBoardApi(page, {
      tasks: {
        tasks: pipelineStages.map((pipelineStage, index) => ({
          ...RUNNING_TASK,
          issue_number: 294 + index,
          task_key: `keda-main#${294 + index}`,
          status: 'blocked',
          status_reason: '当前监控标签：agent/blocked',
          anomaly_types: [],
          labels: ['agent/blocked'],
          pipeline_stage: pipelineStage,
          phase: null,
          prd_path: null,
        })),
        status_counts: {
          running: 0,
          waiting: 0,
          blocked: pipelineStages.length,
          failed: 0,
          completed: 0,
          closed: 0,
          unknown: 0,
        },
      },
    })
    await page.goto('/app/companion')
    const stageLabels = ['校验', '实现', '审核', null, null]
    for (const [index, label] of stageLabels.entries()) {
      const row = page.getByTestId(`desktop-companion-row-keda-main-${294 + index}`)
      if (label) {
        await expect(row.getByTestId('runtime-task-phase')).toHaveText(`最近阶段：${label}`)
      } else {
        await expect(row.getByTestId('runtime-task-phase')).toHaveCount(0)
        await expect(row).toContainText('暂无阶段记录')
      }
      await expect(row.getByTestId('runtime-task-status-reason')).toContainText('agent/blocked')
    }
    await expect(page.getByTestId('desktop-companion-list')).toBeVisible()
    await expect(page.getByTestId('desktop-companion-count-blocked')).toHaveText('阻塞 5')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy()
    await page.screenshot({ path: '/tmp/keda-runtime-phase-narrow.png', fullPage: true })
  })

  test('lists active tasks compactly and keeps the overflow scrollable', async ({ page }) => {
    const activeTasks = [1, 2, 3, 4, 5].map((index) => ({
      ...RUNNING_TASK,
      issue_number: 100 + index,
      task_key: `keda-main#${100 + index}`,
      issue_title: `Active Issue ${index}`,
    }))
    await mockBoardApi(page, {
      tasks: {
        tasks: activeTasks,
        status_counts: {
          running: activeTasks.length,
          waiting: 0,
          blocked: 0,
          failed: 0,
          completed: 0,
          closed: 0,
          unknown: 0,
        },
      },
    })
    await page.goto('/app/companion')

    await expect(page.getByTestId('desktop-companion')).toBeVisible()
    // 计数条把溢出任务的数量提前给出，不必滚到底数行。
    await expect(page.getByTestId('desktop-companion-count-running')).toHaveText('运行中 5')
    await expect(page.getByTestId('desktop-companion-count-blocked')).toHaveCount(0)
    // 超出紧凑高度的任务不丢弃：仍在同一列表里，靠滚动看到。
    await expect(page.getByTestId(/desktop-companion-row-/)).toHaveCount(5)
    await expect(page.getByTestId('desktop-companion-list')).toHaveCSS('overflow-y', 'auto')
    await expect(page.getByTestId('desktop-companion-hidden')).toContainText('滚动')
    // 每轮只为前四项读取触达读数，第五项显式说明「本轮未取数」，不伪造比例条。
    await expect(page.getByTestId('runtime-impact-skipped')).toHaveCount(1)
  })

  test('disconnected Console tells the operator instead of showing stale rows', async ({
    page,
  }) => {
    await mockBoardApi(page, {
      tasks: {
        unavailable_sources: ['monitor_snapshot', 'run_history', 'prd_lifecycle'],
      },
    })
    await page.goto('/app/companion')

    await expect(page.getByTestId('desktop-companion-partial')).toBeVisible()
  })
})

 test('列宽可持久化且等待任务展示上游依赖', async ({ page }) => {
  await mockBoardApi(page, { tasks: { tasks: [
    { ...RUNNING_TASK, issue_url: 'https://example.test/issues/21' },
    { ...RUNNING_TASK, issue_number: 199, task_key: 'keda-main#199', issue_title: '等待上游的任务', issue_url: 'https://example.test/issues/199', status: 'waiting', waiting_reason: 'dependency', labels: ['agent/waiting'], dependency_issues: [21], dependency_sequence: 'stack' },
  ] } })
  await page.goto('/app/dashboard')
  await expect(page.getByTestId('runtime-task-row-keda-main-199')).toContainText('等待依赖')
  await expect(page.getByTestId('runtime-task-dependencies').first()).toContainText('依赖 #21 · 运行中')
  await expect(page.getByTestId('runtime-task-dependencies').first().getByRole('link')).toHaveAttribute('href', 'https://example.test/issues/21')
  await expect(page.getByTestId('runtime-task-dependency-policy').first()).toContainText('无需等待合并')
  const handle = page.getByRole('separator', { name: '调整来源列宽', exact: true })
  const bounds = await handle.boundingBox()
  if (!bounds) throw new Error('列宽拖动柄不可见')
  await page.mouse.move(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2)
  await page.mouse.down()
  await page.mouse.move(bounds.x + 90, bounds.y + bounds.height / 2)
  await page.mouse.up()
  await expect.poll(async () => page.evaluate(() => JSON.parse(localStorage.getItem('keda.runtime.column-widths.v1') || '{}').origin)).toBeGreaterThan(170)
  const resized = await page.getByTestId('runtime-task-table-head').evaluate((head) => getComputedStyle(head).gridTemplateColumns)
  await page.reload()
  await expect.poll(async () => page.getByTestId('runtime-task-table-head').evaluate((head) => getComputedStyle(head).gridTemplateColumns)).toBe(resized)
  await page.screenshot({ path: '/tmp/keda-watchboard-wide.png', fullPage: true })
  await page.getByRole('button', { name: '恢复默认列宽', exact: true }).click()
  await expect.poll(async () => page.evaluate(() => localStorage.getItem('keda.runtime.column-widths.v1'))).toBe('{}')
  await page.setViewportSize({ width: 440, height: 900 })
  await expect(page.getByTestId('runtime-task-table-scroll')).toBeVisible()
  await page.screenshot({ path: '/tmp/keda-watchboard-narrow.png', fullPage: true })
})

 test('主线依赖直接显示关闭条件', async ({ page }) => {
  await mockBoardApi(page, { tasks: { tasks: [{ ...RUNNING_TASK, status: 'waiting', waiting_reason: 'dependency', labels: ['agent/waiting'], dependency_issues: [198], dependency_sequence: 'via-main' }] } })
  await page.goto('/app/dashboard')
  await expect(page.getByTestId('runtime-task-row-keda-main-21')).toContainText('等待上游 Issue 关闭')
  await expect(page.getByTestId('runtime-task-row-keda-main-21')).toContainText('依赖：#198')
})

test('分栏保持顶部控件位置，按等待原因分组并说明缺少的时间记录', async ({ page }) => {
  await page.setViewportSize({ width: 1072, height: 950 })
  const tasks = ['human_review', 'ci', 'dependency', 'human_review'].map((waiting_reason, index) => ({
    ...RUNNING_TASK, task_key: 'keda-main#' + (30 + index), issue_number: 30 + index,
    status: 'waiting', waiting_reason, started_at: null, duration_seconds: null,
  }))
  await mockBoardApi(page, { tasks: { tasks } })
  await page.goto('/app/dashboard/?view=table')
  const sidebar = page.getByRole('complementary')
  await sidebar.getByRole('button', { name: '展开导航栏' }).click()
  await expect(sidebar).toHaveCSS('width', '184px')
  const toolbar = page.getByTestId('task-toolbar')
  const split = toolbar.getByRole('button', { name: '分栏', exact: true })
  const search = page.getByTestId('runtime-task-search')
  const sort = page.getByTestId('runtime-task-sort-field')
  await search.fill('keda')
  const before = await split.boundingBox()
  expect((await sort.boundingBox())!.y).toBe((await search.boundingBox())!.y)
  await split.click()
  await expect(page.getByTestId('dashboard-view-monitor')).toBeVisible()
  await expect(page.getByTestId('runner-status-bar')).toBeVisible()
  await expect(search).toHaveValue('keda')
  expect(await split.boundingBox()).toEqual(before)
  expect((await sort.boundingBox())!.y).toBe((await search.boundingBox())!.y)
  for (const heading of ['待人工评审 · 2', '等待 CI · 1', '等待依赖 · 1']) {
    await expect(page.getByText(heading, { exact: true })).toBeVisible()
  }
  await expect(page.getByText(/未记录开始时间/)).toBeVisible()
  await page.keyboard.press('j')
  await expect(page.locator('[data-task-key="keda-main#33"]')).toHaveAttribute('aria-current', 'true')
  await toolbar.getByRole('button', { name: '表格', exact: true }).click()
  await expect(search).toHaveValue('keda')
  expect(await split.boundingBox()).toEqual(before)
})

test('1060px 表格和分栏都能查看执行时间线并打开阶段日志', async ({ page }) => {
  await page.setViewportSize({ width: 1060, height: 950 })
  await mockBoardApi(page)
  await page.route(ATTEMPTS_ENDPOINT, route => route.fulfill({ json: { attempts: [], invocations: [{
    invocation_id: 'late-start', phase: 'implement', role: 'executor', executor: 'codex', outcome: 'completed',
    started_at: '2026-06-11T09:50:00+00:00', duration_seconds: 120,
  }] } }))
  await page.goto('/app/dashboard/?view=table')
  await page.getByTestId('runtime-task-row-metadata').first().click()
  const sheet = page.getByTestId('runtime-task-detail-sheet')
  await expect(sheet.getByTestId('execution-timeline')).toContainText('2m 00s')
  await expect(sheet.getByRole('button', { name: /^(任务操作|执行时间线)$/ })).toHaveCount(0)
  await openTaskActions(page)
  await expect(sheet.getByTestId('execution-timeline')).toBeHidden()
  await sheet.getByRole('button', { name: '执行过程', exact: true }).click()
  await expect(sheet.getByTestId('execution-timeline')).toContainText('2m 00s')
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: '分栏', exact: true }).click()
  const detail = page.getByRole('region', { name: '分栏任务详情' })
  const timeline = detail.getByTestId('execution-timeline')
  await expect(timeline).toBeInViewport()
  await expect(timeline).toContainText('30m 00s')
  await expect(timeline.locator('button [style]').first()).toHaveAttribute('style', /left: 50%/)
  await expect.poll(() => detail.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
  await timeline.getByRole('button').first().click()
  await detail.getByRole('button', { name: /查看本次日志/ }).click()
  await expect(detail.getByRole('button', { name: '日志', exact: true })).toHaveAttribute('aria-pressed', 'true')
})

test('分栏保留任务选择，窄屏自动切回抽屉', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await mockBoardApi(page)
  await page.goto('/app/dashboard/')
  await page.getByRole('button', { name: '分栏', exact: true }).click()
  await page.getByRole('button', { name: /keda-main#21/ }).first().click()
  const split = page.getByRole('region', { name: '分栏任务详情' })
  await expect(split.getByTestId('runtime-task-detail')).toBeVisible()
  await split.getByRole('button', { name: '展开详情' }).click()
  await expect(page.getByTestId('runtime-task-detail-sheet')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(split.getByTestId('runtime-task-detail')).toBeVisible()
  await page.setViewportSize({ width: 390, height: 840 })
  await expect(page.getByTestId('runtime-task-detail-sheet')).toBeVisible()
  await expect(page.getByTestId('runtime-task-detail-sheet').getByRole('button', { name: '状态与操作', exact: true })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('runtime-task-detail')).toHaveCount(0)
})

test('分栏按当前排序切换任务，保留页签并按需加载本机账本', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await mockBoardApi(page)
  await page.route('**/console/stats/issues?*', route => {
    const params = new URL(route.request().url()).searchParams
    expect(params.get('repo_id')).toBe('keda-main')
    expect(params.get('include_github')).toBe('false')
    return route.fulfill({ json: { repositories: [] } })
  })
  await page.route('**/model-pricing', route => route.fulfill({ json: { models: [] } }))
  await page.goto('/app/dashboard/?view=split')
  const detail = page.getByRole('region', { name: '分栏任务详情' })
  await expect(detail.getByTestId('execution-timeline')).toContainText('2m 00s')
  await detail.getByRole('button', { name: '交付证据' }).click()
  await page.keyboard.press('j')
  await expect(detail.getByRole('heading', { name: 'Broken Issue' })).toBeVisible()
  await expect(detail.getByText(/暂无可打开/)).toBeVisible()
  await detail.getByRole('button', { name: '成本' }).click()
  await expect(detail).toContainText('期间没有该任务的执行用量')
  await page.keyboard.press('k')
  await expect(detail.getByRole('heading', { name: 'Running Issue' })).toBeVisible()
  await expect(detail.getByRole('button', { name: '成本' })).toHaveAttribute('aria-pressed', 'true')
  const separator = page.getByRole('separator', { name: '调整任务分栏' })
  await separator.press('ArrowRight')
  await expect(separator).toHaveAttribute('aria-valuenow', '40')
  await expect(page.getByTestId('runner-status-bar')).toBeVisible()
  await expect(page.getByTestId('dashboard-view-monitor')).toBeVisible()
})

test('保存组合搜索，命令面板打开筛选外任务后仍保留视图', async ({ page }) => {
  await mockBoardApi(page)
  await page.goto('/app/dashboard/?view=split')
  await page.route(TASKS_ENDPOINT + '?refresh_evidence=false', route => route.fulfill({ json: tasksPayload() }))
  const search = page.getByTestId('runtime-task-search')
  await search.fill('keda codex')
  await page.getByRole('button', { name: '视图', exact: true }).click()
  await page.getByLabel('视图名称').fill('我的运行')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await page.keyboard.press('Escape')
  await page.reload()
  await page.getByRole('button', { name: '视图', exact: true }).click()
  await page.getByRole('button', { name: '我的运行', exact: true }).click()
  await expect(search).toHaveValue('keda codex')
  await page.keyboard.press('Control+k')
  await page.getByRole('dialog').getByRole('searchbox').fill('claude 19')
  await expect(page.getByRole('dialog').getByRole('link', { name: /Broken Issue/ })).toBeVisible()
  await page.getByRole('dialog').getByRole('searchbox').press('Enter')
  const detail = page.getByRole('region', { name: '分栏任务详情' })
  await expect(detail).toContainText('筛选外')
  await expect(detail).toContainText('Broken Issue')
  await expect(search).toHaveValue('keda codex')
  await search.press('Enter')
  await expect(detail).toContainText('Running Issue')
})

test('日志查找可往返定位，保留原始内容', async ({ page }) => {
  await mockBoardApi(page)
  const content = 'commit a\n通过\nCOMMIT b'
  await page.route('**/api/v1/agent-runner/console/repositories/*/issues/*/logs*', route =>
    route.fulfill({ json: { status: 'ok', content, next_offset: content.length, attempt_id: 'history.log', eof: true } }),
  )
  await page.goto('/app/dashboard/?view=split')
  await page.getByRole('button', { name: /keda-main#19/ }).click()
  await page.getByRole('button', { name: '日志', exact: true }).click()
  await page.getByTestId('prd-issue-output-full-log-tab').click()
  const output = page.getByTestId('prd-issue-output-content')
  const search = page.getByRole('searchbox', { name: '查找当前日志' })
  await search.fill('commit')
  await expect(output.locator('mark')).toHaveText('commit')
  await search.press('Enter')
  await expect(output.locator('mark')).toHaveText('COMMIT')
  await search.press('Shift+Enter')
  await expect(output.locator('mark')).toHaveText('commit')
  expect(await output.textContent()).toBe(content)
})

test('阶段打开日志后可以定位范围外的错误并从全局搜索直达日志', async ({ page }) => {
  await mockBoardApi(page)
  const content = '[Runner] prepare\n[code] phase=implement pass\n[Runner] error: invalid'
  await page.route('**/api/v1/agent-runner/console/repositories/*/issues/*/logs*', route =>
    route.fulfill({ json: { status: 'ok', content, next_offset: content.length, attempt_id: 'run.log', eof: true } }))
  await page.route(TASKS_ENDPOINT + '?refresh_evidence=false', route => route.fulfill({ json: tasksPayload() }))
  await page.goto('/app/dashboard/?view=split')
  await page.getByTestId('execution-timeline').getByRole('button').first().click()
  await page.getByRole('button', { name: /查看本次日志/ }).click()
  await expect(page.getByLabel('日志阶段')).toHaveValue('implement')
  await expect(page.getByRole('button', { name: 'Agent 动态' })).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: '定位错误' }).click()
  await expect(page.getByTestId('prd-issue-output-content').locator('mark')).toHaveText('error')
  await page.keyboard.press('Control+k')
  await page.getByRole('dialog').getByRole('searchbox').fill('19 执行日志')
  await page.getByRole('dialog').getByRole('link', { name: /19.*执行日志/ }).click()
  await expect(page.getByRole('dialog')).toContainText('Broken Issue')
  await expect(page.getByRole('dialog').getByLabel('日志阶段')).toBeVisible()
})

test('失败详情仅解释当前调用的错误，跨块识别且不展示凭据', async ({ page }) => {
  await mockBoardApi(page)
  const attempt = 'issue-21-20261215-101000.log'
  await page.route(ATTEMPTS_ENDPOINT, route => route.fulfill({ json: { attempts: [], invocations: [{
    invocation_id: 'inv-fix', phase: 'fix', executor: 'claude', log_attempt_id: attempt,
    started_at: RUNNING_TASK.started_at, duration_seconds: 1, outcome: 'error',
    failure_category: 'nonzero_exit', exit_code: 1,
  }] } }))
  await page.route('**/api/v1/agent-runner/console/repositories/*/issues/*/logs*', route => {
    const params = new URL(route.request().url()).searchParams
    expect(params.get('attempt_id')).toBe(attempt)
    const first = params.get('offset') === '0'
    const content = first
      ? '[agent error] permission denied\n[kc-invocation-start] invocation=inv-fix phase=fix\n[17:26:30] [agent error] Failed to authenticate: OAuth ses'
      : 'sion expired and could not be refreshed token=private-example\n[kc-invocation-end] invocation=inv-fix phase=fix\n[agent error] rate limit'
    return route.fulfill({ json: { status: 'ok', attempt_id: attempt, content, next_offset: first ? 128 : 256, eof: !first } })
  })
  await page.goto('/app/dashboard/?view=split')
  await page.getByTestId('execution-timeline').getByRole('button').first().click()
  const detail = page.getByTestId('call-detail')
  await expect(detail).toContainText('退出码 1')
  await expect(detail).toContainText('OAuth 登录已过期')
  await expect(detail).not.toContainText('private-example')
})

test('回放链接按调用 ID 跨块定位历史尝试，同阶段重试不混入', async ({ page }) => {
  await mockBoardApi(page)
  const attempt = 'issue-21-20261215-101000.log'
  await page.route(ATTEMPTS_ENDPOINT, route => route.fulfill({ json: { attempts: [], invocations: [{
    invocation_id: 'inv-2', phase: 'implement', executor: 'codex', log_attempt_id: attempt,
    started_at: RUNNING_TASK.started_at, duration_seconds: 2, outcome: 'ok',
  }] } }))
  await page.route('**/api/v1/agent-runner/console/repositories/*/issues/*/logs*', route => {
    const params = new URL(route.request().url()).searchParams
    if (params.get('attempt_id') !== attempt) return route.fulfill({ json: { status: 'no_attempt' } })
    const first = params.get('offset') === '0'
    const content = first ? '[kc-invocation-start] invocation=inv-1 phase=implement\n别的尝试\n[kc-invocation-start] invocation=inv-2 phase=implement\n' :
      '真实调用正文\n[kc-invocation-end] invocation=inv-2 phase=implement\n后续任务'
    return route.fulfill({ json: { status: 'ok', attempt_id: attempt, latest_attempt_id: 'new.log',
      content, next_offset: first ? 50 : 100, eof: !first } })
  })
  await page.goto('/app/dashboard/?task=keda-main%2321&panel=logs&invocation=inv-2')
  const output = page.getByTestId('prd-issue-output-content')
  await expect(output).toContainText('真实调用正文')
  await expect(output).toHaveAttribute('aria-label', 'Issue Agent 动态')
  await expect(output).not.toContainText('kc-invocation-end')
  await page.getByRole('button', { name: '完整日志' }).click()
  await expect(output).toHaveText(/^\[kc-invocation-start\]/)
  await expect(output).not.toContainText('别的尝试')
  await expect(output).not.toContainText('后续任务')
  await page.getByRole('button', { name: '全部日志', exact: true }).click()
  await expect(output).toContainText('别的尝试')
})


test('时间线区分上报与配置，重叠调用不重复计时，缺价不补零', async ({ page }) => {
  await mockBoardApi(page)
  const usage = { input_tokens: 1000, output_tokens: 200, cache_read_input_tokens: 500,
    cache_creation_input_tokens: 0, total_tokens: 1700, usage_count: 1 }
  const call = { phase: 'implementation', executor: 'codex', role: 'executor', outcome: 'ok',
    started_at: '2026-06-11T09:35:00+00:00', duration_seconds: 120, token_usage: usage }
  await page.route('**/model-pricing', route => route.fulfill({ json: { models: [
    { model_id: 'sample-1', input_usd_per_million: 1, output_usd_per_million: 5,
      cache_read_usd_per_million: 0.1, cache_creation_usd_per_million: 1 },
  ] } }))
  await page.route(ATTEMPTS_ENDPOINT, route => route.fulfill({ json: { attempts: [], invocations: [
    { ...call, invocation_id: 'i1', reported_model: 'sample-1', requested_model: 'alias', requested_reasoning_effort: 'high', reasoning_tokens: 80 },
    { ...call, invocation_id: 'i2', model_config_snapshot: { model_id: 'sample-2', is_alias: false, reasoning_effort: 'medium' } },
    { ...call, invocation_id: 'i3', token_usage: null },
  ] } }))
  await page.goto('/app/dashboard/?view=split')
  const timeline = page.getByTestId('execution-timeline')
  await expect(page.getByText(/已计价 1.3 次/)).toBeVisible()
  await expect(page.getByText('调用耗时').locator('..')).toContainText('2m 00s')
  const firstRow = timeline.getByRole('button').first()
  const bar = firstRow.getByTestId('invocation-bar')
  const tip = page.getByRole('tooltip')
  await firstRow.hover()
  await page.waitForTimeout(300) // 超过速览延迟，空白网格不应弹出。
  await expect(tip).toBeHidden()
  await bar.hover()
  await expect(tip).toContainText('high')
  await expect(tip).toContainText('$0.002050')
  await firstRow.hover({ position: { x: 8, y: 12 } })
  await expect(tip).toBeHidden()
  await bar.hover({ position: { x: 2, y: -2 } })
  await expect(tip).toBeVisible()
  await firstRow.click()
  const detail = page.getByTestId('call-detail')
  await expect(detail).toContainText('执行器报告：sample-1')
  await expect(detail).toContainText('1,700')
  await expect(detail.getByText('80')).toBeVisible()
  await page.getByRole('button', { name: '调用明细', exact: true }).click()
  const table = page.getByRole('table').filter({ hasText: 'sample-2' })
  await expect(table).toContainText('无用量记录')
  await table.getByRole('button').nth(1).click()
  await expect(detail).toContainText('仅配置快照')
  await expect(detail).toContainText('未计价')
})

test('从节点运行记录进入任务时间线后定位指定调用', async ({page})=>{
  await mockBoardApi(page)
  await page.goto('/app/dashboard/?task=keda-main%2321&panel=timeline&invocation=inv-1')
  await expect(page.getByTestId('call-detail')).toBeVisible()
})

test('没有 AI 调用时直接绘制节点时间线，待核对只标时刻', async ({ page }) => {
  const task = { ...RUNNING_TASK, status: 'blocked', waiting_reason: 'needs_reconciliation',
    invocation_run_id: 'workflow:root', duration_seconds: null }
  await mockBoardApi(page, { tasks: { tasks: [task] } })
  const step = { run_id: 'root', workflow_id: 'delivery', run_started_at: task.started_at,
    activation_index: 1, attempt_index: 1, started_at: task.started_at, result: null,
    updated_at: '2026-06-11T09:40:00Z', reason: null }
  await page.route(ATTEMPTS_ENDPOINT, route => route.fulfill({ json: {
    attempts: [], invocations: [], workflow_steps: [
      { ...step, execution_id: 'a', node_id: 'claim', name: '认领工单', state: 'succeeded',
        finished_at: '2026-06-11T09:36:00Z' },
      { ...step, execution_id: 'b', node_id: 'prepare', name: '准备工作树', state: 'needs_reconciliation',
        started_at: '2026-06-11T09:36:00Z', finished_at: null, reason: '原执行进程已退出' },
    ],
  } }))
  await page.goto('/app/dashboard/?view=table')
  await page.getByTestId('runtime-task-row-metadata').first().click()
  const chart = page.getByTestId('execution-timeline')
  await expect(chart).toContainText('原执行进程已退出')
  await expect(chart.getByTestId('workflow-marker')).toHaveCount(3)
  await expect(chart.getByTestId('workflow-bar')).toHaveAttribute('style', /width: 20%/)
  await expect(chart).toContainText('5m 00s')
  await chart.getByRole('button', { name: /结果待核对/ }).click()
  const detail = page.getByTestId('workflow-detail')
  await expect(detail).toContainText('准备工作树')
  await expect(detail).toContainText('标记待核对')
  await expect(detail).not.toContainText('结束')
})

test('时间线只为同一运行节点的未闭合调用实时计时', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-06-11T10:05:00Z'))
  const task = { ...RUNNING_TASK, invocation_run_id: 'workflow:root' }
  await mockBoardApi(page, { tasks: { tasks: [task] } })
  const call = {
    invocation_id: 'current', phase: 'fix', role: 'fixer', executor: 'codex', outcome: 'unclosed',
    started_at: '2026-06-11T10:04:30Z', finished_at: null, duration_seconds: null,
    node_identity: { source: 'workflow', workflow_run_id: 'root', execution_id: 'live', node_id: 'fix' },
  }
  await page.route(ATTEMPTS_ENDPOINT, route => route.fulfill({ json: {
    attempts: [], workflow_steps: [{
      run_id: 'root', workflow_id: 'delivery', run_started_at: task.started_at, name: '修复节点',
      node_id: 'fix', execution_id: 'live', activation_index: 1, attempt_index: 1, result: null,
      started_at: '2026-06-11T10:04:00Z', finished_at: null, state: 'running',
    }],
    invocations: [call, { ...call, invocation_id: 'unmatched', phase: 'review', node_identity: null }],
  } }))
  await page.goto('/app/dashboard/?view=table')
  await page.getByTestId('runtime-task-row-metadata').first().click()
  const chart = page.getByTestId('execution-timeline')
  const live = chart.getByRole('button', { name: /运行中/ })
  await expect(live.getByTestId('invocation-bar')).toBeVisible()
  await expect(live).toContainText('30s')
  await expect(chart.getByTestId('invocation-bar')).toHaveCount(1)
  await live.click()
  const detail = page.getByTestId('call-detail')
  await expect(detail).toContainText('结束运行中')
  await page.clock.setFixedTime(new Date('2026-06-11T10:05:03Z'))
  await expect(live).toContainText('33s')
  await expect(detail).toContainText('33s')
})

test('节点与 AI 调用共用时间线，按运行和执行标识合并且保留调用详情', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-06-11T10:05:00Z'))
  const task = { ...RUNNING_TASK, invocation_run_id: 'workflow:root' }
  await mockBoardApi(page, { tasks: { tasks: [task] } })
  const step = { run_id: 'root', workflow_id: 'delivery', run_started_at: task.started_at,
    activation_index: 1, attempt_index: 1, started_at: task.started_at, result: null,
    updated_at: '2026-06-11T09:55:00Z', reason: null, state: 'succeeded',
    node_id: 'implement', execution_id: 'a', finished_at: '2026-06-11T09:55:00Z' }
  await page.route(ATTEMPTS_ENDPOINT, route => route.fulfill({ json: {
    attempts: [], workflow_steps: [
      { ...step, name: '开发子流程' },
      { ...step, run_id: 'child', name: '开发节点', started_at: '2026-06-11T09:49:00Z' },
      { ...step, execution_id: 'b', name: '提交检查', started_at: '2026-06-11T09:56:00Z', finished_at: null, state: 'running' },
    ], invocations: [{
      invocation_id: 'call', phase: 'implement', role: 'executor', executor: 'codex', outcome: 'completed',
      started_at: '2026-06-11T09:50:00Z', duration_seconds: 120,
      node_identity: { source: 'workflow', workflow_run_id: 'child', execution_id: 'a', node_id: 'implement' },
    }],
  } }))
  await page.goto('/app/dashboard/?view=table')
  await page.getByTestId('runtime-task-row-metadata').first().click()
  const chart = page.getByTestId('execution-timeline')
  await expect(chart).toHaveText(/工作流启动.*开发子流程.*编写代码.*提交检查/s)
  await expect(chart.getByTestId('workflow-event')).toHaveCount(3)
  await expect(chart.getByTestId('invocation-bar')).toHaveAttribute('style', /left: 50%/)
  const call = chart.getByRole('button', { name: /编写代码/ })
  await expect(call.locator('time')).toHaveAttribute('datetime', '2026-06-11T09:50:00Z')
  const running = chart.getByRole('button', { name: /提交检查/ })
  await expect(running).toContainText('9m 00s')
  await expect(running.getByTestId('workflow-bar')).toBeVisible()
  await page.clock.setFixedTime(new Date('2026-06-11T10:05:02Z'))
  await expect(running).toContainText('9m 02s')
  const originalUrl = page.url()
  const node = chart.getByRole('button', { name: /开发子流程/ })
  const detail = page.getByTestId('workflow-detail')
  await node.click()
  await expect(page).toHaveURL(originalUrl)
  await expect(node).toHaveAttribute('aria-expanded', 'true')
  await expect(detail).toContainText('20m 00s')
  const nodeLink = detail.getByRole('link', { name: '查看节点', exact: true })
  await expect(nodeLink).toHaveAttribute('href', /run=root&node=implement&execution=a&returnEvent=/)
  await expect(detail.getByRole('link', { name: /查看本次工作流/ })).toHaveAttribute('href', /run=root/)
  await node.click()
  await expect(detail).toBeHidden()
  await chart.getByRole('button', { name: /提交检查/ }).click()
  await expect(detail).toContainText('提交检查')
  await chart.getByRole('button', { name: /编写代码/ }).click()
  await expect(detail).toBeHidden()
  await expect(page.getByTestId('call-detail')).toContainText('开发节点')
  await expect(page.getByTestId('call-detail').getByText('开始', { exact: true })).toBeVisible()
  await expect(page.getByTestId('call-detail').getByText('结束', { exact: true })).toBeVisible()
  const callNode = page.getByTestId('call-detail').getByRole('link', { name: '查看节点', exact: true })
  await expect(callNode).toHaveAttribute('href', /run=child&node=implement&execution=a&returnCall=call/)
  await callNode.click()
  await expect(page).toHaveURL(/execution=a&returnCall=call/)
  await page.goBack()
  await expect(page.getByTestId('call-detail')).toContainText('开发节点')
  await expect(page.getByTestId('call-detail')).toContainText('6m 00s')
  await node.click()
  await detail.getByRole('link', { name: /查看本次工作流/ }).click()
  await page.getByRole('link', { name: /返回任务时间线/ }).click()
  await expect(chart).toContainText('开发子流程')
  await expect(node).toHaveAttribute('aria-expanded', 'true')
  await expect(detail).toContainText('20m 00s')
  await page.getByRole('link', { name: /查看工作流/ }).click()
  await expect(page.getByRole('link', { name: /返回任务时间线/ })).toBeVisible()
  await page.goBack()
  await expect(chart).toContainText('开发子流程')
})

test('时间线按需读取调用原文，切换后不复用前一次内容', async ({ page }) => {
  await mockBoardApi(page)
  const requests: string[] = []
  await page.route(ATTEMPTS_ENDPOINT, route => route.fulfill({ json: { attempts: [], invocations:
    ['first','second'].map((id,index) => ({
      invocation_id: id, phase: index ? 'fix' : 'implement', role: 'executor', executor: 'kimi',
      started_at: RUNNING_TASK.started_at, outcome: 'completed', duration_seconds: 30,
      node_identity: { source: 'workflow', workflow_run_id: 'child', execution_id: id, node_id: 'implement' },
    })) } }))
  await page.route('**/console/runs/invocation-content?*', route => {
    const id = new URL(route.request().url()).searchParams.get('invocation_id')!
    requests.push(id)
    return route.fulfill({ json: id === 'first' ? { prompt: '输入甲', reply: '回复甲',
      tools: [{ name: 'Read', arguments: 'example.md' }], tool_count: 1 } : { notice: '没有对应会话' } })
  })
  await page.route('**/agent-runner/workflow-runs/child', route => route.fulfill({ json: { executions: [
    { execution_id: 'second', inputs: { name: '不应展示' }, outputs: {} },
    { execution_id: 'first', inputs: { name: '节点参数甲' }, outputs: { result: '产物甲' } },
  ] } }))
  await page.goto('/app/dashboard/?view=table')
  await page.getByTestId('runtime-task-row-metadata').first().click()
  const rows = page.getByTestId('execution-timeline').getByRole('button')
  const detail = page.getByTestId('call-detail')
  await rows.first().click()
  await expect(detail).toBeVisible()
  expect(requests).toHaveLength(0)
  const expand = (text: string) => detail.locator('summary').filter({ hasText: text }).click()
  await expand('实际输入')
  await expect(detail.getByText('输入甲')).toBeVisible()
  await expand('Agent 最终回复')
  await expect(detail.getByText('回复甲')).toBeVisible()
  await expand('工具调用记录')
  await expand('Read')
  await expect(detail.getByText('example.md')).toBeVisible()
  await expand('工作流节点输入输出')
  await expect(detail).toContainText('节点参数甲')
  await expect(detail).toContainText('产物甲')
  await expect(detail).not.toContainText('不应展示')
  await rows.nth(1).click()
  await expand('实际输入')
  await expect(detail).toContainText('没有对应会话')
  await expect(detail).not.toContainText('输入甲')
  expect(requests).toEqual(['first','second'])
})

test('时间线展示 Kimi 会话来源，型号精确报价优先于兼容单价', async ({ page }) => {
  await mockBoardApi(page)
  const basePrice = { model_id: 'kimi-k3.1-pro', input_usd_per_million: 2, output_usd_per_million: 10,
    cache_read_usd_per_million: 0.2, cache_creation_usd_per_million: 2 }
  const call = { phase: 'verification', executor: 'kimi', role: 'executor', outcome: 'ok',
    started_at: '2026-06-11T09:35:00+00:00', duration_seconds: 120, invocation_id: 'kimi-call',
    reported_model: 'kimi-code/k3.1-pro', session_usage_count: 19,
    token_usage: { input_tokens: 131962, output_tokens: 13297, cache_read_input_tokens: 1637275,
      cache_creation_input_tokens: 0, total_tokens: 1782534, usage_count: 1 } }
  const models = [basePrice]
  await page.route('**/model-pricing', route => route.fulfill({ json: { models } }))
  await page.route(ATTEMPTS_ENDPOINT, route => route.fulfill({ json: { attempts: [], invocations: [call] } }))
  for (const fee of ['$0.724349', '$0.856311']) {
    await page.goto('/app/dashboard/?view=split')
    await page.getByTestId('execution-timeline').getByRole('button').first().click()
    const detail = page.getByTestId('call-detail')
    await expect(detail).toContainText('19 条用量记录')
    await expect(detail).toContainText('未单独上报')
    await expect(detail).toContainText(fee)
    models.push({ ...basePrice, model_id: call.reported_model, input_usd_per_million: 3 })
  }
})

test('长时间线切换和收起节点与调用详情时保留当前阅读位置', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  const task = { ...RUNNING_TASK, invocation_run_id: 'workflow:root' }
  await mockBoardApi(page, { tasks: { tasks: [task] } })
  await page.route(ATTEMPTS_ENDPOINT, route => route.fulfill({ json: {
    attempts: [],
    invocations: [{
      invocation_id: 'call', phase: 'implement', role: 'executor', executor: 'codex', outcome: 'completed',
      started_at: '2026-06-11T09:38:00Z', duration_seconds: 120,
    }],
    workflow_steps: Array.from({ length: 18 }, (_, index) => ({
      run_id: 'root', workflow_id: 'delivery', run_started_at: task.started_at,
      activation_index: 1, attempt_index: 1, started_at: new Date(Date.parse(task.started_at) + index * 60000).toISOString(),
      result: 'passed', updated_at: '2026-06-11T09:55:00Z', reason: null, state: 'succeeded',
      node_id: 'step' + index, execution_id: 'execution' + index, name: '任务阶段 ' + index,
      finished_at: '2026-06-11T09:55:00Z',
    })),
  } }))
  await page.goto('/app/dashboard/?view=table')
  await page.getByTestId('runtime-task-row-metadata').first().click()
  const pane = page.locator('[data-task-scroll="timeline"]')
  const chart = pane.getByTestId('execution-timeline')
  const call = chart.getByRole('button', { name: /编写代码/ })
  const node = chart.getByRole('button', { name: /任务阶段 4/ })
  // 等待右侧抽屉滑入动画结束，避免首次 click 的 scrollIntoViewIfNeeded 因横向仍未入屏而垂直重居中。
  await expect(pane).toBeInViewport({ ratio: 1 })
  await call.evaluate(el => el.scrollIntoView({ block: 'center' }))
  await expect(call).toBeInViewport({ ratio: 1 })
  await expect(node).toBeInViewport({ ratio: 1 })
  const top = await pane.evaluate(el => el.scrollTop)
  expect(top).toBeGreaterThan(0)
  const y = (await call.boundingBox())!.y
  for (const [row, expanded] of [[node, 'true'], [call, 'true'], [call, 'false']] as const) {
    await row.click()
    await expect(row).toHaveAttribute('aria-expanded', expanded)
    await expect(call).toBeInViewport()
    expect(await pane.evaluate(el => el.scrollTop)).toBe(top)
    expect((await call.boundingBox())!.y).toBe(y)
  }
  await expect(pane.getByTestId('call-detail')).toBeHidden()
})

test('单任务同步在抽屉和分栏顶部可用，保留页签、节点和滚动位置', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 640 })
  const task = { ...RUNNING_TASK, invocation_run_id: 'workflow:root' }
  await mockBoardApi(page, { tasks: { tasks: [task] } })
  const calls: string[] = []
  await page.route('**/api/v1/agent-runner/repositories/*/issues/*/refresh', async route => {
    calls.push(route.request().method() + ' ' + new URL(route.request().url()).pathname)
    if (calls.length > 1) return route.fulfill({ status: 502, json: { detail: '同步暂不可用' } })
    task.issue_title = 'Updated Issue'
    await route.fulfill({ json: { status: 'refreshed', repo_id: task.repo_id, issue_number: '21' } })
  })
  await page.route(TASKS_ENDPOINT + '?refresh_evidence=false', route =>
    route.fulfill({ json: tasksPayload({ tasks: [task] }) }))
  await page.route(ATTEMPTS_ENDPOINT, route => route.fulfill({ json: {
    attempts: [], invocations: [],
    workflow_steps: Array.from({ length: 15 }, (_, index) => ({
      run_id: 'root', workflow_id: 'delivery', run_started_at: task.started_at,
      activation_index: 1, attempt_index: 1, started_at: task.started_at, result: 'passed',
      updated_at: '2026-06-11T09:55:00Z', reason: null, state: 'succeeded',
      node_id: 'step' + index, execution_id: 'execution' + index, name: '任务阶段 ' + index,
      finished_at: '2026-06-11T09:55:00Z',
    })),
  } }))
  await page.goto('/app/dashboard/?view=table')
  await page.getByTestId('runtime-task-row-metadata').first().click()
  const sheet = page.getByTestId('runtime-task-detail-sheet')
  const node = sheet.getByRole('button', { name: /任务阶段 14/ })
  await node.click()
  await expect(sheet.getByTestId('workflow-detail')).toBeInViewport()
  const scroll = sheet.locator('[data-task-scroll]')
  const top = await scroll.evaluate(el => el.scrollTop)
  expect(top).toBeGreaterThan(0)
  const refresh = page.getByRole('button', { name: '同步此任务' })
  await expect(refresh).toBeInViewport()
  await refresh.click()
  await expect(sheet.getByRole('heading', { name: 'Updated Issue' })).toBeAttached()
  await expect(node).toHaveAttribute('aria-expanded', 'true')
  expect(await scroll.evaluate(el => el.scrollTop)).toBe(top)
  expect(calls).toEqual(['POST /api/v1/agent-runner/repositories/keda-main/issues/21/refresh'])
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: '分栏', exact: true }).click()
  const pane = page.getByRole('region', { name: '分栏任务详情' })
  await pane.getByRole('button', { name: '状态与操作', exact: true }).click()
  await refresh.click()
  await expect(pane.getByRole('alert').filter({ hasText: '同步失败，保留上次数据' })).toBeVisible()
  await expect(pane.getByRole('button', { name: '状态与操作', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(pane.getByRole('heading', { name: 'Updated Issue' }).first()).toBeVisible()
  await expect(refresh).toBeEnabled()
})

test('切换任务并发同步时，先发后到的摘要不能覆盖新状态', async ({ page }) => {
  await mockBoardApi(page)
  await page.route('**/api/v1/agent-runner/repositories/*/issues/*/refresh', route =>
    route.fulfill({ json: { status: 'refreshed' } }))
  const summary = TASKS_ENDPOINT + '?refresh_evidence=false'
  await page.route(summary, route => route.fulfill({ json: tasksPayload({
    tasks: [RUNNING_TASK, { ...FAILED_TASK, issue_title: '最新任务标题' }],
  }) }))
  let release!: () => void
  const suspended = new Promise<void>(resolve => { release = resolve })
  await page.route(summary, async route => {
    await suspended
    await route.fulfill({ json: tasksPayload() })
  }, { times: 1 })
  await page.goto('/app/dashboard/?view=table')
  await page.getByTestId('runtime-task-row-keda-main-21').click()
  const refresh = page.getByRole('button', { name: '同步此任务' })
  const first = page.waitForRequest(summary)
  await refresh.click()
  const request = await first
  await expect(refresh).toBeDisabled()
  await page.getByRole('button', { name: '下一项任务' }).click()
  await expect(refresh).toBeEnabled()
  await refresh.click()
  const title = page.getByRole('heading', { name: '最新任务标题' })
  await expect(title).toBeVisible()
  release()
  await (await request.response())!.finished()
  await page.getByRole('button', { name: '上一项任务' }).click()
  await expect(refresh).toBeEnabled()
  await page.getByRole('button', { name: '下一项任务' }).click()
  await expect(title).toBeVisible({ timeout: 2000 })
})

test('同步后摘要失败时显示部分成功并保留原有详情', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 })
  await mockBoardApi(page)
  await page.route('**/api/v1/agent-runner/repositories/keda-main/issues/21/refresh', route =>
    route.fulfill({ json: { status: 'refreshed' } }))
  await page.route(TASKS_ENDPOINT + '?refresh_evidence=false', route => route.fulfill({ status: 503 }))
  await page.goto('/app/dashboard/?task=keda-main%2321')
  const refresh = page.getByRole('button', { name: '同步此任务' })
  await expect(refresh).toBeInViewport()
  await refresh.click()
  await expect(page.getByTestId('runtime-task-detail-sheet')).toContainText('已同步，但任务摘要读取失败', { timeout: 3000 })
  await expect(page.getByRole('heading', { name: RUNNING_TASK.issue_title })).toBeVisible()
  await expect(refresh).toBeEnabled()
})

test('长期失联的认领显示执行中断并提供恢复执行入口', async ({ page }) => {
  const task = { ...RUNNING_TASK, status: 'waiting', waiting_reason: 'interrupted', duration_seconds: null }
  await mockBoardApi(page, { tasks: { tasks: [task] } })
  await page.goto('/app/dashboard/?view=table')
  const row = page.getByTestId('runtime-task-row-keda-main-21')
  await expect(row).toContainText('执行中断')
  await row.click()
  await openTaskActions(page)
  await expect(page.getByTestId('runtime-task-recover')).toHaveText('恢复执行')
})

test('恢复任务仅向当前抽屉的仓库和工单发送一次确认请求', async ({ page }) => {
  await mockBoardApi(page)
  const requests: string[] = []
  await page.route('**/api/v1/agent-runner/console/repositories/*/issues/*/actions', route => {
    requests.push(new URL(route.request().url()).pathname)
    expect(route.request().postDataJSON()).toEqual({ action: 'recover_failed_publish' })
    return route.fulfill({ json: { result: 'accepted', detail: '监督已接续' } })
  })
  await page.route(TASKS_ENDPOINT + '?refresh_evidence=false', route => route.fulfill({ json: tasksPayload() }))
  await page.goto('/app/dashboard/?view=table')
  await page.getByTestId('runtime-task-row-keda-main-21').click()
  await openTaskActions(page)
  const recover = page.getByTestId('runtime-task-recover')
  page.once('dialog', dialog => dialog.dismiss())
  await recover.click()
  expect(requests).toEqual([])
  page.once('dialog', async dialog => {
    expect(dialog.message()).toContain('keda-main#21')
    await dialog.accept()
  })
  await recover.click()
  await expect.poll(() => requests).toEqual(['/api/v1/agent-runner/console/repositories/keda-main/issues/21/actions'])
  await expect(recover).toBeEnabled()
})

test('同一节点中断接续时，每次调用只关联对应的尝试', async ({ page }) => {
  const task = { ...RUNNING_TASK, invocation_run_id: 'workflow:root' }
  await mockBoardApi(page, { tasks: { tasks: [task] } })
  const attempts = ['first', 'second'].map((attempt_id, index) => ({
    attempt_id, execution_id: 'same-node', attempt_index: index + 1,
    started_at: index ? '2026-06-11T09:50:00Z' : '2026-06-11T09:42:00Z',
    finished_at: index ? '2026-06-11T09:55:00Z' : '2026-06-11T09:46:00Z',
    state: index ? 'succeeded' : 'interrupted',
  }))
  await page.route(ATTEMPTS_ENDPOINT, route => route.fulfill({ json: {
    attempts: [],
    workflow_steps: attempts.map(attempt => ({
      ...attempt, run_id: 'root', workflow_id: 'delivery', run_started_at: task.started_at,
      node_id: 'implement', name: '实现节点', activation_index: 1, updated_at: attempt.finished_at,
    })),
    invocations: attempts.map(attempt => ({
      invocation_id: attempt.attempt_id, phase: 'implement', role: 'executor', executor: 'codex',
      outcome: attempt.state === 'interrupted' ? 'unclosed' : 'completed',
      started_at: attempt.started_at, finished_at: attempt.finished_at,
      node_identity: { source: 'workflow', workflow_run_id: 'root', execution_id: attempt.execution_id,
        node_id: 'implement', attempt_id: attempt.attempt_id },
    })),
  } }))
  await page.goto('/app/dashboard/?view=table')
  await page.getByTestId('runtime-task-row-metadata').first().click()
  const chart = page.getByTestId('execution-timeline')
  await expect(chart.getByTestId('workflow-event')).toHaveCount(1)
  const group = chart.getByTestId('attempt-group')
  const summary = group.getByRole('button', { name: /实现节点.*2 次尝试/ })
  await expect(summary).toHaveAttribute('aria-expanded', 'false')
  await expect(summary).toContainText('9m 00s')
  const segments = summary.getByTestId('attempt-segment')
  await expect(segments).toHaveCount(2)
  expect(await segments.evaluateAll(bars => bars[0].getBoundingClientRect().right < bars[1].getBoundingClientRect().left)).toBe(true)
  await summary.click()
  await expect(chart.getByRole('button', { name: /编写代码 · 已中断/ })).toHaveCount(1)
  await expect(chart.getByRole('button', { name: /编写代码 · 接续/ })).toHaveCount(1)
})

test('同一工单的历史工作流共用时间轴，节点和调用按时间排序', async ({ page }) => {
  const task = { ...RUNNING_TASK, invocation_run_id: 'workflow:last' }
  await mockBoardApi(page, { tasks: { tasks: [task] } })
  const runs = ['last', 'first'].map((id, index) => ({
    run_id: 'workflow:' + id, workflow_id: 'delivery', state: 'failed',
    started_at: index ? '2026-06-10T09:40:00Z' : '2026-06-11T09:40:00Z',
    updated_at: index ? '2026-06-10T09:45:00Z' : '2026-06-11T09:45:00Z',
    invocations: [{ invocation_id: id, phase: 'implement', role: 'executor', executor: 'codex',
      started_at: index ? '2026-06-10T09:41:00Z' : '2026-06-11T09:41:00Z',
      duration_seconds: 60, outcome: 'completed' }],
  }))
  await page.route('**/console/runs/issue-history**', route => route.fulfill({ json: { runs } }))
  await page.route(ATTEMPTS_ENDPOINT, route => {
    const key = new URL(route.request().url()).searchParams.get('invocation_run_id')
    const run = runs.find(entry => entry.run_id === key)!
    return route.fulfill({ json: { invocations: run.invocations, attempts: [], workflow_steps: [{
      run_id: run.run_id.slice(9), workflow_id: 'delivery', run_started_at: run.started_at,
      node_id: 'prepare', execution_id: 'shared', name: key === 'workflow:first' ? '早期准备' : '后续准备',
      activation_index: 1, attempt_index: 1, started_at: run.started_at, finished_at: run.updated_at,
      state: 'succeeded', result: 'passed', updated_at: run.updated_at,
    }] } })
  })
  await page.goto('/app/dashboard/?view=table')
  await page.getByTestId('runtime-task-row-metadata').first().click()
  const panel = page.getByTestId('runtime-task-detail-sheet')
  await expect(panel.getByTestId('execution-timeline')).toHaveText(/早期准备.*编写代码.*后续准备.*编写代码/s)
  await expect(panel).not.toContainText(/全部执行|本轮执行|第 \d+ 轮/)
  await expect(panel).toContainText('累计执行时长10m')
  await panel.getByRole('button', { name: '调用明细' }).click()
  await expect(panel.locator('tbody tr')).toHaveCount(2)
})

test('Issue 执行配置区分单次快照、回退调用和未执行的 PRD 预设', async ({ page }) => {
  await mockBoardApi(page, { tasks: { tasks: [{ ...RUNNING_TASK, invocation_run_id: 'workflow:run-21' }] } })
  const nodes = ['implementation', 'verifier', 'fix'].map(role => ({
    id: role, name: role, kind: 'agent', capability: 'agent.lifecycle', parameters: { role },
  }))
  await page.route('**/agent-runner/workflows?**', route => route.fulfill({ json: { workflows: [] } }))
  await page.route('**/agent-runner/lifecycle-settings?**', route => route.fulfill({ json: {
    lifecycles: nodes.map(({ id }) => ({ key: id, field_sources: {}, follows_implementation: id === 'fix' })),
    presets: [{ name: 'verify', agent: 'audit', model: 'audit-model' }],
  } }))
  await page.route('**/agent-runner/backlog/prds/*/agent-overrides?**', route => route.fulfill({
    json: { overrides: {}, preset_overrides: { verifier: 'verify' } },
  }))
  await page.route('**/agent-runner/workflow-runs/run-21', route => route.fulfill({ json: {
    run: { run_id: 'run-21', repository_id: 'keda-main', issue_number: 21, frozen_definition: { id: 'demo', nodes } },
    executions: [{ node_id: 'implementation', execution_id: 'e', state: 'running' }],
    attempts: [{ execution_id: 'e', effective_agent_config: {
      role: 'implementation', agent: 'builder', model: 'selected-model', preset_name: '__cli_preset__',
    } }],
    invocations: ['builder', 'backup'].map((executor, index) => ({
      invocation_id: String(index), executor, requested_model: index ? 'backup-model' : 'selected-model',
      reported_model: index ? 'served-model' : null, retry_of: index ? '0' : null,
      retry_reason: index ? 'executor_fallback' : null,
      node_identity: { node_id: 'implementation', workflow_run_id: 'run-21' },
    })),
  } }))
  await page.goto('/app/dashboard/?task=keda-main%2321&panel=config')
  const sheet = page.getByTestId('runtime-task-detail-sheet')
  for (const label of ['单次指定', '执行器回退', '上报 served-model', '下发 backup-model', 'PRD · verify', 'audit · audit-model', '继承本次实现配置']) {
    await expect(sheet.getByText(label, { exact: true })).toBeVisible()
  }
  await expect(sheet.getByText('builder · selected-model', { exact: true })).toHaveCount(2)
  await expect(sheet.getByText('执行器回退')).toHaveCount(1)
})
