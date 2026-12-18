/**
 * 管理终端四页 smoke（mock console API，不依赖真实 GitHub / runner）。
 *
 * 所有 /api 请求都被 page.route 拦截并返回固定 fixture，
 * 验证页面渲染、操作确认框与审计列表展示。
 *
 * Run with:
 *   playwright test --project=no-auth console-pages
 */
import { expect, test, type Page } from '@playwright/test'

const LOCAL_SESSION = {
  user_id: 'local-operator',
  display_name: 'tester',
  email: 'tester@localhost',
}

const MONITORING_OVERVIEW = {
  scanned_at: '2026-06-11T10:00:00+00:00',
  unreachable_repositories: [
    {
      repo_id: 'ghost',
      display_name: 'Ghost Repo',
      configured_path: '/missing/path',
      error: "Path '/missing/path' does not exist.",
    },
  ],
  repositories: [
    {
      repo_id: 'keda-main',
      display_name: 'Keda Main',
      enabled: true,
      base_branch: 'main',
      remote: 'zata',
      health: {
        gh_available: true,
        repo_path_exists: true,
        publish_remote_exists: true,
      },
      queue_counts: {
        ready: 0,
        running: 0,
        supervising: 0,
        review: 0,
        failed: 1,
        blocked: 0,
      },
      labels: {
        ready: 'agent/ready',
        running: 'agent/running',
        supervising: 'agent/supervising',
        review: 'agent/automated-review-passed',
        failed: 'agent/failed',
        blocked: 'agent/blocked',
      },
      issues: [
        {
          number: 19,
          title: 'Broken Issue',
          url: 'https://example.test/19',
          labels: ['agent/failed'],
          state: 'OPEN',
          primary_label: 'agent/failed',
          pr: null,
          worktree: {
            exists: false,
            path: '',
            branch: '',
            head_sha: '',
            is_clean: true,
            dirty_files: [],
          },
          timeline: [],
          latest_event: null,
          anomalies: [],
          suggested_cli_commands: [],
          has_anomaly: false,
          anomaly_types: [],
        },
      ],
      anomaly_count: 0,
      anomaly_summary: { warning: 0, error: 0 },
      scanned_at: '2026-06-11T10:00:00+00:00',
    },
  ],
}

/**
 * Dashboard 首屏现在读本地快照接口；这里把同一份 fixture 包装成快照响应，
 * 让"队列 + 完成度摘要 + 无法访问警示"三条断言仍走真实页面渲染路径。
 */
const MONITORING_SNAPSHOTS = {
  sync_status: 'ready',
  scanned_at: MONITORING_OVERVIEW.scanned_at,
  missing_repo_ids: [],
  unreachable_repositories: MONITORING_OVERVIEW.unreachable_repositories,
  repositories: MONITORING_OVERVIEW.repositories.map((repository) => ({
    repo_id: repository.repo_id,
    scanned_at: repository.scanned_at,
    overview: repository,
  })),
}

const COMPLETION_STATS = {  repositories: [
    {
      repo_id: 'keda-main',
      display_name: 'Keda Main',
      total_tracked: 10,
      completed: 7,
      failed: 2,
      blocked: 1,
      open_in_pipeline: 0,
      completion_rate: 0.7,
      truncated: false,
      error: null,
    },
  ],
}

/**
 * 值守看板任务摘要 fixture：与快照 fixture 同一份仓库/Issue 身份，
 * 覆盖「运行中」和「失败」两个分桶，用于断言默认视图渲染的是任务而不是仓库卡片。
 */
const RUNTIME_TASKS = {
  generated_at: '2026-06-11T10:05:00+00:00',
  tasks: [
    {
      repo_id: 'keda-main',
      issue_number: 21,
      task_key: 'keda-main#21',
      repo_display_name: 'Keda Main',
      issue_title: 'Running Issue',
      issue_url: 'https://example.test/21',
      status: 'running',
      status_reason: '当前监控标签：agent/running',
      anomaly_types: [],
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
      evidence_page_available: true,
      labels: ['agent/running'],
    },
    {
      repo_id: 'keda-main',
      issue_number: 19,
      task_key: 'keda-main#19',
      repo_display_name: 'Keda Main',
      issue_title: 'Broken Issue',
      issue_url: 'https://example.test/19',
      status: 'failed',
      status_reason: '当前监控标签：agent/failed',
      anomaly_types: [],
      phase: null,
      agent: null,
      preset: null,
      model: null,
      attempt_number: null,
      prd_path: null,
      started_at: '2026-06-11T08:00:00+00:00',
      finished_at: '2026-06-11T08:10:00+00:00',
      duration_seconds: 600,
      last_outcome: 'failed',
      labels: ['agent/failed'],
    },
  ],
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
  scanned_at: MONITORING_OVERVIEW.scanned_at,
  truncated: false,
}

/** 桌面小窗状态 fixture：未安装之外的常态（空闲、无窗口）。 */
const DESKTOP_COMPANION_STATUS = {
  status: 'idle',
  console_origin: 'http://127.0.0.1:8765',
  console_session: 'fixture-session',
  focus_ticket: 0,
  close_ticket: 0,
  detail: null,
  hint: '桌面小窗未开启。',
  window_exists: false,
  companion_url: null,
}

const PROCESSES = {
  processes: [
    {
      process_id: 'abc123',
      repo_id: 'keda-main',
      kind: 'daemon',
      pid: 4242,
      status: 'running',
      exit_code: null,
      log_path: '/tmp/log',
      command: ['uv', 'run', 'kc', 'daemon', '--repo-id', 'keda-main'],
      started_at: '2026-06-11T10:00:00+00:00',
      stopped_at: null,
    },
  ],
}

const REGISTRY = {
  repositories: [
    {
      repo_id: 'keda-main',
      path: '/Users/me/code/keda',
      enabled: true,
      display_name: 'Keda Main',
      path_exists: true,
    },
  ],
}

const AUDITS = {
  audits: [
    {
      occurred_at: '2026-06-11T10:30:00+00:00',
      actor: 'console',
      action: 'retry_failed',
      repo_id: 'keda-main',
      issue_number: 19,
      params_json: '{}',
      result: 'accepted',
      detail: "Issue #19: 'agent/failed' -> 'agent/ready'.",
    },
  ],
}

/** 带关联 Issue 的 Backlog PRD fixture（实时输出标签只对这类 PRD 出现）。 */
const BACKLOG_PRD = {
  prd_path: 'tasks/pending/demo-prd.md',
  title: 'Demo PRD',
  status: 'pending',
  priority: 'P1',
  issue_url: 'https://example.test/issues/42',
  issue_number: 42,
  state: 'ready',
  acceptance_total: 1,
  acceptance_checked: 0,
  delivery_dependencies: [],
  updated_at: '2026-09-29T10:00:00+00:00',
  block_reason: null,
  next_action: null,
}

const ISSUE_LOG_URL_PATTERN =
  '**/api/v1/agent-runner/console/repositories/keda-main/issues/42/logs**'

/** 目录选择器 mock 用的假目录树：根 → code → foo。 */
const BROWSE_TREES: Record<string, string[]> = {
  '/Users/me': ['code'],
  '/Users/me/code': ['foo'],
  '/Users/me/code/foo': [],
}

