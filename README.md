# Karo

![CI](https://github.com/Chenkeye-666/Karo/actions/workflows/ci.yml/badge.svg)

备考学生的 AI 学习 OS：微信小程序（原生）+ Flask 3.0 + MySQL 8 / SQLite。V0.1（43/43 核心端点、16/16 业务表）已打标 `v0.1.0`；V0.2（57/58 端点、22 张建模表、小程序 7 页 W5–W7 全收口）已打标 `v0.2.0`；当前 **V0.3 前后端已全部收官（`main@b653c1e`，PR #65/#67/#69 均已合入，后端 71/71 已上线公网测试服）**：契约共 **71/71 全实现（零遗留 501） / 26 张建模表（25 业务表 + `ai_daily_quota`）**（`account` 14/14、`timer` 9/9、`twin` 10/10、`brain` 16/16、`solve` 10/10、`palace` 9/9、`los` 3/3），小程序 7 页（估算上传主包 0.68 MB）全量接入全部 14 个 V0.3 新端点（长期记忆管理、SM-2 复习闪卡、变式题练习、数据导出与 7 天冷静期注销、LOS 四维学情画像），后端 **481 条 pytest** + 前端 **128 条 `node --test`**（逐条覆盖 71/71 端点）双库 CI 全绿。

## 项目结构

```
Karo/
├── docx/                   7 份需求 PDF
├── 功能实现规格书.md         57 个功能的实现规格（开发依据）
├── 开发排期表.xlsx           排期 / 进度 / 分工 / 功能索引
├── 协作规范.md              仓库、分支、提测审查、注意事项
└── code/
    ├── contracts/api.md     71 个端点契约（71/71 全实现，V0.3 全员联调协议冻结）
    ├── server/              Flask 7 模块 + schema.sql（26 张建模表全闭环）+ migrations/（001–029）
    └── miniprogram/         小程序 7 页（5 Tab，估算主包 0.68 MB，V0.3 全量收官）
```

## 启动

### 1. 后端（Flask）

```bash
cd code/server
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python run.py          # http://127.0.0.1:5000
.venv/bin/python -m pytest -q     # 后端测试 481 条（契约/公共底座/7 模块业务/迁移/26 表结构一致性）
```

默认使用 SQLite（`code/server/karo.db`）；改用 MySQL：`DATABASE_URL="mysql+pymysql://user:pass@127.0.0.1:3306/karo?charset=utf8mb4" .venv/bin/python run.py`（先执行 `schema.sql` 建表）。

### 2. 小程序（微信开发者工具）

1. 打开微信开发者工具 →「导入项目」；
2. 目录选 `code/miniprogram`（已配置团队小程序 AppID `wxe2358c9e1261e164`，AppSecret 仅由后端管理；无开发者权限时可临时选测试号但切勿提交）；
3. 详情 → 本地设置 → 勾选「不校验合法域名、web-view（业务域名）、TLS 版本以及 HTTPS 证书」；
4. 配置开发版后端地址：默认 `http://127.0.0.1:5000/api/v1`；如需直连局域网或测试服，可在 `code/miniprogram/` 新建已被 `.gitignore` 忽略的 `local.config.js`（写入 `module.exports = { baseUrl: 'http://<你的地址>/api/v1' }`），无需修改 `app.js`；
5. 点「编译」，7 个页面均可交互联调；前端本地回归可运行 `node --test code/miniprogram/tests/*.test.js`（128 条用例，自动探测 `code/server/.venv` 并直连逐项核对全部 71/71 端点）。

### 3. 开发文档

- 改哪个文件：`开发排期表.xlsx` →「功能索引」；
- 怎么实现：`功能实现规格书.md` → 对应功能条目；
- 接口契约：`code/contracts/api.md`；表结构：`code/server/schema.sql`；
- 协作流程：`协作规范.md`。
