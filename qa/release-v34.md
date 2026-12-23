# 行政后勤工作台 · V34（页面 v25）上线记录

| 项目 | 记录 |
| --- | --- |
| 记录时间 | 2026-12-23 11:55（Asia/Shanghai） |
| 线上地址 | https://8u2e7d4y.qwenwork.host/ |
| 仓库版本 | 本次提交打 tag `v25-release`（本地仓库，无 remote；旧 tag `trial-v24` 保留） |
| 发布版本 | **V34**，页面角标 **v25** |
| 上一版本 / 回滚点 | V33（artifact 存在、moderation done，platform 版本记录可回滚） |
| 发布包 | `qa/release/V34/qw-page-bundle.zip`，30,964 字节，SHA-256 `fb4760c82207a327d5953b66a785bc912054035f0d49690301ef8663f1905954` |
| 部署 | deployment `0383699b-6c9f-4415-a87c-166d7d5e8abc`；11:41:46 创建/上传/封存，11:41:50 状态 `deployed` |
| 回滚数据 | `qa/backup/prod-20261223-1135/`：V33 线上 HTML、发布前页面元数据、全表快照 `db-backup.json` |

## 1. 这次上线的变化

- **P0 授权**：评论读/写、任务动态、全局动态都走 `taskAccess()`；负责人/参与关系之外 403，不存在的任务 404。
- **P1 会话**：退出吊销当前令牌；改口令、改角色、停用即时生效；最后一名有效负责人不可被停用或降权。
- **P1 数据/导出**：CSV 公式前缀中和；删除任务级联清理，不再遗留孤儿动态；停用成员在管理页可见并可恢复。
- **P1 提醒发信**：显式模式（`--send`/`--dry-run`/`--test-self`/`--help`）；未知参数不会触发发送；发送状态机保证“已发出但未确认”时只补确认、不重发；站点/动态值进入 HTML 前转义。
- **P2 体验**：登录支持 Enter 与 autofocus；弹层具备 dialog 语义、焦点圈定、Escape 关闭与焦点恢复；退出/登录清理筛选和会话状态；按钮防重复提交、请求带 `Idempotency-Key`；补安全响应头并收紧静态白名单。页面版本标识升到 v25。

## 2. 发布后验收（生产实例）

| 验收 | 结果 | 证据 |
| --- | --- | --- |
| 根页与版本 | HTTP 200，角标 v25，未登录 API 401 | [live_smoke_v34.json](artifacts/live_smoke_v34.json) LIVE-01/07 |
| 安全响应头/静态白名单 | `frame-ancestors`、`nosniff`、`no-referrer`、`private, no-cache`；`/server.js`、`/package.json`、`/reminder_config.json` 404，`/.env` 403 | 同上 LIVE-02～06 |
| 线上 API 冒烟 | **25/25 PASS**：负责人登录、退出吊销、临时成员隔离与越权 403/404、停用/改口令即时失效、最后负责人保护 | [live_smoke_v34.json](artifacts/live_smoke_v34.json) |
| 线上浏览器冒烟 | **12/12 PASS**：Chromium headless，桌面 1440×900 与手机宽度 390×844 各一轮；负责人 Enter 登录成功、24 个任务渲染、无横向溢出、无 pageerror/console error | [live_ui_v34.json](artifacts/live_ui_v34.json)、[桌面截图](artifacts/live_v34_board_desktop.png)、[手机截图](artifacts/live_v34_board_mobile.png) |
| 真实 SMTP 自检 | 新发信器 `--test-self` 退出 0，仅发负责人邮箱；只读 IMAP 查收件箱有“自检”主题邮件 | [mail_test_self_V34.log](artifacts/mail_test_self_V34.log)、[mail_delivery_check.json](artifacts/mail_delivery_check.json) |
| 定时任务 | 任务 `QW-AdminWorkbench-DailyReminder` 已指向本仓库 `sender/send_daily.py --send`，工作目录 `sender/`；手动触发 LastTaskResult=0；下次 2026-12-24 08:30；已开“错过计划后尽快启动”；见 [task_after_v34.json](artifacts/task_after_v34.json) | 11:49:40 运行成功 |
| 数据完整性 | 发布前后 9 张表 canonical 比较全部一致：settings1/members10/tasks24/nodes53/task_members34/comments0/wflog47/reminders4/activity0；临时 QA 成员 id=103 已删除（HTTP 204） | [post_release_db_diff.json](artifacts/post_release_db_diff.json)、live_smoke cleanup |
| 本地回归（发布前代码级准入） | server 18/18、browser E2E 27/27、mailer 12/12、axe 4 个状态 0 violations | [regression_server.json](artifacts/regression_server.json)、[regression_ui.json](artifacts/regression_ui.json)、[mail_check.json](artifacts/mail_check.json)、[a11y_local.json](artifacts/a11y_local.json) |

> 本地回归、基线、发布后冒烟分开记录，未把不同时间/不同环境的结果相加冒充同一套测试。
> 上线前没有独立 staging：QW Pages 只有当前生产域，因此采用本地隔离回归 + 不可变 artifact + 上线后冒烟 + 备份回滚点。此为流程取舍，不代表做过独立预发。

## 3. 真实发信与定时任务

