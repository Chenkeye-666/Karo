const test = require('node:test')
const assert = require('node:assert/strict')
const { stream, upload } = require('../services/request')

global.getApp = () => ({ globalData: { baseUrl: 'http://localhost/api/v1' } })
function transport(status, body, chunkSize = 1) {
  let receiver
  global.wx = { getStorageSync: () => 'test', removeStorageSync() {}, reLaunch() {},
    request(opts) {
      assert.ok(opts.header['X-Client-Timezone'])
      assert.equal(opts.header.Authorization, 'Bearer test')
      queueMicrotask(() => {
        const bytes = new TextEncoder().encode(body)
        for (let i = 0; i < bytes.length; i += chunkSize) receiver({ data: bytes.slice(i, i + chunkSize).buffer })
        opts.success({ statusCode: status, data: new ArrayBuffer(0) })
      })
      return { onChunkReceived(fn) { receiver = fn }, abort() {} }
    } }
}
test('中文和 emoji 跨字节分片，最后一帧无换行', async () => {
  transport(200, '{"type":"delta","text":"先看极限🌙"}\r\n{"type":"done","data":{"session_id":12}}')
  let text = ''
  const result = await stream('/solve/sessions', {}, part => { text += part }).promise
  assert.equal(text, '先看极限🌙')
  assert.deepEqual(result, { session_id: 12 })
})
test('中断或错误帧不会被视为成功', async () => {
  for (const body of ['{"type":"delta","text":"部分"}\n', 'broken\n', '{"error":{"message":"已中断"}}\n']) {
    transport(200, body)
    await assert.rejects(stream('/test', {}, () => {}).promise)
  }
})
test('流式端点仍能解析普通 501 信封', async () => {
  transport(501, '{"error":{"code":"NOT_IMPLEMENTED","message":"占位"}}')
  await assert.rejects(stream('/test', {}, () => {}).promise, { code: 'NOT_IMPLEMENTED', status: 501 })
})
test('上传保留 multipart 边界、时区、鉴权，解析微信返回的字符串', async () => {
  global.wx = { getStorageSync: () => 'test', uploadFile(opts) {
    assert.equal(opts.name, 'file')
    assert.equal(opts.header.Authorization, 'Bearer test')
    assert.ok(opts.header['X-Client-Timezone'])
    assert.equal(opts.header['Content-Type'], undefined)
    opts.success({ statusCode: 200, data: '{"data":{"question_text":"题干"}}' })
  } }
  assert.equal((await upload('/solve/ocr', 'tmp.png', {})).question_text, '题干')
})

test('错误帧保留业务码，缺失或重复 done 均不能提交', async () => {
  const done = '{"type":"done","data":{"session_id":12}}\n'
  const part = '{"type":"delta","text":"解题中"}\n'
  for (const body of [part, done + done, done + part, part + '{"error":{"code":"STREAM_INTERRUPTED","message":"中断"}}\n']) {
    transport(200, body, 512)
    await assert.rejects(stream('/test', {}, () => {}).promise, { code: 'STREAM_INTERRUPTED' })
  }
  transport(429, JSON.stringify({ error: { code: 'AI_QUOTA_EXCEEDED', message: '超过限额' } }, null, 2))
  await assert.rejects(stream('/test', {}, () => {}).promise, { status: 429, code: 'AI_QUOTA_EXCEEDED' })
})

test('不支持分片回调时仍读取完整响应', async () => {
  global.wx = { getStorageSync: () => 'test', request(opts) {
    opts.success({ statusCode: 200, data: new TextEncoder().encode('{"type":"done","data":{"session_id":12}}').buffer })
    return {}
  } }
  assert.equal((await stream('/test', {}, () => {}).promise).session_id, 12)
})
