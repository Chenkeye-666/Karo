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
    typeLabels: Object.values(types), type: 0, busy: false, error: '', review: null },
  onShow() {
    if (!wx.getStorageSync('token')) return wx.reLaunch({ url: '/pages/login/index' })
    const pending = takeLink()
    if (pending) this.setData({ pending, moving: false })
    this.load()
  },
  async load() {
    const serial = this.serial = (this.serial || 0) + 1
    try {
      const { room, items } = await palace.room()
      if (serial !== this.serial) return
      this.setData({ room, items, cells: grid(room, items), selected: null, moving: false, error: '' })
    } catch (e) { if (serial === this.serial) this.setData({ error: e.message }) }
  },
  choose(e) {
    if (this.data.busy) return
    const cell = this.data.cells[e.currentTarget.dataset.index]
    if (this.data.moving) {
      if (cell.item) return this.setData({ error: '请选择空格' })
      return this.mutate(() => palace.edit(this.data.selected.item.id, { grid_x: cell.x, grid_y: cell.y }))
    }
    this.setData({ selected: cell, name: cell.item ? cell.item.name : '', review: null, error: '' })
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
    if (this.data.name.trim()) this.mutate(() => palace.edit(this.data.selected.item.id, { name: this.data.name.trim() }))
  },
  move() { this.setData({ moving: !this.data.moving, review: null }) },
  bindSource() {
    const link = this.data.pending
    if (!link) return
    this.mutate(async () => {
      await palace.link(this.data.selected.item.id, { link_type: link.type, link_id: link.id })
      this.setData({ pending: null })
    })
  },
  cancelLink() { this.setData({ pending: null }) },
  async review() {
    if (this.data.busy) return
    this.setData({ busy: true, error: '' })
    try {
      const review = await palace.review(this.data.selected.item.id)
      this.setData({ review })
    } catch (e) { this.setData({ error: e.message }) }
    finally { this.setData({ busy: false }) }
  },
  remove() {
    const item = this.data.selected.item
    wx.showModal({ title: '移除这个物品？', content: '绑定的学习资料会保留。', success: r => {
      if (r.confirm) this.mutate(() => palace.remove(item.id))
    } })
  },
  async refreshItems() {
    if (!this.data.room || this.data.busy) return
    this.setData({ busy: true })
    try {
      const { items } = await palace.items()
      this.setData({ items, cells: grid(this.data.room, items), selected: null, moving: false, error: '', review: null })
    } catch (e) { this.setData({ error: e.message }) }
    finally { this.setData({ busy: false }) }
  }
})
