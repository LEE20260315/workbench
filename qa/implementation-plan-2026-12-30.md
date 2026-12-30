# 行政后勤工作台 · 全量优化工作实施书

- 文档版本：**1.2（2026-12-30）**
  - 变更：写入 9 项决策的**建议与理由**；D-06 已定（不使用企业微信群机器人）→ F4 取消、F6 改为并入 F7、F8 走禁用方案；D-09 建议暂不做 → F10 取消；新增可选任务 E6「复制为新任务」。
- 基线：页面 **V1.16 (2026-12-30)** / 制品 **V66**；回归 server_check **35/35**、ui_regression **73/73**、mail_check **12/12**
- 仓库：`D:\ProofOps\repos\workbench-admin`（`app/index.html` 1576 行、`app/server.js` 1519 行）
- 线上 `https://8u2e7d4y.qwenwork.host/`
- 适用范围：功能自动化、交互设计、UI（桌面 + 手机）全部优化项
- 文档目的：把已确认的问题与建议拆成**可直接执行、不可自由发挥**的任务卡。任何未在本文件写明的改动，一律不做。

---

## 0. 执行纪律（硬约束，违反即视为任务失败）

1. **只做本文档列出的改动**。发现文档没写的"顺手可优化点"，写进 `qa/open-questions.md` 并停止，不得自行修改。
2. **不得新增依赖**：`app/package.json` 的 `dependencies` / `devDependencies` 不得新增任何包；不得引入第三方日期库、UI 库、图标库。
3. **不得执行任何数据库 DDL**（建表、加列、改类型）。唯一可能需要 DDL 的任务是 F9，且必须先拿到负责人书面批准（当前建议不批准）。
4. **不得放宽权限与审批语义**：`memberRelationGuard`（`app/server.js:343`）、`canEditTask`（`:335`）、`taskSolo`（`:323`）、`createTaskApproval`（`:281`）、`closePendingComplete`（`:382`）以及完结/发布/删除/重开审批链路一律不得改动或绕过。
5. **不得删除既有功能、既有文案语义、既有回归用例**。测试与实现冲突时改实现；确需改测试断言，必须在提交信息里写明理由。
6. **不得新增全局 CSS 覆盖**：所有手机端样式改动必须放在既有 `@media(max-width:640px)` 块（`app/index.html:535-603`）内；桌面/通用样式在 `<style>` 末尾追加**带任务编号注释**的规则；不得修改 `:root` 主题变量取值。
7. **动效规范**：新增过渡只允许 `opacity` / `transform` / `width` / `height` / `grid-template-rows`；时长 0.18s–0.34s，缓动 `var(--ease)`；必须同时提供 `@media (prefers-reduced-motion:reduce)` 关闭分支。
8. **不得泄露敏感信息**：任何 UI、日志、测试产物、提交信息中不得出现口令、SMTP 授权码、`anon_key`、`app_secret`、成员邮箱明文列表。
9. **编码**：所有文件 UTF-8（无 BOM，除非该文件原本带 BOM）；不得改动 `sender/run-send-daily-hidden.vbs` / `run-send-daily-task.cmd` 的编码。
10. **每个任务卡单独 git commit**（信息格式：`fix(A1): 手机看板右侧标签被裁 8px`），便于逐条回滚；不得把多个任务合并成一个提交。
11. **每批发布前必须**：`node --check app/server.js` → `node tests/prelaunch/server_check.js` → `python tests/prelaunch/ui_regression.py` → `python tests/prelaunch/mail_check.py`（涉及发信时）全绿；任一红则停止发布。
12. **不得改动**：线上域名、`SITE_URL`、计划任务名 `QW-AdminWorkbench-DailyReminder`、`sender/reminder_config.json` 的现有键名与语义、版本号规则（见第 11 章）。
13. **UI 文案**：中文简体，与现有语气一致；不得新增 emoji（现有界面已有的保留）；不得把"负责人/主办/协作"改名为其他词。
14. **遇到与本文档描述不符的现状**（行号漂移、代码已变、结构不同）：**停下来报告**，不要猜测着改。行号允许 ±5 行漂移；超出即报告。
15. **不得给 POST 请求加自动重试**（`app/index.html:1465` 已用 `Idempotency-Key` 做幂等，重试会破坏审批与幂等语义）。
16. **不得接入任何微信推送通道**（D-06 已定）：不得使用企业微信群机器人、不得使用任何非官方微信协议/外挂/抓包方案。

---

## 1. 事实基线与锚点

### 1.1 精确锚点索引（2026-12-30 已逐条核验）

**`app/index.html` · CSS**

| 行 | 选择器 / 内容 | 关键值 |
| --- | --- | --- |
| 87 | `.stats` | `display:flex;gap:8px;margin:8px 0 12px` |
| 91 | `.stats span` | `font-size:11px` |
| 101 | `.task-meta` | `font-size:11px;line-height:1.5` |
| 113 | `.node-date` | `font-size:11.5px` |
| 123 | `.colhd` | `display:flex;align-items:center;gap:8px;margin:2px 0 14px;font-size:15px`（**无 padding**） |
| 126 | `.pill` | `font-size:10.5px` |
| 132 | `.ver` | `font-size:10px` |
| 133 | `.tag` | `font-size:11px` |
| 135 | `.empty` | `padding:26px;font-size:13px` |
| 178 | `.cmtbadge` | `font-size:10.5px` |
| 194 | `.tt.clkrow` | `margin:0 -8px;padding:0 8px` |
| 210 | `.dgrid` | `repeat(auto-fit,minmax(130px,1fr));gap:12px` |
| 212 | `.dgrid span` | `font-size:11.5px` |
| 214 | `.dsec` | 分组标题样式（已存在，可复用） |
| 219 | `.cmtin` | 沟通输入框样式 |
| 232 | `.closedvia-tag` | `font-size:10.5px` |
| 235 | `.assign-btn` | `font-size:11px` |
| 238 | `.newassign-tag` | `font-size:10.5px` |
| 251 | `.act-t` | `font-size:11.5px` |
| 358 | `.col-body` | `display:grid;grid-template-rows:1fr;transition:grid-template-rows .28s` |
| 360 | `.col-body>.col-inner` | `min-height:0;overflow:hidden` |
| 367 / 372 | `.archhd` / `.arch-body` | 归档折叠（动效依赖，勿改） |
| 408 / 598 | `.pw-barhint` | 桌面显示；≤640px `display:none` |
| 420 | `.pw-pin` | 置顶按钮基线 |
| 425 | `.pw-pcat` | `font-size:11px` |
| 426 / 428 | `.pw-stats` / `.pw-stats span` | 三列 grid / `font-size:10.5px` |
| 429 | `.pw-pills` | `height:24px;min-height:24px;overflow:hidden` |
| 430 | `.pw-urgwrap` | `min-height:42px` |
| 435 | `.pw-urg-l2` | `font-size:10.5px;white-space:nowrap` |
| 438 | `.pw-foot` | `font-size:11px` |
| 442 | `@media(pointer:coarse)` | `.pw-handle{display:none}` |
| 454 | `.apprn` | 基线 `display:none`（10.5px 在移动端块内） |
| 523-533 | `@media (hover:none)` | 触屏去 hover 块 |
| 535-603 | `@media(max-width:640px)` | **手机端唯一改动区** |
| 572 | 手机端输入类 | 统一 `font-size:16px`（防 iOS 放大，勿破坏） |
| 592-596 | 手机端 `.node` / `.foldbtn` / `.pinbtn` / `.pri-opt` | `min-height:46px` / `44px` / `44px` / `36px` |

**`app/index.html` · HTML 结构**

| 行 | 内容 |
| --- | --- |
| 627 / 630 / 632 | `#btnMore` / `#moreMenu` / `#mmAdd` |
| 638 | `.segmented`（人员/看板/管理 页签） |
| 644 | `#toolbar` |
| 645 | `.railhead` + `.rlabel`（文案"筛选 · 全局"） |
| 646 | `#railnav` |
| 651 | `#q` 搜索框 |
| 652 / 653 / 654 / 655 | `#fOwner` / `#fCat` / `#fStatus` / `#fSort`（`onchange="onFilter()"` / `onSort()`） |
| 656 / 657 / 658 | `#qclear` / `#qcount` / `.tspacer` |
| 659 | `<button class="mini ghost" onclick="exportCSV()">⬇ 导出 CSV</button>` |
| 661 | `<div id="app"><div class="empty">加载中…</div></div>` |
| 664 | `#bottomnav` |
| 693 / 704 / 710 / 728 | `#mTask` / `#t_due` / `#tNodes` / mTask 底部（`#t_save`，`onclick="saveTask()"`） |
| 753 | `#f_wx`（"接收微信汇总（负责人）"） |

**`app/index.html` · JS**

| 行 | 函数 / 内容 |
| --- | --- |
| 785 | `let MODAL_STACK=[],MODAL_FOCUS=null,…` |
| 791 | `saveFilters()`（`localStorage.wb_filters`） |
| 798 | `api(path,opt)`（无超时/重试） |
| 799 | `toast(msg,ms)` |
| 805 | `syncUI()`（按 `ROLE==='boss'` 控制按钮显隐） |
| 808 | `load(keepScroll)`（失败仅渲染文字） |
| 860 | `setView(v,el)`（成员 `admin` 回落 `people`） |
| 868 | `taskDueTag(t,td)` |
| 874 | `dueDateText(due)` |
| 878 | `matchQ(t)` |
| 881-887 | `render()`；`:886` 成员过滤 `ROLE==='boss'\|\|m.id===DATA.me` |
| 882 | `populateFilters()` 调用处 |
| 908-926 | `peopleMemberBody()`；`:911` `<div class="stats">` |
| 927 | `peopleModeSegHtml()`（`aria-label="人员视图显示模式"`） |
| 928-935 | `renderPeople()`（成员走 `.grid` 单卡） |
| 956-978 | `renderPeopleWall()`；`:968` 卡片模板（含 `.pw-handle`、`.pw-pin`） |
| 981 | `flipPeopleGrid(mutate)` |
| 999 | `resetPeopleOrder()` |
| 1000 | `pinPeopleMember(id)`（只 unshift 到最前） |
| 1001 | `orderedPeopleIds()` |
| 1008-1011 | 拖拽（仅 HTML5 drag，无 touch） |
| 1025-1042 | `renderBoard()`；`:1030` 列卡（含 `style="margin-bottom:16px"`、`<div class="colhd" role="button">`）；`:1037` 任务行 |
| 1047-1064 | `renderAdmin()`；`:1052` `#btnAdminDone`；`:1061` 成员行（`noE` 判定含 `@example.com`）；`:1062` "邮件提醒管理"区块；`:1065` `toggleAdminDone()` |
| 1154 / 1155 / 1156 | `matchF` / `onFilter` / `onSort` |
| 1189 | `exportCSV()`（`:1195` 导出含 `t.start_date`） |
| 1279 | `addComment(id)` |
| 1288-1326 | `openDetail()`；`:1304` 标题栏"✕ 关闭"；`:1307` dgrid；`:1314` `<input id="cmtInput">`；`:1317` 底部操作条（第二个"关闭"）；`:1325` Enter 发送 |
| 1330 | `openBox(x,opts)` |
| 1356 | `requestCloseModal(x)` |
| 1382 | `askConfirm(o)` |
| 1405 | `nodeRowForm(nd,ms)`（节点行；日期输入 `class="ndue"`） |
| 1407 | `addNode()` |
| 1410 / 1421 | `openTask(id)` / `buildTaskForm(t,id)` |
| 1450 / 1465 | `saveTask()` / 提交（带 `Idempotency-Key`） |
| 1466-1467 | `delTask(id,btn)`（**已有** `askConfirm`，danger:true） |

