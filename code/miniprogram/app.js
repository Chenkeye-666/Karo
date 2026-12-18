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
  } catch (e) { /* 未创建个人开发配置 */ }
  return 'http://127.0.0.1:5000/api/v1'
}

App({
  globalData: { baseUrl: secureUrl, token: '' },
  onLaunch() {
    const baseUrl = resolveBaseUrl()
    if (wx.getStorageSync('tokenBase') !== baseUrl) {
      wx.removeStorageSync('token')
      wx.setStorageSync('tokenBase', baseUrl)
    }
    this.globalData.baseUrl = baseUrl
    this.globalData.token = wx.getStorageSync('token') || ''
  }
})
