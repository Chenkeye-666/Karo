const { PATHS } = require('./api')
const { request } = require('./request')
const { questionnaire, devices } = PATHS.account
module.exports = {
  submit: answers => request(questionnaire.method, questionnaire.path, { answers }),
  devices: () => request(devices.method, devices.path)
}
