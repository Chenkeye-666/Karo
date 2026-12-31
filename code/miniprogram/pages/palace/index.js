const palace = require('../../services/palace')
const { takeLink } = require('../../utils/link')
const types = { bookshelf: '书架', desk: '书桌', box: '收纳盒', frame: '画框', plant: '绿植', lamp: '台灯' }
const icons = { bookshelf: 'BookOpen', desk: 'LampDesk', box: 'Box', frame: 'Frame', plant: 'Sprout', lamp: 'Lamp' }

function themeState(room, themes) {
  const current = themes.find(theme => theme.id === room.theme)
  return { room, themes, themeName: current ? current.name : '星夜书房' }
}

function grid(room, items) {
  const occupied = new Map(items.map(i => [i.grid_x + ',' + i.grid_y, i]))
  return Array.from({ length: room.grid_w * room.grid_h }, (_, index) => {
    const x = index % room.grid_w, y = Math.floor(index / room.grid_w)
    const item = occupied.get(x + ',' + y)
    return { index, x, y, item: item || null, label: item ? (types[item.item_type] || '物品')[0] : '' }
  })
}

Page({
  data: { panel: '', rewards: [], themes: [], panelError: '', themeName: '', linkLabels: { file: '文件', note: '笔记', wrong: '错题' }, room: null, cells: [], items: [], selected: null, moving: false, pending: null, name: '',
    icons: Object.values(icons), typeLabels: Object.values(types), type: 0, busy: false, error: '', review: null },
  onShow() {
    if (!wx.getStorageSync('token')) return wx.reLaunch({ url: '/pages/login/index' })
    const pending = takeLink()
    if (pending) {
      const { id, type, title } = pending
      this.setData({ pending: { id, type, title }, panel: '', moving: false, review: null })
    }
    if (!this.data.busy) return this.load(null, !pending)
  },
  onUnload() { this.closed = true; this.serial = null },
  retry() { if (!this.data.busy) return this.load(null, true) },
  // 切回页面时同步其他页面删除来源触发的解绑，仅在同一物品仍绑定同一来源时保留复习。
  syncRoom({ room, items, themes = [] }, preferred, preserve) {
    const old = this.data.selected && this.data.selected.item
    const target = preferred || (preserve && old)
    const cells = grid(room, items)
    const selected = target && target.id && cells.find(c => c.item && c.item.id === target.id)
    const item = selected && selected.item
    const same = preserve && old && item && old.id === item.id
    const keepReview = same && old.link_id && old.link_id === item.link_id && old.link_type === item.link_type
    this.setData({ ...themeState(room, themes), items, cells, selected: selected || null,
      name: same && this.data.name !== old.name ? this.data.name : (item && item.name) || '',
      review: keepReview ? this.data.review : null, moving: false, error: '' })
  },
  async load(preferred, preserve = false) {
    const serial = this.serial = (this.serial || 0) + 1
    this.setData({ busy: true })
    try {
      const data = await palace.room()
      if (serial === this.serial) this.syncRoom(data, preferred, preserve)
    } catch (e) { if (serial === this.serial) this.setData({ error: e.message }) }
    finally { if (serial === this.serial) this.setData({ busy: false }) }
  },
  choose(e) {
    if (this.data.busy) return
    const cell = this.data.cells[e.currentTarget.dataset.index]
    if (!cell) return
    if (this.data.moving) {
      if (cell.item) return this.setData({ error: '请选择空格' })
      return this.mutate(() => palace.edit(this.data.selected.item.id, { grid_x: cell.x, grid_y: cell.y }))
    }
    this.focusCell(cell)
  },
  focusCell(cell) {
    this.setData({ selected: cell, name: (cell.item && cell.item.name) || '', review: null, error: '' }, () => {
      if (typeof wx !== 'undefined' && typeof wx.pageScrollTo === 'function') wx.pageScrollTo({ selector: '#editor', duration: 200 })
    })
  },
  pick(e) {
    if (this.data.busy) return
    this.setData({ type: e.currentTarget.dataset.index, moving: false, selected: null, review: null })
  },
  typeChange(e) { this.setData({ type: Number(e.detail.value) }) },
  input(e) { this.setData({ name: e.detail.value }) },
  async mutate(action, removeId) {
    if (this.data.busy) return
    this.setData({ busy: true, error: '', review: null })
    try {
      const item = await action()
      if (this.closed) return
      // 更新成功后即使全量刷新断网，也不让界面继续操作旧绑定或重复摆放。
      if (this.data.room) {
        const items = this.data.items.filter(i => i.id !== (removeId || item.id))
        if (!removeId) items.push(item)
        this.syncRoom({ room: this.data.room, themes: this.data.themes, items }, item)
      }
      await this.load(item)
    }
    catch (e) { if (!this.closed) this.setData({ error: e.message }) }
    finally { if (!this.closed) this.setData({ busy: false }) }
  },
  place() {
    const cell = this.data.selected
    if (!cell || cell.item || this.data.items.length >= 20) return
    return this.mutate(() => palace.place({ item_type: Object.keys(types)[this.data.type], grid_x: cell.x, grid_y: cell.y }))
  },
  rename() {
    if (!this.data.selected || !this.data.selected.item || this.data.busy) return
    const name = this.data.name.trim()
    if (!name) return this.setData({ error: '请先输入物品名称' })
    return this.mutate(() => palace.edit(this.data.selected.item.id, { name }))
  },
  move() {
    if (this.data.busy || !this.data.selected || !this.data.selected.item) return
    this.setData({ moving: !this.data.moving, review: null })
  },
  async bindSource() {
    const { pending: link, selected, busy } = this.data
    if (busy || !link || !selected || !selected.item) return
    const item = selected.item
    if (item.link_id) {
      this.setData({ busy: true })
      const confirmed = await new Promise(resolve => wx.showModal({
        title: '替换已有绑定？', content: '原' + this.data.linkLabels[item.link_type] + '会保留，此物品将改为绑定「' + link.title + '」。',
        confirmText: '替换', success: r => resolve(r.confirm), fail: () => resolve(false)
      }))
      if (this.closed) return
      this.setData({ busy: false })
      if (!confirmed || !this.data.pending || this.data.pending.id !== link.id || this.data.pending.type !== link.type) return
    }
    return this.mutate(async () => {
      const updated = await palace.link(item.id, { link_type: link.type, link_id: link.id })
      if (!this.closed && this.data.pending === link) this.setData({ pending: null })
      return updated
    })
  },
  async unbind() {
    const { busy, selected } = this.data
    if (busy || !selected || !selected.item || !selected.item.link_id) return
    this.setData({ busy: true })
    const yes = await new Promise(resolve => wx.showModal({
      title: '解除绑定？', content: '物品和原学习内容都会保留。', confirmText: '解除',
      success: r => resolve(r.confirm), fail: () => resolve(false)
    }))
    if (this.closed) return
    this.setData({ busy: false })
    if (!yes || selected !== this.data.selected) return
    return this.mutate(async () => {
      try { return await palace.link(selected.item.id, { link_type: 'none', link_id: null }) }
      catch (err) {
        if (err.status === 422) throw Error('当前服务尚不支持解绑，原关联仍保留。')
        throw err
      }
    })
  },
  closePanel() {
    this.setData({ panel: '', panelError: '' })
  },
  openReward(e) {
    if (this.data.busy) return
    const reward = this.data.rewards[e.currentTarget.dataset.index]
    if (!reward || reward.status !== 'granted') return
    const cell = this.data.cells.find(c => c.item && c.item.id === reward.item_id)
    if (!cell) return this.setData({ panelError: '物品暂未同步，请刷新奖励。' })
    this.setData({ panel: '', moving: false })
    this.focusCell(cell)
  },
  async showRewards() {
    if (this.data.busy) return
    this.setData({ busy: true, panel: 'rewards', rewards: [], panelError: '' })
    try {
      const { items } = await palace.rewards()
      if (this.closed) return
      this.setData({ rewards: items.map(item => ({ ...item, icon: icons[item.item_type] || 'Box' })) })
      if (items.some(item => item.status === 'granted')) {
        const data = await palace.room()
        if (!this.closed) this.syncRoom(data, null, true)
      }
    } catch (err) { if (!this.closed) this.setData({ [this.data.panel ? 'panelError' : 'error']: err.message }) }
    finally { if (!this.closed) this.setData({ busy: false }) }
  },
  async showThemes() {
    if (this.data.busy) return
    // 复习次数也会解锁主题，打开面板时重新向服务器确认。
    this.setData({ busy: true, panel: 'themes', panelError: '' })
    try {
      const data = await palace.room()
      if (!this.closed) this.syncRoom(data, null, true)
    } catch (err) { if (!this.closed) this.setData({ [this.data.panel ? 'panelError' : 'error']: err.message }) }
    finally { if (!this.closed) this.setData({ busy: false }) }
  },
  async applyTheme(e) {
    const target = this.data.themes[e.currentTarget.dataset.index]
    if (this.data.busy || !target || !target.unlocked || target.id === this.data.room.theme) return
    this.setData({ busy: true, panel: 'themes', panelError: '' })
    try {
      const { room, themes = this.data.themes } = await palace.theme(target.id)
      if (this.closed) return
      if (!room || room.theme !== target.id) throw Error('主题未确认，请刷新房间。')
      this.setData({ ...themeState(room, themes), panel: '', error: '' })
    } catch (err) {
      if (!this.closed) this.setData({ [this.data.panel ? 'panelError' : 'error']:
        err.code === 'PALACE_THEME_LOCKED' ? '该主题尚未解锁' : err.message })
    } finally { if (!this.closed) this.setData({ busy: false }) }
  },
  cancelLink() { this.setData({ pending: null }) },
  async review() {
    if (this.data.busy || !this.data.selected || !this.data.selected.item) return
    const track = require('../../services/los').tracker()
    const serial = this.serial
    this.setData({ busy: true, error: '' })
    try {
      const review = await palace.review(this.data.selected.item.id)
      track('palace.item_reviewed', review)
      if (this.serial !== serial) return
      const items = this.data.items.map(item => item.id === review.item_id
        ? { ...item, review_count: review.review_count, last_review_at: review.last_review_at } : item)
      const cells = grid(this.data.room, items)
      this.setData({ review, items, cells, selected: cells[this.data.selected.index] })
    } catch (e) {
      if (this.serial !== serial || this.closed) return
      if (e.status === 404 || e.code === 'PALACE_ITEM_UNLINKED') {
        this.setData({ review: null })
        await this.load(null, true)
      }
      if (!this.closed) this.setData({ error: e.message })
    } finally { if (!this.closed) this.setData({ busy: false }) }
  },
  remove() {
    if (this.data.busy || !this.data.selected || !this.data.selected.item || this.data.selected.item.is_reward) return
    this.setData({ busy: true })
    const item = this.data.selected.item
    wx.showModal({ title: '移除这个物品？', content: '绑定的学习资料会保留。', success: r => {
      if (this.closed) return
      this.setData({ busy: false })
      if (r.confirm) this.mutate(() => palace.remove(item.id), item.id)
    }, fail: () => this.setData({ busy: false }) })
  },
  async refreshItems() {
    if (!this.data.room || this.data.busy) return
    const serial = this.serial = (this.serial || 0) + 1
    this.setData({ busy: true })
    try {
      const { items } = await palace.items()
      if (serial !== this.serial) return
      this.setData({ items, cells: grid(this.data.room, items), selected: null, moving: false, error: '', review: null })
    } catch (e) { if (serial === this.serial) this.setData({ error: e.message }) }
    finally { if (serial === this.serial) this.setData({ busy: false }) }
  }
})