**`app/server.js`**

| 行 | 内容 |
| --- | --- |
| 139 / 140 / 141 | `bjDate()` / `addDays(s,n)` / `diff(a,b)`（返回天数） |
| 261 | `getApprovals()` |
| 281 | `createTaskApproval(v,kind,t,d,payload)` |
| 323 / 335 / 343 | `taskSolo` / `canEditTask` / `memberRelationGuard` |
| 382 | `closePendingComplete(...)` |
| 441-461 | `buildDraft(b,v)`（**无 `start_date`**；`:447` 节点 `due_date: n.due_date \|\| null`） |
| 465-480 | `persistDraft(actor,d,actionLabel)` |
| 491 | `assemble()` |
| 537 / 563 / 694 | `filterFor` / `computeUnreadComments` / `computeAssignUnseen` |
| 755-823 | `computeReminders(v)`：`:757` `today`/`warn=addDays(today,1)`；`:758` `pool`；`:767` 跳过 `done` 与 `closingIds`；`:772-777` 节点 due ≤ 明天；`:779` 任务级**仅逾期**；`:785-792` 新分派；`:797-801` 未读沟通；`:802-808` 负责人超 24h 待审；`:809` `if (entries.length)`；`:810-816` `plain` 文案拼接；`:818` `items.push`（含 `wechat_notify`） |
| 825-837 | `pendingForSend()`：`:827` 硬编码 `channel=eq.email`；`:829` `isReal`（箭头函数，排除 `@example.com`）；`:831-835` `excluded` 三种原因；`:836` 过滤 |
| 985 / 986 / 987 / 988 | `/api/reminders/preview` / `/api/pending` / `/api/confirm` / `/api/confirm/reset` |
| 994 | `/api/node/toggle` |
| 1022 / 1023 / 1036 / 1062 | `/api/member/add` / `/api/task/add` / `/api/task/delete` / `/api/task/update`（字段白名单，**无 `start_date`**） |
| 1181 / 1299 | `/api/task/pin` / `/api/task/status` |

**`sender/`**

| 位置 | 内容 |
| --- | --- |
| `send_daily.py:35` | `parse_mode(argv)`（模式必须显式） |
| `send_daily.py:152-154` | `confirm_sent(site,hdr,member_id,channel="email")` |
| `send_daily.py:186` | `state_key(today, member_id, channel="email")` |
| `send_daily.py:263` | `main(argv=None)` |
| `send_daily.py:466-484` | 汇总回执 `summary_mode` 逻辑 |
| `reminder_config.json` | `site`/`boss_name`/`boss_code`/`smtp_host`/`smtp_port`/`smtp_user`/`smtp_pass`/`owner_email`/`summary_mode` |
| 计划任务 | `QW-AdminWorkbench-DailyReminder`，每天 08:30，`Interactive`+`StartWhenAvailable`，动作 `wscript.exe run-send-daily-hidden.vbs` |

### 1.2 实测证据（2026-12-30，本地 mock 栈）

- 视口：1440×900、1280×720、768×1024、390×844、360×640；五档 `documentElement.scrollWidth - innerWidth = 0`。
- 390×844 人员视图：文本元素 10px×16、10.5px×11、11px×27。
- 390×844 看板：`.col-inner` scrollWidth 336 / clientWidth 328（8px 裁切）；`.colhd` 高 26；`.tt.clkrow` 宽 344。
- 390×844 人员视图：`恢复默认` 72×26、`pw-pin` 58×40、`.pw-seg button` 高 40。
- 390×844 管理页：`#btnAdminDone` 84×26、`.a-title` 高 24、`.a-ops button` 86×40。
- 390×844 详情：`.pri-opt` 47×36。
- `.pw-handle` 在 390 / 360 / 768（触屏）下 `display:none`；1440 / 1280 下 `display:block`。
- 底部导航（390）：`top 780 / bottom 834 / left 12 / right 266`，距视口底 10px。
- 成员账号（张三）登录：`.pw-card` 数量 0；导航项 `["人员","看板"]`；顶栏 `["今日提醒","我的申请","＋ 发起/分派工作","⚙ 设置","⏻ 退出"]`。
- 线上只读抽查（2026-12-30）：8 个启用账号中 6 个真实邮箱、2 个 `@example.com`；任务 33 条（done 17 / doing 10 / todo 5 / review 1）；待审 0 条；任务 #1076 创建于 09:34（晚于 08:30 发信），其"今天截止"节点当天未进邮件；任务 #1059 有 4 个节点 `due_date` 为空。

---

## 2. 任务总览

| 编号 | 标题 | 优先级 | 批次 | 依赖 | 决策 |
| --- | --- | --- | --- | --- | --- |
| A1 | 手机看板右侧标签被裁 8px | P0 | A | — | — |
| A2 | 触屏端"我的顺序"无排序入口 | P0 | A | — | D-01 建议 A |
| A3 | 手机端热区 < 44px（4 处） | P0 | A | — | — |
| A4 | 手机端 10–11px 文字放大 | P0 | A | — | — |
| A5 | 请求超时 / 失败重试 / 离线提示 | P0 | A | — | — |
| A6 | 日期显示中文 + 快捷选项 | P0 | A | — | — |
| B1 | 手机端筛选收进"筛选"弹层 | P0 | B | A3 | — |
| B2 | 手机端导出 CSV 移入"⋯"菜单 | P0 | B | — | — |
| B3 | 手机端统计块压缩 | P0 | B | A4 | — |
| B4 | 手机端人员视图工具条精简 | P1 | B | A3、B1 | — |
| B5 | 手机端卡片"置顶"降噪 | P1 | B | A2 | **已取消（随 A2 实施偏差）** |
| C1 | 成员端隐藏"人员"页签与三套导航 | P0 | C | — | D-03 建议 A |
| C2 | 成员端"我的工作"视图 | P0 | C | C1、B3 | — |
| C3 | 成员端隐藏无意义筛选与导出 | P0 | C | C1 | — |
| C4 | 成员端桌面布局宽度 | P1 | C | C2 | — |
| D1 | ≥1200px 看板四列并排 | P1 | D | — | — |
| D2 | 任务行显示主办人 | P1 | D | — | — |
| D3 | 空列紧凑 | P2 | D | — | — |
| D4 | 排序语义改名 | P2 | D | — | — |
| D5 | 详情去掉底部"关闭" | P1 | D | — | — |
| D6 | 沟通输入框改多行 | P1 | D | — | — |
| D7 | 详情信息栅格排版 | P2 | D | — | — |
| E1 | 批量操作（推进/置顶/删除） | P1 | E | — | — |
| E2 | "保存并再添一条" | P1 | E | — | — |
| E3 | 节点截止默认继承任务截止 | P1 | E | — | D-04 建议 A |
| E4 | 新建时禁用"已完成" | P2 | E | — | — |
| E5 | 管理页删除按钮降噪 | P2 | E | — | — |
| E6 | 复制为新任务（**可选**，待批准） | P2 | E | — | D-10 建议做 |
| F1 | 任务级"今天/明天到期"进提醒 | P1 | F | — | — |
| F2 | 逾期 ≥3 天抄送负责人 | P1 | F | F1 | — |
| F3 | 16:30 增量提醒（新分派/新沟通） | P1 | F | — | D-05 建议 A |
| F4 | 微信群推送 —— **已取消** | — | — | — | D-06 **已定 B（不做）** |
| F5 | 周报自动生成 | P2 | F | — | — |
| F6 | 漏发可见性（并入 F7，不新增计划任务） | P2 | F | F7 | — |
| F7 | 示例邮箱治理 + 提醒诊断面板 | P1 | F | — | — |
| F8 | `wechat_notify` 禁用并改文案 | P2 | F | — | D-07 建议 B |
| F9 | 周期任务模板（**需 DDL**） | — | — | — | D-08 建议 B（不批准，禁止实施） |
| F10 | 到期自动转"进行中" —— **建议取消** | — | — | — | D-09 建议不做 |
| G2 | 骨架屏 | P2 | G | — | — |
| G3 | 手机 bottom sheet 下滑关闭 | P2 | G | — | — |

**批次发布建议**：**A+B+C 合成一次发布（V1.17 / V67）**；**D+E（含 E6，若批准）第二次（V1.18 / V68）**；**F 批次 = F1/F2/F3/F5/F6/F7/F8，第三次（V1.19 / V69）**；**G 并入第二或第三次**。A 批次内可分多次提交，但只发布一次。

---

## 3. 批次 A · 缺陷修复

### A1 手机看板右侧标签被裁 8px

- **现状与证据**：`.tt.clkrow`（`:194`）用 `margin:0 -8px;padding:0 8px` 做 hover 背景外扩；父级 `.col-inner`（`:360`）是 `overflow:hidden`。390 宽实测 scrollWidth 336 > clientWidth 328，右侧 8px 被裁，"协作/独立"标签贴到卡片内边缘。桌面端不裁。
- **目标**：≤640px 下 `.col-inner` 无横向溢出，右侧标签距卡片内缘 ≥14px。
- **步骤**：
  1. 在 `@media(max-width:640px)` 块末尾追加：
     ```css
     /* A1：手机端取消任务行负外边距，避免被 .col-inner 裁切 */
     .tt.clkrow{margin:0;padding:0 6px}
     ```
  2. 在既有 `@media (hover:none)` 块（`:523-533`）内追加，消除触屏点击后 hover 背景粘住：
     ```css
     .tt.clkrow:hover{background:transparent}
     ```
  3. 不要改 `.col-inner` 的 `overflow:hidden`（列折叠动画 `.col-body` `:358` 依赖它）。
- **验收**：UI-53 —— 390×844 看板下所有 `.col-inner` 满足 `scrollWidth <= clientWidth + 1`；右侧 `.pill-nt` 的 `right` ≤ 卡片 `right - 14`。
- **禁止**：不得改桌面端 `.tt.clkrow` 取值；不得给 `.col-inner` 加 `overflow-x:auto`。
- **回滚**：单条 CSS，`git revert` 该提交。

### A2 触屏端"我的顺序"无排序入口

- **现状与证据**：拖拽只监听 `dragstart/dragover/drop/dragend`（`:1008-1011`），无 touch；`.pw-handle` 在 `pointer:coarse` 下 `display:none`（`:442`）。触屏只剩 `pinPeopleMember()`（`:1000`）能把人移到最前，**无法移到中间位置**。`.pw-barhint` 文案仍写"拖 ⠿ 或点 ↑ 调整顺序"。
- **目标**：触屏端可把任意成员上移/下移一位；桌面端行为不变。
- **决策 D-01 → 建议 A（卡片底部顺序条）**，理由见第 12 章。
- **步骤（方案 A）**：
  1. `renderPeopleWall()` 卡片模板（`:968`）中，在 `.pw-foot` 之后、`.pw-card` 结束前插入（**必须在 `pw-bodybtn` 这个 `</button>` 之后**，避免 button 嵌套）：
     ```html
     <div class="pw-order" aria-label="调整成员顺序">
       <button type="button" class="pw-move" aria-label="将 ${esc(m.name)} 上移一位" onclick="event.stopPropagation();movePeopleMember(${m.id},-1)">↑</button>
       <button type="button" class="pw-move" aria-label="将 ${esc(m.name)} 下移一位" onclick="event.stopPropagation();movePeopleMember(${m.id},1)">↓</button>
     </div>
     ```
  2. `<style>` 末尾追加：
     ```css
     /* A2：触屏端成员顺序条 */
     .pw-order{display:none;gap:6px;margin-top:6px}
     .pw-move{flex:1;min-width:44px;min-height:44px;padding:0;border-radius:10px;font-size:15px;line-height:1}
     @media(pointer:coarse){.pw-order{display:flex}}
     ```
  3. 在 `pinPeopleMember`（`:1000`）之后新增函数（复用 `orderedPeopleIds()` `:1001`、`flipPeopleGrid()` `:981`、`savePeoplePrefs()`）：
     ```js
     function movePeopleMember(id,dir){const ids=orderedPeopleIds();const i=ids.indexOf(+id);const j=i+dir;if(i<0||j<0||j>=ids.length)return;const arr=ids.slice();const t=arr[i];arr[i]=arr[j];arr[j]=t;flipPeopleGrid(()=>{PEOPLE_ORDER=arr;PEOPLE_SORT_MODE='manual';savePeoplePrefs();render()})}
     ```
  4. `.pw-barhint` 文案改为：`点卡片看明细 · 拖 ⠿（手机用 ↑↓）或点 ↑ 调整顺序`。
