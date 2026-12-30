if (!legacy) {
  const root = document.querySelector(".main");
  const style = document.createElement("link");
  style.rel = "stylesheet";
  style.href = "./assets/recovery.css";
  document.head.append(style);
  document.querySelector(".account").textContent = "演示仓库";
  document.querySelector(".drawer").remove();
  document.querySelector(".shade").remove();
  root.innerHTML = `
    <h1>值守看板</h1>
    <div class="controls">
      <strong>demo</strong>
      <select aria-label="按处置方式筛选"><option value="">全部任务</option><option>可接续</option><option>需核对</option><option>需决策</option><option>等待中</option></select>
      <input type="search" placeholder="搜索任务或编号" aria-label="搜索任务">
      <button class="primary" id="batch">预览恢复</button>
    </div>
    <p class="sub">点击标题查看处置建议，点击行内其他区域查看详情。仅演示当前筛选范围。</p>
    <section class="queue" aria-label="任务列表">
      <div class="grid headings"><span>当前状态</span><span>任务与卡点</span><span>上次结果</span><span>下一步</span></div>
      <div id="jobs"></div>
    </section>
    <p class="hint">示意数据 · 仅模拟接续，不访问真实仓库或执行器。</p>
    <dialog aria-labelledby="panel-title"></dialog>`;
  const jobs = [
    [41, "失败", "补齐工作流取证", "检查通过，取证进程中断", "取证失败", "可接续", "仅补本地取证", "检查通过，保留原草稿。完成取证后仍需独立验证。"],
    [42, "失败", "核对任务配置", "依赖已就绪，本地检查未完成", "检查失败", "可接续", "仅补本地检查", "保留已完成的实现。检查结束后等待下一步授权。"],
    [43, "阻塞", "同步交付说明", "远端评论可能已发送，回执丢失", "发布中断", "需核对", "维护者核对评论", "先查原评论是否存在，未能确认前禁止重发。"],
    [44, "阻塞", "修复目标偏离", "监督返工已用完两次", "实现成功", "需决策", "维护者审阅反例", "仍有两条反例。请决定是否另行授权返工，现有额度为零。"],
    [45, "等待", "接续上游工作流", "上游分支尚未创建拉取请求", "尚未运行", "等待中", "等待上游就绪", "上游出现符合条件的拉取请求后重新核对，无需手动重跑。"]
  ].map(([id, status, title, reason, history, group, next, note]) =>
    ({id, status, title, reason, history, group, next, note}));
  const panel = root.querySelector("dialog");
  const batch = root.querySelector("#batch");
  const filter = root.querySelector("select");
  const search = root.querySelector("input");
  const list = root.querySelector("#jobs");
  const receipts = new Map();
  const eligible = job => job.group === "可接续" && !receipts.has(job.id);
  const visible = () => jobs.filter(job =>
    (!filter.value || filter.value === (receipts.has(job.id) ? "等待中" : job.group))
    && (job.id + job.title + job.reason).includes(search.value.trim()));
  let focusOrigin;
  let pending;
  function renderList() {
    list.replaceChildren();
    batch.disabled = !visible().length;
    for (const job of visible()) {
      const receipt = receipts.get(job.id);
      const row = document.createElement("div");
      row.className = "grid job";
      row.innerHTML = `<button class="hit" aria-label="查看 #${job.id} 详情"></button>
        <span class="badge ${!receipt && job.status === "失败" ? "red" : ""}">${receipt || job.status}</span>
        <div><button class="title">#${job.id}　${job.title}</button><small>${receipt ? receipt === "已受理" ? "等待执行回执，尚未完成" : "人工处理中，自动接续已停止" : job.reason}</small></div>
        <span>${job.history}<small>${job.id === 45 ? "—" : "示例提交 a37c"+job.id}</small></span>
        <div><strong>${receipt ? "等待中" : job.group}</strong><small>${receipt ? "等新进度" : job.next}</small></div>`;
      row.querySelector(".hit").onclick = () => show([job], "任务详情");
      row.querySelector(".title").onclick = () => show([job], "处置建议");
      list.append(row);
    }
    if (!visible().length) list.textContent = "当前筛选没有匹配任务。";
  }
  function show(scope, label) {
    focusOrigin = document.activeElement;
    const safe = scope.filter(eligible);
    const multi = scope.length > 1;
    const selection = new Set();
    panel.innerHTML = `<header><h2 id="panel-title">${label}</h2><button aria-label="关闭">✕</button></header>
      <p>demo · ${scope.length} 项　可接续 ${safe.length} 项</p>
      <div class="choices"></div><footer></footer>`;
    const footer = panel.querySelector("footer");
    const choices = panel.querySelector(".choices");
    panel.querySelector("header button").onclick = () => panel.close();
    for (const job of scope) {
      const card = document.createElement("article");
      const receipt = receipts.get(job.id);
      card.innerHTML = `<label>${eligible(job) ? '<input type="checkbox">' : ""}#${job.id}　${job.title}</label>
        <b>${receipt || job.group} · ${receipt ? "等新进度" : job.next}</b>
        <p>${job.history} · ${job.id === 45 ? "无提交" : "示例提交 a37c"+job.id}</p>
        <p>${receipt ? "本轮不再重复派发。" : job.reason + "。" + job.note}</p>`;
      choices.append(card);
      const box = card.querySelector("input");
      if (box) box.onchange = () => {
        if (box.checked) selection.add(job.id);
        else selection.delete(job.id);
        confirm.disabled = !selection.size;
        confirm.textContent = "确认接续 " + selection.size + " 项";
      };
    }
    footer.innerHTML = safe.length ? `<p>只运行已授权的本地步骤，占用本机执行槽。可能更新远端认领和租约。无模型费用，不改源码、不发布。</p>
      ${multi && safe.some(job=>job.id===42) ? '<label class="simulation"><input type="checkbox" id="race"> 演示确认前 #42 被他人接管</label>' : ""}
      <button class="primary" disabled>确认接续 0 项</button>` : "<p>没有可安全接续的任务。</p>";
    const confirm = footer.querySelector("button");
    if (confirm) confirm.onclick = () => {
      const race = footer.querySelector("#race")?.checked;
      panel.querySelectorAll("input,button").forEach(control => control.disabled = true);
      confirm.textContent = "正在复核执行权…";
      pending = setTimeout(() => {
        const result = [];
        for (const job of scope) {
          let reason = receipts.get(job.id) || (eligible(job) ? "未选择" : job.group + " · " + job.next);
          if (selection.has(job.id)) {
            reason = race && job.id === 42 ? "已被接管" : "已受理";
            receipts.set(job.id, reason);
          }
          result.push(`<article><strong>#${job.id}　${job.title}</strong><b>${reason}</b></article>`);
        }
        choices.innerHTML = result.join("");
        panel.querySelector("h2").textContent = "恢复结果";
        panel.querySelector("header button").disabled = false;
        panel.querySelector("header + p").textContent = "已受理 " + [...selection].filter(id=>receipts.get(id)==="已受理").length + " 项，等待实际执行结果。";
        footer.innerHTML = '<button class="primary">返回看板</button>';
        footer.querySelector("button").onclick = () => panel.close();
        footer.querySelector("button").focus();
        renderList();
      }, 360);
    };
    panel.showModal();
  }
  panel.onclose = () => (focusOrigin?.isConnected ? focusOrigin : batch).focus();
  panel.oncancel = event => { if (panel.querySelector("header button").disabled) event.preventDefault(); };
  panel.onclick = event => {
    if (event.target === panel && event.clientX < panel.getBoundingClientRect().left && !panel.querySelector("header button").disabled) panel.close();
  };
  filter.onchange = search.oninput = renderList;
  batch.onclick = () => show(visible(), "预览恢复");
  document.addEventListener("prototype:reset", () => {
    clearTimeout(pending);
    panel.close();
    receipts.clear();
    filter.value = search.value = "";
    renderList();
  });
  renderList();
}
