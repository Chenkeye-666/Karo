# Karo API 契约（/api/v1 · 唯一真源 · 53 端点）

> `account`（8 端点）、`timer`（9 端点）、`twin`（5 端点，3 后续）与 `brain`（7 端点，2 后续）共 29 个端点已实现，其余返回 501；message 含「负责人 / Sprint / 功能号 / 规格书章节」。

## 通用约定
- 必带 `X-Client-Timezone`（缺失/非法 400）；普通 JSON 成功 `{data,meta}`，失败 `{error,meta}`；除 otp/send、login 外均需 `Authorization: Bearer`。
- userId 只从 JWT 取；资源越权或不存在 404；标「后续」的接口本期不实现。
- **微信 PATCH 转发适配**：小程序端对 `PATCH` 接口发同路径 `POST` + `X-HTTP-Method-Override: PATCH`，后端 Flask WSGI 白名单中间件自动改写为 `PATCH`（覆盖 `/account/me`、`/timer/sessions/{id}`、`/solve/wrongs/{id}`、`/palace/items/{id}` 等）；原生 `PATCH` 照常可用。
- **统一 NDJSON 流式约定**（`POST /twin/messages`、`POST /solve/sessions` 共用 `app/common/streaming.py`）：
  - 请求头带 `Content-Type: application/json`、`Accept: application/x-ndjson`；
  - 成功响应头：`Content-Type: application/x-ndjson; charset=utf-8`、`Cache-Control: no-cache`、`X-Accel-Buffering: no`；
  - UTF-8 每行一条完整 JSON（`\n` 结尾）：增量发 `{"type":"delta","text":"新增文字"}`；服务端落库成功后发且仅发一次 `{"type":"done","data":{...}}`；
  - 失败约定：首行发出前报错返回标准 HTTP 4xx/5xx + 普通错误 JSON `{error,meta}`；流开始后报错发一行 `{"error":{"code":"STREAM_INTERRUPTED","message":"生成中断，请重试"}}` 后关闭；缺少 `done` 按失败处理，服务端不落库、前端保留输入可手动重试。

## account 账号与画像（8 · B · W1-W2）
- ★ ACC-01 POST /account/otp/send — 发送验证码（Sprint W1 / 规格书 §1 ACC-01）
- ★ ACC-01 POST /account/login — 登录 / 自动建档（Sprint W1 / 规格书 §1 ACC-01）
- ★ ACC-03 GET /account/me — 我的账号资料（Sprint W1 / 规格书 §1 ACC-03）
- ★ ACC-03 PATCH /account/me — 修改资料（Sprint W1 / 规格书 §1 ACC-03）
- ★ ACC-06 GET /account/profile — 画像标签 + 隐私开关（Sprint W2 / 规格书 §1 ACC-06）
- ★ ACC-06 PUT /account/privacy — 更新隐私偏好（Sprint W2 / 规格书 §1 ACC-06）
- ACC-04 POST /account/questionnaire — 提交 / 重测 25 题问卷（Sprint W2 / 规格书 §1 ACC-04）
- ACC-07 GET /account/devices — 登录设备列表（Sprint W2 / 规格书 §1 ACC-07）

## timer 专注时钟（9 · C · W1-W2）
- ★ TMR-01 POST /timer/sessions — 开始专注（Sprint W1 / 规格书 §2 TMR-01）
- ★ TMR-01 PATCH /timer/sessions/{id} — 暂停 / 继续 / 心跳（Sprint W1 / 规格书 §2 TMR-01）
- ★ TMR-07 POST /timer/sessions/{id}/complete — 完成专注（结算 + 连签，幂等）（Sprint W1 / 规格书 §2 TMR-07）
- ★ TMR-01 POST /timer/sessions/{id}/abort — 放弃本次专注（Sprint W1 / 规格书 §2 TMR-01）
- ★ TMR-08 GET /timer/sessions/active — 进行中会话（重启恢复）（Sprint W1 / 规格书 §2 TMR-08）
- ★ TMR-08 GET /timer/sessions — 专注历史（Sprint W1 / 规格书 §2 TMR-08）
- ★ TMR-08 GET /timer/stats — 今日 / 本周统计（Sprint W1 / 规格书 §2 TMR-08）
- TMR-05 POST /timer/sessions/{id}/interrupt — 中断上报（Sprint W2 / 规格书 §2 TMR-05）
- TMR-08 GET /timer/stats/month — 月度统计（Sprint W2 / 规格书 §2 TMR-08）

