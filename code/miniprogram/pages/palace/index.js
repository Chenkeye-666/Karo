const palace = require('../../services/palace')
const { takeLink } = require('../../utils/link')
const types = { bookshelf: '书架', desk: '书桌', box: '收纳盒', frame: '画框', plant: '绿植', lamp: '台灯' }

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
    icons: ['BookOpen', 'LampDesk', 'Box', 'Frame', 'Sprout', 'Lamp'], typeLabels: Object.values(types), type: 0, busy: false, error: '', review: null },
  onShow() {
    if (!wx.getStorageSync('token')) return wx.reLaunch({ url: '/pages/login/index' })
    const pending = takeLink()
    if (pending) this.setData({ pending, panel: '', moving: false, review: null })
    if (this.data.busy || this.data.review) return
    return this.load()
  },
  async load(preferred) {
    const serial = this.serial = (this.serial || 0) + 1
    this.setData({ busy: true })
    try {
      const { room, items, themes = [] } = await palace.room()
      if (serial !== this.serial) return
      const cells = grid(room, items)
      const selected = preferred && preferred.id ? cells.find(c => c.item && c.item.id === preferred.id) : null
      const current = themes.find(theme => theme.id === room.theme)
      this.setData({ room, items, cells, themes, themeName: current ? current.name : room.theme === 'library' ? '星夜书房' : room.theme, selected: selected || null, name: selected ? selected.item.name : '',
        review: null, moving: false, error: '' })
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
    this.setData({ selected: cell, name: cell.item ? cell.item.name : '', review: null, error: '' }, () => wx.pageScrollTo({ selector: '#editor', duration: 200 }))
  },
  pick(e) {
    if (this.data.busy) return
    this.setData({ type: e.currentTarget.dataset.index, moving: false, selected: null, review: null })
  },
  typeChange(e) { this.setData({ type: Number(e.detail.value) }) },
  input(e) { this.setData({ name: e.detail.value }) },
  async mutate(action) {
    if (this.data.busy) return
    this.setData({ busy: true, error: '', review: null })
    try {
      const item = await action()
      await this.load(item)
    }
    catch (e) { this.setData({ error: e.message }) }
    finally { this.setData({ busy: false }) }
  },
  place() {
    const cell = this.data.selected
    if (!cell || cell.item) return
    return this.mutate(() => palace.place({ item_type: Object.keys(types)[this.data.type], grid_x: cell.x, grid_y: cell.y }))
  },
  rename() {
    if (this.data.selected && this.data.selected.item && this.data.name.trim()) return this.mutate(() => palace.edit(this.data.selected.item.id, { name: this.data.name.trim() }))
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
      this.setData({ busy: false })
      if (!confirmed || !this.data.pending || this.data.pending.id !== link.id || this.data.pending.type !== link.type) return
    }
    return this.mutate(async () => {
      const updated = await palace.link(item.id, { link_type: link.type, link_id: link.id })
      this.setData({ pending: null })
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
    if (!this.data.busy) this.setData({ panel: '', panelError: '' })
  },
  async showRewards() {
    if (this.data.busy) return
    this.setData({ busy: true, panel: 'rewards', rewards: [], panelError: '' })
    try {
      const { items } = await palace.rewards()
      this.setData({ rewards: items })
      if (items.some(item => item.status === 'granted')) await this.load()
    } catch (err) { this.setData({ panelError: err.message }) }
    finally { this.setData({ busy: false }) }
  },
  showThemes() {
    if (!this.data.busy) this.setData({ panel: 'themes', panelError: '' })
  },
  async applyTheme(e) {
    const target = this.data.themes[e.currentTarget.dataset.index]
    if (this.data.busy || !target || !target.unlocked || target.id === this.data.room.theme) return
    this.setData({ busy: true, panelError: '' })
    try {
      const { room } = await palace.theme(target.id)
      if (!room || room.theme !== target.id) throw Error('主题未确认，请刷新房间。')
      this.setData({ room, themeName: target.name, panel: '' })
    } catch (err) {
      this.setData({ panelError: err.code === 'PALACE_THEME_LOCKED' ? '该主题尚未解锁' : err.message })
    } finally { this.setData({ busy: false }) }
  },
  cancelLink() { this.setData({ pending: null }) },
  async review() {
    if (this.data.busy || !this.data.selected || !this.data.selected.item) return
    const serial = this.serial
    this.setData({ busy: true, error: '' })
    try {
      const review = await palace.review(this.data.selected.item.id)
      if (this.serial !== serial) return
      const items = this.data.items.map(item => item.id === review.item_id
        ? { ...item, review_count: review.review_count, last_review_at: review.last_review_at } : item)
      const cells = grid(this.data.room, items)
      this.setData({ review, items, cells, selected: cells[this.data.selected.index] })
    } catch (e) { this.setData({ error: e.message }) }
    finally { this.setData({ busy: false }) }
  },
  remove() {
    if (this.data.busy || !this.data.selected || !this.data.selected.item || this.data.selected.item.is_reward) return
    this.setData({ busy: true })
    const item = this.data.selected.item
    wx.showModal({ title: '移除这个物品？', content: '绑定的学习资料会保留。', success: r => {
      this.setData({ busy: false })
      if (r.confirm) this.mutate(() => palace.remove(item.id))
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
