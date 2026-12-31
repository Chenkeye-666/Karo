const assert = require('node:assert/strict')
const solve = require('../services/solve')
const palace = require('../services/palace')
const brain = require('../services/brain')

function installWx(baseUrl, covered = new Set()) {
  const app = { globalData: { baseUrl } }
  let token = ''
  global.getApp = () => app
  function record(method, url) {
    const path = url.pathname.slice(new URL(baseUrl).pathname.length).replace(/\/\d+(?=\/|$)/g, '/{id}')
    covered.add(method + ' ' + path)
  }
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
        if (res.ok) record(opts.header['X-HTTP-Method-Override'] || opts.method, url)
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
        if (res.ok) record('POST', new URL(opts.url))
        opts.success({ statusCode: res.status, data: await res.text() })
      }).catch(opts.fail)
    }
  }

  return value => { token = value }
}

// 仅在集成测试的空白数据库运行。提示草稿不应进入历史、详情或错题本。
async function checkHints(question_text) {
  const first = await solve.hint({ question_text, subject_tag: '数学', level: 1 })
  const { session_id } = first
  assert.ok(session_id > 0)
  for (const level of [1, 2, 3]) {
    const data = level === 1 ? first : await solve.hint({ session_id, level })
    assert.deepEqual(Object.keys(data).sort(), ['hint', 'level', 'session_id', 'total_levels'])
    assert.equal(data.total_levels, 3)
    assert.equal(data.session_id, session_id)
    assert.equal(data.level, level)
    assert.ok(data.hint.trim())
  }
  assert.equal((await solve.history({ page: 1, page_size: 1 })).total, 0)
  await assert.rejects(solve.detail(session_id), { status: 404 })
  await assert.rejects(solve.save(session_id), { status: 404 })
}

async function checkSolvePalace(file, note) {
  const photo = await solve.ocr('sample.png', '数学')
  assert.ok(photo.question_text && Array.isArray(photo.uncertain_segments))
  const question = '求解一元一次方程 2x+3=7。'
  await checkHints(question)
  const deltas = []
  const done = await solve.solve({ source: 'photo', question_text: question, image_url: photo.image_url,
    subject_tag: '数学' }, delta => deltas.push(delta)).promise
  assert.ok(done.session_id && deltas.length)
  const result = await solve.detail(done.session_id)
  const history = await solve.history({ subject_tag: '数学', page: 1, page_size: 1 })
  assert.equal(history.total, 1)
  assert.equal(history.items[0].id, done.session_id)
  assert.equal(history.items[0].final_answer, undefined)
  assert.equal(result.question_text, question)
  assert.ok(Array.isArray(result.solution_steps) && result.solution_steps.length && result.final_answer)
  assert.equal(typeof result.needs_review, 'boolean')
  console.log('OCR placeholder:', photo.uncertain_segments.some(s => s.includes('占位')),
    'deltas:', deltas.length, 'answer:', result.final_answer.slice(0, 60), 'review:', result.needs_review)
  const { wrong } = await solve.save(done.session_id, '移项')
  let added
  try {
    const practice = await solve.variants({ wrong_id: wrong.id, count: 1, difficulty: 'same' })
    assert.equal(practice.wrong_id, wrong.id)
    assert.ok(practice.items[0].question_text && practice.items[0].answer)
    assert.ok(Array.isArray(practice.items[0].solution_steps))
    await assert.rejects(solve.save(done.session_id, '重复'), { status: 409, code: 'WRONG_DUPLICATE' })
    const list = await solve.list({ subject_tag: '数学', review_status: 'new', page: 1, page_size: 1 })
    assert.equal(list.total, 1)
    assert.deepEqual((await solve.list({ page: 2, page_size: 1 })).items, [])
    const card = list.items.find(w => w.id === wrong.id)
    assert.equal(card.answer, result.final_answer)
    assert.deepEqual(card.knowledge_tags, result.knowledge_tags)
    const saved = await solve.update(wrong.id, { wrong_reason: '移项变号' })
    assert.equal(saved.wrong.wrong_reason, '移项变号')
    assert.equal(saved.wrong.review_status, 'new')
    const { wrong: changed } = await solve.update(wrong.id, { review_status: 'reviewed', wrong_reason: '符号' })
    assert.equal(changed.review_status, 'reviewed')
    const initial = await palace.room()
    assert.deepEqual(initial.themes.map(t => t.id), ['library', 'forest', 'ocean'])
    await assert.rejects(palace.theme('forest'), { status: 409, code: 'PALACE_THEME_LOCKED' })
    assert.equal((await palace.room()).room.theme, 'library')
    assert.ok(initial.room.grid_w >= 3 && initial.items.length >= 2)
    added = await palace.place({ item_type: 'lamp', grid_x: 0, grid_y: 0 })
    assert.notDeepEqual([added.grid_x, added.grid_y], [0, 0])
    const moved = await palace.edit(added.id, { name: '复习台灯', grid_x: 2, grid_y: 2 })
    assert.equal(moved.name, '复习台灯')
    assert.equal(moved.grid_y, 2)
    let count = 0
    for (const [type, resource, remove] of [['file', file, brain.removeFile], ['note', note, brain.removeNote], ['wrong', wrong, solve.remove]]) {
      const linked = await palace.link(added.id, { link_type: type, link_id: resource.id })
      assert.equal(linked.link_id, resource.id)
      const review = await palace.review(added.id)
      assert.ok(review.title && review.content)
      assert.equal(review.review_count, ++count)
      const cleared = await palace.link(added.id, { link_type: 'none', link_id: null })
      assert.equal(cleared.link_id, null)
      await palace.link(added.id, { link_type: type, link_id: resource.id })
      if (type === 'wrong') {
        while (count < 5) assert.equal((await palace.review(added.id)).review_count, ++count)
        const rewards = await palace.rewards()
        const reward = rewards.items.find(item => item.achievement_code === 'review_5')
        assert.equal(reward.status, 'granted')
        assert.deepEqual((await palace.rewards()).items, rewards.items)
        await assert.rejects(palace.remove(reward.item_id), { status: 409, code: 'PALACE_REWARD_LOCKED' })
        const changed = await palace.theme('forest')
        assert.equal(changed.room.theme, 'forest')
        assert.ok(changed.themes.find(t => t.id === 'forest').unlocked)
        assert.equal((await palace.room()).room.theme, 'forest')
      }
      await remove(resource.id)
      const item = (await palace.items()).items.find(item => item.id === added.id)
      assert.equal(item.link_type, 'none')
      assert.equal(item.link_id, null)
    }
    assert.equal((await palace.items()).items.find(item => item.id === added.id).review_count, count)
  } finally {
    if (added) await palace.remove(added.id)
  }
  assert.ok(!(await solve.list({})).items.some(w => w.id === wrong.id))
  assert.ok(!(await palace.items()).items.some(item => item.id === added.id))
}
module.exports = { installWx, checkSolvePalace }
