const test = require('node:test')
const assert = require('node:assert/strict')
function page(name) {
  let definition
  global.Page = obj => { definition = obj }
  const file = require.resolve('../pages/' + name + '/index')
  delete require.cache[file]
  require(file)
  return { ...definition, data: structuredClone(definition.data), setData(patch) {
    for (const [key, value] of Object.entries(patch)) {
      const parts = key.replace(/\[(\d+)\]/g, '.$1').split('.')
      const last = parts.pop()
      const target = parts.reduce((obj, name) => obj[name], this.data)
      target[last] = value
    }
  } }
}
const event = dataset => ({ currentTarget: { dataset } })

test('登录使用设备平台，接口缺失、空值或异常时仍能提交', async t => {
  const api = require('../services/api')
  t.mock.method(api, 'login', async () => ({ access_token: 'test', is_new: false }))
  const app = { globalData: {} }
  global.getApp = () => app
  for (const [getDeviceInfo, expected] of [
    [() => ({ platform: 'ios' }), 'ios'],
    [undefined, 'wechat'],
    [() => ({}), 'wechat'],
    [() => { throw Error('unavailable') }, 'wechat']
  ]) {
    global.wx = { getDeviceInfo, getStorageSync: () => 'device-1', setStorageSync() {}, showToast() {}, switchTab() {} }
    const p = page('login')
    p.setData({ agreed: true, phone: '13900000001', code: '123456' })
    p.login()
    await Promise.resolve()
    assert.deepEqual(api.login.mock.calls.at(-1).arguments[2], { device_id: 'device-1', platform: expected })
    assert.equal(app.globalData.token, 'test')
  }
  assert.equal(api.login.mock.callCount(), 4)
})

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
  assert.equal(twin.intimacy.mock.callCount(), 1)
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
  solve.detail.mock.mockImplementation(async id => ({ id, final_answer: '1', solution_steps: ['计算'], knowledge_tags: [], needs_review: false }))
  await p.detail()
  assert.equal(p.data.result.final_answer, '1')
  t.mock.method(solve, 'save', async () => { throw Object.assign(Error(), { status: 409, code: 'WRONG_DUPLICATE' }) })
  await p.save()
  assert.equal(p.data.saved, true)
  p.setData({ saved: false })
  solve.save.mock.mockImplementation(async () => { throw Object.assign(Error('其他冲突'), { status: 409 }) })
  await p.save()
  assert.equal(p.data.saved, false)
  assert.equal(p.data.error, '其他冲突')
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

test('计时只上报同一进行中会话超过 30 秒的实际离开，失败不阻塞、不重放', async t => {
  const api = require('../services/api')
  const p = page('timer')
  global.wx = { getStorageSync: () => 'test' }
  let now = 1000
  t.mock.method(Date, 'now', () => now)
  t.mock.method(p, 'loadStats', () => {})
  t.after(() => p.onUnload())
  let active = { id: 3, mode: 'focus', status: 'ongoing', elapsed_sec: 8, interrupt_count: 0 }
  t.mock.method(api, 'getActiveSession', async () => ({ session: active }))
  t.mock.method(api, 'reportInterrupt', async () => ({ session: { ...active, interrupt_count: 1 } }))
  await p.onShow()
  async function away(ms) {
    p.onHide()
    now += ms
    p.onHide()
    await Promise.all([p.onShow(), p.onShow()])
  }
  await away(30000)
  assert.equal(api.reportInterrupt.mock.callCount(), 0)
  await away(30001)
  assert.equal(api.reportInterrupt.mock.callCount(), 1)
  assert.deepEqual(api.reportInterrupt.mock.calls[0].arguments, [3])
  active = { ...active, id: 4 }
  await away(31000)
  assert.equal(api.reportInterrupt.mock.callCount(), 1)
  api.reportInterrupt.mock.mockImplementation(async () => { throw Error('offline') })
  await away(35000)
  assert.match(p.data.error, /计时继续/)
  assert.equal(p.data.ready, true)
  now += 2000
  p.tick()
  assert.equal(p.data.clock, '00:10')
  await p.resume()
  assert.equal(api.reportInterrupt.mock.callCount(), 2)
  active = { ...active, status: 'paused' }
  await away(35000)
  assert.equal(api.reportInterrupt.mock.callCount(), 2)
})

