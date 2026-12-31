// 导出原文仅保存在逻辑层。用户点保存或发送时才写临时文件，系统操作结束立即清理。
function deliveryOptions() {
  const writable = !!(wx.env && wx.env.USER_DATA_PATH && wx.getFileSystemManager)
  let platform
  try { platform = wx.getDeviceInfo().platform } catch (e) { /* 老版本按接口判断 */ }
  return { canSave: writable && !['ios', 'android', 'ohos'].includes(platform) && typeof wx.saveFileToDisk === 'function',
    canShare: writable && typeof wx.shareFileMessage === 'function' }
}

function remove(filePath) {
  try { wx.getFileSystemManager().unlinkSync(filePath) } catch (e) { /* 已清理或留待下次打开时重试 */ }
}

// 上次若被系统直接关闭，原生选择器没有机会回调。只清理本模块生成的文件。
function cleanExports() {
  try {
    const dir = wx.env.USER_DATA_PATH
    const files = wx.getFileSystemManager().readdirSync(dir)
    files.filter(name => /^Karo-export-\d+-\d+\.json$/.test(name)).forEach(name => remove(dir + '/' + name))
  } catch (e) { /* 旧版客户端不支持文件系统 */ }
}

function deliver(session, save) {
  const action = save ? 'saveFileToDisk' : 'shareFileMessage'
  const filename = 'Karo-export-' + Date.now() + '-' + Math.floor(Math.random() * 1e6) + '.json'
  const path = wx.env.USER_DATA_PATH + '/' + filename
  session.file = path
  return new Promise((resolve, reject) => {
    const failed = () => reject(new Error('操作未完成，请检查可用空间或更换微信客户端后重试。'))
    try {
      // 与点击处于同一调用栈，避免系统文件选择器丢失用户手势。
      wx.getFileSystemManager().writeFileSync(path, session.json, 'utf8')
      wx[action]({ filePath: path, fileName: filename, success: () => resolve(true),
        fail: err => /cancel/i.test(err && err.errMsg) ? resolve(false) : failed() })
    } catch (err) { failed() }
  }).finally(() => {
    remove(path)
    session.file = null
  })
}

module.exports = { deliveryOptions, deliver, cleanExports, remove }
