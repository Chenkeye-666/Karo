const streamText = require('../../utils/streamText')
const api = require('../../services/solve')
const { selectLink } = require('../../utils/link')
const stringList = value => Array.isArray(value) && value.every(s => typeof s === 'string')
const { subjects, subjectOf } = require('../../utils/subjects')
const statuses = ['全部状态', '待复习', '已重做', '已掌握']
const codes = ['', 'new', 'reviewed', 'mastered']

// 片段来自 OCR，按字面量定位，避免把 LaTeX 解释为正则表达式。
function proofread(text, segments) {
  const marked = new Uint8Array(text.length)
  for (const part of new Set(segments)) {
    if (!part.trim()) continue
    for (let i = text.indexOf(part); i >= 0; i = text.indexOf(part, i + 1)) marked.fill(1, i, i + part.length)
  }
  const parts = []
  for (let i = 0, j; i < text.length; i = j) {
    j = i + 1
    while (j < text.length && marked[j] === marked[i]) j++
    parts.push({ text: text.slice(i, j), uncertain: !!marked[i] })
  }
  return parts
}

Page({
  data: { tab: 'solve', proof: [], hints: [], hintTitles: ['审题破冰', '公式搭桥', '关键点拨'],
    drawer: false, history: [], historySubject: 0, historyMore: false, more: false, subjects, statuses, subjectIndex: 0, subject: subjects[0], filterSubjects: ['全部科目'].concat(subjects),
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
  invalidate(patch) { this.setData({ hints: [], hintId: null, proof: [], result: null, sessionId: null, saved: false, newReason: '', partial: '', error: '', ...patch }) },
  input(e) {
    const question = e.detail.value
    if (!question.trim()) this.invalidate({ question, source: 'manual', imageUrl: '', uncertain: [] })
    else this.invalidate({ question, proof: this.data.uncertain.length ? proofread(question, this.data.uncertain) : [] })
  },
  resetQuestion() {
    if (!this.data.busy) this.invalidate({ question: '', source: 'manual', imageUrl: '', uncertain: [] })
  },
  subjectChange(e) { this.invalidate({ proof: this.data.proof, subjectIndex: Number(e.detail.value), subject: subjects[e.detail.value] }) },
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
      this.invalidate({ proof: !placeholder && data.uncertain_segments && data.uncertain_segments.length ?
        proofread(data.question_text, data.uncertain_segments) : [], question: placeholder ? '' : data.question_text, source: 'photo', imageUrl: data.image_url || '', uncertain: data.uncertain_segments || [] })
    } catch (e) {
      if (!/cancel/.test(e.errMsg || '')) this.setData({ error: e.message || '无法读取图片，请重拍或手输' })
    } finally { this.setData({ busy: false }) }
  },
  openHistory() {
    if (this.data.busy) return
    this.setData({ drawer: true })
    return this.historyPage()
  },
  closeHistory() {
    this.historySerial = null
    this.setData({ drawer: false, historyLoading: false })
  },
  historyFilter(e) {
    this.setData({ historySubject: Number(e.detail.value) })
    return this.historyPage()
  },
  async historyPage(e) {
    const append = !!(e && e.currentTarget.dataset.more)
    const serial = this.historySerial = {}
    const page = append ? this.lastHistory + 1 : 1
    const query = { page, page_size: 20 }
    if (this.data.historySubject) query.subject_tag = subjects[this.data.historySubject - 1]
    this.setData({ historyError: '', historyLoading: true, ...(append ? {} : { history: [], historyMore: false }) })
    try {
      const data = await api.history(query)
      if (this.closed || serial !== this.historySerial) return
      const history = append ? this.data.history.concat(data.items) : data.items
      this.lastHistory = page
      this.setData({ history, historyMore: !!data.items.length && history.length < data.total })
    } catch (err) {
      if (!this.closed && serial === this.historySerial) this.setData({ historyError: err.message })
    } finally {
      if (!this.closed && serial === this.historySerial) this.setData({ historyLoading: false })
    }
  },
  selectHistory(e) {
    const item = this.data.history[e.currentTarget.dataset.index]
    if (!item || this.data.busy) return
    this.closeHistory()
    const subject = subjectOf(item.subject_tag)
    this.invalidate({ sessionId: item.id, question: item.question_text, subject, subjectIndex: subjects.indexOf(subject),
      source: item.source || 'manual', imageUrl: item.image_url || '', uncertain: [] })
    return this.detail()
  },
  async hint() {
    const { question, subject, hints, hintId, busy } = this.data
    if (!question.trim() || busy || hints.length >= 3) return
    this.setData({ busy: true, error: '' })
    try {
      const payload = hintId ? { session_id: hintId, level: hints.length + 1 } :
        { question_text: question.trim(), subject_tag: subject, level: 1 }
      const data = await api.hint(payload)
      if (!Number.isInteger(data.session_id) || data.session_id <= 0 || (hintId && hintId !== data.session_id) ||
          data.level !== payload.level || typeof data.hint !== 'string' || !data.hint.trim()) throw Error('提示内容不完整，请重试')
      if (!this.closed) this.setData({ hintId: data.session_id, hints: hints.concat(data.hint) })
    } catch (err) { if (!this.closed) this.setData({ error: err.message }) }
    finally { if (!this.closed) this.setData({ busy: false }) }
  },
  stop() {
    if (this.task) this.task.abort()
  },
  async solve() {
    const question = this.data.question.trim()
    if (this.data.busy || !question) return
    if (question.length > 2000) return this.setData({ error: '请将题干缩短到 2000 字以内' })
    this.invalidate({ busy: true, generating: true, proof: this.data.proof,
      hints: this.data.hints, hintId: this.data.hintId || null })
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
      this.setData({ sessionId: result.session_id, generating: false, hints: [], hintId: null })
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
  async list(e) {
    const append = !!(e && e.currentTarget.dataset.more)
    const page = append ? this.bookPage + 1 : 1
    const query = { page, page_size: 20 }, serial = (this.serial || 0) + 1
    this.serial = serial
    if (this.data.filterSubject) query.subject_tag = subjects[this.data.filterSubject - 1]
    if (this.data.filterStatus) query.review_status = codes[this.data.filterStatus]
    this.setData({ listing: true, error: '', ...(append ? {} : { loaded: false, wrongs: [], more: false }) })
    try {
      const { items, total } = await api.list(query)
      if (serial !== this.serial || this.closed) return
      const rows = items.map(x => ({ ...x, label: statuses[codes.indexOf(x.review_status)] }))
      const wrongs = append ? this.data.wrongs.concat(rows) : rows
      this.bookPage = page
      this.setData({ loaded: true, wrongs, more: !!rows.length && wrongs.length < total })
    } catch (err) { if (serial === this.serial) this.setData({ error: err.message }) }
    finally { if (serial === this.serial) this.setData({ listing: false }) }
  },
  toggleAnswer(e) {
    const { index } = e.currentTarget.dataset
    this.setData({ ['wrongs[' + index + '].expanded']: !this.data.wrongs[index].expanded })
  },
  reason(e) { this.setData({ ['wrongs[' + e.currentTarget.dataset.index + '].wrong_reason']: e.detail.value }) },
  async change(e) {
    if (this.data.busy || this.data.listing) return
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
    this.invalidate({ tab: 'solve', source: 'manual', question: item.question_text, subjectIndex: subjects.indexOf(subjectOf(item.subject_tag)), subject: subjectOf(item.subject_tag), uncertain: [], imageUrl: '' })
  }
})
