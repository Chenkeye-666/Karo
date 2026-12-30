const secureUrl = 'https://karo.chenkeye.ltd/api/v1'
function resolveBaseUrl() {
  let env
  try { env = wx.getAccountInfoSync().miniProgram.envVersion } catch (e) { return secureUrl }
  if (env !== 'develop') return secureUrl
  try {
    const local = require('./local.config.js')
    if (local && typeof local.baseUrl === 'string' && /^https?:\/\//.test(local.baseUrl)) {
      return local.baseUrl.replace(/\/+$/, '')
    }
  } catch (e) { /* 开发者工具也可能按 packOptions 过滤本地文件 */ }
  // 仅开发版支持从调试器设置 wx.setStorageSync('karo:devBaseUrl', url)，重新编译生效。
  const url = wx.getStorageSync('karo:devBaseUrl')
  if (typeof url === 'string' && /^https?:\/\/[^\s/?#]+(\/[^\s?#]*)?$/.test(url)) return url.replace(/\/+$/, '')
  return 'http://127.0.0.1:5000/api/v1'
}

App({
  globalData: { baseUrl: secureUrl, token: '' },
  onLaunch() {
    // 微信进程被系统回收时，原生文件选择器可能来不及回调。
    if (wx.env && wx.env.USER_DATA_PATH && typeof wx.getFileSystemManager === 'function') {
      require('./utils/dataExport').cleanExports()
    }
    const baseUrl = resolveBaseUrl()
    if (wx.getStorageSync('tokenBase') !== baseUrl) {
      wx.removeStorageSync('token')
      wx.setStorageSync('tokenBase', baseUrl)
    }
    this.globalData.baseUrl = baseUrl
    this.globalData.token = wx.getStorageSync('token') || ''
  }
})
