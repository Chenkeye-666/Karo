// Starts the repository's Flask app on a random loopback port with an in-memory database.
const test = require('node:test')
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const path = require('node:path')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const api = require('../services/api')
const { serverNow } = require('../services/request')
const fs = require('node:fs')
const os = require('node:os')
const twin = require('../services/twin')
const brain = require('../services/brain')
const los = require('../services/los')
const account = require('../services/account')
const { installWx, checkSolvePalace } = require('./serviceHarness')
const questions = require('../utils/questions')

test('小程序点表的请求方法、路径与冻结契约逐条一致且无重复', () => {
  const source = fs.readFileSync(path.resolve(__dirname, '../../contracts/api.md'), 'utf8')
  const paths = [...source.matchAll(/^- (?:★ )?[A-Z]{3}-\d{2} ((?:GET|POST|PATCH|PUT|DELETE) \/\S+)/gm)]
    .map(match => match[1])
  const entries = Object.values(api.PATHS).flatMap(Object.values)
  const actual = entries.map(e => e.method + ' ' + e.path)
  assert.equal(new Set(actual).size, 76)
  assert.deepEqual(actual.sort(), paths.sort())
})

test('小程序服务层直连 Flask，逐一核对 V0.3 的 71 个端点', { timeout: 60000 }, async t => {
  const bootstrap = [
    'from app import create_app', 'from app.config import TestingConfig',
    'from werkzeug.serving import make_server',
    // 学伴、资料问答、三层提示、完整解题、变式题各一次。后两层提示只能读缓存。
    'TestingConfig.AI_DAILY_QUOTA_PER_USER = 5',
    "s = make_server('127.0.0.1', 0, create_app(TestingConfig))",
    'print(s.server_port, flush=True)', 's.serve_forever()'
  ].join('\n')
  const uploads = fs.mkdtempSync(path.join(os.tmpdir(), 'karo-uploads-'))
  const candidates = ['Scripts/python.exe', 'bin/python3', 'bin/python']
    .map(bin => path.resolve(__dirname, '../../server/.venv', bin))
  const python = process.env.KARO_PYTHON || candidates.find(p => fs.existsSync(p)) ||
    (require('node:child_process').spawnSync('python3', ['--version'], { windowsHide: true }).status === 0 ? 'python3' : 'python')
  const server = spawn(python, ['-c', bootstrap], {
    cwd: path.resolve(__dirname, '../../server'), env: { ...process.env, UPLOAD_DIR: uploads, TEST_DATABASE_URL: 'sqlite:///:memory:' },
    stdio: ['ignore', 'pipe', 'inherit'], windowsHide: true
  })
  t.after(async () => {
    if (server.pid && server.exitCode === null && server.signalCode === null) {
      const closed = once(server, 'close')
      server.kill()
      await closed
    }
    fs.rmSync(uploads, { recursive: true, force: true })
  })
  const lines = createInterface({ input: server.stdout })
  const [port] = await Promise.race([once(lines, 'line'), once(server, 'exit').then(() => { throw Error('Flask 启动失败') })])
  const covered = new Set()
  const authenticate = installWx('http://127.0.0.1:' + port + '/api/v1', covered)
  // TestingConfig 在本地模拟微信换取 openid，不使用真实微信凭证。
  const wechat = await api.wechatLogin('mock-code', { device_id: 'wx-local', platform: 'ios' })
  assert.equal(wechat.is_new, true)
  assert.equal(wechat.user.phone, '')
  authenticate(wechat.access_token)
  assert.equal((await api.getMe()).id, wechat.user.id)
  assert.equal((await account.devices()).items[0].device_id, 'wx-local')
  const empty = await brain.chat({ scope: 'all', question: '导数' }, () => {}).promise
  assert.deepEqual(empty.citations, [])
  assert.ok(empty.answer)
  await account.revoke((await account.devices()).items[0].id)
  await assert.rejects(api.getMe(), { status: 401 })
  authenticate('')
  const phone = '13900000001'
  const otp = await api.sendOtp(phone)
  const login = await api.login(phone, otp.dev_code, { device_id: 'local-test', platform: 'tests' })
  authenticate(login.access_token)
  assert.equal(login.is_new, true)
  assert.notEqual(login.user.id, wechat.user.id)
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
  assert.equal((await api.listSessions({ limit: 50, subject_tag: '高数' })).items[0].id, session.id)
  assert.deepEqual((await api.listSessions({ limit: 50, subject_tag: '英语' })).items, [])
  assert.equal((await api.getStats('today')).session_count, 1)
  assert.equal((await api.getMonthStats()).session_count, 1)
  for (const payload of [
    { mode: 'focus' },
    { mode: 'countdown', target_end_at: new Date(Date.now() + 60000).toISOString() },
    { mode: 'countdown', target_end_at: new Date(serverNow() + 720 * 60000 - 10000).toISOString() }
  ]) {
    const created = await api.startSession(payload)
    assert.equal((await api.abortSession(created.session.id)).session.status, 'aborted')
  }

  const profile = await twin.profile()
  assert.equal(profile.avatar_id, 'a1')
  assert.equal(profile.intimacy, 0)
  assert.deepEqual(await twin.history(), { items: [], next_before_id: null })
  assert.equal((await twin.configure('a2')).avatar_label, '海边同桌')
  const pieces = []
  const goal = '我的目标是通过英语六级考试。'
  const pair = await twin.send(goal, part => pieces.push(part)).promise
  assert.ok(pieces.length > 1)
  assert.equal(pair.message.content, pieces.join(''))
  assert.equal(pair.user_message.content, goal)
  assert.equal(pair.message.role, 'assistant')
  assert.match(pair.message.created_at, /Z$/)
  assert.equal((await twin.profile()).intimacy, 0)
  assert.equal((await twin.intimacy('chat')).intimacy, 2)
  const latest = await twin.history(null, 1)
  assert.deepEqual(latest.items, [pair.message])
  const older = await twin.history(latest.next_before_id, 1)
  assert.deepEqual(older.items, [pair.user_message])
  assert.equal(older.next_before_id, null)
  assert.ok((await twin.mood()).emotion)
  assert.ok(Array.isArray((await twin.proactive()).items))
  assert.ok(Array.isArray((await twin.memory('学习')).items))
  await api.updatePrivacy({ personalized_rec: false })
  assert.equal((await twin.memory('学习')).personalized_enabled, false)
  const memories = await twin.memories({ memory_type: 'goal', page: 1, page_size: 10 })
  assert.equal(memories.personalized_enabled, false)
  assert.equal(memories.items[0].source_message_id, pair.user_message.id)
  await twin.removeMemory(memories.items[0].id)
  assert.equal((await twin.memories({ memory_type: 'goal' })).total, 0)
  const file = await brain.upload('tmp', '高数', 'review.txt')
  assert.equal(file.title, 'review.txt')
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
  const card = await brain.createFlashcard({ source_type: 'note', source_id: saved.id,
    subject_tag: '数学', front: '导数是什么？', back: '瞬时变化率' })
  const due = await brain.flashcards({ due_only: true, subject_tag: '数学' })
  assert.equal(due.due_count, 1)
  assert.equal(due.items[0].id, card.id)
  const reviewed = await brain.reviewFlashcard(card.id, 4)
  assert.equal(reviewed.repetitions, 1)
  assert.ok(Date.parse(reviewed.due_at) > Date.parse(reviewed.last_review_at))
  assert.equal((await brain.flashcards({ due_only: true })).total, 0)
  await brain.removeFlashcard(card.id)
  assert.equal((await brain.flashcards({})).total, 0)
  assert.equal(saved.content_md, '## 定义')
  assert.deepEqual(saved.tags, ['数学'])
  const notes = await brain.notes({ keyword: '导数', tag: '数学', page: 1, page_size: 20 })
  assert.equal(notes.items[0].id, note.id)
  const patch = { version: saved.version, content_md: '导数是函数的瞬时变化率' }
  assert.equal((await brain.updateNote(note.id, patch)).version, saved.version + 1)
  await assert.rejects(brain.updateNote(note.id, patch), { status: 409, code: 'NOTE_VERSION_CONFLICT' })
  const chunks = []
  const answer = await brain.chat({ scope: 'note', question: '导数' }, text => chunks.push(text)).promise
  assert.equal(answer.answer, chunks.join(''))
  assert.equal(answer.citations[0].source_id, note.id)
  assert.equal(answer.citations[0].source_type, 'note')
  const date = '2026-12-10'
  const diary = await brain.saveDiary({ entry_date: date, mood: '平静', content: '完成复习' })
  assert.equal((await brain.diaries(1, { start_date: date, end_date: date })).items[0].id, diary.id)
  assert.equal((await brain.diaries(1, { start_date: '2026-12-11' })).total, 0)
  await checkSolvePalace(file, note)
  await assert.rejects(brain.note(note.id), { status: 404 })
  await assert.rejects(brain.file(file.id), { status: 404 })
  await assert.rejects(twin.send('超额', () => {}).promise, { status: 429, code: 'AI_QUOTA_EXCEEDED' })
  assert.deepEqual((await twin.history()).items, [pair.message, pair.user_message])
  assert.equal((await twin.profile()).intimacy, 2)
  assert.ok((await twin.intimacy('daily_login')).delta > 0)
  assert.equal((await twin.intimacy('daily_login')).delta, 0)
  const active = Object.values(api.PATHS).flatMap(Object.values)
    .filter(e => e.status === '已实现').map(e => e.method + ' ' + e.path)
  assert.equal((await los.profile()).focus_summary.status, 'unknown')
  const event = los.eventFor('brain.flashcard_reviewed', reviewed, 4)
  assert.equal((await los.record(event)).recorded, true)
  assert.equal((await los.record(event)).duplicate, true)
  assert.equal((await los.syncProfile()).review_summary.flashcards_reviewed, 1)
  assert.equal((await los.profile()).review_summary.avg_quality, 4)
  const deletion = await account.deleteRequest({ confirm_text: '确认注销' })
  assert.equal(deletion.status, 'cooling_off')
  await assert.rejects(account.deleteRequest({ confirm_text: '确认注销' }), { status: 409, code: 'ACCOUNT_REQUEST_CONFLICT' })
  const snapshot = await account.dataExport({ format: 'json' })
  const modules = snapshot.export_data.modules
  assert.deepEqual(Object.keys(modules).sort(), ['account', 'brain', 'palace', 'solve', 'timer', 'twin'])
  assert.doesNotMatch(JSON.stringify(modules), /"(openid|unionid|access_token)":/)
  assert.equal(modules.solve.sessions.length, 1)
  assert.ok(modules.timer.sessions.length > 0)
  assert.ok(Array.isArray(modules.palace.items))
  assert.equal((await account.dataRequests({ request_type: 'delete' })).items[0].id, deletion.id)
  assert.equal((await account.deleteCancel()).status, 'cancelled')
  await assert.rejects(account.deleteCancel(), { status: 409 })
  assert.equal(active.length, 71)
  assert.deepEqual([...covered].sort(), active.sort())
})
