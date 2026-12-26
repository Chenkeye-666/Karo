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

test('微信登录须同意协议，防连点，复用设备并按新老用户跳转', async t => {
  const api = require('../services/api')
  const app = { globalData: {} }
  const storage = {}
  const routes = []
  const messages = []
  let calls = 0
  global.getApp = () => app
  global.wx = {
    getStorageSync: key => storage[key],
    setStorageSync(key, value) { storage[key] = value },
    getDeviceInfo: () => ({ platform: 'ios' }),
    login: opts => opts.success({ code: 'once-' + (++calls) }),
    showToast: opts => messages.push(opts.title),
    reLaunch: opts => routes.push(['reLaunch', opts.url]),
    switchTab: opts => routes.push(['switchTab', opts.url])
  }
  t.mock.method(api, 'wechatLogin', async code => ({ access_token: 'jwt-' + code, is_new: code === 'once-1' }))
  const p = page('login')
  assert.equal(p.data.phoneMode, false)
  await p.wechatLogin()
  assert.equal(calls, 0)
  assert.equal(messages[0], '请先勾选用户协议')
  p.setData({ agreed: true })
  await Promise.all([p.wechatLogin(), p.wechatLogin()])
  assert.equal(calls, 1)
  assert.equal(api.wechatLogin.mock.callCount(), 1)
  assert.ok(storage.device_id)
  const device = { device_id: storage.device_id, platform: 'ios' }
  assert.deepEqual(api.wechatLogin.mock.calls[0].arguments, ['once-1', device])
  assert.equal(storage.token, 'jwt-once-1')
  assert.equal(app.globalData.token, storage.token)
  assert.deepEqual(routes, [['reLaunch', '/pages/me/index?welcome=1']])

  const returning = page('login')
  returning.setData({ agreed: true })
  await returning.wechatLogin()
  assert.deepEqual(api.wechatLogin.mock.calls[1].arguments, ['once-2', device])
  assert.equal(storage.token, 'jwt-once-2')
  assert.equal(app.globalData.token, storage.token)
  assert.deepEqual(routes[1], ['switchTab', '/pages/twin/index'])
})

test('微信接口失败、空凭证和 502 均解除登录锁，重试重新取码', async t => {
  const api = require('../services/api')
  const messages = []
  const replies = [opts => opts.fail({}), opts => opts.success({ code: '' }),
    opts => opts.success({ code: 'expired' }), opts => opts.success({ code: 'fresh' })]
  global.wx = {
    getStorageSync: () => 'device-1', setStorageSync() {}, switchTab() {},
    showToast: opts => messages.push(opts.title), login: opts => replies.shift()(opts)
  }
  global.getApp = () => ({ globalData: {} })
  t.mock.method(api, 'wechatLogin', async code => {
    if (code === 'expired') throw Object.assign(Error('微信凭证已过期'), { status: 502 })
    return { access_token: 'ok', is_new: false }
  })
  const p = page('login')
  p.setData({ agreed: true })
  for (const message of ['微信登录失败，请重试', '微信登录失败，请重试', '微信凭证已过期']) {
    await p.wechatLogin()
    assert.equal(p.data.loading, false)
    assert.equal(messages.at(-1), message)
  }
  await p.wechatLogin()
  assert.deepEqual(api.wechatLogin.mock.calls.map(c => c.arguments[0]), ['expired', 'fresh'])
  assert.equal(messages.at(-1), '欢迎回来')
})

test('微信无回调时恢复按钮，迟到凭证不会触发登录请求', async t => {
  const api = require('../services/api')
  t.mock.method(api, 'wechatLogin', async () => {})
  let delayed, timeout, message
  t.mock.method(global, 'setTimeout', callback => { timeout = callback })
  global.wx = {
    getStorageSync: () => 'device-1',
    login(opts) { delayed = opts.success },
    showToast(opts) { message = opts.title }
  }
  const p = page('login')
  p.setData({ agreed: true })
  const pending = p.wechatLogin()
  assert.equal(p.data.loading, true)
  timeout()
  await pending
  assert.equal(p.data.loading, false)
  assert.match(message, /超时/)
  delayed({ code: 'too-late' })
  await Promise.resolve()
  assert.equal(api.wechatLogin.mock.callCount(), 0)
})

