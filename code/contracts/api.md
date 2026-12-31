# Karo API 契约（/api/v1 · 唯一真源 · 76 端点 · V1.0 基线冻结）

> `account`（14 已实现）、`timer`（9 已实现）、`twin`（10 已实现）、`brain`（16 已实现）、`solve`（10 已实现）、`palace`（9 已实现）与 `los`（3 已实现，5 后续 V1.0）共 **76** 个契约端点（**71 已实现 / 5 V1.0 501 占位**）；message 含「负责人 / Sprint / 功能号 / 规格书章节」。

## 通用约定
- 必带 `X-Client-Timezone`（缺失/非法 400）；普通 JSON 成功 `{data,meta}`，失败 `{error,meta}`；除 otp/send、login、wechat/login 外均需 `Authorization: Bearer`。
- userId 只从 JWT 取；资源越权或不存在 404；标「后续」的接口在未切换实现前按契约返回 501。
- **通用探针**：`GET /healthz` 位于 `/api/v1/` 之外，不要求 `X-Client-Timezone` 与 JWT，返回 `200 {"data": {"status": "ok"}, "meta": {...}}`（仅运维探活，不计入 76 个业务契约端点）。
- **微信 PATCH 转发适配**：小程序端对 `PATCH` 接口发同路径 `POST` + `X-HTTP-Method-Override: PATCH`，后端 Flask WSGI 白名单中间件自动改写为 `PATCH`（覆盖 `/account/me`、`/timer/sessions/{id}`、`/solve/wrongs/{id}`、`/palace/items/{id}` 等）；原生 `PATCH` 照常可用。
- **统一 NDJSON 流式约定**（`POST /twin/messages`、`POST /solve/sessions` 共用 `app/common/streaming.py`）：
  - 请求头带 `Content-Type: application/json`、`Accept: application/x-ndjson`；
  - 成功响应头：`Content-Type: application/x-ndjson; charset=utf-8`、`Cache-Control: no-cache`、`X-Accel-Buffering: no`；
  - UTF-8 每行一条完整 JSON（`\n` 结尾）：增量发 `{"type":"delta","text":"新增文字"}`；服务端落库成功后发且仅发一次 `{"type":"done","data":{...}}`；
  - 失败约定：首行发出前报错返回标准 HTTP 4xx/5xx + 普通错误 JSON `{error,meta}`；流开始后报错发一行 `{"error":{"code":"STREAM_INTERRUPTED","message":"生成中断，请重试"}}` 后关闭；缺少 `done` 按失败处理，服务端不落库、前端保留输入可手动重试。

## account 账号与画像（14 · B · W1-W2 / V0.2 / V0.3）
- ★ ACC-01 POST /account/otp/send — 发送验证码（Sprint W1 / 规格书 §1 ACC-01）
- ★ ACC-01 POST /account/login — 登录 / 自动建档（Sprint W1 / 规格书 §1 ACC-01）
- ★ ACC-02 POST /account/wechat/login — 微信快捷登录（Sprint W5 / 规格书 §1 ACC-02）
- ★ ACC-03 GET /account/me — 我的账号资料（Sprint W1 / 规格书 §1 ACC-03）
- ★ ACC-03 PATCH /account/me — 修改资料（Sprint W1 / 规格书 §1 ACC-03）
- ★ ACC-06 GET /account/profile — 画像标签 + 隐私开关（Sprint W2 / 规格书 §1 ACC-06）
- ★ ACC-06 PUT /account/privacy — 更新隐私偏好（Sprint W2 / 规格书 §1 ACC-06）
- ACC-04 POST /account/questionnaire — 提交 / 重测 25 题问卷（Sprint W2 / 规格书 §1 ACC-04）
- ACC-07 GET /account/devices — 登录设备列表（Sprint W2 / 规格书 §1 ACC-07）
- ACC-07 DELETE /account/devices/{id} — 下线指定登录设备（Sprint W5 / 规格书 §1 ACC-07）
- ACC-08 POST /account/data-export — 发起个人学习数据导出申请（Sprint V0.3 / 规格书 §1 ACC-08）
- ACC-08 GET /account/data-requests — 查看数据导出与注销申请状态（Sprint V0.3 / 规格书 §1 ACC-08）
- ACC-08 POST /account/delete-request — 发起 7 天冷静期账号注销申请（Sprint V0.3 / 规格书 §1 ACC-08）
- ACC-08 POST /account/delete-request/cancel — 冷静期内撤回账号注销申请（Sprint V0.3 / 规格书 §1 ACC-08）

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

## twin 数字孪生（学伴）（10 · B · W3-W4 / V0.3）
- ★ TWN-02 POST /twin/config — 形象选择（Sprint W3 / 规格书 §3 TWN-02）
- ★ TWN-07 GET /twin/profile — 亲密度 / 学伴资料（Sprint W3 / 规格书 §3 TWN-07）
- ★ TWN-08 GET /twin/messages — 历史会话（Sprint W3 / 规格书 §3 TWN-08）
- ★ TWN-03 POST /twin/messages — 流式对话（Sprint W3 / 规格书 §3 TWN-03）
- TWN-04 POST /twin/memory/search — 长期记忆检索（Sprint V0.3 / 规格书 §3 TWN-04）
- TWN-04 GET /twin/memories — 长期记忆分页列表（Sprint V0.3 / 规格书 §3 TWN-04）
- TWN-04 DELETE /twin/memories/{id} — 手动删除单条长期记忆（Sprint V0.3 / 规格书 §3 TWN-04）
- TWN-06 GET /twin/proactive — 主动消息列表（Sprint V0.3 / 规格书 §3 TWN-06）
- TWN-07 POST /twin/intimacy — 亲密度事件上报（Sprint W3 / 规格书 §3 TWN-07）
- TWN-05 GET /twin/mood — 当前情绪状态（Sprint W7 / 规格书 §3 TWN-05）

