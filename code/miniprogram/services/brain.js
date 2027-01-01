const { PATHS, fill } = require('./api')
const { request, upload, stream } = require('./request')
const p = PATHS.brain
module.exports = {
  createFlashcard: payload => request(p.flashcardCreate.method, p.flashcardCreate.path, payload),
  flashcards: query => request(p.flashcardList.method, p.flashcardList.path, query),
  reviewFlashcard: (id, quality) => request(p.flashcardReview.method, fill(p.flashcardReview.path, { id }), { quality }),
  removeFlashcard: id => request(p.flashcardDelete.method, fill(p.flashcardDelete.path, { id })),
  notes: query => request(p.noteList.method, p.noteList.path, query),
  updateNote: (id, patch) => request(p.noteUpdate.method, fill(p.noteUpdate.path, { id }), patch),
  removeNote: id => request(p.noteDelete.method, fill(p.noteDelete.path, { id })),
  removeFile: id => request(p.fileDelete.method, fill(p.fileDelete.path, { id })),
  chat: (payload, onDelta) => stream(p.chat.path, payload, onDelta),
  files: query => request(p.fileList.method, p.fileList.path, query),
  upload: (file, subject_tag, filename) => upload(p.fileUpload.path, file,
    filename ? { subject_tag, filename } : { subject_tag }),
  file: id => request(p.fileDetail.method, fill(p.fileDetail.path, { id })),
  saveNote: note => request(p.noteCreate.method, p.noteCreate.path, note),
  note: id => request(p.noteDetail.method, fill(p.noteDetail.path, { id })),
  saveDiary: entry => request(p.diaryCreate.method, p.diaryCreate.path, entry),
  diaries: (page, dates = {}) => request(p.diaryList.method, p.diaryList.path, { page, ...dates })
}