test('验证码备用入口可切换，仅开发版展示测试码', async t => {
  const api = require('../services/api')
  t.mock.method(api, 'sendOtp', async () => ({ dev_code: '123456' }))
  for (const envVersion of ['develop', 'trial', 'release', undefined]) {
    global.wx = { showToast() {}, getAccountInfoSync: () => ({ miniProgram: { envVersion } }) }
    const p = page('login')
    p.toggleLogin()
    assert.equal(p.data.phoneMode, true)
    p.setData({ phone: '13900000001' })
    const before = api.sendOtp.mock.callCount()
    p.sendCode()
    assert.equal(api.sendOtp.mock.callCount(), before)
    p.setData({ agreed: true })
    p.sendCode()
    await Promise.resolve()
    p.onUnload()
    assert.equal(p.data.devCode, envVersion === 'develop' ? '123456' : '')
    p.toggleLogin()
    assert.equal(p.data.phoneMode, false)
  }
})

test('短信发送时禁止换号，换号清除旧验证码，退出页面不启动倒计时', async t => {
  const api = require('../services/api'), p = page('login')
  global.wx = { showToast() {}, getAccountInfoSync: () => ({ miniProgram: { envVersion: 'develop' } }) }
  p.setData({ agreed: true, phone: '13900000001', devCode: '123456', code: '123456' })
  p.onPhoneInput({ detail: { value: '13900000002' } })
  assert.deepEqual([p.data.devCode, p.data.code], ['', ''])
  let finish
  t.mock.method(api, 'sendOtp', () => new Promise(resolve => { finish = resolve }))
  const pending = p.sendCode()
  p.onPhoneInput({ detail: { value: '13900000003' } })
  assert.equal(p.data.phone, '13900000002')
  p.onUnload()
  finish({ dev_code: '654321' })
  await pending
  assert.equal(p.data.countdown, 0)
  assert.equal(p.data.devCode, '')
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
  assert.deepEqual(api.list.mock.calls[0].arguments[0], { page: 1, page_size: 20, subject_tag: '数学', review_status: 'new' })
  await p.change(event({ index: 0, action: 'mastered' }))
  assert.deepEqual(api.update.mock.calls[0].arguments, [8, { wrong_reason: '符号', review_status: 'mastered' }])
  await p.change(event({ index: 0, action: 'remove' }))
  assert.deepEqual(api.remove.mock.calls[0].arguments, [8])
  assert.equal(api.list.mock.callCount(), 3)
  p.resetQuestion()
  assert.equal(p.data.source, 'manual')
  assert.equal(p.data.imageUrl, '')
})