- 已把旧 outputs 目录中的 SMTP 运行配置（仅本机、已 gitignore）迁到 `sender/reminder_config.json`，UTF-8；负责人姓名与数据库一致，未打印或提交密钥。
- `--dry-run`：登录成功，当时今日待发送 0 人（旧版发信器 08:30 已对当日已到期名单落库），管线正常。
- `--test-self`：只向负责人发一封自检并返回退出码 0；IMAP 回查确认收件。
- 因当日待发为 0，**没有用新版向全体成员重发今日提醒**，也没有为了演练调用 `/api/confirm/reset`。新版面对“多人、多封连续发送、其中某封确认失败”的线上真实场景，今天没有重演；本地假 SMTP 回归覆盖了这些分支。
- 计划任务已修好原指向旧 outputs 的脚本路径问题，并在 11:49:40 实际手动跑过退出码 0；`StartWhenAvailable=true`，仅在 MR.Dong 登录的桌面会话可运行，若当天机器没登录/关机，需次日或登录后补跑并观察。若需要“未登录也运行”，改以专用低权限账号/服务运行是后续动作，不建议直接改现有 Interactive 任务。
- 首次真正由新版发全员应看 2026-12-24 08:30 的结果，重点看退出码、`sender/send_state.json` 是否残留 `unconfirmed`/`sending`、服务端 reminders/当日汇总以及是否有重复邮件。

## 4. 回滚指引（保留，不无故执行）

1. 先备份回滚前的页面元数据与数据库/当前 sender 状态，保存已发邮件记录，避免回滚窗口里重复发送。
2. 首选 QW Pages 控制台的版本历史切回 **V33**（页面记录 `state=deployed` 之外 V33 的 artifact 仍存在）。
3. 备选 API（与本次发布同一客户端，已确认 V33 artifact 存在；**本次上线未执行切版回滚**）：  
   `node qa/qw_pages_cli.js api POST "page/8u2e7d4y.qwenwork.host/publish" "{\"version\":\"V33\"}"`  
   然后查看返回的 deployment id 状态；只回滚 QW Pages 页面，不会自动回滚本机发信器/计划任务。
4. 回滚页面后确认根页角标应为旧版 `v24`，未登录 API 仍应 401；同时把任务计划动作临时停用，直到页面/发信器版本一致，避免页面已退、发信器仍以新协议/新状态写请求。回滚不是数据库回退：现有表结构兼容两版，业务数据不要盲目用旧快照覆盖。
5. 发信器回滚点：旧 outputs `send_daily.py`/`run.bat` 与备份任务 XML；正式切换前务必先看旧版的已知风险（未知参数默认发送、确认失败可能重发），不建议在已发日直接回滚发信器。
6. 回滚后重跑只读根页/API 冒烟并记录时间、操作人、原因。

## 5. 残余风险与上线后观察

- **单实例内存态**：`REVOKED`、`IDEM`、`_rl` 存在进程内存；多实例/进程重启后，已登出令牌的吊销记录可能丢失（口令/角色/停用校验仍可用）。若平台会扩容或频繁重启，需把三者迁到共享存储；本次未验证重启后登出仍失效。
- **线上真实多人发信链路**：今日已发由旧版完成；新版本日 08:30 才是首轮真实大批量路径。未能直接控制平台是否单实例，发布后应观察 5xx/401/403、`/api/confirm` 、重复提醒。
- **历史孤儿动态**：修复前已有 47 条 wflog 中的历史孤儿/旧记录仍在（本轮不改历史业务数据）；新的删除已验证不留孤儿。
- **浏览器/无障碍/容量**：只实测 Chromium；Firefox/Safari/WebKit、真机读屏、axe incomplete 人工复核、弱网、压力/浸泡、数据库故障/恢复演练、正式渗透未覆盖。`sender` 的 SMTP 失败告警也仅有日志/退出码，没有独立告警通道。
- **权限矩阵**：全新临时成员（无任务） + 负责人全量冒烟覆盖了主要越权面；未再用真实成员改角色/权限，以免污染班次数据。
- **平台/任务**：定时任务 Interactive 依赖桌面用户登录会话；机器休眠、关机、授权码改密/过期都会令当天不发，已开 StartWhenAvailable 但未做断电演练。

## 6. 操作清单（已完成）

- 备份发布前 V33 元数据、线上 HTML、全表数据；发布后再次备份 V34 元数据。
- 构建并发布 V34；核对根页 v25、API 401、安全头、静态白名单。
- 临时 QA 成员 id=103 → 删除（204），9 表与发布前一致。
- 新发信器 `--dry-run`、`--test-self`、IMAP 回查；计划任务改指本仓库并实测退出码 0。
- 记录本次证据于 `qa/artifacts/`（含生产元数据/成员邮箱，已 gitignore，不入库；不要外发）。

## 7. 凭据与仓库卫生（重要）

- `sender/reminder_config.json`、`sender/send_state.json`、`qa/backup/`、`qa/artifacts/`、`qa/release/`、`qa/qw_pages_cli.js` 已加入 `.gitignore`；本次提交前扫描了非忽略文本文件，未再发现生产口令/SMTP 授权码/anon key。
- 发现旧 `tests/audit.py`、`workflow.py`、`concurrency.py`、`roletest.py` 把历史测试账号口令写死在源码中（此前已存在）。本次已全部改为 `CODE[...]` 环境变量读取（`WB_QA_*_CODE`），并移除 `tests/prelaunch/server_check.js` 中恰好包含负责人测试口令的数字片段。**但旧提交 `1043175`（tag `trial-v24`）仍在本地 Git 历史中保留这些值**；没有配置 remote。建议尽快轮换这些账号口令与 SMTP 授权码，且不要把旧历史推到任何公开/共享远端；若需清理历史，用专门的 history rewrite 并由负责人复核后再做。
- 本机 `qa/artifacts` 中 `mail_delivery_check.json` 含邮箱头、发布元信息含生产数据库/页面标识；这些是受控证据，不应随仓库/聊天外发。
