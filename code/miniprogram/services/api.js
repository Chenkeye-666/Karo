const { request } = require('./request')

// ===== 小程序端点表（路径见 contracts/api.md）=====
// status: 已实现 = 后端端点可用（前端可对接，不代表有页面在用）｜ 待实现 = 后端已声明但返回 501 ｜ 后续 = 后续版本
// 页面只从这里取 path，禁止手写 URL
const PATHS = {
  account: {
    dataExport: { method: 'POST', path: '/account/data-export', status: '已实现' },
    dataRequests: { method: 'GET', path: '/account/data-requests', status: '已实现' },
    deleteRequest: { method: 'POST', path: '/account/delete-request', status: '已实现' },
    deleteCancel: { method: 'POST', path: '/account/delete-request/cancel', status: '已实现' },
    otpSend: { method: 'POST', path: '/account/otp/send', status: '已实现' },
    login: { method: 'POST', path: '/account/login', status: '已实现' },
    wechatLogin: { method: 'POST', path: '/account/wechat/login', status: '已实现' },
    me: { method: 'GET', path: '/account/me', status: '已实现' },
    meUpdate: { method: 'PATCH', path: '/account/me', status: '已实现' },
    profile: { method: 'GET', path: '/account/profile', status: '已实现' },
    privacy: { method: 'PUT', path: '/account/privacy', status: '已实现' },
    questionnaire: { method: 'POST', path: '/account/questionnaire', status: '已实现' },
    devices: { method: 'GET', path: '/account/devices', status: '已实现' },
    deviceRevoke: { method: 'DELETE', path: '/account/devices/{id}', status: '已实现' }
  },
  timer: {
    sessions: { method: 'POST', path: '/timer/sessions', status: '已实现' },
    sessionUpdate: { method: 'PATCH', path: '/timer/sessions/{id}', status: '已实现' },
    complete: { method: 'POST', path: '/timer/sessions/{id}/complete', status: '已实现' },
    abort: { method: 'POST', path: '/timer/sessions/{id}/abort', status: '已实现' },
    active: { method: 'GET', path: '/timer/sessions/active', status: '已实现' },
    list: { method: 'GET', path: '/timer/sessions', status: '已实现' },
    stats: { method: 'GET', path: '/timer/stats', status: '已实现' },
    interrupt: { method: 'POST', path: '/timer/sessions/{id}/interrupt', status: '已实现' },
    statsMonth: { method: 'GET', path: '/timer/stats/month', status: '已实现' }
  },
  twin: {
    memories: { method: 'GET', path: '/twin/memories', status: '已实现' },
    memoryDelete: { method: 'DELETE', path: '/twin/memories/{id}', status: '已实现' },
    config: { method: 'POST', path: '/twin/config', status: '已实现' },
    profile: { method: 'GET', path: '/twin/profile', status: '已实现' },
    messages: { method: 'GET', path: '/twin/messages', status: '已实现' },
    messageSend: { method: 'POST', path: '/twin/messages', status: '已实现' },
    memorySearch: { method: 'POST', path: '/twin/memory/search', status: '已实现' },
    proactive: { method: 'GET', path: '/twin/proactive', status: '已实现' },
    intimacy: { method: 'POST', path: '/twin/intimacy', status: '已实现' },
    mood: { method: 'GET', path: '/twin/mood', status: '已实现' }
  },
  brain: {
    flashcardCreate: { method: 'POST', path: '/brain/flashcards', status: '已实现' },
    flashcardList: { method: 'GET', path: '/brain/flashcards', status: '已实现' },
    flashcardReview: { method: 'POST', path: '/brain/flashcards/{id}/review', status: '已实现' },
    flashcardDelete: { method: 'DELETE', path: '/brain/flashcards/{id}', status: '已实现' },
    fileUpload: { method: 'POST', path: '/brain/files', status: '已实现' },
    fileList: { method: 'GET', path: '/brain/files', status: '已实现' },
    fileDetail: { method: 'GET', path: '/brain/files/{id}', status: '已实现' },
    fileDelete: { method: 'DELETE', path: '/brain/files/{id}', status: '已实现' },
    noteList: { method: 'GET', path: '/brain/notes', status: '已实现' },
    noteDelete: { method: 'DELETE', path: '/brain/notes/{id}', status: '已实现' },
    noteCreate: { method: 'POST', path: '/brain/notes', status: '已实现' },
    noteDetail: { method: 'GET', path: '/brain/notes/{id}', status: '已实现' },
    noteUpdate: { method: 'PATCH', path: '/brain/notes/{id}', status: '已实现' },
    diaryCreate: { method: 'POST', path: '/brain/diaries', status: '已实现' },
    diaryList: { method: 'GET', path: '/brain/diaries', status: '已实现' },
    chat: { method: 'POST', path: '/brain/chat', status: '已实现' }
  },
  solve: {
    ocr: { method: 'POST', path: '/solve/ocr', status: '已实现' },
    sessionCreate: { method: 'POST', path: '/solve/sessions', status: '已实现' },
    sessionDetail: { method: 'GET', path: '/solve/sessions/{id}', status: '已实现' },
    sessionList: { method: 'GET', path: '/solve/sessions', status: '已实现' },
    wrongCreate: { method: 'POST', path: '/solve/wrongs', status: '已实现' },
    wrongList: { method: 'GET', path: '/solve/wrongs', status: '已实现' },
    wrongUpdate: { method: 'PATCH', path: '/solve/wrongs/{id}', status: '已实现' },
    wrongDelete: { method: 'DELETE', path: '/solve/wrongs/{id}', status: '已实现' },
    hints: { method: 'POST', path: '/solve/hints', status: '已实现' },
    variants: { method: 'POST', path: '/solve/variants', status: '已实现' }
  },
  los: {
    events: { method: 'POST', path: '/los/events', status: '已实现' },
    profile: { method: 'GET', path: '/los/profile', status: '已实现' },
    rebuild: { method: 'POST', path: '/los/profile/rebuild', status: '已实现' },
    rules: { method: 'GET', path: '/los/rules', status: '待实现' },
    evaluate: { method: 'POST', path: '/los/decisions/evaluate', status: '待实现' },
    signals: { method: 'GET', path: '/los/signals', status: '待实现' },
    signalFeedback: { method: 'POST', path: '/los/signals/{id}/feedback', status: '待实现' },
    stats: { method: 'GET', path: '/los/stats', status: '待实现' }
  },
  palace: {
    room: { method: 'GET', path: '/palace/room', status: '已实现' },
    itemCreate: { method: 'POST', path: '/palace/items', status: '已实现' },
    itemUpdate: { method: 'PATCH', path: '/palace/items/{id}', status: '已实现' },
    itemDelete: { method: 'DELETE', path: '/palace/items/{id}', status: '已实现' },
    itemLink: { method: 'POST', path: '/palace/items/{id}/link', status: '已实现' },
    itemReview: { method: 'POST', path: '/palace/items/{id}/review', status: '已实现' },
    itemList: { method: 'GET', path: '/palace/items', status: '已实现' },
    rewards: { method: 'GET', path: '/palace/rewards', status: '已实现' },
    themeUpdate: { method: 'PATCH', path: '/palace/room', status: '已实现' }
  }
}

