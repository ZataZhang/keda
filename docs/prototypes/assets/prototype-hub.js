(() => {
  const prototypeRegistry = [
    {
      id: 'queue-decisions', title: '任务中心 · 待我决定', project: 'keda', module: 'Agent Runner / 值守看板', system: 'Keda Console',
      form: 'code-native', version: 'v1.0', updatedAt: '2027-01-02', availability: 'available', validationLevel: 'interactive prototype',
      primaryFlow: '表格或分栏筛选待我决定，展开影响，预览选择并模拟提交或失效。',
      description: '复用 Console 的任务列表和详情抽屉。仅处理示例，不写入真实任务。',
      preview: './runner-watchboard/assets/decisions.png', entry: './runner-watchboard/decisions.html', source: './runner-watchboard/prototype.md',
      provenance: ['decisions','decisions-preview','decisions-result','decisions-stale','decisions-split','decisions-mobile'].map(name => './runner-watchboard/assets/' + name + '.source.md'),
      relationships: [{ id: 'runner-watchboard', label: '查看单仓恢复原型' }],
    },
    {
      id: 'kc-workbench', title: '任务工作台与 Console 八页', project: 'keda', module: 'Console / Dashboard', system: 'Keda Console',
      form: 'code-native', version: 'v0.16', updatedAt: '2026-12-15', availability: 'available', validationLevel: 'interactive prototype',
      primaryFlow: '浏览内置工作流的分支与回路，逐条核对节点条件，或回放任务样例。',
      description: '评审任务表格、分栏、Backlog、Nodes、Workflows、进程、仓库、成本、评测和设置。点标题展开，点行内其他位置预览。',
      preview: './kc-workbench/assets/overview.png', entry: './kc-workbench/index.html', source: './kc-workbench/prototype.md',
      provenance: ['./kc-workbench/assets/overview.source.md', './kc-workbench/assets/log.source.md', './kc-workbench/assets/table.source.md', './kc-workbench/assets/backlog.source.md', './kc-workbench/assets/processes.source.md', './kc-workbench/assets/repositories.source.md', './kc-workbench/assets/stats.source.md', './kc-workbench/assets/evaluations.source.md', './kc-workbench/assets/settings.source.md', './kc-workbench/assets/commands.source.md', './kc-workbench/assets/views.source.md', './kc-workbench/assets/cost.source.md', './kc-workbench/assets/shortcuts.source.md', './kc-workbench/assets/search.source.md', './kc-workbench/assets/recover.source.md', './kc-workbench/assets/ledger.source.md', './kc-workbench/assets/dependencies.source.md', './kc-workbench/assets/process-error.source.md', './kc-workbench/assets/check-failure.source.md', './kc-workbench/assets/rate-preview.source.md', './kc-workbench/assets/evaluation-case.source.md', './kc-workbench/assets/evaluation-history.source.md', './kc-workbench/assets/evaluation-repos.source.md', './kc-workbench/assets/evaluation-compare.source.md', './kc-workbench/assets/evaluation-analysis.source.md', './kc-workbench/assets/nodes.source.md', './kc-workbench/assets/workflows.source.md', './kc-workbench/assets/workflow-list.source.md', './kc-workbench/assets/workflow-delivery.source.md', './kc-workbench/assets/workflow-discussion.source.md'], relationships: [],
    },
    {
      id: 'kc-loop-memory', title: 'Loop 持续记忆与后台学习', project: 'keda', module: 'Console / 定时任务', system: 'Keda Console',
      form: 'image-state', version: 'v0.2', updatedAt: '2026-12-04', availability: 'available', validationLevel: '设计草图（浏览器未验证）',
      primaryFlow: '静态查看记忆详情、编辑与冲突三个局部状态；不提供产品交互。',
      description: '为持续记忆 PRD 固定信息结构。基于真实 Console 定时任务与 Sheet/Dialog，样例数据；不连接生产 API，不代表功能验证。',
      preview: './kc-loop-memory/assets/target.svg', entry: './kc-loop-memory/index.html', source: './kc-loop-memory/prototype.md',
      provenance: ['./kc-loop-memory/assets/target.source.md'], relationships: [],
    },
    {
      id: 'runner-watchboard', title: '值守看板 · 异常诊断与恢复', project: 'keda', module: 'Agent Runner / 值守看板', system: 'Keda Console',
      form: 'code-native', version: 'v2.0', updatedAt: '2026-12-27', availability: 'available', validationLevel: 'component preview',
      primaryFlow: '点任务名预览单项，点行内其他区域查详情，批量确认后逐项核对结果。',
      description: '区分当前阻塞和上次结果，演示预览后他人接管时如何保留已选范围。使用示意数据。',
      preview: './runner-watchboard/assets/recovery.png', entry: './runner-watchboard/index.html', source: './runner-watchboard/prototype.md', provenance: ['./runner-watchboard/assets/recovery.source.md', './runner-watchboard/assets/result.source.md'], relationships: [],
    },
    {
      id: 'configurable-workflows', title: '可配置工作流与 Agent Goal', project: 'keda', module: 'Console / 工作流',
      system: 'Keda Console', form: 'code-native', version: 'v1.4', updatedAt: '2026-12-26', availability: 'available', validationLevel: 'interactive prototype',
      primaryFlow: '配置 Agent 目标与执行上限，检查续传、人工暂停和交付结果。',
      description: '复用 Console 外壳。切换原生和托管模式，查看目标检查与停止原因。全部为模拟数据，Dock 可切回旧版流程。',
      preview: './configurable-workflows/assets/goal.png', entry: './configurable-workflows/index.html#goal', source: './configurable-workflows/prototype.md',
      provenance: ['./configurable-workflows/assets/goal.source.md', './configurable-workflows/assets/goal-run.source.md', './configurable-workflows/assets/goal-success.source.md', './configurable-workflows/assets/goal-unknown.source.md', './configurable-workflows/assets/goal-limit.source.md', './configurable-workflows/assets/goal-native.source.md', './configurable-workflows/assets/goal-conflict.source.md', './configurable-workflows/assets/goal-pending.source.md', './configurable-workflows/assets/goal-fork.source.md', './configurable-workflows/assets/goal-loop.source.md', './configurable-workflows/assets/overview.source.md', './configurable-workflows/assets/delivered.source.md', './configurable-workflows/assets/unknown.source.md', './configurable-workflows/assets/discussion.source.md', './configurable-workflows/assets/monitor.source.md', './assets/console-page-shell.source.md', './configurable-workflows/assets/actual-page-desktop.source.md'],
      relationships: [{ id: 'lifecycle-agent-matrix', label: '查看当前生命周期与预设设置原型' }],
    },
    {
      id: 'issue-cost-stats', title: '统计与成本：按 Issue', project: 'keda', module: 'Console / Stats', system: 'Keda Console',
      form: 'image-state', version: 'v2.0', updatedAt: '2026-11-25', availability: 'available', validationLevel: '概念原型',
      primaryFlow: '按 Issue 查 Token 和费用，行内切换执行记录与模型用量',
      description: '五张静态目标图，覆盖 Issue 账本、仓库状态、用量趋势和模型计价。',
      preview: './issue-cost-stats/assets/01-issue-runs.png', entry: './issue-cost-stats/index.html', source: './issue-cost-stats/prototype.md',
      provenance: ['./issue-cost-stats/assets/01-issue-runs.prompt.md', './issue-cost-stats/assets/02-repository-status.prompt.md', './issue-cost-stats/assets/03-usage-trend.prompt.md', './issue-cost-stats/assets/04-model-pricing.prompt.md', './issue-cost-stats/assets/05-issue-models.prompt.md'],
      relationships: [],
    },
    {
      id: 'tailscale-machine-management', title: 'Keda 多机连接与远程文档', project: 'keda', module: 'Console / 机器管理', system: 'Keda Console',
      form: 'code-native', version: 'v1.0', updatedAt: '2026-10-18', availability: 'available', validationLevel: '交互原型',
      primaryFlow: '从机器管理开始添加电脑，查看 Tailscale 入网、系统远程登录和授权目录三个步骤；再浏览远程文档或管理指定机器上的 Runner',
      description: '基于现有 Keda Console 风格的多机连接与远程文档目标态。固定数据演示首次连接中 Agent 与人的分工、只读目录授权、远程文件预览和 Runner 启停确认；不连接真实设备、Tailscale、SSH、文件系统或 API。',
      preview: '', entry: './tailscale-machine-management/index.html', source: './tailscale-machine-management/prototype.md', provenance: [],
      relationships: [],
    },
    {
      id: 'blocked-draft-pr-surface', title: '失败上下文交接与失败 Draft PR', project: 'keda', module: 'Agent Runner / 跨 claim 交接',
      form: 'image-state', version: 'v2.0', updatedAt: '2026-09-23', availability: 'available', validationLevel: '概念原型',
      primaryFlow: '看两层表面：面板 A 是带 iar:failure-context marker 的 Issue 交接评论（下一轮 agent 读它），面板 B 是同一 payload 渲染出的 Draft PR 正文（人读）',
      description: '复刻 GitHub 上的两层呈现：交接评论含快照性质、卡在哪、verifier 判定摘要、尝试历史摘要、缺失呈递物与快照 SHA；PR 正文同源，且不可合并归因给既有 validation/verifier-passed 门禁。无新标签、无状态码、无判定器。',
      preview: './assets/blocked-draft-pr-01-failure-context-comment.png', entry: './blocked-draft-pr-surface.html', source: './blocked-draft-pr-surface/',
      provenance: ['./assets/blocked-draft-pr-01-failure-context-comment.source/', './assets/blocked-draft-pr-02-draft-pr-body.source/'],
      relationships: [{ id: 'prd-lifecycle-observability', label: '验证失败后的生命周期与恢复时间线' }],
    },
    {
      id: 'verifier-human-takeover', title: 'Verifier 运行中的单 Issue 人工接管', project: 'keda', module: 'Agent Runner / Dashboard',
      system: 'Keda Console', form: 'code-native', version: 'v1.0', updatedAt: '2026-10-11', availability: 'available', validationLevel: '交互原型',
      primaryFlow: '从 Dashboard 的 Issue 详情确认接管当前 verifier，查看处理中与交接完成；也可切换 verifier 已结束、HEAD 漂移和停止失败状态',
      description: '基于真实 Dashboard 与 IssueDetail 页面结构的可点击流程演示。用静态数据呈递只停止目标 Issue verifier、保留 Draft PR、取消不产生验证结论的方案；不连接 API 或进程。',
      preview: '', entry: './verifier-human-takeover.html', source: './verifier-human-takeover.md', provenance: [],
      relationships: [{ id: 'blocked-draft-pr-surface', label: '查看验证失败后的 Issue 交接与 Draft PR' }],
    },
    {
      id: 'prd-lifecycle-observability', title: 'Console 运行时看板与模型评测', project: 'keda', module: 'Agent Runner / Dashboard',
      system: 'Keda Console', form: 'code-native', version: 'v3.1', updatedAt: '2026-10-29', availability: 'available', validationLevel: '交互原型',
      primaryFlow: '查看运行时任务与可折叠调用；进入模型评测基线，切换真实 Agent 与校准候选，调整重复次数和留出集后查看稳定性与执行故障；也可查看既有多评审评分、外发授权、Backlog 生命周期详情和 Stats',
      description: '静态 fixture 驱动的 Console 交互原型。新增 M13 评测基线页，展示 keda-history-v1 校准摘要、模型与纯校准运行模式、重复次数和留出集候选执行估算，以及逐题稳定/不稳定结果与独立故障计数；旧的多评审模型评分与外发授权视图继续保留。原型不连接 API、SQLite、Agent 或模型服务。',
      preview: './assets/runtime-board-preview.png', entry: './prd-lifecycle-observability.html#dashboard', source: './prd-lifecycle-observability.md', provenance: ['./assets/runtime-board-preview.source/', './assets/runtime-widget-preview.source/', './assets/runtime-evaluation-preview.source/', './assets/runtime-evaluation-baseline-preview.source/', './assets/runtime-consent-preview.source/'],
      relationships: [
        { id: 'roadmap-cicd-repair', label: '继续查看 CI/CD 检查与自动修复轮次' },
        { id: 'roadmap-controls-evidence', label: '查看同一 Backlog 画布上的控制与验收证据入口' },
        { id: 'lifecycle-agent-matrix', label: '查看生命周期执行器与模型设置' },
        { id: 'blocked-draft-pr-surface', label: '查看验证失败后的 Issue 交接与 Draft PR' },
        { id: 'verifier-human-takeover', label: '查看 Dashboard 上的 verifier 接管流程' },
        { id: 'm13-keda-vs-claude-paired-evaluation', label: '查看 Keda 工作流与 Claude 单次执行的配对结果目标图' },
      ],
    },
    {
      id: 'm13-keda-vs-claude-paired-evaluation', title: 'Keda 工作流与 Claude 单次执行配对评测', project: 'keda', module: 'Agent Runner / Model Evaluation',
      system: 'Keda Console', form: 'image-state', version: 'v1.0', updatedAt: '2026-10-19', availability: 'available', validationLevel: '设计意图（静态目标图）',
      primaryFlow: '在同一题详情里并列查看 Claude 单次执行与 Keda 工作流的重复通过情况、阶段、耗时和调用次数',
      description: 'M13 配对评测详情页的单张静态目标图，展示 direct 与 Keda 两组重复结果。示例数据只表达目标信息结构；没有交互，不连接 API、SQLite 或 Agent，也不是生产页面验证证据。',
      preview: './assets/keda-vs-claude-paired-evaluation.svg', entry: './assets/keda-vs-claude-paired-evaluation.svg', source: './assets/keda-vs-claude-paired-evaluation.source.md',
      provenance: ['./assets/keda-vs-claude-paired-evaluation.source.md'],
      relationships: [{ id: 'prd-lifecycle-observability', label: '查看现有 Console 模型评测入口与页面结构' }],
    },
    {
      id: 'roadmap-cicd-repair', title: 'CI/CD 监控与自动修复', project: 'keda', module: 'Backlog',
      form: 'image-state', version: 'v1.0', updatedAt: '2026-09-16', availability: 'available', validationLevel: '概念原型',
      primaryFlow: '查看全局默认与单 PRD 覆盖的界面方案', description: 'Backlog 页面中 CI/CD 等待、问题呈现与自动修复控制的高保真界面草图。',
      preview: './assets/roadmap-prd-cicd-01-waiting.png', entry: './roadmap-prd-cicd-auto-repair.html', source: './roadmap-prd-cicd-auto-repair/',
      provenance: [
        './assets/roadmap-prd-cicd-auto-repair.prompt/',
        './assets/roadmap-prd-cicd-01-waiting.prompt/',
        './assets/roadmap-prd-cicd-02-repairing.prompt/',
        './assets/roadmap-prd-cicd-03-rechecking.prompt/',
        './assets/roadmap-prd-cicd-04-passed.prompt/',
      ],
      relationships: [
        { id: 'prd-lifecycle-observability', label: '在同一 PRD 流程查看生命周期时间线与仓库统计' },
        { id: 'roadmap-controls-evidence', label: '查看 Backlog 控制、验收证据与 Autopilot 草图' },
      ],
    },
    {
      id: 'roadmap-controls-evidence', title: '单 PRD 控制与验收证据', project: 'keda', module: 'Backlog',
      form: 'image-state', version: 'v2.0', updatedAt: '2026-10-10', availability: 'available', validationLevel: '概念原型',
      primaryFlow: '在单 PRD 详情头部常驻「清单 / 影响树 / 证据」三个弱信号读数，进入验收证据标签后按计划条目分组浏览产出与未合并来源',
      description: '单 PRD 控制、验收证据与 Autopilot 草图。v2.0 把详情升级为交付进度信号：头部三读数（清单勾选、影响树 ~触达/可判定 ?无法判定、证据 已产出/计划）以弱信号口径呈现，确认无数据用 `-`、读取不可用单独披露；证据标签从平铺列表升级为按验证条目分组、标注「未合并」来源与「待产出」占位。运行中读数来自执行工作区（主仓库兜底）、归档为终态事实来源。三种关键状态（运行中 / 已归档 / 无计划降级）各有目标图。',
      preview: './assets/roadmap-prd-controls-evidence-autopilot.png', entry: './assets/roadmap-prd-controls-evidence-autopilot.png', source: './roadmap-prd-controls-evidence-autopilot/',
      provenance: [
        './assets/roadmap-prd-controls-evidence-autopilot.prompt/',
        './assets/roadmap-prd-controls-evidence-autopilot-progress-running.png',
        './assets/roadmap-prd-controls-evidence-autopilot-progress-archived.png',
        './assets/roadmap-prd-controls-evidence-autopilot-progress-degraded.png',
      ],
      relationships: [
        { id: 'roadmap-cicd-repair', label: '查看同一 Backlog 页面上的 CI/CD 状态与自动修复' },
        { id: 'prd-lifecycle-observability', label: '查看 PRD 执行时间线与统计' },
      ],
    },
    {
      id: 'lifecycle-agent-matrix', title: '工作流与执行器设置', project: 'keda', module: 'Console 设置', system: 'Keda Console',
      form: 'code-native', version: 'v3.4', updatedAt: '2026-12-10', availability: 'available', validationLevel: '交互原型',
      primaryFlow: '从两条工作流点击角色，在右侧抽屉查看继承来源或换绑模型预设，然后预览保存差异。',
      description: '沿用已有设置原型的全局与仓库作用域。代码交付展示修复和收尾回路，讨论与内容生成展示两个角色，独立问答另有入口。保存生成 TOML 差异预览。',
      preview: './assets/lifecycle-agent-matrix/workflow-concepts/current-drawer.png', entry: './lifecycle-agent-matrix.html?screen=lifecycle-settings', source: './lifecycle-agent-matrix/',
      provenance: ['./assets/lifecycle-agent-matrix/workflow-concepts/current-drawer.source.md', './assets/lifecycle-agent-matrix/workflow-concepts/variations/07.prompt.md'],
      relationships: [{ id: 'prd-lifecycle-observability', label: '从配置页转到 PRD 执行过程与仓库统计' }],
    },
    {
      id: 'live-concept-workbench', title: '构想工作台：对话与实时产物', project: 'keda', module: 'Idea Inbox / 构想阶段', system: 'Keda Console',
      form: 'image-state', version: 'v1.0', updatedAt: '2026-11-19', availability: 'available', validationLevel: '设计概念（ImageGen 静态图片）',
      primaryFlow: '用一条 kc 命令打开构想工作台，右侧对话、左侧产物随讨论演进；比较网页预览、概念关系图、结构化说明、故事板、多方向和版本轨迹六种呈现方向',
      description: '六张静态概念图探索想法尚未成形时的对话与可视化工作台。示例内容为虚构场景；图片不代表功能已实现，不连接模型、会话存储或预览服务。',
      preview: './live-concept-workbench/assets/01-live-web-preview.png', entry: './live-concept-workbench/index.html', source: './live-concept-workbench/prototype.md',
      provenance: [
        './live-concept-workbench/assets/01-live-web-preview.prompt.md',
        './live-concept-workbench/assets/02-concept-map.prompt.md',
        './live-concept-workbench/assets/03-concept-brief.prompt.md',
        './live-concept-workbench/assets/04-storyboard.prompt.md',
        './live-concept-workbench/assets/05-three-directions.prompt.md',
        './live-concept-workbench/assets/06-artifact-tabs-history.prompt.md',
      ],
      relationships: [
        { id: 'kc-terminal-agent-preview', label: 'CLI 入口与本机项目预览的概念参考' },
        { id: 'prd-lifecycle-observability', label: '复用 KedaCode Console 的应用外壳参考' },
      ],
    },
    {
      id: 'kc-terminal-agent-preview', title: 'KC 终端执行器与按需项目预览', project: 'keda', module: 'Developer Experience / CLI',
      form: 'image-state', version: 'v1.0', updatedAt: '2026-10-09', availability: 'available', validationLevel: '概念原型',
      primaryFlow: '输入 kc 启动设置中选定的 Codex / Claude 原生终端执行器；对话请求打开项目页面后，终端打印本机预览 URL',
      description: '基于 agentic entry PRD 的静态终端概念图：对话留在执行器原生 TUI，项目预览只按请求启动并把 loopback URL 返回给用户；没有 KC 网页聊天，也不自动打开浏览器。',
      preview: './assets/kc-terminal-agent-preview.png', entry: './assets/kc-terminal-agent-preview.png', source: './kc-agent-terminal-preview/',
      provenance: ['./assets/kc-terminal-agent-preview.prompt/'],
    },
  ];

  window.KEDA_PROTOTYPE_REGISTRY = Object.freeze(prototypeRegistry);
  if (!document.getElementById('prototype-list')) return;

  const formLabels = { 'image-state': '图片原型', 'code-native': '交互原型' };
  const availabilityLabels = { available: '可用', archived: '已归档' };
  const state = { query: '', project: 'all', module: 'all', system: 'all', form: 'all', availability: 'all', selectedId: prototypeRegistry[0].id };
  const elements = {
    list: document.querySelector('#prototype-list'), detail: document.querySelector('#prototype-detail'), empty: document.querySelector('#empty-state'),
    visibleCount: document.querySelector('#visible-count'), totalCount: document.querySelector('[data-total-count]'), search: document.querySelector('#prototype-search'),
    project: document.querySelector('#project-filter'), module: document.querySelector('#module-filter'), system: document.querySelector('#system-filter'), form: document.querySelector('#form-filter'),
    availability: document.querySelector('#availability-filter'), clear: document.querySelector('#clear-filters'), navItems: [...document.querySelectorAll('[data-nav-filter]')],
  };

  const escapeHtml = (value) => String(value).replace(/[&<>'"]/g, (character) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' })[character]);
  const uniqueValues = (key) => [...new Set(prototypeRegistry.map((prototype) => prototype[key]))].sort();
  const appendOptions = (select, values) => values.forEach((value) => select.add(new Option(value, value)));
  const matchesFilters = (prototype) => {
    const searchableText = `${prototype.title} ${prototype.description} ${prototype.project} ${prototype.module}`.toLowerCase();
    return (!state.query || searchableText.includes(state.query))
      && (state.project === 'all' || prototype.project === state.project)
      && (state.module === 'all' || prototype.module === state.module)
      && (state.system === 'all' || prototype.system === state.system)
      && (state.form === 'all' || prototype.form === state.form)
      && (state.availability === 'all' || prototype.availability === state.availability);
  };
  const previewMarkup = (prototype) => prototype.preview
    ? `<img class="catalog-thumb" src="${escapeHtml(prototype.preview)}" alt="${escapeHtml(prototype.title)}预览" />`
    : '<span class="catalog-thumb catalog-thumb-placeholder" aria-hidden="true">HTML</span>';

  const renderDetail = () => {
    const prototype = prototypeRegistry.find((candidate) => candidate.id === state.selectedId);
    if (!prototype) {
      elements.detail.innerHTML = '<div class="empty-state"><strong>请选择一个原型</strong><span>详情将在这里显示。</span></div>';
      return;
    }
    const canOpenPrototype = prototype.availability === 'available' && Boolean(prototype.entry);
    const largePreview = prototype.preview
      ? `<img src="${escapeHtml(prototype.preview)}" alt="${escapeHtml(prototype.title)}大图预览" />`
      : '<span class="detail-placeholder">Interactive HTML</span>';
    const relationshipMarkup = (prototype.relationships ?? []).map((relationship) => {
      const relatedPrototype = prototypeRegistry.find((candidate) => candidate.id === relationship.id);
      if (!relatedPrototype) return '';
      const canOpenRelated = relatedPrototype.availability === 'available' && Boolean(relatedPrototype.entry);
      return `<li>${canOpenRelated
        ? `<a href="${escapeHtml(relatedPrototype.entry)}" target="_blank" rel="noreferrer">${escapeHtml(relatedPrototype.title)} ↗</a>`
        : `<span class="related-unavailable">${escapeHtml(relatedPrototype.title)}（暂不可用）</span>`}<small>${escapeHtml(relationship.label)}</small></li>`;
    }).join('');
    const provenanceMarkup = (prototype.provenance ?? []).map((sidecarPath) => {
      const sidecarName = sidecarPath.endsWith('.md')
        ? sidecarPath.split('/').pop()
        : sidecarPath.replace(/\/$/, '').split('/').pop() + '.md';
      return `<a href="${escapeHtml(sidecarPath)}" target="_blank" rel="noreferrer">${escapeHtml(sidecarName)}</a>`;
    }).join('');
    elements.detail.innerHTML = `
      ${canOpenPrototype ? `<a class="detail-preview" href="${escapeHtml(prototype.entry)}" target="_blank" rel="noreferrer">${largePreview}</a>` : `<div class="detail-preview is-disabled">${largePreview}</div>`}
      <div class="detail-heading"><h2>${escapeHtml(prototype.title)}</h2><p>${escapeHtml(prototype.description)}</p></div>
      <dl class="detail-meta">
        <div><dt>所属项目</dt><dd>${escapeHtml(prototype.project)}</dd></div><div><dt>所属模块</dt><dd>${escapeHtml(prototype.module)}</dd></div>
        <div><dt>原型系统</dt><dd>${escapeHtml(prototype.system || '未归入共享外壳')}</dd></div>
        <div><dt>原型形式</dt><dd>${formLabels[prototype.form]}</dd></div><div><dt>验证层级</dt><dd>${escapeHtml(prototype.validationLevel)}</dd></div>
        <div><dt>主要流程</dt><dd>${escapeHtml(prototype.primaryFlow)}</dd></div><div><dt>版本</dt><dd>${escapeHtml(prototype.version)}</dd></div>
        <div><dt>更新时间</dt><dd>${escapeHtml(prototype.updatedAt)}</dd></div><div><dt>可用状态</dt><dd>${availabilityLabels[prototype.availability]}</dd></div>
      </dl>
      ${relationshipMarkup ? `<section class="detail-relationships" aria-labelledby="related-heading"><h3 id="related-heading">关联原型</h3><ul>${relationshipMarkup}</ul></section>` : ''}
      ${provenanceMarkup ? `<section class="detail-provenance" aria-label="图片来源记录"><span>图片来源记录</span><div>${provenanceMarkup}</div></section>` : ''}
      <div class="detail-actions"><a class="detail-action is-secondary" href="${escapeHtml(prototype.source)}" target="_blank" rel="noreferrer">查看说明</a>${canOpenPrototype ? `<a class="detail-action" href="${escapeHtml(prototype.entry)}" target="_blank" rel="noreferrer">打开原型</a>` : '<span class="detail-action is-disabled" aria-disabled="true">暂不可用</span>'}</div>`;
  };

  const renderList = () => {
    const visiblePrototypes = prototypeRegistry.filter(matchesFilters);
    if (!visiblePrototypes.some((prototype) => prototype.id === state.selectedId)) state.selectedId = visiblePrototypes[0]?.id ?? '';
    elements.visibleCount.textContent = String(visiblePrototypes.length);
    elements.empty.hidden = visiblePrototypes.length > 0;
    elements.list.innerHTML = visiblePrototypes.map((prototype) => `
      <tr class="catalog-row${prototype.id === state.selectedId ? ' is-selected' : ''}" data-prototype-id="${prototype.id}" tabindex="0" aria-selected="${prototype.id === state.selectedId}" aria-label="选择${escapeHtml(prototype.title)}并查看详情">
        <td>${prototype.availability === 'available' && prototype.entry ? `<a class="catalog-preview-link" href="${escapeHtml(prototype.entry)}" target="_blank" rel="noreferrer" aria-label="打开${escapeHtml(prototype.title)}">${previewMarkup(prototype)}</a>` : `<span class="catalog-preview-link is-disabled">${previewMarkup(prototype)}</span>`}</td>
        <td>${prototype.availability === 'available' && prototype.entry ? `<a class="catalog-title-link" href="${escapeHtml(prototype.entry)}" target="_blank" rel="noreferrer">${escapeHtml(prototype.title)}</a>` : `<span class="catalog-title-link is-disabled">${escapeHtml(prototype.title)}</span>`}</td>
        <td>${escapeHtml(prototype.project)}</td><td>${escapeHtml(prototype.module)}</td><td><span class="type-pill">${formLabels[prototype.form]}</span></td>
        <td>${escapeHtml(prototype.version)}</td><td>${escapeHtml(prototype.updatedAt)}</td>
        <td><span class="availability-pill${prototype.availability === 'archived' ? ' is-archived' : ''}">● ${availabilityLabels[prototype.availability]}</span></td>
      </tr>`).join('');
    renderDetail();
  };

  const resetFilters = () => {
    Object.assign(state, { query: '', project: 'all', module: 'all', system: 'all', form: 'all', availability: 'all' });
    elements.search.value = '';
    [elements.project, elements.module, elements.system, elements.form, elements.availability].forEach((select) => { select.value = 'all'; });
    elements.navItems.forEach((button) => button.classList.toggle('is-active', button.dataset.navFilter === 'all'));
    renderList();
  };

  const selectPrototypeRow = (prototypeRow) => {
    state.selectedId = prototypeRow.dataset.prototypeId;
    renderList();
    [...elements.list.querySelectorAll('[data-prototype-id]')]
      .find((candidateRow) => candidateRow.dataset.prototypeId === state.selectedId)
      ?.focus();
  };

  appendOptions(elements.project, uniqueValues('project'));
  appendOptions(elements.module, uniqueValues('module'));
  appendOptions(elements.system, uniqueValues('system').filter(Boolean));
  elements.totalCount.textContent = String(prototypeRegistry.length);
  elements.search.addEventListener('input', (event) => { state.query = event.target.value.trim().toLowerCase(); renderList(); });
  [['project', elements.project], ['module', elements.module], ['system', elements.system], ['form', elements.form], ['availability', elements.availability]].forEach(([key, select]) => {
    select.addEventListener('change', (event) => { state[key] = event.target.value; renderList(); });
  });
  elements.clear.addEventListener('click', resetFilters);
  elements.list.addEventListener('click', (event) => {
    if (event.target.closest('a, button')) return;
    const selectedRow = event.target.closest('[data-prototype-id]');
    if (!selectedRow) return;
    selectPrototypeRow(selectedRow);
  });
  elements.list.addEventListener('keydown', (event) => {
    if (!['Enter', ' '].includes(event.key) || event.target.closest('a, button')) return;
    const selectedRow = event.target.closest('[data-prototype-id]');
    if (!selectedRow) return;
    event.preventDefault();
    selectPrototypeRow(selectedRow);
  });
  elements.navItems.forEach((button) => button.addEventListener('click', () => {
    const filter = button.dataset.navFilter;
    state.form = ['image-state', 'code-native'].includes(filter) ? filter : 'all';
    state.availability = filter === 'available' ? 'available' : 'all';
    elements.form.value = state.form;
    elements.availability.value = state.availability;
    elements.navItems.forEach((candidate) => candidate.classList.toggle('is-active', candidate === button));
    renderList();
  }));
  renderList();
})();
