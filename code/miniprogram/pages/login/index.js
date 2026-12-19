const api = require('../../services/api')

const COUNTDOWN_SEC = 60

function devicePlatform() {
  // 平台仅用于设备展示，读取失败时仍允许登录。
  try {
    const info = typeof wx.getDeviceInfo === 'function' && wx.getDeviceInfo()
    return (info && info.platform) || 'wechat'
  } catch (err) {
    return 'wechat'
  }
}

Page({
  data: {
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
    if (this.timer) clearInterval(this.timer)
  },

  onPhoneInput(e) {
    this.setData({ phone: e.detail.value })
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
        ? '手机号、设备标识用于登录和设备管理。学习资料、问卷、对话及学习记录会传至测试服务器，学伴和解题输入可能交由第三方模型处理。请勿上传敏感或他人的个人信息。可在个人页管理隐私偏好。'
        : '当前版本仅用于团队学习功能测试。请使用有权使用的学习材料，勿上传违法或侵权内容。AI 生成的解释和答案可能有误，请自行核对。测试期间数据可能被重置。',
      showCancel: false, confirmText: '我知道了'
    })
  },

  sendCode() {
    if (!/^1[3-9]\d{9}$/.test(this.data.phone)) {
      return wx.showToast({ title: '请输入正确的手机号', icon: 'none' })
    }
    if (this.data.countdown > 0 || this.data.sending) return
    this.setData({ sending: true })
    api.sendOtp(this.data.phone).then((data) => {
      // dev 环境后端会把验证码一起返回，正式环境走短信
      let release = true
      try { release = wx.getAccountInfoSync().miniProgram.envVersion === 'release' }
      catch (e) { /* 无法确认版本时不展示测试码 */ }
      this.setData({ devCode: release ? '' : data.dev_code || '', countdown: COUNTDOWN_SEC })
      wx.showToast({ title: '验证码已发送', icon: 'none' })
      this.setData({ sending: false })
      clearInterval(this.timer)
      this.timer = setInterval(() => {
        const next = this.data.countdown - 1
        this.setData({ countdown: next })
        if (next <= 0) clearInterval(this.timer)
      }, 1000)
    }).catch((err) => {
      this.setData({ sending: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  },

  login() {
    if (this.data.loading) return
    if (!this.data.agreed) {
      return wx.showToast({ title: '请先勾选用户协议', icon: 'none' })
    }
    if (!/^1[3-9]\d{9}$/.test(this.data.phone) || !/^\d{6}$/.test(this.data.code)) {
      return wx.showToast({ title: '请填写手机号和验证码', icon: 'none' })
    }
    this.setData({ loading: true })
    let device_id = wx.getStorageSync('device_id')
    if (!device_id) {
      device_id = Date.now().toString(36) + '-' + Math.random().toString(36).slice(2)
      wx.setStorageSync('device_id', device_id)
    }
    api.login(this.data.phone, this.data.code, { device_id, platform: devicePlatform() }).then((data) => {
      wx.setStorageSync('token', data.access_token)
      getApp().globalData.token = data.access_token
      wx.showToast({ title: data.is_new ? '注册成功' : '欢迎回来', icon: 'none' })
      if (data.is_new) wx.reLaunch({ url: '/pages/me/index?welcome=1' })
      else wx.switchTab({ url: '/pages/twin/index' })
    }).catch((err) => {
      this.setData({ loading: false })
      wx.showToast({ title: err.message, icon: 'none' })
    })
  }
})