## twin 数字孪生（学伴）（8 · B · W3-W4）
- ★ TWN-02 POST /twin/config — 形象选择（Sprint W3 / 规格书 §3 TWN-02）
- ★ TWN-07 GET /twin/profile — 亲密度 / 学伴资料（Sprint W3 / 规格书 §3 TWN-07）
- ★ TWN-08 GET /twin/messages — 历史会话（Sprint W3 / 规格书 §3 TWN-08）
- ★ TWN-03 POST /twin/messages — 流式对话（Sprint W3 / 规格书 §3 TWN-03）
- TWN-04 POST /twin/memory/search — 长期记忆检索（Sprint 后续 / 规格书 后续版本）
- TWN-06 GET /twin/proactive — 主动消息列表（Sprint 后续 / 规格书 后续版本）
- TWN-07 POST /twin/intimacy — 亲密度事件上报（Sprint W3 / 规格书 §3 TWN-07）
- TWN-05 GET /twin/mood — 当前情绪状态（Sprint 后续 / 规格书 §3 TWN-05）

## brain 智脑（学习大脑）（9 · B · W4）
- ★ BRN-01 POST /brain/files — 上传并解析文件（Sprint W4 / 规格书 §4 BRN-01）
- ★ BRN-05 GET /brain/files — 文件列表 / 搜索筛选（Sprint W4 / 规格书 §4 BRN-05）
- ★ BRN-01 GET /brain/files/{id} — 文件详情与切片（Sprint W4 / 规格书 §4 BRN-01）
- ★ BRN-02 POST /brain/notes — 写 Markdown 笔记（Sprint W4 / 规格书 §4 BRN-02）
- ★ BRN-02 GET /brain/notes/{id} — 笔记详情（Sprint W4 / 规格书 §4 BRN-02）
- BRN-06 PATCH /brain/notes/{id} — 编辑笔记 / 自动草稿（Sprint 后续 / 规格书 后续版本）
- BRN-03 POST /brain/diaries — 写学习日记（Sprint W4 / 规格书 §4 BRN-03）
- BRN-03 GET /brain/diaries — 日记时间线（Sprint W4 / 规格书 §4 BRN-03）
- ★ BRN-04 POST /brain/chat — 带引用的资料问答（Sprint 后续 / 规格书 后续版本）

## solve AI解题室（10 · C · W3-W4）
- SLV-01 POST /solve/ocr — 拍照 OCR 识题（Sprint W3 / 规格书 §5 SLV-01）
- ★ SLV-03 POST /solve/sessions — 提交求解（流式）（Sprint W3 / 规格书 §5 SLV-03）
- ★ SLV-03 GET /solve/sessions/{id} — 解题结果（Sprint W3 / 规格书 §5 SLV-03）
- SLV-06 GET /solve/sessions — 解题历史（Sprint 后续 / 规格书 后续版本）
- ★ SLV-04 POST /solve/wrongs — 一键收入错题本（Sprint W3 / 规格书 §5 SLV-04）
- ★ SLV-05 GET /solve/wrongs — 错题筛选 / 重做（Sprint W3 / 规格书 §5 SLV-05）
- SLV-05 PATCH /solve/wrongs/{id} — 补错因 / 标记掌握（Sprint W3 / 规格书 §5 SLV-05）
- SLV-05 DELETE /solve/wrongs/{id} — 删除错题（Sprint W3 / 规格书 §5 SLV-05）
- SLV-07 POST /solve/hints — 引导式分步求解（Sprint 后续 / 规格书 后续版本）
- SLV-08 POST /solve/variants — 变式题推荐（Sprint 后续 / 规格书 后续版本）

## palace 记忆宫殿（9 · C · W4）
- ★ PLS-01 GET /palace/room — 房间初始化 / 读取（Sprint W4 / 规格书 §6 PLS-01）
- ★ PLS-02 POST /palace/items — 摆放物品（Sprint W4 / 规格书 §6 PLS-02）
- ★ PLS-05 PATCH /palace/items/{id} — 移动 / 重命名物品（Sprint W4 / 规格书 §6 PLS-05）
- PLS-05 DELETE /palace/items/{id} — 删除物品（Sprint W4 / 规格书 §6 PLS-05）
- ★ PLS-03 POST /palace/items/{id}/link — 链接文件 / 笔记 / 错题（Sprint W4 / 规格书 §6 PLS-03）
- ★ PLS-04 POST /palace/items/{id}/review — 点击复习并记录（Sprint W4 / 规格书 §6 PLS-04）
- PLS-05 GET /palace/items — 物品管理列表（Sprint W4 / 规格书 §6 PLS-05）
- PLS-06 GET /palace/rewards — 奖励物品列表（Sprint 后续 / 规格书 后续版本）
- PLS-07 PATCH /palace/room — 主题切换（Sprint 后续 / 规格书 后续版本）

