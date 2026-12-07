# miniprogram — 小程序（5 Tab + 7 页）

统一协作分支：`frontend`（由前端师兄负责全部 7 页与公共请求层）。

## 页面与后端模块映射

5 个 Tab 为文字 Tab、不配图标（见 `app.json`）：

| 页面 | 目录 | 对应后端模块 | 状态 |
|---|---|---|---|
| 登录（非 Tab） | `pages/login` | `account`（B） | 已实现基础页：手机号+验证码倒计时 |
| 我的（Tab） | `pages/me` | `account`（B） | 已实现基础页：资料/画像/隐私，待补问卷与设备 |
| 计时（非 Tab） | `pages/timer` | `timer`（C） | 已实现基础页：开始/暂停/完成/统计/连签 |
| 学伴（Tab） | `pages/twin` | `twin`（B） | 骨架：静态 UI + PATHS 接口清单 |
| 解题（Tab） | `pages/solve` | `solve`（C） | 骨架：静态 UI + PATHS 接口清单 |
| 大脑（Tab） | `pages/brain` | `brain`（B） | 骨架：静态 UI + PATHS 接口清单 |
| 宫殿（Tab） | `pages/palace` | `palace`（C） | 骨架：静态 UI + PATHS 接口清单 |

## 工程与接口约定

1. **接口文件按模块组织**：`services/api.js` 保留 `PATHS` 点表与既有 W1 封装；后续新增接口建议按模块拆分 `services/{account,timer,twin,brain,solve,palace}.js`。
2. **公共请求层**：在 `services/request.js` 统一封装流式（`enableChunked` + UTF-8 分片解码）与文件上传（`wx.uploadFile`，自动携带 `X-Client-Timezone` 与 `Authorization`）公共方法。
3. **接口路径**：统一从 `services/api.js` 的 `PATHS` 取，不手写 URL。

## 每周任务

- **W1 补齐**：跑通 `login`（接 `ACC-01`）与 `timer`（接 `TMR-01/02/04/07/08`）。
- **W2**：完成 `me`（资料/25 题问卷/隐私/设备）、封装 `request.js` 流式与上传底座；完成 `timer` 中断上报与月统计。
- **W3**：完成 `twin`（形象/流式对话/亲密度/历史）与 `solve`（拍照 OCR、手输、流式分步解题、错题本）。
- **W4**：完成 `brain`（文件/笔记/日记）与 `palace`（网格/摆放/链接/复习），完成体验版全链路联调与打包。

调试：微信开发者工具导入 `miniprogram/`（无 npm）；登录先调 `POST /account/otp/send`，dev 模式接口直接回 `dev_code`；接口路径统一从 `services/api.js` 的 `PATHS` 取，不手写 URL。
