const test = require('node:test')
const assert = require('node:assert/strict')
const { stream, upload } = require('../services/request')

global.getApp = () => ({ globalData: { baseUrl: 'http://localhost/api/v1' } })

test('验证码和手机登录不带旧凭证，三层提示单独等待模型且不重放', async () => {
  const api = require('../services/api')
  const solve = require('../services/solve')
  const sent = []
  global.wx = { getStorageSync: () => 'old', request(opts) {
    sent.push(opts)
    if (opts.url.endsWith('/hints')) return opts.fail()
    opts.success({ statusCode: 200, data: { data: {} } })
  } }
  await api.sendOtp('13900000001')
  await api.login('13900000001', '123456')
  await assert.rejects(solve.hint({ question_text: '题目', level: 1 }), /连接失败/)
  assert.deepEqual(sent.map(o => o.header.Authorization), [undefined, undefined, 'Bearer old'])
  assert.deepEqual(sent.map(o => o.timeout), [15000, 15000, 60000])
})
function transport(status, body, chunkSize = 1) {
  let receiver
  global.wx = { getStorageSync: () => 'test', removeStorageSync() {}, reLaunch() {},
    request(opts) {
      assert.ok(opts.header['X-Client-Timezone'])
      assert.equal(opts.header.Authorization, 'Bearer test')
      queueMicrotask(() => {
        const bytes = new TextEncoder().encode(body)
        for (let i = 0; i < bytes.length; i += chunkSize) receiver({ data: bytes.slice(i, i + chunkSize).buffer })
        opts.success({ statusCode: status, data: new ArrayBuffer(0) })
      })
      return { onChunkReceived(fn) { receiver = fn }, abort() {} }
    } }
}
test('中文和 emoji 跨字节分片，最后一帧无换行', async () => {
  transport(200, '{"type":"delta","text":"先看极限🌙"}\r\n{"type":"done","data":{"session_id":12}}')
  let text = ''
  const result = await stream('/solve/sessions', {}, part => { text += part }).promise
  assert.equal(text, '先看极限🌙')
  assert.deepEqual(result, { session_id: 12 })
})
test('中断或错误帧不会被视为成功', async () => {
  for (const body of ['{"type":"delta","text":"部分"}\n', 'broken\n', '{"error":{"message":"已中断"}}\n']) {
    transport(200, body)
    await assert.rejects(stream('/test', {}, () => {}).promise)
  }
})
test('流式端点仍能解析普通 501 信封', async () => {
  transport(501, '{"error":{"code":"NOT_IMPLEMENTED","message":"占位"}}')
  await assert.rejects(stream('/test', {}, () => {}).promise, { code: 'NOT_IMPLEMENTED', status: 501 })
})
test('微信分片请求未收到首帧时处理空正文和字符串错误，不重放写请求', async () => {
  for (const [status, data, code, message] of [
    [501, '', 'NOT_IMPLEMENTED', '此功能正在接入，稍后再试'],
    [429, '', 'HTTP_429', '请求次数已达上限，请稍后再试'],
    [429, '{"error":{"code":"AI_QUOTA_EXCEEDED","message":"今日额度用尽"}}', 'AI_QUOTA_EXCEEDED', '今日额度用尽']
  ]) {
    let calls = 0
    global.wx = { getStorageSync: () => 'test', request(opts) {
      calls++
      queueMicrotask(() => opts.success({ statusCode: status, data }))
      return { onChunkReceived() {} }
    } }
    await assert.rejects(stream('/test', {}, () => {}).promise, { status, code, message })
    assert.equal(calls, 1)
  }
})
test('上传保留 multipart 边界、时区、鉴权，解析微信返回的字符串', async () => {
  global.wx = { getStorageSync: () => 'test', uploadFile(opts) {
    assert.equal(opts.name, 'file')
    assert.equal(opts.header.Authorization, 'Bearer test')
    assert.ok(opts.header['X-Client-Timezone'])
    assert.equal(opts.header['Content-Type'], undefined)
    opts.success({ statusCode: 200, data: '{"data":{"question_text":"题干"}}' })
  } }
  assert.equal((await upload('/solve/ocr', 'tmp.png', {})).question_text, '题干')
})