/** 按请求路径构造目录选择器的 mock 响应（不传 path 时从主目录开始）。 */
function browseTreeFor(requestedPath: string | null) {
  const resolvedPath = requestedPath ?? '/Users/me'
  const parentIndex = resolvedPath.lastIndexOf('/')
  const directoryName = resolvedPath.split('/').pop() ?? 'repository'
  return {
    path: resolvedPath,
    parent: parentIndex > 0 ? resolvedPath.slice(0, parentIndex) : null,
    home: '/Users/me',
    suggested_repo_id: directoryName,
    suggested_display_name: directoryName,
    directories: (BROWSE_TREES[resolvedPath] ?? []).map((name) => ({
      name,
      path: `${resolvedPath}/${name}`,
      is_git_repo: name === 'foo',
      has_iar_config: name === 'foo',
      already_registered: false,
      suggested_repo_id: name,
    })),
  }
}

async function mockConsoleApi(page: Page): Promise<void> {
  await page.route('**/api/auth/me', (route) =>
    route.fulfill({ json: LOCAL_SESSION }),
  )
  await page.route('**/api/v1/agent-runner/overview', (route) =>
    route.fulfill({ json: MONITORING_OVERVIEW }),
  )
  await page.route('**/api/v1/agent-runner/overview/snapshots', (route) =>
    route.fulfill({ json: MONITORING_SNAPSHOTS }),
  )
  await page.route('**/api/v1/agent-runner/console/stats/overview', (route) =>
    route.fulfill({ json: COMPLETION_STATS }),
  )
  await page.route('**/api/v1/agent-runner/console/stats/history**', (route) =>
    route.fulfill({
      json: { repo_id: null, days: 30, trend: [] },
    }),
  )
  await page.route('**/api/v1/agent-runner/console/runs**', (route) =>
    route.fulfill({ json: { runs: [] } }),
  )
  await page.route('**/api/v1/agent-runner/console/processes', (route) =>
    route.fulfill({ json: PROCESSES }),
  )
  await page.route('**/api/v1/agent-runner/repositories', (route) =>
    route.fulfill({ json: REGISTRY }),
  )
  await page.route('**/api/v1/agent-runner/repositories/browse**', (route) => {
    const requestedPath = new URL(route.request().url()).searchParams.get('path')
    return route.fulfill({ json: browseTreeFor(requestedPath) })
  })
  await page.route('**/api/v1/agent-runner/console/audit**', (route) =>
    route.fulfill({ json: AUDITS }),
  )
  await page.route('**/api/v1/agent-runner/console/runtime/tasks*', (route) =>
    route.fulfill({ json: RUNTIME_TASKS }),
  )
  await page.route(
    '**/api/v1/agent-runner/console/desktop-companion/status',
    (route) => route.fulfill({ json: DESKTOP_COMPANION_STATUS }),
  )
}

