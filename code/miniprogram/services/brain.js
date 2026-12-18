const { PATHS, fill } = require('./api')
const { request, upload } = require('./request')
const p = PATHS.brain
module.exports = {
  files: query => request(p.fileList.method, p.fileList.path, query),
  upload: (file, subject_tag, filename) => upload(p.fileUpload.path, file,
    filename ? { subject_tag, filename } : { subject_tag }),
  file: id => request(p.fileDetail.method, fill(p.fileDetail.path, { id })),
  saveNote: note => request(p.noteCreate.method, p.noteCreate.path, note),
  note: id => request(p.noteDetail.method, fill(p.noteDetail.path, { id })),
  saveDiary: entry => request(p.diaryCreate.method, p.diaryCreate.path, entry),
  diaries: (page, dates = {}) => request(p.diaryList.method, p.diaryList.path, { page, ...dates })
}
