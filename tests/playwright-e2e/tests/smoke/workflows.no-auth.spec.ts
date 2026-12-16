/** 工作流正式页面组合验证，保留导航、路由和抽屉，使用可重复的只读 API 样例。 */
import { expect, test } from '@playwright/test'

const start = { id: 'start', name: '读取任务', kind: 'tool', capability: 'runner.claim',
  inputs: {}, parameters: {}, retry_budget: 0, max_activations: 2 }
const end = { ...start, id: 'end', name: '确认任务' }
const frozen = { id: 'demo', revision: 'v1', nodes: [start, end],
  edges: [{ source: 'start', target: 'end', on_result: 'ok' }] }
const run = { run_id: 'run-1', repository_id: 'demo-repo', issue_number: 9, workflow_id: frozen.id,
  revision: 'v1', state: 'waiting', created_at: '2026-12-10T00:00:00Z', frozen_definition: frozen }
const executions = [start, start, end].map((node, index) => ({
  execution_id: String(index), node_id: node.id, activation_index: index === 1 ? 2 : 1,
  inputs: {}, outputs: { index }, state: index === 2 ? 'waiting' : 'succeeded',
  result: index === 1 ? 'ok' : null,
}))

test.beforeEach(async ({ page }) => {
  await page.route('**/api/auth/me', route => route.fulfill({ json: { user_id: 'local-operator', display_name: 'operator' } }))
  const payloads: Record<string, unknown> = {
    repositories: { repositories: [] },
    'workflow-capabilities': { capabilities: [] },
    workflows: { workflows: [{ source: 'repository', definition: { ...frozen, revision: 'v2',
      nodes: [{ ...start, name: '新版入口' }], edges: [] } }] },
    'workflow-runs': { runs: [run] },
    'workflow-runs/run-1': { run, executions, attempts: [] },
  }
  await page.route('**/api/v1/agent-runner/**', route => {
    const path = new URL(route.request().url()).pathname.split('agent-runner/')[1]
    expect(route.request().method()).toBe('GET')
    return route.fulfill({ json: payloads[path] ?? {} })
  })
})

test('目录只显示当前定义，回放按冻结版本区分重复激活', async ({ page }) => {
  await page.goto('/app/workflows/?repo=demo-repo')
  await page.getByLabel('搜索工作流').fill('runner.claim')
  await page.getByRole('button', { name: '流程图' }).click()
  await page.getByRole('button', { name: '新版入口' }).click()
  await expect(page.getByRole('dialog')).toContainText('runner.claim')
  await expect(page).toHaveURL(/node=start/)
  await page.keyboard.press('Escape')
  await page.goBack()
  await expect(page.getByLabel('搜索工作流')).toHaveValue('runner.claim')
  await page.getByRole('button', { name: '1 次' }).click()
  await page.getByRole('button', { name: /run-1/ }).click()
  await expect(page.getByText(/版本对比/)).toContainText('冻结 v1 → 当前 v2')
  await expect(page.locator('.graph-block.recorded')).toHaveCount(2)
  await expect(page.locator('.wire.traced')).toHaveCount(1)
  await page.getByRole('button', { name: '上一步' }).click()
  await expect(page.locator('.wire.traced')).toHaveCount(0)
  await expect(page.getByLabel('回放阶段').locator('option:checked')).toContainText('激活 2')
  await page.getByRole('button', { name: '节点契约' }).click()
  await expect(page.getByRole('dialog')).toContainText('读取任务')
})

test('定义不可用时仍可在窄屏回看运行', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route('**/agent-runner/workflows*', route => route.fulfill({ status: 503, json: { detail: 'unavailable' } }))
  await page.goto('/app/workflows/?tab=runs&run=run-1')
  await expect(page.getByRole('alert').filter({ hasText: '定义加载失败' })).toBeVisible()
  await expect(page.locator('.graph-block')).toHaveCount(2)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})

test('在同一仓库的两次冻结运行之间对比', async ({ page }) => {
  const older = { ...run, run_id: 'run-0', revision: 'v0', frozen_definition: { ...frozen, revision: 'v0', edges: [] } }
  await page.route('**/agent-runner/workflow-runs*', route => route.fulfill({ json: { runs: [run, older] } }))
  await page.route('**/agent-runner/workflow-runs/run-0', route =>
    route.fulfill({ json: { run: older, executions, attempts: [] } }))
  await page.goto('/app/workflows/?repo=demo-repo')
  await page.getByRole('button', { name: '版本对比' }).click()
  await page.getByLabel('目标版本').selectOption('run-0')
  await expect(page.getByText(/冻结 v1 → 目标 v0/)).toBeVisible()
})

