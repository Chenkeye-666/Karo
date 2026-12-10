const test = require('node:test')
const assert = require('node:assert/strict')
function page(name) {
  let definition
  global.Page = obj => { definition = obj }
  const file = require.resolve('../pages/' + name + '/index')
  delete require.cache[file]
  require(file)
  return { ...definition, data: structuredClone(definition.data), setData(patch) { Object.assign(this.data, patch) } }
}
const event = dataset => ({ currentTarget: { dataset } })

test('学伴成功后采用持久化消息，断流保留待发内容', async t => {
  const twin = require('../services/twin')
  const p = page('twin')
  const user = { id: 1, role: 'user', content: '你好', created_at: '2026-12-10T00:00:00Z' }
  const message = { ...user, id: 2, role: 'assistant', content: '你好呀' }
  t.mock.method(twin, 'send', (_, delta) => {
    delta('你好')
    return { promise: Promise.resolve({ user_message: user, message }) }
  })
  t.mock.method(twin, 'intimacy', async () => ({ intimacy: 3 }))
  p.setData({ draft: '你好' })
  await p.send()
  assert.equal(p.data.messages.length, 2)
  assert.equal(p.data.intimacy, 3)
  assert.equal(p.data.draft, '')
  twin.send.mock.mockImplementation(() => ({ promise: Promise.reject(Error('中断')) }))
  p.setData({ draft: '再来一次' })
  await p.send()
  assert.equal(p.data.error, '中断')
  assert.equal(p.data.draft, '再来一次')
  assert.equal(p.data.messages.length, 2)
})

test('分步求解后可重取详情，收录冲突去重', async t => {
  const solve = require('../services/solve')
  const p = page('solve')
  p.setData({ question: '测试题干' })
  t.mock.method(solve, 'solve', (body, delta) => {
    assert.equal(body.source, 'manual')
    delta('第一步')
    return { promise: Promise.resolve({ session_id: 7 }) }
  })
  t.mock.method(solve, 'detail', async () => { throw Error('暂时断开') })
  await p.solve()
  assert.equal(p.data.sessionId, 7)
  assert.equal(p.data.partial, '第一步')
  solve.detail.mock.mockImplementation(async id => ({ id, final_answer: '1', solution_steps: ['计算'] }))
  await p.detail()
  assert.equal(p.data.result.final_answer, '1')
  t.mock.method(solve, 'save', async () => { throw Object.assign(Error(), { status: 409 }) })
  await p.save()
  assert.equal(p.data.saved, true)
})

test('房间按行列映射真实物品，绑定仅交给同一登录会话', async t => {
  const palace = require('../services/palace')
  const { selectLink, takeLink } = require('../utils/link')
  const app = { globalData: {} }
  let token = 'a'
  global.getApp = () => app
  global.wx = { getStorageSync: () => token, switchTab() {} }
  const item = { id: 9, item_type: 'desk', grid_x: 1, grid_y: 0, name: '复习桌' }
  t.mock.method(palace, 'room', async () => ({ room: { grid_w: 3, grid_h: 2 }, items: [item] }))
  const p = page('palace')
  await p.load()
  assert.equal(p.data.cells.length, 6)
  p.choose(event({ index: 1 }))
  assert.equal(p.data.selected.item.id, 9)
  selectLink('file', 15, '笔记')
  assert.equal(takeLink().id, 15)
  assert.equal(takeLink(), null)
  selectLink('note', 3, '旧账号')
  token = 'b'
  assert.equal(takeLink(), null)
})
