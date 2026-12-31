const test = require('node:test')
const assert = require('node:assert/strict')
const api = require('../services/solve')
const los = require('../services/los')
const { readableMath } = require('../utils/mathText')
const event = (dataset, value) => ({ currentTarget: { dataset }, detail: { value } })
const wrong = { id: 26, subject_tag: '数学', question_text: '解方程', wrong_reason: '漏写一个根', review_status: 'new' }

function prepare() {
  let definition
  global.wx = { getStorageSync: () => 'test' }
  global.Page = obj => { definition = obj }
  const file = require.resolve('../pages/solve/index')
  delete require.cache[file]
  require(file)
  const page = { ...definition, data: structuredClone(definition.data), setData(patch, done) {
    for (const [path, value] of Object.entries(patch)) {
      const keys = path.replace(/\[(\d+)\]/g, '.$1').split('.')
      const last = keys.pop()
      keys.reduce((obj, key) => obj[key], this.data)[last] = value
    }
    if (done) done()
  } }
  page.setData({ tab: 'book', wrongs: [{ ...wrong }, { ...wrong, id: 27 }], question: '原有解题草稿' })
  page.openPractice(event({ id: 26 }))
  return page
}

function result(id = 26) {
  return { wrong_id: id, subject_tag: '数学', knowledge_tags: ['方程'], items: [
    { question_text: '解 $x^2=4$', difficulty: 'same', answer: '$x=\\pm 2$', knowledge_tags: ['平方根'], solution_steps: ['开方'] },
    { question_text: '解 $x+1=0$', difficulty: 'easier', answer: '-1', knowledge_tags: [], solution_steps: [] }
  ] }
}

test('变式使用普通 POST 传错题编号、难度和数量，模型有充足响应时间', async () => {
  global.getApp = () => ({ globalData: { baseUrl: 'https://example.test' } })
  const payload = { wrong_id: 26, count: 5, difficulty: 'harder' }
  const data = result()
  global.wx = { getStorageSync: () => 'test', request(opts) {
    assert.equal(opts.url, 'https://example.test/solve/variants')
    assert.equal(opts.method, 'POST')
    assert.equal(opts.enableChunked, undefined)
    assert.ok(opts.timeout >= 60000)
    assert.deepEqual(opts.data, payload)
    opts.success({ statusCode: 200, data: { data } })
  } }
  assert.deepEqual(await api.variants(payload), data)
})

test('变式用实际返回题数，揭晓前隐藏解析，逐题保留草稿且不影响原题', async t => {
  const p = prepare()
  t.mock.method(api, 'variants', async () => result())
  p.practiceOption(event({ count: 5 }))
  p.practiceOption(event({ difficulty: 'harder' }))
  for (const count of [6, 1.5, 0, true]) p.practiceOption(event({ count }))
  p.practiceOption(event({ difficulty: 'other' }))
  await p.generateVariants()
  await p.generateVariants()
  assert.equal(api.variants.mock.callCount(), 1)
  assert.deepEqual(api.variants.mock.calls[0].arguments[0], { wrong_id: 26, count: 5, difficulty: 'harder' })
  const v = p.data.practice
  assert.equal(v.size, 2)
  assert.equal(v.item.question, '解 x²=4')
  assert.equal(v.item.answer, '')
  assert.deepEqual(v.item.steps, [])
  p.variantDraft(event({ index: 0 }, '±2'))
  assert.equal(v.item.draft, '±2')
  p.closePractice()
  p.openPractice(event({ id: 26 }))
  assert.equal(v.item.draft, '±2')
  p.revealVariant()
  assert.equal(v.item.answer, 'x=± 2')
  assert.deepEqual(v.item.steps, ['开方'])
  p.moveVariant(event({ step: 1 }))
  p.moveVariant(event({ step: 1 }))
  p.variantDraft(event({ index: 0 }, '上一题的迟到输入'))
  assert.equal(v.item.index, 1)
  assert.equal(v.item.draft, '')
  assert.equal(v.item.revealed, false)
  p.variantDraft(event({ index: 1 }, '-1'))
  p.moveVariant(event({ step: -1 }))
  assert.equal(v.item.draft, '±2')
  assert.equal(v.item.revealed, true)
  p.moveVariant(event({ step: 1 }))
  assert.equal(v.item.draft, '-1')
  assert.deepEqual(p.data.wrongs[0], wrong)
  assert.equal(p.data.question, '原有解题草稿')
})

