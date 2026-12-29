const { PATHS } = require('./api')
const { request, stream } = require('./request')
const p = PATHS.twin
module.exports = {
  memory: query => request(p.memorySearch.method, p.memorySearch.path, { query, top_k: 5 }),
  mood: () => request(p.mood.method, p.mood.path),
  proactive: () => request(p.proactive.method, p.proactive.path),
  profile: () => request(p.profile.method, p.profile.path),
  configure: avatar_id => request(p.config.method, p.config.path, { avatar_id }),
  history: (before_id, limit = 20) => request(p.messages.method, p.messages.path, before_id ? { before_id, limit } : { limit }),
  send: (content, onDelta) => stream(p.messageSend.path, { content }, onDelta),
  intimacy: event_type => request(p.intimacy.method, p.intimacy.path, { event_type })
}
