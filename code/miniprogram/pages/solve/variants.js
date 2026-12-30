const api = require('../../services/solve')
const { readableMath } = require('../../utils/mathText')

const levels = [
  { key: 'easier', label: '基础巩固' },
  { key: 'same', label: '同等难度' },
  { key: 'harder', label: '进阶挑战' }
]
const counts = [1, 2, 3, 4, 5]
const validText = text => typeof text === 'string' && text.trim()
const strings = list => Array.isArray(list) && list.every(s => typeof s === 'string')

// 模型可能只产出部分题。严格校验题目归属和每项结构，进度以实际题数为准。
function parseSet(data, payload) {
  if (!data || data.wrong_id !== payload.wrong_id || typeof data.subject_tag !== 'string' ||
      !strings(data.knowledge_tags) || !Array.isArray(data.items) ||
      !data.items.length || data.items.length > payload.count) throw Error('变式题返回异常，请稍后再试')
  return data.items.map(item => {
    const level = item && levels.find(l => l.key === item.difficulty)
    if (!level || !validText(item.question_text) || !validText(item.answer) ||
        !strings(item.solution_steps) || !strings(item.knowledge_tags)) {
      throw Error('题目或解析不完整，请稍后再试')
    }
    if (item.answer.includes('（占位）当前为本地降级模式')) throw Error('出题服务尚未连接模型，请稍后再试')
    return {
      question: readableMath(item.question_text), level: level.label, tags: item.knowledge_tags,
      steps: item.solution_steps.map(readableMath), answer: readableMath(item.answer),
      draft: '', revealed: false
    }
  })
}

function failure(err) {
  if (err.status === 404) return '原错题已不可用，请返回错题本重新查看。'
  if (err.code === 'AI_QUOTA_EXCEEDED') return '今日 AI 额度已用完，明天再练吧。'
  if (err.status === 429) return '请求过于频繁，请稍后再试。'
  if (err.status === 502 || err.code === 'STREAM_INTERRUPTED') return '本次出题中断，请稍后再试。'
  return err.message || '生成失败，请稍后再试。'
}

function scroll(page, selector) {
  if (!page.hidden && !page.closed && typeof wx !== 'undefined' && typeof wx.pageScrollTo === 'function') {
    wx.pageScrollTo({ selector, duration: 160 })
  }
}

// 仅在当前页面保留一组练习，草稿不会上传。揭晓前不把参考答案和步骤下发到视图层。
function current(set, index) {
  const item = set[index]
  return {
    index, question: item.question, level: item.level, tags: item.tags, draft: item.draft,
    revealed: item.revealed, answer: item.revealed ? item.answer : '', steps: item.revealed ? item.steps : [],
    progress: set.map((v, i) => ({ number: i + 1, done: v.revealed }))
  }
}

