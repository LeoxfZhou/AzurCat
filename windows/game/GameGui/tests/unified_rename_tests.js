const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const source = fs.readFileSync(require('path').join(__dirname, '../web/app.js'), 'utf8');
const fn = source.slice(source.indexOf('function renamePlans()'), source.indexOf('function renderAutomation()'));
const ctx = {state: {inventory: [{id:'A',nickname:'旧甲'}, {id:'B',nickname:'旧乙'}]}, automationState: {stage:{}}};
vm.createContext(ctx);vm.runInContext(fn,ctx);
assert.equal(ctx.renamePlans().length,0,'old scan must not offer ordinary-only rename');
ctx.automationState.stage.rename_plan={status:'ready',items:[
  {id:'A',current:'旧甲',target:'新甲成',graduated:true},
  {id:'B',current:'旧乙',target:'新乙',graduated:false}]};
assert.equal(ctx.renamePlans().length,2,'one preview includes graduated and ordinary cats');
assert.equal(ctx.renamePlans()[0].target,'新甲成');
ctx.state.inventory[0].nickname='新甲成';
assert.equal(ctx.renamePlans().length,1,'verified pilot is not renamed again');
ctx.automationState.rename={items:[{id:'B',status:'cooldown'}]};
assert.equal(ctx.renamePlans().length,1,'cooldown remains pending');
assert.equal(ctx.renamePlans()[0].cooldown,true,'cooldown shown on pending item');
assert.equal(ctx.renamePlans()[0].target,'新乙','retry preserves confirmed target');
ctx.automationState.stage.rename_plan.status='needs_assistance';
assert.equal(ctx.renamePlans().length,0,'incomplete evidence blocks preview');
console.log('Unified rename preview: old evidence, combined names, verified progress, assistance passed');
