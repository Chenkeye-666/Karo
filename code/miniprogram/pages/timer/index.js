const { serverNow } = require('../../services/request')
const api = require('../../services/api')
const { formatDuration, formatClock, localDate } = require('../../utils/format')
const modes = [{ key: 'pomodoro', label: '番茄钟' }, { key: 'countdown', label: '倒计时' }, { key: 'focus', label: '自由专注' }]
const { subjects, subjectOf } = require('../../utils/subjects')

function localMonth() {
  const now = new Date()
  return now.getFullYear() + '-' + ('0' + (now.getMonth() + 1)).slice(-2)
}

function weekBars(history) {
  const completed = history.filter(s => s.status === 'completed')
    .map(s => ({ date: localDate(s.end_at || s.start_at), seconds: s.duration_sec }))
  const days = Array.from({ length: 7 }, (_, index) => {
    const day = new Date()
    day.setDate(day.getDate() + index - 6)
    const date = localDate(day)
    const seconds = completed.reduce((sum, s) => s.date === date ? sum + s.seconds : sum, 0)
    return { day: (day.getMonth() + 1) + '/' + day.getDate(), minutes: Math.floor(seconds / 60) }
  })
  const max = Math.max(1, ...days.map(d => d.minutes))
  return days.map(d => ({ ...d, height: 5 + Math.round(140 * d.minutes / max) }))
}

const los = require('../../services/los')

