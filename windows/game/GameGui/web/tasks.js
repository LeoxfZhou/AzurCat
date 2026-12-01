/* The board describes the current one-shot queue; it does not invent timers. */
function taskDashboardModel(job={},journal={},enabled=[],available=[]) {
  const busy=job.status==='running', queue=journal.queue||[];
  const done=Math.min(queue.length,Math.max(0,Number(job.kind==='tasks'?job.done:journal.done)||0));
  const active=busy&&job.kind==='tasks';
  const index=active&&job.current?queue.indexOf(job.current):-1;
  const running=busy?[job.kind==='tasks'?(job.current||'preparing'):(job.kind||'preparing')]:[];
  const queued=active?queue.slice(index>=0?index+1:done):[];
  const waiting=active?[]:enabled.slice().sort((a,b)=>{const rank={scan:0,lock:1,feed:2,talent:3,lodge:4};return (rank[a]??99)-(rank[b]??99);}).map(id=>({id,reason:!available.includes(id)?'尚在实机验收':busy?'等待当前操作结束，手动启动':job.status==='needs_assistance'?'处理异常后重新运行':'等待手动启动'}));
  return {busy,running,queued,waiting,completed:job.kind==='tasks'?queue.slice(0,done):[],
    awaiting:!busy&&(!job.kind||job.kind==='tasks')&&journal.status==='awaiting_confirmation'};
}
if(typeof module!=='undefined')module.exports={taskDashboardModel};
(() => {
  if(typeof document==='undefined')return;
  const titles={scan:'完整扫描并改名',lock:'同步锁定',feed:'陪玩培养',talent:'天赋培养与重置',lodge:'整理猫窝'};
  const gear='<svg viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="m9 3-1 3-3 1-2 4 2 3 1 3 4 2 3-1 3-1 2-4-1-3-1-3-4-2Z"/><circle cx="11" cy="11" r="3"/></svg>';
  const names={...titles,sync:'快速同步',rename:'游戏改名',preparing:'准备任务'};
  const area=$('#automation'),legacy=document.createElement('div');legacy.id='task-existing';
  while(area.firstChild)legacy.append(area.firstChild);
  const grades=(group,values)=>values.map(g=>`<label class="task-chip"><input type="checkbox" data-grade="${group}" value="${g}">${g}</label>`).join('');
  const row=(label,help,control)=>`<div class="task-option"><div><strong>${label}</strong><p>${help}</p></div><div class="task-control">${control}</div></div>`;
  area.innerHTML=`<div class="task-heading"><div><h2>模拟器助手</h2><p>连接模拟器，按顺序完成你的指挥猫任务</p></div><span class="task-device-note">运行前请退出 ALAS</span></div>
  <div class="task-shell"><aside class="task-sidebar">
    <button class="task-nav active" data-panel="overview">总览<span>调度与日志</span></button>
    <details open class="task-group"><summary>自动化任务 <span id="task-count">0 / 5</span></summary><div class="task-choices">
    ${Object.entries(titles).map(([id,name])=>`<div class="task-choice" data-choice="${id}"><input type="checkbox" data-task="${id}" aria-label="启用${name}"><button class="task-name" data-panel="${id}">${name}<small data-availability="${id}">读取中</small></button><button class="task-gear" data-panel="${id}" aria-label="${name}设置" title="${name}设置">${gear}</button></div>`).join('')}
    </div><div class="task-selection"><button id="task-select-all">全选</button><button id="task-select-none">清空</button></div></details>
    <button class="task-nav" data-panel="common">通用设置<span>模拟器连接</span></button>
    <div class="task-sidebar-foot"><span class="task-save-state" id="task-settings-status" role="status">正在读取设置</span><p id="task-capabilities"></p></div>
  </aside><div class="task-workspace">
    <div class="task-toolbar"><div><span class="task-eyebrow" id="task-view-label">OVERVIEW</span><h3 id="task-view-title">调度器</h3></div><div class="task-toolbar-actions"><span id="task-running" class="task-status" role="status">就绪</span><button id="task-start">同步并开始任务</button><button id="task-stop" class="secondary" disabled>停止 / STOP</button></div></div>
    <div id="task-alert" class="task-alert" hidden><p id="task-assistance" role="alert"></p><button id="task-evidence" class="secondary" hidden>查看现场截图</button></div>
    <div id="task-overview" class="task-overview"><section class="task-scheduler">
      <section class="task-panel"><div class="task-panel-title"><h3>运行中</h3><span id="task-current-count">0</span></div><div id="task-current"></div></section>
      <section class="task-panel"><div class="task-panel-title"><h3>队列中</h3><span id="task-queue-count">0</span></div><div id="task-queue"></div></section>
      <section class="task-panel"><div class="task-panel-title"><h3>等待中</h3><span id="task-waiting-count">0</span></div><div id="task-waiting"></div><p class="task-footnote">勾选任务后手动启动，当前不设定时循环。</p></section>
      <div id="task-completed" class="task-footnote"></div>
    </section><section class="task-panel task-log-panel"><div class="task-panel-title"><h3>日志</h3><label class="task-autoscroll"><input id="task-autoscroll" type="checkbox" checked>自动滚动</label></div><pre id="task-logs" class="task-logs">尚未运行任务</pre></section></div>

    <section id="task-settings" class="task-settings hidden"><div><form id="task-form">
      <section class="task-panel" id="task-setting-enable" data-settings-for="scan lock lodge feed talent"><h3>任务设置</h3>${row('启用该任务','加入本次执行列表；也可以在左侧勾选。','<input type="checkbox" id="task-editor-enabled" aria-label="启用当前任务">')}<p id="task-setting-availability" class="task-footnote"></p></section>
      ${['feed','talent'].map(task=>`<section class="task-panel" id="task-setting-${task}-scope" data-settings-for="${task}"><h3>编队外培养范围</h3><p class="task-footnote">所有方案的配队猫默认包含。同一只猫采用最高优先级分队确定的路线。</p>${row('额外培养评级','仅影响本任务，不影响猫窝补位、另一种培养或锁定。',grades(task+'-extra',['S','A','B','C','备']))}${row('额外指定实例','多个实例 ID 用逗号分隔。',`<input id="task-${task}-extra-ids" aria-label="${titles[task]}额外指定猫" placeholder="CAT0002, CAT0050">`)}</section>`).join('')}

      <section class="task-panel" id="task-setting-lock" data-settings-for="lock"><h3>锁定范围</h3>${row('按评级锁定','另外始终保护所有已保存方案的配队猫、固定猫。',grades('lock',['S','A','B','C','备']))}<p class="task-footnote">范围之外的猫会解锁，包括此前手动锁定的猫。毕业标记不额外改变保护范围。</p></section>
      <section class="task-panel" id="task-setting-lodge" data-settings-for="lodge"><h3>猫窝安排</h3>${row('猫窝容量','优先所有方案中未满级的配队猫，按分队优先级安排。','<span class="task-value">最多 8 只</span>')}${row('空位按评级补满','配队猫放完后，用评级高的未满级猫补位；不会额外开启陪玩或重置。','<input id="task-lodge-fill" type="checkbox" aria-label="猫窝空位按评级补满">')}<p class="task-footnote">已毕业但未满级的猫仍可进入猫窝；满级猫跳过。</p></section>
      <section class="task-panel" id="task-setting-feed" data-settings-for="feed"><h3>陪玩规则</h3>${row('允许消耗的评级','始终排除锁定猫、配队猫、固定猫和本批培养目标。',grades('material',['B','C','备']))}${row('仅陪玩同种猫','关闭后允许其他种，仍优先同种。','<input id="task-same" type="checkbox" aria-label="仅陪玩同种猫">')}${row('满级后继续提升技能','技能未满时继续使用同种猫。','<input id="task-skill" type="checkbox" aria-label="满级后继续提升技能">')}${row('优先低等级素材','优先消耗等级较低的合规素材猫。','<input id="task-low" type="checkbox" aria-label="优先低等级素材">')}<p class="task-footnote">开始任务即按当前设置自动执行，素材猫会永久消失；提交前逐只核对保护规则。陪玩不受重置金币下限限制。</p></section>
      <section class="task-panel" id="task-setting-talent" data-settings-for="talent"><h3>天赋培养与重置</h3>${row('允许重置天赋','默认关闭。开启后仍逐次检查余额、费用和当天冷却。','<input id="task-reset" type="checkbox" aria-label="允许重置天赋">')}${row('最低保留金币','未填写时禁止重置；仅限制重置，不限制陪玩。','<input id="task-coins" type="number" min="0" step="1" aria-label="最低保留金币" placeholder="请填写金币下限">')}<p class="task-footnote">依据所选路线选择天赋，实际毕业即停止培养；每天每只猫仅可重置一次。</p></section>

      <div class="task-form-actions"><button type="button" class="secondary" data-panel="overview">返回总览</button><span id="task-save-note"></span></div>
    </form><section id="task-existing-host" data-settings-for="scan" class="task-panel hidden"><h3>扫描记录、改名与恢复</h3></section></div><aside class="task-settings-index"><h4>本页设置</h4><div id="task-setting-links"></div><p>设置自动保存。切换页面不会启动任务。</p></aside></section>
    <section id="task-common" class="task-panel hidden"><h3>模拟器连接</h3><p class="task-footnote">端口编辑完成后自动保存，运行中不可更换设备。</p><div id="task-device-host"></div><p id="task-device-save" role="status"></p></section>
  </div></div>`;
  $('#task-existing-host').append(legacy);
  $('#task-device-host').append($('#device-form'));
  $('#device-form button').hidden=true;
  $('#task-form').insertAdjacentHTML('afterbegin','<section class="task-panel" data-settings-for="scan" id="task-setting-scan"><h3>同步方式与改名</h3><label class="task-autoscroll"><input id="scan-graduate" type="checkbox">毕业猫的建议昵称追加“成”</label><p class="task-footnote">勾选本任务：完整读取初始与当前天赋，更新库存并自动统一改名。未勾选：启动时快速匹配昵称和猫种，只补读未知实例，不执行改名。冷却项保留待办；毕业不改变素材保护范围。</p></section>');
  document.querySelector('#cat-nav [data-view="automation"]').textContent='模拟器助手';
  let loaded=false,dirty=false,lastLogs='',panel='overview',latest=null,configStamp='',saving=false,localError='',saveTimer=null,editVersion=0,savePromise=null;
  const checked=selector=>Array.from(area.querySelectorAll(selector)).filter(n=>n.checked).map(n=>n.value||n.dataset.task);
  const selected=()=>Array.from(area.querySelectorAll('[data-task]:checked')).map(n=>n.dataset.task);
  function read(){return {version:2,enabled:selected(),lock_grades:checked('[data-grade="lock"]'),material_grades:checked('[data-grade="material"]'),feed_extra_grades:checked('[data-grade="feed-extra"]'),talent_extra_grades:checked('[data-grade="talent-extra"]'),feed_extra_ids:$('#task-feed-extra-ids').value.split(/[,，\s]+/).filter(Boolean),talent_extra_ids:$('#task-talent-extra-ids').value.split(/[,，\s]+/).filter(Boolean),lodge_fill:$('#task-lodge-fill').checked,scan_graduate:$('#scan-graduate').checked,same_species_only:$('#task-same').checked,skill_after_max:$('#task-skill').checked,prefer_low_level:$('#task-low').checked,reset_enabled:$('#task-reset').checked,min_coins:$('#task-coins').value===''?null:Number($('#task-coins').value)};}

  function show(next){
    if(next==='existing')next='scan';
    panel=next;
    $('#task-overview').classList.toggle('hidden',next!=='overview');
    $('#task-settings').classList.toggle('hidden',!titles[next]);
    $('#task-common').classList.toggle('hidden',next!=='common');
    $('#task-existing-host').classList.toggle('hidden',next!=='scan');
    $('#task-view-title').textContent=titles[next]?titles[next]+'设置':({overview:'调度器',existing:'扫描与改名',common:'通用设置'}[next]||'调度器');
    $('#task-view-label').textContent=next==='overview'?'OVERVIEW':next==='existing'?'INVENTORY':'SETTINGS';
    area.querySelectorAll('[data-panel]').forEach(n=>{const active=n.dataset.panel===next;n.classList.toggle('active',active);if(active)n.setAttribute('aria-current','page');else n.removeAttribute('aria-current');});
    const blocks=Array.from(area.querySelectorAll('[data-settings-for]'));
    blocks.forEach(n=>n.classList.toggle('hidden',!n.dataset.settingsFor.split(' ').includes(next)));
    $('#task-setting-links').innerHTML=blocks.filter(n=>!n.classList.contains('hidden')).map(n=>`<a href="#${n.id}">${esc(n.querySelector('h3').textContent)}</a>`).join('');
    $('#task-editor-enabled').checked=!!area.querySelector(`[data-task="${next}"]`)?.checked;
    refreshBoard();
  }
  area.addEventListener('click',e=>{const nav=e.target.closest('[data-panel]');if(nav){show(nav.dataset.panel);$('#task-view-title').scrollIntoView({block:'nearest'});return;}
    const anchor=e.target.closest('#task-setting-links a');if(anchor){e.preventDefault();area.querySelector(anchor.getAttribute('href')).scrollIntoView({behavior:'smooth',block:'start'});}});
  function changed(){dirty=true;editVersion++;localError='';clearTimeout(saveTimer);saveTimer=setTimeout(()=>save().catch(report),650);refreshBoard();}
  area.querySelectorAll('#task-form input,#task-form select,[data-task],#scan-graduate').forEach(n=>n.addEventListener('input',()=>{
    if(n.id==='task-editor-enabled'&&titles[panel])area.querySelector(`[data-task="${panel}"]`).checked=n.checked;
    if(n.dataset.task===panel)$('#task-editor-enabled').checked=n.checked;
    changed();
  }));
  $('#task-select-all').onclick=()=>{area.querySelectorAll('[data-task]').forEach(n=>n.checked=true);show(panel);changed();};
  $('#task-select-none').onclick=()=>{area.querySelectorAll('[data-task]').forEach(n=>n.checked=false);show(panel);changed();};
  function report(error){localError=error.message||String(error);refreshBoard();}
  async function save(){
    clearTimeout(saveTimer);
    if(savePromise){await savePromise;if(dirty)return save();return;}
    if(!loaded)throw Error('请等待任务设置读取完成');
    if(!dirty)return;
    if(!$('#task-coins').validity.valid)throw Error('金币下限无效，未保存，请填写非负整数');
    const c=read(),version=editVersion;saving=true;refreshBoard();
    savePromise=automationRequest('/api/tasks/settings',c);
    try{await savePromise;configStamp=JSON.stringify(c);latest.tasks.config=c;if(version===editVersion)dirty=false;localError='';}
    finally{saving=false;savePromise=null;refreshBoard();}
    if(dirty)return save();
  }
  let deviceTimer=null,deviceVersion=0,devicePromise=null;
  async function saveDevice(){
    clearTimeout(deviceTimer);
    if(devicePromise){await devicePromise;if(window.azurDeviceEditing)return saveDevice();return;}
    if(!window.azurDeviceEditing)return;
    const version=deviceVersion,serial=$('#device-serial').value.trim();
    try{
      if(!serial)throw Error('端口不能为空，旧配置保留');
      $('#task-device-save').textContent='保存中…';devicePromise=automationRequest('/api/device',{serial});await devicePromise;
      if(version===deviceVersion){window.azurDeviceEditing=false;$('#task-device-save').textContent='已保存';deviceCheckedAt=0;await refreshAutomation();}
    }catch(e){$('#task-device-save').textContent='保存失败：'+e.message;throw e;}
    finally{devicePromise=null;}
    if(window.azurDeviceEditing)return saveDevice();
  }
  window.flushTaskSettings=async()=>{await save();await saveDevice();};
  window.addEventListener('beforeunload',event=>{if(dirty||saving||window.azurDeviceEditing){event.preventDefault();event.returnValue='';}});
  $('#device-serial').addEventListener('input',()=>{
    deviceVersion++;window.azurDeviceEditing=true;clearTimeout(deviceTimer);$('#task-device-save').textContent='等待输入完成…';
    deviceTimer=setTimeout(()=>saveDevice().catch(()=>{}),800);
  });
  $('#task-form').onsubmit=async e=>{e.preventDefault();try{await save();}catch(e){report(e);}};
  $('#task-start').onclick=async()=>{try{await window.prepareFleetExport();await window.flushTaskSettings();await automationRequest('/api/tasks/start',{});await refreshAutomation();}catch(e){report(e);}};
  $('#task-stop').onclick=async()=>{try{await automationRequest('/api/tasks/stop',{});await refreshAutomation();}catch(e){report(e);}};

  function evidencePath(result) {
    if (result?.job?.kind === 'scan') {
      return result.stage?.failure_image && result.stage.run_id + '/' + result.stage.failure_image;
    }
    return result?.job?.kind === 'tasks' ? result.tasks?.journal?.image : null;
  }
  $('#task-evidence').onclick=async()=>{try{const image=evidencePath(latest);if(!image)return;const response=await automationFetch('/api/image/'+encodeURI(image));if(!response.ok)throw Error('截图读取失败');const previous=$('#scan-image').src;$('#scan-image').src=URL.createObjectURL(await response.blob());if(previous.startsWith('blob:'))URL.revokeObjectURL(previous);$('#scan-image-dialog').showModal();}catch(e){report(e);}};
  function card(id,note){return `<div class="task-job"><div><strong>${esc(names[id]||id)}</strong><small>${esc(note)}</small></div><button class="task-job-settings" data-panel="${titles[id]?id:'scan'}" aria-label="${esc(names[id]||id)}设置">设置</button></div>`;}
  const empty=text=>`<div class="task-empty">${text}</div>`;
  function refreshBoard(){
    const result=latest,t=result?.tasks,job=result?.job||{},available=t?.available_tasks||[],enabled=selected();
    const m=taskDashboardModel(job,t?.journal,enabled,available),busy=m.busy;
    area.querySelectorAll('#task-form input,#task-form select,#task-form button,[data-task],#scan-graduate,#task-select-all,#task-select-none,#device-serial').forEach(n=>n.disabled=!loaded||busy );
    $('#task-start').disabled=!loaded||busy||saving||!enabled.length||enabled.some(k=>!available.includes(k));
    $('#task-stop').disabled=!busy||job.stop_requested;
    $('#task-stop').textContent=job.stop_requested?'正在停止…':'停止 / STOP';
    $('#task-count').textContent=enabled.length+' / '+Object.keys(titles).length;
    $('#task-settings-status').textContent=!loaded?'正在读取设置':saving?'正在保存…':dirty?(localError?'保存失败':'等待自动保存…'):'设置已保存';
    $('#task-save-note').textContent=dirty?'设置自动保存；切换任务不会丢失输入。':'';
    $('#task-setting-availability').textContent=available.includes(panel)?'可加入本次任务；执行中保留现场核对与异常恢复。':'此任务仍在实机验收中，当前可设置，暂未开放执行。';
    area.querySelectorAll('[data-availability]').forEach(n=>n.textContent=available.includes(n.dataset.availability)?'可运行':'待验收');
    $('#task-capabilities').textContent='启动先同步库存。可选任务：'+available.map(k=>titles[k]).join('、')+'。'+(t?.pending_live_scenarios?.includes('five_slot_replacement')?'五槽天赋替换尚待实机验收；遇到时会停在覆盖选择前。':'');
    const labels={running:'运行中 · RUNNING',idle:'就绪',complete:'已完成',failed:'已暂停',needs_assistance:'需要协助',stopped:'已停止',awaiting_confirmation:'等待确认'};
    $('#task-running').textContent=labels[job.status]||'就绪';$('#task-running').classList.toggle('is-running',busy);
    const progress=job.done==null?'执行中':`${job.done} / ${job.total??'?'} ${job.kind==='tasks'?'项任务':'只'}`;
    $('#task-current').innerHTML=m.running.map(k=>card(k,progress)).join('')||empty('暂无运行任务');
    $('#task-queue').innerHTML=m.queued.map(k=>card(k,'本轮依次执行')).join('')||empty('当前队列为空');
    $('#task-waiting').innerHTML=m.waiting.map(k=>card(k.id,k.reason)).join('')||empty('暂无等待任务');
    $('#task-current-count').textContent=m.running.length;$('#task-queue-count').textContent=m.queued.length;$('#task-waiting-count').textContent=m.waiting.length;
    $('#task-completed').textContent=m.completed.length?'本轮已完成：'+m.completed.map(k=>names[k]).join('、'):'';
    const unavailable=enabled.filter(k=>!available.includes(k));
    const taskError=job.kind==='tasks'&&job.error
      ? [t?.journal?.step,t?.journal?.instance,t?.journal?.submission,job.error].filter(Boolean).join(' · ')
      : job.error;
    const error=localError||taskError||(!busy&&unavailable.length?'所选任务尚未开放：'+unavailable.map(k=>titles[k]).join('、')+'。可保存设置；请取消这些勾选后运行已开放任务。':'');
    $('#task-alert').hidden=!error;$('#task-assistance').textContent=error;
    $('#task-evidence').hidden=busy||!evidencePath(result)||!job.error;
    if(!t)return;
    const text=job.kind==='scan'?`库存扫描 ${progress}\n${result.stage?.run_id||''}\n${job.error||'读取猫种、昵称和初始天赋，校验后入库。'}`:job.kind==='rename'?`游戏改名 ${progress}\n${job.error||'逐只改名并读回验证。'}`:(t.journal.logs||[]).slice(-200).map(l=>`${l.time.replace('T',' ')}  ${l.message}`).join('\n')||'尚未运行任务';
    if(text!==lastLogs){$('#task-logs').textContent=text;lastLogs=text;if($('#task-autoscroll').checked)$('#task-logs').scrollTop=$('#task-logs').scrollHeight;}
  }
  window.renderTaskDashboard=result=>{
    latest=result;const t=result.tasks;if(!t){localError='请重启 AzurCat 以加载任务服务';refreshBoard();return;}
    const stamp=JSON.stringify(t.config);
    if(!loaded||(!dirty&&stamp!==configStamp)){
      const c=t.config;
      area.querySelectorAll('[data-task]').forEach(n=>n.checked=c.enabled.includes(n.dataset.task));
      for(const [group,key] of [['lock','lock_grades'],['feed-extra','feed_extra_grades'],['talent-extra','talent_extra_grades'],['material','material_grades']])area.querySelectorAll(`[data-grade="${group}"]`).forEach(n=>n.checked=c[key].includes(n.value));
      $('#task-feed-extra-ids').value=c.feed_extra_ids.join(',');$('#task-talent-extra-ids').value=c.talent_extra_ids.join(',');$('#task-coins').value=c.min_coins??'';
      $('#scan-graduate').checked=c.scan_graduate;$('#task-lodge-fill').checked=c.lodge_fill;
      for(const [id,key] of [['same','same_species_only'],['skill','skill_after_max'],['low','prefer_low_level'],['reset','reset_enabled']])$('#task-'+id).checked=c[key];
      $('#task-editor-enabled').checked=!!area.querySelector(`[data-task="${panel}"]`)?.checked;
      loaded=true;configStamp=stamp;
    }
    refreshBoard();
  };
  show('overview');
})();
