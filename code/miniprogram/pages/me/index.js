const { localDate } = require('../../utils/format')
function localTime(value) {
  const date = new Date(value)
  if (!value || !Number.isFinite(date.getTime())) return '时间未知'
  return localDate(value) + ' ' + ('0' + date.getHours()).slice(-2) + ':' + ('0' + date.getMinutes()).slice(-2)
}
const api = require('../../services/api')
const account = require('../../services/account')
const rights = require('./rights')
const fields = [
  { key: 'nickname', label: '昵称', max: 20 }, { key: 'grade', label: '年级', max: 16 },
  { key: 'major', label: '专业', max: 32 }, { key: 'goal', label: '学习目标', max: 128 },
  { key: 'avatar_url', label: '头像链接', max: 255 }
]
const groups = { personality: '性格', habits: '习惯', aesthetic: '审美', weakness: '想加强的能力', emotion_tendency: '陪伴偏好' }
function labels(profile) { return Object.keys(groups).filter(k => profile[k].length).map(k => ({ name: groups[k], text: profile[k].join(' · ') })) }

Page({
  ...rights,
  data: { fields, user: null, profile: null, panel: '', draft: {}, devices: null, busy: false, error: '',
    switches: [{ key: 'show_online', label: '公开在线状态' }, { key: 'personalized_rec', label: '个性化学习建议' }, { key: 'push_enabled', label: '推送通知' }] },
  onLoad(query) { this.welcome = query && query.welcome === '1' },
  companion() { wx.switchTab({ url: '/pages/twin/index' }) },
  onShow() {
    if (!wx.getStorageSync('token')) return wx.reLaunch({ url: '/pages/login/index' })
    if (this.data.panel === 'rights') return this.refreshRights()
    if (this.data.busy) return
    if (this.data.panel === 'devices') return this.loadDevices()
    this.load()
  },
  onUnload() {
    this.closed = true
    this.leaveRights()
    this.loadStamp = this.devicesStamp = null
  },
  async load() {
    if (this.data.busy || this.closed) return
    const stamp = this.loadStamp = {}
    try {
      const [user, profile] = await Promise.all([api.getMe(), api.getProfile()])
      if (this.loadStamp !== stamp) return
      this.setData({ user, profile, labels: labels(profile), initial: (user.nickname || 'K').slice(0, 1), error: '' })
      if (this.welcome) {
        this.welcome = false
        this.setData({ panel: 'edit', draft: { ...user }, onboarding: true })
      }
    } catch (err) { if (this.loadStamp === stamp) this.setData({ error: err.message }) }
  },
  avatarError() { this.setData({ avatarFailed: true }) },
  open(e) {
    const panel = e.currentTarget.dataset.panel
    if (panel === 'rights') {
      if (this.data.busy) return
      this.loadStamp = null
      return this.startRights()
    }
    this.setData({ panel, draft: { ...this.data.user }, error: '' })
    if (panel === 'insights') wx.pageScrollTo({ scrollTop: 0, duration: 0 })
    if (panel === 'devices') this.loadDevices()
  },
  async loadDevices() {
    const stamp = this.devicesStamp = {}
    this.setData({ devices: null, error: '' })
    try {
      const { items } = await account.devices()
      if (this.devicesStamp !== stamp) return
      const current = wx.getStorageSync('device_id')
      this.setData({ devices: items.map(item => ({ ...item,
        current: !!item.device_id && item.device_id === current, activeTime: localTime(item.last_active_at) })) })
    } catch (e) { if (this.devicesStamp === stamp) this.setData({ error: e.message }) }
  },
  revoke(e) {
    if (!this.data.devices) return
    const device = this.data.devices.find(d => d.id === e.currentTarget.dataset.id)
    if (!device || this.data.busy) return
    const token = wx.getStorageSync('token')
    const stamp = this.devicesStamp
    wx.showModal({
      title: device.current ? '下线当前设备？' : '下线这台设备？',
      content: (device.platform || '未知平台') + ' · ' + device.activeTime + '，下线后需要重新登录。',
      confirmText: '下线',
      success: async result => {
        if (!result.confirm || this.closed || this.data.busy || this.devicesStamp !== stamp || token !== wx.getStorageSync('token')) return
        this.setData({ busy: true, error: '' })
        try {
          await account.revoke(device.id)
          if (this.closed || token !== wx.getStorageSync('token')) return
          if (device.current) this.exitSession()
          else if (this.devicesStamp === stamp) await this.loadDevices()
        } catch (err) { if (!this.closed && this.devicesStamp === stamp) this.setData({ error: err.message }) }
        finally { if (!this.closed) this.setData({ busy: false }) }
      }
    })
  },
  close() {
    if (this.data.panel === 'rights') {
      if (this.data.busy) return
      this.leaveRights()
    }
    this.devicesStamp = null
    this.setData({ onboarding: false, panel: '', devices: null, error: '' })
  },
  input(e) { this.setData({ ['draft.' + e.currentTarget.dataset.key]: e.detail.value }) },
  async save() {
    if (this.data.busy) return
    const draft = { ...this.data.draft }
    draft.nickname = (draft.nickname || '').trim()
    if (!draft.nickname) return this.setData({ error: '昵称不能为空' })
    if (draft.avatar_url) {
      draft.avatar_url = draft.avatar_url.trim()
      if (draft.avatar_url && !/^https?:\/\/[^\s/?#]+\S*$/i.test(draft.avatar_url)) {
        return this.setData({ error: '头像链接请填写 http:// 或 https:// 地址' })
      }
    }
    this.loadStamp = null
    this.setData({ busy: true, error: '' })
    const patch = {}
    fields.forEach(({ key }) => { if (this.data.user[key] !== draft[key]) patch[key] = draft[key] })
    try {
      const user = Object.keys(patch).length ? await api.updateMe(patch) : this.data.user
      if (this.closed) return
      this.setData({ user, avatarFailed: false, panel: this.data.onboarding ? 'questionnaire' : '', onboarding: false, initial: (user.nickname || 'K').slice(0, 1) })
    } catch (e) { if (!this.closed) this.setData({ error: e.message }) }
    finally { if (!this.closed) this.setData({ busy: false }) }
  },
  questionnaireDone(e) {
    this.loadStamp = null
    this.setData({ profile: e.detail, labels: labels(e.detail), panel: '' })
  },
  async privacy(e) {
    if (this.data.busy) return
    const key = e.currentTarget.dataset.key
    const old = this.data.profile.privacy[key]
    this.loadStamp = null
    this.setData({ busy: true, ['profile.privacy.' + key]: e.detail.value, error: '' })
    try {
      const privacy = await api.updatePrivacy({ [key]: e.detail.value })
      if (!this.closed) this.setData({ 'profile.privacy': privacy })
    } catch (err) { if (!this.closed) this.setData({ ['profile.privacy.' + key]: old, error: err.message }) }
    finally { if (!this.closed) this.setData({ busy: false }) }
  },
  timer() { wx.switchTab({ url: '/pages/timer/index' }) },
  logout() {
    const token = wx.getStorageSync('token')
    wx.showModal({ title: '退出登录？', content: '下次使用需要重新登录。', confirmText: '退出', success: r => {
      if (!r.confirm || this.closed || wx.getStorageSync('token') !== token) return
      this.exitSession()
    } })
  },
  exitSession() {
    wx.removeStorageSync('token')
    getApp().globalData.token = ''
    wx.reLaunch({ url: '/pages/login/index' })
  }
})
