# 行政后勤工作台（workbench-admin）

面向行政后勤团队的多用户任务/分派/提醒工作台。负责人分派工作到成员与节点，成员登录只看自己，每日自动邮件催办。

- 线上地址：https://8u2e7d4y.qwenwork.host/
- 形态：QW Pages 动态应用（Node 服务端 + 页面绑定的 Supabase 数据库）
- 账号模型：负责人「董理」看全员/可分派；普通成员只看自己 + 被拉入的协作任务
- 流程模型（V1.1 起）：人人可发起/删除/完结；只涉本人直接生效，涉及他人须负责人审批（申请记录存 `settings`，key=`approval:<id>`，无新表/列）
- 节点驱动状态（V1.2 起）：任务节点的勾选/取消自动驱动任务状态——节点全勾完，仅涉本人直接完结，涉他人自动提交完结申请（审批通过才 `done`）；完结审核中的任务不再进入逾期提醒
- 完结与重开治理（V1.3 起）：
  - 批准完结时复核全部节点；节点未全部完成则申请置为「已失效」并返回 409（`NODES_NOT_DONE`），任务不会被误归档
  - 重开已完结任务须负责人审批：负责人（boss）或任务主办人可直接重开，协作人/成员重开须提交「重开申请」（`reopen`），批准后才把节点与任务退回；驳回则保持已完成
  - 负责人直接置为已完成（状态/编辑/勾选完结）时，该任务待审的完结申请自动关闭为已批准；`tasks.completed_at` 记录完成时间，退回时清空
  - 待审完结申请超过 24 小时未处理，进入负责人提醒（页面/邮件）「N 项完结申请待审批」；普通成员不收
  - 登出/改口令吊销的令牌持久化到 `settings`（`token_revoke:<digest>`），服务重启后仍生效
- 展示（V1.2 起）：已完成任务在人员视图默认归档折叠到「已完成」分组（可展开），看板已完成列默认收起；完成后不再显示逾期；划线只划节点名，不划人名；优先级改为文字徽标（高/中/低优先级）
- 管理视图（V1.3 起）：默认隐藏已完成任务，可点「显示已完成（n）」切换；任务显示完成时间，详情卡显示「完成时间」

## 目录结构
```
app/        QW Pages 站点源码（动态页）
  index.html   前端（单文件：登录/人员/看板/管理/详情卡/评论/搜索/筛选/排序/置顶/导出/活动日志/角色管理）
  server.js    Node 服务端（仅内置模块；HMAC 令牌、权限、PostgREST 读写、提醒计算、发信待办）
  package.json
sender/     每日邮件提醒发信器（本地/任意常开电脑运行，纯标准库）
  send_daily.py
  reminder_config.json.example   复制为 reminder_config.json 并填写（真实配置含密钥，已 .gitignore）
  run.bat                        双击即发
tests/      回归 / 端到端 / 并发 / 角色 测试脚本
  audit.py workflow.py concurrency.py roletest.py
```

## 数据库（Supabase，页面绑定，schema: tenant_*）
表：`members` `tasks` `nodes` `task_members` `comments` `wflog`(活动日志) `reminders` `settings`
- 口令：`members.code_hash`（scrypt 加盐哈希）；历史明文在用户下次登录时自动迁移并清空 `code`。
- 说明：新表命名须避开平台占用名（`activity` 曾冲突，故用 `wflog`）。

## 部署 / 更新
1. 改代码 → 在 QW Pages 发布（动态页，入口 `server.js`）。
2. 本仓库是版本归档；`app/` 与线上发布源保持同步。
3. 数据库结构变更用 `apply_migration`（幂等 DDL；平台禁 `NOTIFY pgrst`，但 PostgREST 会自动识别新列）。

## 邮件提醒（发信链路）
- 服务端只“算提醒 + 记录”，不含 SMTP 凭据；真实发信由 `sender/send_daily.py` 完成。
- 配置：复制 `reminder_config.json.example` → `reminder_config.json`，填 `smtp_user`、`smtp_pass`(QQ 邮箱 SMTP 授权码)、`owner_email`、`boss_code`。
- 命令（必须显式指定模式；无参数或未知参数只打印用法并以退出码 2 结束，不会发信）：
  - `python send_daily.py --send` 正式发送（当天幂等，服务器 `/api/pending` 已排除已发）
  - `python send_daily.py --dry-run` 演练（不发送、不连接 SMTP、不写状态）
  - `python send_daily.py --test-self` 自检（只给负责人发一封，验证 SMTP）
  - `python send_daily.py --help` 查看用法
- 发送状态：`sender/send_state.json`（可用配置 `state_file` 改名）。SMTP 成功后先写本地状态，再调 `/api/confirm`；确认失败时下次仅补确认，不会重复发信。状态文件损坏或不可写时默认停止，不要删除它来“强行重发”。
- 运行日志：正式入口每次运行的完整输出追加到 `sender/send_log.txt`（超 512KB 自动轮转为 `.old`），未列入发送清单的人与原因会打印 `[未列入发送清单]`，便于排查“今天为什么 0 封”。
- 定时：Windows 任务计划程序，每天 08:30 以 `python sender\send_daily.py --send` 运行（任务 `QW-AdminWorkbench-DailyReminder`，工作目录 `sender/`，已开启“错过计划后尽快启动”，但仅在当前 Windows 用户已登录时可运行）；`sender/run.bat` 供人工双击使用，末尾会 `pause`，不要用于无人值守任务。
  - 停用：`schtasks /Delete /TN "QW-AdminWorkbench-DailyReminder" /F`
- 前提：收件人需在「⚙设置」填真实邮箱；未填（占位 @example.com）不会收到。

## 测试
```
node tests/prelaunch/server_check.js       # 本地服务端回归 26 项（mock DB，不碰线上）
$env:PYTHONIOENCODING='utf-8'
python tests/prelaunch/ui_regression.py    # 本地 Chromium E2E 41 项（含 V1.3：管理视图归档切换、重开审批 UI）
python tests/prelaunch/mail_check.py       # 本地发信器 12 项（假 SMTP，不真实发信）
python tests/prelaunch/a11y_local.py       # axe 可访问性扫描（需联网取 axe-core）
```
说明见 `tests/prelaunch/README.md`。旧的 `tests/audit.py`、`workflow.py`、`concurrency.py`、`roletest.py` 是历史线上脚本，仅作归档；口令已改为从环境变量读取，不要再把口令写进脚本或报告。新脚本的本地用例只在内存 mock 中运行；发布后验收脚本与证据在 `qa/`（本机保留，含生产元信息，已 gitignore）。

## 已知取舍
- 状态并发为“后写覆盖”，无乐观锁（内部工具够用）。
- 令牌存 localStorage（XSS 已三层防护：平台 WAF + 后端链接协议白名单 + 前端 esc）。
- 登录节流为单实例内存近似。
- 会话吊销已持久化到 `settings`（V1.3）；幂等缓存与登录节流仍为单实例内存，重启/多实例部署会失效。
- 附件为“链接式”（http/https 白名单），非真实文件上传。

## 版本
页面左上角标题旁有版本角标（当前 V1.3 (2026-12-24)），用于确认是否加载到最新（配合 Ctrl+F5）。
