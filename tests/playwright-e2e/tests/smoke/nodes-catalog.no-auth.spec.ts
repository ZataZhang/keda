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
    await expect(page.getByRole('heading', { name: '节点中心', level: 1 })).toBeVisible()

    const nodeList = page.getByTestId('nodes-list')
    await expect(nodeList.getByText('生命周期 Agent')).toBeVisible()
    await expect(nodeList.getByText('Issue 认领')).toBeVisible()
    await expect(page.getByTestId('nodes-filter-all')).toContainText('(2)')

    await page.getByTestId('nodes-filter-tool').click()
    await expect(nodeList.getByText('Issue 认领')).toBeVisible()
    await expect(nodeList.getByText('生命周期 Agent')).toHaveCount(0)

    await page.getByTestId('nodes-detail-runner.claim').click()
    await expect(page.getByRole('dialog').getByText('recheck_target')).toBeVisible()
    await page.getByRole('button', { name: '输入与输出' }).click()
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

test('节点中心在窄屏保留工作流引用、搜索和卡片筛选', async ({ page }) => {
  await page.setViewportSize({width: 390, height: 844})
  await page.route('**/workflow-capabilities', route => route.fulfill({json: {capabilities: CAPABILITIES}}))
  await page.route('**/workflows?repo_id=demo', route => route.fulfill({json: {workflows: [
    {definition: {id: 'delivery', nodes: [{id: 'claim', name: '认领', capability: 'runner.claim', retry_budget: 2, budget_seconds: 30}]}}
  ]}}))
  await page.goto('/app/nodes/?repo=demo')
  await page.getByLabel('搜索节点').fill('代码交付')
  const list = page.getByTestId('nodes-list')
  await expect(list.getByRole('link')).toHaveAttribute('href', /flow=delivery&node=claim&repo=demo/)
  await page.getByRole('button', {name:'卡片视图'}).click()
  await expect(list.getByRole('listitem')).toHaveCount(1)
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await page.getByTestId('nodes-detail-runner.claim').click()
  await expect(page.getByRole('dialog')).toContainText('重试预算 2 次 · 超时 30 秒')
})

test('同一工作流的多个引用按阶段展开并指向各自节点', async ({page}) => {
  await page.route('**/workflow-capabilities', route => route.fulfill({json: {capabilities: CAPABILITIES}}))
  const nodes = ['implement', 'repair'].map(id => ({ id, name: id, capability: 'agent.lifecycle' }))
  await page.route('**/agent-runner/workflows', route => route.fulfill({
    json: { workflows: [{ definition: { id: 'delivery', nodes } }] },
  }))
  await page.goto('/app/nodes/')
  const list = page.getByTestId('nodes-list')
  await list.getByText('代码交付 · 2 阶段').click()
  for (const {id} of nodes) {
    await expect(list.getByRole('link', {name:id})).toHaveAttribute('href', new RegExp('node=' + id))
  }
})

