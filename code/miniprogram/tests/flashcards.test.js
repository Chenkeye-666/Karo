const test = require('node:test')
const assert = require('node:assert/strict')
const brain = require('../services/brain')
const los = require('../services/los')

const tap = (dataset = {}, value) => ({ currentTarget: { dataset }, detail: { value } })
const card = id => ({ id, source_type: 'manual', front: '问题 ' + id, back: '答案',
  due_at: '2020-01-01T00:00:00Z', subject_tag: '数学' })
const pageOf = (...items) => ({ items, total: items.length, due_count: items.length })

function page(tab = 'flashcards') {
  let config
  global.Page = c => { config = c }
  global.wx = { showToast() {}, showModal: o => o.success({ confirm: true }) }
  const path = require.resolve('../pages/brain/index')
  delete require.cache[path]
  require(path)
  return { ...config, data: { ...structuredClone(config.data), tab },
    setData(patch, done) { Object.assign(this.data, patch); if (done) done() } }
}

test('手动制卡校验正反面并明确空来源，使用九科字典，连点只写一次', async t => {
  const p = page()
  t.mock.method(brain, 'createFlashcard', async () => card(1))
  t.mock.method(brain, 'flashcards', async () => pageOf(card(1)))
  p.newCard(tap())
  for (const [cardFront, cardBack] of [['  ', 'a'], ['a', '  '], ['x'.repeat(501), 'a'], ['a', 'x'.repeat(2001)]]) {
    p.setData({ cardFront, cardBack })
    await p.saveCard()
    assert.ok(p.data.error)
  }
  assert.equal(brain.createFlashcard.mock.callCount(), 0)
  assert.equal(p.data.cardSubjects.length, 9)
  p.input(tap({ key: 'cardSubject' }, '1'))
  p.setData({ cardFront: '  求导  ', cardBack: '  乘法法则 ' })
  await Promise.all([p.saveCard(), p.saveCard()])
  assert.equal(brain.createFlashcard.mock.callCount(), 1)
  assert.deepEqual(brain.createFlashcard.mock.calls[0].arguments[0], {
    front: '求导', back: '乘法法则', source_type: 'manual', source_id: null, subject_tag: '数学'
  })
  assert.equal(p.data.cardEditor, false)
  assert.equal(p.data.cardDue, 1)
})

test('笔记和资料一键关联，摘录不截断表情，保存后保留原详情与问答来路', async t => {
  t.mock.method(brain, 'createFlashcard', async () => card(1))
  for (const type of ['file', 'note']) {
    const p = page(type + 's')
    const item = { id: 7, title: '复习计划', summary: '文件摘要', subject_tag: '高数',
      content_md: '甲'.repeat(1999) + '🌙' }
    p.setData({ [type]: item, fromChat: true })
    p.newCard(tap({ type }))
    assert.equal(p.data.cardBack, '')
    p.excerptCard()
    assert.equal(p.data.cardBack, type === 'note' ? '甲'.repeat(1999) : '文件摘要')
    p.setData({ cardFront: '题目', cardBack: '修改后' })
    p.excerptCard()
    await p.saveCard()
    assert.deepEqual(brain.createFlashcard.mock.calls.at(-1).arguments[0], {
      front: '题目', back: '修改后', source_type: type, source_id: 7, subject_tag: '数学'
    })
    assert.equal(p.data[type], item)
    assert.equal(p.data.fromChat, true)
    assert.equal(p.data.cardEditor, false)
  }
})

test('已删除来源返回 404，草稿保留，可取消关联或撤销放弃操作', async t => {
  const p = page('notes')
  p.setData({ note: { id: 3, title: '旧笔记' } })
  p.newCard(tap({ type: 'note' }))
  p.setData({ cardFront: '甲', cardBack: '乙' })
  t.mock.method(brain, 'createFlashcard', async () => { throw Object.assign(Error(), { status: 404 }) })
  await p.saveCard()
  assert.match(p.data.error, /取消关联/)
  global.wx.showModal = o => o.success({ confirm: false })
  await p.cancelCard()
  await p.tab(tap({ tab: 'files' }))
  assert.equal(p.data.tab, 'notes')
  assert.equal(p.data.cardEditor, true)
  assert.equal(p.data.cardBack, '乙')
  p.detachCard()
  brain.createFlashcard.mock.mockImplementation(async () => card(1))
  await p.saveCard()
  assert.equal(brain.createFlashcard.mock.calls.at(-1).arguments[0].source_id, null)
  assert.equal(p.data.cardEditor, false)
})