test.describe('console pages smoke (mocked API)', () => {
  test('evidence files open without replacing the dashboard', async ({ page }) => {
    await mockConsoleApi(page)
    const filePrefix = '/api/v1/agent-runner/console/runtime/evidence/file?repo_id=keda-main&issue=21&name='
    await page.route('**/runtime/evidence/page?**', (route) => route.fulfill({
      json: {
        path: 'human-review.md',
        markdown: '[报告](./report.md#result) · [仓库相对路径](../../archive/example.md)',
        image_base: filePrefix,
      },
    }))
    await page.context().route('**/runtime/evidence/file?**', (route) =>
      route.fulfill({ body: '# 报告', contentType: 'text/plain' }),
    )
    await page.goto('/app/dashboard/')
    await page.getByTestId('runtime-task-evidence-page').click()
    const dialog = page.getByTestId('runtime-task-evidence-page-dialog')
    await expect(dialog.getByText('仓库相对路径')).toBeVisible()
    await expect(dialog.getByRole('link', { name: '仓库相对路径' })).toHaveCount(0)
    const [attachment] = await Promise.all([
      page.context().waitForEvent('page'),
      dialog.getByRole('link', { name: '报告' }).click(),
    ])
    await expect(attachment).toHaveURL(/\/runtime\/evidence\/file\?.*&name=report\.md$/)
    await expect(page).toHaveURL(/\/app\/dashboard\/$/)
    await dialog.getByRole('button', { name: '关闭' }).click()
    await expect(dialog).toHaveCount(0)
    await page.goto('/app/missing-evidence-route/')
    await page.getByRole('link', { name: '返回控制台看板' }).click()
    await expect(page).toHaveURL(/\/app\/dashboard\/$/)
  })

  test('review distinguishes missing pages and retries remote read failures', async ({ page }) => {
    await mockConsoleApi(page)
    const filePrefix = '/api/v1/agent-runner/console/runtime/evidence/file?repo_id=keda-main&issue=21&name='
    const pageRequests: URL[] = []
    await page.route('**/runtime/evidence/page?**', async (route) => {
      const requestUrl = new URL(route.request().url())
      pageRequests.push(requestUrl)
      if (requestUrl.searchParams.get('retry') !== 'true') {
        return route.fulfill({
          status: 503,
          json: {
            detail: {
              code: 'evidence_branch_timeout',
              message: '读取证据分支超时，请重试。',
            },
          },
        })
      }
      return route.fulfill({
        json: {
          status: 'missing',
          message: '该任务尚未发布人审页。以下列出证据分支中已有的附件。',
          path: '证据文件',
          markdown: '- [报告](report.md)',
          image_base: filePrefix,
          source: 'iar-evidence/issue-21',
          evidence_branch_url: 'https://github.com/example/repo/tree/iar-evidence/issue-21',
        },
      })
    })

    await page.goto('/app/dashboard/')
    await page.getByTestId('runtime-task-evidence-page').click()
    const dialog = page.getByTestId('runtime-task-evidence-page-dialog')
    await expect(dialog.getByTestId('runtime-task-evidence-error')).toContainText(
      '读取证据分支超时，请重试。',
    )
    await dialog.getByTestId('runtime-task-evidence-retry').click()
    await expect(dialog.getByTestId('runtime-task-evidence-missing')).toContainText('缺少人审页')
    await expect(dialog.getByRole('link', { name: '打开证据分支' })).toHaveAttribute(
      'href',
      'https://github.com/example/repo/tree/iar-evidence/issue-21',
    )
    await expect(dialog.getByRole('link', { name: '报告' })).toBeVisible()
    expect(pageRequests).toHaveLength(2)
    expect(pageRequests[1].searchParams.get('retry')).toBe('true')
    await expect(page).toHaveURL(/\/app\/dashboard\/$/)
  })

  test('review retries when a remote evidence image fails to load', async ({ page }) => {
    await mockConsoleApi(page)
    const filePrefix = '/api/v1/agent-runner/console/runtime/evidence/file?repo_id=keda-main&issue=21&name='
    const pageRequests: URL[] = []
    let imageRequests = 0
    await page.route('**/runtime/evidence/page?**', async (route) => {
      const requestUrl = new URL(route.request().url())
      pageRequests.push(requestUrl)
      return route.fulfill({
        json: {
          status: 'page',
          path: 'human-review.md',
          markdown: '# Review\n\n![Screenshot](review.png)',
          image_base: filePrefix,
          source: 'iar-evidence/issue-21',
        },
      })
    })
    await page.route('**/runtime/evidence/file?**', async (route) => {
      imageRequests += 1
      if (imageRequests === 1) {
        return route.fulfill({ status: 503, body: 'temporarily unavailable' })
      }
      return route.fulfill({
        body: Buffer.from(
          'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jvWQAAAAASUVORK5CYII=',
          'base64',
        ),
        contentType: 'image/png',
      })
    })

    await page.goto('/app/dashboard/')
    await page.getByTestId('runtime-task-evidence-page').click()
    const dialog = page.getByTestId('runtime-task-evidence-page-dialog')
    await expect(dialog.getByTestId('runtime-task-evidence-error')).toContainText(
      '读取证据图片失败，请重试。',
    )
    await dialog.getByTestId('runtime-task-evidence-retry').click()
    const image = dialog.getByTestId('runtime-task-evidence-page-image')
    await expect.poll(() => image.evaluate((element) => (element as HTMLImageElement).naturalWidth)).toBe(1)
    expect(imageRequests).toBe(2)
    expect(pageRequests).toHaveLength(2)
    expect(pageRequests[1].searchParams.get('retry')).toBe('true')
    await expect(page).toHaveURL(/\/app\/dashboard\/$/)
  })

  test('review images support relative absolute and URL sources', async ({ page }) => {
    await mockConsoleApi(page)
    const filePrefix = '/api/v1/agent-runner/console/runtime/evidence/file?repo_id=keda-main&issue=21&name='
    const paths = [
      '../../../.iar/evidence/截图 &+.png',
      '/repo/evidence/screen.png',
      'C:/repo/evidence/screen.png',
      'https://images.example.test/screen.png?token=a%2Bb&size=2',
    ]
    const expected = paths.map((path) => path.startsWith('https:') ? path : filePrefix + encodeURIComponent(path))
    await page.route('**/runtime/evidence/page?**', (route) => route.fulfill({
      json: {
        path: 'human-review.md',
        markdown: paths.map((path, index) => `![image-${index}](<${path}>)`).join('\n\n'),
        image_base: filePrefix,
      },
    }))
    const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=', 'base64')
    await page.route('**/runtime/evidence/file?**', (route) => route.fulfill({ body: png, contentType: 'image/png' }))
    await page.route('https://images.example.test/**', (route) => route.fulfill({ body: png, contentType: 'image/png' }))
    await page.goto('/app/dashboard/')
    await page.getByTestId('runtime-task-evidence-page').click()
    const images = page.getByTestId('runtime-task-evidence-page-image')
    await expect(images).toHaveCount(paths.length)
    for (let index = 0; index < paths.length; index++) {
      await expect(images.nth(index)).toHaveAttribute('src', expected[index])
      await expect.poll(() => images.nth(index).evaluate((element: HTMLImageElement) => element.naturalWidth)).toBe(1)
    }
    await images.nth(1).click()
    await expect(page.getByTestId('runtime-task-evidence-page-zoom').locator('img')).toHaveAttribute('src', expected[1])
  })

  test('review image failure preserves the page and retries the individual image', async ({ page }) => {
    await mockConsoleApi(page)
    const filePrefix = '/api/v1/agent-runner/console/runtime/evidence/file?repo_id=keda-main&issue=21&name='
    await page.route('**/runtime/evidence/page?**', (route) => route.fulfill({
      json: {
        path: 'human-review.md',
        markdown: 'Evidence body\n\n![Available](available.png)\n\n![Unavailable](unavailable.png)',
        image_base: filePrefix,
      },
    }))
    const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=', 'base64')
    let failed = false
    await page.route('**/runtime/evidence/file?**', (route) => {
      const name = new URL(route.request().url()).searchParams.get('name')
      if (name === 'unavailable.png' && !failed) {
        failed = true
        return route.fulfill({ status: 404 })
      }
      return route.fulfill({ body: png, contentType: 'image/png' })
    })
    await page.goto('/app/dashboard/')
    await page.getByTestId('runtime-task-evidence-page').click()
    const dialog = page.getByTestId('runtime-task-evidence-page-dialog')
    await expect(dialog.getByText('Unavailable：图片加载失败')).toBeVisible()
    await expect(dialog.getByText('Evidence body')).toBeVisible()
    await expect(dialog.getByRole('img', { name: 'Available', exact: true })).toBeVisible()
    await dialog.getByRole('button', { name: '重试' }).click()
    await expect.poll(() => dialog.getByRole('img', { name: 'Unavailable', exact: true })
      .evaluate((element: HTMLImageElement) => element.naturalWidth)).toBe(1)
  })

  test('dashboard shows queue, completion summary and unreachable warning', async ({
    page,
  }) => {
    await mockConsoleApi(page)
    await page.goto('/app/dashboard')
    // 默认视图是值守看板；本用例断言的是仓库卡片视图的队列与完成度，先切过去。
    await page.getByTestId('dashboard-view-monitor').click()
    await expect(
      page.getByRole('heading', { name: '任务中心' }),
    ).toBeVisible()
    await expect(page.getByText('完成率 70%')).toBeVisible()
    await expect(page.getByText('个已注册仓库无法访问')).toBeVisible()
    // failed Issue 选中后出现「重试」操作条（用 testid 精确锁定操作条本身：
    // 标签面板读取失败时也会渲染一个同名「重试」按钮）。
    await expect(page.getByTestId('issue-retry-failed')).toBeVisible()
  })

  test('仓库监控按异常排序，筛选隔离同号 Issue，窄屏可返回列表', async ({ page }) => {
    await page.setViewportSize({ width: 1072, height: 950 })
    await mockConsoleApi(page)
    const base = MONITORING_SNAPSHOTS.repositories[0]
    const empty = { ...base, repo_id: 'idle', overview: { ...base.overview, repo_id: 'idle', display_name: 'Idle', issues: [] } }
    const alert = { ...base, repo_id: 'alerts', overview: {
      ...base.overview, repo_id: 'alerts', display_name: 'Alerts', anomaly_count: 1,
      anomaly_summary: { warning: 1, error: 0 },
      queue_counts: { 'agent/failed': 1, 'agent/ready': 0 },
      issues: [{ ...base.overview.issues[0], title: 'Review this change' }],
    } }
    await page.route('**/api/v1/agent-runner/overview/snapshots', route => route.fulfill({
      json: { ...MONITORING_SNAPSHOTS, repositories: [empty, base, alert] },
    }))
    await page.goto('/app/dashboard/')
    await page.getByTestId('dashboard-view-monitor').click()
    const list = page.getByTestId('monitor-list')
    const headers = list.getByTestId('dashboard-repo-header')
    await expect(headers.first()).toContainText('Alerts')
    const alerts = list.getByTestId('monitor-repo-alerts')
    await alerts.getByText('环境与队列').click()
    await expect(alerts.getByText('failed 1', { exact: true })).toBeVisible()
    await expect(alerts.getByText('ready 0', { exact: true })).toBeVisible()
    await expect(headers.last()).toHaveAttribute('aria-expanded', 'false')
    await headers.last().click()
    await expect(page.getByTestId('dashboard-issue-scope-idle')).toBeVisible()
    await expect(list.locator('button[aria-current=true]')).toHaveCount(1)
    await list.getByRole('button', { name: /需关注/ }).click()
    await expect(headers).toHaveCount(1)
    await expect(page.getByTestId('issue-retry-failed')).toHaveCount(0)
    await list.getByRole('button', { name: /Review this change/ }).click()
    const back = page.getByRole('button', { name: /返回仓库列表/ })
    await expect(back).toBeInViewport()
    await expect(page.getByText('alerts #19', { exact: true })).toBeVisible()
    await back.click()
    await list.getByRole('searchbox').fill('no-match')
    await list.getByRole('button', { name: '清空筛选' }).click()
    await expect(headers).toHaveCount(3)
  })

  test('监控详情区分检查失败和未知合并状态，标签仅展示一次', async ({ page }) => {
    await mockConsoleApi(page)
    const base = MONITORING_SNAPSHOTS.repositories[0]
    const issue = {
      ...base.overview.issues[0],
      pr: { number: 20, url: '', checks_state: 'FAILURE', mergeable: null, checks_summary: ['Build failed'] },
      anomalies: [{ type: 'event_label_mismatch', severity: 'warning', message: 'Event mismatch' }],
      timeline: [{ phase: 'implementation_complete', cycle: 1, comment_index: 0 }],
    }
    await page.route('**/api/v1/agent-runner/overview/snapshots', route => route.fulfill({
      json: { ...MONITORING_SNAPSHOTS, repositories: [{ ...base, overview: { ...base.overview, issues: [issue] } }] },
    }))
    await page.route('**/console/repositories/keda-main/issues/19/labels', route => route.fulfill({
      json: { issue_number: 19, labels: issue.labels, allowed_labels: issue.labels },
    }))
    await page.goto('/app/dashboard/')
    await page.getByTestId('dashboard-view-monitor').click()
    const detail = page.getByTestId('monitor-issue-detail')
    await expect(detail.getByTestId('issue-label-editor')).toBeVisible()
    await expect(detail.getByText('failed', { exact: true })).toHaveCount(1)
    await expect(detail.getByText('检查失败')).toBeVisible()
    await expect(detail.getByText('合并状态未知')).toBeVisible()
    await detail.getByText(/检查明细/).click()
    await expect(detail.getByText('Build failed')).toBeVisible()
    await detail.getByText(/最近一次流程记录/).click()
    await expect(detail.getByText(/Event mismatch/)).toBeVisible()
    await expect(detail.getByText('实现完成')).toBeVisible()
  })

  test('定时任务展开可核对计划与跳过原文，筛选搜索不触发运行', async ({ page }) => {
    await mockConsoleApi(page)
    const reason = 'previous Issue #19 is still open'
    const loop = { id: 'weekly', repo_id: 'demo', agent: 'codex', enabled: true, labels: ['auto-merge'],
      schedule_kind: 'cron', schedule_expression: '30 9 * * 1', timezone_name: 'Asia/Shanghai',
      output: 'issue', managed_by: 'agent-daemon', fire_count: 3, last_skip_reason: reason }
    const writes: string[] = []
    let reads = 0
    await page.route('**/console/loops**', route => {
      if (route.request().method() !== 'GET') writes.push(route.request().method())
      if (route.request().url().endsWith('/weekly/detail')) {
        reads++
        return route.fulfill({ json: { loop, body: '检查 {{repo}}', recipe_labels: [],
          auto_merge: false, autopilot: true, auto_merge_label: 'auto-merge', prd_auto_merge_label: 'prd-auto-merge' } })
      }
      if (route.request().url().endsWith('/watch/detail')) return route.fulfill({ status: 404 })
      return route.fulfill({ json: { loops: [loop, { ...loop, id: 'watch', enabled: false,
        schedule_kind: 'interval', schedule_expression: '30m', last_skip_reason: null }] } })
    })
    await page.goto('/app/dashboard/')
    await page.getByTestId('dashboard-view-loops').click()
    const weekly = page.getByTestId('loop-row-weekly')
    await expect(weekly.getByText('每周一 09:30')).toBeVisible()
    await expect(weekly.getByText('自动合并')).toBeVisible()
    expect(reads).toBe(0)
    await weekly.getByTestId('loop-detail-open-weekly').click()
    const drawer = page.getByRole('dialog')
    await expect(drawer.getByText('检查 {{repo}}')).toBeVisible()
    await expect(drawer.getByText(/全局自动合并 关/)).toBeVisible()
    await drawer.getByRole('tab', { name: '执行配置' }).click()
    await expect(drawer.getByText('auto-merge')).toBeVisible()
    await drawer.getByRole('tab', { name: '触发记录' }).click()
    await expect(drawer.getByText(reason)).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(drawer).toBeHidden()
    await weekly.getByRole('button', { name: '等待 Issue #19 关闭' }).click()
    await expect(weekly.getByText(/cron:30 9/)).toBeVisible()
    await expect(weekly.getByTestId('loop-skip-reason-weekly')).toContainText(reason)
    await page.getByTestId('loops-filter-paused').click()
    await expect(weekly).toHaveCount(0)
    await page.getByTestId('loop-detail-open-watch').click()
    await expect(drawer.getByText(/无法加载详情/)).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(drawer).toBeHidden()
    await expect(page.getByTestId('loop-row-watch').getByText('每 30 分钟', { exact: true })).toBeVisible()
    await page.getByTestId('loops-filter-all').click()
    await page.getByTestId('loops-search-input').fill('#19')
    await expect(page.getByTestId('loops-list').getByRole('listitem')).toHaveCount(1)
    await page.setViewportSize({ width: 390, height: 844 })
    await expect(weekly.getByTestId('loop-run-weekly')).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
    expect(writes).toEqual([])
  })

  test('retry action asks for confirmation and posts whitelisted action', async ({
    page,
  }) => {
    await mockConsoleApi(page)
    let actionRequestBody: unknown = null
    await page.route(
      '**/api/v1/agent-runner/console/repositories/keda-main/issues/19/actions',
      (route) => {
        actionRequestBody = route.request().postDataJSON()
        return route.fulfill({
          json: {
            action: 'retry_failed',
            result: 'accepted',
            detail: "Issue #19: 'agent/failed' -> 'agent/ready'.",
            process: null,
          },
        })
      },
    )

    // 第一次 dismiss 确认框 → 不应发请求。
    page.once('dialog', (dialog) => void dialog.dismiss())
    await page.goto('/app/dashboard')
    // 「重试」操作条属于仓库监控视图；默认视图已改成值守看板。
    await page.getByTestId('dashboard-view-monitor').click()
    await page.getByTestId('issue-retry-failed').click()
    expect(actionRequestBody).toBeNull()

    // 第二次 accept 确认框 → 发送白名单动作。
    page.once('dialog', (dialog) => void dialog.accept())
    await page.getByTestId('issue-retry-failed').click()
    await expect
      .poll(() => actionRequestBody, { timeout: 5_000 })
      .toEqual({ action: 'retry_failed' })
  })

  test('processes page lists managed processes', async ({ page }) => {
    await mockConsoleApi(page)
    await page.goto('/app/processes')
    await expect(page.getByRole('heading', { name: '托管进程' })).toBeVisible()
    await expect(page.getByText('4242')).toBeVisible()
    await page.getByRole('button', { name: '管理进程 4242' }).click()
    await expect(page.getByRole('menuitem', { name: '停止' })).toBeVisible()
    await expect(page.getByRole('menuitem', { name: '重启' })).toBeVisible()
  })

  test('processes separate live tasks, logs and paginated history', async ({ page }) => {
    await mockConsoleApi(page)
    const live = PROCESSES.processes[0]
    const past = Array.from({ length: 53 }, (_, index) => ({
      ...live, process_id: 'past-' + index, pid: 6000 + index, status: 'exited',
      stopped_at: '2026-06-11T11:00:00+00:00', exit_code: 1,
    }))
    await page.route('**/console/processes', route =>
      route.fulfill({ json: { processes: [live, ...past] } }))
    await page.route('**/console/processes/abc123/logs**', route =>
      route.fulfill({ json: { content: 'log-4242', next_offset: 8, eof: true } }))
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto('/app/processes')
    const rows = page.getByTestId('process-row')
    await expect(rows).toHaveCount(1)
    await rows.getByRole('button', { name: /PID 4242/ }).click()
    const detail = page.getByRole('dialog')
    await detail.getByText('仓库任务', { exact: true }).first().click()
    await expect(detail.getByRole('link', { name: /Running Issue/ })).toHaveAttribute('href', /panel=timeline/)
    await detail.getByText('日志', { exact: true }).first().click()
    await expect(detail.getByText('log-4242')).toBeVisible()
    await page.keyboard.press('Escape')
    await page.getByText('需关注', { exact: false }).first().click()
    await expect(rows).toHaveCount(0)
    await page.getByText('运行历史', { exact: false }).first().click()
    await expect(rows).toHaveCount(50)
    await page.getByLabel('下一页').click()
    await expect(rows).toHaveCount(3)
    await page.getByLabel('搜索进程').fill('6001')
    await expect(rows).toHaveCount(1)
    await expect(rows).toContainText('6001')
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  })

  for (const stopped of [true, false]) {
    test('process restart requires confirmed stop ' + stopped, async ({ page }) => {
      await mockConsoleApi(page)
      const calls: string[] = []
      let current = PROCESSES.processes[0]
      await page.route('**/console/processes/abc123/stop', route => {
        calls.push('stop')
        return route.fulfill({ json: { ...current, status: stopped ? 'stopped' : 'running' } })
      })
      await page.route('**/console/processes', route => {
        if (route.request().method() === 'GET')
          return route.fulfill({ json: { processes: [current] } })
        calls.push('start')
        expect(route.request().postDataJSON()).toEqual({ repo_id: 'keda-main', kind: 'daemon' })
        current = { ...current, process_id: 'replacement', pid: 5151 }
        return route.fulfill({ json: current })
      })
      await page.goto('/app/processes')
      page.once('dialog', dialog => void dialog.accept())
      if (stopped) {
        await page.getByRole('button', { name: '管理进程 4242' }).click()
        await page.getByRole('menuitem', { name: '重启' }).click()
        await expect(page.getByText('5151', { exact: true })).toBeVisible()
        expect(calls).toEqual(['stop', 'start'])
      } else {
        await expect(page.getByText('4242')).toBeVisible()
        await page.getByRole('button', { name: '批量管理' }).click()
        await page.getByText('全选筛选结果').click()
        await page.getByRole('button', { name: /重启守护进程/ }).click()
        await expect(page.getByRole('alert').filter({ hasText: '未确认原进程已停止' })).toBeVisible()
        expect(calls).toEqual(['stop'])
      }
    })
  }

  test('processes page starts daemons for every repo that lacks one', async ({
    page,
  }) => {
    await mockConsoleApi(page)
    const startedBodies: unknown[] = []
    // 在共用的 registry / processes mock 之上再注册一次：后注册的路由优先命中。
    await page.route('**/api/v1/agent-runner/repositories', (route) =>
      route.fulfill({
        json: {
          repositories: [
            ...REGISTRY.repositories,
            {
              repo_id: 'ai-assistant',
              path: '/Users/me/code/ai-assistant',
              enabled: true,
              display_name: 'ai-assistant',
              path_exists: true,
            },
            {
              repo_id: 'disabled-repo',
              path: '/Users/me/code/disabled-repo',
              enabled: false,
              display_name: 'disabled-repo',
              path_exists: true,
            },
          ],
        },
      }),
    )
    await page.route('**/api/v1/agent-runner/console/processes', (route) => {
      const request = route.request()
      if (request.method() !== 'POST') {
        return route.fulfill({ json: PROCESSES })
      }
      const body = request.postDataJSON() as { repo_id: string; kind: string }
      startedBodies.push(body)
      return route.fulfill({
        json: {
          ...PROCESSES.processes[0],
          process_id: 'new-process',
          repo_id: body.repo_id,
          pid: 5151,
        },
      })
    })

    page.once('dialog', (dialog) => void dialog.accept())
    await page.goto('/app/processes')
    await page.getByRole('button', { name: '启动进程' }).click()
    await page.getByRole('button', { name: '启动缺失的守护进程' }).click()

    // keda-main 已有在跑 daemon、disabled-repo 未启用，都该被跳过。
    await expect.poll(() => startedBodies, { timeout: 5_000 }).toEqual([
      { repo_id: 'ai-assistant', kind: 'daemon' },
    ])
  })

  test('stats page shows completion table', async ({ page }) => {
    await mockConsoleApi(page)
    await page.goto('/app/stats')
    await expect(page.getByRole('heading', { name: '统计与成本', level: 1 })).toBeVisible()
    await expect(page.getByText('70%')).toBeVisible()
  })

  test('stats page shows lifecycle details for successful and failed runs', async ({ page }) => {
    await mockConsoleApi(page)
    await page.route('**/api/v1/agent-runner/console/runs?**', (route) =>
      route.fulfill({
        json: {
          runs: [
            {
              repo_id: 'keda',
              repo_path: '/Users/me/code/keda',
              issue_number: 265,
              issue_title: 'kc hosted runner deployment',
              issue_url: 'https://github.com/ZataZhang/keda/issues/265',
              trigger: 'cli_run',
              agent: 'codex',
              outcome: 'failed',
              error_summary:
                "Command ['git', 'push', 'zata', 'issue-265'] returned non-zero exit status 1.\n\n" +
                'To ssh://ssh.github.com:443/ZataZhang/keda.git\n' +
                '! [rejected] issue-265 -> issue-265 (non-fast-forward)\n' +
                'error: failed to push some refs\n' +
                'hint: Updates were rejected because the tip of your current branch is behind its remote counterpart.',
              started_at: '2026-10-10T10:13:03+00:00',
              finished_at: '2026-10-10T10:55:41+00:00',
              duration_seconds: 2560,
            },
            {
              repo_id: 'keda',
              repo_path: '/Users/me/code/keda',
              issue_number: 263,
              issue_title: 'agent preset performance stats',
              issue_url: 'https://github.com/ZataZhang/keda/issues/263',
              trigger: 'cli_run',
              agent: 'qoder',
              outcome: 'failed',
              error_summary: 'Failed after 12 attempts.',
              started_at: '2026-10-10T04:51:24+00:00',
              finished_at: '2026-10-10T05:11:52+00:00',
              duration_seconds: 1228,
            },
            {
              repo_id: 'keda',
              repo_path: '/Users/me/code/keda',
              issue_number: 263,
              issue_title: 'agent preset performance stats',
              issue_url: 'https://github.com/ZataZhang/keda/issues/263',
              trigger: 'cli_run',
              agent: 'qoder',
              outcome: 'completed',
              error_summary: null,
              started_at: '2026-10-09T22:51:24+00:00',
              finished_at: '2026-10-09T23:11:52+00:00',
              duration_seconds: 1228,
            },
            {
              repo_id: 'keda',
              repo_path: '/Users/me/code/keda',
              issue_number: 264,
              issue_title: 'nightly batch aggregate PR',
              issue_url: 'https://github.com/ZataZhang/keda/issues/264',
              trigger: 'cli_run',
              agent: 'codex',
              outcome: 'completed',
              error_summary: null,
              started_at: '2026-10-10T05:21:01+00:00',
              finished_at: '2026-10-10T06:30:01+00:00',
              duration_seconds: 4140,
            },
          ],
        },
      }),
    )
    await page.route(
      '**/api/v1/agent-runner/console/runs/attempts**',
      async (route) => {
        const requestedIssueNumber = new URL(route.request().url()).searchParams.get(
          'issue_number',
        )
        const attempts =
          requestedIssueNumber === '265'
            ? []
            : requestedIssueNumber === '264'
            ? [
                {
                  attempt_number: 1,
                  failure_type: 'success',
                  recovered: false,
                  detail: 'Agent produced commits and passed verification.',
                  agent: 'codex',
                  started_at: '2026-10-10T05:21:59+00:00',
                  finished_at: '2026-10-10T06:29:59+00:00',
                  duration_seconds: 4140,
                  failure_phase: null,
                  preset: 'balanced',
                  model: 'gpt-6.1',
                  phase_durations: [
                    { name: 'agent', seconds: 3600 },
                    { name: 'verification', seconds: 300 },
                    { name: 'verifier', seconds: 240 },
                  ],
                },
              ]
            : [
                {
                  attempt_number: 1,
                  failure_type: 'agent_error',
                  recovered: false,
                  detail: 'BrokenPipeError: [Errno 32] Broken pipe',
                  agent: 'qoder',
                  started_at: '2026-10-10T04:51:59+00:00',
                  finished_at: '2026-10-10T04:52:09+00:00',
                  duration_seconds: 10,
                  failure_phase: 'agent',
                  preset: 'fast-qoder',
                  model: 'claude-sonnet-4-5',
                  phase_durations: [{ name: 'agent', seconds: 9.2 }],
                },
              ]
        const invocations =
          requestedIssueNumber === '265'
            ? [
                {
                  invocation_id: 'inv-push-failed-1',
                  phase: 'supervisor_repair',
                  role: 'implementer',
                  executor: 'codex',
                  retry_of: null,
                  started_at: '2026-10-10T10:13:06+00:00',
                  finished_at: '2026-10-10T10:26:15+00:00',
                  duration_seconds: 789,
                  outcome: 'ok',
                  requested_model: null,
                  reported_model: null,
                  model_source: 'unknown',
                },
                {
                  invocation_id: 'inv-push-failed-2',
                  phase: 'supervisor',
                  role: 'supervisor',
                  executor: 'codex',
                  retry_of: null,
                  started_at: '2026-10-10T10:38:39+00:00',
                  finished_at: '2026-10-10T10:40:49+00:00',
                  duration_seconds: 130,
                  outcome: 'ok',
                  requested_model: null,
                  reported_model: null,
                  model_source: 'unknown',
                },
                {
                  invocation_id: 'inv-push-failed-3',
                  phase: 'supervisor_repair',
                  role: 'implementer',
                  executor: 'codex',
                  retry_of: null,
                  started_at: '2026-10-10T10:40:58+00:00',
                  finished_at: '2026-10-10T10:49:44+00:00',
                  duration_seconds: 526,
                  outcome: 'ok',
                  requested_model: null,
                  reported_model: null,
                  model_source: 'unknown',
                },
              ]
            : requestedIssueNumber === '264'
            ? [
                {
                  invocation_id: 'inv-success-1',
                  phase: 'review',
                  role: 'reviewer',
                  executor: 'codex',
                  retry_of: null,
                  started_at: '2026-10-10T06:25:00+00:00',
                  finished_at: '2026-10-10T06:29:00+00:00',
                  duration_seconds: 240,
                  outcome: 'ok',
                  requested_model: 'gpt-6.1',
                  reported_model: 'gpt-6.1',
                  model_source: 'executor_report',
                },
              ]
            : [
                {
                  invocation_id: 'inv-failed-1',
                  phase: 'implementation',
                  role: 'implementer',
                  executor: 'qoder',
                  retry_of: null,
                  started_at: '2026-10-10T04:51:59+00:00',
                  finished_at: '2026-10-10T04:52:09+00:00',
                  duration_seconds: 10,
                  outcome: 'error',
                  requested_model: 'claude-sonnet-4-5',
                  reported_model: null,
                  model_source: 'unknown',
                },
              ]
        await route.fulfill({ json: { attempts, invocations } })
      },
    )

    await page.goto('/app/stats')
    await page.getByText('keda · Issue #263').click()
    await expect(page.getByRole('columnheader', { name: '运行时间', exact: true }).first()).toBeVisible()
    await expect(page.getByText('最近 2 次运行')).toBeVisible()
    await expect(
      page.getByRole('link', {
        name: '在 GitHub 打开 Issue #263：agent preset performance stats',
      }),
    ).toHaveAttribute('href', 'https://github.com/ZataZhang/keda/issues/263')
    await page.getByRole('row').filter({ hasText: 'failed' }).getByRole('button', { name: '查看 keda Issue #263 的运行详情' }).click()

    const detailsDialog = page.getByTestId('run-details-dialog')
    await expect(detailsDialog).toBeVisible()
    await expect(detailsDialog).toContainText('Failed after 12 attempts.')
    await expect(detailsDialog).toContainText('Agent 执行时间线')
    await detailsDialog.getByText('查看系统原始错误记录').click()
    await expect(detailsDialog).toContainText(
      'BrokenPipeError: [Errno 32] Broken pipe',
    )
    await expect(detailsDialog).toContainText(
      /结束时间：\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}/,
    )
    await expect(detailsDialog).toContainText('失败阶段：Agent 执行')
    await detailsDialog.getByText('重试与生命周期阶段明细（技术记录）').click()
    await expect(detailsDialog).toContainText('claude-sonnet-4-5')
    await expect(detailsDialog).toContainText('Agent 执行')

    await page.keyboard.press('Escape')
    await expect(detailsDialog).not.toBeVisible()
    await page.getByText('keda · Issue #264').click()
    await page.getByRole('button', { name: '查看 keda Issue #264 的运行详情' }).click()
    await expect(detailsDialog).toBeVisible()
    await expect(detailsDialog).toContainText('本次运行已完成。')
    await detailsDialog.getByText('重试与生命周期阶段明细（技术记录）').click()
    await expect(detailsDialog).toContainText('gpt-6.1')
    await expect(detailsDialog).toContainText('独立复核')

    await page.keyboard.press('Escape')
    await page.getByText('keda · Issue #265').click()
    await page.getByRole('button', { name: '查看 keda Issue #265 的运行详情' }).click()
    await expect(detailsDialog).toBeVisible()
    await expect(detailsDialog).toContainText('kc hosted runner deployment')
    await expect(
      detailsDialog.getByRole('link', { name: '在 GitHub 打开 Issue #265' }),
    ).toHaveAttribute('href', 'https://github.com/ZataZhang/keda/issues/265')
    await expect(detailsDialog).toContainText('失败阶段：推送到 GitHub')
    await expect(detailsDialog).toContainText(
      '远端分支比本地更新，GitHub 拒绝了推送',
    )
    await expect(detailsDialog).toContainText('Agent 调用累计耗时')
    await expect(detailsDialog).toContainText('Agent 进程正常退出')
    await expect(detailsDialog).toContainText(
      '本次没有保存完整的生命周期阶段统计',
    )
    await expect(detailsDialog).toContainText(
      '无法确认具体模型：执行器没有上报，KC 也没有单独指定。',
    )
  })

  test('repositories page shows registry and audit log', async ({ page }) => {
    await mockConsoleApi(page)
    await page.goto('/app/repositories')
    await expect(page.getByRole('heading', { name: '项目接入' })).toBeVisible()
    await expect(page.getByText('/Users/me/code/keda')).toBeVisible()
    await page.getByRole('button', { name: '审计日志' }).click()
    await expect(page.getByText('retry_failed')).toBeVisible()
    await page.keyboard.press('Escape')
    await page.getByRole('link', { name: /进程 · 1 运行中/ }).click()
    await expect(page.getByLabel('按仓库筛选进程')).toHaveValue('keda-main')
    await page.getByLabel('搜索进程').fill('4242')
    await expect(page.getByText('4242', { exact: true })).toBeVisible()
    await page.getByRole('button', { name: '显示全部仓库' }).click()
    await expect(page.getByLabel('按仓库筛选进程')).toHaveValue('')
  })

  test('仓库列表在窄屏保留筛选、工作流、更多操作和扫描选择', async ({page}) => {
    await mockConsoleApi(page)
    const repo = { ...REGISTRY.repositories[0], repo_id: 'zata-code-template-rust', path: '/repo/' + 'long'.repeat(30) }
    await page.route('**/agent-runner/repositories', route => route.fulfill({json:{repositories:[repo, ...REGISTRY.repositories]}}))
    await page.route('**/agent-runner/repositories/discover?*', route => route.fulfill({json:{repositories:[{...repo,already_registered:false}]}}))
    await page.goto('/app/repositories/')
    const table=page.getByTestId('registry-table')
    const more=table.getByRole('button',{name:'更多操作 zata-code-template-rust'})
    for (const width of [1440,1049,888,390]) {
      await page.setViewportSize({width,height:900})
      await expect(more).toBeInViewport()
      await expect.poll(()=>table.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1)
    }
    await expect(table.getByRole('link',{name:'工作流'}).first()).toHaveAttribute('href', /repo=zata-code-template-rust/)
    await more.click()
    await expect(page.getByRole('menuitem',{name:'停用'})).toBeVisible()
    let confirmed = false
    page.once('dialog',async dialog=>{confirmed=dialog.message().includes(repo.repo_id);await dialog.dismiss()})
    await page.getByRole('menuitem',{name:'移除'}).click()
    await expect.poll(()=>confirmed).toBe(true)
    await expect(more).toBeVisible()
    await page.getByLabel('搜索仓库',{exact:true}).fill('zata-code')
    await expect(table.locator('tbody tr')).toHaveCount(1)
    await page.getByRole('button',{name:'扫描本地'}).click()
    await page.getByLabel('扫描根目录').fill('/repo')
    await page.getByRole('button',{name:'扫描',exact:true}).click()
    await page.getByRole('button',{name:'全选未注册'}).click()
    await expect(page.getByRole('checkbox',{name:'选择 zata-code-template-rust'})).toBeChecked()
    await page.getByLabel('扫描根目录').fill('/other')
    await expect(page.getByRole('checkbox')).toHaveCount(0)
    await page.keyboard.press('Escape')
    await expect(page.getByLabel('搜索仓库',{exact:true})).toHaveValue('zata-code')
  })

  test('add repository picks a directory instead of typing a path', async ({
    page,
  }) => {
    await mockConsoleApi(page)
    await page.goto('/app/repositories')

    await page.getByRole('button', { name: '添加仓库' }).click()
    await page.getByTestId('repositories-add-path-picker').click()
    await expect(page.getByTestId('directory-picker-dialog')).toBeVisible()

    // 逐级下钻：主目录 → code → foo。
    await page.getByTestId('directory-picker-entry-code').click()
    await page.getByTestId('directory-picker-entry-foo').click()
    await expect(page.getByTestId('directory-picker-current-path')).toContainText(
      '/Users/me/code/foo',
    )

    await page.getByTestId('directory-picker-confirm').click()

    await expect(page.getByTestId('directory-picker-dialog')).toBeHidden()
    await expect(
      page.getByPlaceholder('本地路径，如 /Users/me/code/foo'),
    ).toHaveValue('/Users/me/code/foo')
    // repo_id 与显示名按目录名自动补全。
    await expect(page.getByPlaceholder('repo_id（小写-连字符）')).toHaveValue(
      'foo',
    )
    await expect(page.getByPlaceholder('显示名（可选）')).toHaveValue('foo')
  })
})

