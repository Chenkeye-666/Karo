const brain = require('../../services/brain')
const flashcards = require('./flashcards')
const { subjects, subjectOf } = require('../../utils/subjects')
const streamText = require('../../utils/streamText')
const scopes = ['all', 'file', 'note']
const { localDate } = require('../../utils/format')
const { selectLink } = require('../../utils/link')
const types = ['', 'pdf', 'image', 'word', 'txt']
const sections = [{ key: 'files', label: '资料' }, { key: 'notes', label: '笔记' }, { key: 'diaries', label: '日记' },
  { key: 'chat', label: '问答' }, { key: 'flashcards', label: '闪卡' }]
const extensions = ['pdf', 'png', 'jpg', 'jpeg', 'doc', 'docx', 'txt']
const parseLabels = { parsing: '解析中', ok: '已解析', failed: '解析失败' }
const chunkSize = 10

Page({
  ...flashcards.methods,
  data: { ...flashcards.data, sections, tab: 'files', typeLabels: ['全部类型','PDF','图片','Word','文本'], type: 0,
    keyword: '', subject: '', files: [], diaries: [], title: '', markdown: '', mood: '', content: '', date: '',
    start_date: '', end_date: '', tags: '', notes: [], noteKeyword: '', tag: '', editing: null, conflict: false,
    subjectLabels: ['全部科目'].concat(subjects), subjectIndex: 0,
    scopeLabels: ['全部资料和笔记', '仅资料', '仅笔记'], scopeIndex: 0, question: '', partial: '',
    answer: '', citations: [], asking: false, fromChat: false,
    busy: false, listing: false, loaded: false, more: false, error: '', file: null, note: null },
  onLoad() {
    if (!wx.getStorageSync('token')) return wx.reLaunch({ url: '/pages/login/index' })
    this.setData({ date: localDate(Date.now()) })
    this.list()
  },
  onShow() {
    const refresh = this.hidden && this.data.tab === 'flashcards' && !this.data.cardEditor
    this.hidden = false
    if (refresh) return this.resumeCards()
    this.schedulePoll()
  },
  onHide() { this.hidden = true; this.stopPoll(); this.stopChat() },
  onUnload() { this.closed = true; this.stopChat(); this.serial = (this.serial || 0) + 1; this.stopPoll() },
  stopPoll() {
    clearTimeout(this.pollTimer)
    this.pollVersion = (this.pollVersion || 0) + 1
  },
  schedulePoll(attempt = 0) {
    this.stopPoll()
    if (this.hidden || this.closed || this.data.cardEditor || this.data.tab !== 'files' || attempt >= 6) return
    const { file, files } = this.data
    const pending = files.filter(f => f.parse_status === 'parsing')
    if (file ? file.parse_status !== 'parsing' : !pending.length) return
    const version = this.pollVersion
    this.pollTimer = setTimeout(async () => {
      try {
        if (file) {
          const detail = await brain.file(file.id)
          if (version === this.pollVersion && detail.parse_status !== file.parse_status) this.showFile(detail)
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
    if (this.data.busy || this.data.cardEditor) return
    const tab = e.currentTarget.dataset.tab
    if (tab === this.data.tab && this.data.asking) return
    this.stopPoll()
    this.chunks = []
    this.stopChat()
    this.serial = (this.serial || 0) + 1
    this.setData({ tab, file: null, note: null, fromChat: false, parts: [], listing: false, error: '',
      activeCard: null, cardNotice: '' })
    if (tab !== 'chat' && !(tab === 'notes' && this.data.editing)) return this.list()
  },
  subjectChange(e) {
    const index = Number(e.detail.value)
    this.setData({ subjectIndex: index, subject: subjects[index - 1] || '' })
    return this.list()
  },
  dateFilter(e) {
    if (e.currentTarget.dataset.key) this.input(e)
    else this.setData({ start_date: '', end_date: '' })
    return this.list()
  },
  typeChange(e) { this.setData({ type: Number(e.detail.value) }); this.list() },
  async list(e) {
    const tab = this.data.tab
    if (tab === 'flashcards') return this.loadCards()
    const append = !!(e && e.currentTarget.dataset.more)
    if (this.closed || tab === 'chat' || (e && this.data.busy) || (append && (!this.data.more || this.data.listing))) return
    this.stopPoll()
    const page = append ? this.pageNumber + 1 : 1
    const serial = this.serial = (this.serial || 0) + 1
    const { start_date, end_date } = this.data
    if (tab === 'diaries' && start_date && end_date && start_date > end_date) {
      return this.setData({ error: '开始日期不能晚于结束日期', diaries: [], more: false, loaded: false, listing: false })
    }
    const query = append ? { ...this.lastQuery, page } : { page }
    if (!append && tab === 'files') {
      if (this.data.keyword.trim()) query.keyword = this.data.keyword.trim()
      if (this.data.type) query.file_type = types[this.data.type]
      if (this.data.subject) query.subject_tag = this.data.subject
    } else if (!append && tab === 'notes') {
      if (this.data.noteKeyword.trim()) query.keyword = this.data.noteKeyword.trim()
      if (this.data.tag.trim()) query.tag = this.data.tag.trim()
      query.page_size = 20
    }
    this.setData({ error: '', listing: true, loaded: false, more: false, ...(append ? {} : { [tab]: [] }) })
    try {
      const data = tab === 'files' ? await brain.files(query) :
        tab === 'notes' ? await brain.notes(query) : await brain.diaries(page, { start_date, end_date })
      if (serial !== this.serial || this.data.tab !== tab) return
      this.lastQuery = query
      if (tab === 'files') this.fileQuery = query
      const rows = tab === 'files' ? data.items.map(x => ({ ...x, page, statusLabel: parseLabels[x.parse_status] })) : data.items
      // 翻页只传新增行，避免长日记累积超过单次 setData 限制。跨设备新增或置顶的笔记可能重复出现在下一页。
      const patch = {}
      const previous = append ? this.data[tab] : []
      const seen = new Set(previous.map(item => item.id))
      let count = previous.length
      for (const row of rows) {
        if (seen.has(row.id)) continue
        seen.add(row.id)
        patch[tab + '[' + count++ + ']'] = row
      }
      this.pageNumber = page
      this.setData({ ...patch, more: !!rows.length && count < data.total, loaded: true, listing: false })
    } catch (err) { if (serial === this.serial && this.data.tab === tab) this.setData({ error: err.message, more: append, loaded: append, listing: false }) }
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
      if (this.closed) return
      const filename = selected.name || (selected.path || '').split('/').pop()
      const match = /\.([a-z0-9]+)$/i.exec(filename)
      if (Array.from(filename).length > 128) throw new Error('文件名不能超过 128 字，请改名后上传')
      if (!match || !extensions.includes(match[1].toLowerCase())) {
        throw new Error('请选择 PDF、PNG、JPG、JPEG、DOC、DOCX 或 TXT 文件')
      }
      if (selected.size > 20 * 1024 * 1024) throw new Error('文件超过 20 MB')
      const record = await brain.upload(selected.path, subjectOf(this.data.subject), filename)
      if (this.closed) return
      this.setData({ keyword: '', type: 0, file: null })
      await this.list()
      if (!this.closed && !this.hidden) wx.showToast({ title: parseLabels[record.parse_status] || '已上传', icon: 'none' })
    } catch (e) { if (!this.closed && !/cancel/.test(e.errMsg || '')) this.setData({ error: e.message || '选择文件失败' }) }
    finally { if (!this.closed) this.setData({ busy: false }) }
  },
  async fileDetail(e) {
    if (this.data.busy || this.data.listing) return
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
  scrollTo(selector) {
    if (!this.hidden && !this.closed && typeof wx !== 'undefined' && typeof wx.pageScrollTo === 'function') {
      wx.pageScrollTo({ selector, duration: 150 })
    }
  },
  showFile({ chunks, ...file }) {
    this.chunks = chunks || []
    this.setData({ file: { ...file, statusLabel: parseLabels[file.parse_status] } })
    this.chunkPage()
  },
  chunkPage(e) {
    const index = this.data.fromChat && !e ? this.chunks.findIndex(c => c.seq === this.data.citedSeq) : -1
    const offset = e ? this.data.offset + Number(e.currentTarget.dataset.step) * chunkSize :
      Math.floor(Math.max(0, index) / chunkSize) * chunkSize
    if (offset < 0 || (offset && offset >= this.chunks.length)) return
    const selector = index >= 0 ? '#chunk-' + this.data.citedSeq : '#file-title'
    this.setData({ offset, parts: this.chunks.slice(offset, offset + chunkSize), hasNext: offset + chunkSize < this.chunks.length },
      () => this.scrollTo(selector))
  },
  closeFile() {
    if (this.data.busy) return
    this.stopPoll()
    this.chunks = []
    if (this.data.fromChat) {
      return this.setData({ file: null, parts: [], fromChat: false, tab: 'chat', error: '' }, () => this.scrollTo('#sources'))
    }
    this.setData({ file: null, parts: [] })
    this.list()
  },
  async confirm(title, content, confirmText) {
    return new Promise(resolve => wx.showModal({ title, content, confirmText,
      success: r => resolve(r.confirm), fail: () => resolve(false) }))
  },
  async editNote() {
    const note = this.data.note
    if (this.data.busy || !note) return
    if ((this.data.title || this.data.markdown || this.data.tags) &&
      !await this.confirm('替换当前草稿？', '尚未保存的内容将丢失。', '替换')) return
    if (this.closed || this.data.note !== note) return
    this.setData({ editing: { id: note.id, version: note.version }, note: null, conflict: false,
      title: note.title, tags: note.tags.join('，'), markdown: note.content_md, error: '' })
  },
  async cancelEdit() {
    if (this.data.busy || !await this.confirm('放弃修改？', '当前草稿将被清空。', '放弃') || this.closed) return
    this.setData({ editing: null, conflict: false, title: '', markdown: '', tags: '', error: '' })
    await this.list()
  },
  closeNote() {
    if (this.data.busy) return
    this.setData({ note: null, error: '' })
    if (this.data.fromChat) this.setData({ tab: 'chat', fromChat: false }, () => this.scrollTo('#sources'))
    else return this.list()
  },
  async saveNote(e) {
    const title = this.data.title.trim(), content_md = this.data.markdown.trim()
    if (this.data.busy) return
    if (!title || !content_md) return this.setData({ error: '请填写笔记标题和正文' })
    const tags = [...new Set(this.data.tags.split(/[,，]/).map(s => s.trim()).filter(Boolean))]
    if (tags.length > 20 || tags.some(tag => Array.from(tag).length > 32)) {
      return this.setData({ error: '最多填写 20 个标签，每个不超过 32 字' })
    }
    this.setData({ busy: true, error: '' })
    try {
      const editing = this.data.editing
      const copy = this.data.conflict && e && e.currentTarget.dataset.copy
      if (editing && !copy && (!Number.isInteger(editing.version) || editing.version < 1)) throw Error('缺少笔记版本，请重新读取')
      const payload = { title, content_md, tags }
      const note = editing && !copy ? await brain.updateNote(editing.id, { ...payload, version: editing.version }) :
        await brain.saveNote(payload)
      this.serial = (this.serial || 0) + 1
      if (this.closed) return
      this.setData({ title: '', markdown: '', tags: '', editing: null, note, conflict: false, listing: false,
        noteKeyword: '', tag: '', fromChat: false, citations: [], answer: '' })
      wx.showToast({ title: '笔记已保存' })
    } catch (err) {
      if (this.closed) return
      if (this.data.editing && (err.code === 'NOTE_VERSION_CONFLICT' || err.status === 404)) {
        this.setData({ conflict: true, error: err.status === 404 ? '原笔记已删除或无法访问，草稿可另存为新笔记。' :
          '其他设备已更新这篇笔记。草稿仍在，可另存一份，或放弃修改后重新打开。' })
      } else this.setData({ error: err.message })
    } finally { if (!this.closed) this.setData({ busy: false }) }
  },
  async readNote(e) {
    if (this.data.busy || this.data.listing) return
    this.setData({ busy: true, error: '' })
    try {
      const note = await brain.note(e.currentTarget.dataset.id)
      if (!this.closed) this.setData({ note }, () => this.scrollTo('#note-title'))
    } catch (e) { if (!this.closed) this.setData({ error: e.message }) }
    finally { if (!this.closed) this.setData({ busy: false }) }
  },
  async removeResource() {
    if (this.data.busy) return
    const file = this.data.file, item = file || this.data.note
    if (!item) return
    this.setData({ busy: true, error: '' })
    this.stopPoll()
    try {
      if (!await this.confirm(file ? '删除资料？' : '删除笔记？',
        '删除《' + item.title + '》后无法恢复，关联的宫殿物品将无法再打开这份内容。', '删除') || this.closed) return
      if (file) await brain.removeFile(item.id)
      else await brain.removeNote(item.id)
      if (this.closed) return
      this.chunks = []
      this.setData({ file: null, note: null, parts: [], fromChat: false, answer: '', citations: [] })
      wx.showToast({ title: '已删除' })
      await this.list()
    } catch (err) { if (!this.closed) this.setData({ error: err.message }) }
    finally {
      if (!this.closed) this.setData({ busy: false })
      this.schedulePoll()
    }
  },
  stopChat() {
    if (!this.task) return
    this.output.cancel()
    this.output = null
    this.task.abort()
    this.task = null
    if (!this.closed) this.setData({ asking: false, partial: '' })
  },
  async ask() {
    const question = this.data.question.trim()
    if (this.data.asking || this.data.busy) return
    if (!question) return this.setData({ error: '请输入想查询的问题' })
    const scope = scopes[this.data.scopeIndex]
    this.setData({ asking: true, asked: question, error: '', partial: '', answer: '', citations: [] })
    const output = this.output = streamText(this)
    try {
      const task = this.task = brain.chat({ question, scope }, output.append)
      const result = await task.promise
      if (this.task !== task || this.closed) return
      output.finish()
      if (!result || typeof result.answer !== 'string' || !result.answer.trim() || !Array.isArray(result.citations)) {
        throw new Error('问答结果不完整，请重试')
      }
      this.setData({ answer: result.answer, citations: result.citations })
    } catch (err) {
      if (this.output === output && !this.closed && err.code !== 'ABORTED') this.setData({ error: err.message })
    } finally {
      output.cancel()
      if (this.output === output && !this.closed) {
        this.task = null
        this.setData({ asking: false, partial: '' })
      }
    }
  },
  async citation(e) {
    if (this.data.busy || this.data.asking) return
    const source = this.data.citations[e.currentTarget.dataset.index]
    if (!source || !['note', 'file'].includes(source.source_type)) return
    this.setData({ busy: true, error: '' })
    try {
      if (source.source_type === 'note') {
        const note = await brain.note(source.source_id)
        if (!this.closed) this.setData({ note, tab: 'notes', fromChat: true }, () => this.scrollTo('#note-title'))
      } else {
        const detail = await brain.file(source.source_id)
        if (this.closed) return
        this.setData({ tab: 'files', fromChat: true, citedSeq: source.seq })
        this.showFile(detail)
      }
    } catch (err) { if (!this.closed) this.setData({ error: err.status === 404 ? '引用来源已删除或不可访问' : err.message }) }
    finally { if (!this.closed) this.setData({ busy: false }) }
  },
  async saveDiary() {
    if (this.data.busy) return
    if (!this.data.content.trim()) return this.setData({ error: '请填写日记正文' })
    this.setData({ busy: true, error: '' })
    try {
      await brain.saveDiary({ entry_date: this.data.date, mood: this.data.mood.trim(), content: this.data.content.trim() })
      if (this.closed) return
      this.setData({ content: '', mood: '', start_date: '', end_date: '' })
      wx.showToast({ title: '日记已保存' })
      await this.list()
    } catch (e) { if (!this.closed) this.setData({ error: e.message }) }
    finally { if (!this.closed) this.setData({ busy: false }) }
  },
  link(e) {
    const type = e.currentTarget.dataset.type
    const item = this.data[type]
    selectLink(type, item.id, item.title)
  }
})
