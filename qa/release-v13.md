# V45（页面 V1.3）发布记录 · 完结与重开治理

- 时间：2026-12-24 12:17（Asia/Shanghai）
- 线上地址：https://your-workbench.example/（域名不变）
- 平台构件：V44 → **V45**
- deployment：`e3a0cec4-4e7f-4ee9-ab64-ddfb31c27adb`，state `deployed`（见 `qa/release/V45/deployment-receipt.json`、`publish-receipt.json`）
- 候选包：`qa/release/V45/qw-page-bundle.zip` 47,963 字节，SHA-256 `c793d48618d8036e052f0f1996331e980a09b37aea4885d3d814575d112c1d21`
- 仓库：提交 `bd74ae4`，tag `V1.3`（前一版 `8f10813`，tag `V1.2`）
- 发布前备份：`qa/release/V45/backup-before-v13.json`（tasks/nodes/task_members）
- 数据库迁移：`migrations/2026-12-24-tasks-completed-at.sql`（`tasks.completed_at timestamptz`，幂等），发布前已通过 `node qa/qw_pages_cli.js migrate` 执行成功

## 行为变更（相对 V1.2）
- **完结复核防误归档**：负责人批准完结申请时重新读取节点；若仍有节点未完成，申请置为「已失效」并返回 409 `NODES_NOT_DONE`，任务不会被误归档。
- **重开须审批**：重开已完结任务的节点/任务时，负责人（boss）或任务主办人可直接重开（任务退回 doing、`completed_at` 清空）；协作人/普通成员重开须提交「重开申请」（kind=`reopen`，存 `settings` 的 `approval:<id>`），负责人批准后才退回节点与任务，驳回则保持已完成。
- **直接完结关闭待审申请**：负责人直接把任务置为已完成（状态/编辑/勾选完结）时，该任务待审的完结申请自动关闭为已批准；`tasks.completed_at` 记录完成时间，退回时清空。
- **审批超时提醒**：待审完结申请超过 24 小时未处理，进入负责人提醒（页面/邮件）「N 项完结申请待审批」；普通成员不收。
- **会话吊销持久化**：登出/改口令吊销的令牌写入 `settings`（`token_revoke:<digest>`），服务重启后仍生效。
- **管理视图**：默认隐藏已完成任务，可点「显示已完成（n）」切换；任务显示完成时间，详情卡显示「完成时间」。
- **发信器日志**：正式入口（`__main__`）每次运行的完整输出追加到 `sender/send_log.txt`（超 512KB 自动轮转为 `.old`）；未列入发送清单的人与原因打印 `[未列入发送清单]`，便于排查「今天为什么 0 封」。
- 角标：V1.2 → **V1.3**（单一来源 `APP_VERSION`）。

## 验证
- 本地回归（全部通过）：
  - 服务端 `tests/prelaunch/server_check.js`：**26/26**
  - 浏览器 E2E `tests/prelaunch/ui_regression.py`：**41/41**（新增 UI-36 管理视图归档切换与完成时间、UI-37 成员重开审批 UI）
  - 发信器 `tests/prelaunch/mail_check.py`：**12/12**
  - 可访问性 `tests/prelaunch/a11y_local.py`：0 违规类型（2 项 incomplete 为既有项，需人工复核）
- 生产冒烟（发布后）：**24/24**，证据 `qa/release/V45/smoke-result.json`：
  - 根页 200 且含 `V1.3 (2026-12-24)`；`/server.js`、`/package.json`、`/.env`、`/reminder_config.json` 均 403/404
  - 未登录 401、错误口令 401、负责人登录 200、bootstrap 200 且 15 条任务全部带 `completed_at` 字段、`/api/approvals` 200
  - 负责人建 solo 临时任务 1051 → 节点生成 → 勾完节点自动 `done` 且 `completed_at` 写入 → 负责人取消节点直接退回 `doing` 且 `completed_at` 清空 → 删除任务 → bootstrap 已无该任务（任务总数回到 15）
  - logout 200，旧令牌再访问 401
- 发信器干跑（`--dry-run`，不实际发送、不写发送状态）：退出码 0；今日待发送 1 人（李嘉颖）；`[未列入发送清单]` 成员乙/王婕（今日已发送并确认）、何海荣/黄霭霖（邮箱格式无效或为示例地址）。

## 回滚
- QW Pages 版本历史切回 **V44**（V44 包见 `qa/release/V44/`）。`tasks.completed_at` 为新增可空列，旧版会忽略它，**不需要数据库回退**。
- 代码回退到 `8f10813`（V1.2）。回滚后残留的 `settings` 中 `token_revoke:*`、`approval:*`（含 reopen）记录不影响旧版运行。

## 已知边界
- 审批分支先 patch 任务再 CAS 申请，极端并发下存在极小的状态窗口；幂等缓存与登录节流仍为单实例内存态，重启/多实例部署会失效。
- 本次发布只做了发信器干跑验证，未触发真实批量发信；08:30 计划任务的真实运行待下一自然日观察 `sender/send_log.txt`。
