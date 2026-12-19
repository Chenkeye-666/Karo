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

Page({
  data: { avatars, panel: '', pictures: { a1: '/assets/companion.png', a2: '/assets/mochi.png', a3: '/assets/owl.png' }, presets: ['我卡住了', '帮我规划', '陪我学一会儿'], avatar: '', intimacy: null,
    messages: [], next: null, draft: '', partial: '', sending: false, loading: false, error: '', profileError: '', historyError: '' },
  onLoad() {
    if (!wx.getStorageSync('token')) return wx.reLaunch({ url: '/pages/login/index' })
    this.history()
  },
  onHide() { this.hidden = true },
  onShow() {
    this.hidden = false
    this.scrollLatest()
    const now = new Date()
    this.setData({ date: (now.getMonth() + 1) + ' 月 ' + now.getDate() + ' 日　星期' + '日一二三四五六'[now.getDay()],
      welcome: now.getHours() < 6 ? '夜深了' : now.getHours() < 12 ? '早上好' : now.getHours() < 18 ? '下午好' : '晚上好' })
    if (wx.getStorageSync('token')) this.profile()
  },
  onUnload() { this.closed = true; if (this.task) this.task.abort() },
  async profile() {
    if (this.data.configuring || this.data.sending) return
    const version = this.version = (this.version || 0) + 1
    try {
      const p = await twin.profile()
      if (version === this.version && !this.closed) this.showProfile(p)
    } catch (e) { if (version === this.version && !this.closed) this.setData({ profileError: e.message }) }
  },
  showProfile(p) {
    this.setData({ avatar: p.avatar_id, label: p.avatar_label || '', intimacy: p.intimacy,
      level: p.level_title || '', greeting: (p.catchphrases || [])[0] || '', profileError: '' })
  },
  async choose(e) {
    if (this.data.configuring || this.data.sending) return
    this.version = (this.version || 0) + 1
    const id = e.currentTarget.dataset.id
    this.setData({ configuring: true })
    try { this.showProfile(await twin.configure(id)) }
    catch (e) { this.setData({ profileError: e.message }) }
    finally { this.setData({ configuring: false }) }
  },
  async history(e) {
    if (this.data.loading || this.data.sending) return
    const older = e && e.currentTarget.dataset.older
    const cursor = older ? this.data.next : null
    this.setData({ loading: true, historyError: '' })
    try {
      const page = await twin.history(cursor)
      const list = page.items.slice().reverse().concat(cursor ? this.data.messages : [])
      this.setData({ messages: timeline(list), next: page.next_before_id || null, error: '' }, () => { if (!cursor) this.scrollLatest() })
    } catch (err) { this.setData({ historyError: err.message }) }
    finally { this.setData({ loading: false }) }
  },
  input(e) { this.setData({ draft: e.detail.value }) },
  preset(e) { if (!this.data.sending) this.setData({ draft: e.currentTarget.dataset.text }) },
  me() { wx.navigateTo({ url: '/pages/me/index' }) },
  panel(e) {
    const panel = e.currentTarget.dataset.panel || ''
    this.setData({ panel }, () => this.scrollPanel(panel === 'chat' ? 10000000 : 0))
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
        draft: '', partial: '', outgoing: '', historyError: '' }, scroll)
      try {
        const p = await twin.intimacy('chat')
        if (!this.closed) this.setData({ intimacy: p.intimacy, level: p.level_title || '' })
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
