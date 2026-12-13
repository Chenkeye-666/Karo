const api = require('../../services/api')
const { formatDuration, formatClock, localDate } = require('../../utils/format')
const modes = [{ key: 'pomodoro', label: '番茄钟' }, { key: 'countdown', label: '倒计时' }, { key: 'focus', label: '正计时' }]
const subjects = ['未分类', '高数', '英语', '编程', '其他']

function localMonth() {
  const now = new Date()
  return now.getFullYear() + '-' + ('0' + (now.getMonth() + 1)).slice(-2)
}

Page({
  data: { modes, subjects, mode: 'pomodoro', subject: '未分类', minutes: 25, session: null, clock: '25:00',
    month: '', history: [], stats: null, busy: false, ready: false, error: '', monthError: '' },
  onLoad() { this.setData({ month: localMonth() }) },
  onShow() {
    if (!wx.getStorageSync('token')) return wx.reLaunch({ url: '/pages/login/index' })
    if (this.visible) return
    this.visible = true
    return this.resume()
  },
  onHide() {
    if (!this.visible) return
    this.visible = false
    const session = this.data.session
    this.away = session && session.status === 'ongoing' ? { id: session.id, at: Date.now() } : null
    clearInterval(this.ticker)
  },
  onUnload() { this.visible = false; this.closed = true; clearInterval(this.ticker) },
  async resume() {
    if (this.resuming) {
      if (this.away) this.away.back = Date.now()
      return
    }
    this.resuming = true
    // 以实际回到前台的时刻计算，网络延迟不算离开时长。
    const away = this.away
    const interrupted = away && (away.back || Date.now()) - away.at > 30000
    this.away = null
    this.setData({ ready: false })
    try {
      const { session } = await api.getActiveSession()
      if (this.closed) return
      this.adopt(session)
      this.setData({ ready: true, error: '' })
      if (interrupted && session && session.status === 'ongoing' && session.id === away.id) {
        // 每次离开只消费一次，后端直接累加，失败也不能自动重放。
        try {
          const reported = await api.reportInterrupt(session.id)
          if (!this.closed && this.data.session && this.data.session.id === session.id) {
            this.setData({ 'session.interrupt_count': reported.session.interrupt_count })
          }
        } catch (err) {
          if (!this.closed) this.setData({ error: '中断记录未同步，计时继续。' })
        }
      }
    } catch (err) {
      if (!this.closed) this.setData({ error: err.message })
    } finally {
      this.resuming = false
    }
    if (this.visible && this.away) return this.resume()
    if (!this.closed) this.loadStats()
  },
  async loadStats() {
    this.loadMonth()
    try {
      const [stats, history] = await Promise.all([api.getStats('today'), api.listSessions()])
      this.setData({ stats, today: formatDuration(stats.today_duration_sec), week: formatDuration(stats.week_duration_sec),
        history: history.items.map(s => ({ ...s, duration: formatDuration(s.duration_sec), date: localDate(s.start_at) })) })
    } catch (err) { this.setData({ error: err.message }) }
  },
  async loadMonth() {
    const month = this.data.month
    this.setData({ monthly: null, monthError: '' })
    try {
      const monthly = await api.getMonthStats(month)
      if (this.data.month === month) this.setData({ monthly, monthDuration: formatDuration(monthly.month_duration_sec) })
    } catch (err) { if (this.data.month === month) this.setData({ monthError: err.message }) }
  },
  monthChange(e) { this.setData({ month: e.detail.value }); this.loadMonth() },
  adopt(session) {
    clearInterval(this.ticker)
    this.syncedAt = Date.now()
    const values = { session }
    if (session) Object.assign(values, { mode: session.mode, subject: session.subject_tag || '未分类' })
    this.setData(values)
    this.tick()
    if (session && this.visible) this.ticker = setInterval(() => this.tick(), 1000)
  },
  tick() {
    const { session, mode, minutes } = this.data
    const elapsed = session ? session.elapsed_sec + (session.status === 'ongoing' ? Math.floor((Date.now() - this.syncedAt) / 1000) : 0) : 0
    let seconds = elapsed
    if (mode === 'pomodoro') seconds = (session ? session.planned_sec : minutes * 60) - elapsed
    if (mode === 'countdown') seconds = session ? Math.ceil((Date.parse(session.target_end_at) - Date.now()) / 1000) : minutes * 60
    const clock = formatClock(seconds)
    this.setData({ clock: clock.startsWith('00:') ? clock.slice(3) : clock, rest: elapsed >= 7200 })
    if (session && mode === 'countdown' && seconds <= 0 && !this.data.busy && this.visible && Date.now() - (this.lastExpiryCheck || 0) > 5000) {
      this.lastExpiryCheck = Date.now()
      this.refreshActive()
    }
  },
  async refreshActive() {
    const id = this.data.session && this.data.session.id
    try {
      const { session } = await api.getActiveSession()
      if (!this.data.busy && this.data.session && this.data.session.id === id) {
        this.adopt(session)
        if (!session) this.loadStats()
      }
    } catch (err) { this.setData({ error: err.message }) }
  },
  modeTap(e) {
    if (this.data.session || this.data.busy) return
    this.setData({ mode: e.currentTarget.dataset.key }); this.tick()
  },
  minutesChange(e) { this.setData({ minutes: Number(e.detail.value) }); this.tick() },
  subjectChange(e) { this.setData({ subject: subjects[e.detail.value] }) },
  async act(e) {
    if (this.data.busy || !this.data.ready) return
    const action = e.currentTarget.dataset.action
    const { session, mode, subject, minutes } = this.data
    this.setData({ busy: true, error: '' })
    try {
      if (action === 'start' && !session) {
        const payload = { mode, subject_tag: subject }
        if (mode === 'pomodoro') payload.planned_sec = minutes * 60
        if (mode === 'countdown') payload.target_end_at = new Date(Date.now() + minutes * 60000).toISOString()
        this.adopt((await api.startSession(payload)).session)
      } else if (session && action === 'pause') {
        this.adopt((await api.updateSession(session.id, session.status === 'paused' ? 'resume' : 'pause')).session)
      } else if (session && (action === 'complete' || action === 'abort')) {
        const confirm = await new Promise(resolve => wx.showModal({ title: action === 'abort' ? '放弃本次专注？' : '结束本次专注？',
          content: action === 'abort' ? '本次时长不计入签到。' : '将按实际专注时长结算。', success: r => resolve(r.confirm), fail: () => resolve(false) }))
        if (!confirm) return
        const result = action === 'abort' ? await api.abortSession(session.id) : await api.completeSession(session.id)
        this.adopt(null)
        this.loadStats()
        if (action === 'complete') wx.showModal({ title: '专注完成', content: formatDuration(result.session.duration_sec) + (result.checkin ? ' · 连签 ' + result.checkin.streak + ' 天' : ''), showCancel: false })
      }
    } catch (err) {
      this.setData({ error: err.message })
      if (err.status === 409) await this.resume()
    } finally { this.setData({ busy: false }) }
  },
  companion() { wx.switchTab({ url: '/pages/twin/index' }) }
})
