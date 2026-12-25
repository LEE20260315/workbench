# 行政后勤工作台 · V35（页面 v26）发布候选与上线记录

> **状态：候选，尚未发布生产。** 本记录只完成本地候选包、验证与上线步骤整理；没有调用 QW Pages 发布接口，没有修改线上页面、数据库、发信器或计划任务。

| 项目 | 记录 |
| --- | --- |
| 记录时间 | 2026-12-23 13:53（Asia/Shanghai） |
| 线上地址 | https://your-workbench.example/ |
| 当前线上版本（只读核对） | **V34 / 页面 v25**；13:53 请求根页 HTTP 200，角标 `v25` |
| 候选版本 | **V35 / 页面 v26** |
| 候选包 | `qa/release/V35/qw-page-bundle.zip`，38,353 字节，SHA-256 `bde1a926fba6b14c13d2ae9a9f628af21dc4ce7d3d0b973aa5d6985dd03280cc` |
| 候选清单 | `qa/release/V35/manifest.json`，`artifactVersion: V35`，`createdAt: 2026-12-23T05:52:39Z` |
| 回滚点 | 当前线上 **V34** artifact（发布前再次确认状态）；本轮不新增表/列、不修改发信器 |
| 仓库状态 | 工作树未提交（Git 仍停在 v25 初始快照）；候选包从当前工作树构建，已逐文件校验与工作树一致 |

## 1. 相对线上 V34 的候选变更

- **优先级更直观**：高/中/低文字徽标，默认按优先级排序；负责人和主办人可在任务详情调整，协作人只读。
- **主办人与协作人分离**：`owners` 只保留主办人，协作人进入 `collaborators`；普通成员仍可见自己参与的任务，协作人可勾选自己的节点、评论、推进状态。
- **编辑软独占**：负责人打开完整任务编辑时获取 3 分钟软锁；编辑、置顶、删除、节点状态和状态推进等写操作经锁校验；旧编辑者超时或被强释后持旧 token 写入返回 409。
- **负责人可强释锁**：强制释放并记录动态；冲突返回 423 并提示当前编辑人。
- **冲突不丢草稿**：锁失效时保留表单内容、禁用保存，提供“复制我的草稿”和“查看最新内容”；查看最新会刷新数据但不覆盖当前草稿。
- **折叠与进度**：人员视图任务节点默认展开、看板任务节点默认收起，按视图分别记忆；节点按钮显示 `节点 已完成/总数`，带完整 aria-label；看板“已完成”列默认收起。
- **测试与文档**：服务端回归扩到 20 项，浏览器 E2E 扩到 35 项（含 UI-30 看板节点折叠、UI-31 冲突草稿/最新内容），补充可访问性复核与体验改进记录。

## 2. 本地验证结果（隔离环境，不是生产验收）

| 检查 | 结果 | 说明 / 证据 |
| --- | --- | --- |
| 服务端回归 | **20/20 PASS** | mock PostgREST + 真实 `app/server.js`；权限、会话撤销、多用户隔离、并发幂等、优先级、软锁 fencing；[regression_server.json](artifacts/regression_server.json) |
| 浏览器 E2E | **35/35 PASS** | Playwright Chromium；负责人→成员→负责人、共享浏览器交接、XSS/CSV、弹层键盘/焦点、移动端 390px、优先级/协作/软锁、折叠与冲突草稿；[regression_ui.json](artifacts/regression_ui.json) |
| 可访问性 | **4 个页面状态 0 项违规** | axe-core 4.10.2；登录 0 incomplete，其余 3 个状态各 1 个 incomplete 待人工复核；[a11y_local.json](artifacts/a11y_local.json) |
| 发信器回归 | **12/12 PASS** | 本地假 HTTP API + 假 SMTP，不连接真实服务；[mail_check.json](artifacts/mail_check.json) |
| 差异检查 | 通过 | `git diff --check` 无空白错误（仅 LF/CRLF 警告） |
| 候选包校验 | 通过 | zip 内 `app/index.html`、`app/server.js`、`app/package.json` 的 SHA-256 与工作树一致；manifest `V35` |

