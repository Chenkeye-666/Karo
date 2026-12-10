const twin = require('../../services/twin')
const avatars = [{ id: 'a1', label: '星空学者' }, { id: 'a2', label: '海边同桌' }, { id: 'a3', label: '森林伙伴' }]
function timeline(items) {
  let previous = ''
  return items.map(m => {
    const date = (m.created_at || '').slice(0, 10)
    const label = date !== previous ? date : ''
    previous = date
    return { ...m, dateLabel: label }
  })
}

Page({
  data: { avatars, presets: ['我卡住了', '帮我规划', '陪我学一会儿'], avatar: '', intimacy: null,
    messages: [], next: null, draft: '', partial: '', sending: false, loading: false, error: '', profileError: '', historyError: '' },
  onLoad() {
    if (!wx.getStorageSync('token')) return wx.reLaunch({ url: '/pages/login/index' })
    this.profile()
    this.history()
  },
  onUnload() { this.closed = true; if (this.task) this.task.abort() },
  async profile() {
    try { const p = await twin.profile(); this.setData({ avatar: p.avatar_id, intimacy: p.intimacy, profileError: '' }) }
    catch (e) { this.setData({ profileError: e.message }) }
  },
  async choose(e) {
    if (this.data.configuring) return
    const id = e.currentTarget.dataset.id
    this.setData({ configuring: true })
    try { await twin.configure(id); this.setData({ avatar: id, profileError: '' }); await this.profile() }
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
      this.setData({ messages: timeline(list), next: page.next_before_id || null })
    } catch (err) { this.setData({ historyError: err.message }) }
    finally { this.setData({ loading: false }) }
  },
  input(e) { this.setData({ draft: e.detail.value }) },
  preset(e) { this.setData({ draft: e.currentTarget.dataset.text }) },
  timer() { wx.navigateTo({ url: '/pages/timer/index' }) },
  async send() {
    const content = this.data.draft.trim()
    if (this.data.sending || this.data.loading || !content) return
    this.setData({ sending: true, outgoing: content, partial: '', error: '' })
    this.task = twin.send(content, delta => {
      if (!this.closed) this.setData({ partial: this.data.partial + delta })
    })
    try {
      const data = await this.task.promise
      if (this.closed) return
      this.setData({ messages: timeline(this.data.messages.concat([data.user_message, data.message])),
        draft: '', partial: '', outgoing: '', historyError: '' })
      try {
        const p = await twin.intimacy('chat')
        this.setData({ intimacy: p.intimacy })
      } catch (err) { this.setData({ profileError: err.message }) }
    } catch (err) {
      if (!this.closed) this.setData({ error: err.message, outgoing: '', partial: '' })
    } finally {
      this.task = null
      if (!this.closed) this.setData({ sending: false })
    }
  }
})
