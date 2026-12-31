const test = require('node:test')
const assert = require('node:assert/strict')
const account = require('../services/account')
const api = require('../services/api')
const { serverNow } = require('../services/request')
const event = dataset => ({ currentTarget: { dataset } })
const panel = event({ panel: 'rights' })
const deletion = event({ tab: 'delete' })
const history = event({ tab: 'history' })
const keys = ['account', 'timer', 'twin', 'brain', 'solve', 'palace']

function page() {
  let definition
  global.Page = def => { definition = def }
  delete require.cache[require.resolve('../pages/me/index')]
  require('../pages/me/index')
  return { ...definition, data: structuredClone(definition.data),
    setData(patch) { Object.assign(this.data, patch) } }
}

function setup(t, items = []) {
  const p = page()
  const fs = {
    files: {}, readdirSync: () => [], unlinkSync(name) { delete this.files[name] },
    writeFileSync(name, content) { this.files[name] = content }
  }
  global.wx = { token: 'session', env: { USER_DATA_PATH: 'wxfile://usr' },
    getStorageSync: () => wx.token, getFileSystemManager: () => fs,
    saveFileToDisk: o => o.success(), shareFileMessage: o => o.success(), showToast() {},
    showModal: o => o.success({ confirm: true }) }
  t.mock.method(account, 'dataRequests', async () => ({ items, total: items.length }))
  p.data.user = { id: 9 }
  return { p, fs }
}
function snapshot(modules) {
  return { export_data: { format: 'json', generated_at: new Date().toISOString(), modules } }
}
function cooling() {
  return { id: 7, request_type: 'delete', status: 'cooling_off',
    scheduled_at: new Date(serverNow() + 7 * 86400000).toISOString() }
}

test('账号已不存在时保留重试和退出路径，旧确认框不能退出新会话', async t => {
  const { p } = setup(t)
  p.data.user = null
  t.mock.method(api, 'getMe', async () => { throw Object.assign(new Error('用户不存在'), { status: 404 }) })
  t.mock.method(api, 'getProfile', async () => ({}))
  await p.load()
  assert.equal(p.data.error, '用户不存在')
  assert.equal(p.data.user, null)
  let finish, url
  const app = { globalData: { token: 'new' } }
  global.getApp = () => app
  wx.showModal = o => { finish = o.success }
  wx.removeStorageSync = () => { wx.token = '' }
  wx.reLaunch = opts => { url = opts.url }
  p.logout()
  wx.token = 'new'
  finish({ confirm: true })
  assert.equal(wx.token, 'new')
  p.logout()
  finish({ confirm: true })
  assert.equal(wx.token, '')
  assert.equal(app.globalData.token, '')
  assert.equal(url, '/pages/login/index')
})

test('ACC-08 冷启动仅清理上次未释放的导出临时文件，文件系统异常不影响正常登录', t => {
  const { fs } = setup(t)
  let app
  global.App = definition => { app = definition }
  delete require.cache[require.resolve('../app')]
  require('../app')
  const files = ['Karo-export-1794839308201-87.json', 'Karo-export-a-1.json', 'Karo-export-1-2.json.bak',
    'Karo-export-1-2.json.zip', 'notes.json']
  const deleted = []
  fs.readdirSync = () => files
  fs.unlinkSync = path => deleted.push(path)
  wx.getStorageSync = key => key === 'tokenBase' ? app.globalData.baseUrl : 'session'
  app.onLaunch()
  assert.deepEqual(deleted, [wx.env.USER_DATA_PATH + '/' + files[0]])
  fs.readdirSync = () => { throw Error('no access') }
  app.globalData.token = ''
  app.onLaunch()
  assert.equal(app.globalData.token, 'session')
})

test('ACC-08 四个接口使用统一鉴权与时区，导出延长超时，撤回可以空对象提交', async () => {
  const calls = []
  global.getApp = () => ({ globalData: { baseUrl: 'https://example.test/api/v1' } })
  global.wx = { getStorageSync: () => 'test', request(o) {
    assert.ok(o.header['X-Client-Timezone'])
    assert.equal(o.header.Authorization, 'Bearer test')
    calls.push([o.method, o.url.split('/account/')[1], o.data, o.timeout])
    o.success({ statusCode: 200, data: { data: {} } })
  } }
  await account.dataExport({ format: 'json', include_modules: keys })
  await account.dataRequests({ request_type: 'delete', page: 1 })
  await account.deleteRequest({ confirm_text: '确认注销' })
  await account.deleteCancel()
  assert.deepEqual(calls, [
    ['POST', 'data-export', { format: 'json', include_modules: keys }, 60000],
    ['GET', 'data-requests', { request_type: 'delete', page: 1 }, 15000],
    ['POST', 'delete-request', { confirm_text: '确认注销' }, 15000],
    ['POST', 'delete-request/cancel', {}, 15000]
  ])
})

