const assert=require('assert');
const {taskDashboardModel:model}=require('../web/tasks.js');
const enabled=['lock','lodge','graduate'],available=['graduate'];
let m=model({kind:'tasks',status:'running',current:'lodge',done:1},{queue:enabled},enabled,available);
assert.deepStrictEqual(m.running,['lodge']);assert.deepStrictEqual(m.queued,['graduate']);assert.deepStrictEqual(m.completed,['lock']);assert.deepStrictEqual(m.waiting,[]);
m=model({kind:'tasks',status:'running',current:'',done:0},{queue:enabled},enabled,available);
assert.deepStrictEqual(m.running,['preparing']);assert.deepStrictEqual(m.queued,enabled);
m=model({kind:'tasks',status:'complete',done:3},{queue:enabled},enabled,available);
assert.deepStrictEqual(m.running,[]);assert.deepStrictEqual(m.queued,[]);assert.equal(m.waiting.length,3);assert.deepStrictEqual(m.completed,enabled);
assert.equal(m.waiting[0].reason,'尚在实机验收');assert.equal(m.waiting[2].reason,'等待手动启动');
m=model({kind:'scan',status:'running',done:15,total:62},{queue:enabled},['graduate'],available);
assert.deepStrictEqual(m.running,['scan']);assert.deepStrictEqual(m.queued,[]);assert.deepStrictEqual(m.completed,[]);assert(m.waiting[0].reason.includes('手动启动'));
m=model({kind:'tasks',status:'awaiting_confirmation'},{status:'awaiting_confirmation'},[],[]);assert(m.awaiting);
m=model({kind:'tasks',status:'running'},{status:'awaiting_confirmation'},[],[]);assert(!m.awaiting);
m=model({status:'idle'},{status:'awaiting_confirmation'},[],[]);assert(m.awaiting,'a saved confirmation survives service restart');
m=model({kind:'scan',status:'complete'},{status:'awaiting_confirmation'},[],[]);assert(!m.awaiting,'an old feed preview does not replace the scan result');
m=model({},{});assert.deepStrictEqual(m.waiting,[]);assert.deepStrictEqual(m.running,[]);
console.log('Task board: running, pending, waiting, completion, scan isolation and confirmation passed');

assert.deepStrictEqual(model({}, {}, ['lodge','feed','talent','lock'], []).waiting.map(x=>x.id), ['lock','feed','talent','lodge']);

const fs=require('fs'),path=require('path');
const ui=fs.readFileSync(path.join(__dirname,'../web/tasks.js'),'utf8');
const html=fs.readFileSync(path.join(__dirname,'../web/index.html'),'utf8');
assert(!ui.includes('data-panel="existing"'));
assert.equal((ui.match(/id="task-existing-host"/g)||[]).length,1);
assert(ui.includes('id="task-existing-host" data-settings-for="scan"'));
assert(!html.includes('id="scan-start"'));
