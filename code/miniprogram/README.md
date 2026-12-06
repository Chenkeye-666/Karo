# miniprogram — 小程序（5 Tab + 7 页 · 双前端协作）

## 页面 / 分支 / 负责人映射

5 个 Tab 为文字 Tab、不配图标（见 `app.json`）：

| 页面 | 目录 | 对应后端模块 | 负责分支 | 负责人 | 状态 |
|---|---|---|---|---|---|
| 登录（非 Tab） | `pages/login` | `account`（B） | `frontend-b` | 前端 B | 已实现基础页：手机号+验证码倒计时 |
| 我的（Tab） | `pages/me` | `account`（B） | `frontend-b` | 前端 B | 已实现基础页：资料/画像/隐私，待补问卷与设备 |
| 解题（Tab） | `pages/solve` | `solve`（C） | `frontend-b` | 前端 B | 骨架：静态 UI + PATHS 接口清单 |
| 计时（非 Tab） | `pages/timer` | `timer`（C） | `frontend-a` | 前端 A | 已实现基础页：开始/暂停/完成/统计/连签 |
| 学伴（Tab） | `pages/twin` | `twin`（B） | `frontend-a` | 前端 A | 骨架：静态 UI + PATHS 接口清单 |
| 大脑（Tab） | `pages/brain` | `brain`（B） | `frontend-a` | 前端 A | 骨架：静态 UI + PATHS 接口清单 |
| 宫殿（Tab） | `pages/palace` | `palace`（C） | `frontend-a` | 前端 A | 骨架：静态 UI + PATHS 接口清单 |

## 双前端防冲突约定

1. **接口文件按模块拆分**：`services/api.js` 保留 `PATHS` 点表与既有 W1 函数；后续新增接口按模块建独立文件（前端 A：`services/{timer,twin,brain,palace}.js`；前端 B：`services/{account,solve}.js`），禁止两人同时往 `api.js` 末尾追加。
2. **公共请求层**：`services/request.js` 的流式（chunked）与文件上传（`wx.uploadFile`）公共封装由 **前端 B** 统一合入 `main`，前端 A 直接复用。
3. **壳层文件**：改动 `app.json`、`app.js`、`app.wxss`、`project.config.json` 前先在群内同步并单独小步合入 `main`。

## 每周任务

- **W1 补齐**：前端 B 跑通 `login`（接 `ACC-01`）；前端 A 跑通 `timer`（接 `TMR-01/02/04/07/08`）。
- **W2**：前端 B 完成 `me`（资料/25 题问卷/隐私/设备）并封装 `request.js` 流式与上传底座；前端 A 完成 `timer` 中断上报与月统计、`twin` 静态骨架。
- **W3**：前端 B 完成 `solve`（拍照 OCR、手输、流式分步解题、错题本）；前端 A 完成 `twin`（形象/流式对话/亲密度/历史）。
- **W4**：前端 A 完成 `brain`（文件/笔记/日记）与 `palace`（网格/摆放/链接/复习）；前端 B 协助收尾并牵头体验版全链路联调与打包。

调试：微信开发者工具导入 `miniprogram/`（无 npm）；登录先调 `POST /account/otp/send`，dev 模式接口直接回 `dev_code`；接口路径统一从 `services/api.js` 的 `PATHS` 取，不手写 URL。
