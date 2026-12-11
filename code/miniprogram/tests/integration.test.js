// Starts the repository's Flask app on a random loopback port with an in-memory database.
const test = require('node:test')
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const path = require('node:path')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const api = require('../services/api')
const fs = require('node:fs')
const os = require('node:os')
const twin = require('../services/twin')
const brain = require('../services/brain')
const account = require('../services/account')
const questions = require('../utils/questions')

test('小程序服务层直连 Flask，覆盖账号、计时、学伴、智脑 29 个端点', { timeout: 45000 }, async t => {
  const bootstrap = [
    'from app import create_app', 'from app.config import TestingConfig',
    'from werkzeug.serving import make_server',
    'TestingConfig.AI_DAILY_QUOTA_PER_USER = 1',
    "s = make_server('127.0.0.1', 0, create_app(TestingConfig))",
    'print(s.server_port, flush=True)', 's.serve_forever()'
  ].join('\n')
  const uploads = fs.mkdtempSync(path.join(os.tmpdir(), 'karo-uploads-'))
  const server = spawn(process.env.KARO_PYTHON || 'python', ['-c', bootstrap], {
    cwd: path.resolve(__dirname, '../../server'), env: { ...process.env, UPLOAD_DIR: uploads, TEST_DATABASE_URL: 'sqlite:///:memory:' },
    stdio: ['ignore', 'pipe', 'inherit'], windowsHide: true
  })
  t.after(async () => {
    if (server.exitCode === null && server.signalCode === null) {
      const closed = once(server, 'close')
      server.kill()
      await closed
    }
    fs.rmSync(uploads, { recursive: true, force: true })
  })
  const lines = createInterface({ input: server.stdout })
  const [port] = await Promise.race([once(lines, 'line'), once(server, 'exit').then(() => { throw Error('Flask 启动失败') })])
  const app = { globalData: { baseUrl: 'http://127.0.0.1:' + port + '/api/v1' } }
  let token = ''
  global.getApp = () => app
  global.wx = { getStorageSync: () => token, removeStorageSync: () => { token = '' }, reLaunch() {},
    request(opts) {
      assert.notEqual(opts.method, 'PATCH')
      const controller = new AbortController()
      const url = new URL(opts.url)
      const init = { method: opts.method, headers: { ...opts.header, 'Content-Type': 'application/json' }, signal: controller.signal }
      if (opts.method === 'GET') Object.entries(opts.data || {}).forEach(([k, v]) => url.searchParams.set(k, v))
      else init.body = JSON.stringify(opts.data || {})
      let receive
      fetch(url, init).then(async res => {
        if (!opts.enableChunked) return opts.success({ statusCode: res.status, data: await res.json() })
        if (res.ok) {
          assert.match(res.headers.get('content-type'), /application\/x-ndjson.*utf-8/i)
          assert.equal(res.headers.get('x-accel-buffering'), 'no')
          assert.match(res.headers.get('cache-control'), /no-cache/)
        }
        for await (const chunk of res.body) receive({ data: Uint8Array.from(chunk).buffer })
        opts.success({ statusCode: res.status, data: new ArrayBuffer(0) })
      }).catch(opts.fail)
      return { onChunkReceived(fn) { receive = fn }, abort() { controller.abort() } }
    },
    uploadFile(opts) {
      const form = new FormData()
      const text = opts.filePath.endsWith('.txt') ? '复习导数的定义' : 'invalid image'
      form.append(opts.name, new Blob([text]), opts.filePath)
      for (const [k, v] of Object.entries(opts.formData || {})) form.append(k, v)
      fetch(opts.url, { method: 'POST', headers: opts.header, body: form }).then(async res => {
        opts.success({ statusCode: res.status, data: await res.text() })
      }).catch(opts.fail)
    }
  }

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
  assert.equal((await api.reportInterrupt(session.id)).session.interrupt_count, 1)
  assert.equal((await api.getActiveSession()).session.interrupt_count, 1)
  assert.equal((await api.completeSession(session.id)).session.status, 'completed')
  assert.equal((await api.getActiveSession()).session, null)
  assert.equal((await api.listSessions()).items[0].id, session.id)
  assert.equal((await api.getStats('today')).session_count, 1)
  assert.equal((await api.getMonthStats()).session_count, 1)
  for (const payload of [{ mode: 'focus' }, { mode: 'countdown', target_end_at: new Date(Date.now() + 60000).toISOString() }]) {
    const created = await api.startSession(payload)
    assert.equal((await api.abortSession(created.session.id)).session.status, 'aborted')
  }

  const profile = await twin.profile()
  assert.equal(profile.avatar_id, 'a1')
  assert.equal(profile.intimacy, 0)
  assert.deepEqual(await twin.history(), { items: [], next_before_id: null })
  assert.equal((await twin.configure('a2')).avatar_label, '海边同桌')
  const pieces = []
  const pair = await twin.send('我卡住了', part => pieces.push(part)).promise
  assert.ok(pieces.length > 1)
  assert.equal(pair.message.content, pieces.join(''))
  assert.equal(pair.user_message.content, '我卡住了')
  assert.equal(pair.message.role, 'assistant')
  assert.match(pair.message.created_at, /Z$/)
  assert.equal((await twin.profile()).intimacy, 0)
  assert.equal((await twin.intimacy('chat')).intimacy, 2)
  const latest = await twin.history(null, 1)
  assert.deepEqual(latest.items, [pair.message])
  const older = await twin.history(latest.next_before_id, 1)
  assert.deepEqual(older.items, [pair.user_message])
  assert.equal(older.next_before_id, null)
  await assert.rejects(twin.send('超额', () => {}).promise, { status: 429, code: 'AI_QUOTA_EXCEEDED' })
  assert.deepEqual((await twin.history()).items, [pair.message, pair.user_message])
  assert.equal((await twin.profile()).intimacy, 2)

  const file = await brain.upload('review.txt', '高数')
  assert.equal(file.parse_status, 'ok')
  const filtered = await brain.files({ keyword: 'review', subject_tag: '高数', file_type: 'txt', page: 1 })
  assert.equal(filtered.items[0].id, file.id)
  assert.equal((await brain.file(file.id)).chunks[0].content, '复习导数的定义')
  await assert.rejects(brain.upload('again.txt', '高数'), { status: 409, code: 'FILE_DUPLICATE' })
  const failed = await brain.upload('bad.png', '')
  assert.equal(failed.parse_status, 'failed')
  assert.equal((await brain.upload('bad.png', '')).id, failed.id)
  const note = await brain.saveNote({ title: '导数', content_md: '## 定义', tags: ['数学'] })
  const saved = await brain.note(note.id)
  assert.equal(saved.content_md, '## 定义')
  assert.deepEqual(saved.tags, ['数学'])
  const date = '2026-12-10'
  const diary = await brain.saveDiary({ entry_date: date, mood: '平静', content: '完成复习' })
  assert.equal((await brain.diaries(1, { start_date: date, end_date: date })).items[0].id, diary.id)
  assert.equal((await brain.diaries(1, { start_date: '2026-12-11' })).total, 0)
})
