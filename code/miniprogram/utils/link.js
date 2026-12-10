// One pending selection per authenticated app session; consume on the palace tab.
function selectLink(type, id, title) {
  getApp().globalData.pendingLink = { token: wx.getStorageSync('token'), type, id, title }
  wx.switchTab({ url: '/pages/palace/index' })
}
function takeLink() {
  const app = getApp().globalData
  const link = app.pendingLink
  delete app.pendingLink
  return link && link.token === wx.getStorageSync('token') ? link : null
}
module.exports = { selectLink, takeLink }
