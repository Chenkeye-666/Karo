const account = require('../../services/account')
const { serverNow } = require('../../services/request')
const { localDate } = require('../../utils/format')
const exporter = require('../../utils/dataExport')

const names = { account: '账号资料', timer: '专注', twin: '学伴', brain: '智脑', solve: '解题', palace: '宫殿' }
const status = { ready: '已生成', cancelled: '已撤回', completed: '已完成', cooling_off: '冷静期' }
const confirmText = '确认注销'
const pageSize = 10

function displayTime(value) {
  const d = new Date(value)
  if (!value || !Number.isFinite(d.getTime())) return '时间待确认'
  return localDate(value) + ' ' + ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2)
}
function modulesText(keys) { return (keys || []).map(k => names[k]).filter(Boolean).join('、') }
function historyRow(item) {
  const exp = item.request_type === 'export'
  const summary = item.result_summary || {}
  const expired = item.status === 'cooling_off' && Date.parse(item.scheduled_at) <= serverNow()
  return { id: item.id, kind: exp ? '数据导出' : '账号注销', time: displayTime(item.created_at),
    state: expired ? '已截止' : (status[item.status] || '处理中'),
    details: exp ? modulesText(summary.modules) :
      (item.cancelled_at ? '撤回于 ' + displayTime(item.cancelled_at) : '撤回截止 ' + displayTime(item.scheduled_at)),
    truncated: modulesText(summary.truncated_modules) }
}

function initial() {
  const modules = Object.keys(names).map(key => ({ key, name: names[key], checked: true }))
  return { rightsTab: 'export', modules, picked: modules.length, snapshot: null, rightsError: '',
    checking: false, checkError: '', cooling: null, reason: '', confirmation: '',
    records: [], recordsPage: 0, recordsMore: false, recordsLoading: false, recordsError: '' }
}

// 会话、当前面板和请求代次都要匹配，旧账号或上一次打开的回包不能写入当前页面。
function current(p, s) {
  return !!(s && !p.closed && p.data.panel === 'rights' && s === p.rights && s.token &&
    s.token === wx.getStorageSync('token'))
}
function setDeletion(p, request) {
  const s = p.rights
  const previous = p.data.cooling
  clearTimeout(s.timer)
  if (!request || request.status !== 'cooling_off') {
    if (previous) p.setData({ cooling: null, reason: '', confirmation: '' })
    return
  }
  const until = Date.parse(request.scheduled_at)
  if (!Number.isFinite(until)) throw new Error('未能读取撤回期限，请刷新状态。')
  const remaining = until - serverNow()
  const cooling = { id: request.id, until, deadline: displayTime(request.scheduled_at), active: remaining > 0 }
  // 异机变更或超时后重查可能改变操作对象，旧申请的输入不得用于另一笔申请或撤回。
  const changed = !previous || previous.id !== cooling.id || previous.active !== cooling.active
  p.setData({ cooling, ...(changed ? { reason: '', confirmation: '' } : {}) })
  if (cooling.active) {
    s.timer = setTimeout(() => {
      if (current(p, s)) {
        setDeletion(p, request)
        if (p.data.rightsTab === 'history') p.loadRecords()
      }
    }, Math.min(remaining, 2147483647))
    if (s.timer && s.timer.unref) s.timer.unref()
  }
}

function resetSession(p) {
  const s = p.rights
  if (!s) return
  clearTimeout(s.timer)
  if (s.file) exporter.remove(s.file)
  s.json = null
  p.rights = null
}

