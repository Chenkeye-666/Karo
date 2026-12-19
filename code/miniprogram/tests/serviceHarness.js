const assert = require('node:assert/strict')
const solve = require('../services/solve')
const palace = require('../services/palace')

function installWx(baseUrl) {
  const app = { globalData: { baseUrl } }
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
      const text = (opts.formData.filename || opts.filePath).endsWith('.txt') ? '复习导数的定义' : 'invalid image'
      const blob = opts.filePath === 'sample.png'
        ? new Blob([Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64')], { type: 'image/png' })
        : new Blob([text])
      form.append(opts.name, blob, opts.filePath)
      for (const [k, v] of Object.entries(opts.formData || {})) form.append(k, v)
      fetch(opts.url, { method: 'POST', headers: opts.header, body: form }).then(async res => {
        opts.success({ statusCode: res.status, data: await res.text() })
      }).catch(opts.fail)
    }
  }

  return value => { token = value }
}

// 只操作本轮新建的错题和物品，默认家具保持原样。
async function checkSolvePalace(file, note) {
  const photo = await solve.ocr('sample.png', '数学')
  assert.ok(photo.question_text && Array.isArray(photo.uncertain_segments))
  const question = '求解一元一次方程 2x+3=7。'
  const deltas = []
  const done = await solve.solve({ source: 'photo', question_text: question, image_url: photo.image_url,
    subject_tag: '数学' }, delta => deltas.push(delta)).promise
  assert.ok(done.session_id && deltas.length)
  const result = await solve.detail(done.session_id)
  assert.equal(result.question_text, question)
  assert.ok(Array.isArray(result.solution_steps) && result.solution_steps.length && result.final_answer)
  assert.equal(typeof result.needs_review, 'boolean')
  console.log('OCR placeholder:', photo.uncertain_segments.some(s => s.includes('占位')),
    'deltas:', deltas.length, 'answer:', result.final_answer.slice(0, 60), 'review:', result.needs_review)
  const { wrong } = await solve.save(done.session_id, '移项')
  let added
  try {
    await assert.rejects(solve.save(done.session_id, '重复'), { status: 409, code: 'WRONG_DUPLICATE' })
    const list = await solve.list({ subject_tag: '数学', review_status: 'new' })
    const card = list.items.find(w => w.id === wrong.id)
    assert.equal(card.answer, result.final_answer)
    assert.deepEqual(card.knowledge_tags, result.knowledge_tags)
    const saved = await solve.update(wrong.id, { wrong_reason: '移项变号' })
    assert.equal(saved.wrong.wrong_reason, '移项变号')
    assert.equal(saved.wrong.review_status, 'new')
    const { wrong: changed } = await solve.update(wrong.id, { review_status: 'reviewed', wrong_reason: '符号' })
    assert.equal(changed.review_status, 'reviewed')
    const initial = await palace.room()
    assert.ok(initial.room.grid_w >= 3 && initial.items.length >= 2)
    added = await palace.place({ item_type: 'lamp', grid_x: 0, grid_y: 0 })
    assert.notDeepEqual([added.grid_x, added.grid_y], [0, 0])
    const moved = await palace.edit(added.id, { name: '复习台灯', grid_x: 2, grid_y: 2 })
    assert.equal(moved.name, '复习台灯')
    assert.equal(moved.grid_y, 2)
    let count = 0
    for (const [type, resource] of [['file', file], ['note', note], ['wrong', wrong]]) {
      const linked = await palace.link(added.id, { link_type: type, link_id: resource.id })
      assert.equal(linked.link_id, resource.id)
      const review = await palace.review(added.id)
      assert.ok(review.title && review.content)
      assert.equal(review.review_count, ++count)
    }
    assert.equal((await palace.items()).items.find(item => item.id === added.id).review_count, count)
  } finally {
    try { if (added) await palace.remove(added.id) }
    finally { await solve.remove(wrong.id) }
  }
  assert.ok(!(await solve.list({})).items.some(w => w.id === wrong.id))
  assert.ok(!(await palace.items()).items.some(item => item.id === added.id))
}
module.exports = { installWx, checkSolvePalace }
