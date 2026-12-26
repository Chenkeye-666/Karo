const subjects = ['未分类', '数学', '英语', '政治', '专业课', '物理', '化学', '编程', '其他']

// 仅写入和恢复选择时兜底。筛选“全部”不传 subject_tag。
function subjectOf(value) {
  const name = (value || '').trim()
  if (name === '高数') return '数学'
  return subjects.includes(name) ? name : subjects[0]
}

module.exports = { subjects, subjectOf }
