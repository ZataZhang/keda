/** 在同一个 Console 外壳中切换到自定义工作流。所有操作只改内存样例。 */
window.mountWorkflowGoal = function mountWorkflowGoal() {
  const slot = document.querySelector('[data-prototype-page-slot]');
  const scene = document.getElementById('scenario');
  const demo = document.createElement('section');
  demo.id = 'goal-demo';
  demo.hidden = true;
  slot.append(demo);
  demo.innerHTML = `
    <div class="row">
      <div><small>工作流　/　示例仓库　/　自定义</small><h1>每周工作总结</h1></div>
      <div class="actions"><span class="pill" id="revision">版本 12</span><span class="pill attention">交互原型 · 模拟数据</span></div>
    </div>
    <nav class="bar" aria-label="查看内容">
      <button id="configure" aria-pressed="true">流程定义</button>
      <button id="monitor" aria-pressed="false">运行记录</button>
    </nav>
    <div id="editor" class="grid">
      <section class="panel stack">
        <div class="row"><h2>工作流</h2><small>3 个节点</small></div>
        <div class="graph">
          <div class="node"><h3>01　收集合并记录</h3><small>工具 · 读取本周变更</small></div>
          <div class="connector">读取成功</div>
          <div class="loop-frame"><small>Loop · writing-review · 最多 2 轮</small>
            <div class="node selected"><div class="row"><h3>02　撰写周报</h3><span class="pill" id="engine"></span></div><small id="node-info"></small></div>
            <div class="connector">交付成功</div>
            <div class="node"><h3>03　核对发布状态</h3><small>独立检查 · 逐条比对来源</small></div>
            <div class="connector rework">缺件 ↩ 返工撰写</div>
          </div>
        </div>
        <small>节点内可以多轮工作。仅在交付检查通过后进入下一步。</small>
      </section>
      <form id="settings" class="panel form">
        <div class="row"><h2>撰写周报</h2><span class="pill">Agent 节点</span></div>
        <div class="split">
          <label>执行器<select name="provider"><option>Codex</option><option>Claude Code</option><option>未验证的执行器</option></select></label>
          <label>执行方式<select name="strategy"><option value="single">单次执行</option><option value="auto" selected>Goal · 自动选择</option><option value="native">Goal · 仅原生</option><option value="managed">Goal · 仅托管</option></select></label>
        </div>
        <p class="notice" id="capability" role="status"></p>
        <div class="form" id="goal-fields">
          <label>完成目标<textarea name="objective" required maxlength="8000" rows="2">核对本周合并记录，补全缺失日报，区分已合并和已部署。</textarea></label>
          <label>交付文件<input name="file" required value="reports/weekly.md"><small>必须新建或修改内容，文件不能为空。</small></label>
          <div class="split"><label>最多轮数<input name="turns" type="number" min="1" max="20" required value="4"></label><label>目标 Token 预算<input name="tokens" type="number" min="1" max="1000000" required value="90000"></label></div>
        </div>
        <div class="rule row"><small>仅影响后续运行</small><div class="actions"><button type="button" id="other-save">另一窗口先保存</button><button type="button" id="reload">还原</button><button class="primary" id="save">保存配置</button></div></div>
        <p role="status" id="save-result"></p>
        <section id="conflict" class="notice" hidden><strong>409 · 版本冲突，草稿未覆盖</strong><p id="latest-revision"></p><pre id="latest-node"></pre><button type="button" id="adopt-latest">保留草稿并采用最新版本</button></section>
      </form>
    </div>
    <section id="records" hidden></section>
    <dialog id="confirm-action" class="panel" aria-labelledby="cancel-heading"><h2 id="cancel-heading">取消本次运行？</h2>
      <p style="margin:16px 0">将停止后续工作，保留已经写入的文件。</p>
      <form method="dialog" class="actions"><button value="back" autofocus>返回</button><button class="primary" value="cancel">确认取消</button></form>
    </dialog>`;
  const find = (id) => demo.querySelector('#' + id);
  const form = find('settings');
  const fields = form.elements;
  const read = () => Object.fromEntries(new FormData(form));
  const initial = read();
  let saved = initial;
  let revision = 12;
  let loadedRevision = 12;
  let controlPending = false;
  let run;
  const strategies = { native: '原生 Goal', managed: '托管 Goal', single: '单次执行', unavailable: '不可用' };

  function resolveMode({provider, strategy}) {
    if (strategy === 'single') return 'single';
    if (provider === '未验证的执行器' || strategy === 'native') return 'unavailable';
    return 'managed';
  }

  function preview() {
    const mode = resolveMode(read());
    const single = mode === 'single';
    find('goal-fields').hidden = single;
    find('goal-fields').querySelectorAll('input,textarea').forEach((field) => { field.disabled = single; });
    find('save').disabled = mode === 'unavailable';
    find('engine').textContent = strategies[mode];
    find('node-info').textContent = fields.provider.value + (single ? '' : ' · 最多 ' + fields.turns.value + ' 轮');
    find('capability').textContent = {
      native: '原生 Goal · 由 Codex 继续工作，KedaCode 核对文件。',
      managed: '托管 Goal · 示例假设原会话续传已验证。每轮结束后检查缺口，再决定是否续传。',
      single: '只调用一次。不会自动续传或追加轮次。',
      unavailable: '当前入口没有验证所需能力。请选择其他执行器或明确改为单次执行。',
    }[mode];
    find('capability').classList.toggle('error', mode === 'unavailable');
    find('save-result').textContent = '';
  }

  function load() {
    for (const [key, value] of Object.entries({...initial, ...saved})) fields.namedItem(key).value = value;
    loadedRevision = revision;
    find('conflict').hidden = true;
    find('revision').textContent = '版本 ' + revision;
    preview();
  }

  function selectTab(records) {
    find('editor').hidden = records;
    find('records').hidden = !records;
    find('configure').setAttribute('aria-pressed',String(!records));
    find('monitor').setAttribute('aria-pressed',String(records));
    if (records) renderRun();
  }

  function start() {
    run = { revision, config: {...saved}, mode: resolveMode(saved), state: 'running', events: ['只报告了整理计划，尚未生成文件。'] };
    if (run.mode === 'single') run.state = 'single';
    else if (+saved.tokens <= 12000) run.state = 'budget';
    else if (+saved.turns === 1) run.state = 'limit';
  }

  function renderRun() {
    if (!run) start();
    const active = run.state === 'running';
    const paused = run.state === 'paused';
    const names = {running:'执行中',paused:'已暂停',success:'已交付',cancelled:'已取消',unknown:'待核对',single:'单次执行已结束',limit:'已达轮数上限',budget:'预算耗尽'};
    const reasons = {
      running:'尚缺交付文件，继续同一会话。',paused:'暂停期间不启动新轮次。',success:'文件非空且内容已更新，可以进入下游独立核对。',
      cancelled:'已停止，不再追加工作。',unknown:'写入后连接中断。先核对工作树和会话，暂不重放。',single:'首轮只报告进度，未产生文件。',
      limit:'剩余轮数为零，未进入下游。',budget:'本轮已达到目标预算，不再追加工作。',
    };
    const done = run.state === 'success';
    const frozen = run.config;
    find('records').innerHTML = `<div class="grid">
      <div class="panel stack">
        <div class="row"><h2>撰写周报</h2><span class="pill ${done?'positive':'attention'}">${controlPending ? '暂停请求中' : names[run.state]}</span></div>
        <small>运行快照 · 版本 ${run.revision} · ${frozen.provider} · ${strategies[run.mode]}</small>
        <p id="snapshot"></p>
        <div class="split counters">
          <div><small>分组轮数</small><div class="metric">1 / 2</div></div>
          <div><small>节点激活</small><div class="metric">1 次</div></div>
          <div><small>节点内轮次</small><div class="metric">${run.events.length} / ${frozen.turns || 1}</div></div>
        </div>
        <div><small>目标 Token</small><div class="metric">${frozen.tokens ? (done ? '15,447' : '12,000')+' / '+Number(frozen.tokens).toLocaleString('en-US') : '—'}</div></div>
        <div class="rule"><small>交付文件</small><p id="file-status"></p></div>
        <div class="notice" role="status">${controlPending ? '控制意图已登记，等待真实回执；尚不能显示已暂停。' : reasons[run.state]}</div>
        ${run.fork ? `<div class="notice">只读分叉已创建 · ${run.fork} · 原运行仍保持暂停。</div>` : ''}
        <div class="actions">
          ${active && !controlPending ? '<button id="pause">请求暂停</button>' : ''}
          ${controlPending ? '<button disabled>暂停请求中…</button>' : ''}
          ${paused ? '<button id="resume" class="primary">确认后继续</button><button id="fork">只读分叉</button>' : ''}
          ${active || paused ? '<button id="cancel">取消运行</button>' : '<button id="restart">重置演示</button>'}
        </div>
      </div>
      <div class="panel stack">
        <div class="row"><h2>执行记录</h2><span class="pill">第 1 次激活</span></div>
        <ol class="log"></ol>
        <div class="actions">${active ? '<button id="finish" class="primary">演示下一轮完成</button><button id="disconnect">演示写入后断连</button>' : ''}
        <button id="back">查看配置</button></div>
        <small>演示只模拟回执。保存的新配置不会改变这次运行。</small>
      </div></div>`;
    find('snapshot').textContent = frozen.objective || '单次执行';
    find('file-status').textContent = frozen.file ? frozen.file + (done ? ' · 已核对' : run.state==='unknown' ? ' · 结果未知' : ' · 尚未交付') : '未声明';
    const log = demo.querySelector('.log');
    for (const [index, event] of run.events.entries()) {
      const row = document.createElement('li');
      row.innerHTML = '<h3>第 ' + (index+1) + ' 轮</h3><p></p>';
      row.lastChild.textContent = event;
      log.append(row);
    }
  }
  form.addEventListener('input',preview);
  find('reload').onclick = load;
  find('other-save').onclick = () => {
    saved = {...read(), objective: 'B 窗口先保存的新版本'};
    revision++;
    find('revision').textContent = '版本 ' + revision;
    find('save-result').textContent = '另一窗口已保存版本 ' + revision + '，本窗口仍保留原草稿。';
  };
  find('adopt-latest').onclick = () => {
    loadedRevision = revision;
    find('conflict').hidden = true;
    find('save-result').textContent = '已采用最新 revision；草稿字段保持不变。';
  };
  form.onsubmit = (event) => {
    event.preventDefault();
    const values = read();
    const notice = find('save-result');
    if (values.file !== undefined && (!values.objective.trim() || !values.file.trim() || /(^\/|[\\:]|(^|\/)\.\.(\/|$))/.test(values.file))) {
      notice.textContent = '填写目标和仓库内的相对文件路径。';
      return;
    }
    if (resolveMode(values) === 'unavailable') return;
    if (loadedRevision !== revision) {
      find('latest-revision').textContent = '服务端最新版本 ' + revision + '，当前草稿基于版本 ' + loadedRevision + '。';
      find('latest-node').textContent = JSON.stringify(saved, null, 2);
      find('conflict').hidden = false;
      notice.textContent = '保存被拒绝，未覆盖任何字段。';
      return;
    }
    saved = values;
    revision++;
    load();
    notice.textContent = '已保存到示例版本 ' + revision + '。打开运行记录查看快照。';
  };
  find('configure').onclick = () => selectTab(false);
  find('monitor').onclick = () => selectTab(true);
  find('records').onclick = (event) => {
    switch (event.target.id) {
      case 'pause':
        controlPending = true;
        renderRun();
        setTimeout(() => { controlPending = false; run.state = 'paused'; renderRun(); }, 650);
        return;
      case 'resume': run.state = 'running'; break;
      case 'fork': run.fork = 'thread-child-readonly'; break;
      case 'cancel': find('confirm-action').showModal(); return;
      case 'restart': start(); break;
      case 'disconnect': run.state = 'unknown'; run.events.push('已发出写入请求，结果尚未确认。'); break;
      case 'finish': run.state = 'success'; run.events.push('补查合并记录并写入交付文件。'); break;
      case 'back': selectTab(false); return;
      default: return;
    }
    renderRun();
  };
  find('confirm-action').onclose = () => {
    if (find('confirm-action').returnValue === 'cancel') {
      run.state = 'cancelled';
      renderRun();
    }
    find('confirm-action').returnValue = '';
  };
  function activate() {
    const visible = scene.value === 'goal';
    slot.classList.toggle('show-goal',visible);
    demo.hidden = !visible;
    if (visible) {
      saved = initial;
      revision = 12;
      controlPending = false;
      run = null;
      load();
      selectTab(false);
    }
  }
  scene.addEventListener('change',activate);
  document.addEventListener('prototype:reset', () => {
    if (location.hash === '#goal') scene.value = 'goal';
    activate();
  });
  if (location.hash === '#goal') scene.value = 'goal';
  activate();
};
