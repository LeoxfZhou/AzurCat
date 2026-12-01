(() => {
  const call = async (action, payload={}) => {
    if(!(appState?.token || state?.token)) {
      const response=await fetch('/api/app/snapshot');
      if(!response.ok)throw new Error('无法读取本地会话，请刷新页面');
      appState=await response.json();
    }
    return requestJson('/api/local-sync/'+action,{payload:JSON.stringify(payload)});
  };
  let previewId=null, poll=null;
  let exporting=false;
  const updateExportButton=()=>{
    $('#inventory-export').disabled=exporting||!($('#export-inventory').checked||$('#export-fleets').checked);
  };
  $('#export-inventory').onchange=$('#export-fleets').onchange=updateExportButton;
  updateExportButton();
  $('#inventory-export').onclick=async()=>{
    const includeInventory=$('#export-inventory').checked,includeFleets=$('#export-fleets').checked;
    if(exporting||!(includeInventory||includeFleets))return;
    exporting=true;updateExportButton();
    $('#export-inventory').disabled=$('#export-fleets').disabled=true;
    try {
      if(includeFleets)await window.prepareFleetExport();
      const result=await call('inventory-export',{directory:$('#export-directory').value.trim(),includeInventory,includeFleets});
      $('#inventory-export-status').textContent=`已导出${includeInventory?` ${result.count} 只指挥猫`:''}${includeFleets?` ${result.planCount} 个编队方案及保存推荐`:''}：${result.directory}。文件：${result.files.join('、')}。`;
    }catch(error){$('#inventory-export-status').textContent=error.message;}
    finally{exporting=false;$('#export-inventory').disabled=$('#export-fleets').disabled=false;updateExportButton();}
  };
  $('#fleet-import-file').onchange=()=>{previewId=null;$('#fleet-import-apply').disabled=true;};
  $('#fleet-import-preview').onclick=async()=>{
    previewId=null;$('#fleet-import-apply').disabled=true;
    const file=$('#fleet-import-file').files[0];if(!file)return;
    try {
      if(file.size>1024*1024)throw new Error('编队文件超过 1 MB');
      const result=await call('import-preview',{transfer:JSON.parse(await file.text())});
      previewId=result.previewId;
      $('#fleet-import-status').textContent=`将应用 ${result.plans} 个方案；新增 ${result.added.length}，替换 ${result.updated.length}，移除 ${result.removed.length}。\n过期推荐：${result.stale.join('、')||'无'}。\nWindows 库存保持不变。\n${result.catalogWarning||''}`;
      $('#fleet-import-apply').disabled=false;
    }catch(error){$('#fleet-import-status').textContent=error.message;}
  };
  $('#fleet-import-apply').onclick=async()=>{
    if(!previewId||!confirm($('#fleet-import-status').textContent+'\n确认导入？'))return;
    $('#fleet-import-apply').disabled=true;
    try {const result=await call('import-apply',{previewId});previewId=null;
      $('#fleet-import-status').textContent='导入完成；原编队备份：'+result.backup;
      await window.loadFleetPlans?.(true);
    }catch(error){$('#fleet-import-status').textContent=error.message;}
  };
  async function status() {
    try {
      const r=await call('catalog-status');
      $('#catalog-status').textContent=`当前图鉴：${r.currentCatalogDate||'未知'}\n`+(r.status==='running'?(r.progress||'正在从 Wiki 下载并校验舰娘与头像…'):r.status==='ready'?`预览：新增 ${r.added.length}，变化 ${r.changed.length}，移除 ${r.removed.length}；缺少头像 ${r.missingPortraits.length}。\n新增：${r.added.join('、')||'无'}\n变化：${r.changed.join('、')||'无'}\n移除：${r.removed.join('、')||'无'}\n缺图：${r.missingPortraits.join('、')||'无'}`:r.status==='failed'?'更新失败，旧数据保留：'+r.error:'可直接从 Wiki 更新，不依赖 Mac。');
      $('#catalog-apply').disabled=r.status!=='ready';$('#catalog-refresh').disabled=r.status==='running';
      if(r.status==='running')poll=setTimeout(status,2000);
    }catch(error){$('#catalog-status').textContent=error.message;$('#catalog-refresh').disabled=false;}
  }
  $('#catalog-refresh').onclick=async()=>{clearTimeout(poll);$('#catalog-refresh').disabled=true;
    try {await call('catalog-start');await status();}catch(error){$('#catalog-status').textContent=error.message;$('#catalog-refresh').disabled=false;}
  };
  $('#catalog-apply').onclick=async()=>{
    if(!confirm('应用这次 Wiki 图鉴更新？现有编队保留，受影响推荐会提示重新推荐。'))return;
    $('#catalog-apply').disabled=true;
    try{await call('catalog-apply');await window.loadFleetPlans?.(true);await status();}
    catch(error){$('#catalog-status').textContent=error.message;}
  };
  document.querySelector('[data-view="settings"]').addEventListener('click',()=>{clearTimeout(poll);void status();});
})();

