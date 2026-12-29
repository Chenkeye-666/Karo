const test = require('node:test')
const assert = require('node:assert/strict')
const api = require('../services/palace')

const tap = index => ({ currentTarget: { dataset: { index } } })
const room = { id: 1, theme: 'library', grid_w: 3, grid_h: 2 }
const lamp = { id: 9, item_type: 'lamp', is_reward: true, grid_x: 1, grid_y: 1, link_type: 'wrong', link_id: 3 }

function page() {
  let definition
  global.Page = obj => { definition = obj }
  delete require.cache[require.resolve('../pages/palace/index')]
  require('../pages/palace/index')
  return { ...definition, data: structuredClone(definition.data), setData(patch, done) {
    Object.assign(this.data, patch)
    if (done) done()
  } }
}

test('宫殿切回时清除已删错题的复习正文，保留奖励物品和名称草稿', async t => {
  const p = page()
  global.wx = { getStorageSync: () => 'local' }
  global.getApp = () => ({ globalData: {} })
  p.syncRoom({ room, items: [lamp] }, lamp)
  p.setData({ review: { content: '错题正文' }, name: '新名字' })
  t.mock.method(api, 'room', async () => ({ room, items: [{ ...lamp, link_type: 'none', link_id: null }] }))
  await p.onShow()
  assert.equal(p.data.review, null)
  assert.equal(p.data.selected.item.id, lamp.id)
  assert.equal(p.data.selected.item.link_id, null)
  assert.equal(p.data.name, '新名字')
})

test('宫殿收取奖励同步房间，已发放可定位但不可删除，待补发不操作物品', async t => {
  const p = page()
  const pending = { status: 'pending_slot', item_id: null, item_type: 'lamp' }
  t.mock.method(api, 'rewards', async () => ({ items: [pending, { ...pending, status: 'granted', item_id: lamp.id }] }))
  t.mock.method(api, 'room', async () => ({ room, items: [lamp] }))
  t.mock.method(api, 'remove', async () => ({}))
  await p.showRewards()
  p.openReward(tap(0))
  assert.equal(p.data.selected, null)
  p.openReward(tap(1))
  assert.equal(p.data.selected.index, 4)
  assert.equal(p.data.panel, '')
  p.remove()
  assert.equal(api.remove.mock.callCount(), 0)
})

test('主题面板读取最新解锁条件，切换后采用服务端更新的完整主题状态', async t => {
  const p = page()
  const forest = { id: 'forest', name: '静谧森林', unlocked: true, unlock_condition: '复习五次' }
  const ocean = { id: 'ocean', name: '深海星穹', unlocked: false }
  t.mock.method(api, 'room', async () => ({ room, items: [], themes: [forest, ocean] }))
  t.mock.method(api, 'theme', async theme => ({ room: { ...room, theme }, themes: [forest, { ...ocean, unlocked: true }] }))
  await p.showThemes()
  assert.equal(p.data.themes[0].unlock_condition, '复习五次')
  await p.applyTheme(tap(1))
  assert.equal(api.theme.mock.callCount(), 0)
  await p.applyTheme(tap(0))
  assert.equal(p.data.themeName, '静谧森林')
  assert.equal(p.data.themes[1].unlocked, true)
  assert.equal(p.data.panel, '')
})

test('解绑成功后房间刷新失败，页面不再保留原关联', async t => {
  const p = page()
  global.wx = { showModal: o => o.success({ confirm: true }) }
  p.syncRoom({ room, items: [lamp] }, lamp)
  t.mock.method(api, 'link', async (id, data) => ({ ...lamp, ...data }))
  t.mock.method(api, 'room', async () => { throw Error('offline') })
  await p.unbind()
  assert.equal(p.data.error, 'offline')
  assert.equal(p.data.selected.item.link_id, null)
  assert.equal(p.data.cells[4].item.link_type, 'none')
  assert.equal(p.data.busy, false)
})

test('旧绑定请求返回不会丢掉切页时新选中的资料，页面数据中不传递令牌', async t => {
  const p = page()
  const app = { globalData: { pendingLink: { id: 3, type: 'note', title: '新笔记', token: 'local' } } }
  global.getApp = () => app
  global.wx = { getStorageSync: () => 'local', showModal: o => o.success({ confirm: true }) }
  let finish
  t.mock.method(api, 'link', () => new Promise(resolve => { finish = resolve }))
  t.mock.method(api, 'room', async () => ({ room, items: [lamp] }))
  p.syncRoom({ room, items: [{ ...lamp, link_id: null }] }, lamp)
  p.setData({ pending: { type: 'wrong', id: 3, title: '旧错题' } })
  const task = p.bindSource()
  p.onShow()
  finish(lamp)
  await task
  assert.deepEqual(p.data.pending, { id: 3, type: 'note', title: '新笔记' })
})