说明：浏览器 E2E 中 `consoleErrors` 仅有预期的 401（错误口令）与 409（锁冲突）请求日志，`pageErrors=0`。以上结果均在**本机内存 PostgREST mock + 真实 `app/server.js` + Chromium** 环境得到，不代表真实数据库约束、多实例并发、网络分区或生产环境已经通过。

复跑命令：

```powershell
node tests/prelaunch/server_check.js
$env:PYTHONIOENCODING='utf-8'
python tests/prelaunch/ui_regression.py
python tests/prelaunch/a11y_local.py
python tests/prelaunch/mail_check.py
```

## 3. 上线步骤（待用户明确授权后执行）

1. 备份当前页面元数据与数据库/发信器状态；确认线上仍为 V34、没有他人正在发布。
2. 发布前再次校验候选包 SHA-256 与 `manifest.json`，并确认 `EXPECTED_LIVE_VERSION=V34`。
3. 用与 V34 相同的 QW Pages 客户端发布 V35（本仓库的 `qa/qw_pages_cli.js` 已把版本检查从硬编码 V33 改为必须显式设置 `EXPECTED_LIVE_VERSION`，默认目标版本改为 V35）：

   ```powershell
   $env:EXPECTED_LIVE_VERSION = 'V34'
   node qa/qw_pages_cli.js publish qa/release/V35/qw-page-bundle.zip V35 qa/release/V35/manifest.json
   ```

4. 记录 deployment id 与状态，轮询到 `deployed`；保存发布回执到 `qa/release/V35/`。
5. 生产冒烟（只读优先，必要时创建并清理临时 QA 成员/任务）：根页 HTTP 200、角标 `v26`、未登录 API 401、安全头与静态白名单、负责人/普通成员登录隔离、看板与移动端无横向溢出；临时数据清理后核对表数据。
6. 若发布失败或发现阻断问题，按下一节回滚到 V34，并记录时间、操作人、原因。

> 本轮未执行第 1～5 步中的任何生产写入动作，也没有调用发布接口。

## 4. 回滚指引（未执行）

1. 先保存发布失败的页面元数据、deployment 回执与必要的数据库/发信器状态，避免回滚窗口重复发信。
2. 首选 QW Pages 控制台版本历史切回 **V34**；或在确认 V34 artifact 仍存在且状态可用后，用同一客户端调用 `page/your-workbench.example/publish` 并指定 `version: V34`。
3. 回滚后确认根页角标恢复为 `v25`、未登录 API 仍 401；V35 未新增表/列，软锁记录仍存 `settings`，回滚页面不会要求数据库回退。
4. 回滚只影响页面/服务端代码；本轮没有改发信器与计划任务，无需改回发信器。不要用旧数据库快照覆盖业务数据，除非另有明确的数据事故处置决定。
5. 回滚后重跑只读冒烟并补记结果。

## 5. 残余风险与发布前检查

- **本地隔离环境**：本轮没有生产发布后验收；真实 Supabase 的约束/并发、平台单实例行为、弱网与容量未验证。
- **软锁并发**：真实数据库上 `settings.key` 若无唯一约束，代码按 `acquired_at + token` 选胜者并清理败者，但尚未在真实环境做双窗口并发编辑验证；建议发布后用两个浏览器窗口复验一次。
- **可访问性 incomplete**：4 个状态 0 违规，但 3 个状态各 1 个 incomplete 仍需人工复核；Firefox/Safari/WebKit、真机与读屏软件未覆盖。
- **发信链路**：V35 未改发信器；真实 SMTP 批量发送、失败告警、计划任务在未登录/关机场景仍属既有风险，见 `qa/release-v34.md`。
- **Git 状态**：当前候选来自未提交工作树；正式发布前建议由负责人复核并提交/tag，避免后续工作树漂移导致候选包与仓库状态不一致。仓库无 remote；旧提交中的历史凭据风险仍按 V34 记录处理，不要把旧历史推到公开/共享远端。
