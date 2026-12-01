let state = null;
let appState = null;
let automationState = null;
let automationCatalog = null;
let deviceState = null;
let selectedTalents = new Set();
let previewSerial = 0;
const categories = ['战列', '航母', '潜艇', '重巡', '轻巡', '驱逐', '突击者'];
const $ = selector => document.querySelector(selector);
const esc = value => String(value ?? '').replace(/[&<>"']/g, character => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
}[character]));

async function loadCat() {
  const response = await fetch('/api/commander-cats/snapshot');
  if (!response.ok) throw new Error('无法读取本地数据');
  state = await response.json();
  $('#status').textContent = `${state.inventory.length} 只库存猫 · ${state.species.length} 只图鉴猫`;
  renderAll();
}

function pairBlock(title, id, name, talents) {
  return `<div class="pair"><img src="/assets/commander_cats/${esc(id)}.png" onerror="this.src='/assets/commander_cats/placeholder.svg'"><div><small>${esc(title)}</small><strong>${esc(name)}</strong><div class="talents">${esc(talents)}</div></div></div>`;
}

function cultivationPlan(value, prefix = '') {
  if(value.fixed || value.grade==='固定') return '<p class="note">固定成长：最终天赋随等级解锁，不表示当前已全部拥有；无需随机学习或替换。</p>';
  const key = name => prefix ? `${prefix}${name[0].toUpperCase()}${name.slice(1)}` : name;
  const field = name => value[key(name)] ?? '无';
  const points = value[key('points')] ?? value.points ?? 0;
  return `<div class="cultivation-plan"><p class="talents"><b>已拥有并保留：</b>${esc(field('retained'))}</p><p class="talents"><b>遇到时优先选择：</b>${esc(field('acquire'))}</p><p class="talents"><b>需要升级：</b>${esc(field('upgrades')).replace(/[；;]\s*/g, '<br>')}</p><p class="${field('replacement') === '无' ? 'note' : 'warning'}"><b>替换：</b>${field('replacement') === '无' ? '无需替换现有天赋' : `天赋满5个后，用后续出现的目标新天赋覆盖 ${esc(field('replacement'))}`}</p>${field('flexible') !== '无' ? `<p class="note"><b>非核心机动位：</b>${esc(field('flexible'))}</p>` : ''}<p class="note">预计需要 ${esc(points)} 个后续天赋点；替换不额外消耗点数。</p></div>`;
}

function renderTheory() { window.loadFleetPlans?.(true); }

function renderInventory() {
  const filter = $('#tier-filter').value;
  const cats = state.inventory.filter(cat => !filter || cat.feasibilityTier === filter);
  $('#inventory-grid').innerHTML = cats.length ? cats.map(cat => `<article class="card">
    <div class="cat-head"><div class="cat-head-left"><img class="avatar" src="${esc(cat.image)}" onerror="this.src='/assets/commander_cats/placeholder.svg'"><div><h3><span class="instance-id">${esc(cat.id)}</span> · ${esc(cat.name)}</h3><div class="meta">${esc(cat.rarity)} · ${esc(cat.faction)}</div></div></div><span class="badge ${cat.fixed ? 'fixed' : cat.feasibilityTier.toLowerCase()}">${cat.fixed ? '固定成长' : `初始天赋 ${esc(cat.feasibilityTier)}`}</span></div>
    <p><b>建议昵称：</b>${esc(cat.batchNickname)}${cat.nickname !== cat.batchNickname ? `<br><small>游戏昵称：${esc(cat.nickname)}（可能使用旧规则）</small>` : ''}</p>
    <p><b>初始：</b>${esc(cat.initial)}</p><p class="note">${esc(cat.embryoExplanation)}</p>
    <details><summary>查看每种用途与逐天赋依据</summary>${(cat.embryoUses || []).map(use => `<section><h4>${esc(use.name)} · ${esc(use.tier)}</h4><p>X=${use.specialValue}，Y=${use.normalPoints}</p><ul>${use.contributions.map(talent => `<li>${esc(talent.name)}：特殊权重 ${talent.specialValue}；普通有效点 ${talent.normalPoints}</li>`).join('')}</ul></section>`).join('') || '<p>固定成长或资料不足，不做随机天赋评分。</p>'}</details>
    ${cat.protectedRare ? '<span class="badge s">极品保留 · 暂时不用也保留</span>' : ''}
    <p class="note">规则：${esc(cat.ruleVersion)} · 可解释筛选权重，非概率或实际伤害；不受当前编队影响。专项与逐项依据可展开查看，待评不等于淘汰。</p>
    ${cat.category ? `<details><summary>查看已有培养方案参考（不决定天赋等级）</summary><p>${esc(cat.finalRoute)}</p><p><b>最终毕业天赋：</b>${esc(cat.target)}</p>${cultivationPlan(cat)}<p class="note">此方案培养难度参考值：${cat.feasibility.toFixed(1)}；来源排行相对上限：${cat.ceiling == null ? '未量化' : cat.ceiling.toFixed(1)}。不是实际全队增伤。</p>${cat.routesDiffer ? `<h4>另一条实用路线</h4><p>${esc(cat.practicalRoute)}</p><p>${esc(cat.practicalTarget)}</p>${cultivationPlan(cat, 'practical')}` : ''}</details>` : ''}
    <div class="cat-actions"><button type="button" onclick="editCat('${esc(cat.id)}')" class="secondary">修改</button><button type="button" onclick="deleteCat('${esc(cat.id)}')" class="danger">删除</button></div>
  </article>`).join('') : '<p>没有符合筛选条件的库存猫。</p>';
}