test('智脑按日期筛选，笔记去重标签且只展示当前用户服务端记录', async t => {
  const brain = require('../services/brain')
  global.wx = { showToast() {} }
  t.mock.method(brain, 'notes', async () => ({ items: [{ id: 5 }], total: 1 }))
  const p = page('brain')
  await p.tab(event({ tab: 'notes' }))
  t.mock.method(brain, 'saveNote', async data => ({ ...data, id: 11 }))
  p.setData({ title: '例题', markdown: '正文', tags: '代数，方程, 代数' })
  await p.saveNote()
  assert.deepEqual(p.data.note.tags, ['代数', '方程'])
  assert.deepEqual(p.data.notes, [{ id: 5 }])
  brain.notes.mock.mockImplementation(async () => ({ items: [], total: 0 }))
  const other = page('brain')
  await other.tab(event({ tab: 'notes' }))
  assert.deepEqual(other.data.notes, [])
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
  assert.deepEqual(api.upload.mock.calls[0].arguments, ['wxfile://tmp', '未分类', name])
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

test('错因局部保存保留答案展开和其他草稿，状态变更重新筛选', async t => {
  const api = require('../services/solve')
  const p = page('solve')
  const item = { id: 1, review_status: 'new', answer: '2', knowledge_tags: ['方程'] }
  t.mock.method(api, 'list', async () => ({ items: [{ ...item, id: 2 }] }))
  t.mock.method(api, 'update', async () => ({ wrong: { ...item, wrong_reason: '符号' } }))
  p.setData({ filterStatus: 1, wrongs: [item, { id: 2, wrong_reason: '草稿' }] })
  p.toggleAnswer(event({ index: 0 }))
  p.reason({ ...event({ index: 0 }), detail: { value: ' 符号 ' } })
  await p.change(event({ index: 0, action: 'reason' }))
  assert.equal(api.list.mock.callCount(), 0)
  assert.equal(p.data.wrongs[0].wrong_reason, '符号')
  assert.equal(p.data.wrongs[0].expanded, true)
  assert.equal(p.data.wrongs[1].wrong_reason, '草稿')
  await p.change(event({ index: 0, action: 'reviewed' }))
  assert.deepEqual(api.list.mock.calls[0].arguments, [{ page: 1, page_size: 20, review_status: 'new' }])
  assert.deepEqual(p.data.wrongs.map(w => w.id), [2])
})

test('学伴和解题在首帧前或输出中都能停止，保留输入且无错误条', async t => {
  const toasts = []
  global.wx = { showToast: o => toasts.push(o.title) }
  for (const [name, method, field] of [['twin', 'send', 'draft'], ['solve', 'solve', 'question']]) {
    const p = page(name)
    const api = require('../services/' + name)
    t.mock.method(api, method, (_, delta) => {
      let abort
      const promise = new Promise((resolve, reject) => {
        abort = () => reject(Object.assign(Error('取消'), { code: 'ABORTED' }))
      })
      if (name === 'solve') delta('第一步')
      return { promise, abort }
    })
    p.setData({ [field]: ' 保留输入 ' })
    const pending = p[method]()
    p.stop()
    await pending
    assert.equal(p.data[field], ' 保留输入 ')
    assert.equal(p.data.partial, '')
    assert.equal(p.data.error, '')
    assert.equal(p.data.sending || p.data.busy || false, false)
    assert.equal(p.task, null)
  }
  assert.deepEqual(toasts, ['已停止生成', '已停止生成'])
})

test('学伴打开聊天与追加文本滚底，缺失滚动 API 或页面隐藏不报错', async t => {
  const p = page('twin')
  const original = p.setData.bind(p)
  p.setData = (values, done) => { original(values); if (done) done() }
  global.wx = {}
  p.panel(event({ panel: 'chat' }))
  const positions = []
  wx.pageScrollTo = o => positions.push(o.scrollTop)
  p.panel(event({ panel: 'chat' }))
  const api = require('../services/twin')
  t.mock.method(api, 'send', (_, delta) => {
    delta('你好')
    return { promise: Promise.resolve({}) }
  })
  p.setData({ draft: '你好' })
  await p.send()
  assert.equal(positions.length, 3)
  assert.ok(positions.every(top => top > 0))
  p.onHide()
  p.scrollLatest()
  assert.equal(positions.length, 3)
})

test('选图独立入口用 chooseMedia，解题和智脑均在上传前拒绝不支持的格式', async t => {
  const solve = require('../services/solve'), brain = require('../services/brain')
  const s = page('solve'), b = page('brain')
  let path
  global.wx = { showToast() {}, chooseMedia(opts) {
    assert.deepEqual(opts.mediaType, ['image'])
    opts.success({ tempFiles: [{ tempFilePath: path, size: 1024 }] })
  } }
  t.mock.method(solve, 'ocr', async () => ({}))
  t.mock.method(brain, 'upload', async () => ({ parse_status: 'ok' }))
  t.mock.method(brain, 'files', async () => ({ items: [], total: 0 }))
  for (path of ['x.HEIC', 'x.webp', 'x.gif']) {
    await s.photo()
    await b.uploadImage()
    assert.match(s.data.error, /PNG/)
    assert.match(b.data.error, /PNG/)
  }
  assert.equal(solve.ocr.mock.callCount(), 0)
  assert.equal(brain.upload.mock.callCount(), 0)
  path = 'wxfile://tmp/相册.JPG'
  await b.uploadImage()
  assert.deepEqual(brain.upload.mock.calls[0].arguments, [path, '未分类', '相册.JPG'])
})

test('智脑解析退避最多六轮，详情完成更新切片，隐藏和卸载取消轮询', async t => {
  const api = require('../services/brain')
  const p = page('brain')
  const timers = new Map()
  t.mock.method(global, 'setTimeout', (fn, delay) => { timers.set(fn, delay); return fn })
  t.mock.method(global, 'clearTimeout', id => timers.delete(id))
  async function tick(delay) {
    assert.equal(timers.size, 1)
    const [fn, ms] = timers.entries().next().value
    assert.equal(ms, delay)
    timers.delete(fn)
    await fn()
  }
  const item = { id: 6, parse_status: 'parsing' }
  t.mock.method(api, 'files', async () => ({ items: [item], total: 1 }))
  await p.list()
  for (const ms of [2000, 4000, 6000, 6000, 6000, 6000]) await tick(ms)
  assert.equal(timers.size, 0)
  await p.list()
  p.onHide()
  assert.equal(timers.size, 0)
  p.onShow()
  api.files.mock.mockImplementation(async () => ({ items: [{ ...item, parse_status: 'ok' }], total: 1 }))
  await tick(2000)
  assert.equal(p.data.files[0].statusLabel, '已解析')
  assert.equal(timers.size, 0)
  t.mock.method(api, 'file', async () => item)
  await p.fileDetail(event({ id: 6 }))
  api.file.mock.mockImplementation(async () => ({ ...item, parse_status: 'ok', chunks: [{ content: '结果' }] }))
  await tick(2000)
  assert.equal(p.data.parts[0].content, '结果')
  assert.equal(timers.size, 0)
  api.file.mock.mockImplementation(async () => item)
  await p.fileDetail(event({ id: 6 }))
  p.onUnload()
  assert.equal(timers.size, 0)
})

test('首次读取笔记失败可重试，翻页沿用已提交筛选且保留前 20 条', async t => {
  const brain = require('../services/brain')
  t.mock.method(brain, 'notes', async () => { throw Error('offline') })
  const p = page('brain')
  await p.tab(event({ tab: 'notes' }))
  assert.equal(p.data.error, 'offline')
  brain.notes.mock.mockImplementation(async q => ({ items: q.page === 1 ?
    Array.from({ length: 20 }, (_, id) => ({ id })) : [{ id: 20 }], total: 21 }))
  p.setData({ noteKeyword: '数学', tag: '考研' })
  await p.list()
  assert.equal(p.data.more, true)
  p.setData({ noteKeyword: '英语' })
  await p.list(event({ more: true }))
  assert.deepEqual(brain.notes.mock.calls.at(-1).arguments[0], { page: 2, page_size: 20, keyword: '数学', tag: '考研' })
  assert.equal(p.data.notes.length, 21)
  assert.equal(p.data.more, false)
})

test('宫殿按实际落点连续编辑和绑定，覆盖需确认，切回保留复习', async t => {
  const api = require('../services/palace')
  let confirm = false, item
  const app = { globalData: {} }
  global.getApp = () => app
  global.wx = { getStorageSync: () => 'token', showModal: o => o.success({ confirm }) }
  t.mock.method(api, 'room', async () => ({ room: { grid_w: 3, grid_h: 2 }, items: item ? [item] : [] }))
  t.mock.method(api, 'place', async () => (item = { id: 1, grid_x: 2, grid_y: 0, item_type: 'desk', name: '' }))
  t.mock.method(api, 'edit', async (_, patch) => (item = { ...item, ...patch }))
  t.mock.method(api, 'link', async (_, patch) => (item = { ...item, ...patch }))
  const p = page('palace')
  await p.load()
  p.choose(event({ index: 0 }))
  await p.place()
  assert.equal(p.data.selected.index, 2)
  p.move()
  await p.choose(event({ index: 5 }))
  assert.equal(p.data.selected.index, 5)
  p.setData({ pending: { type: 'file', id: 3 } })
  await p.bindSource()
  assert.equal(p.data.selected.item.link_id, 3)
  p.setData({ pending: { type: 'note', id: 4 } })
  await p.bindSource()
  assert.equal(api.link.mock.callCount(), 1)
  assert.equal(p.data.pending.id, 4)
  confirm = true
  await p.bindSource()
  assert.equal(p.data.selected.item.link_id, 4)
  p.setData({ review: { title: '继续阅读' } })
  await p.onShow()
  assert.equal(p.data.selected.index, 5)
  assert.equal(p.data.review.title, '继续阅读')
})

test('计时按结束日统计，服务端筛选忽略晚到响应，自由专注关闭设置', async t => {
  const api = require('../services/api')
  const p = page('timer')
  t.mock.method(p, 'loadMonth', () => {})
  t.mock.method(api, 'getStats', async () => ({}))
  let finish
  const row = { id: 1, status: 'completed', start_at: '2000-01-01T00:00:00Z', end_at: new Date().toISOString(), duration_sec: 120 }
  t.mock.method(api, 'listSessions', ({ subject_tag }) => subject_tag === '数学'
    ? new Promise(resolve => { finish = resolve }) : Promise.resolve({ items: [{ ...row, subject_tag }] }))
  await p.loadStats()
  assert.equal(p.data.bars.at(-1).minutes, 2)
  const pending = p.filterChange({ detail: { value: 2 } })
  await p.filterChange({ detail: { value: 3 } })
  finish({ items: [] })
  await pending
  assert.deepEqual(api.listSessions.mock.calls.at(-1).arguments, [{ limit: 50, subject_tag: '英语' }])
  assert.equal(p.data.filtered[0].subject_tag, '英语')
  p.settings()
  p.modeTap(event({ key: 'focus' }))
  assert.equal(p.data.setting, false)
})

test('过期登录提示，资料校验和退出确认', async () => {
  const app = { globalData: { token: 'test' } }
  global.getApp = () => app
  let toast, confirm = false
  global.wx = { getStorageSync() {}, showToast: o => { toast = o.title },
    showModal: o => o.success({ confirm }), removeStorageSync() {}, reLaunch() {} }
  page('login').onLoad({ expired: '1' })
  assert.equal(toast, '登录已过期，请重新登录')
  const p = page('me')
  p.setData({ draft: { nickname: '  ' } })
  await p.save()
  assert.match(p.data.error, /昵称/)
  p.setData({ draft: { nickname: '姓名', avatar_url: 'ftp://x' } })
  await p.save()
  assert.match(p.data.error, /头像/)
  p.logout()
  assert.equal(app.globalData.token, 'test')
  confirm = true
  p.logout()
  assert.equal(app.globalData.token, '')
})

test('问卷 Q9 量表下一题不误跳过，主动跳过清空答案', () => {
  let q, toast
  global.Component = def => { q = { ...def.methods, data: def.data, answers: {}, setData: patch => Object.assign(q.data, patch) } }
  global.wx = { setStorageSync() {}, showToast: o => { toast = o.title } }
  require('../components/questionnaire/index')
  q.showQuestion(8)
  assert.equal(q.data.scale, true)
  q.nextTap(event({}))
  assert.equal(q.data.index, 8)
  assert.match(toast, /请选择/)
  q.choose(event({ index: 3 }))
  assert.equal(q.answers.Q9, 4)
  q.skipTap(event({}))
  assert.equal(q.data.index, 9)
  assert.equal(q.answers.Q9, undefined)
})

test('三个入口共用九科，高数恢复为数学，未知写入回退未分类', () => {
  const { subjects, subjectOf } = require('../utils/subjects')
  assert.equal(subjects.length, 9)
  assert.deepEqual(page('brain').data.subjectLabels, page('timer').data.filterSubjects)
  const p = page('solve')
  assert.deepEqual(p.data.subjects, subjects)
  p.setData({ wrongs: [{ subject_tag: ' 高数 ', question_text: '求导' }] })
  p.redo(event({ index: 0 }))
  assert.equal(p.data.subject, '数学')
  assert.equal(subjectOf('未定义科目'), '未分类')
})

test('设备下线先确认，其他设备刷新，当前设备清理会话', async t => {
  const account = require('../services/account')
  const p = page('me'), app = { globalData: { token: 'token' } }
  let confirm, route, removed
  global.getApp = () => app
  global.wx = { getStorageSync: k => k === 'token' ? 'token' : 'self', showModal: o => { confirm = o.success },
    removeStorageSync: k => { removed = k }, reLaunch: o => { route = o.url } }
  const items = [{ id: 5, device_id: 'self' }, { id: 8, device_id: 'other' }]
  t.mock.method(account, 'devices', async () => ({ items }))
  t.mock.method(account, 'revoke', async id => items.splice(items.findIndex(i => i.id === id), 1))
  await p.loadDevices()
  assert.equal(p.data.devices[0].current, true)
  p.revoke(event({ id: 8 }))
  await confirm({ confirm: false })
  assert.equal(account.revoke.mock.callCount(), 0)
  p.revoke(event({ id: 8 }))
  await confirm({ confirm: true })
  assert.equal(p.data.devices.length, 1)
  assert.equal(removed, undefined)
  p.revoke(event({ id: 5 }))
  await confirm({ confirm: true })
  assert.equal(removed, 'token')
  assert.equal(app.globalData.token, '')
  assert.equal(route, '/pages/login/index')
})

test('笔记冲突保留正文和版本，另存不会覆盖原件', async t => {
  const api = require('../services/brain'), p = page('brain')
  global.wx = { showToast() {} }
  p.setData({ note: { id: 2, title: '标题', content_md: '旧', tags: ['标签'], version: 3 } })
  await p.editNote()
  p.setData({ markdown: '草稿' })
  t.mock.method(api, 'updateNote', async () => { throw Object.assign(Error(), { code: 'NOTE_VERSION_CONFLICT' }) })
  t.mock.method(api, 'saveNote', async payload => ({ ...payload, id: 3 }))
  await p.saveNote()
  assert.equal(api.updateNote.mock.calls[0].arguments[1].version, 3)
  assert.equal(p.data.conflict, true)
  assert.equal(p.data.markdown, '草稿')
  await p.saveNote(event({ copy: true }))
  assert.equal(api.updateNote.mock.callCount(), 1)
  assert.equal(p.data.note.id, 3)
  assert.equal(p.data.note.content_md, '草稿')
})

test('删除笔记、文件需二次确认，成功后清空引用及详情', async t => {
  const api = require('../services/brain')
  for (const [key, remove] of [['file', 'removeFile'], ['note', 'removeNote']]) {
    const p = page('brain')
    let yes = false
    global.wx = { showModal: o => o.success({ confirm: yes }), showToast() {} }
    t.mock.method(api, remove, async () => ({}))
    t.mock.method(api, key + 's', async () => ({ items: [], total: 0 }))
    p.setData({ tab: key + 's', [key]: { id: 1, title: '资料' }, citations: [{ source_id: 1 }] })
    await p.removeResource()
    assert.equal(api[remove].mock.callCount(), 0)
    yes = true
    await p.removeResource()
    assert.equal(p.data[key], null)
    assert.equal(api[remove].mock.calls[0].arguments[0], 1)
    assert.deepEqual(p.data.citations, [])
  }
})

test('问答可定位到文件第 12 段、笔记及返回原答案', async t => {
  const api = require('../services/brain'), p = page('brain')
  const citations = [{ source_type: 'file', source_id: 8, seq: 12 }, { source_type: 'note', source_id: 9 }]
  t.mock.method(api, 'chat', (payload, delta) => {
    delta('回答')
    return { promise: Promise.resolve({ answer: '回答', citations }) }
  })
  t.mock.method(api, 'file', async id => ({ id, chunks: Array.from({ length: 15 }, (_, seq) => ({ seq })) }))
  t.mock.method(api, 'note', async id => ({ id }))
  p.setData({ tab: 'chat', question: ' 导数 ' })
  await p.ask()
  assert.deepEqual(api.chat.mock.calls[0].arguments[0], { question: '导数', scope: 'all' })
  await p.citation(event({ index: 0 }))
  assert.equal(p.data.offset, 10)
  assert.equal(p.data.parts[2].seq, 12)
  p.closeFile()
  assert.equal(p.data.tab, 'chat')
  await p.citation(event({ index: 1 }))
  assert.equal(p.data.note.id, 9)
  p.closeNote()
  assert.equal(p.data.answer, '回答')
})

test('问答切走停止，晚到结果不会覆盖新问题', async t => {
  const api = require('../services/brain'), p = page('brain')
  let resolveOld, aborted
  t.mock.method(api, 'chat', () => ({ promise: new Promise(resolve => { resolveOld = resolve }), abort() { aborted = true } }))
  p.setData({ tab: 'chat', question: '旧' })
  const pending = p.ask()
  p.onHide()
  assert.equal(aborted, true)
  p.onShow()
  api.chat.mock.mockImplementation(() => ({ promise: Promise.resolve({ answer: '未找到', citations: [] }) }))
  p.setData({ question: '新' })
  await p.ask()
  resolveOld({ answer: '旧的回答', citations: [{}] })
  await pending
  assert.equal(p.data.answer, '未找到')
  assert.deepEqual(p.data.citations, [])
})

test('学伴隐藏时清空检索，关闭个性化不显示内容', async t => {
  const api = require('../services/twin'), p = page('twin')
  let finish
  t.mock.method(api, 'memory', () => new Promise(resolve => { finish = resolve }))
  p.setData({ query: '复习' })
  const pending = p.searchMemory()
  p.onHide()
  finish({ personalized_enabled: true, items: [{ content: '旧' }] })
  await pending
  assert.equal(p.data.memories, null)
  assert.equal(p.data.query, '')
  api.memory.mock.mockImplementation(async () => ({ personalized_enabled: false, items: [{}] }))
  p.setData({ query: '复习' })
  await p.searchMemory()
  assert.equal(p.data.memories, null)
  assert.match(p.data.memoryError, /已关闭/)
})

test('静默期不展示关怀，点击一次只上报一次', async t => {
  const api = require('../services/twin'), p = page('twin')
  const result = { push_enabled: true, suppressed_reason: 'quiet_hours', items: [{ id: 9, content: '休息' }] }
  t.mock.method(api, 'proactive', async () => result)
  t.mock.method(api, 'intimacy', async () => ({ intimacy: 5 }))
  await p.loadCare()
  assert.equal(p.data.care, null)
  result.suppressed_reason = null
  await p.loadCare()
  await Promise.all([p.openCare(), p.openCare()])
  assert.equal(p.data.topic, '休息')
  assert.equal(api.intimacy.mock.callCount(), 1)
  assert.deepEqual(api.intimacy.mock.calls[0].arguments, ['proactive_click'])
})

test('解题历史按科目分页，回看只读详情，无需重新求解', async t => {
  const api = require('../services/solve'), p = page('solve')
  t.mock.method(api, 'history', async q => ({ items: [{ id: q.page, question_text: '方程', subject_tag: '数学' }], total: 2 }))
  t.mock.method(api, 'detail', async id => ({ id, solution_steps: [], knowledge_tags: [], needs_review: false, final_answer: '2' }))
  await p.openHistory()
  await p.historyFilter({ detail: { value: 2 } })
  await p.historyPage(event({ more: true }))
  assert.deepEqual(api.history.mock.calls[2].arguments[0], { page: 2, page_size: 20, subject_tag: '数学' })
  await p.selectHistory(event({ index: 1 }))
  assert.equal(p.data.drawer, false)
  assert.equal(p.data.result.id, 2)
  assert.equal(p.data.subject, '数学')
})

test('OCR 保留公式字面量与照片来源，改题后清空提示', () => {
  const p = page('solve')
  p.setData({ uncertain: ['x^2'], source: 'photo', imageUrl: 'img', hints: ['旧题'] })
  p.input({ detail: { value: 'x^2 + x^2' } })
  assert.deepEqual(p.data.proof.map(x => x.uncertain), [true, false, true])
  assert.equal(p.data.imageUrl, 'img')
  assert.deepEqual(p.data.hints, [])
})

test('识图超额的 200 占位不提交模型，手动输入仍保留照片', async t => {
  const api = require('../services/solve'), p = page('solve')
  global.wx = { chooseMedia: opts => opts.success({ tempFiles: [{ tempFilePath: 'photo.jpg', size: 2000 }] }) }
  t.mock.method(api, 'ocr', async () => ({
    image_url: 'photo-url', question_text: '【拍照识题占位】请核对或补充题干后点击求解（今日识图额度已用完，已保留原图归档）',
    uncertain_segments: []
  }))
  t.mock.method(api, 'hint', async () => ({}))
  t.mock.method(api, 'solve', () => ({}))
  await p.photo()
  await p.hint()
  await p.solve()
  assert.equal(p.data.question, '')
  assert.match(p.data.error, /额度/)
  assert.equal(api.solve.mock.callCount() + api.hint.mock.callCount(), 0)
  p.input({ detail: { value: '求极限' } })
  assert.equal(p.data.imageUrl, 'photo-url')
  assert.equal(p.data.error, '')
})

test('简单公式转写上下标，复杂公式无损保留，不改变原题', () => {
  const { readableMath } = require('../utils/mathText')
  assert.equal(readableMath('$x^2 - 7x + 12 = 0$'), 'x² - 7x + 12 = 0')
  assert.equal(readableMath('$x_1=3$，$x_{2}=4$'), 'x₁=3，x₂=4')
  assert.equal(readableMath('$12$，$\\Delta=b^2-4ac$'), '12，Δ=b²-4ac')
  const complex = '$x=\\frac{a}{b}$'
  assert.equal(readableMath(complex), complex)
  assert.equal(readableMath('从 $5 到 $6'), '从 $5 到 $6')
})

test('错题更新后翻页去重，跨页重叠不会丢失当前草稿', async t => {
  const api = require('../services/solve'), p = page('solve')
  t.mock.method(api, 'list', async q => ({ items: q.page === 1 ? [{ id: 1 }] : [{ id: 1 }, { id: 2 }], total: 2 }))
  await p.list()
  p.reason({ ...event({ index: 0 }), detail: { value: '草稿' } })
  await p.list(event({ more: true }))
  assert.deepEqual(p.data.wrongs.map(w => w.id), [1, 2])
  assert.equal(p.data.wrongs[0].wrong_reason, '草稿')
})

test('提示总层数错误不得推进，已完成的会话不重复调用求解', async t => {
  const api = require('../services/solve'), p = page('solve')
  t.mock.method(api, 'hint', async () => ({ session_id: 10, level: 1, total_levels: 2, hint: '错误层数' }))
  t.mock.method(api, 'solve', () => ({}))
  p.setData({ question: '测试' })
  await p.hint()
  assert.match(p.data.error, /不完整/)
  assert.deepEqual(p.data.hints, [])
  p.setData({ sessionId: 4 })
  await p.solve()
  assert.equal(api.solve.mock.callCount(), 0)
})

test('分层提示只取当前层，不提前展示答案，最多三次', async t => {
  const api = require('../services/solve'), p = page('solve')
  p.setData({ question: '方程' })
  t.mock.method(api, 'hint', async ({ level }) => ({ level, session_id: 1, total_levels: 3, hint: String(level), final_answer: '不可展示' }))
  for (let n = 0; n < 4; n++) await p.hint()
  assert.equal(api.hint.mock.callCount(), 3)
  assert.deepEqual(api.hint.mock.calls[1].arguments[0], { level: 2, session_id: 1 })
  assert.deepEqual(p.data.hints, ['1', '2', '3'])
  assert.equal(p.data.result, null)
})

test('错题追加分页保留草稿，旧版无 total 则不再翻页', async t => {
  const api = require('../services/solve'), p = page('solve')
  t.mock.method(api, 'list', async q => ({ items: [{ id: q.page }], total: q.page === 1 ? 2 : undefined }))
  await p.list()
  assert.equal(p.data.more, true)
  p.reason({ ...event({ index: 0 }), detail: { value: '符号' } })
  await p.list(event({ more: true }))
  assert.equal(p.data.wrongs[0].wrong_reason, '符号')
  assert.equal(p.data.wrongs[1].id, 2)
  assert.equal(p.data.more, false)
})

test('解绑奖励物品仅解除关联，保留物品', async t => {
  const api = require('../services/palace'), p = page('palace')
  global.wx = { showModal: o => o.success({ confirm: true }) }
  const item = { id: 1, grid_x: 0, grid_y: 0, is_reward: true, link_id: 2 }
  t.mock.method(api, 'link', async (id, data) => Object.assign(item, data))
  t.mock.method(api, 'room', async () => ({ room: { grid_w: 1, grid_h: 1 }, items: [item] }))
  await p.load(item)
  await p.unbind()
  assert.deepEqual(api.link.mock.calls[0].arguments, [1, { link_type: 'none', link_id: null }])
  assert.equal(p.data.selected.item.is_reward, true)
  assert.equal(p.data.selected.item.link_id, null)
})

test('主题锁定不切换，服务拒绝保留原主题，奖励待补发', async t => {
  const api = require('../services/palace'), p = page('palace')
  p.setData({ room: { theme: 'library' }, themes: [{ id: 'forest', unlocked: false }, { id: 'ocean', unlocked: true }] })
  t.mock.method(api, 'theme', async () => { throw Object.assign(Error(), { code: 'PALACE_THEME_LOCKED' }) })
  await p.applyTheme(event({ index: 0 }))
  assert.equal(api.theme.mock.callCount(), 0)
  await p.applyTheme(event({ index: 1 }))
  assert.equal(p.data.room.theme, 'library')
  assert.match(p.data.panelError, /未解锁/)
  api.theme.mock.mockImplementation(async theme => ({ room: { theme } }))
  await p.applyTheme(event({ index: 1 }))
  assert.equal(p.data.room.theme, 'ocean')
  t.mock.method(api, 'rewards', async () => ({ items: [{ status: 'pending_slot' }] }))
  await p.showRewards()
  assert.equal(p.data.rewards[0].status, 'pending_slot')
})

test('当日只上报一次登录，疲惫时过滤催学消息', async t => {
  const api = require('../services/twin'), p = page('twin')
  t.mock.method(api, 'intimacy', async () => ({}))
  t.mock.method(api, 'profile', async () => ({}))
  t.mock.method(api, 'mood', async () => ({ reduce_push: true }))
  t.mock.method(api, 'proactive', async () => ({ push_enabled: true, items: [{ id: 8, scene: 'study' }] }))
  await p.dailyProfile('2026-12-22')
  await p.dailyProfile('2026-12-22')
  assert.equal(api.intimacy.mock.callCount(), 1)
  await p.refreshMood()
  await p.loadCare()
  assert.equal(p.data.care, null)
})

test('未上线端点失败保留原题、原关联和主题', async t => {
  const solve = require('../services/solve'), palace = require('../services/palace')
  const p = page('solve'), room = page('palace')
  const offline = async () => { throw Object.assign(Error('正在接入'), { status: 501 }) }
  t.mock.method(solve, 'history', offline)
  t.mock.method(solve, 'hint', offline)
  t.mock.method(palace, 'rewards', offline)
  t.mock.method(palace, 'link', async () => { throw Object.assign(Error(), { status: 422 }) })
  p.setData({ question: '原题' })
  await p.openHistory()
  assert.equal(p.data.historyError, '正在接入')
  p.closeHistory()
  await p.hint()
  assert.equal(p.data.question, '原题')
  assert.deepEqual(p.data.hints, [])
  global.wx = { showModal: o => o.success({ confirm: true }) }
  room.setData({ selected: { item: { id: 12, link_id: 4 } }, room: { theme: 'library' } })
  await room.unbind()
  assert.equal(room.data.selected.item.link_id, 4)
  assert.match(room.data.error, /尚不支持/)
  await room.showRewards()
  assert.equal(room.data.panelError, '正在接入')
  assert.equal(room.data.room.theme, 'library')
})