test('关系图和执行配置使用同一仓库，显式切换执行器清除原预设模型', async ({ page }) => {
  const nodes = ['implement', 'fix'].map((id, index) => ({
    id, name: id, capability: 'agent.lifecycle', kind: 'agent',
    parameters: { role: 'implementation', ...(index ? { preset: 'custom', agent: 'other' } : {}) },
  }))
  await page.route('**/workflow-capabilities', route => route.fulfill({json:{capabilities:CAPABILITIES}}))
  await page.route('**/workflows?repo_id=demo', route => route.fulfill({
    json: {workflows:[{definition:{id:'delivery',nodes}}]},
  }))
  await page.route('**/lifecycle-settings?scope=repository&repo_id=demo', route => route.fulfill({
    json:{presets:[{name:'custom',agent:'original',model:'wrong-model',source:'global'}],
      lifecycles:[{key:'implementation',effective_agent:'runner-a',model:'demo-model',reasoning_effort:'high',
        field_sources:{agent:'repository',preset:'repository',model:'preset',reasoning_effort:'preset'}}]},
  }))
  await page.goto('/app/nodes/?repo=demo&capability=agent.lifecycle')
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('button',{name:'关系图'}).click()
  await expect(dialog.getByRole('link')).toHaveCount(2)
  await expect(dialog.getByRole('link').last()).toHaveAttribute('href',/flow=delivery&node=fix&repo=demo/)
  await dialog.locator('summary').click()
  await expect(dialog.getByRole('link')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await page.getByRole('button',{name:'执行配置'}).click()
  const implementation = page.getByRole('link',{name:/implement/}).locator('..')
  await expect(implementation).toContainText('demo-model')
  await expect(implementation).toContainText('仓库 .kedacode.toml')
  const fix = page.getByRole('link',{name:/fix/}).locator('..')
  await expect(fix).toContainText('other')
  await expect(fix).toContainText('执行器已覆盖')
  await expect(page.getByText('wrong-model')).toHaveCount(0)
})

test('运行分析隔离工作流和看板，过滤其他仓库并按调用去重', async ({ page }) => {
  const task = {repo_id:'demo',issue_number:21,started_at:'2026-12-01T01:00:00Z',status:'running'}
  const identity = {source:'runner',workflow_id:'runner.lifecycle',node_id:'implement',capability_id:'agent.lifecycle'}
  const call = {node_identity:identity,phase:'implementation',executor:'runner-a',duration_seconds:91,invocation_id:'i1',outcome:'ok'}
  await page.route('**/workflow-runs?repo_id=demo', route=>route.fulfill({json:{runs:[]}}))
  await page.route('**/runtime/tasks?refresh_evidence=false',route=>route.fulfill({json:{
    tasks:[task,{...task,repo_id:'another'}],
  }}))
  await page.route('**/runs/attempts**',route=>route.fulfill({json:{
    invocations:[call,call,{...call,node_identity:{...identity,source:'inferred',workflow_id:null},invocation_id:'i2',outcome:'timeout'},{...call,node_identity:{source:'unknown'},invocation_id:'i3',outcome:'unclosed'}],
  }}))
  await page.route('**/console/model-pricing',route=>route.fulfill({json:{models:[]}}))
  await page.goto('/app/nodes/?view=usage&repo=demo')
  await expect(page.getByText(/已读取 0 次运行 · 0 次尝试/)).toBeVisible()
  await expect(page.getByText(/1 个任务 · 1 个可查询窗口 · 3 次调用 · 0 次可计价/)).toBeVisible()
  const summary = page.locator('summary')
  await expect(summary).toContainText('50.0%')
  await summary.click()
  await expect(page.locator('details[open] a').first()).toHaveAttribute('href',/task=demo%2321&panel=timeline&invocation=i1/)

  await page.getByRole('button',{name:'节点能力',exact:true}).click()
  for (const label of ['精确关联','阶段推断 · 不计入精确统计','未关联']) {
    await expect(page.getByText(label+' · 1 次',{exact:true})).toBeVisible()
  }
  await page.getByRole('button',{name:'节点实例',exact:true}).last().click()
  await expect(page.locator('summary').filter({hasText:'原生 / implement'})).toHaveCount(1)
  await expect(page.locator('summary').filter({hasText:'候选 / implement'})).toHaveCount(1)
})

test('实例按节点过滤，保留仓库、流程和能力入口', async ({ page }) => {
  const nodes = ['implement','fix'].map(id => ({id,name:id,kind:'agent',capability:'agent.lifecycle',retry_budget:1}))
  await page.route('**/workflow-capabilities', route => route.fulfill({json:{capabilities:CAPABILITIES}}))
  await page.route('**/workflows?repo_id=demo', route => route.fulfill({json:{
    workflows:[{definition:{id:'delivery',revision:'v1',nodes}}],
  }}))
  await page.goto('/app/nodes/?view=instances&repo=demo')
  await page.getByLabel('搜索节点实例').fill('fix')
  await expect(page.getByRole('link',{name:/implement/})).toHaveCount(0)
  await expect(page.getByRole('link',{name:/fix/})).toHaveAttribute('href',/repo=demo&flow=delivery&node=fix/)
  await expect(page.getByRole('link',{name:'生命周期 Agent'})).toHaveAttribute('href',/repo=demo&capability=agent.lifecycle/)
})

test('单个节点按能力隔离看板用量、候选与调用跳转', async ({ page }) => {
  const task = {repo_id:'demo',issue_number:42,started_at:'2026-12-01T01:00:00Z',status:'running'}
  const identity = {source:'runner',workflow_id:'runner.lifecycle',node_id:'implement',capability_id:'agent.lifecycle'}
  const call = {node_identity:identity,phase:'implementation',executor:'local',requested_model:'mock-model',
    requested_reasoning_effort:'high',duration_seconds:65,invocation_id:'actual',outcome:'ok',
    token_usage:{input_tokens:1000,output_tokens:20,cache_read_input_tokens:0,cache_creation_input_tokens:0,total_tokens:1020}}
  await page.route('**/workflow-capabilities', r=>r.fulfill({json:{capabilities:CAPABILITIES}}))
  await page.route('**/workflow-runs?repo_id=demo',r=>r.fulfill({json:{runs:[]}}))
  await page.route('**/runtime/tasks?refresh_evidence=false',r=>r.fulfill({json:{tasks:[task]}}))
  await page.route('**/runs/attempts**',r=>r.fulfill({json:{invocations:[
    call,call,{...call,invocation_id:'legacy',node_identity:{...identity,source:'inferred'}},
    {...call,invocation_id:'other',node_identity:{...identity,capability_id:'runner.claim'}},
  ]}}))
  await page.route('**/console/model-pricing',r=>r.fulfill({json:{models:[{
    model_id:'mock-model',input_usd_per_million:2,output_usd_per_million:0,
    cache_read_usd_per_million:0,cache_creation_usd_per_million:0,
  }]}}))
  await page.goto('/app/nodes/?repo=demo&capability=agent.lifecycle&detail=usage')
  const dialog=page.getByRole('dialog')
  await expect(dialog.getByText('精确关联 1')).toBeVisible()
  await expect(dialog.getByText('阶段推断 1')).toBeVisible()
  await expect(dialog.getByText('1,020 Token')).toBeVisible()
  await expect(dialog.getByText(/mock-model · high/)).toBeVisible()
  await expect(dialog.locator('strong').filter({hasText:'$0.002000'})).toBeVisible()
  const link=dialog.getByRole('link',{name:/demo#42/})
  await expect(link).toHaveAttribute('href',/invocation=actual/)
  await dialog.getByText('调用明细').click()
  await expect(dialog.getByText(/输入 1,000 · 输出 20/)).toBeVisible()
  await dialog.getByLabel('搜索节点调用').fill('missing')
  await expect(link).toHaveCount(0)
  await dialog.getByLabel('搜索节点调用').fill('mock-model')
  await dialog.getByText('阶段推断 1').click()
  await expect(link).toHaveAttribute('href',/invocation=legacy/)
  for (const width of [1072,390]) {
    await page.setViewportSize({width,height:700})
    await expect(dialog.getByRole('button',{name:'使用详情'})).toBeInViewport()
    await expect.poll(()=>dialog.evaluate(el=>el.scrollWidth-el.clientWidth)).toBe(0)
  }
})