- **实施偏差（v1.3，2026-12-30，已验收）**：原方案在顺序条放 ↑/↓/⤒ 三个按钮并隐藏 `.pw-pin`。实施时发现这会**打破既有门禁 MOB-07**（该用例断言"390 触屏点 `.pw-pin` 置顶可用"），属回归。为保留原置顶入口且不重复提供同一能力，最终实现为：顺序条只放 ↑/↓ 两个按钮，`.pw-pin` 在触屏下**保持可见可用**，MOB-07 与 UI-54 同时通过（UI-54 断言 `pins>=1`）。B5「置顶按钮降噪」因此**无需实施**。
  5. 同步改 `tests/prelaunch/ui_regression.py`：UI-49 的详情截止日期断言由"完全相等"改为"去掉（周X）后相等"（A6 引入星期后缀）。
- **验收**：UI-54 —— 390×844 人员卡墙：`.pw-order` 可见且每个按钮 ≥44×44；点"下移"后该卡在 DOM 中顺序后移一位、刷新后保持（`localStorage.wb_people_order`）；首张卡"上移"、末张卡"下移"点击后无变化且不报错；桌面 1440 下 `.pw-order` 不可见、拖拽仍可用。
- **禁止**：不得删除 `pinPeopleMember` / `resetPeopleOrder`（`:999`）；不得改 `PEOPLE_ORDER` 存储键名；不得改 `flipPeopleGrid` 动效实现。
- **风险**：卡片高度增加约 50px，手机首屏可见卡片减少 1 张（由 B3 补偿）。

### A3 手机端热区 < 44px（4 处）

- **现状与证据**（390 宽实测）：`恢复默认` 72×26、`#btnAdminDone`（`:1052`）84×26、`.colhd` 高 26、`.pri-opt` 47×36。
- **说明**：`.colhd` 基线（`:123`）**没有 padding**，实测 26px 来自内容行高；标记为 `<div class="colhd" role="button">`（`:1030`）。
- **步骤**（全部追加到 `@media(max-width:640px)` 块末尾）：
  ```css
  /* A3：手机端补足触控热区 */
  .pw-bar .mini.ghost{min-height:44px;padding:10px 14px}
  #btnAdminDone{min-height:44px;padding:10px 14px}
  .colhd{min-height:44px;padding:10px 4px}
  .pri-opt{min-height:44px;min-width:56px}
  ```
  `.colhd` 加 padding 后若标题文字换行，**只在 ≤640px 块内**补 `.colhd{white-space:nowrap}`；不得改 `:123` 基线。
- **验收**：UI-55 —— 390×844 下上述 4 类元素 `getBoundingClientRect().height >= 44`。
- **禁止**：不得改桌面端尺寸；不得把 `min-height` 写进桌面规则（会破坏 `.col-body` 的 grid 行高计算）。
- **风险**：看板列头变高，折叠/展开动画需目视确认无跳动。

### A4 手机端 10–11px 文字放大

- **现状与证据**：390 宽人员视图实测 10px×16、10.5px×11、11px×27 处。
- **目标**：≤640px 下 `#app` 内所有含文本元素 computed `font-size` ≥ 11px；重点类 ≥12px。
- **现状值与锚点**：

  | 选择器 | 行 | 现值 | 目标 |
  | --- | --- | --- | --- |
  | `.ver` | 132 | 10px | 11px |
  | `.apprn` | 454（移动端块内 10.5px） | 10.5px | 11px |
  | `.pill` | 126 | 10.5px | 12px |
  | `.cmtbadge` | 178 | 10.5px | 12px |
  | `.closedvia-tag` | 232 | 10.5px | 12px |
  | `.newassign-tag` | 238 | 10.5px | 12px |
  | `.pw-stats span` | 428 | 10.5px | 12px |
  | `.pw-urg-l2` | 435 | 10.5px | 12px |
  | `.tag` | 133 | 11px | 12px |
  | `.assign-btn` | 235 | 11px | 12px |
  | `.stats span` | 91 | 11px | 12px |
  | `.task-meta` | 101 | 11px | 12px |
  | `.pw-pcat` | 425 | 11px | 12px |
  | `.pw-foot` | 438 | 11px | 12px |
  | `.node-date` | 113 | 11.5px | 12px |
  | `.dgrid span` | 212 | 11.5px | 12px |
  | `.act-t` | 251 | 11.5px | 12px |
  | `.pw-pin` | 420（移动端 11px） | 11px | 12px |

- **步骤**：
  1. `@media(max-width:640px)` 块末尾追加（**只改字号**）：
     ```css
     /* A4：手机端最小字号 */
     .pill,.tag,.cmtbadge,.closedvia-tag,.newassign-tag,.assign-btn,.stats span,.pw-stats span,.pw-urg-l2,.pw-pcat,.pw-foot,.task-meta,.node-date,.dgrid span,.act-t,.pw-pin{font-size:12px}
     .ver,.apprn{font-size:11px}
     ```
  2. 同步调整受影响容器（**必须一起改，否则文字被裁**）：
     ```css
     .pw-pills{height:26px;min-height:26px}
     .pw-urgwrap{min-height:44px}
     ```
  3. 目视回归手机端卡墙 4 张卡与 1 个看板任务行，确认无文字被 `overflow:hidden` 裁掉。
- **验收**：UI-56 —— 390×844 遍历 `#app` 内含文本元素：`font-size >= 11`；重点类 `>= 12`；`.pw-pills` / `.pw-urg` 内无 `scrollWidth > clientWidth + 2`。
- **禁止**：不得改桌面字号；不得改 `--sans`/`--serif` 字体栈；不得改卡片列数（2 列保持）。

### A5 请求超时 / 失败重试 / 离线提示

- **现状与证据**：`api()`（`:798`）无 `AbortController`、无重试；`load()`（`:808`）失败只显示文字，无重试入口。
- **目标**：请求 15s 超时并给中文提示；bootstrap 失败有"重试"按钮；断网/恢复有 toast。
- **步骤**：
  1. 改写 `api()`，**保留 401 处理与 `e.code/e.lock/e.status` 字段**：
     ```js
     function api(path,opt){opt=opt||{};opt.headers=Object.assign({'Content-Type':'application/json'},opt.headers||{});if(TOKEN)opt.headers['Authorization']='Bearer '+TOKEN;
       const ms=(opt&&opt.timeout)||window.__apiTimeoutMs||15000;const ctl=new AbortController();const tm=setTimeout(()=>ctl.abort(),ms);
       const o=Object.assign({},opt,{signal:ctl.signal});
       return fetch(path,o).then(async r=>{if(r.status===401){needLogin();throw new Error('登录失效')}const d=await r.json().catch(()=>({}));if(!r.ok){const e=new Error(d.error||('请求失败 '+r.status));e.code=d.code;e.lock=d.lock;e.status=r.status;throw e}return d})
         .catch(e=>{if(e&&e.name==='AbortError')throw new Error('请求超时，请检查网络后重试');throw e})
         .finally(()=>clearTimeout(tm))}
     ```
     `window.__apiTimeoutMs` 仅供测试覆盖，生产不设置。
  2. `load()` 的 `.catch` 改为：
     ```js
     .catch(e=>{app.innerHTML='<div class="empty">加载失败：'+esc(e.message)+'<div style="margin-top:12px"><button type="button" class="mini" onclick="load()">重试</button></div></div>'})
     ```
  3. 脚本末尾（`boot` 附近）追加：
     ```js
     window.addEventListener('offline',()=>toast('网络已断开'));
     window.addEventListener('online',()=>{toast('网络已恢复');if(!MODAL_STACK.length&&TOKEN)load(true)});
     ```
     **必须**保留 `!MODAL_STACK.length`（`:785`）判断，避免弹层打开时重渲染冲掉用户输入。
- **验收**：UI-57 —— ① `page.route('**/api/bootstrap', r=>r.fulfill({status:500,body:'{"error":"boom"}'}))` 后断言出现"重试"按钮，点击后恢复；② 设 `window.__apiTimeoutMs=300` 且 bootstrap 延迟 2s，断言出现"请求超时"；③ `context.setOffline(true)` 后断言"网络已断开" toast。
- **禁止**：**不得**给 POST 加自动重试；不得改 401 行为；不得移除 `needLogin()`。

### A6 日期显示中文 + 快捷选项

- **现状与证据**：`t_due` 是原生 `<input type=date>`（`:704`），显示格式由浏览器决定（截图 `01/02/2027`）；详情 `:1307` 用 `String(t.due_date).slice(0,10)`。
- **目标**：选中后有中文回显（含星期）与快捷按钮；详情页截止日期带中文星期。
- **步骤**：
  1. **不得**尝试修改 `<input type=date>` 显示格式（CSS/属性均无效），**不得**改成 `type=text`（会失去移动端原生选择器）。
  2. 在 `:704` 的 `div` 内、`input` 之后追加：
     ```html
     <div class="datequick" id="t_due_quick">
       <button type="button" class="mini ghost" onclick="setDueQuick(0)">今天</button>
       <button type="button" class="mini ghost" onclick="setDueQuick(1)">明天</button>
       <button type="button" class="mini ghost" onclick="setDueQuick('fri')">本周五</button>
       <button type="button" class="mini ghost" onclick="setDueQuick('mon')">下周一</button>
       <button type="button" class="mini ghost" onclick="setDueQuick(null)">清除</button>
     </div>
     <div class="hint" id="t_due_echo"></div>
     ```
  3. 新增函数（放在 `addNode`（`:1407`）之前）：
     ```js
     function weekdayCN(d){if(!d)return '';const dt=new Date(String(d).slice(0,10)+'T00:00:00');return isNaN(dt.getTime())?'':'周'+'日一二三四五六'[dt.getDay()]}
     function dueEcho(){const v=t_due.value;const el=document.getElementById('t_due_echo');if(el)el.textContent=v?('已选：'+v+'（'+weekdayCN(v)+'）'):'未设截止'}
     function setDueQuick(k){const base=new Date((DATA&&DATA.today?DATA.today:new Date().toISOString().slice(0,10))+'T00:00:00');let d=null;
       if(k===0||k===1){d=new Date(base);d.setDate(d.getDate()+k)}
       else if(k==='fri'){d=new Date(base);d.setDate(d.getDate()+(((5-d.getDay())%7+7)%7||7))}
       else if(k==='mon'){d=new Date(base);d.setDate(d.getDate()+(((1-d.getDay())%7+7)%7||7))}
       t_due.value=d?(d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0')):'';dueEcho()}
     ```
     语义：今天已是周五/周一时取**下一个**（`||7`），避免出现过去日期。
  4. `t_due` 加 `onchange="dueEcho()"`；`openTask()`（`:1410`）与 `buildTaskForm()`（`:1421`）填值后各调用一次 `dueEcho()`。
  5. 详情 `:1307` 的截止日期改为：`${t.due_date?esc(String(t.due_date).slice(0,10))+'（'+weekdayCN(t.due_date)+'）':'未设截止'}`。
  6. CSS 追加：`.datequick{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}`；≤640px 块内 `.datequick .mini{min-height:44px;flex:1 1 30%}`。