const practiceMethods = {
  openPractice(e) {
    const { id } = e.currentTarget.dataset
    const { practice, wrongs, busy, listing, tab } = this.data
    const item = wrongs.find(w => w.id === id)
    if (!item || busy || listing || tab !== 'book' || (practice && practice.open)) return
    if (!Number.isSafeInteger(id) || id <= 0) return this.setData({ error: '错题编号无效，请刷新列表' })
    if (practice && practice.id === id) {
      const patch = { 'practice.open': true }
      if (practice.size) patch['practice.item'] = current(this.variantSet, practice.item.index)
      return this.setData(patch, () => scroll(this, '#practice-top'))
    }
    if (this.variantRequest) return
    const open = () => {
      if (this.closed || this.data.tab !== 'book' || this.data.busy || this.data.listing ||
          !this.data.wrongs.some(w => w.id === id)) return
      this.variantSet = null
      this.setData({ practice: {
        open: true, id, preview: item.preview, subject: item.subject_tag, difficulty: 'same', count: 3,
        loading: false, error: '', size: 0
      } }, () => scroll(this, '#practice-top'))
    }
    if (this.variantSet) this.confirmNewSet(open)
    else open()
  },
  closePractice() {
    const p = this.data.practice
    if (!p || !p.open) return
    // 允许生成期间返回错题本；再次进入同一题不会发起新的付费请求。
    this.setData(p.loading || p.size ? { 'practice.open': false } : { practice: null },
      () => scroll(this, '#wrong-' + p.id))
  },
  confirmNewSet(next) {
    wx.showModal({
      title: '开始新的练习？', content: '上一组变式题和草稿将清除。原错题和复习状态会保留。',
      confirmText: '开始新组', cancelText: '保留练习',
      success: r => { if (r.confirm && !this.closed) next() }
    })
  },
  resetPractice() {
    const p = this.data.practice
    if (!p || !p.open || !p.size) return
    this.confirmNewSet(() => {
      this.variantSet = null
      this.setData({ 'practice.size': 0, 'practice.item': null }, () => scroll(this, '#practice-top'))
    })
  },
  forgetPractice(id) {
    if (this.data.practice && this.data.practice.id === id) {
      this.variantRequest = this.variantSet = null
      this.setData({ practice: null })
    }
  },
  practiceOption(e) {
    const { count, difficulty } = e.currentTarget.dataset
    const p = this.data.practice
    if (!p || !p.open || p.loading || p.size) return
    if (counts.includes(count)) this.setData({ 'practice.count': count })
    if (levels.some(l => l.key === difficulty)) this.setData({ 'practice.difficulty': difficulty })
  },
  async generateVariants() {
    const p = this.data.practice
    if (!p || !p.open || p.size || p.blocked || this.variantRequest || this.closed) return
    if (!Number.isSafeInteger(p.id) || p.id <= 0 || !counts.includes(p.count) ||
        !levels.some(l => l.key === p.difficulty)) return this.setData({ 'practice.error': '请检查题目及出题选项' })
    const payload = { wrong_id: p.id, count: p.count, difficulty: p.difficulty }
    const request = this.variantRequest = {}
    this.setData({ 'practice.loading': true, 'practice.error': '' })
    try {
      const result = await api.variants(payload)
      if (this.closed || request !== this.variantRequest) return
      const set = this.variantSet = parseSet(result, payload)
      this.setData({ 'practice.size': set.length, 'practice.item': current(set, 0) },
        () => { if (this.data.practice && this.data.practice.open) scroll(this, '#practice-top') })
    } catch (err) {
      if (this.closed || request !== this.variantRequest) return
      this.setData({ 'practice.error': failure(err),
        'practice.blocked': err.status === 404 || err.code === 'AI_QUOTA_EXCEEDED' })
    } finally {
      if (!this.closed && request === this.variantRequest) {
        this.variantRequest = null
        this.setData({ 'practice.loading': false })
      }
    }
  },
  variantDraft(e) {
    const p = this.data.practice
    const { index } = e.currentTarget.dataset
    if (p && p.open && p.item && !p.item.revealed && index === p.item.index) {
      this.variantSet[index].draft = e.detail.value
      this.setData({ 'practice.item.draft': e.detail.value })
    }
  },
  revealVariant() {
    const p = this.data.practice
    if (!p || !p.open || !p.item || p.item.revealed) return
    this.variantSet[p.item.index].revealed = true
    this.setData({ 'practice.item': current(this.variantSet, p.item.index) }, () => scroll(this, '#practice-answer'))
  },
  moveVariant(e) {
    const p = this.data.practice
    const { step } = e.currentTarget.dataset
    if (!p || !p.open || !p.item || ![-1, 1].includes(step)) return
    const index = p.item.index + step
    if (index < 0 || index >= p.size) return
    this.setData({ 'practice.item': current(this.variantSet, index) }, () => scroll(this, '#practice-top'))
  }
}

module.exports = { practiceData: { practice: null, variantLevels: levels, variantCounts: counts }, practiceMethods }