test('待复习和全部按科目分页，旧筛选与离页回包无效，下一页失败可重试', async t => {
  const p = page('files')
  let finish
  t.mock.method(brain, 'flashcards', () => new Promise(resolve => { finish = resolve }))
  const first = p.tab(tap({ tab: 'flashcards' }))
  assert.deepEqual(brain.flashcards.mock.calls[0].arguments[0], { page: 1, page_size: 10, due_only: true })
  brain.flashcards.mock.mockImplementation(async () => ({ ...pageOf(card(5)), total: 11 }))
  await p.filterCards(tap({}, '2'))
  await p.filterCards(tap({ mode: 'all' }))
  finish(pageOf(card(4)))
  await first
  assert.equal(p.data.cardRows[0].id, 5)
  assert.equal(p.data.cardDue, 1)
  assert.equal(p.data.cardCount, 11)
  brain.flashcards.mock.mockImplementation(async () => { throw Error('offline') })
  await p.cardPageChange(tap({ step: '1' }))
  assert.equal(p.data.error, 'offline')
  brain.flashcards.mock.mockImplementation(async () => ({ ...pageOf(card(11)), total: 11 }))
  await p.cardPageChange(tap())
  assert.deepEqual(brain.flashcards.mock.calls.at(-1).arguments[0],
    { page: 2, page_size: 10, due_only: false, subject_tag: '数学' })
  assert.equal(p.data.cardRows[0].id, 11)
  brain.flashcards.mock.mockImplementation(() => new Promise(resolve => { finish = resolve }))
  const pending = p.loadCards()
  await p.tab(tap({ tab: 'chat' }))
  finish(pageOf(card(300)))
  await pending
  assert.deepEqual(p.data.cardRows, [])
  assert.equal(p.data.listing, false)
})

test('六级评分在翻面后才可提交，携带正确 ID 与严格整数，LOS 仅在成功后上报', async t => {
  const p = page()
  let next = 2
  t.mock.method(brain, 'flashcards', async () => pageOf(card(next)))
  t.mock.method(brain, 'reviewFlashcard', async () => ({ ...card(next++), due_at: '2030-01-05T12:00:00Z' }))
  const track = t.mock.fn()
  t.mock.method(los, 'tracker', () => track)
  await p.openCard(tap({ run: true }))
  const grade = (quality, id = next) => p.rateCard(tap({ id, quality }))
  await grade(1)
  assert.equal(brain.reviewFlashcard.mock.callCount(), 0)
  for (let q = 0; q <= 5; q++) {
    assert.equal(p.data.showBack, false)
    p.flipCard()
    for (const invalid of [true, '3', 2.5, 6, -1]) await grade(invalid)
    await grade(q, 9)
    await Promise.all([grade(q), grade(q)])
    assert.equal(brain.reviewFlashcard.mock.callCount(), q + 1)
    assert.deepEqual(brain.reviewFlashcard.mock.calls[q].arguments, [2 + q, q])
    assert.equal(track.mock.callCount(), q + 1)
    assert.deepEqual(track.mock.calls[q].arguments,
      ['brain.flashcard_reviewed', { ...card(2 + q), due_at: '2030-01-05T12:00:00Z' }, q])
    assert.match(p.data.cardNotice, /2030-/)
  }
})

test('评分响应丢失重新读队列，禁止自动重发、误报学情或提前打分', async t => {
  const p = page()
  const track = t.mock.fn()
  t.mock.method(los, 'tracker', () => track)
  let due = true
  t.mock.method(brain, 'reviewFlashcard', async () => { due = false; throw Error('网络中断') })
  t.mock.method(brain, 'flashcards', async () => due ? pageOf(card(9)) : pageOf())
  await p.openCard(tap({ run: true }))
  p.flipCard()
  await p.rateCard(tap({ id: 9, quality: 4 }))
  assert.equal(track.mock.callCount(), 0)
  assert.equal(p.data.activeCard, null)
  assert.match(p.data.cardNotice, /未确认/)
  brain.flashcards.mock.mockImplementation(async () => ({ ...pageOf({ ...card(9), due_at: '2099-01-01T01:01:01Z' }), due_count: 0 }))
  await p.filterCards(tap({ mode: 'all' }))
  p.openCard(tap({ id: 9 }))
  p.flipCard()
  await p.rateCard(tap({ id: 9, quality: 4 }))
  assert.equal(brain.reviewFlashcard.mock.callCount(), 1)
})

test('翻面后切后台，返回即关闭旧卡并核实到期队列，制卡草稿不受影响', async t => {
  const p = page()
  t.mock.method(brain, 'reviewFlashcard', async () => assert.fail('旧卡不能再次提交'))
  t.mock.method(brain, 'flashcards', async () => pageOf(card(7)))
  await p.openCard(tap({ run: true }))
  p.flipCard()
  p.onHide()
  await p.rateCard(tap({ id: 7, quality: 4 }))
  let finish
  brain.flashcards.mock.mockImplementation(() => new Promise(resolve => { finish = resolve }))
  const refresh = p.onShow()
  assert.equal(p.data.activeCard, null)
  assert.equal(p.data.showBack, false)
  await p.rateCard(tap({ id: 7, quality: 4 }))
  finish(pageOf())
  await refresh
  assert.equal(p.data.cardDue, 0)
  assert.equal(brain.reviewFlashcard.mock.callCount(), 0)
  p.newCard(tap())
  p.setData({ cardFront: '草稿', cardBack: '保留内容' })
  p.onHide()
  await p.onShow()
  assert.equal(p.data.cardEditor, true)
  assert.equal(p.data.cardBack, '保留内容')
  assert.equal(brain.flashcards.mock.callCount(), 2)
})