- **验收**：UI-58 —— 打开表单点"明天"后 `t_due.value` 等于 `DATA.today + 1 天` 且 echo 含"周"；点"清除"后 value 空且 echo 为"未设截止"；详情截止日期含"（周X）"。
- **禁止**：不得改 `dueDateText()`（`:874`）与 `taskDueTag()`（`:868`）的既有文案；不得引入日期库。

---

## 4. 批次 B · 手机首屏与信息密度

### B1 手机端筛选收进"筛选"弹层

- **现状与证据**：390×844 下 `#toolbar`（`:644`）内搜索框 + 4 个 `.fsel`（`:652-655`）+ 导出按钮（`:659`）占约 250px，人员视图首屏只剩约 1.5 张卡。
- **目标**：≤640px 首屏只保留"搜索框 + 筛选按钮"一行；筛选在底部弹层内完成。
- **步骤**：
  1. 新增弹层（放在 `#mUnread` 之后）：
     ```html
     <div class="modal" id="mFilter" role="dialog" aria-modal="true" aria-labelledby="fltTitle"><div class="box" style="max-width:460px">
       <div class="box-hd"><div class="bh-main"><h3 id="fltTitle">筛选</h3></div><button type="button" class="close" aria-label="关闭筛选" onclick="closeBox('mFilter')">✕ 关闭</button></div>
       <div class="box-bd">
         <label>相关人员</label><select class="fsel" id="sf_owner"></select>
         <label>类别</label><select class="fsel" id="sf_cat"></select>
         <label>状态</label><select class="fsel" id="sf_status"><option value="">全部状态</option><option value="todo">待开始</option><option value="doing">进行中</option><option value="review">待验收</option><option value="done">已完成</option></select>
         <label>任务排序</label><select class="fsel" id="sf_sort"><option value="pri">↕ 任务：按优先级</option><option value="due">↕ 任务：按截止</option><option value="new">↕ 任务：按最新</option></select>
       </div>
       <div class="box-ft"><button type="button" onclick="resetFilterSheet()">重置</button><button class="pri" id="flt_apply" onclick="applyFilterSheet()">应用</button></div>
     </div></div>
     ```
  2. `#toolbar` 内、`#q`（`:651`）之后插入：
     `<button type="button" class="mini ghost" id="btnFilterSheet" onclick="openFilterSheet()" aria-label="打开筛选">筛选<span class="fltn" id="fltn"></span></button>`
  3. CSS：桌面区（`<style>` 末尾）加 `#btnFilterSheet{display:none}`；≤640px 块内追加：
     ```css
     /* B1：手机端筛选折叠 */
     #toolbar .fsel,#toolbar .qclear,#toolbar .qcount,#toolbar .tspacer{display:none}
     #btnFilterSheet{display:inline-flex;align-items:center;gap:4px;min-height:44px;flex:0 0 auto}
     .fltn{display:inline-flex;align-items:center;justify-content:center;min-width:18px;height:18px;padding:0 5px;border-radius:999px;background:var(--accent);color:#fff;font-size:11px;font-weight:700}
     .fltn:empty{display:none}
     ```
  4. 新增函数（**状态单一：以 `#fOwner/#fCat/#fStatus/#fSort` 为准，弹层 select 只是镜像**）：
     ```js
     function openFilterSheet(){sf_owner.innerHTML=fOwner.innerHTML;sf_cat.innerHTML=fCat.innerHTML;sf_owner.value=fOwner.value;sf_cat.value=fCat.value;sf_status.value=fStatus.value;sf_sort.value=fSort.value;openBox('mFilter');updateFilterSheetCount()}
     function updateFilterSheetCount(){const n=(DATA&&DATA.tasks||[]).filter(matchQ).filter(matchF).length;flt_apply.textContent='应用（'+n+' 项）';const c=[fOwner.value,fCat.value,fStatus.value].filter(Boolean).length;fltn.textContent=c?String(c):''}
     function applyFilterSheet(){fOwner.value=sf_owner.value;fCat.value=sf_cat.value;fStatus.value=sf_status.value;fSort.value=sf_sort.value;closeBox('mFilter');saveFilters();onSort()}
     function resetFilterSheet(){sf_owner.value='';sf_cat.value='';sf_status.value='';sf_sort.value='pri';updateFilterSheetCount()}
     ```
     四个 `sf_*` 的 `onchange` **只**调用 `updateFilterSheetCount()`，**不得**触发 `render()`。
  5. `onFilter()`（`:1155`）与 `onSort()`（`:1156`）末尾各追加 `updateFilterSheetCount()`（弹层未打开时也安全，函数内已容错）。
- **验收**：UI-59 —— 390×844：① `#toolbar .fsel` 全部不可见、`#btnFilterSheet` 可见且高 ≥44；② 打开弹层选"状态=进行中"，"应用"文案含数量，点应用后弹层关闭、列表只剩进行中、`localStorage.wb_filters` 更新；③ `.fltn` 显示 `1`；④ "重置"后应用恢复全量；⑤ 桌面 1440 下 `#btnFilterSheet` 不可见、原 4 个 `.fsel` 可见。
- **禁止**：不得删除原 4 个 select；不得改 `matchQ`（`:878`）/ `matchF`（`:1154`）逻辑；不得在弹层内即时 `render()`。

### B2 手机端导出 CSV 移入"⋯"菜单

- **步骤**：
  1. `#moreMenu`（`:630`）内、`#mmAdd`（`:632`）之后插入：`<button type="button" class="mm-item" id="mmExport" role="menuitem" onclick="mmGo(exportCSV)">⬇ 导出 CSV</button>`。
  2. CSS：桌面 `#mmExport{display:none}`；≤640px 块内 `#mmExport{display:flex}` 且 `#toolbar .mini.ghost[onclick="exportCSV()"]{display:none}`（对应 `:659`）。
  3. 关闭菜单复用现有 `mmGo` / `closeMoreMenu`。
- **验收**：UI-60 —— 390 宽 `#toolbar` 内导出按钮不可见；点 `#btnMore`（`:627`）→ 菜单出现"导出 CSV" → 点击触发下载。
- **禁止**：不得删除 `exportCSV()`（`:1189`）；桌面工具栏按钮保留。

### B3 手机端统计块压缩

- **现状与证据**：`.stats`（`:87`，三块卡片，标记在 `:911`）在 390 宽下高约 90px；`.pw-stats`（`:426`）同类。全明细视图手机首屏因此看不到任何任务。
- **目标**：≤640px 下 `.stats` 高度 ≤44px，`.pw-stats` 高度 ≤34px。
- **步骤**（≤640px 块内追加）：
  ```css
  /* B3：手机端统计块压成一行 */
  .stats{gap:10px;margin:6px 0 8px}
  .stats>div{flex:0 1 auto;display:flex;align-items:baseline;gap:4px;background:transparent;border:none;padding:2px 0}
  .stats b{font-size:17px;line-height:1.2}
  .stats span{font-size:12px}
  .pw-stats{padding:3px 0;margin:5px 0 4px}
  .pw-stats>div{display:flex;align-items:baseline;justify-content:center;gap:3px}
  .pw-stats b{font-size:15px}
  .pw-stats span{font-size:12px;margin-top:0}
  ```
  `peopleMemberBody` 里的 `.bar2` 进度条保留。
- **验收**：UI-61 —— 390 宽 `.stats` 高度 ≤44、`.pw-stats` 高度 ≤34；三个数字与标签仍可见且不换行。
- **禁止**：不得删除统计项；不得改桌面布局；不得改数字来源（`memberStats`）。

### B4 手机端人员视图工具条精简

- **步骤**：
  1. "恢复默认"按钮改为图标 + `aria-label`：模板改为 `<button type="button" class="mini ghost pw-reset" aria-label="恢复默认成员顺序" onclick="resetPeopleOrder()">↺<span class="lbl-l"> 恢复默认</span></button>`；≤640px 块内加 `.pw-reset .lbl-l{display:none}`。
  2. `.pw-bar{gap:6px}` 保持；确认两个 `.pw-seg` 在 360 宽下不溢出（允许换行，不得裁切）。
- **验收**：并入 UI-55 与 UI-62（360×640 下 `.pw-bar` 内元素无横向溢出、无裁切）。
- **禁止**：不得删除"恢复默认"功能（`resetPeopleOrder` `:999`）。

### B5 手机端卡片"置顶"降噪 —— **已取消（2026-12-30 实施决定）**

- **取消理由**：A2 实施时保留触屏 `.pw-pin`（否则打破既有门禁 MOB-07"390 触屏点 `.pw-pin` 置顶可用"）。既然置顶仍由原按钮承担、顺序条只放 ↑/↓，本卡的前提（顺序条 ⤒ 取代 pw-pin）不再成立，故不实施、UI-63 作废。
- **保留能力**：触屏可置顶（`.pw-pin`）、可调序（`.pw-order` ↑↓），二者已被 MOB-07 与 UI-54 覆盖。

---

## 5. 批次 C · 成员端信息架构

### C1 成员端隐藏"人员"页签与三套导航

- **现状与证据**：成员登录后仍显示"人员/看板"（`.segmented` `:638`、`#railnav` `:646`、`#bottomnav` `:664`），但内容是"我自己的任务"；实测成员账号 `.pw-card` 数量为 0；桌面 rail 仍有"全部相关人员"筛选。
- **目标**：成员端不再出现"人员"概念；导航只剩筛选（桌面）与标题（手机）。
- **决策 D-03 → 建议 A（隐藏看板）**，理由见第 12 章。
- **步骤**：
  1. `syncUI()`（`:805`）内追加：
     ```js
     const isMember=!boss;
     document.body.classList.toggle('is-member',isMember);
     document.querySelectorAll('.segmented,#railnav,#bottomnav').forEach(el=>{if(el)el.style.display=isMember?'none':''});
     const rl=document.querySelector('.railhead .rlabel');if(rl)rl.textContent=isMember?'筛选':'筛选 · 全局';
     ```
  2. ≤640px 块内追加 `body.is-member main{padding-bottom:16px}`（底部导航已隐藏）。
  3. `setView()`（`:860`）保持不变。
- **验收**：UI-64 —— 成员账号（张三）登录：桌面与手机下 `.segmented`/`#railnav`/`#bottomnav` 均不可见；页面无"人员"字样（数据文本除外）；负责人账号三套导航全部正常。
- **禁止**：不得改负责人的任何导航；不得删除 DOM 节点（只切 display）。

### C2 成员端"我的工作"视图