## brain 智脑（学习大脑）（16 · B · W4 / V0.2 / V0.3）
- ★ BRN-01 POST /brain/files — 上传并解析文件（Sprint W4 / 规格书 §4 BRN-01）
- ★ BRN-05 GET /brain/files — 文件列表 / 搜索筛选（Sprint W4 / 规格书 §4 BRN-05）
- ★ BRN-01 GET /brain/files/{id} — 文件详情与切片（Sprint W4 / 规格书 §4 BRN-01）
- BRN-06 DELETE /brain/files/{id} — 删除文件（软删与宫殿解绑）（Sprint W7 / 规格书 §4 BRN-06）
- ★ BRN-02 POST /brain/notes — 写 Markdown 笔记（Sprint W4 / 规格书 §4 BRN-02）
- BRN-02 GET /brain/notes — 笔记列表 / 搜索筛选（Sprint W7 / 规格书 §4 BRN-02）
- ★ BRN-02 GET /brain/notes/{id} — 笔记详情（Sprint W4 / 规格书 §4 BRN-02）
- BRN-06 PATCH /brain/notes/{id} — 编辑笔记 / 自动草稿（Sprint W7 / 规格书 §4 BRN-06）
- BRN-06 DELETE /brain/notes/{id} — 删除笔记（软删与宫殿解绑）（Sprint W7 / 规格书 §4 BRN-06）
- BRN-03 POST /brain/diaries — 写学习日记（Sprint W4 / 规格书 §4 BRN-03）
- BRN-03 GET /brain/diaries — 日记时间线（Sprint W4 / 规格书 §4 BRN-03）
- BRN-04 POST /brain/chat — 带引用的资料问答（Sprint W6 / 规格书 §4 BRN-04）
- BRN-08 POST /brain/flashcards — 创建 SM-2 复习闪卡（Sprint V0.3 / 规格书 §4 BRN-08）
- BRN-08 GET /brain/flashcards — 闪卡列表与今日待复习队列（Sprint V0.3 / 规格书 §4 BRN-08）
- BRN-08 POST /brain/flashcards/{id}/review — 提交 SM-2 闪卡复习评分（Sprint V0.3 / 规格书 §4 BRN-08）
- BRN-08 DELETE /brain/flashcards/{id} — 删除复习闪卡（Sprint V0.3 / 规格书 §4 BRN-08）

## solve AI解题室（10 · C · W3-W4）
- SLV-01 POST /solve/ocr — 拍照 OCR 识题（Sprint W3 / 规格书 §5 SLV-01）
- ★ SLV-03 POST /solve/sessions — 提交求解（流式）（Sprint W3 / 规格书 §5 SLV-03）
- ★ SLV-03 GET /solve/sessions/{id} — 解题结果（Sprint W3 / 规格书 §5 SLV-03）
- SLV-06 GET /solve/sessions — 解题历史（Sprint W5 / 规格书 §5 SLV-06）
- ★ SLV-04 POST /solve/wrongs — 一键收入错题本（Sprint W3 / 规格书 §5 SLV-04）
- ★ SLV-05 GET /solve/wrongs — 错题筛选 / 重做（Sprint W3 / 规格书 §5 SLV-05）
- SLV-05 PATCH /solve/wrongs/{id} — 补错因 / 标记掌握（Sprint W3 / 规格书 §5 SLV-05）
- SLV-05 DELETE /solve/wrongs/{id} — 删除错题（Sprint W3 / 规格书 §5 SLV-05）
- SLV-07 POST /solve/hints — 引导式分步求解（Sprint W6 / 规格书 §5 SLV-07）
- SLV-08 POST /solve/variants — 变式题推荐（Sprint V0.3 / 规格书 §5 SLV-08）

## palace 记忆宫殿（9 · C · W4）
- ★ PLS-01 GET /palace/room — 房间初始化 / 读取（Sprint W4 / 规格书 §6 PLS-01）
- ★ PLS-02 POST /palace/items — 摆放物品（Sprint W4 / 规格书 §6 PLS-02）
- ★ PLS-05 PATCH /palace/items/{id} — 移动 / 重命名物品（Sprint W4 / 规格书 §6 PLS-05）
- PLS-05 DELETE /palace/items/{id} — 删除物品（Sprint W4 / 规格书 §6 PLS-05）
- ★ PLS-03 POST /palace/items/{id}/link — 链接文件 / 笔记 / 错题（Sprint W4 / 规格书 §6 PLS-03）
- ★ PLS-04 POST /palace/items/{id}/review — 点击复习并记录（Sprint W4 / 规格书 §6 PLS-04）
- PLS-05 GET /palace/items — 物品管理列表（Sprint W4 / 规格书 §6 PLS-05）
- PLS-06 GET /palace/rewards — 奖励物品列表（Sprint W7 / 规格书 §6 PLS-06）
- PLS-07 PATCH /palace/room — 主题切换（Sprint W7 / 规格书 §6 PLS-07）

