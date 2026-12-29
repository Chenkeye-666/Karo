const test = require('node:test')
const assert = require('node:assert/strict')
const brain = require('../services/brain')
const event = dataset => ({ currentTarget: { dataset } })

function page(tab) {
  let config
  global.Page = definition => { config = definition }
  const path = require.resolve('../pages/brain/index')
  delete require.cache[path]
  require(path)
  return { ...config, data: { ...structuredClone(config.data), tab }, setData(patch, done) {
    for (const [name, value] of Object.entries(patch)) {
      const row = /^(\w+)\[(\d+)\]$/.exec(name)
      if (row) this.data[row[1]][row[2]] = value
      else this.data[name] = value
    }
    if (done) done()
  } }
}

test('翻页只发送新增行，并避免跨设备更新造成重复笔记', async t => {
  const p = page('notes')
  t.mock.method(brain, 'notes', async q => ({
    items: q.page === 1 ? [{ id: 1 }, { id: 2 }] : [{ id: 2 }, { id: 3 }], total: 3
  }))
  await p.list()
  t.mock.method(p, 'setData')
  await p.list(event({ more: true }))
  assert.deepEqual(p.data.notes.map(row => row.id), [1, 2, 3])
  assert.equal(p.data.more, false)
  const last = p.setData.mock.calls.at(-1).arguments[0]
  assert.equal(last.notes, undefined)
  assert.deepEqual(last['notes[2]'], { id: 3 })
})

test('原件被其他设备删除后切换页面，保留草稿并允许另存', async t => {
  const p = page('notes')
  global.wx = { showToast() {} }
  p.setData({ editing: { id: 5, version: 2 }, title: '高数', markdown: '手写推导' })
  t.mock.method(brain, 'updateNote', async () => { throw Object.assign(Error('not found'), { status: 404 }) })
  t.mock.method(brain, 'saveNote', async data => ({ ...data, id: 9 }))
  await p.saveNote()
  await p.tab(event({ tab: 'chat' }))
  await p.tab(event({ tab: 'notes' }))
  assert.equal(p.data.conflict, true)
  assert.equal(p.data.markdown, '手写推导')
  await p.saveNote(event({ copy: true }))
  assert.equal(p.data.note.id, 9)
  assert.equal(p.data.note.content_md, '手写推导')
  assert.equal(brain.updateNote.mock.callCount(), 1)
})

test('文件引用定位第二页对应切片，未发起额外翻页，返回定位来源列表', async t => {
  const p = page('chat')
  const targets = []
  global.wx = { pageScrollTo: options => targets.push(options.selector) }
  const chunks = Array.from({ length: 24 }, (_, seq) => ({ seq, content: '段落' + seq }))
  t.mock.method(brain, 'file', async id => ({ id, parse_status: 'ok', chunks }))
  p.setData({ answer: '原文', citations: [{ source_type: 'file', source_id: 9, seq: 17 }] })
  await p.citation(event({ index: 0 }))
  assert.equal(p.data.parts[7].seq, 17)
  assert.equal(p.data.offset, 10)
  p.chunkPage(event({ step: '1' }))
  assert.equal(p.data.parts.length, 4)
  assert.equal(p.data.hasNext, false)
  p.closeFile()
  assert.deepEqual(targets, ['#chunk-17', '#file-title', '#sources'])
  assert.equal(p.data.answer, '原文')
})

test('终止问答后迟到的网络异常不会污染当前页面', async t => {
  const p = page('chat')
  p.setData({ question: '题目' })
  let fail
  t.mock.method(brain, 'chat', () => ({ promise: new Promise((resolve, reject) => { fail = reject }), abort() {} }))
  t.mock.method(brain, 'notes', async () => ({ items: [], total: 0 }))
  const answer = p.ask()
  await p.tab(event({ tab: 'notes' }))
  fail(Error('已断网'))
  await answer
  assert.equal(p.data.error, '')
  assert.equal(p.data.asking, false)
})

test('迟到的资料列表和引用响应不会越过切页与卸载', async t => {
  const p = page('files')
  let finishList, finishCitation
  t.mock.method(brain, 'files', () => new Promise(resolve => { finishList = resolve }))
  t.mock.method(brain, 'note', () => new Promise(resolve => { finishCitation = resolve }))
  const list = p.list()
  await p.tab(event({ tab: 'chat' }))
  finishList({ items: [{ id: 4 }], total: 1 })
  await list
  assert.deepEqual(p.data.files, [])
  assert.equal(p.data.listing, false)
  p.setData({ citations: [{ source_type: 'note', source_id: 42 }] })
  const citation = p.citation(event({ index: 0 }))
  p.onUnload()
  t.mock.method(p, 'setData')
  finishCitation({ id: 42 })
  await citation
  assert.equal(p.setData.mock.callCount(), 0)
})