const handlers = {
  startRights() {
    resetSession(this)
    exporter.cleanExports()
    this.rights = { token: wx.getStorageSync('token') }
    this.setData({ ...initial(), ...exporter.deliveryOptions(), panel: 'rights', error: '' })
    if (typeof wx.pageScrollTo === 'function') wx.pageScrollTo({ scrollTop: 0, duration: 0 })
    return this.checkDeletion()
  },
  leaveRights() {
    resetSession(this)
    if (!this.closed) this.setData({ ...initial(), busy: false })
  },
  refreshRights() {
    if (!current(this, this.rights)) {
      this.leaveRights()
      this.setData({ panel: '', user: null, profile: null, draft: {}, labels: [] })
      return this.load()
    }
    if (this.data.busy) return
    if (this.data.rightsTab === 'history') this.loadRecords()
    return this.checkDeletion()
  },
  async checkDeletion() {
    const s = this.rights
    if (!current(this, s)) return
    const stamp = s.check = {}
    this.setData({ checking: true, checkError: '' })
    try {
      // 冷静期内仍可导出。筛选最新一条注销申请，防止被后续的导出记录挤出首页。
      const { items } = await account.dataRequests({ request_type: 'delete', page: 1, page_size: 1 })
      if (!current(this, s) || stamp !== s.check) return
      if (!Array.isArray(items) || (items.length && (items[0].request_type !== 'delete' ||
        !['cancelled', 'cooling_off', 'completed'].includes(items[0].status)))) {
        throw new Error('注销记录异常')
      }
      setDeletion(this, items[0])
    } catch (err) {
      if (current(this, s) && stamp === s.check) this.setData({ checkError: '未能核实注销状态，请重试' })
    } finally {
      if (current(this, s) && stamp === s.check) this.setData({ checking: false })
    }
  },
  rightsTabChange(e) {
    const tab = e.currentTarget.dataset.tab
    if (this.data.busy || this.data.rightsTab === tab) return
    this.setData({ rightsTab: tab, rightsError: '', confirmation: '', reason: '' })
    if (tab === 'history') return this.loadRecords()
    if (tab === 'delete') return this.checkDeletion()
  },
  async loadRecords(e) {
    const s = this.rights
    const more = !!(e && e.currentTarget.dataset.more)
    if (!current(this, s) || (more && (!this.data.recordsMore || this.data.recordsLoading))) return
    const page = more ? this.data.recordsPage + 1 : 1
    const stamp = s.history = {}
    this.setData({ recordsLoading: true, recordsError: '', retryMore: more })
    try {
      const { items, total } = await account.dataRequests({ page, page_size: pageSize })
      if (!current(this, s) || stamp !== s.history) return
      const rows = more ? this.data.records : []
      const ids = new Set(rows.map(r => r.id))
      this.setData({ records: rows.concat(items.filter(row => !ids.has(row.id)).map(historyRow)),
        recordsPage: page, recordsMore: page * pageSize < total && page < 10000 })
    } catch (err) {
      if (current(this, s) && stamp === s.history) this.setData({ recordsError: err.message })
    } finally {
      if (current(this, s) && stamp === s.history) this.setData({ recordsLoading: false })
    }
  },
  chooseExports(e) {
    if (this.data.busy || this.data.snapshot) return
    const key = e.currentTarget.dataset.key
    const modules = this.data.modules.map(m => ({ ...m, checked: key ? (m.key === key ? !m.checked : m.checked) :
      this.data.picked !== this.data.modules.length }))
    this.setData({ modules, picked: modules.filter(m => m.checked).length, rightsError: '' })
  },
  async generateExport() {
    const s = this.rights
    if (!current(this, s) || this.data.busy || this.data.snapshot || !this.data.picked ||
        !(this.data.canShare || this.data.canSave) || this.data.rightsTab !== 'export') return
    const keys = this.data.modules.filter(m => m.checked).map(m => m.key)
    this.setData({ busy: true, rightsError: '' })
    try {
      const { export_data: data } = await account.dataExport({ format: 'json', include_modules: keys })
      if (!current(this, s)) return
      if (!data || data.format !== 'json' || !data.modules || Object.keys(data.modules).length !== keys.length ||
          keys.some(k => !data.modules[k] || data.modules[k].status === 'pending_module_hook')) {
        throw new Error('返回的模块与选择不一致，请重新生成。')
      }
      s.json = JSON.stringify(data)
      this.setData({ snapshot: { time: displayTime(data.generated_at), modules: modulesText(keys),
        truncated: modulesText(keys.filter(k => data.modules[k].truncated)) } })
    } catch (err) {
      if (current(this, s)) this.setData({ rightsError: err.message })
    } finally {
      if (current(this, s)) this.setData({ busy: false })
    }
  },
  discardExport() {
    if (!this.rights || this.data.busy) return
    this.rights.json = null
    this.setData({ snapshot: null, rightsError: '' })
  },
  async sendExport(e) {
    const s = this.rights
    const save = e.currentTarget.dataset.save
    if (!current(this, s) || this.data.busy || this.data.rightsTab !== 'export' || !s.json ||
        !(save ? this.data.canSave : this.data.canShare)) return
    this.setData({ busy: true, rightsError: '' })
    try {
      const sent = await exporter.deliver(s, save)
      if (sent && current(this, s)) {
        s.json = null
        this.setData({ snapshot: null })
        wx.showToast({ title: save ? '文件已保存' : '文件已发送' })
      }
    } catch (err) {
      if (current(this, s)) this.setData({ rightsError: err.message })
    } finally {
      if (current(this, s)) this.setData({ busy: false })
    }
  },
  rightsInput(e) {
    if (this.data.busy) return
    const key = e.currentTarget.dataset.key
    if (key === 'confirmation' || key === 'reason') this.setData({ [key]: e.detail.value, rightsError: '' })
  },
  async changeDeletion() {
    const s = this.rights
    const { busy, checking, checkError, cooling, reason, confirmation, rightsTab } = this.data
    if (!current(this, s) || busy || checking || checkError || rightsTab !== 'delete') return
    if (cooling && !(cooling.until > serverNow())) return this.checkDeletion()
    if (!cooling && confirmation !== confirmText) return this.setData({ rightsError: '请手动输入「确认注销」' })
    if (reason.trim().length > 200) return this.setData({ rightsError: '原因请控制在 200 字以内' })
    this.setData({ busy: true, rightsError: '' })
    try {
      const yes = await new Promise(resolve => wx.showModal({
        title: cooling ? '撤回注销申请？' : '确认申请注销？',
        content: cooling ? '撤回后账号会保留，可以继续使用。' : '提交后进入 7 天冷静期，期间可导出数据、撤回申请。到期后无法撤回。',
        confirmText: cooling ? '撤回申请' : '申请注销', confirmColor: cooling ? '#6355cc' : '#b5394e',
        success: res => resolve(res.confirm), fail: () => resolve(false)
      }))
      if (!yes || !current(this, s)) return
      if (cooling && !(cooling.until > serverNow())) return this.checkDeletion()
      const next = cooling ? await account.deleteCancel({ reason: reason.trim() }) :
        await account.deleteRequest({ confirm_text: confirmation, reason: reason.trim() })
      if (!current(this, s)) return
      if (!next || next.request_type !== 'delete' || next.status !== (cooling ? 'cancelled' : 'cooling_off')) {
        throw new Error('请核对最新注销状态。')
      }
      setDeletion(this, next)
      this.setData({ confirmation: '', reason: '' })
      wx.showToast({ title: cooling ? '已撤回注销' : '已进入冷静期' })
    } catch (err) {
      if (!current(this, s)) return
      // 冲突和超时都先重新读取；不自动重放任何注销操作。
      this.setData({ confirmation: '', rightsError: err.status === 409 ? '注销状态已变更，请核对最新状态。' : err.message })
      await this.checkDeletion()
    } finally {
      if (current(this, s)) this.setData({ busy: false })
    }
  }
}
module.exports = handlers