## los 总智能体 Learning OS（8 · B · V0.3 轻量同库 + V1.0 决策闭环）
- LOS-01 POST /los/events — 幂等接入学习领域事件（Sprint V0.3 / 规格书 §7 LOS-01）
- LOS-02 GET /los/profile — 读取统一学情画像投影（Sprint V0.3 / 规格书 §7 LOS-02）
- LOS-02 POST /los/profile/rebuild — 基于事件流重放重建学情画像（Sprint V0.3 / 规格书 §7 LOS-02）
- LOS-03 GET /los/rules — 查看学习决策规则字典（Sprint 后续 / 规格书 §7 LOS-03 · V1.0）
- LOS-04 POST /los/decisions/evaluate — 触发轻量决策评估与建议生成（Sprint 后续 / 规格书 §7 LOS-04 · V1.0）
- LOS-05 GET /los/signals — 查询本人待消费与历史决策信号（Sprint 后续 / 规格书 §7 LOS-05 · V1.0）
- LOS-06 POST /los/signals/{id}/feedback — 提交决策信号采纳/忽略/完成反馈（Sprint 后续 / 规格书 §7 LOS-06 · V1.0）
- LOS-06 GET /los/stats — 查看信号采纳率与闭环效果统计（Sprint 后续 / 规格书 §7 LOS-06 · V1.0）

## W3 联调协议补充（2026-12-10 三方确认）
- **计时中断（`TMR-05`）**：`POST /timer/sessions/{id}/interrupt` 入参 `{"count": 1}`（范围 1–99，默认 1，本期固定传 1），前端节流、后端直接累加 `interrupt_count`，返回标准成功信封。
- **学伴（`TWN-02/03/05/07/08`）**：
  - `avatar_id` 统一 `"a1" | "a2" | "a3"`；未选形象时 `GET /twin/profile` 默认返回 `{"avatar_id": "a1", "intimacy": 0}`；
  - `GET /twin/messages` 按 `id` 倒序返回 `{items, next_before_id}`（无历史 `items: []`，无下一页 `next_before_id: null`）；
  - `POST /twin/messages` 流结束发 `done.data.{user_message, message}`，两条均含数值 `id`、`role`、`content`、UTC `created_at`；仅流生成完整后同一事务落双消息，断流不落库；
  - 亲密度统一由前端在对话成功后调用 `POST /twin/intimacy` 计分，`/twin/messages` 内部不重复累加。
- **解题（`SLV-01~05`）**：
  - `POST /solve/ocr`（multipart `file <= 10MB`，格式 `png/jpg/jpeg`，可选 `subject_tag`）：不写 `solve_session`，回 `{question_text, image_url?, uncertain_segments: string[]}`（无存疑片段返回 `[]`，不用 `null`）；超限返回 `413 FILE_TOO_LARGE`；
  - `POST /solve/sessions`（流式 NDJSON，与 `TWN-03` 同口径）：`delta.text` 输出用户可读的解题文本；仅在流生成完整后解析结构化结果并单事务落库 `solve_session(status='solved')`，落库成功后发且仅发一次 `{"type":"done","data":{"session_id": <正整数>}}`；流中断发 `STREAM_INTERRUPTED` 且**不落库**（不留孤儿 `solving`/`failed` 记录）；
  - `GET /solve/sessions/{id}` 回 `{id, subject_tag, source, question_text, image_url, solution_steps: string[], final_answer: string, knowledge_tags: string[], needs_review: boolean, created_at}`（`needs_review` 必为布尔值）；
  - `POST /solve/wrongs` 按 `(user_id, question_hash)` 唯一约束去重，重复收录返回 `409 WRONG_DUPLICATE`；`GET /solve/wrongs`（可选 `subject_tag?`/`review_status?`/`page?`（默认 1）/`page_size?`（默认 20，1–50），空串视为不筛）回 `{items: [{id, session_id, question_text, subject_tag, answer, knowledge_tags, wrong_reason, review_status, reviewed_at, created_at}], total, page}`（`items` 元素形状与旧版完全一致，旧调用不传 `page/page_size` 时仍兼容；`total` 为当前筛选条件下总数，`page` 为当前页码）；`PATCH /solve/wrongs/{id}` 至少传一项（允许 `wrong_reason: ""` 清空错因），`review_status` 枚举 `new / reviewed / mastered`；`DELETE /solve/wrongs/{id}` 固定返回 `200 {"data": {}, "meta": {...}}`（非空响应体，绝不返回 204）；
  - 跨模块只读归属校验：`solve/service.py` 暴露 `get_linkable_resource(user_id, resource_type, resource_id)`（支持 `resource_type="wrong"`），仅返回纯 dict `{id, type: "wrong", title, content}` 或 `None`，供 `palace` `PLS-03/04` 调用，严禁跨模块 JOIN。
  - `POST /solve/hints`（`SLV-07`）：两态入参——首次 `{question_text, subject_tag?, level: 1|2|3}`（后端建 `status='hinting'` 草稿会话）；后续 `{session_id, level: 1|2|3}`（读缓存）；`session_id` 与 `question_text` 都缺 422；回包 `{session_id, level, hint, total_levels: 3}`，不返回全解字段；首次生成三层并缓存进草稿，后续按层读缓存不重复扣 llm 配额，前两层不泄底答案；`hinting` 草稿不进历史列表、不可读详情、不可收入错题本；完整解答走 `POST /solve/sessions` 流式。

