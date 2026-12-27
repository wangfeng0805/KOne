// Pure handoff contracts. No renderer, browser session or network.
const vm = require('node:vm'), fs = require('node:fs'), assert = require('node:assert/strict')
const ctx = vm.createContext({window:{}, Vue:{}})
vm.runInContext(fs.readFileSync(require.resolve('../../frontend/workspace-assistant.js'),'utf8'),ctx)
const {scopeFor} = ctx.window.WorkspaceAssistant
const read = (...args)=>JSON.parse(JSON.stringify(scopeFor(...args)))
assert.deepEqual(read({project_id:2,id:17,kind:'bugs',title:'不应转发',detail:'x'}),{project_id:2,id:17,kind:'bugs',intent:'bugs'})
assert.equal(read({project_id:2,id:2,kind:'versions'}).intent,'readiness')
assert.equal(read({project_id:2,id:3,kind:'stories'}).intent,'progress')
assert.deepEqual(read({project_id:0,id:0,kind:''}),{})
assert.deepEqual(read({id:7,kind:'review'}),{id:7,kind:'review',intent:'review'})
console.log('PASS typed assistant context handoff')