/**
 * Backlog PRD 详情「实时输出」标签（mock Issue 日志 API）。
 *
 * 经真实 Backlog 页 → 选中 PRD → 切到「实时输出」标签的路径验证：
 * 首次拉尾部窗口、按 offset 增量轮询、新尝试提示与切换、空态。
 */

/** 打开带 Issue 的 PRD 详情并切到「实时输出」标签。 */
async function openIssueOutputTab(page: Page): Promise<void> {
  await page.route('**/api/v1/agent-runner/backlog/prds?**', (route) =>
    route.fulfill({
      json: {
        prds: [BACKLOG_PRD],
        repo_id: 'keda-main',
        include_archived: false,
        scanned_at: '2026-09-29T10:00:00+00:00',
      },
    }),
  )
  // 其余标签的数据源给最小可用响应，避免加载错误干扰断言。
  await page.route('**/api/v1/agent-runner/backlog/prds/*/content**', (route) =>
    route.fulfill({ contentType: 'text/plain', body: '# Demo PRD' }),
  )
  await page.route('**/api/v1/agent-runner/backlog/settings**', (route) =>
    route.fulfill({
      json: {
        repo_id: 'keda-main',
        max_parallel: 2,
        default_view: 'list',
        updated_at: '2026-09-29T10:00:00+00:00',
      },
    }),
  )
  await page.route('**/api/v1/agent-runner/backlog/autopilot**', (route) =>
    route.fulfill({
      json: {
        repo_id: 'keda-main',
        enabled: false,
        auto_merge_enabled: false,
        daemon_running: false,
        max_parallel: 2,
        config_source: '.kedacode.toml',
        persisted_enabled: false,
      },
    }),
  )

  await page.goto('/app/backlog')
  await page.getByText('Demo PRD').first().click()
  await expect(page.getByTestId('prd-detail')).toBeVisible()
  await page.getByRole('tab', { name: '实时输出', exact: true }).click()
  await expect(page.getByTestId('prd-issue-output')).toBeVisible()
}