## W4 联调协议补充（2026-12-13 冻结：智脑 & 记忆宫殿）
- **智脑（`BRN-01/02/03/05`）**：
  - `POST /brain/files`（multipart `file <= 20MB`，白名单 `pdf/png/jpg/jpeg/doc/docx/txt`，可选 `subject_tag`、`filename`（小程序透传原始文件名 `selected.name`，≤128 字））：超限 `413 FILE_TOO_LARGE`，同用户同 hash 重复 `409 FILE_DUPLICATE`（`parse_status=failed` 或超时卡死 `parsing` 允许重传重试），后台解析生成 `summary` 与 `brain_chunk`；
  - `GET /brain/files`（`keyword/file_type/subject_tag/page/page_size`）回 `{items, total, page}`；`GET /brain/files/{id}` 回文件详情 + `chunks: [{seq, content}]`；
  - `POST /brain/notes`（`title <= 128`、`content_md <= 20000`、`tags?: string[]`）回完整笔记；`GET /brain/notes/{id}` 仅本人可见；
  - `POST /brain/diaries`（`entry_date`、`mood <= 16`、`content <= 2000`，同日可多篇）；`GET /brain/diaries`（`start_date/end_date/page/page_size`）按 `entry_date DESC, id DESC` 回 `{items, total, page}`；
  - 跨模块只读归属校验：`brain/service.py` 暴露 `get_linkable_resource(user_id, resource_type, resource_id)` 返回纯 dict `{id, type, title, content, parse_status?}` 或 `None`，供 `palace` `PLS-03/04` 调用。
- **记忆宫殿（`PLS-01~05`）**：
  - `GET /palace/room`：首次访问自动初始化默认房间（`theme='library'`、`grid_w=10`、`grid_h=10`）及 2 件默认物品（`uk_room_user` 并发安全），回 `{room: {id, theme, grid_w, grid_h}, items: [PalaceItem]}`；
  - `PalaceItem` 字段：`{id, room_id, item_type, skin_id, grid_x, grid_y, z_index, link_type, link_id, name, is_reward, review_count, last_review_at}`；
  - `POST /palace/items`（`201`）：入参 `{item_type, grid_x, grid_y, skin_id?, z_index?, name?}`，校验 `0 <= grid_x < room.grid_w` 且 `0 <= grid_y < room.grid_h`；房间物品上限 20 件（超限 `409 PALACE_SLOT_LIMIT`）；目标格已被占用时按曼哈顿距离最小（同距优先 `grid_y` 更小、再 `grid_x` 更小）自动避让至最近空位，回新物品对象；
  - `GET /palace/items`：回 `{items: [PalaceItem]}`；
  - `PATCH /palace/items/{id}`：入参至少传 `name`（去空白 1–64 字）或成对 `{grid_x, grid_y}`（房间边界内）；目标格已被其他物品占用时返回 `409 PALACE_SLOT_OCCUPIED`；回更新后的 `PalaceItem`；
  - `DELETE /palace/items/{id}`：奖励物品（`is_reward=true`）禁止删除并返回 `409 PALACE_REWARD_LOCKED`；删除物品不删关联的源资料/笔记/错题；固定返回 `200 {"data": {}, "meta": {...}}`（非空响应体，绝不返回 204）；
  - `POST /palace/items/{id}/link`：入参 `{link_type: "file"|"note"|"wrong"|"none", link_id: 正整数}`（`link_type="none"` 时 `link_id` 必须为 `null`，为显式解绑：跳过归属校验直接回置未关联状态）；通过 `brain/service.py:get_linkable_resource` 或 `solve/service.py:get_linkable_resource` 校验本人归属（严禁跨模块 JOIN），资源不存在或越权返回 `404 NOT_FOUND`，若关联文件 `parse_status == "failed"` 返回 `409 PALACE_LINK_UNAVAILABLE`；绑定成功更新 `link_type`/`link_id`（仅当原 `name` 为空时用资源标题补齐），回更新后的 `PalaceItem`；
  - `POST /palace/items/{id}/review`：未绑定资源（`link_type == "none"` 或 `link_id is None`）返回 `409 PALACE_ITEM_UNLINKED`；关联资源已被删返回 `404 NOT_FOUND`；解析失败返回 `409 PALACE_LINK_UNAVAILABLE`；原子累加 `review_count += 1` 并更新 `last_review_at`，回 `{item_id, title, content, review_count, last_review_at}`。

## V0.2 联调协议冻结（2026-12-20 基线）
- **全站统一科目标签字典（`timer` / `solve` / `brain` 共用 `app/common/subjects.py`）**：
  - 9 个标准一级科目：`["未分类", "数学", "英语", "政治", "专业课", "物理", "化学", "编程", "其他"]`；
  - 写入侧：先 `strip()`，历史值 `"高数"` 自动映射为 `"数学"`，其余不在 9 科列表内或为空/缺失的入参统一静默降级为 `"未分类"`（不报 422）；
  - 查询筛选侧：空串/空白视为不筛选；`"高数"` 自动映射为 `"数学"`；未知筛选值原样透传（绝不降级为 `"未分类"`，避免误捞出未分类数据）；
  - `brain_note.tags` 为自由标签数组，不受 9 科一级科目枚举限制。