Page({
  data: { modes, subjects, filterSubjects: ['全部科目'].concat(subjects), filter: 0, records: false, mode: 'pomodoro', subject: '未分类', subjectIndex: 0, minutes: 25, session: null, clock: '25:00',
    month: '', filtered: [], setting: false, stats: null, busy: false, ready: false, error: '', monthError: '' },
  onLoad() { this.setData({ month: localMonth() }) },
  records(e) {
    this.setData({ records: !!e.currentTarget.dataset.show })
    if (this.data.records) this.loadStats()
    wx.pageScrollTo({ scrollTop: 0, duration: 0 })
  },
  settings() { this.setData({ setting: !this.data.setting }) },
  filterChange(e) {
    const filter = Number(e.detail.value)
    this.setData({ filter, filtered: [] })
    return this.loadHistory()
  },
  retryHistory() { return this.loadHistory() },
  async loadHistory(request) {
    const serial = this.historySerial = (this.historySerial || 0) + 1
    const params = { limit: 50 }
    if (this.data.filter) params.subject_tag = subjects[this.data.filter - 1]
    this.setData({ historyLoading: true, historyError: '' })
    try {
      const { items } = await (request || api.listSessions(params))
      if (this.closed || this.historySerial !== serial) return
      const filtered = items.map(s => ({ ...s, duration: formatDuration(s.duration_sec), date: localDate(s.end_at || s.start_at) }))
      this.setData({ filtered })
    } catch (err) {
      if (!this.closed && this.historySerial === serial) this.setData({ historyError: err.message })
    } finally {
      if (!this.closed && this.historySerial === serial) this.setData({ historyLoading: false })
    }
  },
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
    // 切回时若写操作未结束，等它落定再读，避免旧 active 覆盖刚开始或暂停的会话。
    if (this.data.busy || this.resuming) {
      if (this.away) this.away.back = Date.now()
      this.resumePending = true
      return
    }
    this.resumePending = false
    this.resuming = true
    this.expiryStamp = null
    // 以实际回到前台的时刻计算，网络延迟不算离开时长。
    const away = this.away
    const interrupted = away && (away.back || Date.now()) - away.at > 30000
    this.away = null
    this.setData({ ready: false })
    try {
      const { session } = await api.getActiveSession()
      if (this.closed) return
      const before = this.data.session
      this.adopt(session)
      if (!session && before && before.mode === 'countdown') this.settledId = before.id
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
    if (this.visible && this.resumePending) return this.resume()
    if (!this.closed) this.loadStats()
  },
  finishAction() {
    if (this.closed) return
    this.setData({ busy: false })
    if (this.visible && this.resumePending) return this.resume()
  },
  async loadStats() {
    const track = los.tracker()
    this.loadMonth()
    // 科目筛选仅作用于最近记录，七日图始终统计全部科目。
    const serial = this.statsSerial = (this.statsSerial || 0) + 1
    const all = api.listSessions({ limit: 50 })
    const history = this.loadHistory(this.data.filter ? null : all)
    try {
      const [stats, rows] = await Promise.all([api.getStats('today'), all, history])
      if (this.closed || serial !== this.statsSerial) return
      // 到点结算后 active 只返回空，找到服务器确认完成的同一轮再上报。
      if (this.settledId) {
        const finished = rows.items.find(s => s.id === this.settledId)
        if (finished) {
          track('timer.completed', finished)
          this.settledId = null
        }
      }
      this.setData({ stats, today: formatDuration(stats.today_duration_sec), week: formatDuration(stats.week_duration_sec),
        bars: weekBars(rows.items) })
    } catch (err) { if (!this.closed && serial === this.statsSerial) this.setData({ error: err.message }) }
  },
  async loadMonth() {
    const stamp = this.monthStamp = {}
    const month = this.data.month
    this.setData({ monthly: null, monthError: '' })
    try {
      const monthly = await api.getMonthStats(month)
      if (!this.closed && stamp === this.monthStamp) this.setData({ monthly, monthDuration: formatDuration(monthly.month_duration_sec) })
    } catch (err) { if (!this.closed && stamp === this.monthStamp) this.setData({ monthError: err.message }) }
  },
  monthChange(e) { this.setData({ month: e.detail.value }); this.loadMonth() },
  adopt(session) {
    clearInterval(this.ticker)
    this.ticker = null
    if (session && !['ongoing', 'paused'].includes(session.status)) {
      const completed = session.status === 'completed'
      session = null
      this.loadStats()
      if (completed) wx.showToast({ title: '专注已完成', icon: 'none' })
    }
    this.syncedAt = Date.now()
    const values = { session }
    if (session) Object.assign(values, { mode: session.mode, subjectIndex: subjects.indexOf(subjectOf(session.subject_tag)), subject: subjectOf(session.subject_tag) })
    this.setData(values)
    this.tick()
    if (session && session.status === 'ongoing' && this.visible) this.ticker = setInterval(() => this.tick(), 1000)
  },
  tick() {
    const { session, mode, minutes } = this.data
    const elapsed = session ? session.elapsed_sec + (session.status === 'ongoing' ? Math.floor((Date.now() - this.syncedAt) / 1000) : 0) : 0
    let seconds = elapsed
    if (mode === 'pomodoro') seconds = (session ? session.planned_sec : minutes * 60) - elapsed
    if (mode === 'countdown') seconds = session ? Math.ceil((Date.parse(session.target_end_at) - serverNow()) / 1000) : minutes * 60
    const clock = formatClock(seconds)
    this.setData({ clock: clock.startsWith('00:') ? clock.slice(3) : clock, rest: elapsed >= 7200 })
    if (session && session.status === 'ongoing' && mode === 'pomodoro' && seconds <= 0 &&
        !this.data.busy && this.visible && !this.expiring && this.notified !== session.id) {
      this.notified = session.id
      this.finishPomodoro(session.id)
    }
    if (!this.checking && session && session.status === 'ongoing' && mode === 'countdown' && seconds <= 0 && !this.data.busy && this.visible && Date.now() - (this.lastExpiryCheck || 0) > 5000) {
      this.lastExpiryCheck = Date.now()
      this.refreshActive()
    }
  },
  async finishPomodoro(id) {
    this.expiring = true
    this.setData({ busy: true })
    try {
      const track = los.tracker()
      const result = await api.completeSession(id)
      track('timer.completed', result && result.session)
      if (this.closed || !this.data.session || this.data.session.id !== id) return
      this.adopt(null)
      this.loadStats()
      wx.showModal({ title: '本轮专注完成', content: '放松眼睛，休息 5 分钟吧。', showCancel: false })
    } catch (err) {
      if (!this.closed) this.setData({ error: '自动结算未确认，请刷新或手动完成' })
    } finally {
      this.expiring = false
      await this.finishAction()
    }
  },
  async refreshActive() {
    if (this.checking) return
    const stamp = this.expiryStamp = {}
    this.checking = true
    const id = this.data.session && this.data.session.id
    try {
      const { session } = await api.getActiveSession()
      if (stamp === this.expiryStamp && !this.closed && this.visible && !this.data.busy && this.data.session && this.data.session.id === id) {
        this.adopt(session)
        if (!session) {
          this.settledId = id
          this.loadStats()
          wx.showToast({ title: '倒计时已完成', icon: 'none' })
        }
      }
    } catch (err) { if (!this.closed && stamp === this.expiryStamp) this.setData({ error: err.message }) }
    finally { this.checking = false }
  },
  modeTap(e) {
    if (this.data.session || this.data.busy) return
    const mode = e.currentTarget.dataset.key
    this.setData({ mode, setting: mode !== 'focus' && this.data.setting, minutes: mode === 'pomodoro' ? Math.min(this.data.minutes, 120) : this.data.minutes })
    this.tick()
  },
  minutesChange(e) { this.setData({ minutes: Number(e.detail.value) }); this.tick() },
  subjectChange(e) { this.setData({ subjectIndex: Number(e.detail.value), subject: subjects[e.detail.value] }) },
  async act(e) {
    if (this.data.busy || !this.data.ready) return
    this.expiryStamp = null
    const action = e.currentTarget.dataset.action
    const { session, mode, subject, minutes } = this.data
    this.setData({ busy: true, error: '' })
    try {
      if (action === 'start' && !session) {
        const payload = { mode, subject_tag: subject }
        if (mode === 'pomodoro') payload.planned_sec = minutes * 60
        if (mode === 'countdown') payload.target_end_at = new Date(serverNow() + minutes * 60000 - (minutes === 720 ? 10000 : 0)).toISOString()
        const result = await api.startSession(payload)
        if (!this.closed) this.adopt(result.session)
      } else if (session && action === 'pause') {
        const track = los.tracker()
        const result = await api.updateSession(session.id, session.status === 'paused' ? 'resume' : 'pause')
        if (result.session && result.session.status === 'completed') track('timer.completed', result.session)
        if (!this.closed) this.adopt(result.session)
      } else if (session && (action === 'complete' || action === 'abort')) {
        const confirm = await new Promise(resolve => wx.showModal({ title: action === 'abort' ? '放弃本次专注？' : '结束本次专注？',
          content: action === 'abort' ? '本次时长不计入签到。' : '将按实际专注时长结算。', success: r => resolve(r.confirm), fail: () => resolve(false) }))
        if (!confirm || this.closed) return
        const track = los.tracker()
        const result = action === 'abort' ? await api.abortSession(session.id) : await api.completeSession(session.id)
        if (action === 'complete') track('timer.completed', result.session)
        if (this.closed) return
        this.adopt(null)
        this.loadStats()
        if (action === 'complete') wx.showModal({ title: '专注完成', content: formatDuration(result.session.duration_sec) + (result.checkin ? ' · 连签 ' + result.checkin.streak + ' 天' : ''), showCancel: false })
      }
    } catch (err) {
      if (this.closed) return
      this.setData({ error: err.message })
      if (err.status === 409) this.resumePending = true
    } finally { await this.finishAction() }
  },
  companion() { wx.switchTab({ url: '/pages/twin/index' }) }
})
