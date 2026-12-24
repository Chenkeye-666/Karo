# Karo 微信小程序

原生 JS、WXML、WXSS，无运行时 npm 依赖。应用入口是 `app.js`。五个底栏 Tab 为学伴、专注、智脑、解题、宫殿，个人中心（我的）从学伴页右上角进入。

| 排期 | 页面与操作 | 本地服务层联调（44 端点通过） |
|---|---|---|
| W1–W2 / W5 账号 | 微信一键登录（`ACC-02`，PR #57 已合入）、验证码备用登录、设备标识、五项资料编辑、25 题问卷与重测、画像标签、隐私、设备列表 | 9 个通过 |
| W1–W2 计时 | 三种计时模式、标签、暂停恢复、结算、连签、历史、周/月统计、离开超过 30 秒中断上报 | 9 个通过 |
| W3 学伴 | 三种形象、称号、亲密度、流式对话、历史刷新与分页、断流保留输入 | 5 个通过 |
| W3 解题 | 拍照/相册 OCR（当前占位识别）、校对或手输、分步求解、详情重读、错题筛选与管理 | 7 个通过 |
| W4 智脑 | 资料上传（透传原名）、筛选、解析状态、切片、带标签笔记、按日期筛选日记 | 7 个通过 |
| W4 宫殿 | 房间网格、摆放避让、移动改名、文件/笔记/错题三类绑定与复习计数 | 7 个通过 |

> **V0.2 / V0.3 前端联调进度（`main@9db3367`，后端全站已达 57/58 并上线公网测试服：V0.2 后端 B 30/30 + 后端 C 27/28 已 100% 收官，仅剩 `SLV-08` 留 V0.3；测试服已切 `APP_ENV=production` 关闭 `dev_code` 回显，且已开启 `VISION_MODEL=deepseek-flash` 真实视觉 OCR）**：
> - **已合入 `main`**：`pages/login` 已接入个人主体微信一键登录（`wx.login()` → `POST /api/v1/account/wechat/login`，保留手机号验证码作备用入口，仅 `develop` 展示开发验证码，PR #57）并切换至团队 AppID `wxe2358c9e1261e164`；
> - **PR #60 联调收口项**：`timer`/`solve`/`brain` 科目标签统一收敛为 9 科标准字典（未分类/数学/英语/政治/专业课/物理/化学/编程/其他）；`pages/me` 接 `DELETE /account/devices/{id}` 设备下线；`pages/brain` 接 `POST /brain/chat` 带引用流式问答、`GET /brain/notes` 云端分页列表、`PATCH /brain/notes/{id}` 乐观锁编辑及 `DELETE /brain/files|notes/{id}` 删除；`pages/solve` 接真实视觉 OCR 缓存、`POST /solve/hints` 3 层引导提示、`GET /solve/sessions` 解题历史与错题分页及删错题联动解绑；`pages/palace` 接 `link_type="none"` 显式解绑、`GET /palace/rewards` 奖励发放与 `GET/PATCH /palace/room` 主题切换；`pages/twin` 接 `GET /twin/mood`、`POST /twin/memory/search` 与 `GET /twin/proactive`；完整联调协议见 [api.md](../contracts/api.md) 与根目录 `开发排期表.xlsx`。

## 本地启动

1. 在仓库根目录执行以下命令。使用装有团队依赖的 Python 环境。

```powershell
Set-Location code/server
python -m pip install -r requirements.txt
python run.py
```

2. 用微信开发者工具导入 `code/miniprogram`，本地调试可选「不校验合法域名」。开发版（`develop`）默认连接 `http://127.0.0.1:5000/api/v1`，体验版与正式版固定走 `app.js` 内的 HTTPS 地址。开发环境支持测试验证码；后端未设 `LLM_API_KEY` 时学伴与解题使用可控中文模拟流，密钥只在服务端配置。
3. 真机预览或连测试服时，不要修改并提交 `app.js`：在 `code/miniprogram/` 下新建已被 `.gitignore` 忽略的 `local.config.js`，写入 `module.exports = { baseUrl: 'http://<局域网或测试服IP>:5000/api/v1' }` 即可（仅开发版生效，切换地址会自动清理旧 token）。体验版使用团队 AppID 和已完成备案的 HTTPS 合法域名。
4. 微信端以 POST 加 `X-HTTP-Method-Override: PATCH` 发送 PATCH。后端已内置白名单，直接运行上述入口即可。

## 复测

在仓库根目录运行 `node --test code/miniprogram/tests/*.test.js`（Node 22+，共 44 条用例，覆盖 44 个端点：43 个 V0.1 端点 + `ACC-02` 微信一键登录，含超时防重与体验版整改回归）。脚手架会自动探测 `code/server/.venv`，也可通过 `KARO_PYTHON` 指定解释器。测试使用随机本地端口、内存 SQLite 和独立临时上传目录，模拟微信网络接口，真实调用仓库 Flask 路由。

微信开发者工具模拟器自测与公网测试服联调记录见[前端联调.md](./前端联调.md)。`project.config.json` 已配置团队正式 AppID `wxe2358c9e1261e164`（AppSecret 仅由后端管理）；如本机微信账号尚未加入开发者名单，可在开发者工具临时切换测试号或联系管理员添加权限，切勿提交个人配置。

以下为体验版真机验收重点步骤，流式及上传场景约相应后端负责人同时在线。

- 登录、新用户资料引导、25 题问卷重测、隐私切换，重进页面后核对结果。
- 开始专注，分别切后台 30 秒以内和超过 30 秒，检查仅后者增加一次中断；暂停再切出不增加；验证暂停中过期倒计时恢复结算与番茄钟到点自动完成。
- 学伴切换三套形象，发送中文消息并观察 50ms 合并流式显示，刷新后消息不重复、亲密度只加 2；测试断流保留草稿与额度耗尽。
- 智脑上传资料（核对透传原文件名），刷新解析状态，验证重复、失败重传和切片；保存带标签笔记并按日期筛选日记。
- 解题拍照/相册上传（验证占位提示与手输题干）、流式分步求解、详情重读、错题收录/去重/筛选/修改/删除，以及将文件/笔记/错题三类资源绑定到宫殿后点击复习计数递增。

接口细节和两组流式样例见[前端联调.md](./前端联调.md)。路径统一取自 `services/api.js`，普通 JSON、上传与流式共用 `services/request.js`。契约以[团队文档](../contracts/api.md)为准。设计沿用 Figma S01 色板及学伴、宫殿插图。