- **目标**：成员端主区 = 我的统计（压缩条）+ 逾期区 + 状态分组任务列表 + 已完成折叠。
- **步骤**：
  1. `renderPeople()`（`:928`）对成员分支改为调用 `renderMine(tasks, td)`；`renderMine` 内部**必须复用** `peopleMemberBody(me, tasks, td)`（`:908`）生成任务块，**不得复制 `taskBlock` / `nodeRow` 逻辑**。
  2. `renderMine` 输出结构（顺序固定）：
     ```html
     <div class="mine">
       {peopleMemberBody 的 .mhead 与 .stats}
       <div class="mine-sec" data-sec="overdue"><div class="dsec">逾期</div>{逾期任务块}</div>
       <div class="mine-sec" data-sec="todo"><div class="dsec">待开始</div>…</div>
       <div class="mine-sec" data-sec="doing"><div class="dsec">进行中</div>…</div>
       <div class="mine-sec" data-sec="review"><div class="dsec">待验收</div>…</div>
       {已完成折叠：沿用 .archhd / .arch-body 原样}
     </div>
     ```
  3. **实现约束**：采用"字符串后处理"——从 `peopleMemberBody` 的输出中按 `<div class="task" data-task="…">` 边界切分任务块，按 `t.status` 与逾期判定（`taskDueTag(t,td).c==='p-over'`，`:868`）重排到各分组；`.archhd`/`.arch-body`（`:367`/`:372`）整段保留在最后。**不得重写 `peopleMemberBody`**。
  4. 逾期判定必须复用 `taskDueTag`，不得另写日期比较；空分组不渲染。
- **验收**：UI-65 —— 成员账号下：逾期任务出现在"逾期"分组且排第一；其余按 待开始/进行中/待验收 归组；勾选节点后分组与统计同步；已完成区可折叠；`archiveFlow` 归档动效仍生效。
- **禁止**：不得复制/改写 `taskBlock`、`nodeRow`、`peopleMemberBody`；不得改变勾选、审批、归档行为。
- **风险**：字符串切分对 HTML 结构敏感；若 `peopleMemberBody` 输出与预期不符，**停止并报告**。

### C3 成员端隐藏无意义筛选与导出

- **步骤**：`syncUI()` 内追加：
```js
if(isMember){['fOwner','sf_owner'].forEach(id=>{const e=document.getElementById(id);if(e)e.style.display='none'});const ex=document.querySelector('#toolbar .mini.ghost[onclick="exportCSV()"]');if(ex)ex.style.display='none'}
```
（同时隐藏 B1 弹层镜像 `sf_owner`，避免手机端出现"相关人员"。）
- **验收**：UI-66 —— 成员端桌面与手机筛选弹层均无"相关人员"，工具栏无导出 CSV；负责人端两者都在。

### C4 成员端桌面布局宽度

- **步骤**：桌面区追加 `body.is-member #app .grid{max-width:880px}`（`.grid` 是 `renderPeople` 成员分支容器，`:932`）。
- **验收**：UI-67 —— 成员端 1440 下任务卡容器宽度 ≤880px 且左对齐（不居中）。
- **禁止**：不得居中（保持与 rail 的视觉关系）。

---

## 6. 批次 D · 看板与信息表达

### D1 ≥1200px 看板四列并排

- **现状与证据**：`renderBoard()`（`:1025-1042`）把 4 个状态列各渲染成一个 `.card`（`:1030`，带 `style="margin-bottom:16px"`），纵向堆叠；1440 宽下右侧约 1/3 空白。
- **目标**：≥1200px 四列并排；≤1199px 保持纵向。
- **步骤**：
  1. `renderBoard()` 把 4 个列卡包进 `<div class="board-cols">…</div>` 再赋给 `app.innerHTML`；`.colhd[data-col]`、`.col-body`、`.col-inner`、`.task[data-task]` 结构与属性**全部保持不变**。
  2. `<style>` 末尾追加：
     ```css
     /* D1：宽屏看板四列并排 */
     @media(min-width:1200px){
       .board-cols{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;align-items:start}
       .board-cols>.card{margin-bottom:0}
     }
     ```
  3. 已完成列默认折叠（`BOARD_COLLAPSED.done=true`）保持不变；折叠列仍占 1/4 宽。
- **验收**：UI-68 —— 1440 与 1280 下 4 个列卡 `top` 相同、`left` 递增；1100 下纵向堆叠；折叠/展开动画与 `toggleColumn` 正常；无横向溢出。
- **禁止**：不得改 `toggleColumn`、`colKey`、`BOARD_COLLAPSED` 存储；不得自动隐藏"已完成"列。
- **风险**：列宽变窄后任务行换行更多，需与 D2 一起目视确认。

### D2 任务行显示主办人

- **步骤**：
  1. `renderBoard()` 任务行（`:1037`）在 `<span class="pill pill-nt">…</span>` 之后追加：
     ```js
     const ownerTxt=(t.owners||[]).map(mName).filter(Boolean);
     const ownerTag=ownerTxt.length?`<span class="tag">主办 ${esc(ownerTxt.length>2?ownerTxt[0]+' 等 '+ownerTxt.length+' 人':ownerTxt.join('、'))}</span>`:'';
     ```
     并把 `${ownerTag}` 插入模板。
  2. 不改 `taskBlock`（人员视图已按人过滤）；≤640px 允许该 tag 换行（`.tt-tags{flex-wrap:wrap}` 已有）。
- **验收**：UI-69 —— 任务行含"主办 张三"（多人时"张三 等 3 人"）；无主办人时不渲染。
- **禁止**：不得显示邮箱或角色；不得改 `mName()`。

### D3 空列紧凑

- **步骤**：追加 `.col-body .empty{padding:10px}`（`.empty` 基线 `:135` 为 `padding:26px`）。不自动折叠空列。
- **验收**：UI-70 —— 空列高度 ≤60px。

### D4 排序语义改名

- **步骤**：
  1. `peopleModeSegHtml()`（`:927`）的 `aria-label="人员视图显示模式"` 保持；**排序**分段（同一函数内）的 `aria-label="人员排序方式"` → `aria-label="成员顺序"`；按钮文案"按工作压力排" → "按工作压力"。
  2. `#fSort`（`:655`）与 `#sf_sort` 的 option 文案加前缀：`↕ 任务：按优先级` / `↕ 任务：按截止` / `↕ 任务：按最新`（`value` 保持 `pri|due|new` 不变）。
  3. 同步改 `tests/prelaunch/ui_regression.py` 中按旧文案定位的用例、以及 `README.md` 提及处。
- **验收**：UI-71 —— 排序分段 `aria-label` 为"成员顺序"；任务排序 option 含"任务："。
- **禁止**：不得改排序逻辑与 `SORT` 存储键。

### D5 详情去掉底部"关闭"

- **步骤**：删除 `openDetail()` 底部操作条（`:1317`）里的 `<button class="ghost" onclick="closeBox('mDetail')">关闭</button>`；标题栏"✕ 关闭"（`:1304`）保留。
- **验收**：UI-72 —— 详情底部无"关闭"；`编辑`/`删除`/`推进` 存在且布局正常（手机端 `.dfoot button.pri{flex:1 1 100%;order:-1}` 仍成立）。
- **禁止**：不得删除标题栏关闭；不得改 `canNext`/`canEdit` 判定。

### D6 沟通输入框改多行

- **步骤**：
  1. `:1314` 的 `<input id="cmtInput" class="cmtin" maxlength="5000" …>` 改为 `<textarea id="cmtInput" class="cmtin" rows="1" maxlength="5000" aria-label="补充说明或沟通内容" placeholder="补充说明 / 沟通这条事项（Enter 发送，Shift+Enter 换行）"></textarea>`。
  2. `:1325` 的 keydown 改为：
     ```js
     if(_ci)_ci.onkeydown=function(e){if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){e.preventDefault();addComment(t.id)}};
     if(_ci)_ci.oninput=function(){_ci.style.height='auto';_ci.style.height=Math.min(_ci.scrollHeight,120)+'px'};
     ```
  3. `addComment()`（`:1279`）成功后复位：`_ci.style.height=''`。
  4. CSS 追加：`.cmtin{resize:none;min-height:38px;max-height:120px;overflow:auto;line-height:1.5}`（基线 `:219`）。
- **验收**：UI-73 —— 多行输入时高度增长且 ≤120px；Shift+Enter 换行不发送；Enter 发送后高度复位、内容清空；中文 composition 期间 Enter 不发送。
- **禁止**：不得改 `addComment` 的幂等键（`CMT_SUBMIT_KEY`）与 5000 字上限。

### D7 详情信息栅格排版

- **步骤**：`.dgrid`（`:210`）`repeat(auto-fit,minmax(130px,1fr))` → `repeat(auto-fit,minmax(150px,1fr))`，`gap:12px` → `gap:12px 16px`。
- **验收**：UI-74 —— 桌面 3–4 项单行；手机 2 列。

---

## 7. 批次 E · 效率

### E1 批量操作（推进 / 置顶 / 删除）

- **范围**：仅负责人；仅"看板"与"管理"视图。
- **步骤**：
  1. 工具栏新增 `<button type="button" class="mini ghost" id="btnBatch" onclick="toggleBatchMode()">批量</button>`（仅 boss 显示，位置在导出按钮 `:659` 之后）。
  2. 批量模式下：任务行左侧出现复选框（`.batchck`，44×44 热区）；顶部出现批量条 `#batchBar`（sticky 于 header 下方）：`已选 N 项` + `[推进到进行中]` `[推进到待验收]` `[置顶]` `[删除]` `[取消]`。
  3. 行为（**逐条调用现有端点，不新增服务端批量接口**）：
     - 推进：仅 `todo→doing`、`doing→review`；其他状态**跳过并计数**。逐条 `POST /api/task/status`（`server.js:1299`），**并发上限 3**。
     - 置顶：逐条 `POST /api/task/pin`（`server.js:1181`）。
     - 删除：先 `askConfirm`（`index.html:1382`）汇总确认（前 5 条标题 + 总数），再逐条 `POST /api/task/delete`（`server.js:1036`）。
     - 结束 toast：`成功 N · 转审批 M · 失败 K`（转审批=返回 pending）；失败项附 `e.message`。
  4. 退出批量模式、切换视图/筛选时清空选择。
- **验收**：UI-75（勾选 3 条 → 推进 → 状态与计数正确；含 1 条 done 时被跳过并计数）+ SRV-36（`todo→doing` 不创建审批；`doing→done` 仍创建完结申请；批量不产生绕过路径）。
- **禁止**：**不得**新增 `/api/batch/*`；不得对 `done` 执行推进；并发不得超过 3；不得跳过删除确认。
- **风险**：N>20 时提示"建议分批"。

### E2 "保存并再添一条"

- **步骤**：
  1. mTask 底部（`:728`）在 `#t_save` 左侧加 `<button type="button" id="t_save_more" onclick="saveTask(true)">保存并再添一条</button>`，仅**新建态**显示（编辑态 `display:none`）。
  2. `saveTask(keepOpen)`（`:1450`）增加参数：成功后若 `keepOpen` 为真，清空 `t_title`、`t_due`、`t_desc`、`tNodes`、`tLinks`、`t_ndel`，**保留** `t_cat`/`t_pri`/`t_owner`/`t_collab`，`t_st` 复位 `todo`，不关闭弹层，`t_title.focus()`；并调用 `dueEcho()`（A6）。
  3. 编辑态调用保持 `saveTask()`（无参）。
- **验收**：UI-76 —— 新建态显示该按钮；点击后任务创建成功、弹层不关闭、标题已清空、类别保留、焦点在标题；编辑态不显示。
- **禁止**：不得改提交体构造与 `Idempotency-Key`（`:1465`）；不得改 `TASK_SUBMIT_KEY`/`TASK_SUBMIT_BODY` 幂等逻辑。

### E3 节点截止默认继承任务截止

- **决策 D-04 → 建议 A（只做继承，不做模板）**，理由见第 12 章。
- **步骤**：
  1. `nodeRowForm()`（`:1405`）的日期输入 `<input type="date" class="ndue" …>` 加 `data-touched="0"`，并加 `onchange="this.dataset.touched='1'"`（`oninput` 同理）。
  2. 在 A6 的 `t_due` change 处理里（与 `dueEcho()` 合并）：遍历 `#tNodes`（`:710`）内 `.nrow`，对 `data-touched==='0'` 且 `.ndue` 为空的行写入任务 due。
  3. 在"工作节点"label 下加提示：`<div class="hint">未填截止的节点会跟随任务截止日期；手动改过的不受影响。</div>`。
  4. **不改服务端**：`buildDraft` 的 `due_date: n.due_date || null`（`server.js:447`）保持不变。
