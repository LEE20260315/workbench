# V35 上线执行记录（页面 v26）

- 时间：2026-12-23（Asia/Shanghai）
- 发布：QW Pages 动态页，deployment `5f9ac862-6f4b-438a-9563-25ccf091221c`，平台版本 **V35**
- 首次调用返回连接器临时错误未生效，重试一次成功；发布前后核对线上角标 **v25 → v26**
- 发布源已先同步为仓库 `app/`（index.html/server.js/package.json SHA 一致），避免漂移回退

## 独立复核（发布前，本地 mock）
- 服务端回归 server_check.js：**20/20 PASS**
- 浏览器 E2E ui_regression.py：**35/35 PASS**
- 发信器 mail_check.py：**12/12 PASS**
- 候选包 SHA-256 `bde1a926fba6b14c13d2ae9a9f628af21dc4ce7d3d0b973aa5d6985dd03280cc` 与记录一致

## 生产只读冒烟（发布后）
| 项 | 结果 |
| --- | --- |
| 负责人登录（未锁死） | PASS |
| bootstrap 任务数 | 24 PASS |
| 主办/协作字段返回 | PASS |
| 优先级字段返回 | PASS |
| 非参与者读评论 | 403 PASS |
| 非参与者读动态 | 403 PASS |
| 成员只见自己 | 7 条 PASS |
| CSP/安全头 | 存在 PASS |

## 仓库
- 提交 `35120c9`（V35 候选）；tag `v26-release` 指向该提交。
- 历史无明文口令/授权码（对象级扫描确认）。

## 残余风险（上线后观察）
- 真实 Supabase 并发/多实例、弱网/容量、Firefox/Safari/真机读屏、a11y 3 项 incomplete 未复跑。
- 编辑软锁为进程内存态（REVOKED/IDEM/lock）；平台若多实例或重启，锁/吊销记录可能丢失，需迁共享存储。
- 发信器真实批量发送与失败告警仍是既有风险；每日 08:30 计划任务指向仓库 sender。