test('ACC-08 模块可单选，未选时不发请求，冷静期仍可导出，原文不进入渲染层', async t => {
  const { p, fs } = setup(t, [cooling()])
  const data = snapshot({ brain: { truncated: true, notes: ['秘密笔记'] } })
  t.mock.method(account, 'dataExport', async () => data)
  await p.open(panel)
  assert.equal(p.data.picked, 6)
  p.chooseExports(event({}))
  await p.generateExport()
  assert.equal(account.dataExport.mock.callCount(), 0)
  p.chooseExports(event({ key: 'brain' }))
  await Promise.all([p.generateExport(), p.generateExport()])
  assert.equal(account.dataExport.mock.callCount(), 1)
  assert.deepEqual(account.dataExport.mock.calls[0].arguments[0], { format: 'json', include_modules: ['brain'] })
  assert.equal(p.data.snapshot.truncated, '智脑')
  assert.equal(JSON.stringify(p.data).includes('秘密笔记'), false)
  assert.deepEqual(fs.files, {})
  let sent
  wx.shareFileMessage = o => { sent = fs.files[o.filePath]; o.fail({ errMsg: 'fail cancel' }) }
  await p.sendExport(event({}))
  assert.deepEqual(JSON.parse(sent), data.export_data)
  assert.deepEqual(fs.files, {})
  assert.ok(p.data.snapshot)
  assert.equal(p.data.rightsError, '')
  wx.saveFileToDisk = o => { sent = fs.files[o.filePath]; o.success() }
  await p.sendExport(event({ save: true }))
  assert.deepEqual(fs.files, {})
  assert.equal(p.rights.json, null)
  assert.equal(p.data.snapshot, null)
  p.onUnload()
})

test('ACC-08 写入失败可重试，离开面板销毁敏感数据，过期文件按前缀精确清理', async t => {
  const { p, fs } = setup(t)
  t.mock.method(account, 'dataExport', async () => snapshot(Object.fromEntries(keys.map(k => [k, {}]))))
  fs.files = { 'wxfile://usr/Karo-export-123-1.json': 'secret', 'wxfile://usr/user.json': 'mine' }
  fs.readdirSync = () => ['Karo-export-123-1.json', 'user.json']
  await p.open(panel)
  assert.deepEqual(fs.files, { 'wxfile://usr/user.json': 'mine' })
  await p.generateExport()
  const s = p.rights
  fs.writeFileSync = () => { throw new Error('disk full') }
  await p.sendExport(event({ save: true }))
  assert.ok(p.data.snapshot)
  assert.match(p.data.rightsError, /重试/)
  assert.equal(p.data.busy, false)
  p.close()
  assert.equal(s.json, null)
  assert.equal(p.data.snapshot, null)
})

test('ACC-08 客户端能力不足时不创建无用申请，服务端返回超出选择范围的数据时拒绝发送', async t => {
  const { p } = setup(t)
  t.mock.method(account, 'dataExport', async () => snapshot({ brain: {}, account: {} }))
  delete wx.saveFileToDisk
  delete wx.shareFileMessage
  await p.open(panel)
  await p.generateExport()
  assert.equal(account.dataExport.mock.callCount(), 0)
  wx.shareFileMessage = () => assert.fail('未选模块不得发送')
  await p.open(panel)
  p.chooseExports(event({}))
  p.chooseExports(event({ key: 'brain' }))
  await p.generateExport()
  assert.equal(p.data.snapshot, null)
  assert.match(p.data.rightsError, /模块/)
  await p.sendExport(event({}))
})

test('ACC-08 先读取最新注销状态，需输入完整确认文字并确认弹窗，防止重复申请和撤回', async t => {
  const { p } = setup(t)
  const active = cooling()
  t.mock.method(account, 'deleteRequest', async () => active)
  t.mock.method(account, 'deleteCancel', async () => ({ ...active, status: 'cancelled' }))
  await p.open(panel)
  assert.deepEqual(account.dataRequests.mock.calls[0].arguments[0], { request_type: 'delete', page: 1, page_size: 1 })
  await p.rightsTabChange(deletion)
  await p.changeDeletion()
  assert.match(p.data.rightsError, /确认注销/)
  p.rightsInput({ ...event({ key: 'confirmation' }), detail: { value: '确认注销' } })
  p.rightsInput({ ...event({ key: 'reason' }), detail: { value: '  申请原因  ' } })
  wx.showModal = o => o.success({ confirm: false })
  await p.changeDeletion()
  assert.equal(account.deleteRequest.mock.callCount(), 0)
  wx.showModal = o => o.success({ confirm: true })
  await Promise.all([p.changeDeletion(), p.changeDeletion()])
  assert.equal(account.deleteRequest.mock.callCount(), 1)
  assert.deepEqual(account.deleteRequest.mock.calls[0].arguments[0], { confirm_text: '确认注销', reason: '申请原因' })
  assert.ok(p.data.cooling.active)
  assert.equal(p.data.confirmation, '')
  assert.equal(p.data.reason, '')
  p.setData({ reason: '保留账号' })
  await Promise.all([p.changeDeletion(), p.changeDeletion()])
  assert.equal(account.deleteCancel.mock.callCount(), 1)
  assert.deepEqual(account.deleteCancel.mock.calls[0].arguments[0], { reason: '保留账号' })
  assert.equal(p.data.cooling, null)
})