test('错误帧保留业务码，缺失或重复 done 均不能提交', async () => {
  const done = '{"type":"done","data":{"session_id":12}}\n'
  const part = '{"type":"delta","text":"解题中"}\n'
  for (const body of [part, done + done, done + part, part + '{"error":{"code":"STREAM_INTERRUPTED","message":"中断"}}\n']) {
    transport(200, body, 512)
    await assert.rejects(stream('/test', {}, () => {}).promise, { code: 'STREAM_INTERRUPTED' })
  }
  transport(429, JSON.stringify({ error: { code: 'AI_QUOTA_EXCEEDED', message: '超过限额' } }, null, 2))
  await assert.rejects(stream('/test', {}, () => {}).promise, { status: 429, code: 'AI_QUOTA_EXCEEDED' })
})

test('不支持分片回调时仍读取完整响应', async () => {
  global.wx = { getStorageSync: () => 'test', request(opts) {
    opts.success({ statusCode: 200, data: new TextEncoder().encode('{"type":"done","data":{"session_id":12}}').buffer })
    return {}
  } }
  assert.equal((await stream('/test', {}, () => {}).promise).session_id, 12)
})

test('安卓时区别名、旧版 WebView 及有效海外时区', async t => {
  const headers = []
  const original = Intl.DateTimeFormat
  let zone
  t.mock.method(Intl, 'DateTimeFormat', function (locale, opts) {
    if (opts) return new original(locale, opts)
    return { resolvedOptions: () => ({ timeZone: zone }) }
  })
  global.wx = { getStorageSync() {}, uploadFile(opts) {
    headers.push(opts.header['X-Client-Timezone'])
    opts.success({ statusCode: 200, data: { data: {} } })
  } }
  for (zone of ['GMT+08:00', 'UTC+8', 'Asia/Beijing', 'Etc/Unknown', 'Europe/Invalid', undefined, 'America/New_York']) {
    await upload('/test', 'file', {})
  }
  assert.deepEqual(headers, [...Array(6).fill('Asia/Shanghai'), 'America/New_York'])
})

test('上传空体或代理 HTML 保留 HTTP 状态，仅当前 401 清理登录', async () => {
  let status, cleared = 0, redirected = 0
  global.wx = { getStorageSync: () => 'active', removeStorageSync() { cleared++ }, reLaunch() { redirected++ },
    uploadFile(opts) { opts.success({ statusCode: status, data: status === 401 ? '' : '<html>gateway</html>' }) } }
  for (status of [413, 502, 501, 401]) await assert.rejects(upload('/test', 'file'), { status })
  assert.equal(cleared, 1)
  assert.equal(redirected, 1)
})

test('旧版请求无 task 时解析完整字符串，取消后忽略晚到分片', async () => {
  const body = '{"type":"delta","text":"你好"}\r\n{"type":"done","data":{"id":3}}'
  let count = 0, receive
  global.wx = { getStorageSync() {}, request(opts) { opts.success({ data: body, statusCode: 200 }) } }
  assert.deepEqual(await stream('/test', {}, () => count++).promise, { id: 3 })
  wx.request = () => ({ onChunkReceived(fn) { receive = fn } })
  const task = stream('/test', {}, () => count++)
  task.abort()
  receive({ data: new TextEncoder().encode(body).buffer })
  await assert.rejects(task.promise, { code: 'ABORTED' })
  assert.equal(count, 1)
})

test('流式文本分批渲染，停止后不覆盖最终结果', async () => {
  const updates = []
  const output = require('../utils/streamText')({ data: {}, setData: patch => updates.push(patch.partial) })
  for (const c of '你好世界') output.append(c)
  assert.deepEqual(updates, [])
  output.finish()
  output.append('迟到')
  await new Promise(resolve => setTimeout(resolve, 70))
  assert.deepEqual(updates, ['你好世界'])
})

test('微信登录只发送临时凭证及设备字段，带时区且不携带旧 JWT', async () => {
  const api = require('../services/api')
  const baseUrl = 'https://example.test/api/v1'
  global.getApp = () => ({ globalData: { baseUrl } })
  let sent
  global.wx = {
    getStorageSync: () => 'stale-token',
    request(opts) {
      sent = opts
      opts.success({ statusCode: 200, data: { data: { access_token: 'jwt' } } })
    }
  }
  await api.wechatLogin('one-use', { device_id: 'abc', platform: 'ios', phone_code: 'unused' })
  assert.equal(sent.url, baseUrl + '/account/wechat/login')
  assert.equal(sent.method, 'POST')
  assert.ok(sent.header['X-Client-Timezone'])
  assert.equal(sent.header.Authorization, undefined)
  assert.deepEqual(sent.data, { code: 'one-use', device_id: 'abc', platform: 'ios' })
})

