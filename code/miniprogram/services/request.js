function timezone() {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone
    if (tz === 'UTC') return tz
    if (typeof tz === 'string' && tz !== 'Asia/Beijing' && tz !== 'Etc/Unknown' &&
        /^(Africa|America|Antarctica|Arctic|Asia|Atlantic|Australia|Europe|Indian|Pacific|Etc)(\/[A-Za-z0-9_+-]+){1,2}$/.test(tz)) {
      new Intl.DateTimeFormat('en', { timeZone: tz }) // RangeError 表示当前运行时不认识该时区
      return tz
    }
  } catch (e) { /* 部分旧版 WebView 缺少 Intl */ }
  return 'Asia/Shanghai'
}

function options(path, { auth = true, timeout = 15000 } = {}) {
  const token = auth && wx.getStorageSync('token')
  const header = { 'X-Client-Timezone': timezone() }
  if (token) header.Authorization = 'Bearer ' + token
  return { url: getApp().globalData.baseUrl + path, header, timeout }
}

let serverOffsetMs = 0
function serverNow() { return Date.now() + serverOffsetMs }

function unpack(res, opts) {
  const body = res.data || {}
  const ts = Date.parse(body.meta && body.meta.server_time)
  if (Number.isFinite(ts)) serverOffsetMs = ts - Date.now()
  if (res.statusCode === 401 && opts.header.Authorization === 'Bearer ' + wx.getStorageSync('token')) {
    wx.removeStorageSync('token')
    getApp().globalData.token = ''
    wx.reLaunch({ url: '/pages/login/index?expired=1' })
  }
  if (res.statusCode < 200 || res.statusCode >= 300) {
    const error = body.error || {}
    // 微信开启分片时，首帧前的 HTTP 错误可能只有状态码，不能重发 POST 获取正文。
    const unavailable = res.statusCode === 501
    const fallback = res.statusCode === 413 ? '上传文件超过大小限制'
      : res.statusCode === 429 ? '请求次数已达上限，请稍后再试' : '请求失败'
    throw Object.assign(new Error(unavailable ? '此功能正在接入，稍后再试' : error.message || fallback), {
      code: error.code || (unavailable ? 'NOT_IMPLEMENTED' : 'HTTP_' + res.statusCode), status: res.statusCode
    })
  }
  if (!Object.prototype.hasOwnProperty.call(body, 'data')) throw new Error('接口响应格式有误')
  return body.data
}

function networkError() { return new Error('连接失败，请检查网络后重试') }

function request(method, path, data, config) {
  const opts = options(path, config)
  if (method === 'PATCH') {
    opts.header['X-HTTP-Method-Override'] = 'PATCH'
    method = 'POST'
  }
  return new Promise((resolve, reject) => {
    wx.request({ ...opts, method, data, success(res) {
      try { resolve(unpack(res, opts)) } catch (e) { reject(e) }
    }, fail: () => reject(networkError()) })
  })
}

function upload(path, filePath, formData) {
  const opts = options(path)
  return new Promise((resolve, reject) => {
    wx.uploadFile({ ...opts, timeout: 60000, filePath, name: 'file', formData, success(res) {
      try {
        if (typeof res.data === 'string') {
          try { res.data = JSON.parse(res.data) } catch (e) { res.data = {} }
        }
        resolve(unpack(res, opts))
      } catch (e) { reject(e) }
    }, fail: () => reject(networkError()) })
  })
}

// RFC 8259 JSON records are delimited by ASCII LF. Decode only complete records,
// so a network boundary may split both a JSON token and a UTF-8 code point.
function decode(bytes) {
  return decodeURIComponent(Array.from(bytes, b => '%' + ('0' + b.toString(16)).slice(-2)).join(''))
}

function stream(path, data, onDelta) {
  const opts = options(path)
  opts.header['Content-Type'] = 'application/json'
  opts.header.Accept = 'application/x-ndjson'
  let aborted = false, rejectRequest, task, pending = [], result, finished = false, received = false, parseError, errorBody
  // 首行前错误可能是带缩进的普通 JSON，保留有限的原始字节以便按 HTTP 状态解析。
  const prefix = []
  function record(text) {
    const line = (typeof text === 'string' ? text : decode(pending)).trim()
    pending = []
    if (!line) return
    const event = JSON.parse(line)
    if (finished || errorBody) throw new Error('流结束后收到额外数据')
    if (event.error) { errorBody = event; return }
    if (event.type === 'delta' && typeof event.text === 'string') onDelta(event.text)
    else if (event.type === 'done' && event.data && typeof event.data === 'object' && !Array.isArray(event.data)) { result = event.data; finished = true }
    else throw new Error('无法识别流式响应')
  }
  function consume(buffer) {
    for (const byte of new Uint8Array(buffer)) {
      if (prefix.length < 16384 && !finished) prefix.push(byte)
      if (parseError) continue
      if (byte === 10) {
        try { record() } catch (e) { parseError = e }
      } else pending.push(byte)
    }
  }
  const promise = new Promise((resolve, reject) => {
    rejectRequest = reject
    task = wx.request({ ...opts, method: 'POST', data, dataType: 'text', enableChunked: true, responseType: 'arraybuffer', timeout: 90000,
      success(res) {
        try {
          if (aborted) return
          if (!received && typeof res.data === 'string') res.data.split('\n').forEach(line => record(line))
          if (!received && res.data instanceof ArrayBuffer) consume(res.data)
          if (pending.length) record()
        } catch (e) { parseError = e }
        try {
          if (res.statusCode < 200 || res.statusCode >= 300) {
            let body = errorBody || res.data
            if (!errorBody && (prefix.length || typeof body === 'string' && body)) {
              try { body = JSON.parse(prefix.length ? decode(prefix) : body) } catch (err) { /* 仍保留 HTTP 状态 */ }
            }
            unpack({ ...res, data: body }, opts)
          }
          if (errorBody) throw Object.assign(new Error(errorBody.error.message || '生成中断，请重试'), { code: errorBody.error.code })
          if (parseError || !finished) {
            throw Object.assign(new Error('回复中断，请重试'), { code: 'STREAM_INTERRUPTED' })
          }
          resolve(result)
        } catch (e) { reject(e) }
      }, fail: () => reject(networkError()) })
    if (task && typeof task.onChunkReceived === 'function') task.onChunkReceived(({ data: chunk }) => {
      if (aborted || !chunk || !chunk.byteLength) return
      received = true
      try { consume(chunk) } catch (e) { parseError = e }
    })
  })
  return { promise, abort() {
    if (aborted) return
    aborted = true
    rejectRequest(Object.assign(new Error('已停止生成'), { code: 'ABORTED' }))
    if (task && typeof task.abort === 'function') task.abort()
  } }
}

module.exports = { request, upload, stream, serverNow }
