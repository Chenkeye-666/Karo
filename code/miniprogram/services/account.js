const { PATHS, fill } = require('./api')
const { request } = require('./request')
const { questionnaire, devices, deviceRevoke } = PATHS.account
module.exports = {
  submit: answers => request(questionnaire.method, questionnaire.path, { answers }),
  revoke: id => request(deviceRevoke.method, fill(deviceRevoke.path, { id })),
  devices: () => request(devices.method, devices.path)
}