test('个人开发地址仅 develop 使用，体验版和正式版强制走 HTTPS', () => {
  const source = require('node:fs').readFileSync(require.resolve('../app.js'), 'utf8')
  for (const envVersion of ['develop', 'trial', 'release', undefined]) {
    let app
    const wx = { getAccountInfoSync: () => ({ miniProgram: { envVersion } }), getStorageSync() {}, removeStorageSync() {}, setStorageSync() {} }
    require('node:vm').runInNewContext(source, { App: obj => { app = obj }, wx, require: () => ({ baseUrl: 'http://localhost:5001/api/v1/' }) })
    app.onLaunch()
    assert.equal(app.globalData.baseUrl, envVersion === 'develop' ? 'http://localhost:5001/api/v1' : 'https://karo.chenkeye.ltd/api/v1')
  }
})

test('打包过滤开发配置与图标许可文件', () => {
  const { packOptions } = require('../project.config.json')
  for (const name of ['local.config.js', 'assets/lucide-LICENSE.txt']) {
    assert.ok(packOptions.ignore.some(rule => rule.type === 'file' && rule.value === name))
  }
})

test('网关 413 提示大小超限，同一令牌过期只重定向一次', async () => {
  let token = 'active'
  const urls = []
  const calls = []
  global.getApp = () => ({ globalData: {} })
  global.wx = { getStorageSync: () => token, removeStorageSync: () => { token = '' },
    reLaunch: o => urls.push(o.url), uploadFile: o => calls.push(o) }
  const pending = [413, 401, 401].map(() => upload('/test', 'file'))
  calls.forEach((o, i) => o.success({ statusCode: i ? 401 : 413, data: '<html>' }))
  await Promise.all(pending.map((req, i) => assert.rejects(req, i ? { status: 401 } : { message: '上传文件超过大小限制' })))
  assert.deepEqual(urls, ['/pages/login/index?expired=1'])
})

test('无效 meta 不污染时钟，12 小时按服务端时间留 10 秒余量，普通时长不扣减', async t => {
  const { serverNow, request } = require('../services/request')
  const api = require('../services/api')
  const now = Date.parse('2026-12-10T00:00:00Z')
  t.mock.method(Date, 'now', () => now + 65000)
  let meta
  global.getApp = () => ({ globalData: {} })
  global.wx = { getStorageSync() {}, request: o => o.success({ statusCode: 200, data: { data: {}, meta } }) }
  await request('GET', '/time')
  assert.equal(serverNow(), Date.now())
  for (meta of [{ server_time: new Date(now).toISOString() }, undefined, {}, { server_time: 'invalid' }]) {
    await request('GET', '/time')
    assert.equal(serverNow(), now)
  }
  let p
  global.Page = page => { p = { ...page, setData: patch => Object.assign(p.data, patch) } }
  require('../pages/timer/index')
  t.mock.method(api, 'startSession', async payload => ({ session: { ...payload, id: 1, elapsed_sec: 0, status: 'ongoing' } }))
  for (const [minutes, ms, clock] of [[720, 43190000, '11:59:50'], [5, 300000, '05:00']]) {
    p.setData({ ready: true, session: null, mode: 'countdown', minutes })
    await p.act({ currentTarget: { dataset: { action: 'start' } } })
    assert.equal(Date.parse(p.data.session.target_end_at), now + ms)
    assert.equal(p.data.clock, clock)
  }
})

test('开发工具过滤 local.config.js 时仅 develop 读取本机联调地址', () => {
  const source = require('node:fs').readFileSync(require.resolve('../app.js'), 'utf8')
  for (const envVersion of ['develop', 'trial', 'release']) {
    let app
    const wx = { getAccountInfoSync: () => ({ miniProgram: { envVersion } }),
      getStorageSync: k => k === 'karo:devBaseUrl' ? 'http://localhost:5002/api/v1/' : '',
      removeStorageSync() {}, setStorageSync() {} }
    require('node:vm').runInNewContext(source, { App: obj => { app = obj }, wx, require() { throw Error('ignored') } })
    app.onLaunch()
    assert.equal(app.globalData.baseUrl, envVersion === 'develop' ? 'http://localhost:5002/api/v1' : 'https://karo.chenkeye.ltd/api/v1')
  }
})
