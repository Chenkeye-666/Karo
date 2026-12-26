# Karo

![CI](https://github.com/Chenkeye-666/Karo/actions/workflows/ci.yml/badge.svg)

备考学生的 AI 学习 OS：微信小程序（原生）+ Flask 3.0 + MySQL 8 / SQLite。V0.1（43/43 核心端点、16/16 业务表、小程序 7 页星空设计与三分支整改）已打标 `v0.1.0` 代码封板；当前处于 **V0.2（W5–W7）**，契约已冻结扩容至 **58 端点 / 22 张建模表（21 业务表 + `ai_daily_quota`）**，截至 `main@9db3367` 后端已实现 **57/58**（`account` 10/10、`timer` 9/9、`twin` 8/8、`brain` 12/12、`solve` 9/10、`palace` 9/9；**V0.2 后端全部 57 端点已 100% 收官并上线公网测试服**，含 `backend-a` 提前交付的 V0.3 长期记忆与主动关怀，仅余 `SLV-08` 变式题留待 V0.3 保持 501），小程序前端已接入 `ACC-02` 个人主体微信一键登录与团队 AppID（PR #57，前端联调 44 端点；W5–W7 其余前端能力在 PR #60 收口中）；后端 **439 条 pytest** + 前端 **44 条 `node --test`** 双库 CI 全绿。

## 项目结构

```
Karo/
├── docx/                   7 份需求 PDF
├── 功能实现规格书.md         57 个功能的实现规格（开发依据）
├── 开发排期表.xlsx           排期 / 进度 / 分工 / 功能索引
├── 协作规范.md              仓库、分支、提测审查、注意事项
└── code/
    ├── contracts/api.md     58 个端点契约（57 已实现 / 1 留 501，V0.2/V0.3 联调协议冻结）
    ├── server/              Flask 6 模块 + schema.sql（22 张建模表全闭环）+ migrations/（001–025）
    └── miniprogram/         小程序 7 页（5 Tab）
```

## 启动

### 1. 后端（Flask）

```bash
cd code/server
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python run.py          # http://127.0.0.1:5000
.venv/bin/python -m pytest -q     # 后端测试 439 条（契约/公共底座/业务/迁移/22 表结构一致性）
```

默认使用 SQLite（`code/server/karo.db`）；改用 MySQL：`DATABASE_URL="mysql+pymysql://user:pass@127.0.0.1:3306/karo?charset=utf8mb4" .venv/bin/python run.py`（先执行 `schema.sql` 建表）。

### 2. 小程序（微信开发者工具）

1. 打开微信开发者工具 →「导入项目」；
2. 目录选 `code/miniprogram`（已配置团队小程序 AppID `wxe2358c9e1261e164`，AppSecret 仅由后端管理；无开发者权限时可临时选测试号但切勿提交）；
3. 详情 → 本地设置 → 勾选「不校验合法域名、web-view（业务域名）、TLS 版本以及 HTTPS 证书」；
4. 配置开发版后端地址：默认 `http://127.0.0.1:5000/api/v1`；如需直连局域网或测试服，可在 `code/miniprogram/` 新建已被 `.gitignore` 忽略的 `local.config.js`（写入 `module.exports = { baseUrl: 'http://<你的地址>/api/v1' }`），无需修改 `app.js`；
5. 点「编译」，7 个页面均可交互联调；前端本地回归可运行 `node --test code/miniprogram/tests/*.test.js`（44 条用例，自动探测 `code/server/.venv` 并直连 44 个端点：V0.1 全量 43 端点 + `ACC-02` 微信登录）。

### 3. 开发文档

- 改哪个文件：`开发排期表.xlsx` →「功能索引」；
- 怎么实现：`功能实现规格书.md` → 对应功能条目；
- 接口契约：`code/contracts/api.md`；表结构：`code/server/schema.sql`；
- 协作流程：`协作规范.md`。