test('学伴缺少已落库消息不计分，计分请求失败也不重发消息', async t => {
  const twin = require('../services/twin')
  const p = page('twin')
  p.setData({ draft: '试一试' })
  const user = { id: 1, role: 'user', content: '试一试', created_at: '2026-12-11T01:00:00Z' }
  const pair = { user_message: user }
  t.mock.method(twin, 'send', () => ({ promise: Promise.resolve(pair) }))
  t.mock.method(twin, 'intimacy', async () => { throw Error('断网') })
  await p.send()
  assert.equal(twin.intimacy.mock.callCount(), 0)
  assert.equal(p.data.draft, user.content)
  pair.message = { ...user, id: 2, role: 'assistant', content: '好' }
  await Promise.all([p.send(), p.send()])
  assert.equal(p.data.draft, '')
  assert.equal(p.data.messages.length, 2)
  assert.match(p.data.profileError, /对话已保存/)
  t.mock.method(twin, 'history', async () => ({ items: [pair.message, user], next_before_id: null }))
  await p.history()
  assert.equal(twin.intimacy.mock.callCount(), 1)
  assert.deepEqual(p.data.messages.map(m => m.id), [1, 2])
})

test('解题契约样例覆盖照片校对、断流重试、错题筛选和操作', async t => {
  const api = require('../services/solve')
  const p = page('solve')
  global.wx = {
    chooseMedia: opts => opts.success({ tempFiles: [{ tempFilePath: 'photo.jpg', size: 2000 }] }),
    showModal: opts => opts.success({ confirm: true })
  }
  t.mock.method(api, 'ocr', async () => ({ question_text: '2x+3=7', image_url: 'photo-url', uncertain_segments: ['7'] }))
  await p.photo()
  assert.deepEqual(p.data.uncertain, ['7'])
  p.input({ detail: { value: '2x + 3 = 7' } })
  t.mock.method(api, 'solve', (payload, delta) => {
    delta('先减去 3')
    return { promise: Promise.reject(Error('断流')) }
  })
  await p.solve()
  assert.equal(p.data.partial, '')
  assert.equal(p.data.question, '2x + 3 = 7')
  assert.equal(p.data.sessionId, null)
  api.solve.mock.mockImplementation(() => ({ promise: Promise.resolve({ session_id: 312 }) }))
  t.mock.method(api, 'detail', async () => ({
    solution_steps: ['减去 3', '除以 2'], knowledge_tags: ['方程'], final_answer: 'x = 2', needs_review: false
  }))
  await p.solve()
  assert.deepEqual(api.solve.mock.calls[1].arguments[0], {
    source: 'photo', question_text: '2x + 3 = 7', image_url: 'photo-url', subject_tag: '未分类'
  })
  assert.equal(p.data.result.final_answer, 'x = 2')
  t.mock.method(api, 'save', async () => ({}))
  p.newReason({ detail: { value: ' 移项变号 ' } })
  await p.save()
  assert.deepEqual(api.save.mock.calls[0].arguments, [312, '移项变号'])
  const wrong = { id: 8, question_text: '2x+3=7', subject_tag: '数学', wrong_reason: '符号', review_status: 'new' }
  t.mock.method(api, 'list', async () => ({ items: [wrong] }))
  t.mock.method(api, 'update', async () => ({}))
  t.mock.method(api, 'remove', async () => ({}))
  p.setData({ filterSubject: 2, filterStatus: 1 })
  await p.list()
  assert.deepEqual(api.list.mock.calls[0].arguments[0], { subject_tag: '数学', review_status: 'new' })
  await p.change(event({ index: 0, action: 'mastered' }))
  assert.deepEqual(api.update.mock.calls[0].arguments, [8, { wrong_reason: '符号', review_status: 'mastered' }])
  await p.change(event({ index: 0, action: 'remove' }))
  assert.deepEqual(api.remove.mock.calls[0].arguments, [8])
  assert.equal(api.list.mock.callCount(), 3)
  p.resetQuestion()
  assert.equal(p.data.source, 'manual')
  assert.equal(p.data.imageUrl, '')
})

