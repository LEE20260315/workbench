# 工作台体验改进记录（2026-12-23）

## 范围与已批准决策

本轮在既有上线前质量修复（见 [prelaunch-report.md](prelaunch-report.md)）之上，按用户批准的设计完成以下改进：

1. **优先级更直观**：任务用「高 / 中 / 低」文字徽标显示优先级，默认按优先级排序；负责人和主办人可在任务详情调整，协作人只读。
2. **主办人与协作人分离**：`owners` 只保留主办人，协作人进入独立字段 `collaborators`；普通成员仍可看到自己参与的任务，协作人可勾选自己的节点、评论、推进状态。
3. **编辑软独占**：负责人打开完整任务编辑时获取 3 分钟软锁，无操作自动过期；编辑、置顶、删除、节点状态和状态推进等写操作需通过锁校验，旧编辑者超时或被强释后持旧 token 写入返回 409，避免覆盖新内容。冲突时保留表单草稿、禁用保存，提供“复制我的草稿”和“查看最新内容”，不会静默覆盖或丢失正在填写的内容。
4. **负责人可强释锁**：负责人可强制释放任务编辑锁，并记录动态；冲突返回 423 并提示当前编辑人。
5. **两级折叠**：人员视图的任务节点默认展开、看板的任务节点默认收起（按视图分别记忆），节点按钮显示 `节点 已完成/总数` 进度；看板「已完成」列默认收起，展开状态记入 `localStorage`，刷新后保持。

## 实现位置

- 服务端：`app/server.js` —— 优先级校验与 `/api/task/priority`、主办/协作拆分、`/api/task/lock`、`heartbeat`、`release`、`force`、`beginTaskWrite()`、`acquireTaskLock()`、`heartbeatTaskLock()`、`releaseTaskLock()`。
- 前端：`app/index.html` —— 优先级文字徽标与调整按钮、协作人字段、锁心跳/关闭释放/冲突提示（草稿复制、最新内容查看）、任务节点进度与看板列折叠、`taskhead`/`task-actions` 结构调整。
- 测试：`tests/prelaunch/server_check.js`、`tests/prelaunch/ui_regression.py`、`tests/prelaunch/README.md`。

## 本轮验证结果（本地隔离环境）

| 检查 | 结果 | 说明 |
| --- | --- | --- |
| 服务端回归 | **20/20 PASS** | 新增 SRV-19 主办/协作与优先级权限；SRV-20 软锁获取、423 冲突、心跳、错误 token 409、成功后释放、强释、过期接管、旧 token 409 |
| 浏览器 E2E | **35/35 PASS** | 原有 27 项 + UI-24 优先级徽标/排序、UI-25 人员视图节点默认展开与进度折叠、UI-26 看板折叠持久化、UI-27 负责人改优先级、UI-28 编辑软锁冲突与释放、UI-29 协作人只读提示、UI-30 看板节点默认收起与进度、UI-31 冲突后草稿保留/复制/查看最新内容 |
| 可访问性 | **4 个页面状态 0 项违规** | axe-core 4.10.2；修复 nested-interactive 与 target-size 后复核，登录页 0 incomplete，其余状态各 1 个 incomplete 待人工复核 |
| 发信器本地回归 | **12/12 PASS** | 假 HTTP API + 假 SMTP，不连接真实服务 |
| 差异检查 | 通过 | `git diff --check` 无空白错误（仅 LF/CRLF 警告） |

复跑命令：

```powershell
node tests/prelaunch/server_check.js
$env:PYTHONIOENCODING='utf-8'
python tests/prelaunch/ui_regression.py
python tests/prelaunch/a11y_local.py
python tests/prelaunch/mail_check.py
```

产物：`qa/artifacts/regression_server.json`、`qa/artifacts/regression_ui.json`、`qa/artifacts/a11y_local.json`、`qa/artifacts/mail_check.json`。

## 边界与后续建议

- 以上结果均在**本机内存 PostgREST mock + 真实 `app/server.js` + Playwright Chromium** 环境验证；不替代生产发布后的真实登录/写入冒烟，也不验证真实数据库约束、多实例并发和网络分区。
- 本轮代码尚未部署到线上；V35 候选发布包与上线记录见 [release-v35.md](release-v35.md)。发布前建议按现有发布流程校验候选包，并在生产用负责人账号做一次只读/临时任务冒烟。
- 软锁记录存于 `settings` 表（不新增表/列），依赖带 `value` 条件更新的乐观并发；若真实数据库 `settings.key` 没有唯一约束，代码已对并发重复行按 `acquired_at + token` 选胜者并清理败者，但仍建议在真实环境做一次双窗口并发编辑验证。
- 仍有既有上线前报告列出的残余风险：单实例内存吊销/幂等/节流状态、真实 SMTP 批量发送与失败告警、Firefox/Safari/真机/读屏、容量/弱网/备份恢复演练等，详见 [prelaunch-report.md](prelaunch-report.md)「覆盖边界与残余风险」。
