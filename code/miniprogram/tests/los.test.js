const test = require('node:test')
const assert = require('node:assert/strict')
const los = require('../services/los')
const api = require('../services/api')
const time = '2026-12-01T12:00:01.234Z'
function setup(token, receive) {
  global.wx = { token, getStorageSync: () => wx.token, request: receive }
  global.getApp = () => ({ globalData: { baseUrl: 'http://test' } })
}
function respond(opts, data = {}) { opts.success({ statusCode: 200, data: { data } }) }
function loadComponent() {
  let component
  global.Component = config => { component = config }
  const file = require.resolve('../components/insights/index')
  delete require.cache[file]
  require(file)
  return { ...component.methods, data: structuredClone(component.data), setData(p) { Object.assign(this.data, p) } }
}
test('六类学习事件只带聚合所需字段，幂等键跨重试稳定', () => {
  const row = { id: 21, status: 'completed', duration_sec: 100, interrupt_count: 1, subject_tag: '数学',
    content: '隐私', answer: '私密', created_at: time, last_review_at: time, emotion: 'happy', review_status: 'mastered' }
  const events = [
    ['timer.completed', row, { subject_tag: '数学', interrupted: true, duration_sec: 100 }],
    ['solve.wrong_added', row, { subject_tag: '数学' }],
    ['solve.wrong_mastered', row, {}],
    ['twin.emotion_updated', row, { emotion: 'happy' }],
    ['brain.flashcard_reviewed', row, { quality: 0 }],
    ['palace.item_reviewed', { item_id: 3, review_count: 2, last_review_at: time }, {}]
  ]
  for (const [name, record, payload] of events) {
    const evt = los.eventFor(name, record, 0)
    assert.equal(evt.event_name, name)
    assert.equal(evt.source_module, name.split('.')[0])
    assert.equal(evt.event_id, los.eventFor(name, record, 0).event_id)
    assert.deepEqual(evt.payload, payload)
    assert.doesNotMatch(JSON.stringify(evt), /私密|隐私/)
  }
  assert.equal(los.eventFor('twin.emotion_updated', row).occurred_at, time)
  assert.notEqual(los.eventFor('brain.flashcard_reviewed', row, 3).event_id,
    los.eventFor('brain.flashcard_reviewed', { ...row, last_review_at: '2026-12-02T12:00:01.234Z' }, 3).event_id)
  assert.equal(los.eventFor('timer.completed', { ...row, status: 'aborted' }), undefined)
  assert.equal(los.eventFor('brain.flashcard_reviewed', row, true), undefined)
  assert.equal(los.eventFor('twin.emotion_updated', { ...row, emotion: 'unknown' }), undefined)
})
test('上报不阻塞，重复点击合并，更新画像先补发失败事件并保留原发生时间', async () => {
  const requests = []
  setup('sync', opts => { requests.push(opts) })
  const track = los.tracker()
  const row = { id: 4, emotion: 'calm', created_at: time }
  const first = track('twin.emotion_updated', row)
  const second = track('twin.emotion_updated', row)
  assert.equal(requests.length, 1)
  requests[0].fail()
  await Promise.all([first, second])
  const update = los.syncProfile()
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(requests[1].data, requests[0].data)
  assert.equal(requests[1].data.occurred_at, time)
  respond(requests[1])
  await new Promise(resolve => setImmediate(resolve))
  assert.match(requests[2].url, /profile\/rebuild$/)
  respond(requests[2], { updated: true })
  assert.equal((await update).updated, true)
})
test('补发失败时不覆盖旧画像，换号不发送上个账号的事件', async () => {
  const requests = []
  setup('offline', opts => { requests.push(opts); opts.fail() })
  const track = los.tracker()
  await track('solve.wrong_added', { id: 7, subject_tag: '数学' })
  await assert.rejects(los.syncProfile(), /还未同步/)
  setup('another', opts => { requests.push(opts); respond(opts) })
  await track('solve.wrong_added', { id: 8 })
  await los.syncProfile()
  assert.equal(requests.length, 3)
  assert.match(requests[2].url, /rebuild$/)
})
test('学情四维区分未知和真实零分，手动更新期间不可重复提交', async t => {
  const c = loadComponent()
  t.mock.method(los, 'profile', async () => ({ focus_summary: { status: 'unknown' } }))
  await c.load()
  assert.equal(c.data.view.dimensions, 0)
  assert.equal(c.data.view.focus, null)
  t.mock.method(los, 'syncProfile', async () => ({ rebuilt_at: time,
    focus_summary: { status: 'ready', total_duration_sec: 10, total_sessions: 1, interrupted_sessions: 0, by_subject: { 数学: 10 } },
    weakness_summary: { status: 'ready', wrong_added: 1, wrong_mastered: 0, top_subjects: ['数学'] },
    emotion_summary: { status: 'ready', latest_emotion: 'happy', counts: { happy: 1 } },
    review_summary: { status: 'ready', flashcards_reviewed: 1, palace_reviews: 0, avg_quality: 0 } }))
  await Promise.all([c.refresh(), c.refresh()])
  assert.equal(los.syncProfile.mock.callCount(), 1)
  assert.equal(c.data.view.dimensions, 4)
  assert.equal(c.data.view.focus.subjects[0].width, 100)
  assert.equal(c.data.view.mood.latest, '开心')
  assert.equal(c.data.view.mistakes.top, '数学')
  assert.match(c.data.view.review.score, /0 \/ 5/)
  const old = c.data.view
  los.syncProfile.mock.mockImplementation(async () => { throw Error('断网') })
  await c.refresh()
  assert.equal(c.data.view, old)
  assert.equal(c.data.error, '断网')
})
test('计时跨过截止点后继续，服务端已结算的会话也能上报', async t => {
  let definition
  global.Page = p => { definition = p }
  require('../pages/timer/index')
  const p = { ...definition, data: { ready: true, session: { id: 8, status: 'paused', mode: 'countdown' } },
    setData(patch) { Object.assign(this.data, patch) }, adopt() {} }
  const row = { id: 8, status: 'completed', duration_sec: 128 }
  const events = []
  t.mock.method(los, 'tracker', () => (...args) => events.push(args))
  t.mock.method(api, 'updateSession', async () => ({ session: row }))
  await p.act({ currentTarget: { dataset: { action: 'pause' } } })
  assert.deepEqual(events, [['timer.completed', row]])
})
