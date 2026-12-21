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
      const section = ['基础信息与目标', '学习习惯与节奏', '性格与情绪', '学习风格与审美', '弱点与陪伴需求'][[5, 11, 17, 21, 25].findIndex(end => index < end)]
      this.setData({ index, section, title: q.title, scale: q.type === 'scale', multiple: q.type === 'multi', options })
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
    nextTap() { return this.next(false) },
    skipTap() {
      if (this.data.submitting) return
      delete this.answers[questions[this.data.index].id]
      this.showQuestion(this.data.index)
      return this.next(true)
    },
    async next(skipping) {
      if (this.data.submitting) return
      if (skipping !== true && !this.data.options.some(item => item.selected)) {
        return wx.showToast({ title: '请选择答案或跳过本题', icon: 'none' })
      }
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
