const brain = require('../../services/brain')
const { getMe } = require('../../services/api')
const { localDate } = require('../../utils/format')
const { selectLink } = require('../../utils/link')
const types = ['', 'pdf', 'image', 'word', 'txt']
const sections = [{ key: 'files', label: '资料' }, { key: 'notes', label: '笔记' }, { key: 'diaries', label: '日记' }]
const extensions = ['pdf', 'png', 'jpg', 'jpeg', 'doc', 'docx', 'txt']
const parseLabels = { parsing: '解析中', ok: '已解析', failed: '解析失败' }

Page({
  data: { sections, tab: 'files', typeLabels: ['全部类型','PDF','图片','Word','文本'], type: 0,
    keyword: '', subject: '', files: [], diaries: [], title: '', markdown: '', mood: '', content: '', date: '',
    start_date: '', end_date: '', tags: '', recent: [],
    busy: false, loaded: false, more: false, error: '', file: null, note: null },
  onLoad() {
    if (!wx.getStorageSync('token')) return wx.reLaunch({ url: '/pages/login/index' })
    this.setData({ date: localDate(Date.now()) })
    this.list()
  },
  input(e) { this.setData({ [e.currentTarget.dataset.key]: e.detail.value }) },
  tab(e) {
    if (this.data.busy) return
    const tab = e.currentTarget.dataset.tab
    this.chunks = []
    this.setData({ tab, file: null, parts: [], error: '' })
    if (tab === 'notes') return this.loadRecent()
    return this.list()
  },
  async loadRecent() {
    if (this.noteKey) return
    this.setData({ busy: true })
    try {
      const me = await getMe()
      this.noteKey = 'brain:recent:' + me.id
      const recent = wx.getStorageSync(this.noteKey)
      this.setData({ recent: Array.isArray(recent) ? recent : [] })
    } catch (e) { this.setData({ error: '未能读取本机笔记索引，可重新进入笔记页。' }) }
    finally { this.setData({ busy: false }) }
  },
  dateFilter(e) {
    if (e.currentTarget.dataset.key) this.input(e)
    else this.setData({ start_date: '', end_date: '' })
    return this.list()
  },
  typeChange(e) { this.setData({ type: Number(e.detail.value) }); this.list() },
  async list(e) {
    const tab = this.data.tab
    const append = !!(e && e.currentTarget.dataset.more)
    const page = append ? this.pageNumber + 1 : 1
    const serial = this.serial = (this.serial || 0) + 1
    const { start_date, end_date } = this.data
    if (tab === 'diaries' && start_date && end_date && start_date > end_date) {
      return this.setData({ error: '开始日期不能晚于结束日期', diaries: [], more: false, loaded: false })
    }
    const query = { page }
    if (this.data.keyword.trim()) query.keyword = this.data.keyword.trim()
    if (this.data.type) query.file_type = types[this.data.type]
    if (this.data.subject.trim()) query.subject_tag = this.data.subject.trim()
    this.setData({ error: '', loaded: false, more: false, ...(append ? {} : { [tab]: [] }) })
    try {
      const data = tab === 'files' ? await brain.files(query) : await brain.diaries(page, { start_date, end_date })
      if (serial !== this.serial || this.data.tab !== tab) return
      const rows = tab === 'files' ? data.items.map(x => ({ ...x, statusLabel: parseLabels[x.parse_status] })) : data.items
      const items = append ? this.data[tab].concat(rows) : rows
      this.pageNumber = page
      this.setData({ [tab]: items, more: rows.length > 0 && items.length < data.total, loaded: true })
    } catch (err) { if (serial === this.serial && this.data.tab === tab) this.setData({ error: err.message, more: append, loaded: append }) }
  },
  async upload() {
    if (this.data.busy) return
    this.setData({ busy: true, error: '' })
    try {
      const res = await new Promise((resolve, reject) => wx.chooseMessageFile({
        count: 1, type: 'all', success: resolve, fail: reject
      }))
      const selected = res.tempFiles[0]
      const filename = selected.name || (selected.path || '').split('/').pop()
      const match = /\.([a-z0-9]+)$/i.exec(filename)
      if (Array.from(filename).length > 128) throw new Error('文件名不能超过 128 字，请改名后上传')
      if (!match || !extensions.includes(match[1].toLowerCase())) {
        throw new Error('请选择 PDF、PNG、JPG、JPEG、DOC、DOCX 或 TXT 文件')
      }
      if (selected.size > 20 * 1024 * 1024) throw new Error('文件超过 20 MB')
      const record = await brain.upload(selected.path, this.data.subject.trim(), filename)
      this.setData({ keyword: '', type: 0, file: null })
      await this.list()
      wx.showToast({ title: parseLabels[record.parse_status] || '已上传', icon: 'none' })
    } catch (e) { if (!/cancel/.test(e.errMsg || '')) this.setData({ error: e.message || '选择文件失败' }) }
    finally { this.setData({ busy: false }) }
  },
  async fileDetail(e) {
    if (this.data.busy) return
    const id = e.currentTarget.dataset.id
    this.setData({ busy: true, error: '' })
    try {
      const { chunks, ...file } = await brain.file(id)
      this.chunks = chunks || []
      this.setData({ file: { ...file, statusLabel: parseLabels[file.parse_status] } })
      this.chunkPage()
    } catch (err) { this.setData({ error: err.message }) }
    finally { this.setData({ busy: false }) }
  },
  chunkPage(e) {
    const offset = e ? this.data.offset + Number(e.currentTarget.dataset.step) : 0
    this.setData({ offset, parts: this.chunks.slice(offset, offset + 10), hasNext: offset + 10 < this.chunks.length })
  },
  closeFile() {
    this.chunks = []
    this.setData({ file: null, parts: [] })
    this.list()
  },
  async saveNote() {
    const title = this.data.title.trim(), content_md = this.data.markdown.trim()
    if (this.data.busy || !title || !content_md) return
    const tags = [...new Set(this.data.tags.split(/[,，]/).map(s => s.trim()).filter(Boolean))]
    if (tags.length > 20 || tags.some(tag => tag.length > 32)) {
      return this.setData({ error: '最多填写 20 个标签，每个不超过 32 字' })
    }
    this.setData({ busy: true, error: '' })
    try {
      const note = await brain.saveNote({ title, content_md, tags })
      // 暂无笔记列表接口。仅在本机按用户保存最近 20 条索引，正文每次从服务端取。
      const recent = [{ id: note.id, title: note.title }, ...this.data.recent].slice(0, 20)
      this.setData({ title: '', markdown: '', tags: '', note, recent })
      try {
        if (this.noteKey) wx.setStorageSync(this.noteKey, recent)
        else throw new Error()
      } catch (err) { this.setData({ error: '笔记已保存，但本机未能记录索引' }) }
      wx.showToast({ title: '笔记已保存' })
    } catch (err) { this.setData({ error: err.message }) }
    finally { this.setData({ busy: false }) }
  },
  async readNote(e) {
    if (this.data.busy) return
    this.setData({ busy: true, error: '' })
    try { this.setData({ note: await brain.note(e.currentTarget.dataset.id) }) }
    catch (e) { this.setData({ error: e.message }) }
    finally { this.setData({ busy: false }) }
  },
  async saveDiary() {
    if (this.data.busy || !this.data.content.trim()) return
    this.setData({ busy: true, error: '' })
    try {
      await brain.saveDiary({ entry_date: this.data.date, mood: this.data.mood.trim(), content: this.data.content.trim() })
      this.setData({ content: '', mood: '', start_date: '', end_date: '' })
      wx.showToast({ title: '日记已保存' })
      await this.list()
    } catch (e) { this.setData({ error: e.message }) }
    finally { this.setData({ busy: false }) }
  },
  link(e) {
    const type = e.currentTarget.dataset.type
    const item = this.data[type]
    selectLink(type, item.id, item.title)
  }
})