- **验收**：UI-77 —— 新建任务填任务截止 → 新增节点未填 due → 节点 due 自动等于任务 due；手动改过某节点 due 后再改任务 due → 该节点不变；提交后服务端收到的节点 due 与界面一致。
- **禁止**：不得回填历史数据；不得改服务端语义。

### E4 新建时禁用"已完成"

- **步骤**：`openTask()`（`:1410`）新建分支里把 `#t_st` 的 `option[value=done]` 设 `disabled=true` 且 `t_st.value='todo'`；编辑分支恢复 `disabled=false`。
- **验收**：UI-78 —— 新建表单无"已完成"可选项；编辑已有任务时可选。

### E5 管理页删除按钮降噪

- **现状**：`delTask()`（`:1466-1467`）**已有** `askConfirm({danger:true})`，无需补确认。
- **步骤**：≤640px 块内追加 `.a-ops button.danger{background:transparent;border:1px solid #e7d2c9;color:var(--over)}`（去掉实心红底）；不改桌面。
- **验收**：UI-79 —— 手机管理页删除按钮为描边样式；点击后出现确认弹层（文案含任务标题）。

### E6 复制为新任务（**可选 · 待批准**，D-10）

- **目的**：用 0 DDL 的方式替代 F9（周期任务模板），先验证"是否有重复派活需求"。
- **范围**：仅负责人与任务主办人；入口在任务详情底部操作条（`:1317`）的"编辑"旁，新增 `复制`。
- **步骤**：
  1. `openTask(id)`（`:1410`）签名扩展为 `openTask(id, copyFrom)`；新增调用入口 `openTask(null, t)`。
  2. `buildTaskForm(t, id)`（`:1421`）在 `copyFrom` 场景下的取值规则（**逐条写死，不得自由发挥**）：
     - `t_title` = `copyFrom.title + '（副本）'`
     - `t_cat` / `t_pri` / `t_owner` / `t_collab` = 原值
     - `t_st` = `todo`（并按 E4 禁用 done）
     - `t_due` = **空**（必须重新填）
     - `t_desc` / `tLinks` = 原值
     - 节点：按原顺序复制 `name` 与 `member_id`，`due_date` **清空**、`done` **清空**（`nodeRowForm` 传 `done:false`）
  3. 提交走现有 `POST /api/task/add`（`server.js:1023`），**不改服务端**；`TASK_SUBMIT_KEY` 需重新生成（不能复用原任务的 key）。
- **验收**：UI-84 —— 详情点"复制"后弹层为新建态、标题带"（副本）"、状态为待开始、任务截止为空、节点 due 全空；保存后生成新任务且原任务不变。
- **禁止**：不得复制 `id`、`created_at`、审批记录、沟通记录、节点完成状态；不得改服务端；不得把副本与原任务建立关联字段（无此字段）。

---

## 8. 批次 F · 提醒与自动化

### F1 任务级"今天/明天到期"进提醒

- **现状代码**（`app/server.js:779`）：
  ```js
  if (t.owners.includes(m.id) && t.due_date && t.due_date < today) entries.push({ type: 'task', cat: t.category || '任务', task: t.title, tag: `整体已逾期${diff(today, t.due_date)}天`, overdue: true });
  ```
- **目标**：主办人的任务在"今天/明天到期"时也进提醒（节点级逻辑不变）。
- **步骤**：把 `:779` 整行替换为：
  ```js
  if (t.owners.includes(m.id) && t.due_date && t.due_date <= warn) {
    const od = t.due_date < today;
    const tag = od ? `整体已逾期${diff(today, t.due_date)}天` : (t.due_date === today ? '整体今天截止' : '整体明天截止');
    entries.push({ type: 'task', cat: t.category || '任务', task: t.title, tag, overdue: od });
  }
  ```
  `warn` 已在 `:757` 定义（`addDays(today,1)`），`diff` 在 `:141`；`plain` 拼接（`:816`）对 `type:'task'` 已有分支 `· [cat] task — tag（你负责）`，**无需改拼接**。
- **验收**：SRV-37（主办人任务 due=今天/明天 → 出现在 `/api/reminders/preview`；due=后天 → 不出现；`status==='done'` → 不出现；`closingIds` 内 → 不出现；非主办人不收到任务级条目）+ MAIL-13（`--dry-run` 渲染含"整体今天截止"）。
- **禁止**：不得给协作者推任务级条目；不得把 `warn` 扩大到 2 天；不得改节点级逻辑与 entries 顺序。

### F2 逾期 ≥3 天抄送负责人

- **现状与坑**：`plain` 拼接（`:810-816`）对 `type:'approval'` 硬编码"已超过 24 小时"（`:813`），**因此不得复用 `approval` 类型**，必须新增类型与分支。
- **步骤**：
  1. 在 `computeReminders` 的 `if (m.role === 'boss') { … }`（`:802-808`）**之后**追加：
     ```js
     if (m.role === 'boss') {
       const esc = [];
       for (const t of mine.tasks) {
         if (t.status === 'done' || closingIds.has(+t.id) || !t.due_date) continue;
         if (diff(today, t.due_date) >= 3) esc.push(t.title);
         for (const n of t.nodes) { if (!n.done && n.due_date && diff(today, n.due_date) >= 3) esc.push(t.title + '「' + n.name + '」'); }
       }
       if (esc.length) entries.push({ type: 'escalate', cat: '逾期升级', task: '逾期超过 3 天', count: esc.length, titles: esc.slice(0, 8), tag: '已超3天', overdue: true });
     }
     ```
  2. 在 `plain` 映射（`:810-816`）中，`e.type === 'approval'` 分支**之前**插入新分支：
     ```js
     : e.type === 'escalate'
       ? `· [${e.cat}] ${e.count} 项${e.task}：${e.titles.join('、')}`
     ```
  3. 不改 `content` 模板（`:819`）。
- **验收**：SRV-38（构造逾期 3 天与 2 天的任务各一 → 负责人条目含前者不含后者；成员条目不含升级项；文案为"N 项逾期超过 3 天：…"）+ MAIL-14。
- **禁止**：不得给成员推送升级项；不得改 24h 审批提醒逻辑；不得复用 `approval` 类型。

### F3 16:30 增量提醒

- **决策 D-05 → 建议 A（新分派 + 未读沟通）**，理由见第 12 章。
- **步骤**：
  1. `computeReminders(v)`（`:755`）签名改为 `computeReminders(v, opts)`；在 `if (entries.length)`（`:809`）**之前**插入过滤（默认不传 opts = 现有全量行为不变）：
     ```js
     if (opts && Array.isArray(opts.onlyKinds)) {
       const keep = new Set(opts.onlyKinds);
       const filtered = entries.filter(e => (e.type === 'comment' && keep.has('comment')) || (e.type === 'node' && e.tag === '新分派待处理' && keep.has('assign')));
       entries.length = 0; entries.push(...filtered);
     }
     ```
  2. `pendingForSend()`（`:825`）签名改为 `pendingForSend(channel)`：`:827` 的 `channel=eq.email` 改为 `channel=eq.${channel || 'email'}`；`:826` 改为 `await computeReminders(null, channel === 'extra' ? { onlyKinds: ['assign', 'comment'] } : undefined)`。
  3. `/api/pending`（`:986`）读取 `?channel=`：白名单 `email|extra`，非法值返回 `400 {error:'channel 非法'}`；默认 `email`。
  4. `sender/send_daily.py` 新增模式 `--send-extra`：复用登录、SMTP、状态文件；`state_key(today, member_id, channel="extra")`（`:186` 已有 channel 参数）；`confirm_sent(..., channel="extra")`（`:152`）；**不发送汇总回执**。
  5. 新增 `sender/run-send-extra-task.cmd` 与 `sender/run-send-extra-hidden.vbs`（**复制现有两个文件并改文件名与参数**，保持编码与隐藏窗口方式）。
  6. 新增计划任务 `QW-AdminWorkbench-ExtraReminder`：每天 16:30，触发器/主体/设置与 `QW-AdminWorkbench-DailyReminder` 完全一致（`Interactive`、`StartWhenAvailable`、`ExecutionTimeLimit PT72H`、`MultipleInstances IgnoreNew`）。
- **验收**：SRV-39（`/api/pending?channel=extra` 只返回增量条目；`channel=email` 行为不变；非法 channel 400）+ MAIL-15（`--send-extra` 幂等：同一天同一人第二次运行不重发；空清单不发信）。
- **禁止**：不得修改 08:30 任务任何参数；不得让 `--send` 与 `--send-extra` 共用同一 channel 键；增量里不得发送早上的全量内容。
- **风险**：计划任务依赖本机开机与桌面登录（与现状一致），需在 README 注明。

### F4 微信群推送 —— **已取消（2026-12-30 决定）**

- **决定**：D-06 = B，**不使用企业微信群机器人，本任务不实施**。
- **原因**：个人微信群没有官方 API；企业微信群机器人需要另建群与 webhook，当前不具备。
- **连带影响**（已同步到本文件）：
  - F6 原方案（心跳告警）依赖群通道 → 改为 F6'「漏发可见性」，并入 F7 诊断面板，不新增计划任务。
  - F8 `wechat_notify` → 走 D-07 = B（禁用 + 改文案）。
  - 纪律第 16 条：不得接入任何微信推送通道。
- **复活条件**：若将来有企业微信群与 webhook，按本节原方案实施（新增 `sender/send_group.py`、`wecom_webhook` 配置键、幂等键 `{today}|group`、失败重试 2 次、群消息不 @ 人）。**未满足复活条件前，不得创建该文件或配置键。**

### F5 周报自动生成

- **步骤**：
  1. `app/server.js` 新增 `GET /api/report/weekly`（仅负责人，非负责人 403）：复用 `assemble()`（`:491`），返回
     ```json
     {"from":"YYYY-MM-DD","to":"YYYY-MM-DD","done":[{"title":"…","completed_at":"…"}],"overdue":[{"title":"…","due_date":"…"}],"due_next_week":[{"title":"…","due_date":"…"}],"counts":{"done":0,"overdue":0,"due_next_week":0}}
     ```
     口径：`from`=上周一、`to`=上周日；`done`=`completed_at` 落在区间；`overdue`=未完成且 `due_date < today`；`due_next_week`=未完成且 `due_date` 在下周一至下周日。**不得新增数据库查询**。
  2. `sender/send_daily.py` 新增 `--weekly`：取 `/api/report/weekly`，纯文本渲染，发给 `owner_email`，主题 `【工作台】上周工作周报 {from} ~ {to}`。
  3. 计划任务：新增 `QW-AdminWorkbench-WeeklyReport`，每周一 08:35（同主体设置）。
- **验收**：SRV-40（区间边界：上周一 00:00 与上周日 23:59 计入；本周一完成的不计入；`overdue`/`due_next_week` 口径正确；非负责人 403）+ MAIL-17（只发 owner_email；空数据也发"上周无完成项"）。
- **禁止**：不得新建表；不得把周报发给成员。

### F6 漏发可见性（并入 F7，不新增计划任务）

