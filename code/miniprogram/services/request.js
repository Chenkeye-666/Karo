function timezone() {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Shanghai' }
  catch (e) { return 'Asia/Shanghai' }
}

function options(path) {
  const token = wx.getStorageSync('token')
  const header = { 'X-Client-Timezone': timezone() }
  if (token) header.Authorization = 'Bearer ' + token
  return { url: getApp().globalData.baseUrl + path, header, timeout: 15000 }
}

function unpack(res, opts) {
  const body = res.data || {}
  if (res.statusCode === 401 && opts.header.Authorization === 'Bearer ' + wx.getStorageSync('token')) {
    wx.removeStorageSync('token')
    getApp().globalData.token = ''
    wx.reLaunch({ url: '/pages/login/index' })
  }
  if (res.statusCode < 200 || res.statusCode >= 300) {
    const error = body.error || {}
    throw Object.assign(new Error(res.statusCode === 501 ? '此功能正在接入，稍后再试' : error.message || '请求失败'), {
      code: error.code || 'HTTP_' + res.statusCode, status: res.statusCode
    })
  }
  if (!Object.prototype.hasOwnProperty.call(body, 'data')) throw new Error('接口响应格式有误')
  return body.data
}

function networkError() { return new Error('连接失败，请检查网络后重试') }

function request(method, path, data) {
  const opts = options(path)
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
        res.data = JSON.parse(res.data)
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
  opts.header.Accept = 'application/x-ndjson'
  let task, pending = [], result, finished = false, received = false, parseError, errorBody
  function record() {
    const line = decode(pending).trim()
    pending = []
    if (!line) return
    const event = JSON.parse(line)
    if (event.error) { errorBody = event; return }
    if (finished) throw new Error('流结束后收到额外数据')
    if (event.type === 'delta' && typeof event.text === 'string') onDelta(event.text)
    else if (event.type === 'done' && event.data) { result = event.data; finished = true }
    else throw new Error('无法识别流式响应')
  }
  function consume(buffer) {
    for (const byte of new Uint8Array(buffer)) {
      if (byte === 10) record()
      else pending.push(byte)
    }
  }
  const promise = new Promise((resolve, reject) => {
    task = wx.request({ ...opts, method: 'POST', data, enableChunked: true, responseType: 'arraybuffer', timeout: 90000,
      success(res) {
        try {
          if (!received && res.data instanceof ArrayBuffer) consume(res.data)
          if (pending.length) record()
        } catch (e) { parseError = e }
        try {
          if (res.statusCode < 200 || res.statusCode >= 300) unpack({ ...res, data: errorBody || res.data }, opts)
          if (errorBody) throw new Error(errorBody.error.message || '生成中断')
          if (parseError || !finished) throw parseError || new Error('回复中断，请重试')
          resolve(result)
        } catch (e) { reject(e) }
      }, fail: () => reject(networkError()) })
    if (task.onChunkReceived) task.onChunkReceived(({ data: chunk }) => {
      if (parseError) return
      received = true
      try { consume(chunk) } catch (e) { parseError = e }
    })
  })
  return { promise, abort: () => task && task.abort() }
}

module.exports = { request, upload, stream }