test('变式生成防连点，允许返回，原题移除或页面卸载后迟到响应丢弃', async t => {
  const p = prepare()
  const pending = []
  t.mock.method(api, 'variants', () => new Promise(resolve => pending.push(resolve)))
  const first = p.generateVariants()
  assert.deepEqual(api.variants.mock.calls[0].arguments[0], { wrong_id: 26, count: 3, difficulty: 'same' })
  p.practiceOption(event({ count: 1 }))
  p.closePractice()
  p.openPractice(event({ id: 27 }))
  assert.equal(p.data.practice.open, false)
  p.openPractice(event({ id: 26 }))
  await p.generateVariants()
  assert.equal(pending.length, 1)
  assert.equal(p.data.practice.count, 3)
  p.closePractice()
  p.forgetPractice(26)
  p.openPractice(event({ id: 27 }))
  const second = p.generateVariants()
  pending[0](result())
  await first
  assert.equal(p.data.practice.id, 27)
  assert.equal(p.data.practice.loading, true)
  assert.equal(p.data.practice.size, 0)
  p.onUnload()
  p.setData = () => assert.fail('页面已卸载')
  pending[1](result(27))
  await second
})

test('变式组切换和重新出题先确认，不因返回或取消产生额外请求', async t => {
  const p = prepare()
  t.mock.method(api, 'variants', async () => result())
  await p.generateVariants()
  wx.showModal = o => o.success({ confirm: false })
  p.resetPractice()
  p.closePractice()
  p.openPractice(event({ id: 27 }))
  assert.equal(p.data.practice.id, 26)
  assert.equal(p.data.practice.size, 2)
  wx.showModal = o => o.success({ confirm: true })
  p.openPractice(event({ id: 27 }))
  assert.equal(p.data.practice.id, 27)
  assert.equal(p.data.practice.size, 0)
  assert.equal(api.variants.mock.callCount(), 1)
})

test('变式不接受错题串号、空题、非法数组、占位模型和未知难度', async t => {
  const p = prepare()
  t.mock.method(api, 'variants', async () => null)
  const data = result()
  const bad = [{ question_text: ' ' }, { answer: null }, { difficulty: 'easy' },
    { solution_steps: [false] }, { knowledge_tags: null }, { answer: '（占位）当前为本地降级模式，未接入真实模型。' }]
  for (const res of [result(27), { ...data, items: [] }, ...bad.map(item => ({ ...data, items: [{ ...data.items[0], ...item }] }))]) {
    api.variants.mock.mockImplementation(async () => res)
    await p.generateVariants()
    assert.ok(p.data.practice.error)
    assert.equal(p.data.practice.loading, false)
    assert.equal(p.data.practice.size, 0)
  }
  assert.equal(api.variants.mock.callCount(), 2 + bad.length)
})

test('额度与不存在时停止发起变式请求，502 允许手动重试，系统不自动重发', async t => {
  t.mock.method(api, 'variants', async () => {})
  for (const [status, code, text, blocked] of [
    [404, 'NOT_FOUND', /原错题/, true], [429, 'AI_QUOTA_EXCEEDED', /额度/, true],
    [429, 'TOO_MANY_REQUESTS', /频繁/, false], [502, 'STREAM_INTERRUPTED', /中断/, false]
  ]) {
    const p = prepare()
    api.variants.mock.mockImplementation(async () => { throw Object.assign(Error(), { status, code }) })
    const calls = api.variants.mock.callCount()
    await p.generateVariants()
    assert.equal(api.variants.mock.callCount(), calls + 1)
    assert.match(p.data.practice.error, text)
    assert.equal(p.data.practice.blocked, blocked)
    await p.generateVariants()
    assert.equal(api.variants.mock.callCount(), calls + (blocked ? 1 : 2))
  }
})

test('错题保存及首次标记掌握上报服务端记录，重复掌握不再请求', async t => {
  const p = prepare()
  p.closePractice()
  const events = []
  const mastered = { ...wrong, review_status: 'mastered' }
  t.mock.method(los, 'tracker', () => (...args) => events.push(args))
  t.mock.method(api, 'save', async () => ({ wrong }))
  t.mock.method(api, 'update', async () => ({ wrong: mastered }))
  t.mock.method(api, 'list', async () => ({ items: [mastered], total: 1 }))
  p.setData({ sessionId: 101, result: {} })
  await p.save()
  await p.save()
  await p.change(event({ index: 0, action: 'mastered' }))
    assert.equal(p.data.wrongs[0].review_status, 'mastered')
  await p.change(event({ index: 0, action: 'mastered' }))
  assert.equal(api.update.mock.callCount(), 1)
  assert.deepEqual(events, [['solve.wrong_added', wrong], ['solve.wrong_mastered', mastered]])
})

test('公式间距命令与上下标一起转写，复杂命令仍原样保留', () => {
  assert.equal(readableMath('\\(x_1=4,\\ x_2=5\\)'), 'x₁=4, x₂=5')
  assert.equal(readableMath('$x_{1}=4,\\quad x_{2}=5$'), 'x₁=4, x₂=5')
  assert.equal(readableMath('$x=\\frac{1}{2},\\ y=2$'), '$x=\\frac{1}{2},\\ y=2$')
})
