const brain = require('../../services/brain')
const los = require('../../services/los')
const { serverNow } = require('../../services/request')
const { subjects, subjectOf } = require('../../utils/subjects')
const { localDate } = require('../../utils/format')

const pageSize = 10
const sources = { manual: '手动创建', file: '学习资料', note: '云端笔记' }
const grades = ['完全忘记', '似曾相识', '差一点', '勉强答对', '稍作思考', '轻松答对']

function dueLabel(value) {
  const d = new Date(value)
  if (!Number.isFinite(d.getTime())) return '待同步'
  const pad = n => ('0' + n).slice(-2)
  return localDate(d) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes())
}

function cardQuery({ cardFilter, dueOnly }, page) {
  const query = { page, page_size: pageSize, due_only: dueOnly }
  if (cardFilter) query.subject_tag = subjects[cardFilter - 1]
  return query
}

const data = {
  cardSubjects: subjects, cardGrades: grades, cardFilter: 0, dueOnly: true,
  cardRows: [], cardPage: 1, cardPages: 1, cardCount: 0, cardDue: 0,
  activeCard: null, showBack: false, cardNotice: '', cardEditor: false,
  cardFront: '', cardBack: '', cardSubject: 0, cardSource: null
}

const methods = {
  resumeCards() {
    // 其他设备可能已完成复习；离开后不再沿用旧卡的评分资格。
    this.cardResumePending = this.data.busy
    if (this.cardResumePending) {
      this.serial = (this.serial || 0) + 1
      this.setData({ activeCard: null, showBack: false, cardRows: [], loaded: false, listing: true })
      return
    }
    return this.loadCards(this.data.cardPage)
  },
  finishCardWrite() {
    if (this.closed) return
    this.setData({ busy: false })
    if (this.cardResumePending && !this.hidden) return this.resumeCards()
  },
  async loadCards(page = 1, continueRun = false) {
    if (this.closed || this.data.tab !== 'flashcards' || this.data.cardEditor) return
    const serial = this.serial = (this.serial || 0) + 1
    const { dueOnly } = this.data
    const query = cardQuery(this.data, page)
    this.setData({ listing: true, error: '', loaded: false, activeCard: null, showBack: false,
      cardPage: page, cardRows: [] })
    try {
      const { items, total, due_count } = await brain.flashcards(query)
      if (this.closed || serial !== this.serial) return
      // 复习会改变排序和总页数；每次按服务端的队列取数，不拼接旧页。
      if (page > 1 && !items.length) return this.loadCards()
      const rows = items.map(item => ({ ...item, source: sources[item.source_type],
        due: dueOnly || Date.parse(item.due_at) <= serverNow(), next: dueLabel(item.due_at) }))
      this.setData({ cardRows: rows, cardCount: total, cardDue: due_count, loaded: true, listing: false,
        cardPages: Math.max(1, Math.ceil(total / pageSize)), activeCard: continueRun && rows.length ? rows[0] : null },
      () => this.scrollTo(this.data.activeCard ? '#deck' : '#library-tabs'))
    } catch (err) {
      if (!this.closed && serial === this.serial) this.setData({ listing: false, error: err.message || '读取闪卡失败' })
    }
  },
  filterCards(e) {
    if (this.data.busy || this.data.activeCard || this.data.cardEditor) return
    const mode = e.currentTarget.dataset.mode
    const filter = mode ? { dueOnly: mode === 'due' } : { cardFilter: Number(e.detail.value) }
    this.setData({ ...filter, cardNotice: '' })
    return this.loadCards()
  },
  cardPageChange(e) {
    const page = this.data.cardPage + Number(e.currentTarget.dataset.step || 0)
    if (this.data.busy || this.data.listing || page < 1 || page > this.data.cardPages) return
    this.setData({ cardNotice: '' })
    return this.loadCards(page)
  },
  newCard(e) {
    if (this.data.busy || this.data.listing || this.data.cardEditor) return
    const type = e.currentTarget.dataset.type
    const source = type === 'file' ? this.data.file : type === 'note' ? this.data.note : null
    if (type && !source) return
    const subject = source ? source.subject_tag : subjects[this.data.cardFilter - 1]
    // 原文留在详情页，只有点击摘录才填入答案。
    this.stopPoll()
    this.setData({ cardEditor: true, cardFront: '', cardBack: '', cardNotice: '', error: '',
      cardSubject: subjects.indexOf(subjectOf(subject)),
      cardSource: source ? { type, id: source.id, title: source.title } : null },
    () => this.scrollTo('#deck'))
  },
  excerptCard() {
    const { cardSource, cardBack, file, note, busy } = this.data
    if (busy || !cardSource || cardBack) return
    const text = cardSource.type === 'note' ? note.content_md : file.summary
    if (!text) return
    const excerpt = text.slice(0, 2000).replace(/[\uD800-\uDBFF]$/, '')
    this.setData({ cardBack: excerpt, error: '' })
    if (text.length > excerpt.length) wx.showToast({ title: '已摘录开头部分', icon: 'none' })
  },
  detachCard() {
    if (!this.data.busy) this.setData({ cardSource: null, error: '' })
  },
  async cancelCard() {
    if (!this.data.cardEditor || this.data.busy) return
    this.setData({ busy: true })
    try {
      if ((this.data.cardFront || this.data.cardBack) &&
        !await this.confirm('放弃这张闪卡？', '刚才输入的内容不会保存。', '放弃')) return
      if (!this.closed) {
        this.setData({ cardEditor: false, cardFront: '', cardBack: '', cardSource: null, error: '' })
        this.schedulePoll()
      }
    } finally { await this.finishCardWrite() }
  },
  async saveCard() {
    if (this.data.busy || !this.data.cardEditor) return
    const { cardSource, cardFront, cardBack, cardSubject, cardFilter } = this.data
    const front = cardFront.trim(), back = cardBack.trim()
    if (!front || !back) return this.setData({ error: '请写下问题和答案' })
    if (Array.from(front).length > 500 || Array.from(back).length > 2000) {
      return this.setData({ error: '问题最多 500 字，答案最多 2000 字' })
    }
    const subject_tag = subjects[cardSubject]
    this.setData({ busy: true, error: '' })
    try {
      await brain.createFlashcard({ front, back, subject_tag,
        source_type: cardSource ? cardSource.type : 'manual', source_id: cardSource ? cardSource.id : null })
      if (this.closed) return
      this.setData({ cardEditor: false, cardFront: '', cardBack: '', cardSource: null,
        cardFilter: cardFilter ? Number(cardSubject) + 1 : 0, dueOnly: true })
      if (!this.hidden) wx.showToast({ title: '已加入闪卡' })
      if (this.data.tab === 'flashcards') await this.loadCards()
      else this.schedulePoll()
    } catch (err) {
      if (this.closed) return
      this.setData({ error: cardSource && err.status === 404
        ? '原内容已删除或无法访问，可取消关联后保存。' : err.message })
    } finally { await this.finishCardWrite() }
  },
  openCard(e) {
    const { id, run } = e.currentTarget.dataset
    if (this.data.busy || this.data.listing || this.data.cardEditor || this.data.activeCard) return
    if (run) {
      this.setData({ dueOnly: true, cardNotice: '' })
      return this.loadCards(1, true)
    }
    const activeCard = this.data.cardRows.find(row => row.id === id)
    if (activeCard) this.setData({ activeCard, showBack: false, error: '', cardNotice: '' },
      () => this.scrollTo('#deck'))
  },
  closeCard() {
    if (!this.data.busy) this.setData({ activeCard: null, cardNotice: '', showBack: false, error: '' },
      () => this.scrollTo('#library-tabs'))
  },
  flipCard() {
    if (!this.data.busy && this.data.activeCard) {
      this.setData({ showBack: !this.data.showBack }, () => this.scrollTo('#deck'))
    }
  },
  async rateCard(e) {
    const { activeCard, busy, showBack, dueOnly } = this.data
    const { id, quality } = e.currentTarget.dataset
    if (busy || this.hidden || this.closed || !activeCard || id !== activeCard.id || !activeCard.due || !showBack ||
      !Number.isInteger(quality) || quality < 0 || quality > 5) return
    this.setData({ busy: true, error: '', cardNotice: '' })
    let submitted = false
    try {
      // 评分本身不幂等。只在相同科目、页码的最新队列仍含同一复习周期时写入。
      const { items } = await brain.flashcards(cardQuery(this.data, this.data.cardPage))
      if (this.closed || this.hidden || this.cardResumePending) return
      const current = items.find(row => row.id === id)
      if (!current || current.due_at !== activeCard.due_at || current.last_review_at !== activeCard.last_review_at ||
        !Number.isFinite(Date.parse(current.due_at)) || (!dueOnly && Date.parse(current.due_at) > serverNow())) {
        this.setData({ cardNotice: '复习安排已变化，本次未评分。' })
        await this.loadCards(this.data.cardPage)
        return
      }
      const track = los.tracker()
      submitted = true
      const updated = await brain.reviewFlashcard(id, quality)
      track('brain.flashcard_reviewed', updated, quality)
      if (this.closed) return
      this.setData({ cardNotice: '已评分 · 下次复习 ' + dueLabel(updated.due_at) })
      if (!this.hidden && !this.cardResumePending) await this.loadCards(1, dueOnly)
    } catch (err) {
      if (this.closed) return
      if (!submitted) return this.setData({ error: '未能核对最新复习安排，本次未评分。请重试。' })
      // 断网可能发生在服务端已更新之后，重读队列，避免重复评分。
      if (err.status === 404 || !err.status || err.status >= 500) {
        this.setData({ cardNotice: err.status === 404 ? '这张闪卡已不在卡组中' : '评分结果未确认，请核对最新复习时间。' })
        await this.loadCards()
      } else this.setData({ error: err.message })
    } finally { await this.finishCardWrite() }
  },
  async removeCard() {
    const { activeCard, busy } = this.data
    if (busy || !activeCard) return
    this.setData({ busy: true, error: '', cardNotice: '' })
    try {
      if (!await this.confirm('删除这张闪卡？', '删除后无法恢复。关联的笔记与资料会保留。', '删除') ||
        this.closed || this.hidden || this.cardResumePending) return
      await brain.removeFlashcard(activeCard.id)
      if (this.closed) return
      this.setData({ cardNotice: '已删除闪卡' })
      await this.loadCards(this.data.cardPage)
    } catch (err) {
      if (this.closed) return
      if (err.status !== 404) return this.setData({ error: err.message })
      this.setData({ cardNotice: '这张闪卡已被删除' })
      await this.loadCards(this.data.cardPage)
    } finally { await this.finishCardWrite() }
  }
}

module.exports = { data, methods }
