const streamText = require('../../utils/streamText')
const api = require('../../services/solve')
const { selectLink } = require('../../utils/link')
const stringList = value => Array.isArray(value) && value.every(s => typeof s === 'string')
const subjects = ['未分类', '数学', '英语', '物理', '化学', '编程', '其他']
const statuses = ['全部状态', '待复习', '已重做', '已掌握']
const codes = ['', 'new', 'reviewed', 'mastered']

Page({
  data: { tab: 'solve', subjects, statuses, subjectIndex: 0, subject: subjects[0], filterSubjects: ['全部科目'].concat(subjects),
    filterSubject: 0, filterStatus: 0, question: '', partial: '', source: 'manual', imageUrl: '', uncertain: [],
    result: null, sessionId: null, wrongs: [], busy: false, saved: false, loaded: false, error: '' },
  onShow() { if (!wx.getStorageSync('token')) wx.reLaunch({ url: '/pages/login/index' }) },
  onUnload() { this.closed = true; if (this.task) this.task.abort() },
  tab(e) {
    if (this.data.busy) return
    const tab = e.currentTarget.dataset.tab
    this.serial = (this.serial || 0) + 1
    this.setData({ tab, error: '' })
    if (tab === 'book') this.list()
  },
  invalidate(patch) { this.setData({ result: null, sessionId: null, saved: false, newReason: '', partial: '', error: '', ...patch }) },
  input(e) {
    const question = e.detail.value
    if (!question.trim()) this.invalidate({ question, source: 'manual', imageUrl: '', uncertain: [] })
    else this.invalidate({ question })
  },
  resetQuestion() {
    if (!this.data.busy) this.invalidate({ question: '', source: 'manual', imageUrl: '', uncertain: [] })
  },
  subjectChange(e) { this.invalidate({ subjectIndex: Number(e.detail.value), subject: subjects[e.detail.value] }) },
  async photo() {
    if (this.data.busy) return
    this.setData({ busy: true, error: '' })
    try {
      const media = await new Promise((resolve, reject) => wx.chooseMedia({ count: 1, mediaType: ['image'], sourceType: ['album','camera'], success: resolve, fail: reject }))
      const file = media.tempFiles[0]
      if (!/\.(png|jpe?g)$/i.test(file.tempFilePath)) throw new Error('请选择 PNG、JPG 或 JPEG 图片')
      if (file.size > 10 * 1024 * 1024) throw new Error('图片超过 10 MB，请重新选择')
      const data = await api.ocr(file.tempFilePath, this.data.subject)
      if (typeof data.question_text !== 'string' || !data.question_text.trim()) throw new Error('没有识别到题干，请重拍或手输')
      if (data.uncertain_segments !== undefined && !stringList(data.uncertain_segments)) {
        throw new Error('识别结果格式异常，请重拍或手输')
      }
      const placeholder = (data.uncertain_segments || []).some(text => text.includes('占位识别'))
      this.invalidate({ question: placeholder ? '' : data.question_text, source: 'photo', imageUrl: data.image_url || '', uncertain: data.uncertain_segments || [] })
    } catch (e) {
      if (!/cancel/.test(e.errMsg || '')) this.setData({ error: e.message || '无法读取图片，请重拍或手输' })
    } finally { this.setData({ busy: false }) }
  },
  stop() {
    if (this.task) this.task.abort()
  },
  async solve() {
    const question = this.data.question.trim()
    if (this.data.busy || !question) return
    if (question.length > 2000) return this.setData({ error: '请将题干缩短到 2000 字以内' })
    this.invalidate({ busy: true, generating: true })
    const payload = { question_text: question, source: this.data.source, subject_tag: this.data.subject }
    if (this.data.imageUrl) payload.image_url = this.data.imageUrl
    const output = streamText(this)
    try {
      this.task = api.solve(payload, output.append)
      const result = await this.task.promise
      this.task = null
      output.finish()
      if (this.closed) return
      if (!Number.isInteger(result.session_id) || result.session_id <= 0) throw new Error('解题结果缺少会话编号')
      this.setData({ sessionId: result.session_id, generating: false })
      await this.readDetail()
    } catch (e) {
      if (this.closed) return
      const stopped = e.code === 'ABORTED'
      this.setData({ error: stopped ? '' : e.message, partial: '' })
      if (stopped) wx.showToast({ title: '已停止生成', icon: 'none' })
    } finally {
      output.cancel()
      this.task = null
      if (!this.closed) this.setData({ busy: false, generating: false })
    }
  },
  async detail() {
    if (this.data.busy || !this.data.sessionId) return
    this.setData({ busy: true })
    try { await this.readDetail() }
    finally { if (!this.closed) this.setData({ busy: false }) }
  },
  async readDetail() {
    const id = this.data.sessionId
    try {
      const result = await api.detail(id)
      if (!stringList(result.solution_steps) || !stringList(result.knowledge_tags) ||
          typeof result.final_answer !== 'string' || typeof result.needs_review !== 'boolean') {
        throw new Error('解题详情不完整，请重新读取')
      }
      if (id === this.data.sessionId && !this.closed) this.setData({ result, partial: '', error: '' })
    } catch (e) { if (!this.closed && id === this.data.sessionId) this.setData({ error: e.message }) }
  },
  newReason(e) { this.setData({ newReason: e.detail.value }) },
  async save() {
    if (this.data.busy || this.data.saved || !this.data.sessionId || !this.data.result) return
    this.setData({ busy: true, error: '' })
    try {
      await api.save(this.data.sessionId, (this.data.newReason || '').trim())
      this.setData({ saved: true })
    }
    catch (e) {
      const duplicate = e.status === 409 && e.code === 'WRONG_DUPLICATE'
      this.setData({ error: duplicate ? '此题已在错题本中' : e.message, saved: duplicate })
    }
    finally { this.setData({ busy: false }) }
  },
  filter(e) { this.setData({ [e.currentTarget.dataset.key]: Number(e.detail.value) }); this.list() },
  async list() {
    const query = {}, serial = (this.serial || 0) + 1
    this.serial = serial
    if (this.data.filterSubject) query.subject_tag = subjects[this.data.filterSubject - 1]
    if (this.data.filterStatus) query.review_status = codes[this.data.filterStatus]
    this.setData({ loaded: false, wrongs: [], error: '' })
    try {
      const { items } = await api.list(query)
      if (serial === this.serial) this.setData({ loaded: true, wrongs: items.map(x => ({ ...x, label: statuses[codes.indexOf(x.review_status)] })) })
    } catch (e) { if (serial === this.serial) this.setData({ error: e.message }) }
  },
  toggleAnswer(e) {
    const { index } = e.currentTarget.dataset
    this.setData({ ['wrongs[' + index + '].expanded']: !this.data.wrongs[index].expanded })
  },
  reason(e) { this.setData({ ['wrongs[' + e.currentTarget.dataset.index + '].wrong_reason']: e.detail.value }) },
  async change(e) {
    if (this.data.busy) return
    const { index, action } = e.currentTarget.dataset
    const item = this.data.wrongs[index]
    this.setData({ busy: true, error: '' })
    try {
      if (action === 'remove') {
        const yes = await new Promise(resolve => wx.showModal({ title: '从错题本移除？', content: item.question_text.slice(0, 80), success: r => resolve(r.confirm), fail: () => resolve(false) }))
        if (!yes) return
        await api.remove(item.id)
      } else {
        const patch = { wrong_reason: item.wrong_reason || '' }
        if (action === 'mastered' || action === 'reviewed') patch.review_status = action
        const { wrong } = await api.update(item.id, patch)
        if (action === 'reason') {
          this.setData({ ['wrongs[' + index + ']']: { ...item, ...wrong } })
          return
        }
      }
      await this.list()
    } catch (e) { this.setData({ error: e.message }) }
    finally { this.setData({ busy: false }) }
  },
  link(e) {
    const item = this.data.wrongs[e.currentTarget.dataset.index]
    selectLink('wrong', item.id, item.question_text)
  },
  redo(e) {
    const item = this.data.wrongs[e.currentTarget.dataset.index]
    this.serial = (this.serial || 0) + 1
    this.invalidate({ tab: 'solve', source: 'manual', question: item.question_text, subjectIndex: Math.max(0, subjects.indexOf(item.subject_tag)), subject: item.subject_tag || subjects[0], uncertain: [], imageUrl: '' })
  }
})
