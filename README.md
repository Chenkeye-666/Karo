# Karo

![CI](https://github.com/Chenkeye-666/Karo/actions/workflows/ci.yml/badge.svg)

备考学生的 AI 学习 OS：微信小程序（原生）+ Flask 3.0 + MySQL 8 / SQLite。当前 V0.1 后端 6 个模块 43/43 个核心端点与 16/16 张业务表、小程序 7 页星空设计与 43 接口全量联调均已合入 `main`（后端 325 条 pytest + 前端 25 条 `node --test` 全绿；10 个后续版本端点保留 501），仅剩正式 AppID/备案域名与体验版真机验收。

## 项目结构

```
Karo/
├── docx/                   7 份需求 PDF
├── 功能实现规格书.md         57 个功能的实现规格（开发依据）
├── 开发排期表.xlsx           排期 / 进度 / 分工 / 功能索引
├── 协作规范.md              仓库、分支、提测审查、注意事项
└── code/
    ├── contracts/api.md     53 个端点契约
    ├── server/              Flask 6 模块（43/43 V0.1 端点已实现）+ schema.sql（16 张表全闭环）+ migrations/
    └── miniprogram/         小程序 7 页（5 Tab）
```

## 启动

### 1. 后端（Flask）

```bash
cd code/server
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python run.py          # http://127.0.0.1:5000
.venv/bin/python -m pytest -q     # 后端测试 325 条（契约/公共底座/业务/迁移/16 表结构一致性）
```

默认使用 SQLite（`code/server/karo.db`）；改用 MySQL：`DATABASE_URL="mysql+pymysql://user:pass@127.0.0.1:3306/karo?charset=utf8mb4" .venv/bin/python run.py`（先执行 `schema.sql` 建表）。

### 2. 小程序（微信开发者工具）

1. 打开微信开发者工具 →「导入项目」；
2. 目录选 `code/miniprogram`（AppID 已配测试号 `touristappid`，也可填自己的 AppID）；
3. 详情 → 本地设置 → 勾选「不校验合法域名、web-view（业务域名）、TLS 版本以及 HTTPS 证书」；
4. 配置开发版后端地址：默认 `http://127.0.0.1:5000/api/v1`；如需直连局域网或测试服，可在 `code/miniprogram/` 新建已被 `.gitignore` 忽略的 `local.config.js`（写入 `module.exports = { baseUrl: 'http://<你的地址>/api/v1' }`），无需修改 `app.js`；
5. 点「编译」，7 个页面均可交互联调；前端本地回归可运行 `node --test code/miniprogram/tests/*.test.js`（25 条用例，自动探测 `code/server/.venv` 并直连 43 个端点）。

### 3. 开发文档

- 改哪个文件：`开发排期表.xlsx` →「功能索引」；
- 怎么实现：`功能实现规格书.md` → 对应功能条目；
- 接口契约：`code/contracts/api.md`；表结构：`code/server/schema.sql`；
- 协作流程：`协作规范.md`。
