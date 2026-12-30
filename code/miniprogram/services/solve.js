const { PATHS, fill } = require('./api')
const { request, upload, stream } = require('./request')
const p = PATHS.solve
module.exports = {
  history: query => request(p.sessionList.method, p.sessionList.path, query),
  // 首次同步生成三层提示，给模型留出时间，不自动重发计费请求。
  hint: payload => request(p.hints.method, p.hints.path, payload, { timeout: 60000 }),
  variants: payload => request(p.variants.method, p.variants.path, payload, { timeout: 90000 }),
  ocr: (file, subject_tag) => upload(p.ocr.path, file, { subject_tag }),
  solve: (payload, onDelta) => stream(p.sessionCreate.path, payload, onDelta),
  detail: id => request(p.sessionDetail.method, fill(p.sessionDetail.path, { id })),
  save: (session_id, reason) => request(p.wrongCreate.method, p.wrongCreate.path,
    reason ? { session_id, wrong_reason: reason } : { session_id }),
  list: query => request(p.wrongList.method, p.wrongList.path, query),
  update: (id, patch) => request(p.wrongUpdate.method, fill(p.wrongUpdate.path, { id }), patch),
  remove: id => request(p.wrongDelete.method, fill(p.wrongDelete.path, { id }))
}
