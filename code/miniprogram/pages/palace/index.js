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
  data: { room: null, cells: [], items: [], selected: null, moving: false, pending: null, name: '',
    icons: ['BookOpen', 'LampDesk', 'Box', 'Frame', 'Sprout', 'Lamp'], typeLabels: Object.values(types), type: 0, busy: false, error: '', review: null },
  onShow() {
    if (!wx.getStorageSync('token')) return wx.reLaunch({ url: '/pages/login/index' })
    const pending = takeLink()
    if (pending) this.setData({ pending, moving: false })
    this.load()
  },
  async load() {
    const serial = this.serial = (this.serial || 0) + 1
    this.setData({ busy: true })
    try {
      const { room, items } = await palace.room()
      if (serial !== this.serial) return
      this.setData({ room, items, cells: grid(room, items), selected: null, moving: false, error: '' })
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
    try { await action(); await this.load() }
    catch (e) { this.setData({ error: e.message }) }
    finally { this.setData({ busy: false }) }
  },
  place() {
    const cell = this.data.selected
    if (!cell || cell.item) return
    this.mutate(() => palace.place({ item_type: Object.keys(types)[this.data.type], grid_x: cell.x, grid_y: cell.y }))
  },
  rename() {
    if (this.data.selected && this.data.selected.item && this.data.name.trim()) this.mutate(() => palace.edit(this.data.selected.item.id, { name: this.data.name.trim() }))
  },
  move() {
    if (this.data.busy || !this.data.selected || !this.data.selected.item) return
    this.setData({ moving: !this.data.moving, review: null })
  },
  bindSource() {
    const link = this.data.pending
    if (!link || !this.data.selected || !this.data.selected.item) return
    this.mutate(async () => {
      await palace.link(this.data.selected.item.id, { link_type: link.type, link_id: link.id })
      this.setData({ pending: null })
    })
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
    if (this.data.busy || !this.data.selected || !this.data.selected.item) return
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