test('ACC-08 异机申请、更换申请、撤回时清空旧输入，原申请正常刷新保留草稿', async t => {
  const items = []
  const { p } = setup(t, items)
  await p.open(panel)
  await p.rightsTabChange(deletion)
  const draft = { confirmation: '确认注销', reason: '我的注销原因' }
  p.setData(draft)
  await p.onShow()
  assert.equal(p.data.reason, draft.reason)
  assert.equal(p.data.confirmation, draft.confirmation)
  items.push(cooling())
  await p.onShow()
  assert.equal(p.data.reason, '')
  assert.equal(p.data.confirmation, '')
  p.setData({ reason: '撤回第一个申请' })
  await p.onShow()
  assert.equal(p.data.reason, '撤回第一个申请')
  items[0] = { ...cooling(), id: 21 }
  await p.onShow()
  assert.equal(p.data.cooling.id, 21)
  assert.equal(p.data.reason, '')
  p.setData({ reason: '撤回第二个申请' })
  items[0].status = 'cancelled'
  await p.onShow()
  assert.equal(p.data.cooling, null)
  assert.equal(p.data.reason, '')
  assert.equal(p.data.confirmation, '')
})

test('ACC-08 注销提交超时但实际已受理，重新查状态不能把注销原因预填到撤回表单', async t => {
  const items = []
  const { p } = setup(t, items)
  await p.open(panel)
  await p.rightsTabChange(deletion)
  p.setData({ confirmation: '确认注销', reason: '仅供申请使用' })
  t.mock.method(account, 'deleteRequest', async () => {
    items.push(cooling())
    throw Error('网络中断')
  })
  await p.changeDeletion()
  assert.equal(account.deleteRequest.mock.callCount(), 1)
  assert.ok(p.data.cooling.active)
  assert.equal(p.data.reason, '')
  assert.equal(p.data.confirmation, '')
  p.onUnload()
})

test('ACC-08 注销冲突仅重新查状态，不重发；过期或截止时间缺失均不可操作', async t => {
  const { p } = setup(t)
  t.mock.method(account, 'deleteRequest', async () => { throw Object.assign(new Error('conflict'), { status: 409 }) })
  t.mock.method(account, 'deleteCancel', async () => assert.fail('已过期，不能撤回'))
  await p.open(panel)
  await p.rightsTabChange(deletion)
  p.setData({ confirmation: '确认注销' })
  const item = { ...cooling(), scheduled_at: new Date(serverNow() - 1000).toISOString() }
  account.dataRequests.mock.mockImplementation(async () => ({ items: [item] }))
  await p.changeDeletion()
  assert.equal(account.deleteRequest.mock.callCount(), 1)
  assert.match(p.data.rightsError, /已变更/)
  assert.equal(p.data.cooling.active, false)
  await p.changeDeletion()
  item.scheduled_at = null
  await p.checkDeletion()
  assert.ok(p.data.checkError)
  await p.changeDeletion()
  assert.equal(account.deleteCancel.mock.callCount(), 0)
  assert.equal(account.deleteRequest.mock.callCount(), 1)
})

test('ACC-08 状态读取失败时禁用注销，确认弹窗期间退出账号不得提交', async t => {
  const { p } = setup(t)
  t.mock.method(account, 'deleteRequest', async () => assert.fail('不应提交'))
  await p.open(panel)
  account.dataRequests.mock.mockImplementation(async () => { throw new Error('offline') })
  await p.rightsTabChange(deletion)
  p.setData({ confirmation: '确认注销' })
  await p.changeDeletion()
  assert.ok(p.data.checkError)
  account.dataRequests.mock.mockImplementation(async () => ({ items: [{ request_type: 'delete', status: 'pending' }] }))
  await p.checkDeletion()
  assert.ok(p.data.checkError)
  account.dataRequests.mock.mockImplementation(async () => ({ items: [] }))
  await p.checkDeletion()
  wx.showModal = o => { wx.token = 'other'; o.success({ confirm: true }) }
  await p.changeDeletion()
  assert.equal(account.deleteRequest.mock.callCount(), 0)
  t.mock.method(api, 'getMe', async () => ({ id: 13 }))
  t.mock.method(api, 'getProfile', async () => ({ personality: [], habits: [], aesthetic: [], weakness: [], emotion_tendency: [] }))
  await p.onShow()
  assert.equal(p.data.panel, '')
  assert.equal(p.data.user.id, 13)
  assert.equal(p.data.busy, false)
})

