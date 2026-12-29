const api = require('../../services/api')

const COUNTDOWN_SEC = 60
const WECHAT_TIMEOUT_MS = 10000

function devicePlatform() {
  // 平台仅用于设备展示，读取失败时仍允许登录。
  try {
    const info = typeof wx.getDeviceInfo === 'function' && wx.getDeviceInfo()
    return (info && info.platform) || 'wechat'
  } catch (err) {
    return 'wechat'
  }
}

function loginDevice() {
  let device_id = wx.getStorageSync('device_id')
  if (!device_id) {
    device_id = Date.now().toString(36) + '-' + Math.random().toString(36).slice(2)
    wx.setStorageSync('device_id', device_id)
  }
  return { device_id, platform: devicePlatform() }
}

// 临时凭证仅用于本次请求。重试时重新调用 wx.login。
function wechatCode() {
  let timer
  const result = new Promise((resolve, reject) => {
    const fail = () => reject(new Error('微信登录失败，请重试'))
    // 部分运行环境可能不触发任何回调，超时后不再消费迟到的凭证。
    timer = setTimeout(() => reject(new Error('微信登录超时，请重试')), WECHAT_TIMEOUT_MS)
    wx.login({
      timeout: WECHAT_TIMEOUT_MS,
      success(res) {
        if (!res || typeof res.code !== 'string' || !res.code.trim()) return fail()
        resolve(res.code)
      },
      fail
    })
  })
  return result.finally(() => clearTimeout(timer))
}

Page({
  data: {
    phoneMode: false,
    phone: '',
    code: '',
    devCode: '',
    countdown: 0,
    sending: false,
    agreed: false,
    loading: false
  },

  onLoad(query) {
    if (query && query.expired === '1') wx.showToast({ title: '登录已过期，请重新登录', icon: 'none' })
    if (wx.getStorageSync('token')) {
      wx.switchTab({ url: '/pages/twin/index' })
    }
  },

  onUnload() {
    this.closed = true
    if (this.timer) clearInterval(this.timer)
  },

  onPhoneInput(e) {
    if (this.data.loading || this.data.sending || e.detail.value === this.data.phone) return
    this.setData({ phone: e.detail.value, code: '', devCode: '' })
  },

  toggleLogin() {
    if (!this.data.loading && !this.data.sending) this.setData({ phoneMode: !this.data.phoneMode })
  },

  onCodeInput(e) {
    this.setData({ code: e.detail.value })
  },

  onAgreeChange(e) {
    this.setData({ agreed: e.detail.value.length > 0 })
  },

  terms(e) {
    const privacy = e.currentTarget.dataset.type === 'privacy'
    wx.showModal({
      title: privacy ? '隐私政策（测试版）' : '用户协议（测试版）',
      content: privacy
        ? '微信登录使用微信用户标识，不获取手机号。验证码登录使用手机号。设备标识用于设备管理。学习资料、问卷、对话及学习记录会传至测试服务器。学伴对话、识别图片、解题输入、智脑提问和匹配到的资料片段可能交由第三方模型处理。请勿上传敏感或他人的个人信息。可在个人页管理隐私偏好。'
        : '当前版本仅用于团队学习功能测试。请使用有权使用的学习材料，勿上传违法或侵权内容。AI 生成的解释和答案可能有误，请自行核对。测试期间数据可能被重置。',
      showCancel: false, confirmText: '我知道了'
    })
  },

  sendCode() {
    if (!this.data.agreed) return wx.showToast({ title: '请先勾选用户协议', icon: 'none' })
    if (!/^1[3-9]\d{9}$/.test(this.data.phone)) {
      return wx.showToast({ title: '请输入正确的手机号', icon: 'none' })
    }
    if (this.data.countdown > 0 || this.data.sending || this.data.loading) return
    this.setData({ sending: true, devCode: '', code: '' })
    return api.sendOtp(this.data.phone).then((data) => {
      if (this.closed) return
      // dev 环境后端会把验证码一起返回，正式环境走短信
      let develop = false
      try { develop = wx.getAccountInfoSync().miniProgram.envVersion === 'develop' }
      catch (e) { /* 无法确认版本时不展示测试码 */ }
      this.setData({ devCode: develop ? data.dev_code || '' : '', countdown: COUNTDOWN_SEC })
      wx.showToast({ title: '验证码已发送', icon: 'none' })
      this.setData({ sending: false })
      clearInterval(this.timer)
      this.timer = setInterval(() => {
        const next = this.data.countdown - 1
        this.setData({ countdown: next })
        if (next <= 0) clearInterval(this.timer)
      }, 1000)
    }).catch((err) => {
      if (this.closed) return
      this.setData({ sending: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  login() {
    return this.submitLogin('phone')
  },

  wechatLogin() {
    return this.submitLogin('wechat')
  },

  async submitLogin(mode) {
    if (this.data.loading || this.data.sending) return
    if (!this.data.agreed) {
      return wx.showToast({ title: '请先勾选用户协议', icon: 'none' })
    }
    if (mode === 'phone' && (!/^1[3-9]\d{9}$/.test(this.data.phone) || !/^\d{6}$/.test(this.data.code))) {
      return wx.showToast({ title: '请填写手机号和验证码', icon: 'none' })
    }
    this.setData({ loading: true })
    try {
      const device = loginDevice()
      const code = mode === 'wechat' ? await wechatCode() : this.data.code
      if (this.closed) return
      const data = mode === 'wechat'
        ? await api.wechatLogin(code, device)
        : await api.login(this.data.phone, this.data.code, device)
      if (this.closed) return
      if (!data || !data.access_token) throw new Error('登录信息无效，请重试')
      wx.setStorageSync('token', data.access_token)
      getApp().globalData.token = data.access_token
      wx.showToast({ title: data.is_new ? '注册成功' : '欢迎回来', icon: 'none' })
      if (data.is_new) wx.reLaunch({ url: '/pages/me/index?welcome=1' })
      else wx.switchTab({ url: '/pages/twin/index' })
    } catch (err) {
      if (this.closed) return
      this.setData({ loading: false })
      wx.showToast({ title: err.message || '登录失败，请重试', icon: 'none' })
    }
  }
})
