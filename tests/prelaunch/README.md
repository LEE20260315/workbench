# 上线前测试脚本

**优先跑本地回归**：以下新脚本只在本机启动内存 PostgREST mock + 真实 `app/server.js`，不连接线上、不读生产口令、不写真实数据。旧的线上脚本仍保留供人工验收，但需要生产测试账号，会产生 `ZZZ_QA_*` 临时数据（当前版本已在本地验证了删除不留孤儿动态）。

## 本地回归（推荐，可重复）

```powershell
# 服务端：mock 数据库 + 真实 server.js，41 项权限/校验/会话/节点联动/审批治理/提醒口径/周报/通道测试
node tests/prelaunch/server_check.js

# 浏览器 E2E：Playwright Chromium，104 项（含多用户、优先级/协作/软锁、节点进度与折叠、节点联动完结/重开、已完成归档折叠与划线范围、管理视图归档切换、重开审批 UI、冲突草稿、CSV/XSS、键盘弹层、390/360px 手机几何与触屏、日期/状态展示与详情滚动焦点保持、弹层叠放顺序与审批入口文字化、分段切换指示器与过渡动效、成员编辑表单成员关系锁定、批量模式与复制为新任务、保存并继续新建、节点截止继承、提醒诊断面板与微信禁用文案、骨架屏、手机弹层下滑关闭）
$env:PYTHONIOENCODING='utf-8'
python tests/prelaunch/ui_regression.py

# 可访问性：axe-core 4.10.2，本地 4 个页面状态（需要联网取 CDN 的 axe-core）
python tests/prelaunch/a11y_local.py

# 发信器：完全本地假 HTTP API + 假 SMTP，不连接真实 SMTP
python tests/prelaunch/mail_check.py

# 行业通用发布门禁：axe/键盘/XSS/效能预算/静态结构/七档视口/版本与凭据（11 条）
python tests/prelaunch/release_gate.py
```

| 脚本 | 用途 | 写入范围 |
| --- | --- | --- |
| `server_check.js` | 服务端 API 冒烟、认证/会话撤销（含吊销持久化重启验证）、多用户越权矩阵、任务存在性、并发幂等、主办/协作拆分、优先级权限、主办人编辑权限边界与完结审批、成员编辑不得改成员关系（防删协作人变 solo 绕过完结审批）、编辑软锁与令牌 fencing、节点勾选驱动状态（自动完结/转完结审批/撤回/退回）、审批治理（节点未完成完结失效、重开审批、直接完结关闭待审、completed_at、超 24h 审批提醒） | 仅内存 mock |
| `mock_stack.js` | 给浏览器测试起本地栈：随机端口 mock PostgREST + 真实 `app/server.js` | 仅内存 mock；不读生产配置 |
| `ui_regression.py` | 负责人→成员→负责人的 Chromium E2E、共享浏览器交接、XSS/CSV、弹层键盘/焦点、移动端、优先级文字徽标/调整、节点进度与折叠（人员视图默认展开、看板默认收起）、节点勾完自动提交完结、已完成归档默认折叠/展开、完成后不显示逾期且划线不划人名、编辑软锁冲突后的草稿复制与最新内容查看 | 仅内存 mock；结束后停栈 |
| `a11y_local.py` | axe-core WCAG 2.0/2.1 A/AA 扫描（登录、人员、详情弹层、管理视图） | 只读；本地栈 |
| `mail_check.py` | 发信器显式模式、dry-run、假 SMTP 发送/确认失败不重复发、HTML 转义、增量通道（`--send-extra`）、周报（`--weekly`）、升级条目与任务级文案渲染 | 临时目录；不连接真实服务 |
| `release_gate.py` | 行业通用发射门禁：axe WCAG 2.1 A/AA 五态、键盘可达性、前端 XSS、首屏效能预算、静态结构、七档视口、版本与凭据一致性 | 只读；本地栈 |

产物写入 `qa/artifacts/`。本地测试账号只存在于内存 mock 中，不代表线上账号；不要把这些口令用于线上。

## 旧版线上人工验收脚本

这些脚本针对当前线上地址执行，**仅用于经确认的生产测试时段**；不要把口令写进脚本、报告或提交记录。

```powershell
$env:WB_QA_BOSS_CODE = '<负责人口令>'
$env:WB_QA_MEMBER_A_CODE = '<李嘉颖口令>'
$env:WB_QA_MEMBER_B_CODE = '<成员乙口令>'
$env:WB_QA_MEMBER_C_CODE = '<刘忠光口令>'
```

姓名默认取现有测试账号，可用 `*_NAME` 覆盖。

| 脚本 | 用途 | 写入范围 |
| --- | --- | --- |
| `api_qa.py` | 线上 API 冒烟、字段校验、多用户隔离与越权矩阵 | 创建并删除一个 `ZZZ_QA_*` 临时任务 |
| `ui_e2e.py` | 线上 Chromium 端到端、移动端、可访问性观察、CSV/XSS | 创建并删除一个 `ZZZ_QA_*` 临时任务 |
| `resilience_qa.py` | 线上并发重复提交、异常输入、幂等性（修复后仍需在预发重跑） | 创建并删除两个 `ZZZ_QA_*` 临时任务 |
| `a11y_axe.py` | 线上 axe-core WCAG A/AA 扫描 | 只读 |
| `browser_compat.py` | 本机 Microsoft Edge 冒烟（线上） | 只读 |

**数据残留警告（历史线上版本）：** 修复前的服务端在删除任务后会留下指向已删除任务的动态；当前本地 `server_check.js` 已验证删除不留孤儿动态、`/api/comment` 对不存在任务返回 404。线上旧数据是否需清理由有权限的维护者另行评估，测试脚本不负责清理历史数据。`ui_e2e.py` 会把含公式测试串的导出保存为 `task-export.probe.txt`（纯文本），不要把内容粘进表格软件。

## 覆盖边界

本地回归不验证真实 SMTP 收件、Windows 任务计划程序实际触发、Firefox/Safari/WebKit、真机及读屏软件，也不替代容量/压力、弱网/断网、备份恢复或独立预发环境的最终验收。详情见 `qa/prelaunch-report.md`。