- **账号与微信登录（`ACC-02` / `ACC-07`）**：
  - `POST /account/wechat/login`（`ACC-02`，公开端点，个人主体小程序即可用）：前端调 `wx.login()` 获取临时 `code` 后提交 `{code, phone_code?, device_id?, platform?}`，后端调用微信 `jscode2session` 换取 `openid`（与可选 `unionid`），经 `user_oauth (provider='wechat', openid)` 查找或自动建档（`user_account.phone` 允许 `NULL`，响应 `user.phone` 仍保证为字符串 `""`），返回与 `/account/login` 完全一致的 `{access_token, is_new, user}`；微信上游校验失败/超时/未配置返回 `502 WECHAT_AUTH_FAILED`（绝不落库）；锁定/删除账号返回 `401 UNAUTHORIZED`；开发环境无 `WX_APPID`/`WX_APPSECRET` 时提供可控本地 mock，生产环境未配置密钥一律返回 `502 WECHAT_AUTH_FAILED`；
  - `DELETE /account/devices/{id}`（`ACC-07`）：将本人指定登录设备置 `revoked_at` 并吊销对应会话凭证，越权/不存在回 `404 NOT_FOUND`，成功固定回 `200 {"data": {}, "meta": {...}}`（绝不返回 204）。
- **智脑补齐与 RAG（`BRN-02` / `BRN-04` / `BRN-06`）**：
  - `GET /brain/notes`（`keyword/tag/page/page_size`）：按 `updated_at DESC, id DESC` 分页返回 `{items: [{id, title, summary, tags, version, updated_at}], total, page}`，取代前端本机 Storage 20 条上限；
  - `PATCH /brain/notes/{id}`（已在微信 PATCH 白名单内）：可选传 `title`/`content_md`/`tags` 与乐观锁 `version`；版本冲突返回 `409 NOTE_VERSION_CONFLICT`；
  - `DELETE /brain/files/{id}` 与 `DELETE /brain/notes/{id}`：软删本人记录、清理 `brain_chunk`（文件同步删存储对象并改写 hash 防重传 409），并调用 `palace/service.py` 公开函数自动解绑关联宫殿物品，成功固定回 `200 {"data": {}, "meta": {...}}`；
  - `POST /brain/chat`（`{question, scope?: "file"|"note"|"all"}`）：复用统一 NDJSON 流式协议，末帧 `done.data` 回 `{answer, citations: [{source_type, source_id, title, seq, snippet}]}`；零命中时不调大模型直接返回确定性提示与 `citations: []`。
- **学伴情绪、长期记忆与主动关怀（`TWN-04` / `TWN-05` / `TWN-06` / `TWN-07`）**：
  - `POST /twin/memory/search`（`{query, top_k?: 1..10}`）：基于本人对话沉淀的 `twin_memory` 执行 BM25+ 检索并返回 `{items: [{id, memory_type, content, score, source_message_id, created_at, updated_at}], personalized_enabled}`；零命中返回 `items: []` 不编造；关闭 `user_profile.personalized_rec` 后立即停用提炼、对话注入与检索；
  - `GET /twin/proactive`：懒评估生成学伴主动关怀并返回 `{items: [{id, scene, title, content, status, created_at}], push_enabled, suppressed_reason}`；严格遵守 `user_profile.push_enabled` 开关、客户端本地 `07:30–22:30` 夜间静默、自然日与滚动 24h 双重上限 2 条及同类 24h 冷却，低落情绪（`crushed`）仅安抚不催促；
  - `GET /twin/mood`：返回当前情绪与对应语气策略 `{emotion, label, mood_today, tone, tone_guidance, reduce_push, updated_at}`（未对话默认 `emotion="calm"`、`mood_today=""`；`mood_today` 按 `X-Client-Timezone` 自然日实时计算；`crushed` 时 `reduce_push=true`）；
  - `POST /twin/intimacy`：`event_type="daily_login"` 按客户端自然日单调递增幂等计分（同日重复或切回旧时区回退返回 `delta: 0` 且不重复累加）；`chat` / `proactive_click` 保持每次上报原子累加。
- **AI 解题室与记忆宫殿（`SLV-01/06/07` / `PLS-03/06/07`）**：
  - `POST /solve/ocr`（及 `BRN-01` 图片解析）：复用现有 OpenAI 兼容视觉大模型接口，走独立 `scope="ocr"` 日额度桶（`OCR_DAILY_QUOTA_PER_USER`，不挤占聊天/解题 `AI_DAILY_QUOTA_PER_USER`）；
  - `GET /solve/sessions`（`SLV-06`）：可选 `subject_tag?`/`page?`（默认 1）/`page_size?`（默认 20，1–50），按 `created_at DESC, id DESC` 分页回 `{items: [{id, subject_tag, source, question_text, image_url, needs_review, created_at}], total, page}`（列表为精简摘要，不含解题步骤/答案/知识点；详情读仍为全量 10 键）；
  - `GET /solve/wrongs`（`SLV-05`）：查询参数补 `page?`/`page_size?`（默认 1 / 20，1–50），回包在现有 `items` 基础上补 `total, page`，`items` 元素形状不变（旧调用不传分页完全兼容）；
  - `POST /palace/items/{id}/link` 扩展支持显式解绑：入参 `{"link_type": "none", "link_id": null}` 将物品重置为未关联状态；
  - `GET /palace/rewards`（`PLS-06`）：5 项奖励字典懒评估；回 `{items: [{achievement_code, name, item_type, skin_id, status, item_id, granted_at}]}`；`status` 为 `granted`（已发放）/ `pending_slot`（房间已满待补发）；`pending_slot` 元素 `item_id=null, granted_at=null`；未达成成就**不进 items**；奖励物品 `is_reward=true` 不可删；
  - `GET /palace/room`（`PLS-07`）同级补 `themes: [{id, name, unlocked, unlock_condition}]`（`library/forest/ocean`，`unlocked` 实时按指标算）；`PATCH /palace/room` 入参 `{theme}`，非法主题 422、未解锁 409 `PALACE_THEME_LOCKED`、成功回 `{room, themes}`；
  - `DELETE /solve/wrongs/{id}`（`SLV-05`）：删除事务内联动解绑关联宫殿物品（物品保留，`link_type=none、link_id=null`）。