test('智脑按日期筛选，笔记去重标签并按账号隔离本机索引', async t => {
  const api = require('../services/api')
  const brain = require('../services/brain')
  const cache = new Map()
  global.wx = { getStorageSync: key => cache.get(key), setStorageSync: (key, val) => cache.set(key, val), showToast() {} }
  t.mock.method(api, 'getMe', async () => ({ id: 3 }))
  const p = page('brain')
  await p.tab(event({ tab: 'notes' }))
  t.mock.method(brain, 'saveNote', async data => ({ ...data, id: 11 }))
  p.setData({ title: '例题', markdown: '正文', tags: '代数，方程, 代数' })
  await p.saveNote()
  assert.deepEqual(p.data.note.tags, ['代数', '方程'])
  assert.deepEqual(cache.get('brain:recent:3'), [{ id: 11, title: '例题' }])
  api.getMe.mock.mockImplementation(async () => ({ id: 5 }))
  const other = page('brain')
  await other.tab(event({ tab: 'notes' }))
  assert.deepEqual(other.data.recent, [])
  t.mock.method(brain, 'diaries', async () => ({ items: [], total: 0 }))
  p.setData({ tab: 'diaries', start_date: '2026-12-11', end_date: '2026-12-10' })
  await p.list()
  assert.equal(brain.diaries.mock.callCount(), 0)
  await p.dateFilter(event({}))
  assert.equal(brain.diaries.mock.callCount(), 1)
})

test('已到期的暂停倒计时恢复后结算，暂停中不启动定时器或轮询', async t => {
  const p = page('timer')
  p.visible = true
  const api = require('../services/api')
  const session = { id: 2, status: 'paused', mode: 'countdown', elapsed_sec: 100, target_end_at: new Date(0).toISOString() }
  t.mock.method(api, 'updateSession', async () => ({ session: { ...session, status: 'completed' } }))
  t.mock.method(p, 'loadStats', async () => {})
  t.mock.method(p, 'refreshActive', async () => {})
  global.wx = { showToast() {} }
  p.setData({ ready: true })
  p.adopt(session)
  assert.equal(p.ticker, null)
  assert.equal(p.refreshActive.mock.callCount(), 0)
  await p.act(event({ action: 'pause' }))
  assert.equal(p.data.session, null)
  assert.equal(p.ticker, null)
  assert.equal(p.loadStats.mock.callCount(), 1)
})

test('智脑校验真实后缀并透传原名，翻页失败可重试', async t => {
  const p = page('brain')
  const api = require('../services/brain')
  let name = 'pdf'
  global.wx = { chooseMessageFile: opts => opts.success({ tempFiles: [{ name, path: 'wxfile://tmp', size: 12 }] }), showToast() {} }
  t.mock.method(api, 'upload', async () => ({ parse_status: 'ok' }))
  t.mock.method(api, 'files', async ({ page }) => {
    if (page === 2) throw Error('retry')
    return { items: [{ id: 1 }], total: 2 }
  })
  await p.upload()
  assert.equal(api.upload.mock.callCount(), 0)
  name = '中文原名.PDF'
  await p.upload()
  assert.deepEqual(api.upload.mock.calls[0].arguments, ['wxfile://tmp', '', name])
  await p.list(event({ more: true }))
  assert.equal(p.data.more, true)
  assert.equal(p.data.files.length, 1)
})

test('宫殿复习更新清单、选中格，晚到刷新不得覆盖新房间', async t => {
  const api = require('../services/palace')
  const p = page('palace')
  const item = { id: 7, grid_x: 0, grid_y: 0, item_type: 'lamp', review_count: 0 }
  t.mock.method(api, 'room', async () => ({ room: { grid_w: 1, grid_h: 1 }, items: [item] }))
  t.mock.method(api, 'review', async () => ({ item_id: 7, review_count: 1, last_review_at: '2026-12-18T00:00:00Z' }))
  await p.load()
  p.choose(event({ index: 0 }))
  await p.review()
  assert.equal(p.data.selected.item.review_count, 1)
  assert.equal(p.data.items[0].review_count, 1)
  let finish
  t.mock.method(api, 'items', () => new Promise(resolve => { finish = resolve }))
  const pending = p.refreshItems()
  p.move()
  p.remove()
  assert.equal(p.data.moving, false)
  await p.load()
  finish({ items: [] })
  await pending
  assert.equal(p.data.items[0].id, 7)
})

test('详情按钮防重且 setData 兼容点路径和数组下标', async t => {
  const p = page('solve')
  const api = require('../services/solve')
  t.mock.method(api, 'detail', async () => ({ solution_steps: [], knowledge_tags: [], final_answer: '2', needs_review: false }))
  p.setData({ sessionId: 7, wrongs: [{}] })
  p.setData({ 'wrongs[0].wrong_reason': '计算' })
  assert.equal(p.data.wrongs[0].wrong_reason, '计算')
  await Promise.all([p.detail(), p.detail()])
  assert.equal(api.detail.mock.callCount(), 1)
})
