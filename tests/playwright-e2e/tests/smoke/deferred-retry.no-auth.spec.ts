/** 生产页面组合验证，替换只读任务接口，时区取浏览器本地设置。 */
import { expect, test } from '@playwright/test'

test('暂缓任务在列表和详情显示限流、租约及本地重试时刻', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-29T10:22:03Z'))
  const task = {
    task_key: 'example#21', repo_id: 'example', issue_number: 21, issue_title: '验证暂缓任务',
    status: 'deferred', last_outcome: 'deferred', labels: ['agent/running'], anomaly_types: [],
    started_at: '2026-12-29T10:08:29Z', finished_at: '2026-12-29T10:22:03Z', duration_seconds: 814,
    sync_error: 'GitHub API rate limit exceeded', retry_at: '2026-12-29T10:41:25+00:00',
    recovery_summary: { owner: 'runner', reason: 'GitHub API 限流，等待认领租约到期', next_step: '等待后续轮询自动重试' },
  }
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    const json = url.pathname.endsWith('/runtime/tasks')
      ? { tasks: [task], unavailable_sources: [], missing_repo_ids: [], status_counts: { deferred: 1 }, sync_status: 'ready' }
      : url.pathname.endsWith('/auth/me') ? { user_id: 'local-operator', display_name: 'operator' }
      : null
    return json ? route.fulfill({ json }) : route.fulfill({ status: 404, json: {} })
  })
  await page.goto('/app/dashboard/?view=table')
  const localTime = await page.evaluate(iso => new Date(iso).toTimeString().slice(0, 8), task.retry_at)
  const hint = 'GitHub API 限流，等待认领租约到期，预计 ' + localTime + ' 后自动重试'
  const row = page.getByTestId('runtime-task-row-example-21')
  await expect(row).toContainText(hint)
  await row.getByText(task.issue_title).click()
  await expect(page.getByTestId('runtime-task-detail-sheet')).toContainText(hint)
})
