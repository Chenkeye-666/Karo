const brain = require('../../services/brain')
const { selectLink } = require('../../utils/link')
const types = ['', 'pdf', 'image', 'word', 'txt']
const sections = [{ key: 'files', label: '资料' }, { key: 'notes', label: '笔记' }, { key: 'diaries', label: '日记' }]
const parseLabels = { parsing: '解析中', ok: '已解析', failed: '解析失败' }

Page({
  data: { sections, tab: 'files', typeLabels: ['全部类型','PDF','图片','Word','文本'], type: 0,
    keyword: '', subject: '', files: [], diaries: [], title: '', markdown: '', mood: '', content: '', date: '',
    busy: false, loaded: false, more: false, error: '', file: null, note: null },
  onLoad() {
    if (!wx.getStorageSync('token')) return wx.reLaunch({ url: '/pages/login/index' })
    const d = new Date()
    this.setData({ date: [d.getFullYear(), ('0' + (d.getMonth() + 1)).slice(-2), ('0' + d.getDate()).slice(-2)].join('-') })
    this.list()
  },
  input(e) { this.setData({ [e.currentTarget.dataset.key]: e.detail.value }) },
  tab(e) {
    if (this.data.busy) return
    const tab = e.currentTarget.dataset.tab
    this.setData({ tab, file: null, error: '' })
    if (tab !== 'notes') this.list()
  },
  typeChange(e) { this.setData({ type: Number(e.detail.value) }); this.list() },
  async list(e) {
    const tab = this.data.tab
    const append = !!(e && e.currentTarget.dataset.more)
    const page = append ? this.pageNumber + 1 : 1
    const serial = this.serial = (this.serial || 0) + 1
    const query = { page }
    if (this.data.keyword.trim()) query.keyword = this.data.keyword.trim()
    if (this.data.type) query.file_type = types[this.data.type]
    if (this.data.subject.trim()) query.subject_tag = this.data.subject.trim()
    this.setData({ error: '', loaded: false, more: false, ...(append ? {} : { [tab]: [] }) })
    try {
      const data = tab === 'files' ? await brain.files(query) : await brain.diaries(page)
      if (serial !== this.serial || this.data.tab !== tab) return
      const rows = tab === 'files' ? data.items.map(x => ({ ...x, statusLabel: parseLabels[x.parse_status] })) : data.items
      const items = append ? this.data[tab].concat(rows) : rows
      this.pageNumber = page
      this.setData({ [tab]: items, more: rows.length > 0 && items.length < data.total, loaded: true })
    } catch (err) { if (serial === this.serial && this.data.tab === tab) this.setData({ error: err.message }) }
  },
  async upload() {
    if (this.data.busy) return
    this.setData({ busy: true, error: '' })
    try {
      const res = await new Promise((resolve, reject) => wx.chooseMessageFile({ count: 1, type: 'file', extension: ['pdf','png','jpg','jpeg','doc','docx','txt'], success: resolve, fail: reject }))
      if (res.tempFiles[0].size > 20 * 1024 * 1024) throw new Error('文件超过 20 MB')
      await brain.upload(res.tempFiles[0].path, this.data.subject.trim())
      wx.showToast({ title: '已上传' })
      await this.list()
    } catch (e) { if (!/cancel/.test(e.errMsg || '')) this.setData({ error: e.message || '选择文件失败' }) }
    finally { this.setData({ busy: false }) }
  },
  async fileDetail(e) {
    const id = e.currentTarget.dataset.id
    this.setData({ busy: true, error: '' })
    try { this.setData({ file: await brain.file(id) }) }
    catch (err) { this.setData({ error: err.message }) }
    finally { this.setData({ busy: false }) }
  },
  closeFile() { this.setData({ file: null }); this.list() },
  async saveNote() {
    const title = this.data.title.trim(), content_md = this.data.markdown.trim()
    if (this.data.busy || !title || !content_md) return
    this.setData({ busy: true, error: '' })
    try {
      const note = await brain.saveNote({ title, content_md })
      this.setData({ title: '', markdown: '', note: { id: note.id, title, content_md } })
      wx.showToast({ title: '笔记已保存' })
    } catch (err) { this.setData({ error: err.message }) }
    finally { this.setData({ busy: false }) }
  },
  async readNote() {
    try { this.setData({ note: await brain.note(this.data.note.id), error: '' }) }
    catch (e) { this.setData({ error: e.message }) }
  },
  async saveDiary() {
    if (this.data.busy || !this.data.content.trim()) return
    this.setData({ busy: true, error: '' })
    try {
      await brain.saveDiary({ entry_date: this.data.date, mood: this.data.mood.trim(), content: this.data.content.trim() })
      this.setData({ content: '', mood: '' })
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