test('节点统计区分重试费用并定位到同一节点的第一次激活', async ({ page }) => {
  const capability = { id: 'runner.claim', version: '1', kind: 'tool', name: '领取', description: '任务',
    inputs: {}, outputs: {}, parameters: {}, recovery: 'none' }
  await page.route('**/agent-runner/workflow-capabilities', route => route.fulfill({ json: { capabilities: [capability] } }))
  const history = Array.from({ length: 101 }, (_, index) => ({ ...run, run_id: 'run-' + (index + 1) }))
  await page.route('**/agent-runner/workflow-runs*', route => {
    const offset = Number(new URL(route.request().url()).searchParams.get('offset'))
    return route.fulfill({ json: { runs: history.slice(offset, offset + 100) } })
  })
  await page.route('**/agent-runner/workflow-runs/*', route => {
    const runId = new URL(route.request().url()).pathname.split('/').pop()
    return route.fulfill({ json: { run: { ...run, run_id: runId }, executions: [], attempts: [] } })
  })
  const attempts = ['failed', 'succeeded'].map((state, index) => ({
    execution_id: '0', attempt_id: String(index), attempt_index: index + 1, state,
    invocation_id: 'invoke-' + index, effective_agent_config: {agent:'codex', reasoning_effort:'high'},
    started_at: run.created_at, finished_at: '2026-12-10T00:00:02Z',
  }))
  const totals = { input_tokens: 1000, output_tokens: 0, cache_read_input_tokens: 0,
    cache_creation_input_tokens: 0, total_tokens: 1000, usage_count: 1 }
  const first = { ...executions[0], outputs: { invocation_usage: { reported_model: 'mock', totals } } }
  await page.route('**/agent-runner/workflow-runs/run-1', route =>
    route.fulfill({ json: { run, executions: [first, ...executions.slice(1)], attempts } }))
  await page.route('**/console/model-pricing', route => route.fulfill({ json: { models: [{
    model_id: 'mock', input_usd_per_million: 2, output_usd_per_million: 0,
    cache_read_usd_per_million: 0, cache_creation_usd_per_million: 0,
  }] } }))
  await page.goto('/app/nodes/?capability=runner.claim')
  await page.getByRole('button', { name: '使用详情' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('50.0%')
  await expect(dialog.getByText(/mock · 思考 high · 1,000 Token/)).toHaveCount(1)
  await expect(dialog.getByRole('link', { name: /查看本次调用/ }).last()).toHaveAttribute('href', /panel=timeline&invocation=invoke-1/)
  await dialog.getByRole('button', { name: '加载更早的运行' }).click()
  await expect(dialog).toContainText('已读取 101 次运行')
  await expect(dialog.getByRole('button', { name: '加载更早的运行' })).toHaveCount(0)
  await dialog.getByRole('button', { name: /2 次 · 50.0%/ }).click()
  await expect(dialog).toContainText('清除日期筛选')
  await expect(dialog).toContainText('1 次有可计价用量')
  await dialog.getByRole('link', { name: /0\.002000/ }).click()
  await expect(page.getByLabel('回放阶段')).toHaveValue('0')
})

test('重复激活累计已完成耗时并指向本次调用和任务面板', async ({ page }) => {
  const attempts = ['0','1'].map(execution_id => ({ execution_id, attempt_id: 'a-' + execution_id,
    attempt_index: 1, invocation_id: 'inv-' + execution_id, state: 'succeeded',
    started_at: run.created_at, finished_at: '2026-12-10T00:00:03Z' }))
  await page.route('**/workflow-runs/run-1', route => route.fulfill({ json: { run, executions, attempts } }))
  await page.goto('/app/workflows/?tab=runs&run=run-1')
  await page.getByRole('button', { name: '上一步' }).click()
  await expect(page.getByText(/已回放 2 次激活/)).toContainText('6.0s')
  await expect(page.getByRole('link', { name: /本次调用日志/ })).toHaveAttribute('href', /invocation=inv-1/)
  await expect(page.getByRole('link', { name: /交付证据/ })).toHaveAttribute('href', /panel=evidence/)
  await expect(page.getByRole('link', { name: /任务成本/ })).toHaveAttribute('href', /panel=cost/)
})

test('工作流尝试只列出本次真实调用，保留重试且不跳转到计划 ID', async ({page}) => {
  const attempt = {execution_id:'0',attempt_id:'a',attempt_index:1,state:'succeeded',
    invocation_id:'workflow:0:1',started_at:run.created_at,finished_at:run.created_at}
  const invocations = ['a','a','b'].map((attempt_id,index) => ({
    invocation_id:'inv-real-'+index,executor:'local',outcome:'ok',started_at:run.created_at,
    node_identity:{source:'workflow',workflow_id:'demo',workflow_run_id:run.run_id,
      capability_id:start.capability,node_id:start.id,execution_id:'0',attempt_id},
  }))
  await page.route('**/workflow-runs/run-1', route => route.fulfill({json:{run,executions,attempts:[attempt],invocations}}))
  await page.goto('/app/workflows/?tab=runs&run=run-1&execution=0')
  await page.getByText('实际调用 · 2').click()
  await expect(page.getByText('inv-real-0')).toBeVisible()
  await expect(page.getByText('inv-real-1')).toBeVisible()
  await expect(page.getByText('inv-real-2')).toHaveCount(0)
  await expect(page.locator('a[href*="invocation=workflow"]')).toHaveCount(0)
})

test('主画布可同时展开三个子流程，节点契约使用各自的定义', async ({ page }) => {
  const stage = (id: string) => ({ ...start, id, name: id, capability: 'delivery.' + id })
  const chain = (id: string, ids: string[]) => ({
    source: 'system', definition: {
      id, nodes: ids.map(stage), revision: 'v1',
      edges: ids.slice(1).map((target, i) => ({ source: ids[i], target, on_result: 'passed' })),
    },
  })
  const root = chain('delivery', ['claim', 'prepare', 'reuse', 'implement', 'publish', 'supervise'])
  root.definition.nodes.push(stage('existing'))
  root.definition.edges.push({ source: 'reuse', target: 'existing', on_result: 'reuse' })
  root.definition.edges.push({ source: 'existing', target: 'supervise', on_result: 'supervise' })
  const supervision = chain('pr-supervision', ['handoff', 'supervisor', 'repair_pr', 'wait_for_ci', 'recheck', 'human_input'])
  supervision.definition.nodes[0].capability = 'runner.pr_handoff'
  const workflows = [
    root, supervision,
    chain('commit-stages', ['prepare', 'implement', 'check', 'prd', 'evidence', 'commit', 'verifier']),
    chain('publication', ['push', 'review', 'publish']),
  ]
  // 画布缩放和子图平移后，跨组连线两端必须落在真实节点边缘。
  async function expectConnected(edge: string, source: string, target: string) {
    const gaps = await page.locator(`[data-edge="${edge}"] > path`).evaluate((path, selectors) => {
      const wire = path as SVGPathElement
      return selectors.map((selector, index) => {
        const point = wire.getPointAtLength(index * wire.getTotalLength()).matrixTransform(wire.getScreenCTM()!)
        const box = document.querySelector(selector)!.getBoundingClientRect()
        const dx = Math.abs(point.x - box.x - box.width / 2) - box.width / 2
        const dy = Math.abs(point.y - box.y - box.height / 2) - box.height / 2
        return Math.abs(Math.max(dx, dy))
      })
    }, [source, target])
    expect(Math.max(...gaps)).toBeLessThan(1)
  }
  const entry = '.inline-flow[data-branch="implement"] [aria-label="prepare"] .graph-box'
  const exit = '.inline-flow[data-branch="implement"] [aria-label="verifier"] .graph-box'
  const push = '.inline-flow[data-branch="publish"] [aria-label="push"] .graph-box'
  await page.route('**/agent-runner/workflows*', route => route.fulfill({ json: { workflows } }))
  await page.goto('/app/workflows/?flow=system%3Adelivery')
  const original = page.url()
  const development = page.getByRole('button', { name: 'AI 开发与验证', exact: true })
  await development.click()
  await expect(development).toHaveAttribute('aria-expanded', 'true')
  await expect(page.locator('.graph-block[data-branch="implement"]')).toHaveCount(0)
  await expectConnected('reuse-implement', '[aria-label="reuse"] .graph-box', entry)
  await expectConnected('implement-publish', exit, '.graph-block[data-branch="publish"] .graph-box')
  await page.getByRole('button', { name: '代码审核与发布', exact: true }).press('Enter')
  await expect(page.locator('.inline-flow')).toHaveCount(2)
  await expectConnected('implement-publish', exit, push)
  const review = page.getByRole('button', { name: '监督与修复', exact: true })
  await review.click()
  await expect(page.locator('.inline-flow')).toHaveCount(3)
  const handoff = '.inline-flow[data-branch="supervise"] [aria-label="handoff"] .graph-box'
  await expectConnected('publish-supervise', '.inline-flow[data-branch="publish"] [aria-label="publish"] .graph-box', handoff)
  await expectConnected('existing-supervise', '[aria-label="existing"] .graph-box', handoff)
  await review.click()
  await page.getByRole('button', { name: 'check', exact: true }).click()
  await expect(page.getByRole('dialog')).toContainText('delivery.check')
  await page.keyboard.press('Escape')
  await development.click()
  await expect(page.locator('.inline-flow')).toHaveCount(1)
  await expectConnected('implement-publish', '.graph-block[data-branch="implement"] .graph-box', push)
  await page.getByRole('button', { name: /收起子流程/ }).click()
  await expect(page.locator('.inline-flow')).toHaveCount(0)
  await expectConnected('implement-publish', '.graph-block[data-branch="implement"] .graph-box',
    '.graph-block[data-branch="publish"] .graph-box')
  await expect(page).toHaveURL(original)
})
