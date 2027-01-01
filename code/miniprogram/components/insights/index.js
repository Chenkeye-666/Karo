const los = require('../../services/los')
const { formatDuration, localDate } = require('../../utils/format')
const emotions = { calm: '平静', anxious: '有些焦虑', crushed: '有些低落', happy: '开心' }

function projection(data) {
  const { focus_summary: f, weakness_summary: w, emotion_summary: e, review_summary: r } = data
  const ready = x => x && x.status === 'ready'
  const subjects = Object.entries(ready(f) ? f.by_subject : {}).sort((a, b) => b[1] - a[1])
  const duration = n => n < 60 ? n + ' 秒' : formatDuration(n)
  const sum = subjects.reduce((s, row) => s + row[1], 0)
  const date = new Date(data.rebuilt_at)
  const updated = data.rebuilt_at && Number.isFinite(date.getTime())
    ? localDate(date) + ' ' + ('0' + date.getHours()).slice(-2) + ':' + ('0' + date.getMinutes()).slice(-2) : ''
  const counts = ready(e) ? Object.keys(emotions).filter(key => e.counts[key])
    .map(key => emotions[key] + ' ' + e.counts[key] + ' 次').join(' · ') : ''
  return {
    updated, dimensions: [f, w, e, r].filter(ready).length,
    focus: ready(f) ? { duration: duration(f.total_duration_sec), times: f.total_sessions,
      interrupted: f.interrupted_sessions, subjects: subjects.map(([label, seconds]) =>
        ({ label, duration: duration(seconds), width: sum ? Math.round(seconds * 100 / sum) : 0 })) } : null,
    mistakes: ready(w) ? { added: w.wrong_added, mastered: w.wrong_mastered, top: w.top_subjects.join('、') } : null,
    review: ready(r) ? { cards: r.flashcards_reviewed, palace: r.palace_reviews,
      score: r.avg_quality == null ? '暂无评分' : '平均自评 ' + r.avg_quality + ' / 5' } : null,
    mood: ready(e) ? { latest: emotions[e.latest_emotion] || '暂无', counts } : null
  }
}

Component({
  options: { styleIsolation: 'apply-shared' },
  data: { view: null, loading: false, error: '', refreshing: false },
  lifetimes: {
    attached() { this.load() },
    detached() { this.disposed = true }
  },
  methods: {
    back() { this.triggerEvent('close') },
    refresh() { return this.load(true) },
    async load(refresh = false) {
      if (this.data.loading) return
      const rebuilding = refresh === true
      this.setData({ loading: true, refreshing: rebuilding, error: '' })
      try {
        const data = rebuilding ? await los.syncProfile() : await los.profile()
        if (!this.disposed) this.setData({ view: projection(data) })
      } catch (err) {
        if (!this.disposed) this.setData({ error: err.message || '暂时无法读取学情' })
      } finally {
        if (!this.disposed) this.setData({ loading: false, refreshing: false })
      }
    }
  }
})
