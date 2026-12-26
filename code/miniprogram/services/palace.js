const { PATHS, fill } = require('./api')
const { request } = require('./request')
const p = PATHS.palace
module.exports = {
  rewards: () => request(p.rewards.method, p.rewards.path),
  theme: theme => request(p.themeUpdate.method, p.themeUpdate.path, { theme }),
  room: () => request(p.room.method, p.room.path),
  items: () => request(p.itemList.method, p.itemList.path),
  place: item => request(p.itemCreate.method, p.itemCreate.path, item),
  edit: (id, patch) => request(p.itemUpdate.method, fill(p.itemUpdate.path, { id }), patch),
  remove: id => request(p.itemDelete.method, fill(p.itemDelete.path, { id })),
  link: (id, data) => request(p.itemLink.method, fill(p.itemLink.path, { id }), data),
  review: id => request(p.itemReview.method, fill(p.itemReview.path, { id }), {})
}
