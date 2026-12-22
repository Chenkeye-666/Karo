const { localDate } = require('../../utils/format')
function localTime(value) {
  const date = new Date(value)
  if (!value || !Number.isFinite(date.getTime())) return '时间未知'
  return localDate(value) + ' ' + ('0' + date.getHours()).slice(-2) + ':' + ('0' + date.getMinutes()).slice(-2)
}
const api = require('../../services/api')
const account = require('../../services/account')
const fields = [
  { key: 'nickname', label: '昵称', max: 20 }, { key: 'grade', label: '年级', max: 16 },
  { key: 'major', label: '专业', max: 32 }, { key: 'goal', label: '学习目标', max: 128 },
  { key: 'avatar_url', label: '头像链接', max: 255 }
]
const groups = { personality: '性格', habits: '习惯', aesthetic: '审美', weakness: '想加强的能力', emotion_tendency: '陪伴偏好' }
function labels(profile) { return Object.keys(groups).filter(k => profile[k].length).map(k => ({ name: groups[k], text: profile[k].join(' · ') })) }

Page({
  data: { fields, user: null, profile: null, panel: '', draft: {}, devices: null, busy: false, error: '',
    switches: [{ key: 'show_online', label: '公开在线状态' }, { key: 'personalized_rec', label: '个性化学习建议' }, { key: 'push_enabled', label: '推送通知' }] },
  onLoad(query) { this.welcome = query && query.welcome === '1' },
  companion() { wx.switchTab({ url: '/pages/twin/index' }) },
  onShow() {
    if (!wx.getStorageSync('token')) return wx.reLaunch({ url: '/pages/login/index' })
    this.load()
  },
  async load() {
    try {
      const [user, profile] = await Promise.all([api.getMe(), api.getProfile()])
      this.setData({ user, profile, labels: labels(profile), initial: (user.nickname || 'K').slice(0, 1), error: '' })
      if (this.welcome) {
        this.welcome = false
        this.setData({ panel: 'edit', draft: { ...user }, onboarding: true })
      }
    } catch (err) { this.setData({ error: err.message }) }
  },
  avatarError() { this.setData({ avatarFailed: true }) },
  open(e) {
    const panel = e.currentTarget.dataset.panel
    this.setData({ panel, draft: { ...this.data.user }, error: '' })
    if (panel === 'devices') this.loadDevices()
  },
  async loadDevices() {
    this.setData({ devices: null, error: '' })
    try { this.setData({ devices: (await account.devices()).items.map(item => ({ ...item,
      current: !!item.device_id && item.device_id === wx.getStorageSync('device_id'), activeTime: localTime(item.last_active_at) })) }) }
    catch (e) { this.setData({ error: e.message }) }
  },
  revoke(e) {
    if (!this.data.devices) return
    const device = this.data.devices.find(d => d.id === e.currentTarget.dataset.id)
    if (!device || this.data.busy) return
    const token = wx.getStorageSync('token')
    wx.showModal({
      title: device.current ? '下线当前设备？' : '下线这台设备？',
      content: (device.platform || '未知平台') + ' · ' + device.activeTime + '，下线后需要重新登录。',
      confirmText: '下线',
      success: async result => {
        if (!result.confirm || this.data.busy || token !== wx.getStorageSync('token')) return
        this.setData({ busy: true, error: '' })
        try {
          await account.revoke(device.id)
          if (token !== wx.getStorageSync('token')) return
          if (device.current) this.exitSession()
          else await this.loadDevices()
        } catch (err) { this.setData({ error: err.message }) }
        finally { this.setData({ busy: false }) }
      }
    })
  },
  close() { this.setData({ onboarding: false, panel: '', error: '' }) },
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
    this.setData({ busy: true, error: '' })
    const patch = {}
    fields.forEach(({ key }) => { if (this.data.user[key] !== draft[key]) patch[key] = draft[key] })
    try {
      const user = Object.keys(patch).length ? await api.updateMe(patch) : this.data.user
      this.setData({ user, avatarFailed: false, panel: this.data.onboarding ? 'questionnaire' : '', onboarding: false, initial: (user.nickname || 'K').slice(0, 1) })
    } catch (e) { this.setData({ error: e.message }) }
    finally { this.setData({ busy: false }) }
  },
  questionnaireDone(e) { this.setData({ profile: e.detail, labels: labels(e.detail), panel: '' }) },
  async privacy(e) {
    if (this.data.busy) return
    const key = e.currentTarget.dataset.key
    const old = this.data.profile.privacy[key]
    this.setData({ busy: true, ['profile.privacy.' + key]: e.detail.value, error: '' })
    try { this.setData({ 'profile.privacy': await api.updatePrivacy({ [key]: e.detail.value }) }) }
    catch (err) { this.setData({ ['profile.privacy.' + key]: old, error: err.message }) }
    finally { this.setData({ busy: false }) }
  },
  timer() { wx.switchTab({ url: '/pages/timer/index' }) },
  logout() {
    wx.showModal({ title: '退出登录？', content: '下次使用需要重新登录。', confirmText: '退出', success: r => {
      if (!r.confirm) return
      this.exitSession()
    } })
  },
  exitSession() {
    wx.removeStorageSync('token')
    getApp().globalData.token = ''
    wx.reLaunch({ url: '/pages/login/index' })
  }
})