test.describe('backlog PRD issue live output (mocked API)', () => {
  test('loads tail window then polls by offset', async ({ page }) => {
    await mockConsoleApi(page)

    const seenRequests: string[] = []
    let incrementalPollCount = 0
    await page.route(ISSUE_LOG_URL_PATTERN, (route) => {
      const url = route.request().url()
      seenRequests.push(url)
      const isFirst = !url.includes('attempt_id=')
      if (!isFirst) {
        incrementalPollCount += 1
      }
      const payload = isFirst
        ? {
            repo_id: 'keda-main',
            issue_number: 42,
            status: 'ok',
            attempt_id: 'issue-42-20260929-100000.log',
            latest_attempt_id: 'issue-42-20260929-100000.log',
            content: '[10:00:00] agent started\n[10:00:01] [agent tool] command: echo hello\n',
            next_offset: 100,
            eof: true,
          }
        : {
            repo_id: 'keda-main',
            issue_number: 42,
            status: 'ok',
            attempt_id: 'issue-42-20260929-100000.log',
            latest_attempt_id: 'issue-42-20260929-100000.log',
            content: incrementalPollCount === 1 ? '[10:00:04] [agent tool] command execution: echo hello\n[10:00:05] agent finished\n' : '',
            next_offset: 200,
            eof: true,
          }
      return route.fulfill({ json: payload })
    })

    await openIssueOutputTab(page)

    // 首次请求：尾部窗口（tail=true，无 attempt_id）。
    await expect
      .poll(() => seenRequests.length, { timeout: 10_000 })
      .toBeGreaterThanOrEqual(1)
    expect(seenRequests[0]).toContain('tail=true')
    expect(seenRequests[0]).not.toContain('attempt_id=')

    // 增量轮询到达：内容拼接，attempt_id 与 offset 续传。
    await expect(
      page.getByTestId('prd-issue-output-content'),
    ).toContainText('agent started', { timeout: 10_000 })
    await expect(
      page.getByTestId('prd-issue-output-content'),
    ).toContainText('agent finished', { timeout: 15_000 })
    await expect(
      page.getByTestId('prd-issue-output-agent-tab'),
    ).toHaveAttribute('aria-pressed', 'true')
    const latestOutputText = await page
      .getByTestId('prd-issue-output-content')
      .innerText()
    expect(latestOutputText.indexOf('agent finished')).toBeGreaterThan(
      latestOutputText.indexOf('agent started'),
    )

    expect(latestOutputText).toContain('1 次工具调用')
    expect(latestOutputText).not.toContain('echo hello')
    await page.getByTestId('prd-issue-output-content').locator('summary').click()
    const output = page.getByTestId('prd-issue-output-content')
    await expect(output.locator('code')).toBeVisible()
    await page.getByTestId('prd-issue-output-tools-tab').click()
    await expect(output.locator('code')).toHaveText('echo hello')
    await expect(output).toContainText('已结束 · 3 秒')
    await expect(output).not.toContainText('agent started')
    await page.getByTestId('prd-issue-output-full-log-tab').click()
    await expect(output).toContainText('command execution: echo hello')
    const fullLogText = await page
      .getByTestId('prd-issue-output-content')
      .innerText()
    expect(fullLogText.indexOf('agent started')).toBeLessThan(
      fullLogText.indexOf('agent finished'),
    )

    const followUp = seenRequests.find((url) => url.includes('attempt_id='))
    expect(followUp).toBeTruthy()
    expect(followUp).toContain('attempt_id=issue-42-20260929-100000.log')
    expect(followUp).toContain('offset=100')

    // 暂停后继续：请求计数应停止增长再恢复。
    await page.getByTestId('prd-issue-output-toggle').click()
    const countAfterPause = seenRequests.length
    await page.waitForTimeout(3_000)
    expect(seenRequests.length).toBe(countAfterPause)
    await page.getByTestId('prd-issue-output-toggle').click()
    await expect
      .poll(() => seenRequests.length, { timeout: 10_000 })
      .toBeGreaterThan(countAfterPause)
  })

  test('shows attempt switch notice when a newer attempt appears', async ({
    page,
  }) => {
    await mockConsoleApi(page)

    let pollCount = 0
    await page.route(ISSUE_LOG_URL_PATTERN, (route) => {
      pollCount += 1
      const isFirst = !route.request().url().includes('attempt_id=')
      // 首轮：旧尝试；第二轮：同 attempt 但 latest 已指向新尝试。
      const payload = isFirst
        ? {
            repo_id: 'keda-main',
            issue_number: 42,
            status: 'ok',
            attempt_id: 'issue-42-20260929-100000.log',
            latest_attempt_id: 'issue-42-20260929-100000.log',
            content: 'first attempt\n',
            next_offset: 50,
            eof: true,
          }
        : {
            repo_id: 'keda-main',
            issue_number: 42,
            status: 'ok',
            attempt_id: 'issue-42-20260929-100000.log',
            latest_attempt_id: 'issue-42-20260929-100001.log',
            content: '',
            next_offset: 50,
            eof: true,
          }
      return route.fulfill({ json: payload })
    })

    await openIssueOutputTab(page)

    await expect(
      page.getByTestId('prd-issue-output-notice'),
    ).toContainText('检测到新尝试', { timeout: 15_000 })
    expect(pollCount).toBeGreaterThanOrEqual(2)
  })

  test('shows explicit empty state when the issue has no output yet', async ({
    page,
  }) => {
    await mockConsoleApi(page)
    await page.route(ISSUE_LOG_URL_PATTERN, (route) =>
      route.fulfill({
        json: {
          repo_id: 'keda-main',
          issue_number: 42,
          status: 'no_attempt',
          attempt_id: null,
          latest_attempt_id: null,
          content: '',
          next_offset: 0,
          eof: true,
        },
      }),
    )

    await openIssueOutputTab(page)

    await expect(
      page.getByTestId('prd-issue-output-notice'),
    ).toContainText('暂无可用输出', { timeout: 10_000 })
    await expect(
      page.getByTestId('prd-issue-output-content'),
    ).toContainText('暂无 Agent 动态')
  })
})
