const { PATHS } = require('./api')
const { request, serverNow } = require('./request')
const p = PATHS.los

function record(data) {
  return request(p.events.method, p.events.path, data, { timeout: 8000 })
}
function profile() { return request(p.profile.method, p.profile.path) }
function rebuild() { return request(p.rebuild.method, p.rebuild.path, {}, { timeout: 30000 }) }

// 只提取投影需要的字段。幂等键取自业务回包，同一结果重试不重复累计。
function eventFor(name, row, quality) {
  if (!row) return
  const id = name === 'palace.item_reviewed' ? row.item_id : row.id
  if (!Number.isSafeInteger(id) || id < 1) return
  const payload = {}
  let key = String(id)
  switch (name) {
    case 'timer.completed':
      if (row.status !== 'completed' || !Number.isInteger(row.duration_sec) || row.duration_sec < 0) return
      payload.duration_sec = row.duration_sec
      payload.interrupted = row.interrupt_count > 0
      payload.subject_tag = row.subject_tag
      break
    case 'solve.wrong_added':
      payload.subject_tag = row.subject_tag
      break
    case 'solve.wrong_mastered':
      if (row.review_status !== 'mastered') return
      break
    case 'twin.emotion_updated':
      if (!['calm', 'anxious', 'crushed', 'happy'].includes(row.emotion)) return
      payload.emotion = row.emotion
      break
    case 'brain.flashcard_reviewed': {
      const at = Date.parse(row.last_review_at)
      if (!Number.isFinite(at) || !Number.isInteger(quality) || quality < 0 || quality > 5) return
      key += ':' + at
      payload.quality = quality
      break
    }
    case 'palace.item_reviewed':
      if (!Number.isSafeInteger(row.review_count) || row.review_count < 1) return
      key += ':' + row.review_count
      break
    default: return
  }
  // 固定发生时间，重试旧事件时不把它排到较新的心情或学习记录之后。
  const at = name === 'timer.completed' ? row.end_at : name === 'solve.wrong_mastered' ? row.updated_at :
    name === 'brain.flashcard_reviewed' || name === 'palace.item_reviewed' ? row.last_review_at : row.created_at
  return { event_name: name, event_id: key, source_module: name.split('.')[0], schema_version: 'v1',
    occurred_at: new Date(Number.isFinite(Date.parse(at)) ? at : serverNow()).toISOString(), payload }
}

function session() {
  try { return wx.getStorageSync('token') || '' } catch (err) { return '' }
}
// 业务请求开始前捕获会话。换号、延迟响应、学情服务故障均不得影响原操作。
// 本次会话内保留少量失败事件供手动更新重试，不将学习记录或凭证写入磁盘。
let queue
function currentQueue(token) {
  if (!queue || token !== queue.token) queue = { token, pending: new Map(), failed: new Map() }
  return queue
}
function send(q, data) {
  const key = data.event_name + ':' + data.event_id
  if (q.pending.has(key)) return q.pending.get(key)
  const task = record(data).then(() => { q.failed.delete(key) }, () => {
    q.failed.set(key, data)
    if (q.failed.size > 50) q.failed.delete(q.failed.keys().next().value)
  }).finally(() => q.pending.delete(key))
  q.pending.set(key, task)
  return task
}
function tracker() {
  const token = session()
  return (name, row, quality) => {
    if (!token || session() !== token) return
    const data = eventFor(name, row, quality)
    if (!data) return
    try { return send(currentQueue(token), data) } catch (err) { /* 学情不可用时保留业务成功状态 */ }
  }
}
async function syncProfile() {
  const token = session()
  const q = currentQueue(token)
  const guard = () => {
    if (!token || session() !== token) throw new Error('登录状态已变更，请重新打开学情画像')
  }
  guard()
  await Promise.all([...q.pending.values()])
  for (const data of [...q.failed.values()]) {
    guard()
    await send(q, data)
    if (q.failed.size && q.failed.has(data.event_name + ':' + data.event_id)) {
      throw new Error('部分学习记录还未同步，请稍后重新更新')
    }
  }
  guard()
  return rebuild()
}

module.exports = { record, profile, rebuild, tracker, syncProfile, eventFor }
