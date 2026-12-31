const { PATHS, fill } = require('./api')
const { request } = require('./request')
const { questionnaire, devices, deviceRevoke, dataExport, dataRequests, deleteRequest, deleteCancel } = PATHS.account
module.exports = {
  submit: answers => request(questionnaire.method, questionnaire.path, { answers }),
  revoke: id => request(deviceRevoke.method, fill(deviceRevoke.path, { id })),
  devices: () => request(devices.method, devices.path),
  dataExport: payload => request(dataExport.method, dataExport.path, payload, { timeout: 60000 }),
  dataRequests: query => request(dataRequests.method, dataRequests.path, query),
  deleteRequest: payload => request(deleteRequest.method, deleteRequest.path, payload),
  deleteCancel: (payload = {}) => request(deleteCancel.method, deleteCancel.path, payload)
}