## V0.3 全员契约冻结（2026-12-26 基线，覆盖 `backend-a` + `backend-b` + `frontend`）
- **学伴长期记忆管理（`TWN-04` · B）**：
  - `GET /twin/memories`（可选 `memory_type?: "weakness"|"goal"|"habit"|"emotion"`、`page?: 1..10000`、`page_size?: 1..50`）：按 `created_at DESC, id DESC` 分页回 `{items: [{id, memory_type, content, source_message_id, created_at, updated_at}], total, page, personalized_enabled}`（关闭 `personalized_rec` 后仍允许查看与清理旧记忆）；
  - `DELETE /twin/memories/{id}`：删除本人单条记忆，越权/不存在 404，成功固定回 `200 {"data": {}, "meta": {...}}`。
- **智脑 SM-2 复习闪卡（`BRN-08` · B）**：
  - `POST /brain/flashcards`（`201`）：入参 `{front: 1..500, back: 1..2000, source_type?: "manual"|"file"|"note"(默认 "manual"), source_id?: int|null, subject_tag?}`（`source_type="manual"` 时 `source_id` 必为 `null`，关联 `file`/`note` 时强校验本人归属与未软删状态，科目复用 9 科字典），回 `BrainFlashcard`；
  - `GET /brain/flashcards`（可选 `due_only?: bool`、`subject_tag?`、`page?`、`page_size?`）：回 `{items: [BrainFlashcard], total, due_count, page}`；`BrainFlashcard` 形状：`{id, source_type, source_id, subject_tag, front, back, ease_factor, interval_days, repetitions, due_at, last_review_at, created_at, updated_at}`；
  - `POST /brain/flashcards/{id}/review`：入参 `{quality: int(0..5)}`（拒绝布尔与小数），更新 SM-2 `ease_factor`（1.30–3.00）、`interval_days`（封顶 365 天）、`repetitions` 与 `due_at`，回更新后的 `BrainFlashcard`；
  - `DELETE /brain/flashcards/{id}`：软删本人闪卡，越权/不存在 404，成功固定回 `200 {}`。
- **个人数据导出与 7 天冷静期注销（`ACC-08` · B）**：
  - `POST /account/data-export`（`201`）：入参 `{format?: "json", include_modules?: ("account"|"timer"|"twin"|"brain"|"solve"|"palace")[]}`；生成只读可携带 JSON 导出快照 `{request, export_data: {format, generated_at, modules}}`（脱敏不暴露第三方 `openid`/`unionid`，DB `result_summary` 仅存聚合统计元信息，严禁触发跨模块写副作用）；
  - `GET /account/data-requests`（可选 `request_type?: "export"|"delete"`、`page?`、`page_size?`）：分页回 `{items: [{id, request_type, status, reason, scheduled_at, completed_at, cancelled_at, result_summary, created_at, updated_at}], total, page}`；
  - `POST /account/delete-request`（`201`）：入参 `{confirm_text: "确认注销", reason?: <=200}`，进入 7 天冷静期（`status="cooling_off"`，重复申请返回 `409 ACCOUNT_REQUEST_CONFLICT`，冷静期内仍允许导出与撤回）；
  - `POST /account/delete-request/cancel`（`200`）：入参 `{reason?: <=200}`，撤回生效中注销申请（无生效申请或冷静期已满返回 `409 ACCOUNT_REQUEST_CONFLICT`）；
  - **跨模块只读导出钩子契约（V0.3 已落地，均返回纯 dict 且严禁写库）**：
    - `timer/service.py:export_user_data(user_id)` → `{sessions: [...], checkins: [...], truncated: bool}`（不调 `settle_expired`）；
    - `palace/service.py:export_user_data(user_id)` → `{room: dict|None, items: [...], rewards: [...], truncated: bool}`（绝不调 `_ensure_room` 建房）；
    - `solve/service.py:export_user_data(user_id)` → `{sessions: [...], wrongs: [...], ocr_records: [...], truncated: bool}`（`sessions` 仅导 `status='solved'`，不含 `hinting` 草稿）。
- **LOS 总智能体轻量同库（`LOS-01`/`LOS-02` · B）**：
  - `POST /los/events`：入参 `{event_name, event_id, source_module: "account"|"timer"|"twin"|"brain"|"solve"|"palace", schema_version?: "v1", payload?: dict(不含 NaN/Infinity 且 <=8KB), occurred_at?: ISO8601}`（`event_name` 前缀须匹配 `source_module`），按 `(user_id, event_name, event_id)` 幂等落库，新事件回 `201 {recorded: true, duplicate: false, event}`，重复事件回 `200 {recorded: false, duplicate: true, event}`；
  - `GET /los/profile`：只读回 4 维统一学情画像 `{focus_summary, weakness_summary, emotion_summary, review_summary, last_event_id, rebuilt_at, updated_at}`（未建档或缺失维度显式 `{"status": "unknown"}`）；
  - `POST /los/profile/rebuild`：按本人最近 5,000 条事件流重放重建并返回最新画像投影，严禁反向写 6 个业务模块表。
