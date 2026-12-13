const questions = require('../../utils/questions')
const account = require('../../services/account')

Component({
  options: { styleIsolation: 'apply-shared' },
  properties: { userId: Number },
  data: { index: 0, options: [], submitting: false, error: '' },
  lifetimes: {
    attached() {
      this.key = 'karo.questionnaire.' + this.data.userId
      const draft = wx.getStorageSync(this.key) || {}
      this.answers = draft.answers || {}
      this.showQuestion(Math.max(0, Math.min(24, Number(draft.index) || 0)))
    }
  },
  methods: {
    showQuestion(index) {
      const q = questions[index]
      const value = this.answers[q.id]
      const options = q.options.map(label => ({
        label, selected: Array.isArray(value) ? value.includes(label) : value === label
      }))
      this.setData({ index, title: q.title, multiple: q.type === 'multi', options })
      wx.setStorageSync(this.key, { index, answers: this.answers })
    },
    choose(e) {
      if (this.data.submitting) return
      const q = questions[this.data.index]
      const value = q.options[e.currentTarget.dataset.index]
      if (q.type === 'multi') {
        const selected = this.answers[q.id] || []
        this.answers[q.id] = selected.includes(value) ? selected.filter(v => v !== value) : selected.concat(value)
      } else this.answers[q.id] = value
      this.showQuestion(this.data.index)
    },
    back() { if (this.data.index) this.showQuestion(this.data.index - 1) },
    skip() {
      delete this.answers[questions[this.data.index].id]
      this.showQuestion(this.data.index)
      this.next()
    },
    async next() {
      if (this.data.submitting) return
      if (this.data.index < 24) return this.showQuestion(this.data.index + 1)
      this.setData({ submitting: true, error: '' })
      const answers = questions.map(q => ({ question_id: q.id, value: this.answers[q.id] == null ? null : this.answers[q.id] }))
      try {
        const profile = await account.submit(answers)
        wx.removeStorageSync(this.key)
        this.triggerEvent('complete', profile)
      } catch (err) { this.setData({ error: err.message, submitting: false }) }
    },
    close() { this.triggerEvent('close') }
  }
})