// 路径参数替换：fill(PATHS.timer.sessionUpdate.path, { id: 12 }) → '/timer/sessions/12'
function fill(path, params) {
  return path.replace(/\{(\w+)\}/g, (match, key) => String(params[key]))
}

module.exports = {
  PATHS,
  fill,
  // ===== 已实现接口封装（页面直接用这些函数，不要手写 URL）=====
  sendOtp(phone) {
    return request(PATHS.account.otpSend.method, PATHS.account.otpSend.path, { phone }, { auth: false })
  },
  login(phone, code, device = {}) {
    return request(PATHS.account.login.method, PATHS.account.login.path, { phone, code, ...device }, { auth: false })
  },
  wechatLogin(code, device = {}) {
    const { method, path } = PATHS.account.wechatLogin
    return request(method, path, { code, device_id: device.device_id, platform: device.platform }, { auth: false })
  },
  getMe() {
    return request(PATHS.account.me.method, PATHS.account.me.path)
  },
  updateMe(patch) {
    return request(PATHS.account.meUpdate.method, PATHS.account.meUpdate.path, patch)
  },
  getProfile() {
    return request(PATHS.account.profile.method, PATHS.account.profile.path)
  },
  updatePrivacy(patch) {
    return request(PATHS.account.privacy.method, PATHS.account.privacy.path, patch)
  },
  startSession(payload) {
    return request(PATHS.timer.sessions.method, PATHS.timer.sessions.path, payload)
  },
  updateSession(id, action) {
    return request(PATHS.timer.sessionUpdate.method, fill(PATHS.timer.sessionUpdate.path, { id }), { action })
  },
  completeSession(id) {
    return request(PATHS.timer.complete.method, fill(PATHS.timer.complete.path, { id }), {})
  },
  abortSession(id) {
    return request(PATHS.timer.abort.method, fill(PATHS.timer.abort.path, { id }), {})
  },
  getActiveSession() {
    return request(PATHS.timer.active.method, PATHS.timer.active.path)
  },
  listSessions(params) {
    return request(PATHS.timer.list.method, PATHS.timer.list.path, params)
  },
  getStats(range) {
    return request(PATHS.timer.stats.method, PATHS.timer.stats.path + '?range=' + (range || 'today'))
  },
  reportInterrupt(id) {
    const endpoint = PATHS.timer.interrupt
    return request(endpoint.method, fill(endpoint.path, { id }), { count: 1 })
  },
  getMonthStats(month) {
    const q = month ? '?month=' + month : ''
    return request(PATHS.timer.statsMonth.method, PATHS.timer.statsMonth.path + q)
  }
}
