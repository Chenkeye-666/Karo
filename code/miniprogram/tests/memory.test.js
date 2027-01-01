const test = require('node:test')
const assert = require('node:assert/strict')
const service = require('../services/twin')
const library = require('../pages/twin/memories')

const event = dataset => ({ currentTarget: { dataset } })
const page = () => ({ ...library.methods, data: structuredClone(library.data), setData(p) { Object.assign(this.data, p) } })
const response = (ids, overrides = {}) => ({
  items: ids.map(id => ({ id, content: '目标' + id, memory_type: 'goal' })),
  page: 1, total: ids.length, personalized_enabled: true, ...overrides
})

test('快速切换记忆分类忽略过期回包，翻页按 ID 去重', async t => {
  const p = page()
  let resolve
  t.mock.method(service, 'memories', async q => {
    if (!q.memory_type) return new Promise(r => { resolve = r })
    assert.equal(q.memory_type, 'goal')
    return response(q.page === 1 ? [2] : [2, 1], { page: q.page, total: 2 })
  })
  const old = p.loadMemories()
  await p.filterMemories(event({ key: 'goal' }))
  resolve(response([4]))
  await old
  await p.moreMemories()
  assert.deepEqual(p.data.memoryRows.map(r => r.id), [2, 1])
  assert.equal(p.data.memoryRows[0].type, '目标')
  assert.equal(p.data.memoryBusy, false)
})
test('个性化关闭后能查历史，取消删除不发送请求，确认删除刷新分页', async t => {
  const p = page()
  let confirm = false, removed = false
  global.wx = { showModal: opts => opts.success({ confirm }), showToast() {} }
  t.mock.method(service, 'memories', async () => response(removed ? [] : [5], { personalized_enabled: false }))
  t.mock.method(service, 'removeMemory', async id => { assert.equal(id, 5); removed = true })
  await p.loadMemories()
  assert.equal(p.data.memoryEnabled, false)
  await p.forget(event({ id: 5 }))
  assert.equal(removed, false)
  confirm = true
  await p.forget(event({ id: 5 }))
  assert.equal(p.data.memoryTotal, 0)
  assert.equal(service.removeMemory.mock.callCount(), 1)
})
test('隐藏页面期间的删除确认失效，防重复点击', async t => {
  const p = page()
  let answer
  global.wx = { showModal(o) { answer = o.success } }
  t.mock.method(service, 'removeMemory')
  p.data.memoryRows = [{ id: 9 }]
  const pending = p.forget(event({ id: 9 }))
  await p.forget(event({ id: 9 }))
  p.clearMemory()
  answer({ confirm: true })
  await pending
  assert.equal(service.removeMemory.mock.callCount(), 0)
  assert.equal(p.data.memoryRows.length, 0)
})
test('搜索中禁止误删列表，退出搜索恢复初始加载，迟到结果不覆盖', async t => {
  const p = page()
  let resolve
  p.data.query = '目标'
  p.data.memoryRows = [{ id: 10 }]
  t.mock.method(service, 'memory', () => new Promise(r => { resolve = r }))
  t.mock.method(service, 'memories', async () => response([13]))
  const pending = p.searchMemory()
  await p.forget(event({ id: 10 }))
  assert.equal(p.data.removingMemory, null)
  await p.memoryInput({ detail: { value: '' } })
  resolve(response([11]))
  await pending
  assert.equal(p.data.memories, null)
  assert.equal(p.data.memoryRows[0].id, 13)
})
test('从搜索结果删除已在其他设备移除的记忆会清空旧结果', async t => {
  const p = page()
  global.wx = { showModal: o => o.success({ confirm: true }), showToast() {} }
  p.data.query = '目标'
  t.mock.method(service, 'memory', async () => response([8]))
  t.mock.method(service, 'removeMemory', async () => { throw Object.assign(Error(), { status: 404 }) })
  t.mock.method(service, 'memories', async () => response([]))
  await p.searchMemory()
  await p.forget(event({ id: 8 }))
  assert.equal(p.data.memories, null)
  assert.equal(p.data.query, '')
  assert.equal(p.data.memoryError, '')
})