## W3 联调协议补充（2026-12-10 三方确认）
- **计时中断（`TMR-05`）**：`POST /timer/sessions/{id}/interrupt` 入参 `{"count": 1}`（范围 1–99，默认 1，本期固定传 1），前端节流、后端直接累加 `interrupt_count`，返回标准成功信封。
- **学伴（`TWN-02/03/05/07/08`）**：
  - `avatar_id` 统一 `"a1" | "a2" | "a3"`；未选形象时 `GET /twin/profile` 默认返回 `{"avatar_id": "a1", "intimacy": 0}`；
  - `GET /twin/messages` 按 `id` 倒序返回 `{items, next_before_id}`（无历史 `items: []`，无下一页 `next_before_id: null`）；
  - `POST /twin/messages` 流结束发 `done.data.{user_message, message}`，两条均含数值 `id`、`role`、`content`、UTC `created_at`；仅流生成完整后同一事务落双消息，断流不落库；
  - 亲密度统一由前端在对话成功后调用 `POST /twin/intimacy` 计分，`/twin/messages` 内部不重复累加。
- **解题（`SLV-01~05`）**：
  - `POST /solve/ocr`（multipart `file <= 10MB`）回 `{question_text, image_url?, uncertain_segments: string[]}`（无存疑片段返回 `[]`，不用 `null`）；
  - `POST /solve/sessions` 流结束发 `{"type":"done","data":{"session_id": <正整数>}}`，发出时同用户即可 `GET /solve/sessions/{id}`；
  - `GET /solve/sessions/{id}` 回 `{solution_steps: string[], final_answer: string, knowledge_tags: string[], needs_review: boolean}`；
  - `POST /solve/wrongs` 重复收录返回 `409 WRONG_DUPLICATE`；`GET /solve/wrongs` 回 `{items: [{id, question_text, subject_tag, wrong_reason, review_status}]}`；`PATCH /solve/wrongs/{id}` 状态枚举 `new / reviewed / mastered`；`DELETE /solve/wrongs/{id}` 固定返回 `{"data": {}, "meta": {...}}`（非空响应体）。

- **智脑（`BRN-01/02/03/05`）**：
  - `POST /brain/files`（multipart `file <= 20MB`，白名单 `pdf/png/jpg/jpeg/doc/docx/txt`，可选 `subject_tag`）：超限 `413 FILE_TOO_LARGE`，同用户同 hash 重复 `409 FILE_DUPLICATE`（`parse_status=failed` 允许重传重试），后台解析生成 `summary` 与 `brain_chunk`；
  - `GET /brain/files`（`keyword/file_type/subject_tag/page`）回 `{items, total, page}`；`GET /brain/files/{id}` 回文件详情 + `chunks: [{seq, content}]`；
  - `POST /brain/notes`（`title <= 128`、`content_md <= 20000`、`tags?: string[]`）回完整笔记；`GET /brain/notes/{id}` 仅本人可见；
  - `POST /brain/diaries`（`entry_date`、`mood <= 16`、`content <= 2000`，同日可多篇）；`GET /brain/diaries`（`start_date/end_date/page`）按 `entry_date DESC, id DESC` 回 `{items, total, page}`；
  - 跨模块只读归属校验：`brain/service.py` 暴露 `get_linkable_resource(user_id, resource_type, resource_id)` 返回纯 dict，供 `palace` `PLS-03/04` 调用。

## 错误码

| HTTP | code | 产生层 | 说明 |
|---|---|---|---|
| 400 | TIMEZONE_REQUIRED / TIMEZONE_INVALID | 框架 | 时区头缺失 / 非法 |
| 400 | OTP_INVALID | 业务 | 验证码错误或过期 |
| 401 | UNAUTHORIZED | 框架 | 未登录或 token 无效 |
| 404 | NOT_FOUND | 业务 | 资源不存在或不属于本人 |
| 409 | SESSION_ACTIVE / SESSION_STATE_INVALID | 业务 | 计时状态冲突 |
| 409 | WRONG_DUPLICATE | 业务 | 题目已在错题本（重复收录） |
| 409 | FILE_DUPLICATE | 业务 | 智脑同内容文件重复上传（hash 去重） |
| 413 | FILE_TOO_LARGE | 业务 | 上传文件超过大小上限 |
| 422 | VALIDATION_ERROR | 框架 | 入参校验失败 |
| 429 | OTP_TOO_FREQUENT | 业务 | 60 秒内重复发送验证码 |
| 429 | AI_QUOTA_EXCEEDED | 公共 AI 层 | 单用户每日 AI 调用次数超限 |
| 429 | TOO_MANY_REQUESTS | 网关 | 全局限流（业务代码不用） |
| 500 | INTERNAL_ERROR | 框架 | 未捕获异常 |
| 501 | NOT_IMPLEMENTED | 框架 | 接口未实现 |
| 200(流内) / 502 | STREAM_INTERRUPTED | 公共流层 | NDJSON 流式输出中途失败或上游中断 |

规则：一个 code 只有一种含义；业务码统一 `领域_原因`（OTP_/SESSION_/…）；新增错误码先登记本表再写代码。