(() => {
  const base = '/api/web-sync';
  const form = $('#web-sync-form');
  const feedback = $('#web-sync-feedback');
  const status = $('#web-sync-status');
  const dialog = $('#web-sync-dialog');
  let ready = false;
  let busy = null;
  let reading = false;
  let revision = 0;
  let saved = null;
  let manualPending = false;
  let guard = null;
  let confirmation = null;

  function readSettings() {
    return {
      server_url: $('#web-sync-url').value.trim(),
      token: $('#web-sync-token').value,
      auto_sync_after_scan: $('#web-sync-after-scan').checked,
      auto_sync_after_train: $('#web-sync-after-train').checked
    };
  }

  function hasDraft() {
    const draft = readSettings();
    return saved && (draft.token || Object.keys(saved).some(key => draft[key] !== saved[key]));
  }

  const labels = {status:'测试连接', full:'库存同步', cultivation:'培养记录同步', force:'强制同步'};
  const triggerLabel = trigger => trigger === 'automatic' ? '自动' : '手动';
  const atTime = value => value ? ' · ' + new Date(value).toLocaleString() : '';
  const describe = result => (result.trigger ? triggerLabel(result.trigger) + ' · ' : '') +
    result.message + atTime(result.time);

  function show(result, settings = false) {
    if (settings) {
      saved = {
        server_url: result.server_url,
        auto_sync_after_scan: result.auto_sync_after_scan,
        auto_sync_after_train: result.auto_sync_after_train
      };
      $('#web-sync-url').value = saved.server_url;
      $('#web-sync-after-scan').checked = saved.auto_sync_after_scan;
      $('#web-sync-after-train').checked = saved.auto_sync_after_train;
      $('#web-sync-token-mask').textContent = result.token_mask || '未设置';
    }
    const last = result.status;
    const connection = $('#web-sync-connection');
    const connected = result.connection;
    if (connected) {
      connection.className = 'badge';
      connection.textContent = connected.message + atTime(connected.time);
      connection.dataset.state = connected.state;
    } else {
      connection.className = 'note hidden';
      connection.textContent = '';
    }
    status.textContent = last ? describe(last) : '尚未同步';
    status.dataset.state = last?.state || 'idle';
    const other = last?.trigger && result.results?.[last.trigger === 'manual' ? 'automatic' : 'manual'];
    $('#web-sync-other-result').textContent = other ? describe(other) : '';
    const activity = result.activity || [];
    manualPending = activity.some(item => item.trigger === 'manual');
    const ordered = activity.map(item =>
      `${triggerLabel(item.trigger)}${labels[item.action]} · ${item.state === 'running' ? '进行中' : '排队中'}`);
    $('#web-sync-activity').textContent = ordered.length ? ordered.slice(0, 3).join(' / ') +
      (ordered.length > 3 ? ` / 另有 ${ordered.length - 3} 项` : '') : '';
    guard = result.guard;
    $('#web-sync-guard').classList.toggle('hidden', !guard);
    if (guard) {
      $('#web-sync-guard-summary').textContent =
        `Web 防误删保护已拦截。云端原有 ${guard.previousCount} 只，本次上传 ${guard.incomingCount} 只，将减少 ${guard.droppedCount} 只。`;
    }
    if (dialog.open && guard?.id !== confirmation) {
      dialog.close();
      feedback.textContent = '这次防误删确认已失效，请核对当前同步结果。';
    }
  }

  function updateControls() {
    $('#web-sync-save').disabled = !ready || Boolean(busy);
    const unavailable = !ready || Boolean(busy) || manualPending || Boolean(hasDraft());
    for (const action of ['test', 'push', 'review', 'force']) {
      $('#web-sync-' + action).disabled = unavailable;
    }
    for (const id of ['url', 'token', 'after-scan', 'after-train']) {
      $('#web-sync-' + id).disabled = !ready || busy === 'settings';
    }
    $('#web-sync-draft').textContent = hasDraft() ? '设置有未保存的改动。请保存后再测试连接或同步。' : '';
  }

  async function refresh() {
    if (reading || !appState || !$('#settings').classList.contains('active')) return;
    reading = true;
    const requestRevision = revision;
    try {
      const result = await automationRequest(base, undefined, {signal: AbortSignal.timeout(5000)});
      if (requestRevision !== revision || busy === 'settings') return;
      show(result, !ready);
      if (!ready) feedback.textContent = '';
      ready = true;
      updateControls();
    } catch (error) {
      if (!busy && !ready) feedback.textContent = error.message;
    } finally {
      reading = false;
    }
  }

  async function submit(action, payload = {}) {
    if (!ready || busy || (action !== 'settings' && (manualPending || hasDraft()))) return;
    busy = action;
    revision++;
    updateControls();
    feedback.textContent = action === 'settings' ? '正在保存设置…' : '正在请求 Web 服务…';
    try {
      const result = await automationRequest(base + '/' + action, payload, {signal: AbortSignal.timeout(30000)});
      if (action === 'settings') $('#web-sync-token').value = '';
      show(result, action === 'settings');
      feedback.textContent = action === 'settings' ? '设置已保存' : '';
    } catch (error) {
      feedback.textContent = error.name === 'TimeoutError'
        ? '等待结果超时。状态会自动刷新，请确认结果后再操作。'
        : error.message;
    } finally {
      revision++;
      busy = null;
      updateControls();
      void refresh();
    }
  }

  form.addEventListener('input', updateControls);
  form.addEventListener('submit', event => {
    event.preventDefault();
    submit('settings', readSettings());
  });
  $('#web-sync-test').onclick = () => submit('test');
  $('#web-sync-push').onclick = () => submit('push');
  $('#web-sync-review').onclick = () => {
    if (!guard || busy || manualPending || hasDraft()) return;
    confirmation = guard.id;
    $('#web-sync-dialog-summary').textContent = $('#web-sync-guard-summary').textContent;
    dialog.showModal();
  };
  $('#web-sync-force').onclick = () => {
    dialog.close();
    submit('force', {confirmation});
  };
  document.querySelector('#cat-nav [data-view="settings"]').addEventListener('click', refresh);
  updateControls();
  setInterval(refresh, 3000);
})();
