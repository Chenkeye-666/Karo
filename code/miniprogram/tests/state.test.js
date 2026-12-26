const test = require('node:test')
const assert = require('node:assert/strict')
const api = require('../services/api')
const twin = require('../services/twin')
const account = require('../services/account')

// 手动控制回包顺序，不依赖计时器或实际网络延迟。
function deferred() {
  let resolve
  const promise = new Promise(done => { resolve = done })
  return { promise, resolve }
}

function page(name) {
  let definition
  global.wx = { getStorageSync: () => 'test' }
  global.Page = obj => { definition = obj }
  const file = require.resolve('../pages/' + name + '/index')
  delete require.cache[file]
  require(file)
  return { ...definition, data: structuredClone(definition.data), setData(patch) {
    for (const [key, value] of Object.entries(patch)) {
      const parts = key.split('.')
      const last = parts.pop()
      parts.reduce((obj, field) => obj[field], this.data)[last] = value
    }
  } }
}

const event = (dataset, value) => ({ currentTarget: { dataset }, detail: { value } })

test('专注开始中切回前台，写入结束才读取活动会话且只恢复一次', async t => {
  const p = page('timer'), write = deferred()
  const session = { id: 2, mode: 'focus', status: 'ongoing', elapsed_sec: 10 }
  t.after(() => p.onUnload())
  t.mock.method(p, 'loadStats', () => {})
  t.mock.method(api, 'startSession', () => write.promise)
  t.mock.method(api, 'getActiveSession', async () => ({ session }))
  p.visible = true
  p.setData({ ready: true, mode: 'focus' })
  const pending = p.act(event({ action: 'start' }))
  p.onHide()
  await p.onShow()
  assert.equal(api.getActiveSession.mock.callCount(), 0)
  write.resolve({ session })
  await pending
  assert.equal(api.getActiveSession.mock.callCount(), 1)
  assert.equal(p.data.session.id, 2)
  assert.ok(p.ticker)
  assert.equal(p.data.busy, false)
})

test('倒计时到期检查晚到不覆盖已暂停的同一会话', async t => {
  const p = page('timer'), read = deferred()
  const session = { id: 3, mode: 'countdown', status: 'ongoing', target_end_at: new Date(0).toISOString(), elapsed_sec: 100 }
  t.after(() => p.onUnload())
  t.mock.method(api, 'getActiveSession', () => read.promise)
  t.mock.method(api, 'updateSession', async () => ({ session: { ...session, status: 'paused' } }))
  p.visible = true
  p.setData({ ready: true, session })
  const pending = p.refreshActive()
  await p.act(event({ action: 'pause' }))
  read.resolve({ session })
  await pending
  assert.equal(p.data.session.status, 'paused')
  assert.equal(p.ticker, null)
})

test('同月统计只接收最新一次请求的结果', async t => {
  const p = page('timer'), read = deferred()
  t.mock.method(api, 'getMonthStats', () => read.promise)
  const pending = p.loadMonth()
  api.getMonthStats.mock.mockImplementation(async () => ({ month_duration_sec: 120 }))
  await p.loadMonth()
  read.resolve({ month_duration_sec: 60 })
  await pending
  assert.equal(p.data.monthDuration, '2 分钟')
})

test('回到前台的旧画像不覆盖用户刚关闭的隐私开关', async t => {
  const p = page('me'), read = deferred()
  const profile = { personality: [], habits: [], aesthetic: [], weakness: [], emotion_tendency: [],
    privacy: { personalized_rec: true } }
  t.mock.method(api, 'getMe', async () => ({ id: 1 }))
  t.mock.method(api, 'getProfile', () => read.promise)
  t.mock.method(api, 'updatePrivacy', async () => ({ personalized_rec: false }))
  p.setData({ profile: structuredClone(profile) })
  const pending = p.load()
  await p.privacy(event({ key: 'personalized_rec' }, false))
  read.resolve(profile)
  await pending
  assert.equal(p.data.profile.privacy.personalized_rec, false)
})

test('设备列表刷新或关闭后不接受旧结果', async t => {
  const p = page('me'), read = deferred(), next = deferred()
  t.mock.method(account, 'devices', () => read.promise)
  const pending = p.loadDevices()
  account.devices.mock.mockImplementation(async () => ({ items: [] }))
  await p.loadDevices()
  read.resolve({ items: [{ id: 5 }] })
  await pending
  assert.deepEqual(p.data.devices, [])
  account.devices.mock.mockImplementation(() => next.promise)
  const closing = p.loadDevices()
  p.close()
  next.resolve({ items: [{ id: 5 }] })
  await closing
  assert.equal(p.data.devices, null)
})

test('关怀点击和形象读取乱序不会降低亲密度和称号', async t => {
  const p = page('twin'), read = deferred()
  t.mock.method(twin, 'intimacy', () => read.promise)
  p.setData({ care: { id: 1, content: '先休息一会' } })
  const pending = p.openCare()
  p.showProfile({ intimacy: 20, level_title: '新称号', avatar_id: 'a1' })
  read.resolve({ intimacy: 15, level_title: '旧称号' })
  await pending
  p.showProfile({ intimacy: 16, level_title: '旧称号', avatar_id: 'a2' })
  assert.equal(p.data.intimacy, 20)
  assert.equal(p.data.level, '新称号')
  assert.equal(p.data.avatar, 'a2')
})

test('最新关怀已读时不回退展示历史消息，隐藏后忽略迟到的关怀', async t => {
  const p = page('twin'), read = deferred()
  const data = { push_enabled: true, items: [{ id: 7 }, { id: 6 }] }
  t.mock.method(twin, 'proactive', async () => data)
  p.openedCare = 7
  await p.loadCare()
  assert.equal(p.data.care, null)
  twin.proactive.mock.mockImplementation(() => read.promise)
  const pending = p.loadCare()
  p.onHide()
  read.resolve({ push_enabled: true, items: [{ id: 8 }] })
  await pending
  assert.equal(p.data.care, null)
})
