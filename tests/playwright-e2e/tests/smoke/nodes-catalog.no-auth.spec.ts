/**
 * Nodes 能力目录页前端回归（mocked API）。
 *
 * 验证层级：production composition；从侧栏真实入口进入 /app/nodes，保留生产布局与 Sheet Portal，
 * 仅用 `page.route` 替换 `workflow-capabilities` 读响应和本地会话。数据不是真实注册表。
 */
import { expect, test } from '@playwright/test'

const CAPABILITIES = [
  {
    id: 'agent.lifecycle',
    version: '1',
    name: '生命周期 Agent',
    kind: 'agent',
    description: '执行一个生命周期阶段的 Agent。',
    inputs: { issue: 'Issue 上下文' },
    parameters: { stage: 'implementation' },
    outputs: { succeeded: '阶段完成' },
    recovery: 'inspect_session',
  },
  {
    id: 'runner.claim',
    version: '1',
    name: 'Issue 认领',
    kind: 'tool',
    description: '认领当前 Issue。',
    inputs: {},
    parameters: {},
    outputs: { claimed: '认领成功' },
    recovery: 'recheck_target',
  },
]

test.describe('Nodes catalog', () => {
  test.beforeEach(async ({ page }) => {
    await page.route('**/api/auth/me', (route) =>
      route.fulfill({
        json: { user_id: 'local-operator', display_name: 'operator', email: 'operator@localhost' },
      }),
    )
    await page.route('**/api/v1/agent-runner/workflow-capabilities', (route) =>
      route.fulfill({ json: { capabilities: CAPABILITIES } }),
    )
  })

  test('sidebar entry lists capabilities, filters by kind and opens the contract', async ({ page }) => {
    await page.goto('/app/dashboard')
    await page.getByRole('link', { name: 'Nodes' }).click()
    await expect(page).toHaveURL(/\/app\/nodes/)
    await expect(page.getByRole('heading', { name: 'Nodes', level: 1 })).toBeVisible()

    const nodeList = page.getByTestId('nodes-list')
    await expect(nodeList.getByText('生命周期 Agent')).toBeVisible()
    await expect(nodeList.getByText('Issue 认领')).toBeVisible()
    await expect(page.getByTestId('nodes-filter-all')).toContainText('(2)')

    await page.getByTestId('nodes-filter-tool').click()
    await expect(nodeList.getByText('Issue 认领')).toBeVisible()
    await expect(nodeList.getByText('生命周期 Agent')).toHaveCount(0)

    await page.getByTestId('nodes-detail-runner.claim').click()
    await expect(page.getByText('恢复：recheck_target')).toBeVisible()
    await expect(page.getByText('认领成功')).toBeVisible()
  })

  test('shows an alert when the capability request fails', async ({ page }) => {
    await page.route('**/api/v1/agent-runner/workflow-capabilities', (route) =>
      route.fulfill({ status: 500, json: { detail: 'boom' } }),
    )
    await page.goto('/app/nodes')
    await expect(page.getByTestId('nodes-load-error')).toBeVisible()
  })
})
