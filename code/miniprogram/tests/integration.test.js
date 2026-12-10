// Starts the repository's Flask app on a random loopback port with an in-memory database.
const test = require('node:test')
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const path = require('node:path')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const api = require('../services/api')
const account = require('../services/account')
const questions = require('../utils/questions')

test('小程序服务层与真实账号、计时路由联调', { timeout: 45000 }, async t => {
  const bootstrap = [
    'from app import create_app', 'from app.config import TestingConfig',
    'from werkzeug.serving import make_server',
    "import sys; sys.path.insert(0, '../miniprogram/tools')", 'from wechat_gateway import with_wechat_methods',
    "s = make_server('127.0.0.1', 0, with_wechat_methods(create_app(TestingConfig)))",
    'print(s.server_port, flush=True)', 's.serve_forever()'
  ].join('\n')
  const server = spawn(process.env.KARO_PYTHON || 'python', ['-c', bootstrap], {
    cwd: path.resolve(__dirname, '../../server'), env: { ...process.env, TEST_DATABASE_URL: 'sqlite:///:memory:' },
    stdio: ['ignore', 'pipe', 'inherit'], windowsHide: true
  })
  t.after(() => server.kill())
  const lines = createInterface({ input: server.stdout })
  const [port] = await Promise.race([once(lines, 'line'), once(server, 'exit').then(() => { throw Error('Flask 启动失败') })])
  const app = { globalData: { baseUrl: 'http://127.0.0.1:' + port + '/api/v1' } }
  let token = ''
  global.getApp = () => app
  global.wx = { getStorageSync: () => token, removeStorageSync: () => { token = '' }, reLaunch() {},
    async request(opts) {
      try {
        assert.notEqual(opts.method, 'PATCH')
        const url = new URL(opts.url)
        const init = { method: opts.method, headers: { ...opts.header, 'Content-Type': 'application/json' } }
        if (opts.method === 'GET') Object.entries(opts.data || {}).forEach(([k, v]) => url.searchParams.set(k, v))
        else init.body = JSON.stringify(opts.data || {})
        const res = await fetch(url, init)
        opts.success({ statusCode: res.status, data: await res.json() })
      } catch (err) { opts.fail(err) }
    } }

  const phone = '13900000001'
  const otp = await api.sendOtp(phone)
  const login = await api.login(phone, otp.dev_code, { device_id: 'local-test', platform: 'tests' })
  token = login.access_token
  assert.equal(login.is_new, true)
  assert.equal((await api.getMe()).phone, phone)
  assert.equal((await api.updateMe({ nickname: '测试同学' })).nickname, '测试同学')
  assert.equal((await account.devices()).items[0].device_id, 'local-test')
  assert.equal((await api.updatePrivacy({ show_online: false })).show_online, false)
  const answers = questions.map(q => ({ question_id: q.id, value: q.type === 'multi' ? q.options : q.options[0] }))
  assert.equal((await account.submit(answers)).questionnaire_version, 'v1')
  answers[0].value = null
  assert.equal((await account.submit(answers)).questionnaire_version, 'v2')
  assert.equal((await api.getProfile()).privacy.show_online, false)

  const { session } = await api.startSession({ mode: 'pomodoro', subject_tag: '高数', planned_sec: 1500 })
  assert.equal((await api.getActiveSession()).session.id, session.id)
  assert.equal((await api.updateSession(session.id, 'pause')).session.status, 'paused')
  assert.equal((await api.updateSession(session.id, 'resume')).session.status, 'ongoing')
  await assert.rejects(api.reportInterrupt(session.id), { status: 501 })
  assert.equal((await api.completeSession(session.id)).session.status, 'completed')
  assert.equal((await api.getActiveSession()).session, null)
  assert.equal((await api.listSessions()).items[0].id, session.id)
  assert.equal((await api.getStats('today')).session_count, 1)
  assert.equal((await api.getMonthStats()).session_count, 1)
  for (const payload of [{ mode: 'focus' }, { mode: 'countdown', target_end_at: new Date(Date.now() + 60000).toISOString() }]) {
    const created = await api.startSession(payload)
    assert.equal((await api.abortSession(created.session.id)).session.status, 'aborted')
  }
})
