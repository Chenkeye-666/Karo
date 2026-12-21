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
  onShow() {
    this.hidden = false
    this.schedulePoll()
  },
  onHide() { this.hidden = true; this.stopPoll() },
  onUnload() { this.closed = true; this.serial = (this.serial || 0) + 1; this.stopPoll() },
  stopPoll() {
    clearTimeout(this.pollTimer)
    this.pollVersion = (this.pollVersion || 0) + 1
  },
  schedulePoll(attempt = 0) {
    this.stopPoll()
    if (this.hidden || this.closed || this.data.tab !== 'files' || attempt >= 6) return
    const { file, files } = this.data
    const pending = files.filter(f => f.parse_status === 'parsing')
    if (file ? file.parse_status !== 'parsing' : !pending.length) return
    const version = this.pollVersion
    this.pollTimer = setTimeout(async () => {
      try {
        if (file) {
          const detail = await brain.file(file.id)
          if (version === this.pollVersion) this.showFile(detail)
        } else {
          // 仅刷新仍在解析的分页，保留已加载的其他页、搜索输入和滚动位置。
          const pages = [...new Set(pending.map(f => f.page))]
          for (const page of pages) {
            const { items } = await brain.files({ ...this.fileQuery, page })
            if (version !== this.pollVersion) return
            const updates = new Map(items.map(f => [f.id, f]))
            const patch = {}
            files.forEach((f, i) => {
              const row = updates.get(f.id)
              if (f.parse_status === 'parsing' && row && row.parse_status !== f.parse_status) {
                patch['files[' + i + ']'] = { ...row, page, statusLabel: parseLabels[row.parse_status] }
              }
            })
            if (Object.keys(patch).length) this.setData(patch)
          }
        }
      } catch (err) { /* 弱网时按原退避计划重试，保留手动刷新入口。 */ }
      if (version === this.pollVersion) this.schedulePoll(attempt + 1)
    }, Math.min(attempt + 1, 3) * 2000)
  },
  input(e) { this.setData({ [e.currentTarget.dataset.key]: e.detail.value }) },
  tab(e) {
    if (this.data.busy) return
    this.stopPoll()
    const tab = e.currentTarget.dataset.tab
    this.chunks = []
    this.setData({ tab, file: null, parts: [], error: '' })
    if (tab === 'notes') return this.loadRecent()
    return this.list()
  },
  async initRecent() {
    if (this.noteKey) return
    const me = await getMe()
    const key = 'brain:recent:' + me.id
    const recent = wx.getStorageSync(key)
    this.noteKey = key
    this.setData({ recent: Array.isArray(recent) ? recent : [] })
  },
  async loadRecent() {
    this.setData({ busy: true })
    try { await this.initRecent() }
    catch (e) { this.setData({ error: '未能读取本机笔记索引，可重新进入笔记页。' }) }
    finally { this.setData({ busy: false }) }
  },
  dateFilter(e) {
    if (e.currentTarget.dataset.key) this.input(e)
    else this.setData({ start_date: '', end_date: '' })
    return this.list()
  },
  typeChange(e) { this.setData({ type: Number(e.detail.value) }); this.list() },
  async list(e) {
    this.stopPoll()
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
      if (tab === 'files') this.fileQuery = query
      const rows = tab === 'files' ? data.items.map(x => ({ ...x, page, statusLabel: parseLabels[x.parse_status] })) : data.items
      const items = append ? this.data[tab].concat(rows) : rows
      this.pageNumber = page
      this.setData({ [tab]: items, more: rows.length > 0 && items.length < data.total, loaded: true })
    } catch (err) { if (serial === this.serial && this.data.tab === tab) this.setData({ error: err.message, more: append, loaded: append }) }
    finally { if (serial === this.serial) this.schedulePoll() }
  },
  upload() {
    return this.importFile(async () => {
      const res = await new Promise((resolve, reject) => wx.chooseMessageFile({
        count: 1, type: 'all', success: resolve, fail: reject
      }))
      return res.tempFiles[0]
    })
  },
  uploadImage() {
    return this.importFile(async () => {
      const res = await new Promise((resolve, reject) => wx.chooseMedia({
        count: 1, mediaType: ['image'], sourceType: ['album', 'camera'], success: resolve, fail: reject
      }))
      const { tempFilePath: path, size } = res.tempFiles[0]
      let name = path.split('/').pop()
      if (!name.includes('.') && typeof wx.getImageInfo === 'function') {
        const info = await new Promise((resolve, reject) => wx.getImageInfo({ src: path, success: resolve, fail: reject }))
        name = '照片.' + info.type
      }
      if (!/\.(png|jpe?g)$/i.test(name)) throw new Error('请选择 PNG、JPG 或 JPEG 图片')
      return { path, size, name }
    })
  },
  async importFile(choose) {
    if (this.data.busy) return
    this.setData({ busy: true, error: '' })
    try {
      const selected = await choose()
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
    this.stopPoll()
    const id = e.currentTarget.dataset.id
    this.setData({ busy: true, error: '' })
    try {
      const detail = await brain.file(id)
      if (!this.closed && this.data.tab === 'files') this.showFile(detail)
    } catch (err) { if (!this.closed) this.setData({ error: err.message }) }
    finally {
      if (!this.closed) this.setData({ busy: false })
      this.schedulePoll()
    }
  },
  showFile({ chunks, ...file }) {
    this.chunks = chunks || []
    this.setData({ file: { ...file, statusLabel: parseLabels[file.parse_status] } })
    this.chunkPage()
  },
  chunkPage(e) {
    const offset = e ? this.data.offset + Number(e.currentTarget.dataset.step) : 0
    this.setData({ offset, parts: this.chunks.slice(offset, offset + 10), hasNext: offset + 10 < this.chunks.length })
  },
  closeFile() {
    if (this.data.busy) return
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
      if (!this.noteKey) await this.initRecent()
      const note = await brain.saveNote({ title, content_md, tags })
      // 暂无笔记列表接口。仅在本机按用户保存最近 20 条索引，正文每次从服务端取。
      const recent = [{ id: note.id, title: note.title }, ...this.data.recent].slice(0, 20)
      this.setData({ title: '', markdown: '', tags: '', note, recent })
      try {
        wx.setStorageSync(this.noteKey, recent)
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