test('ACC-08 撤回弹窗停留到冷静期截止，按服务端时钟复核并拒绝提交', async t => {
  const active = cooling()
  const { p } = setup(t, [active])
  t.mock.method(account, 'deleteCancel', async () => assert.fail('截止后不能撤回'))
  await p.open(panel)
  await p.rightsTabChange(deletion)
  p.setData({ reason: '字'.repeat(201) })
  await p.changeDeletion()
  assert.match(p.data.rightsError, /200/)
  p.setData({ reason: '' })
  wx.showModal = o => {
    t.mock.method(Date, 'now', () => Date.parse(active.scheduled_at) + 1)
    o.success({ confirm: true })
  }
  await p.changeDeletion()
  assert.equal(account.deleteCancel.mock.callCount(), 0)
  assert.equal(p.data.cooling.active, false)
  assert.equal(p.data.busy, false)
})

test('ACC-08 记录翻页失败保留旧内容并能重试，跨页去重后显示撤回状态', async t => {
  const { p } = setup(t)
  await p.open(panel)
  const rows = Array.from({ length: 10 }, (_, i) => ({ id: 12 - i, request_type: 'export', status: 'ready' }))
  account.dataRequests.mock.mockImplementation(async () => ({ items: rows, total: 11 }))
  await p.rightsTabChange(history)
  account.dataRequests.mock.mockImplementation(async () => { throw new Error('网络中断') })
  await p.loadRecords(event({ more: true }))
  assert.equal(p.data.records.length, 10)
  assert.equal(p.data.recordsPage, 1)
  assert.equal(p.data.retryMore, true)
  assert.equal(p.data.recordsError, '网络中断')
  const cancelled = { ...cooling(), id: 2, status: 'cancelled', cancelled_at: new Date().toISOString() }
  account.dataRequests.mock.mockImplementation(async () => ({ items: [rows[9], cancelled], total: 12 }))
  await p.loadRecords(event({ more: true }))
  assert.equal(p.data.records.length, 11)
  assert.equal(p.data.recordsMore, false)
  assert.equal(p.data.records[10].state, '已撤回')
})

test('ACC-08 记录翻页防重入，旧回包不覆盖刷新后的列表，关闭后不回填', async t => {
  const { p } = setup(t)
  await p.open(panel)
  const record = id => ({ id, request_type: 'export', status: 'ready', result_summary: { modules: ['brain'] } })
  account.dataRequests.mock.mockImplementation(async () => ({ items: [record(12)], total: 11 }))
  await p.rightsTabChange(history)
  assert.ok(p.data.recordsMore)
  assert.equal(p.data.records[0].details, '智脑')
  let resolve
  account.dataRequests.mock.mockImplementation(() => new Promise(r => { resolve = r }))
  const old = p.loadRecords(event({ more: true }))
  await p.loadRecords(event({ more: true }))
  assert.equal(account.dataRequests.mock.callCount(), 3)
  assert.deepEqual(account.dataRequests.mock.calls[2].arguments[0], { page: 2, page_size: 10 })
  account.dataRequests.mock.mockImplementation(async () => ({ items: [record(20)], total: 1 }))
  await p.loadRecords()
  resolve({ items: [record(11)], total: 11 })
  await old
  assert.deepEqual(p.data.records.map(r => r.id), [20])
  account.dataRequests.mock.mockImplementation(() => new Promise(r => { resolve = r }))
  const pending = p.loadRecords()
  p.close()
  resolve({ items: [record(19)], total: 1 })
  await pending
  assert.deepEqual(p.data.records, [])
})

test('ACC-08 跨账号不展示导出结果，卸载页面后不处理原生文件回调', async t => {
  const { p, fs } = setup(t)
  let resolve
  t.mock.method(account, 'dataExport', () => new Promise(r => { resolve = r }))
  await p.open(panel)
  const pending = p.generateExport()
  wx.token = 'other'
  const data = snapshot(Object.fromEntries(keys.map(k => [k, {}])))
  resolve(data)
  await pending
  assert.equal(p.data.snapshot, null)
  assert.ok(!p.rights.json)
  p.onUnload()
  const next = page()
  next.data.user = { id: 10 }
  account.dataExport.mock.mockImplementation(async () => data)
  await next.open(panel)
  await next.generateExport()
  wx.shareFileMessage = o => { resolve = o.success }
  const sent = next.sendExport(event({}))
  assert.equal(Object.keys(fs.files).length, 1)
  next.onUnload()
  assert.deepEqual(fs.files, {})
  resolve()
  await sent
  assert.equal(next.rights, null)
})
