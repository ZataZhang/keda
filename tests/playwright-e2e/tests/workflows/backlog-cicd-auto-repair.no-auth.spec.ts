/**
 * Backlog CI/CD 交付尾段验证（真实页面 + Backlog API stub）。
 *
 * 自动修复策略开关已下线：页面只展示 checks 与显式单次修复，不再请求
 * ci-repair-global / ci-policy。自动修复是否执行由工作流连线决定。
 */

import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

const REPO_ID = 'keda-main'
const PRD_PATH = 'tasks/pending/P1-FEAT-20260101-cicd.md'
const PRD_TITLE = 'CI/CD 监控与自动修复'

/** base64url 编码 PRD 路径，与前端 encodePrdPath 同规则。 */
function encodePrdPath(prdPath: string): string {
  return Buffer.from(prdPath, 'utf-8').toString('base64').replace(/\+/g, '-').replace(/\//g, '_')
}

const PRD_ENTRY = {
  prd_path: PRD_PATH,
  title: PRD_TITLE,
  status: 'pending',
  priority: 'P1',
  issue_url: 'https://github.com/example/repo/issues/42',
  issue_number: 42,
  state: 'review',
  acceptance_total: 3,
  acceptance_checked: 1,
  delivery_dependencies: [],
  updated_at: '2026-10-05T00:00:00+00:00',
  block_reason: null,
  next_action: null,
}

function buildCiDelivery() {
  return {
    prd_path: PRD_PATH,
    issue_number: 42,
    status: 'failure',
    checks_state: 'FAILURE',
    checks_summary: ['backend / typecheck: mypy failed'],
    pr_url: 'https://github.com/example/repo/pull/7',
    head_sha: 'abc123def456',
    round_count: 1,
    max_rounds: 2,
    problems: [
      {
        name: 'backend / typecheck: mypy failed',
        summary: 'backend / typecheck: mypy failed',
        url: 'https://github.com/example/repo/pull/7',
        round_number: 1,
      },
    ],
    exhausted: false,
    exhausted_reason: null,
    last_synced_at: '2026-10-05T00:00:00+00:00',
  }
}

type CapturedRequest = { url: string; body: Record<string, unknown> }

/** 挂载 Backlog 路由 mock，并捕获手动修复与意外旧策略请求。 */
async function mockBacklogApi(page: Page) {
  const captured: Record<string, CapturedRequest[]> = {}

  function capture(key: string, url: string, body: Record<string, unknown>) {
    captured[key] ??= []
    captured[key].push({ url, body })
  }

  await page.route('**/api/v1/agent-runner/repositories', (route) =>
    route.fulfill({
      json: {
        repositories: [
          { repo_id: REPO_ID, display_name: 'Keda Main', enabled: true, path_exists: true },
        ],
      },
    }),
  )
  await page.route('**/api/v1/agent-runner/backlog/settings*', (route) =>
    route.fulfill({
      json: {
        repo_id: REPO_ID,
        max_parallel: 2,
        default_view: 'list',
        updated_at: '2026-10-05T00:00:00+00:00',
      },
    }),
  )
  await page.route('**/api/v1/agent-runner/backlog/autopilot*', (route) =>
    route.fulfill({
      json: {
        repo_id: REPO_ID,
        enabled: false,
        auto_merge_enabled: false,
        daemon_running: false,
        max_parallel: 2,
        config_source: '.kedacode.toml',
        persisted_enabled: false,
      },
    }),
  )
  await page.route('**/api/v1/agent-runner/backlog/prds?**', (route) =>
    route.fulfill({
      json: {
        prds: [PRD_ENTRY],
        skipped: [],
        repo_id: REPO_ID,
        include_archived: false,
        scanned_at: '2026-10-05T00:00:00+00:00',
      },
    }),
  )
  await page.route('**/api/v1/agent-runner/backlog/ci-repair-global*', (route) => {
    capture('legacy', route.request().url(), {})
    return route.fulfill({ status: 404, json: { detail: 'removed' } })
  })
  const encoded = encodePrdPath(PRD_PATH)
  await page.route(`**/api/v1/agent-runner/backlog/prds/${encoded}/ci-policy*`, (route) => {
    capture('legacy', route.request().url(), {})
    return route.fulfill({ status: 404, json: { detail: 'removed' } })
  })
  await page.route(`**/api/v1/agent-runner/backlog/prds/${encoded}/ci*`, (route) => {
    const path = route.request().url()
    if (path.endsWith('/ci-repair') && route.request().method() === 'POST') {
      capture('ciRepair', path, (route.request().postDataJSON() ?? {}) as Record<string, unknown>)
      return route.fulfill({
        json: { requested: true, detail: '已请求一次修复（第 2 轮）。', head_sha: 'abc123def456' },
      })
    }
    return route.fulfill({ json: buildCiDelivery() })
  })
  return captured
}

/** 在设置环境变量时保存生产页面截图，供本地证据采集。 */
async function captureRv3Screenshot(page: Page, fileName: string): Promise<void> {
  const target = process.env.RV3_SCREENSHOT_DIR
  if (!target) return
  const { mkdirSync, writeFileSync } = await import('node:fs')
  const { join } = await import('node:path')
  mkdirSync(target, { recursive: true })
  const buffer = await page.screenshot({ fullPage: true, animations: 'disabled' })
  writeFileSync(join(target, fileName), buffer)
}

test.describe('backlog CI/CD delivery without policy switches (mocked API)', () => {
  test('Backlog 不再显示全局或单 PRD 自动修复策略开关', async ({ page }) => {
    const captured = await mockBacklogApi(page)
    await page.goto('/app/backlog')
    await expect(page.getByTestId('backlog-autopilot')).toBeVisible()
    await expect(page.getByTestId('backlog-ci-repair')).toHaveCount(0)

    await page.getByText(PRD_TITLE).first().click()
    await page.getByTestId('prd-detail-tab-ci-delivery').click()
    await expect(page.getByTestId('prd-ci-status')).toContainText('检查未通过')
    await expect(page.getByTestId('prd-ci-policy')).toHaveCount(0)
    await expect(page.getByTestId('prd-ci-effective')).toHaveCount(0)
    expect(captured.legacy ?? []).toHaveLength(0)
    await captureRv3Screenshot(page, 'rv-6-backlog-no-policy.png')
  })

  test('CI/CD tab 分开显示原始状态与问题卡', async ({ page }) => {
    await mockBacklogApi(page)
    await page.goto('/app/backlog')
    await page.getByText(PRD_TITLE).first().click()
    await page.getByTestId('prd-detail-tab-ci-delivery').click()
    await expect(page.getByTestId('prd-ci-status')).toContainText('检查未通过')
    await expect(page.getByTestId('prd-ci-view')).toContainText('mypy failed')
    await expect(page.getByTestId('prd-ci-manual-repair')).toBeVisible()
  })

  test('问题卡可显式请求一次修复（POST 单次请求）', async ({ page }) => {
    const captured = await mockBacklogApi(page)
    await page.goto('/app/backlog')
    await page.getByText(PRD_TITLE).first().click()
    await page.getByTestId('prd-detail-tab-ci-delivery').click()
    await page.getByTestId('prd-ci-manual-repair').click()
    await expect.poll(() => captured.ciRepair?.length ?? 0, { timeout: 5000 }).toBe(1)
    expect(captured.ciRepair[0].body).toEqual({ repo_id: REPO_ID })
    await expect(page.getByTestId('prd-ci-manual-repair')).toContainText('立即修复此问题')
    await expect(page.locator('[data-sonner-toast][data-type="error"]')).toHaveCount(0)
  })
})