- **AI 解题室变式题推荐（`SLV-08` · C · 已实装，PR #67）**：
  - `POST /solve/variants`：
    - 入参：`{wrong_id: int(1..MAX_INT64, 必填), count?: int(1..5, 默认 3), difficulty?: "same"|"easier"|"harder"(默认 "same")}`；
    - 鉴权与校验顺序：`ensure_active_user` → 查本人 `wrong_question(id=wrong_id, user_id=user_id)`（越权/不存在返回 `404 NOT_FOUND` 且**不扣 AI 配额**）→ 释放 DB 连接后复用 `ai_client.complete_chat(..., scope="llm")`（超额返回 `429 AI_QUOTA_EXCEEDED`）→ 严格解析 JSON 数组（正则提取 Markdown 围栏优先，失败再按首尾 `[...]` 兜底；空/格式错误/零有效题返回 `502 STREAM_INTERRUPTED` 且**不落脏数据**）；
    - 回包：`200 {"data": {"wrong_id": int, "subject_tag": str, "knowledge_tags": string[], "items": [{"question_text": str, "answer": str, "solution_steps": string[], "knowledge_tags": string[], "difficulty": "same"|"easier"|"harder"}]}, "meta": {...}}`（每道变式题 `question_text` 与 `answer` 必为非空字符串，`solution_steps`/`knowledge_tags` 必为去空白纯 `string[]` 而非 `null`，`subject_tag` 对齐全站 9 科字典保留 `"未分类"`；实时生成不落库）。

## V1.0 全员契约冻结（2026-12-31 基线，覆盖 `backend-a` + `backend-b` + `frontend`）
- **V0.3 技术债收口与生产加固（`backend-a` 已同步落地）**：
  - **`BRN-08` 闪卡评分条件写（向后兼容）**：`POST /brain/flashcards/{id}/review` 在原 `{quality: int(0..5)}` 基础上新增可选并发乐观锁字段 `{expected_repetitions?: int(>=0, 严格整数), expected_last_review_at?: ISO8601|null}`；省略时行为与旧版 100% 一致；显式传入 `expected_last_review_at: null` 断言该卡尚未复习过，传入 ISO8601 字符串按 `iso_utc` 秒级粒度与库内 `last_review_at` 严格比对；在 `FOR UPDATE` 行锁内校验不匹配时回滚并返回 `409 FLASHCARD_REVIEW_CONFLICT`；
  - **`ACC-08` 注销冷静期到期物理清理执行器**：新增 `app/modules/account/purge.py` 与 `scripts/purge_deleted_accounts.py`（支持 `--dry-run` 与 `--limit`），行锁复核 `status='cooling_off' AND scheduled_at <= now` 后按外键逆序清理本人全部 25 张业务/PII 表、脱敏 `user_account`（`phone=NULL`、`status='deleted'`）并标记 `data_subject_request.status='completed'`，仅在 DB 提交成功后物理清理 `uploads/` 文件；
  - **微信内容安全可插拔审核底座**：`app/common/content_safety.py` 接入 `wxa/msg_sec_check`（默认 `CONTENT_SAFETY_ENABLED=False`，生产上架开启 `CONTENT_SAFETY_ENABLED=True`，支持 `CONTENT_SAFETY_FAIL_OPEN`）。
- **LOS 决策闭环 5 端点（`LOS-03~07` · B · V1.0 骨架已建，当前 501 待实装，新建 3 表迁移 `030–032`）**：
  - **内置 5 条决策规则字典（`los_rule` 全局表）**：
    1. `crushed_care`（`target_module="twin"`, `signal_type="emotional_care"`, `priority=100`, `cooldown_hours=24`, `daily_limit=1`）：`emotion_summary.latest_emotion == "crushed"` 时仅发安抚关怀并**抑制当日全部催学信号**；
    2. `focus_high_interrupt`（`target_module="timer"`, `signal_type="focus_adjust"`, `priority=80`, `cooldown_hours=24`, `daily_limit=1`）：`total_sessions >= 2` 且中断率 `>= 0.5` 建议改用 15–20 分钟短专注；
    3. `weakness_subject_drill`（`target_module="solve"`, `signal_type="wrong_drill"`, `priority=70`, `cooldown_hours=24`, `daily_limit=1`）：`wrong_added > wrong_mastered` 且存在 `top_subjects` 推荐优先重做错题/变式练习；
    4. `flashcard_low_retention`（`target_module="brain"`, `signal_type="flashcard_review"`, `priority=65`, `cooldown_hours=24`, `daily_limit=1`）：`flashcards_reviewed >= 3` 且 `avg_quality < 3.0` 建议优先复习闪卡；
    5. `palace_review_nudge`（`target_module="palace"`, `signal_type="palace_review"`, `priority=50`, `cooldown_hours=24`, `daily_limit=1`）：已有学习事件但 `palace_reviews == 0` 时引导进入记忆宫殿复习。
  - `GET /los/rules`（`LOS-03`）：回 `{items: [{code, name, description, target_module, signal_type, condition_config, cooldown_hours, daily_limit, priority, enabled}]}`；
  - `POST /los/decisions/evaluate`（`LOS-04/07`）：入参 `{use_ai?: bool(默认 false), target_modules?: ("twin"|"timer"|"brain"|"solve"|"palace")[]}`；单用户每日总上限 3 条、单规则冷却与日上限、客户端本地夜间静默 `22:30–07:30` 禁止催学、`crushed` 抑制催学；`use_ai=true` 在规则筛选后释放 DB 连接调用 `complete_chat(scope="llm")` 润色，LLM 异常/超额自动降级纯规则 `source="rule"`（绝不 500、绝不反写 6 业务表）；回 `{generated: [LosSignal], active_signals: [LosSignal], suppressed_reasons: string[], fallback_to_rule: bool}`；
  - `GET /los/signals`（`LOS-05`）：可选 `{target_module?, status?: "pending"|"delivered"|"accepted"|"dismissed"|"completed"|"expired", active_only?: bool, page?: 1..10000, page_size?: 1..50}`，回 `{items: [LosSignal], total, pending_count, page}`；`LosSignal` 形状：`{id, rule_code, source: "rule"|"ai", target_module, signal_type, title, content, action_payload, evidence, priority, status, expires_at, delivered_at, created_at, updated_at}`；另暴露跨模块只读函数 `los/service.py:get_active_signals_for_module(user_id, target_module, limit=3)`（纯 dict 列表，零写库）；
  - `POST /los/signals/{id}/feedback`（`LOS-06`）：入参 `{action: "accepted"|"dismissed"|"completed", note?: <=200}`；状态机：`pending`/`delivered` → `accepted|dismissed|completed`，`accepted` → `completed`，其余终态（`dismissed`/`completed`/`expired`）或重复终态操作返回 `409 LOS_SIGNAL_CONFLICT`；越权/不存在 404；回 `{signal: LosSignal, feedback: {id, signal_id, action, note, created_at}}`；
  - `GET /los/stats`（`LOS-06`）：可选 `{days?: int(1..90, 默认 30)}`，回 `{days, total_signals, accepted_count, completed_count, dismissed_count, adoption_rate: float|null, completion_rate: float|null, sufficient_sample: bool, by_module, by_rule}`（`total_signals < 5` 时显式 `sufficient_sample: false`，`total_signals == 0` 时比率为 `null`）。
