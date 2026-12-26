const streamText = require('../../utils/streamText')
const twin = require('../../services/twin')
const { localDate } = require('../../utils/format')

function isMessage(m, role) {
  return m && Number.isInteger(m.id) && m.id > 0 && m.role === role &&
    typeof m.content === 'string' && m.content.trim() &&
    /Z$/.test(m.created_at) && Number.isFinite(Date.parse(m.created_at))
}

const avatars = [{ id: 'a1', label: '星空学者' }, { id: 'a2', label: '海边同桌' }, { id: 'a3', label: '森林伙伴' }]
function timeline(items) {
  let previous = ''
  return items.map(m => {
    const date = localDate(m.created_at)
    const label = date !== previous ? date : ''
    previous = date
    return { ...m, dateLabel: label }
  })
}

// 资料、形象和亲密度请求可能乱序返回。计分只增不减，称号跟随对应分值。
function scorePatch(current, result) {
  if (!Number.isFinite(result.intimacy) || result.intimacy < current) return {}
  return { intimacy: result.intimacy, level: result.level_title || '' }
}

Page({
  data: { avatars, mood: null, care: null, query: '', memories: null, searching: false, memoryError: '', panel: '', pictures: { a1: '/assets/companion.png', a2: '/assets/mochi.png', a3: '/assets/owl.png' }, presets: ['我卡住了', '帮我规划', '陪我学一会儿'], avatar: '', intimacy: null,
    messages: [], next: null, draft: '', partial: '', sending: false, loading: false, error: '', profileError: '', historyError: '' },
  onLoad() {
    if (!wx.getStorageSync('token')) return wx.reLaunch({ url: '/pages/login/index' })
    this.history()
  },
  onHide() {
    this.hidden = true
    this.clearMemory()
    this.moodStamp = this.careStamp = null
    this.setData({ care: null, mood: null, topic: '' })
  },
  onShow() {
    this.hidden = false
    this.scrollLatest()
    const now = new Date()
    this.setData({ date: (now.getMonth() + 1) + ' 月 ' + now.getDate() + ' 日　星期' + '日一二三四五六'[now.getDay()],
      welcome: now.getHours() < 6 ? '夜深了' : now.getHours() < 12 ? '早上好' : now.getHours() < 18 ? '下午好' : '晚上好' })
    if (wx.getStorageSync('token')) {
      this.refreshMood()
      this.loadCare()
      this.dailyProfile(localDate(now))
    }
  },
  onUnload() { this.closed = true; if (this.task) this.task.abort() },
  async dailyProfile(day) {
    if (day !== this.loginDay && !this.reporting) {
      this.reporting = true
      try {
        await twin.intimacy('daily_login')
        this.loginDay = day
      } catch (err) { /* 计分失败仍读取资料，次日或下次进入可重试。 */ }
      finally { this.reporting = false }
    }
    if (!this.closed && !this.hidden) await this.profile()
  },
  async refreshMood() {
    const stamp = this.moodStamp = {}
    try {
      const mood = await twin.mood()
      if (!this.closed && !this.hidden && stamp === this.moodStamp) {
        const care = this.data.care
        this.setData({ mood, ...(mood.reduce_push && care && care.scene !== 'care_crushed' ? { care: null } : {}) })
      }
    } catch (err) { /* 附加信息不可用时仍允许聊天。 */ }
  },
  async loadCare() {
    const stamp = this.careStamp = {}
    try {
      const data = await twin.proactive()
      if (this.hidden || this.closed || stamp !== this.careStamp) return
      // 接口也返回历史关怀。最新一条已查看或当前不适合时，不能顺延展示往期内容。
      const latest = data.items[0]
      const allowed = data.push_enabled && !data.suppressed_reason && latest && latest.id !== this.openedCare &&
        (!this.data.mood || !this.data.mood.reduce_push || latest.scene === 'care_crushed')
      this.setData({ care: allowed ? latest : null })
    } catch (err) { /* 回退到学伴问候。 */ }
  },
  async openCare() {
    const care = this.data.care
    if (!care) return
    this.openedCare = care.id
    this.setData({ panel: 'chat', care: null, topic: care.content }, () => this.scrollLatest())
    try {
      const p = await twin.intimacy('proactive_click')
      if (!this.closed) this.setData(scorePatch(this.data.intimacy, p))
    } catch (err) { /* 不重试计分，避免重复累加。 */ }
  },
  clearMemory() {
    this.memoryStamp = null
    this.setData({ query: '', memories: null, searching: false, memoryError: '' })
  },
  memoryInput(e) {
    this.memoryStamp = null
    this.setData({ query: e.detail.value, memories: null, memoryError: '', searching: false })
  },
  async searchMemory() {
    const query = this.data.query.trim()
    if (!query || this.data.searching) return
    const stamp = this.memoryStamp = {}
    this.setData({ searching: true, memories: null, memoryError: '' })
    try {
      const data = await twin.memory(query)
      if (stamp !== this.memoryStamp || this.closed) return
      this.setData(data.personalized_enabled ? { memories: data.items } :
        { memoryError: '个性化学习建议已关闭，可在“我的”隐私设置中开启。' })
    } catch (err) {
      if (stamp === this.memoryStamp && !this.closed) this.setData({ memoryError: err.message })
    } finally {
      if (stamp === this.memoryStamp && !this.closed) this.setData({ searching: false })
    }
  },
  async profile() {
    if (this.data.configuring || this.data.sending) return
    const version = this.version = (this.version || 0) + 1
    try {
      const p = await twin.profile()
      if (version === this.version && !this.closed) this.showProfile(p)
    } catch (e) { if (version === this.version && !this.closed) this.setData({ profileError: e.message }) }
  },
  showProfile(p) {
    this.setData({ avatar: p.avatar_id, label: p.avatar_label || '', ...scorePatch(this.data.intimacy, p),
      greeting: (p.catchphrases || [])[0] || '', profileError: '' })
  },
  async choose(e) {
    if (this.data.configuring || this.data.sending) return
    this.version = (this.version || 0) + 1
    const id = e.currentTarget.dataset.id
    this.setData({ configuring: true })
    try {
      const p = await twin.configure(id)
      if (!this.closed) this.showProfile(p)
    } catch (e) { if (!this.closed) this.setData({ profileError: e.message }) }
    finally { if (!this.closed) this.setData({ configuring: false }) }
  },
  async history(e) {
    if (this.data.loading || this.data.sending) return
    const older = e && e.currentTarget.dataset.older
    const cursor = older ? this.data.next : null
    this.setData({ loading: true, historyError: '' })
    try {
      const page = await twin.history(cursor)
      if (this.closed) return
      const list = page.items.slice().reverse().concat(cursor ? this.data.messages : [])
      this.setData({ messages: timeline(list), next: page.next_before_id || null, error: '' }, () => { if (!cursor) this.scrollLatest() })
    } catch (err) { if (!this.closed) this.setData({ historyError: err.message }) }
    finally { if (!this.closed) this.setData({ loading: false }) }
  },
  input(e) { this.setData({ draft: e.detail.value }) },
  preset(e) { if (!this.data.sending) this.setData({ draft: e.currentTarget.dataset.text }) },
  me() { wx.navigateTo({ url: '/pages/me/index' }) },
  panel(e) {
    const panel = e.currentTarget.dataset.panel || ''
    if (this.data.panel === 'memory') this.clearMemory()
    this.setData({ panel, topic: '' }, () => this.scrollPanel(panel === 'chat' ? 10000000 : 0))
  },
  scrollPanel(scrollTop) {
    if (!this.hidden && !this.closed && typeof wx !== 'undefined' && typeof wx.pageScrollTo === 'function') {
      wx.pageScrollTo({ scrollTop, duration: 0 })
    }
  },
  scrollLatest() {
    if (this.data.panel === 'chat') this.scrollPanel(10000000)
  },
  stop() {
    if (this.task) this.task.abort()
  },
  timer() { wx.switchTab({ url: '/pages/timer/index' }) },
  async send() {
    const content = this.data.draft.trim()
    if (this.data.sending || this.data.loading || this.data.configuring || !content) return
    if (content.length > 500) return this.setData({ error: '请将消息缩短到 500 字以内' })
    const scroll = () => this.scrollLatest()
    this.setData({ sending: true, outgoing: content, partial: '', error: '' }, scroll)
    const output = streamText(this, scroll)
    try {
      this.task = twin.send(content, output.append)
      const data = await this.task.promise
      this.task = null
      output.finish()
      if (this.closed) return
      if (!isMessage(data.user_message, 'user') || !isMessage(data.message, 'assistant') ||
          data.user_message.id === data.message.id) throw new Error('回复数据不完整，请刷新对话')
      this.version = (this.version || 0) + 1
      this.setData({ messages: timeline(this.data.messages.concat([data.user_message, data.message])),
        draft: '', partial: '', outgoing: '', historyError: '', topic: '' }, scroll)
      this.refreshMood()
      try {
        const p = await twin.intimacy('chat')
        if (!this.closed) this.setData(scorePatch(this.data.intimacy, p))
      } catch (err) {
        if (!this.closed) this.setData({ profileError: '对话已保存，亲密度同步未确认' })
      }
    } catch (err) {
      if (this.closed) return
      const stopped = err.code === 'ABORTED'
      this.setData({ error: stopped ? '' : err.message, outgoing: '', partial: '' })
      if (stopped) wx.showToast({ title: '已停止生成', icon: 'none' })
    } finally {
      output.cancel()
      this.task = null
      if (!this.closed) this.setData({ sending: false })
    }
  }
})