test('两台设备同时打开，另一台先评，旧页面提交前重新核对周期，核对失败也不写', async t => {
  const p = page()
  t.mock.method(brain, 'reviewFlashcard', async () => assert.fail('未核验或已变更'))
  t.mock.method(brain, 'flashcards', async () => pageOf(card(5)))
  await p.openCard(tap({ run: true }))
  p.flipCard()
  brain.flashcards.mock.mockImplementation(async () => { throw Error('offline') })
  await p.rateCard(tap({ id: 5, quality: 4 }))
  assert.match(p.data.error, /未评分/)
  brain.flashcards.mock.mockImplementation(async () => pageOf({ ...card(5), last_review_at: '2026-01-01T00:00:00Z' }))
  await p.rateCard(tap({ id: 5, quality: 4 }))
  assert.match(p.data.cardNotice, /未评分/)
  assert.equal(brain.reviewFlashcard.mock.callCount(), 0)
  assert.equal(p.data.activeCard, null)
})

test('评分前核对时切换前后台，忽略过期核对结果，强制重新读取', async t => {
  const p = page()
  t.mock.method(brain, 'flashcards', async () => pageOf(card(8)))
  t.mock.method(brain, 'reviewFlashcard', async () => assert.fail('旧核对结果不能触发写入'))
  await p.openCard(tap({ run: true }))
  p.flipCard()
  let finish
  brain.flashcards.mock.mockImplementation(() => new Promise(resolve => { finish = resolve }))
  const submit = p.rateCard(tap({ id: 8, quality: 3 }))
  p.onHide()
  await p.onShow()
  assert.equal(p.data.activeCard, null)
  brain.flashcards.mock.mockImplementation(async () => pageOf(card(10)))
  finish(pageOf(card(8)))
  await submit
  assert.equal(brain.reviewFlashcard.mock.callCount(), 0)
  assert.equal(p.data.cardRows[0].id, 10)
  assert.equal(p.data.busy, false)
})

test('评分 POST 在途切回前台，等写完再读取，不重提或回填旧卡', async t => {
  const p = page()
  t.mock.method(brain, 'flashcards', async () => pageOf(card(8)))
  let finish
  t.mock.method(brain, 'reviewFlashcard', () => new Promise(resolve => { finish = resolve }))
  await p.openCard(tap({ run: true }))
  p.flipCard()
  const submit = p.rateCard(tap({ id: 8, quality: 3 }))
  await Promise.resolve()
  p.onHide()
  await p.onShow()
  assert.equal(p.data.activeCard, null)
  assert.equal(p.data.busy, true)
  assert.equal(brain.flashcards.mock.callCount(), 2)
  await p.rateCard(tap({ id: 8, quality: 3 }))
  brain.flashcards.mock.mockImplementation(async () => pageOf())
  finish({ ...card(8), due_at: '2030-01-01T12:00:00Z' })
  await submit
  assert.equal(brain.reviewFlashcard.mock.callCount(), 1)
  assert.equal(brain.flashcards.mock.callCount(), 3)
  assert.equal(p.data.activeCard, null)
  assert.equal(p.data.cardDue, 0)
  assert.equal(p.data.busy, false)
  assert.equal(p.data.listing, false)
})

test('删除二次确认，最后一页清空后回到第一页，卸载后忽略回包', async t => {
  const p = page()
  t.mock.method(brain, 'flashcards', async () => ({ ...pageOf(card(11)), total: 11 }))
  t.mock.method(brain, 'removeFlashcard', async () => ({}))
  await p.loadCards(2)
  p.openCard(tap({ id: 11 }))
  global.wx.showModal = o => o.success({ confirm: false })
  await p.removeCard()
  assert.equal(brain.removeFlashcard.mock.callCount(), 0)
  global.wx.showModal = o => o.success({ confirm: true })
  brain.flashcards.mock.mockImplementation(async q => q.page === 2 ? pageOf() : pageOf(card(1)))
  await Promise.all([p.removeCard(), p.removeCard()])
  assert.equal(brain.removeFlashcard.mock.callCount(), 1)
  assert.equal(brain.removeFlashcard.mock.calls[0].arguments[0], 11)
  assert.equal(p.data.cardPage, 1)
  assert.equal(p.data.cardRows[0].id, 1)
  const loading = p.loadCards()
  p.onUnload()
  t.mock.method(p, 'setData')
  await loading
  assert.equal(p.setData.mock.callCount(), 0)
})