- **后端 C（`backend-b`）V1.0 协同约定（新迁移从 `033_*` 起编）**：
  - 在 `timer/service.py`（`complete_session`/`settle_expired`）、`solve/service.py`（`create_wrong`/`update_wrong` 首次 `mastered`）、`palace/service.py`（`review_item`）接入 SAVEPOINT 隔离钩子 `los/service.py:record_event(...)`，复用与前端完全一致的 `event_name` / `event_id` 幂等键实现前后端双保险去重；
  - 补齐 `TimerSession` / `TimerCheckin` ORM 的 `db.ForeignKey("user_account.id")` 并清空 `test_schema_consistency.py` 中的 `FOREIGN_KEY_EXEMPT` 历史豁免。
- **前端（`frontend`）V1.0 协同约定**：
  - `services/los.js`：`solve.wrong_mastered` 的 `occurred_at` 改为 `row.reviewed_at || row.updated_at`；
  - `pages/brain/flashcards.js`：评分请求透传 `expected_repetitions` 与 `expected_last_review_at` 并在 `409 FLASHCARD_REVIEW_CONFLICT` 时刷新队列；
  - `components/insights` 与学伴/我的页接入 5 个 LOS 决策信号接口（规则查看、一键生成建议、采纳跳转反哺/忽略反馈、采纳率统计与样本不足提示），并在体验版转正式版前补齐微信隐私授权弹窗、游客预览态与常驻 AIGC 标识。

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
| 409 | NOTE_VERSION_CONFLICT | 业务 | 编辑智脑笔记携带的 version 与当前版本冲突（乐观锁） |
| 409 | FLASHCARD_REVIEW_CONFLICT | 业务 | 提交闪卡评分携带的 expected_repetitions / expected_last_review_at 与当前记录冲突（双机并发保护） |
| 409 | LOS_SIGNAL_CONFLICT | 业务 | 决策信号已处于终态（dismissed/completed/expired），禁止重复或冲突反馈 |
| 409 | PALACE_SLOT_LIMIT | 业务 | 记忆宫殿房间物品数量已达上限（20 件） |
| 409 | PALACE_SLOT_OCCUPIED | 业务 | 记忆宫殿目标网格已被其他物品占用 |
| 409 | PALACE_REWARD_LOCKED | 业务 | 记忆宫殿奖励物品不可删除 |
| 409 | PALACE_ITEM_UNLINKED | 业务 | 记忆宫殿物品尚未关联资料，无法复习 |
| 409 | PALACE_LINK_UNAVAILABLE | 业务 | 关联源文件解析失败或暂不可用于复习 |
| 409 | PALACE_THEME_LOCKED | 业务 | 记忆宫殿目标房间主题尚未解锁 |
| 409 | ACCOUNT_REQUEST_CONFLICT | 业务 | 账号数据导出/冷静期注销申请状态冲突（重复发起或无可撤回申请） |
| 413 | FILE_TOO_LARGE | 业务 / 框架 | 上传文件或请求体超过大小上限 |
| 422 | VALIDATION_ERROR | 框架 | 入参校验失败 |
| 429 | OTP_TOO_FREQUENT | 业务 | 60 秒内重复发送验证码 |
| 429 | AI_QUOTA_EXCEEDED | 公共 AI 层 | 单用户每日 AI 调用次数超限 |
| 429 | TOO_MANY_REQUESTS | 网关 | 全局限流（业务代码不用） |
| 500 | INTERNAL_ERROR | 框架 | 未捕获异常 |
| 501 | NOT_IMPLEMENTED | 框架 | 接口未实现 |
| 502 | WECHAT_AUTH_FAILED | 业务 | 微信登录凭证校验失败或上游服务超时 |
| 200(流内) / 502 | STREAM_INTERRUPTED | 公共流层 | NDJSON 流式输出中途失败或上游中断 |

规则：一个 code 只有一种含义；业务码统一 `领域_原因`（OTP_/SESSION_/…）；新增错误码先登记本表再写代码。
