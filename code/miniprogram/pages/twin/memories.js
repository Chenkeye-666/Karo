const twin = require('../../services/twin')
const { localDate } = require('../../utils/format')
const types = [
  { key: '', label: '全部' }, { key: 'goal', label: '目标' }, { key: 'habit', label: '习惯' },
  { key: 'weakness', label: '薄弱点' }, { key: 'emotion', label: '心情' }
]
function decorate(items) {
  return items.map(item => {
    const type = types.find(t => t.key === item.memory_type)
    return { id: item.id, content: item.content, type: type ? type.label : '记忆',
      date: item.created_at ? localDate(item.created_at) : '' }
  })
}
const initial = { query: '', memories: null, searching: false, memoryError: '', memoryRows: [],
  memoryTotal: null, memoryType: '', memoryBusy: false, removingMemory: null, memoryEnabled: null }

module.exports = {
  data: { ...initial, memoryTypes: types },
  methods: {
    clearMemory() {
      this.memoryStamp = this.libraryStamp = this.removeStamp = null
      this.setData({ ...initial })
    },
    memoryInput(e) {
      this.memoryStamp = null
      this.setData({ query: e.detail.value, memories: null, memoryError: '', searching: false })
      if (this.data.memoryTotal === null && !this.data.memoryBusy) return this.loadMemories()
    },
    resetSearch() {
      if (this.data.removingMemory) return
      this.memoryStamp = null
      this.setData({ query: '', memories: null, searching: false, memoryType: '' })
      return this.loadMemories()
    },
    async searchMemory() {
      const query = this.data.query.trim()
      if (!query || this.data.searching || this.data.removingMemory) return
      const stamp = this.memoryStamp = {}
      this.libraryStamp = null
      this.setData({ searching: true, memories: null, memoryError: '', memoryBusy: false })
      try {
        const data = await twin.memory(query)
        if (stamp !== this.memoryStamp || this.closed) return
        this.setData(data.personalized_enabled ? { memories: decorate(data.items), memoryEnabled: true } :
          { memoryEnabled: false, memoryError: '个性化学习建议已关闭，仍可查看和清理已保存的记忆。' })
      } catch (err) {
        if (stamp === this.memoryStamp && !this.closed) this.setData({ memoryError: err.message })
      } finally {
        if (stamp === this.memoryStamp && !this.closed) this.setData({ searching: false })
      }
    },
    filterMemories(e) {
      const key = e.currentTarget.dataset.key
      if (this.data.removingMemory || key === this.data.memoryType || !types.some(t => t.key === key)) return
      this.setData({ memoryType: key })
      return this.loadMemories()
    },
    moreMemories() { return this.loadMemories(true) },
    async loadMemories(append = false) {
      const { memoryType, memoryRows, memoryTotal } = this.data
      if (append === true && (this.data.memoryBusy || memoryRows.length >= memoryTotal)) return
      const page = append === true ? this.memoryPage + 1 : 1
      const stamp = this.libraryStamp = {}
      this.setData({ memoryBusy: true, memoryError: '', ...(page === 1 ? { memoryRows: [], memoryTotal: null } : {}) })
      try {
        const data = await twin.memories({ page, page_size: 15, ...(memoryType ? { memory_type: memoryType } : {}) })
        if (this.libraryStamp !== stamp || this.closed) return
        const previous = page === 1 ? [] : memoryRows
        const ids = new Set(previous.map(row => row.id))
        const rows = previous.concat(decorate(data.items.filter(row => !ids.has(row.id))))
        this.memoryPage = data.page
        this.setData({ memoryRows: rows, memoryTotal: data.items.length ? data.total : rows.length,
          memoryEnabled: data.personalized_enabled })
      } catch (err) {
        if (stamp === this.libraryStamp && !this.closed) this.setData({ memoryError: err.message })
      } finally {
        if (stamp === this.libraryStamp && !this.closed) this.setData({ memoryBusy: false })
      }
    },
    async forget(e) {
      const id = Number(e.currentTarget.dataset.id)
      const rows = this.data.memories || this.data.memoryRows
      if (this.data.removingMemory || this.data.memoryBusy || this.data.searching || !rows.some(row => row.id === id)) return
      const stamp = this.removeStamp = {}
      const active = () => stamp === this.removeStamp && !this.closed
      this.setData({ removingMemory: id, memoryError: '' })
      try {
        const yes = await new Promise(resolve => wx.showModal({
          title: '删除这条记忆？', content: '学伴将忘记这条记忆，原始对话会保留。删除后无法恢复。',
          confirmColor: '#b03c51', confirmText: '删除', success: r => resolve(r.confirm), fail: () => resolve(false)
        }))
        if (!yes || !active()) return
        try { await twin.removeMemory(id) }
        catch (err) { if (err.status !== 404) throw err }
        if (!active()) return
        // 分页按最新时间排序，删除后重新获取第一页，避免下一页漏掉一条。
        this.setData({ memories: null, query: '', memoryRows: [], memoryTotal: null })
        wx.showToast({ title: '记忆已移除', icon: 'none' })
        await this.loadMemories()
      } catch (err) {
        if (active()) this.setData({ memoryError: err.message })
      } finally {
        if (active()) this.setData({ removingMemory: null })
      }
    }
  }
}