function renderSettings() {
  $('#data-counts').textContent = `当前载入：${state.stats.species} 只猫、${state.stats.builds} 条培养方案、${state.stats.rankings} 条排行、${state.stats.guides} 条攻略观点。`;
}

function renderAll() {
  renderTheory();
  renderInventory();
  renderSettings();
  $('#cat-id').innerHTML=state.species.map(cat=>`<option value="${esc(cat.id)}">${esc(cat.name)} [${esc(cat.rarity)}]</option>`).join('');
}

async function requestJson(path, values = {}) {
  const response = await fetch(path, {
    method: 'POST',
    headers: {'Content-Type': 'application/x-www-form-urlencoded', 'X-Azur-Token': appState?.token || state?.token},
    body: new URLSearchParams(values)
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || '操作失败');
  return data;
}

async function mutate(path, values = {}) {
  await requestJson(path, values);
  await loadCat();
}

async function wikiCommand(path) {
  const response = await fetch(path, {method: 'POST', headers: {'X-Azur-Token': appState?.token || state?.token}});
  const data = await response.json();
  if (!response.ok || !data.ok) throw new Error(data.error || 'WIKI 刷新失败');
  return data;
}

function currentSpecies() {
  return state.species.find(cat => cat.id === $('#cat-id').value);
}

function selectedObjects() {
  return state.talents.filter(talent => selectedTalents.has(talent.id));
}

function structureStatus() {
  const species = currentSpecies();
  if (species.fixed) return {valid: true, message: `固定成长：${species.fixedInitial}`};
  const values = selectedObjects();
  const level1 = values.filter(talent => talent.kind === '特殊' || talent.level === 1).length;
  const level2 = values.filter(talent => talent.kind === '普通' && talent.level === 2).length;
  let valid = false;
  let expected = '';
  if (species.rarity === 'SSR') {
    valid = (level1 === 3 && level2 === 0) || (level1 === 2 && level2 === 1) || (level1 === 0 && level2 === 2);
    expected = 'SSR：3个1级，或1个2级＋2个1级，或2个2级';
  } else if (species.rarity === 'SR') {
    valid = (level1 === 2 && level2 === 0) || (level1 === 0 && level2 === 1);
    expected = 'SR：2个1级，或1个2级';
  } else {
    valid = level1 === 1 && level2 === 0;
    expected = 'R：1个1级';
  }
  return {valid, message: `${expected}；当前 ${level1} 个1级、${level2} 个2级。`};
}

function renderTalentPicker() {
  const species = currentSpecies();
  const fixed = species.fixed;
  $('#talent-picker').classList.toggle('hidden', fixed);
  $('#talent-search').disabled = fixed;
  $('#fixed-talents').classList.toggle('hidden', !fixed);
  $('#fixed-talents').textContent = fixed ? `固定初始天赋：${species.fixedInitial}` : '';
  const query = $('#talent-search').value.trim().toLowerCase();
  const shown = talent => !query || talent.name.toLowerCase().includes(query);
  const special = state.talents.filter(talent => talent.kind === '特殊' && shown(talent));
  $('#special-talents').innerHTML = special.length ? special.map(talent => `<label class="talent-option"><input type="checkbox" data-talent="${esc(talent.id)}"${selectedTalents.has(talent.id) ? ' checked' : ''}><span>${esc(talent.name)}</span></label>`).join('') : '<span class="note">没有匹配的特殊天赋。</span>';

  const families = new Map();
  state.talents.filter(talent => talent.kind === '普通').forEach(talent => {
    if (!families.has(talent.family)) families.set(talent.family, []);
    families.get(talent.family).push(talent);
  });
  const visibleFamilies = [...families.entries()].filter(([, talents]) => talents.some(shown));
  $('#normal-talents').innerHTML = visibleFamilies.length ? visibleFamilies.map(([family, talents]) => {
    talents.sort((a, b) => a.level - b.level);
    const title = talents[0].name.replace(/新手|新人|航空新兵|炮击新手|装填新手|对空炮手|声纳兵|轮机手|操舵手|新手观测士|新手指挥官/, '').replace(/^·/, '') || talents[0].name;
    return `<fieldset class="normal-family"><legend>${esc(title)}</legend><label><input type="radio" name="family-${esc(family)}" data-family="${esc(family)}" value=""${talents.every(talent => !selectedTalents.has(talent.id)) ? ' checked' : ''}>不选</label>${talents.map(talent => `<label><input type="radio" name="family-${esc(family)}" data-family="${esc(family)}" value="${esc(talent.id)}"${selectedTalents.has(talent.id) ? ' checked' : ''}>${esc(talent.level)}级 · ${esc(talent.name)}</label>`).join('')}</fieldset>`;
  }).join('') : '<span class="note">没有匹配的普通天赋成长链。</span>';

  document.querySelectorAll('[data-talent]').forEach(input => input.onchange = () => {
    if (input.checked) selectedTalents.add(input.dataset.talent);
    else selectedTalents.delete(input.dataset.talent);
    updateTalentState();
  });
  document.querySelectorAll('[data-family]').forEach(input => input.onchange = () => {
    if (!input.checked) return;
    state.talents.filter(talent => talent.family === input.dataset.family).forEach(talent => selectedTalents.delete(talent.id));
    if (input.value) selectedTalents.add(input.value);
    updateTalentState();
  });
  updateTalentState(false);
}

function updateTalentState(refreshPicker = true) {
  if (refreshPicker) { renderTalentPicker(); return; }
  const values = selectedObjects();
  $('#selected-summary').textContent = `已选：${values.length ? values.map(talent => talent.name).join(' + ') : '无'}`;
  const status = structureStatus();
  $('#structure-help').textContent = status.message;
  $('#structure-help').classList.toggle('valid', status.valid);
  $('#save-cat').disabled = true;
  $('#nickname-preview').value = status.valid ? '正在计算…' : '等待选择合法天赋';
  $('#assessment-preview').textContent = status.valid ? '正在计算鉴定预览…' : '组合合法后显示鉴定预览。';
  $('#pool-warning').classList.add('hidden');
  if (status.valid) refreshPreview();
}

async function refreshPreview() {
  const serial = ++previewSerial;
  const values = {cat_id: $('#cat-id').value, talents: [...selectedTalents].join(',')};
  if ($('#edit-id').value) values.id = $('#edit-id').value;
  try {
    const preview = await requestJson('/api/commander-cats/preview', values);
    if (serial !== previewSerial) return;
    $('#nickname-preview').value = preview.nickname;
    $('#assessment-preview').innerHTML = (preview.fixed ? '<b>固定成长</b>' : `<b>初始天赋 ${esc(preview.feasibilityTier)}</b> · 毕业上限 ${preview.ceiling == null ? 'U' : `${esc(preview.ceilingTier)} ${preview.ceiling.toFixed(1)}`}<br>最终顶配：${esc(preview.route)}`) + cultivationPlan(preview) + (preview.routesDiffer ? `<div class="practical-route"><b>当前实用：${esc(preview.practicalRoute)}</b>${cultivationPlan(preview, 'practical')}</div>` : '');
    const warning = $('#pool-warning');
    warning.textContent = preview.poolWarning;
    warning.classList.toggle('hidden', !preview.poolConfirmation);
    $('#save-cat').disabled = false;
  } catch (error) {
    if (serial !== previewSerial) return;
    $('#nickname-preview').value = '无法生成';
    $('#assessment-preview').textContent = error.message;
    $('#save-cat').disabled = true;
  }
}

function openForm(cat = null) {
  $('#dialog-title').textContent = cat ? '修改库存猫' : '录入库存猫';
  $('#edit-id').value = cat?.id || '';
  $('#cat-id').value = cat?.catId || state.species[0].id;
  $('#talent-search').value = '';
  selectedTalents = new Set(cat?.initialIds || []);
  renderTalentPicker();
  $('#cat-dialog').showModal();
}

function closeForm() {
  ++previewSerial;
  $('#cat-dialog').close();
}

function editCat(id) { openForm(state.inventory.find(cat => cat.id === id)); }

async function deleteCat(id) {
  const cat = state.inventory.find(value => value.id === id);
  if (confirm(`确认删除 ${cat.id} ${cat.name}（${cat.nickname}）？`))
    await mutate('/api/commander-cats/delete', {id});
}

$('#add-open').onclick = () => openForm();
$('#dialog-close').onclick = closeForm;
$('#dialog-cancel').onclick = closeForm;
$('#cat-id').onchange = () => { selectedTalents.clear(); renderTalentPicker(); };
$('#talent-search').oninput = renderTalentPicker;
$('#tier-filter').onchange = renderInventory;

$('#rename').onclick = () => {
  document.querySelectorAll('#cat-nav button,.cat-view').forEach(element => element.classList.remove('active'));
  document.querySelector('#cat-nav [data-view="automation"]').classList.add('active');
  $('#automation').classList.add('active');
  refreshAutomation();
};

$('#cat-form').onsubmit = async event => {
  event.preventDefault();
  if ($('#save-cat').disabled) return;
  const id = $('#edit-id').value;
  const path = id ? '/api/commander-cats/update' : '/api/commander-cats/add';
  const values = {cat_id: $('#cat-id').value, talents: [...selectedTalents].join(',')};
  if (id) values.id = id;
  try {
    await mutate(path, values);
    closeForm();
  } catch (error) {
    if (error.message.startsWith('CONFIRM_POOL:') && confirm(error.message.slice('CONFIRM_POOL:'.length))) {
      values.allow_outside = '1';
      try { await mutate(path, values); closeForm(); }
      catch (second) { alert(second.message); }
    } else alert(error.message);
  }
};

$('#wiki-refresh').onclick = async () => {
  const button = $('#wiki-refresh'), result = $('#wiki-result');
  button.disabled = true;
  button.textContent = '正在下载并比较…';
  result.textContent = '现有头像会保持不变，直到你确认应用。';
  try {
    const preview = await wikiCommand('/api/wiki-preview');
    const details = preview.changed.length ? preview.changed.map(item => `${item.name}：${item.status}`).join('；') : '没有头像变化';
    result.textContent = `已核对 ${preview.downloaded} 种：${details}；${preview.unchanged} 张头像未变化。新增猫种：${(preview.added_species || []).join('、') || '无'}。`;
    if (preview.unsupported_species?.length) {
      result.textContent += ` 尚缺规范资料：${preview.unsupported_species.join('、')}，暂不能应用。`;
      return;
    }
    if (confirm(`${result.textContent}\n\n确认应用这次刷新吗？`)) {
      const applied = await wikiCommand('/api/wiki-apply');
      result.textContent = `已应用 ${applied.downloaded} 种资料及头像。请关闭并重新启动 AzurCat，使计算核心和识别模板加载新资料。`;
    }
  } catch (error) {
    result.textContent = `刷新失败：${error.message}。原头像和清单未改变。`;
  } finally {
    button.disabled = false;
    button.textContent = '更新指挥猫资料与图片';
  }
};

document.querySelectorAll('#cat-nav button').forEach(button => button.onclick = () => {
  document.querySelectorAll('#cat-nav button,.cat-view').forEach(element => element.classList.remove('active'));
  button.classList.add('active');
  $('#' + button.dataset.view).classList.add('active');
  if (['pairing','theory'].includes(button.dataset.view)) window.loadFleetPlans?.();
  if (button.dataset.view === 'automation') refreshAutomation();
});

const automationBase = 'http://127.0.0.1:8765';
async function automationFetch(path, payload, {signal} = {}) {
  const send = () => fetch(automationBase + path, {
    signal,
    method: payload === undefined ? 'GET' : 'POST',
    headers: {'X-Azur-Automation': appState.automationToken,
              ...(payload === undefined ? {} : {'Content-Type': 'application/json'})},
    body: payload === undefined ? undefined : JSON.stringify(payload)
  });
  let response = await send();
  if (response.status === 403) {
    const snapshot = await fetch('/api/app/snapshot', {cache: 'no-store', signal});
    if (!snapshot.ok) throw new Error('无法更新模拟器助手连接，请重新打开 AzurCat');
    appState.automationToken = (await snapshot.json()).automationToken;
    // Only retry an explicit authentication rejection: the action has not run.
    response = await send();
  }
  if (response.status === 403) throw new Error('模拟器助手会话已失效，请关闭旧 AzurCat 启动窗口后重新打开');
  return response;
}

async function automationRequest(path, payload, options) {
  const response = await automationFetch(path, payload, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || '模拟器助手请求失败');
  return result;
}

function scanValue(value) { return value?.value || ''; }
function scanConfidence(value) { return value?.confidence ? `匹配分 ${value.confidence.toFixed(3)}` : '见识别证据'; }
function renamePlans() {
  const preview = automationState?.stage?.rename_plan;
  if (preview?.status !== 'ready') return [];
  const names = new Map(state.inventory.map(cat => [cat.id, cat.nickname]));
  const cooldown = new Set((automationState?.rename?.items || []).filter(item => item.status === 'cooldown').map(item => item.id));
  return preview.items.filter(plan => plan.current !== plan.target && names.get(plan.id) === plan.current)
    .map(plan => ({...plan, cooldown:cooldown.has(plan.id)}));
}

function renderAutomation() {
  const result = automationState;
  const stage = result?.stage;
  const busy = result?.job?.status === 'running';
  $('#scan-recheck').disabled = busy || stage?.status !== 'complete';
  const renaming = busy && result?.job?.kind === 'rename';
  $('#rename-running').hidden = !renaming;
  $('#rename-running').textContent = result?.job?.stop_requested ? '正在停止：已提交的项目会先读回核对…' :
    `● RUNNING · 正在改名 ${result?.job?.done ?? 0}/${result?.job?.total ?? '?'}${result?.job?.current ? ' · ' + result.job.current.id + ' → ' + result.job.current.target : ''}`;
  $('#rename-stop').disabled = !renaming || result?.job?.stop_requested;
  const statusText = value => ({idle: '就绪', running: '进行中', stopped: '已停止', complete: '完成', failed: '已暂停', needs_assistance: '需要协助'}[value] || value);
  const kindText = value => ({idle: '助手', scan: '扫描', recheck: '重新识别', rename: '游戏改名'}[value] || value);
  const deviceMatches = !stage || stage.device_serial === deviceState?.serial;
  $('#device-form button').disabled = busy;
  if (deviceState) {
    if (!window.azurDeviceEditing && document.activeElement !== $('#device-serial')) $('#device-serial').value = deviceState.serial;
    $('#connected-devices').innerHTML = deviceState.connected.map(device =>
      `<option value="${esc(device.serial)}">${esc(device.name)}</option>`).join('');
    $('#device-status').textContent = `当前：${deviceState.serial} · 已连接：${deviceState.connected.map(item => item.serial).join('、') || '无'}`;
  }
  $('#scan-resume').disabled = busy || !stage || !['failed', 'running'].includes(stage.status) || !deviceMatches;
  $('#scan-status').textContent = result ?
    `${kindText(result.job.kind)} · ${statusText(result.job.status)}${result.job.done == null ? '' : ` · ${result.job.done}/${result.job.total}`}${result.job.error ? ` · ${result.job.error}` : ''}` :
    '模拟器助手尚未连接。请通过 Windows 启动脚本打开程序。';
  if (!stage) {
    $('#scan-grid').innerHTML = '';
    $('#scan-summary').textContent = '尚无扫描结果。';
    $('#scan-apply').disabled = true;
    $('#rename-plan').textContent = '请先完成扫描、自动校验和入库。';
    $('#rename-pilot').disabled = true;
    $('#rename-batch').disabled = true;
    return;
  }
  const approved = stage.cats.filter(cat => cat.approved).length;
  const automatic = stage.cats.filter(cat => cat.verification?.status === 'passed').length;
  $('#scan-continue').hidden = busy || !stage.assistance?.length;
  $('#scan-summary').textContent = `扫描${statusText(stage.status)} · 设备 ${stage.device_serial || '旧版未记录'} · 游戏显示 ${stage.expected_count ?? '?'} 只 · 已读取 ${stage.cats.length} 条记录${approved ? ` · 人工处理 ${approved} 只` : ''}${stage.applied ? ' · 已备份并入库' : ''}${stage.error ? ` · ${stage.error}` : ''}${deviceMatches ? '' : ' · 端口已改变，请重新扫描'}`;
  $('#scan-summary').textContent += ` · 字段校验通过 ${automatic} 条 · 整仓${stage.status === 'complete' && !stage.release_blocked ? '校验完成' : '尚未通过'}${stage.release_blocked ? ' · ' + stage.release_blocked : ''}`;
  const archived=stage.cats.filter(cat=>cat.archived_initial).length;
  if(archived)$('#scan-summary').textContent+=` · ${archived} 只冷却中的猫使用已验证的历史重置截图`;
  if (stage.status === 'complete' && !stage.schema_version) $('#scan-summary').textContent += ' · 此为旧版扫描，请重新扫描以使用自动校验';
  const exceptionRows = stage.cats.map((cat, index) => ({cat, index})).filter(({cat}) =>
    cat.verification ? cat.verification.status !== 'passed' : Boolean(cat.needs_review));
  $('#scan-grid').innerHTML = exceptionRows.map(({cat, index}) => {
    const recognized = cat.recognized || cat;
    const speciesOptions = automationCatalog.species.map(species => `<option value="${esc(species.id)}"${species.id === scanValue(cat.cat_id) ? ' selected' : ''}>${esc(species.name)} · ${esc(species.id)}</option>`).join('');
    const talents = cat.initial_talents.map(value => scanValue(value)).join(' + ');
    const talentEvidence = recognized.initial_talents.map(value => {
      const name = automationCatalog.talents.find(item => item.id === scanValue(value))?.name || scanValue(value);
      return `${name}（${scanValue(value)}，${scanConfidence(value)}）`;
    }).join('、') || '未识别';
    const localCandidates = cat.initial_talents.length ? [] :
      state.inventory.filter(old => old.nickname === scanValue(cat.nickname));
    const oldHint = localCandidates.length === 1 ?
      `<p class="note">旧本地库存参考：${esc(localCandidates[0].id)} · ${esc(localCandidates[0].name)} · ${esc(localCandidates[0].initialIds.join(' + '))}。请对照游戏截图核实后再填写。</p>` : '';
    const evidence = [['列表', stage.pages[cat.page]?.image], ['详情', cat.detail_image],
                      ['天赋页', cat.talents_image], [cat.archived_initial?'初始天赋（已验证的历史重置截图）':'初始天赋', cat.initial_image]]
      .filter(([, path], i, all) => path && all.findIndex(([, earlier]) => earlier === path) === i)
      .map(([label, path]) => `<button type="button" class="secondary scan-evidence" data-image="${esc(stage.run_id + '/' + path)}">${label}截图</button>`).join('');
    return `<article class="card scan-card" data-key="${esc(cat.scan_key)}"><div class="team-head"><h3>${index + 1}. ${esc(cat.scan_key)}</h3><span class="badge ${cat.approved ? 's' : ''}">${cat.approved ? '已人工核对' : '待复核'}</span></div><p class="note">页 ${cat.page + 1} · 位置 ${cat.slot + 1} · 原识别猫种 ${scanConfidence(recognized.cat_id)} · 昵称 ${scanConfidence(recognized.nickname)} · 初始天赋 ${esc(talentEvidence)}</p>${cat.needs_review ? `<p class="warning">${esc(cat.needs_review)}</p>` : ''}${oldHint}<div class="scan-fields"><label>猫种<select class="review-species">${speciesOptions}</select></label><label>当前游戏昵称<input class="review-nickname" value="${esc(scanValue(cat.nickname))}"></label><label>永久初始天赋 ID，用 + 分隔<input class="review-talents" value="${esc(talents)}"></label></div><div class="scan-evidence-row">${evidence}</div><button type="button" class="scan-approve"${stage.status === 'complete' ? '' : ' disabled'}>核对并保存此猫</button></article>`;
  }).join('');
  if (!stage.schema_version && exceptionRows.length) {
    $('#scan-grid').innerHTML = `<details><summary>展开 ${exceptionRows.length} 条旧版疑问记录（可重新扫描）</summary>${$('#scan-grid').innerHTML}</details>`;
  }
  if (stage.assistance?.length) {
    for (const item of stage.assistance) {
      const card = Array.from($('#scan-grid').querySelectorAll('.scan-card')).find(node => node.dataset.key === item.scan_key);
      if (card) card.insertAdjacentHTML('afterbegin', `<p class="warning">${esc(item.instructions)}</p>`);
    }
  }
  $('#scan-apply').disabled = busy || !deviceMatches || !result.can_apply;
  const plans = renamePlans();
  $('#rename-plan').innerHTML = stage.applied ?
    `<p>${stage.rename_plan?.status === 'ready' ? `统一待改名 ${plans.length} 只（毕业 ${plans.filter(p=>p.graduated).length} 只）。启用改名任务后自动执行。` : esc(stage.rename_plan?.error || '此扫描没有统一天赋证据，请重新扫描一次。')}${result.pilot_ready ? '单只猫试改名已通过。' : '须先完成单只猫试改名。'}</p><label>试改名实例 <select id="pilot-choice">${plans.map(plan => `<option value="${esc(plan.id)}">${esc(plan.id)} ${esc(plan.current)} → ${esc(plan.target)}</option>`).join('')}</select></label><div class="rename-list">${plans.map(plan => `<div>${esc(plan.id)} · ${esc(plan.current)} → <b>${esc(plan.target)}</b>${plan.graduated ? ' · 已毕业' : ''}${plan.cooldown ? ' · 更名冷却，稍后可重试' : ''}</div>`).join('')}</div>${result.rename ? `<p class="note">最近更名：${esc(result.rename.status)} ${esc(result.rename.error || '')}</p>` : ''}` :
    '请先应用核对后的游戏库存。';
  $('#rename-pilot').disabled = busy || !deviceMatches || !stage.applied || !plans.length || result.pilot_ready;
  $('#rename-batch').textContent = plans.length && plans.every(p=>p.cooldown) ? '重试冷却中的改名' : '执行待改名';
  $('#rename-batch').disabled = busy || !deviceMatches || !stage.applied || !plans.length || !result.pilot_ready;
}

let automationRefreshing=false, automationDataStamp='', automationRenderStamp='', deviceCheckedAt=0;
async function refreshAutomation() {
  if(automationRefreshing)return;
  automationRefreshing=true;
  try {
    if (!automationCatalog) {
      automationCatalog = await automationRequest('/api/catalog');
      $('#talent-reference-list').innerHTML = automationCatalog.talents.map(talent =>
        `<span>${esc(talent.name)} <code>${esc(talent.id)}</code></span>`).join('');
    }
    automationState = await automationRequest('/api/status');
    if(!deviceState||Date.now()-deviceCheckedAt>30000){
      deviceState = await automationRequest('/api/device');deviceCheckedAt=Date.now();
    }
    const stamp=JSON.stringify([automationState.stage?.run_id,automationState.stage?.applied,
      automationState.rename?.items?.filter(x=>x.status==='verified').map(x=>[x.id,x.target])]);
    if(!state||stamp!==automationDataStamp){await loadCat();automationDataStamp=stamp;}
    const renderStamp=JSON.stringify([automationState.job,automationState.stage?.run_id,
      automationState.stage?.status,automationState.stage?.cats?.length,automationState.stage?.applied,
      automationState.can_apply,automationState.pilot_ready,automationState.stage?.assistance,deviceState,
      automationState.stage?.cats?.map(c=>[c.scan_key,c.approved,c.needs_review,c.verification?.status,c.cat_id,c.nickname,c.initial_talents]),
      automationState.rename,automationState.stage?.rename_plan]);
    if(renderStamp!==automationRenderStamp){renderAutomation();automationRenderStamp=renderStamp;}
    window.renderTaskDashboard?.(automationState);
  } catch (error) {
    $('#scan-status').textContent = `模拟器助手不可用：${error.message}`;
  } finally{automationRefreshing=false;}
}

$('#scan-refresh').onclick = refreshAutomation;
$('#rename-batch').insertAdjacentHTML('afterend', '<button id="rename-stop" class="secondary" disabled>STOP · 停止改名</button><strong id="rename-running" role="status" aria-live="polite" hidden></strong>');
$('#rename-stop').onclick = async () => {
  try { await automationRequest('/api/rename/stop', {}); await refreshAutomation(); }
  catch (error) { alert(error.message); }
};
$('#scan-apply').insertAdjacentHTML('afterend', '<button id="inventory-restore" class="secondary">恢复库存备份</button>');
$('#inventory-restore').onclick = async () => {
  try {
    const {backups} = await automationRequest('/api/inventory/backups');
    if (!backups.length) return alert('暂无库存备份。');
    const number = prompt('输入要恢复的备份序号：\n' + backups.map((b, i) => `${i + 1}. ${b.name}`).join('\n'));
    if (number === null) return;
    const index = Number(number) - 1;
    if (!Number.isInteger(index) || index < 0 || index >= backups.length) return alert('备份序号无效。');
    if (!confirm(`恢复 ${backups[index].name}？当前本地库存会先备份；游戏昵称不会改变。恢复后需重新扫描再进行游戏改名。`)) return;
    const result = await automationRequest('/api/inventory/restore', {name: backups[index].name});
    await refreshAutomation();
    alert(`已恢复 ${result.count} 条本地库存。`);
  } catch (error) { alert(error.message); }
};
$('#scan-refresh').insertAdjacentHTML('afterend', '<button id="scan-recheck" class="secondary">复用截图 · 重新识别与生成预览</button>');
$('#scan-recheck').insertAdjacentHTML('afterend', '<button id="scan-continue" hidden>处理完成，继续检查</button>');
$('#scan-continue').onclick = async () => {
  try {
    await window.flushTaskSettings?.(); await automationRequest('/api/scan/start', {});
    await refreshAutomation();
  } catch (error) { alert(error.message); }
};
$('#scan-recheck').onclick = async () => {
  try {
    await window.flushTaskSettings?.();
    await automationRequest('/api/scan/recheck', {});
    await refreshAutomation();
  } catch (error) { alert(error.message); }
};
$('#device-form').onsubmit = async event => {
  event.preventDefault();
  try {
    await automationRequest('/api/device', {serial: $('#device-serial').value});
    deviceCheckedAt=0;
    await refreshAutomation();
  } catch (error) { alert(error.message); }
};
$('#scan-resume').onclick = async () => {
  if (!confirm('从暂存记录继续？程序会重新定位猫窝并核对已扫描页面，顺序变化时自动停止。')) return;
  try { await window.flushTaskSettings?.(); await automationRequest('/api/scan/resume', {}); await refreshAutomation(); }
  catch (error) { alert(error.message); }
};

$('#scan-grid').onclick = async event => {
  const button = event.target.closest('button');
  if (!button) return;
  if (button.classList.contains('scan-evidence')) {
    try {
      const response = await automationFetch('/api/image/' + encodeURI(button.dataset.image));
      if (!response.ok) throw new Error('截图读取失败');
      const previous = $('#scan-image').src;
      const source = URL.createObjectURL(await response.blob());
      const picture = new Image();
      await new Promise((resolve, reject) => { picture.onload = resolve; picture.onerror = reject; picture.src = source; });
      const canvas = document.createElement('canvas');
      canvas.width = picture.naturalWidth; canvas.height = picture.naturalHeight;
      const context = canvas.getContext('2d');
      context.drawImage(picture, 0, 0);
      context.strokeStyle = '#ffcc00'; context.lineWidth = 3;
      const filename = button.dataset.image;
      if (filename.includes('-detail')) context.strokeRect(204, 563, 134, 34);
      else if (filename.includes('-initial')) context.strokeRect(395, 227, 496, 305);
      else if (filename.includes('-talents')) context.strokeRect(745, 150, 495, 505);
      $('#scan-image').src = canvas.toDataURL('image/png');
      URL.revokeObjectURL(source);
      if (previous.startsWith('blob:')) URL.revokeObjectURL(previous);
      $('#scan-image-dialog').showModal();
    } catch (error) { alert(error.message); }
    return;
  }
  if (!button.classList.contains('scan-approve')) return;
  const card = button.closest('.scan-card');
  const payload = {scan_key: card.dataset.key,
    cat_id: card.querySelector('.review-species').value,
    nickname: card.querySelector('.review-nickname').value.trim(),
    initial_talent_ids: card.querySelector('.review-talents').value.split('+').map(value => value.trim()).filter(Boolean)};
  try { await automationRequest('/api/scan/review', payload); await refreshAutomation(); }
  catch (error) { alert(error.message); }
};
$('#scan-image-close').onclick = () => $('#scan-image-dialog').close();
$('#scan-apply').onclick = async () => {
  if (!confirm('已逐只核对截图、猫种、昵称和永久初始天赋？将先备份旧 CSV，再用本次游戏库存重建本地库存。')) return;
  try { await automationRequest('/api/scan/apply', {}); await refreshAutomation(); }
  catch (error) { alert(error.message); }
};

let pendingRename = null;
function showRenamePreview(mode) {
  const all = renamePlans();
  const plans = mode === 'pilot' ? all.filter(plan => plan.id === $('#pilot-choice').value) : all;
  if (!plans.length) return;
  pendingRename = {mode, plans};
  $('#rename-dialog-title').textContent = mode === 'pilot' ? '单只猫试改名' : `整批改名预览 · ${plans.length} 只`;
  $('#rename-dialog-note').textContent = mode === 'pilot' ?
    '将对这一只猫进行中文输入、提交前和提交后 OCR 核对。游戏每天每只猫仅可更名一次。' :
    '请逐项查看完整列表。确认后会依次执行；任一项失败即停止，未验证的猫不会更新本地昵称。';
  $('#rename-dialog-list').innerHTML = plans.map(plan => `<div>${esc(plan.id)} · ${esc(plan.current)} → <b>${esc(plan.target)}</b></div>`).join('');
  $('#rename-dialog').showModal();
}
$('#rename-pilot').onclick = () => showRenamePreview('pilot');
$('#rename-batch').onclick = async () => {
  const plans=renamePlans();if(!plans.length)return;
  try{await window.flushTaskSettings?.();await automationRequest('/api/rename/start',{mode:'batch',plans});await refreshAutomation();}
  catch(error){alert(error.message);}
};
$('#rename-dialog-close').onclick = $('#rename-dialog-cancel').onclick = () => $('#rename-dialog').close();
$('#rename-dialog-confirm').onclick = async () => {
  if (!pendingRename) return;
  $('#rename-dialog-confirm').disabled = true;
  try {
    await automationRequest('/api/rename/start', {...pendingRename,
      full_preview_confirmed: pendingRename.mode === 'batch'});
    $('#rename-dialog').close();
    await refreshAutomation();
  } catch (error) { alert(error.message); }
  finally { $('#rename-dialog-confirm').disabled = false; }
};

async function initialize() {
  try {
    const response = await fetch('/api/app/snapshot');
    if (!response.ok) throw new Error('无法读取本地会话');
    appState = await response.json();
    await loadCat();
    await refreshAutomation();
    setInterval(() => { if (automationState?.job?.status === 'running') refreshAutomation(); }, 3000);
  } catch (error) { $('#status').textContent = error.message; }
}
initialize();