- **原方案（已废弃）**：新增 `--check` + 09:05 计划任务主动告警。
- **废弃原因**：08:30 发信任务的执行前提是**本机已登录桌面会话**；漏发最常见的原因恰恰是没登录，此时本地通知同样弹不出来，主动告警在真实漏发场景里无效；原计划的群通道也已取消（D-06）。
- **替代方案（实施）**：把"是否漏发"变成**被动可见**——在 F7 的诊断面板顶部显示"最近一次成功发信：{run_date} {时间}"：
  1. `pendingForSend()`（`:825`）在返回体里新增字段 `last_sent`：查询 `reminders` 表最近一条 `status=eq.sent`（按 `run_date` 倒序、`limit 1`），返回 `{run_date, created_at, member_id}`；无记录返回 `null`。**不新增端点**。
  2. `loadReminderDiag()`（F7）在面板首行渲染：`last_sent ? '最近一次成功发信：'+last_sent.run_date+'（'+last_sent.created_at+'）' : '尚无成功发信记录'`；若 `last_sent.run_date < today` 且当前时间已过 09:00，追加红色提示"今天 08:30 的提醒未成功发出，请检查计划任务与登录状态"。
  3. **不新增计划任务、不新增发信模式**。
- **验收**：并入 SRV-41（`last_sent` 取值正确：有多条 sent 时取最新；无记录为 `null`）与 UI-80（面板显示该行；构造"昨天才发过"时出现红色提示）。
- **禁止**：不得据此自动补发邮件；不得新增计划任务。

### F7 示例邮箱治理 + 提醒诊断面板

- **步骤**：
  1. `renderAdmin()` 成员行（`:1061`）把示例邮箱单独标出（现为统一"邮箱未设置"）：
     ```js
     const isEx=!!m.email&&/@example\.com$/i.test(m.email);
     const mailTxt=isEx?'<span style="color:var(--over)">示例邮箱（收不到提醒）</span>':(m.email?esc(m.email):'<span style="color:var(--over)">邮箱未设置</span>');
     ```
  2. 在"邮件提醒管理"区块（`:1062`）之后新增"今日提醒诊断"面板：
     ```html
     <div class="atask"><div class="a-main"><div class="ttl">今日提醒诊断<div class="meta">显示今天将发给谁、谁被跳过及原因，以及最近一次成功发信时间。</div></div></div><div class="a-ops"><button type="button" class="mini ghost" onclick="loadReminderDiag()">刷新</button></div></div>
     <div id="remDiag"></div>
     ```
  3. `loadReminderDiag()`：`GET /api/pending`（`:986`）→ 依次渲染：① F6 的"最近一次成功发信"行；② `items`（姓名 + 条目数）；③ `excluded`（姓名 + `reason`）；全空则显示"今天没有待发送项"。
- **验收**：UI-80（面板出现；含示例邮箱成员时 `excluded` 列出"邮箱格式无效或为示例地址"；F6 发信时间行正确）+ SRV-41（`excluded.reason` 三种取值与 `:833-834` 一致：未填写邮箱 / 邮箱格式无效或为示例地址 / 今日已发送并确认；`last_sent` 正确）。
- **禁止**：不得在诊断面板显示邮箱明文以外的个人信息；不得新增接口。

### F8 `wechat_notify` 禁用并改文案

- **决策 D-07 → 建议 B（禁用）**，且 F4 已取消 → **直接实施 B**。
- **步骤**：
  1. `#f_wx`（`:753`）复选框加 `disabled`，文案改为"接收微信汇总（暂未启用）"。
  2. `/api/member/add`（`:1022`）保留字段但忽略传入值（写入 `wechat_notify: false`），避免脏数据。
  3. `computeReminders` 的 `items.push`（`:818`）保留 `wechat_notify: !!m.wechat_notify` 透出（不改，诊断面板可能用到）。
- **验收**：并入 UI-80 —— 新增成员弹层里该复选框为禁用态且文案为"（暂未启用）"；接口传 `wechat_notify=true` 时入库为 `false`。
- **禁止**：不得删除该字段（数据库列不动）；不得在 UI 上承诺"已启用"。

### F9 周期任务模板（**需 DDL · 建议不批准**）

- **决策 D-08 → 建议 B（不批准）**，理由见第 12 章。**未获书面批准前，禁止执行任何 DDL、禁止把迁移脚本写进主分支。**
- **替代路径**：E6「复制为新任务」（0 DDL）先验证是否有重复派活需求；确有需求再回来评估模板。
- **设计草案（仅供将来批准后实施）**：
  - 表 `task_templates`：`id, title, category, priority, description, links(jsonb), owners(jsonb), collaborators(jsonb), nodes(jsonb), repeat_rule(text: 'weekly:1,3,5' | 'monthly:15' | 'yearly:MM-DD'), next_run(date), active(bool), created_by, created_at`。
  - 生成时机：**不引入服务端定时器**；由 `sender` 新增 `--spawn-templates` 调用 `POST /api/template/spawn`（仅负责人）把"到期模板"生成新任务（`status='todo'`，`due_date` 按规则推算），并把 `next_run` 推进一个周期；幂等键 `{template_id}|{next_run}`。
  - UI：管理页新增"任务模板"区块（列表/新建/停用）；不改动现有任务表单。
  - 风险：模板生成的涉他任务仍走发布审批（保持现有语义）；需评估 `tasks` 表增长。

### F10 到期自动转"进行中" —— **建议取消**

- **决策 D-09 → 建议"暂不做"（连只读徽标与 `start_date` 入口一起推迟）**，理由见第 12 章。
- **取消范围**：
  - 不加 `start_date` 表单入口，不改 `buildDraft`/`persistDraft`/`/api/task/update` 白名单。
  - 不做"已到开始日期"徽标（与现有 `taskDueTag` 的逾期/今天/明天标签重复，增量价值低）。
  - 不做任何状态自动流转。
- **复活路径**（将来若需要）：
  1. 先补 `start_date` 入口（表单 + 三处白名单，格式与校验同 `due_date`；CSV 已含该列 `index.html:1195`）。
  2. 再做只读徽标（`status==='todo' && start_date<=today` → "已到开始日期"）。
  3. 最后才评估自动流转，且必须加开关（settings KV `auto_start_enabled`，默认 `false`）与幂等（每任务每天最多一次）。
- **禁止**：未经批准不得写任何状态自动变更；不得为"看起来更自动"而改 `tasks.status`。

---

## 9. 批次 G · 工程与体验

### G2 骨架屏

- **步骤**：`#app` 初始内容（`:661`）与 `load()` 进行中渲染 3 个骨架卡：
  ```html
  <div class="card sk"><div class="sk-l w40"></div><div class="sk-l w80"></div><div class="sk-l w60"></div></div> ×3
  ```
  CSS：
  ```css
  /* G2：骨架屏 */
  .sk-l{height:12px;border-radius:6px;margin:10px 0;background:linear-gradient(90deg,var(--surface2),#f0ebe0,var(--surface2));background-size:200% 100%;animation:sk 1.2s linear infinite}
  .sk-l.w40{width:40%}.sk-l.w60{width:60%}.sk-l.w80{width:80%}
  @keyframes sk{to{background-position:-200% 0}}
  @media (prefers-reduced-motion:reduce){.sk-l{animation:none}}
  ```
  `load()` 成功后由 `render()` 覆盖；失败时显示 A5 的重试块。
- **验收**：UI-82 —— 加载期间存在 `.sk` 且不出现"加载中…"文字；数据到达后骨架消失。

### G3 手机 bottom sheet 下滑关闭

- **步骤**：
  1. 仅 ≤640px 且仅对 `mDetail` / `mMember` / `mFilter` 生效；`mTask` **不绑定**（防误触丢草稿）。
  2. 在 `.box-hd` 上绑定 touch（**只在 header 发起**，避免与 `.box-bd` 内部滚动冲突）：
     ```js
     function bindSheetSwipe(box){const hd=box&&box.querySelector('.box-hd');if(!hd||hd.dataset.swipe)return;hd.dataset.swipe='1';let y0=0,t0=0,dy=0;
       hd.addEventListener('touchstart',e=>{y0=e.touches[0].clientY;t0=Date.now();dy=0;box.style.transition='none'},{passive:true});
       hd.addEventListener('touchmove',e=>{dy=Math.max(0,e.touches[0].clientY-y0);box.style.transform='translateY('+dy+'px)'},{passive:true});
       hd.addEventListener('touchend',()=>{box.style.transition='';box.style.transform='';const v=dy/Math.max(1,Date.now()-t0);if(dy>80||(dy>30&&v>0.3))requestCloseModal(box.closest('.modal').id)})}
     ```
  3. `openBox()`（`:1330`）成功后调用 `bindSheetSwipe(el.querySelector('.box'))`（仅当 `window.matchMedia('(max-width:640px)').matches` 且 id 在白名单内）。
- **验收**：UI-83 —— 390 宽模拟 header 下滑 120px 后弹层关闭；`.box-bd` 内下滑不关闭；`mTask` 下滑不关闭。
- **禁止**：不得改 `requestCloseModal`（`:1356`）的未保存拦截；不得给桌面端绑定。

---

## 10. 回归用例新增清单（编号预留，不得占用）

| 编号 | 归属 | 断言要点 |
| --- | --- | --- |
| UI-53 | A1 | 390 宽 `.col-inner` 无横向溢出；右侧标签距卡片内缘 ≥14px |
| UI-54 | A2 | 触屏顺序条可见且 ≥44px；上移/下移生效并持久化；边界不报错；桌面隐藏 |
| UI-55 | A3 | 4 类元素高度 ≥44 |
| UI-56 | A4 | 字号 ≥11 / 重点类 ≥12；无裁切 |
| UI-57 | A5 | 500 失败→重试按钮；超时文案；离线 toast |
| UI-58 | A6 | 快捷日期与中文回显；详情含星期 |
| UI-59 | B1 | 筛选弹层闭环；徽标计数；桌面不受影响 |
| UI-60 | B2 | 手机导出入口在"⋯"菜单 |
| UI-61 | B3 | 统计块高度上限 |
| UI-62 | B4 | 360 宽工具条无溢出 |
| UI-63 | B5 | 触屏卡面无"置顶"文字 |
| UI-64 | C1 | 成员端三套导航隐藏；负责人端不变 |
| UI-65 | C2 | "我的工作"分组与逾期置顶；归档动效仍生效 |
| UI-66 | C3 | 成员端无"相关人员"与导出 |
| UI-67 | C4 | 成员端桌面容器宽度 ≤880 |
| UI-68 | D1 | ≥1200 四列并排；≤1199 纵向；折叠动画正常 |
| UI-69 | D2 | 任务行显示主办人 |
| UI-70 | D3 | 空列高度 ≤60 |
| UI-71 | D4 | 文案与 aria-label 改名 |
| UI-72 | D5 | 详情底部无"关闭" |
| UI-73 | D6 | 多行输入、Enter/Shift+Enter、composition、发送后复位 |
| UI-74 | D7 | 栅格排版 |
| UI-75 | E1 | 批量推进/置顶/删除闭环与计数；done 被跳过 |
| UI-76 | E2 | "保存并再添一条" |
| UI-77 | E3 | 节点 due 继承与 touched 保护 |
| UI-78 | E4 | 新建态禁用"已完成" |
| UI-79 | E5 | 删除按钮描边 + 确认弹层 |
| UI-80 | F6/F7/F8 | 诊断面板：最近成功发信行 + 示例邮箱标注 + `excluded` 原因 + 微信复选框禁用态 |
| UI-82 | G2 | 骨架屏出现与消失 |
| UI-83 | G3 | 下滑关闭与例外 |
| UI-84 | E6 | 复制为新任务（仅在 E6 获批后） |
| SRV-36 | E1 | 批量推进不产生绕过审批路径 |
| SRV-37 | F1 | 任务级今天/明天到期提醒 |
| SRV-38 | F2 | 逾期 ≥3 天升级仅负责人，文案为新分支 |
| SRV-39 | F3 | `/api/pending?channel=extra` 口径与非法值 400 |
| SRV-40 | F5 | 周报区间与口径；非负责人 403 |
| SRV-41 | F6/F7 | `excluded.reason` 三种取值 + `last_sent` 取值 |
| MAIL-13 | F1 | dry-run 渲染含"整体今天截止" |
| MAIL-14 | F2 | 升级条目进邮件 |
| MAIL-15 | F3 | `--send-extra` 幂等与空清单不发 |
| MAIL-17 | F5 | `--weekly` 只发 owner |

