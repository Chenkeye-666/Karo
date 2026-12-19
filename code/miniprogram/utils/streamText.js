// 累积文本只在逻辑层拼接，详情或持久化消息到达前冲刷末帧。
module.exports = function streamText(page, onRender) {
  let value = '', timer, stopped = false
  function flush() {
    clearTimeout(timer)
    timer = null
    if (!stopped && !page.closed && value !== page.data.partial) page.setData({ partial: value }, onRender)
  }
  return {
    append(text) {
      if (stopped || page.closed) return
      value += text
      if (!timer) timer = setTimeout(flush, 50)
    },
    finish() { flush(); stopped = true },
    cancel() { stopped = true; clearTimeout(timer) }
  }
}