**已作废编号（不得再使用）**：UI-81（F10 取消）、SRV-42（F10 取消）、MAIL-16（F4 取消）、MAIL-18（F6 原方案取消）。

**执行要求**：失败信息必须包含实际值（rect 尺寸、DOM 文本、接口返回），便于定位；不得把断言改成"存在即可"。

---

## 11. 发布与版本号规则

1. 版本号：页面 `APP_VERSION` 与 `app/package.json` 的 `version`、README 徽章/角标/版本表同步递增；制品号 = 页面版本序号 + 50（V1.16→V66，**V1.17→V67**，依此类推）。**不得复用任何已用过的制品号**（V1–V66 已用）。
2. 每批发布前：
   - `node --check app/server.js`；抽取 `index.html` 内联脚本做 `node --check`；
   - `node tests/prelaunch/server_check.js`（写 `qa/artifacts/regression_server.json`）；
   - `python tests/prelaunch/ui_regression.py`（写 `qa/artifacts/regression_ui.json`）；
   - 涉及发信时 `python tests/prelaunch/mail_check.py`（写 `qa/artifacts/mail_check.json`）；
   - 更新 `tests/prelaunch/README.md` 的项数与用例描述。
3. 打包：沿用 `D:\ProofOps\tmp\build_v66.py` 的同构脚本（zip 内路径 `qwenwork-page/manifest.json` + `qwenwork-page/app/{index.html,server.js,package.json,capsule-config.json}`；ZipInfo `create_system=3`、`external_attr=0o100644<<16`、DEFLATE）。
4. 发布前备份线上状态到 `qa/release/V{N}-backup/`（`page-api-state.json`、`page-record.json`）。
5. 发布：`EXPECTED_LIVE_VERSION=<当前线上版本> node qa/qw_pages_cli.js publish <zip> V{N} <manifest.json>`；若报 409 artifact-not-sealed，等 5 秒重试一次；发布后 `node qa/qw_pages_cli.js inspect` 确认 `state=deployed`，并抓线上首页确认 `APP_VERSION`。
6. 写 `qa/release-v{NN}.md`（格式参照 `qa/release-v116.md`：功能梳理表 + 检查发现 + 逐项核查 + 回归与上线记录）。
7. `git commit` 每个任务一次；发布提交单独一次（`release: V1.17 / V67`）。

---

## 12. 决策项：建议与理由（**待批准**）

> 状态说明：D-06 已由负责人决定（B）；其余 9 项为我的建议，**你回复"批准"或指定编号+选项后生效**。未生效前对应任务按"默认"列执行或保持不实施。

| 编号 | 决策 | 我的建议 | 理由 | 状态 |
| --- | --- | --- | --- | --- |
| D-01 | 触屏端成员排序交互 | **A 卡片底部顺序条** | 顺序是卡墙的高频操作（谁在前），必须一眼可见；B 长按拖拽在手机浏览器里与页面滚动冲突，且要用 pointer events 重写拖拽（工作量约 3 倍、回归面覆盖拖拽+折叠+动画）；C 独立弹层多一次点击、可发现性差。A 改动最小、单提交可回滚、回归用例唯一。代价是卡片高约 50px，由 B3 统计压缩补偿。 | 待批准 |
| D-02 | 手机卡片"置顶"是否长按才显示 | **A 图标化常显（实施中改为：保持原按钮 + 顺序条 ↑↓）** | 实施时发现"隐藏 pw-pin 由 ⤒ 取代"会打破既有门禁 MOB-07（390 触屏点 pw-pin 置顶可用），构成回归。故最终：置顶仍用原 `.pw-pin`（触屏可见），顺序条只放 ↑/↓，两个入口职责不重叠（置顶 vs 调序）。B"长按才显示"可发现性差，不采用。 | 已批准（实施偏差已记录） |
| D-03 | 成员端是否保留"看板"入口 | **A 隐藏** | 成员端看板与"我的工作"数据同源（都是自己的任务），四列里通常三列是空的；隐藏后成员端导航从 3 套降到 0 套，首屏信息密度显著提升。实测成员端 `.pw-card` 数量为 0，说明成员端基本没在用卡墙，隐藏成本低。若将来成员需要"看别人的工作"，那属于权限需求，应单独立项，不在本次范围。 | 待批准 |
| D-04 | 是否做"常用节点模板" | **A 不做** | 模板清单（如"请示/合同/报销/付款"）目前只是我的推测，不是你确认过的业务流程；E3 的"节点截止继承任务截止"已经解决"每次都要填日期"这个主要摩擦。模板会引入新的维护面（模板列表、停用、版本、与审批的关系），在 33 条任务的体量下不划算。等 E3 上线后如果仍觉得重复，再单独立项。 | 待批准 |
| D-05 | 16:30 增量提醒口径 | **A 新分派 + 未读沟通** | 这两类正是"08:30 之后才产生、不提醒就会漏"的信息；任务级到期/逾期已在 08:30 覆盖，重复发没有增量价值、只会让人麻木。实现上只是在 `entries` 末尾加过滤、默认行为不变，风险低。空清单不发信。 | 待批准 |
| D-06 | 是否使用企业微信群机器人 | **B 不做** | 你已决定。个人微信群无官方 API，企业微信群机器人需要另建群与 webhook，当前不具备。 | **已定** |
| D-07 | `wechat_notify` 字段 | **B 禁用 + 改文案** | F4 取消后该字段无任何实现，UI 上"接收微信汇总（负责人）"是空承诺，会让人以为勾了就能收到。禁用 + 文案改"（暂未启用）"成本极低，接口侧忽略传入值避免脏数据；数据库列保留不动，将来复活 F4 时无需迁移。 | 待批准 |
| D-08 | 是否批准数据库变更（周期任务模板） | **B 不批准** | 这是全案唯一需要改表结构的一项，而它要解决的"每周/每月重复派活"需求**尚未被验证**（你此前没提过）。DDL 一旦上线难以简单回滚（表结构 + 数据 + 备份链 + 平台迁移路径都未确认）。更稳的顺序是先用 E6「复制为新任务」（纯前端、0 DDL）验证是否真有重复派活需求，有再上模板。 | 待批准 |
| D-09 | 是否开启到期自动转"进行中" | **暂不做**（连只读徽标与 `start_date` 入口一起推迟） | 三个理由：① 自动改状态会同时污染三处语义——统计分布（待开始/进行中）、审批链路（`doing→done` 才走完结审批，自动转 doing 会让"谁在什么时候开始"失去人工痕迹）、提醒口径（逾期与进行中是两个独立维度，混淆后文案失真）；② "什么时候算开始"是业务判断（有人提前干、有人到期才动），机器替不了；③ 只读徽标与现有 `taskDueTag` 的逾期/今天/明天标签重复，增量价值很低，而它需要先改服务端三处字段白名单。建议等 F1/F2 上线后看一段时间数据再定。 | 待批准 |
| D-10 | 是否新增 E6「复制为新任务」 | **建议做** | 这是 D-08 的零风险替代：纯前端、走现有 `POST /api/task/add`、不改服务端、不改数据库，却能验证"是否有重复派活需求"。若验证下来确实高频，再评估 F9 模板。成本约 1 张任务卡（UI-84）。 | 待批准 |

**批准后的连带变更（已写入本文件，无需再改）**：D-06=B → F4 取消、F6 改为并入 F7 的"最近一次成功发信"、F8 走禁用方案、纪律第 16 条；D-09=不做 → F10 取消、UI-81/SRV-42 作废；D-08=B → F9 保持"禁止实施"。

---

## 13. 明确不做（Out of Scope）

- **不做任何微信推送**（D-06 已定）：不用企业微信群机器人、不用个人微信群任何非官方方案。
- 不做原生 App、小程序、桌面客户端；不引入 PWA / Service Worker。
- 不做消息推送（Web Push）、短信、钉钉/飞书集成。
- 不做多语言、深色模式、主题切换。
- 不做权限模型重构、角色细分、字段级权限。
- 不做数据看板/图表、BI 报表（周报仅文本）。
- 不做任务依赖关系、甘特图、子任务层级。
- 不做文件上传（保持"粘贴链接"）。
- 不重构代码结构（不拆模块、不上构建工具、不改文件组织）。
- 不改数据库表结构（F9 未批准）。
- 不改线上域名、证书、运行时版本、平台配置。

---

## 14. 附录：本轮已回答的三个业务问题（供实施时对齐语义）

1. **邮件提醒没有停**：Windows 计划任务 `QW-AdminWorkbench-DailyReminder` 每天 08:30 触发，2026-12-30 08:30:02 成功发给唐丽、刘剑华。`sender/send_log.txt` 逐日有记录。"感觉没有"的四个可验证原因：① 只有当天真有待办且填了真实邮箱的人才收（无条目不发空信，`server.js:809`）；② 何海荣/黄霭霖邮箱仍是 `@example.com`，被 `isReal`（`:829`）排除；③ 只在 08:30 拍一次快照（任务 #1076 建于 09:34，其"今天截止"节点当天无邮件）；④ 微信从未自动（`wechat_notify` 字段 `:818` 透出，但 `send_daily.py` 0 处引用）——现按 D-06/D-07 明确为"暂不启用"。
2. **提醒覆盖范围**：节点截止 ≤ 明天、任务整体已逾期、新分派未处理节点、未读沟通、负责人超 24h 待审。**不覆盖**：无 `due_date` 的节点、任务级"今天/明天到期"（F1 补）、待验收任务。
3. **审批逻辑（现状）**：节点级由经办人自己勾选核销，**不需要**负责人审批；任务级"完成"需要负责人审批（`doing→done` 走完结申请）。整项工作的完成必须经负责人审批，节点不审批。本实施书不改变该语义（纪律第 4 条）。

## 15. 落地进度与门禁记录（2026-12-30 收尾）

| 批次 | 状态 | 关键提交 | 说明 |
|---|---|---|---|
| A / B / C / D | 已完成并提交 | `e8baf8a` / `f593c61` / `9f37e3a` / `8f2648b` | 三处门禁冲突按纪律改实现或改断言语义，未放宽断言 |
| E | 已完成并提交 | `f81af32` | 批量模式逐条调既有端点、并发 3；复制为新任务 |
| F | 已完成并提交 | 见 F+G 合并提交 | 三通道提醒、升级项、周报、诊断面板、微信禁用 |
| G | 已完成并提交 | 同上 | 骨架屏、手机弹层下滑关闭 |
| 行业门禁 | 已完成并提交 | `4b82e6e` | `release_gate.py` 11 条：axe、键盘、XSS、效能预算、静态结构、七档视口、版本与凭据 |

- 回归基线：`server 41/41`、`ui 104/104`、`mail 18/18`、`release_gate 11/11`。
- 新增用例：SRV-37~42、MAIL-16~18、UI-75~84（含 80/82/83）。
- 发布记录：`qa/release-v117.md`；版本 `V1.17 (2026-12-30)`，制品 `V67`。
- 未做（按决策）：微信推送、F9 DDL、F10。遗留观察：全明细视图同一 `data-task` 出现过两次，待定性。
