<div align="center"><br><br>

<img src="docs/assets/banner-xicheng.png" alt="行政後勤工作台" width="720"/>

<br><br>

# 行政後勤工作台

<sub>A D M I N &nbsp;·&nbsp; L O G I S T I C S &nbsp;·&nbsp; W O R K B E N C H</sub>

<br>

<sub>― 分派有據，節點可驗，催辦不擾 ―</sub>
<sub>節點驅動 · 審批閉環 · 每日郵件提醒</sub>

<br>

![](https://img.shields.io/badge/version-V1.14-141414?style=flat-square)
![](https://img.shields.io/badge/node-%3E%3D20-141414?style=flat-square)
![](https://img.shields.io/badge/python-3.x-141414?style=flat-square)
![](https://img.shields.io/badge/stack-Node%20%2B%20Supabase-141414?style=flat-square)
![](https://img.shields.io/badge/regression-34%20%2B%2071%20%2B%2015-141414?style=flat-square)

<br>

<sub>[序](#序) &nbsp;·&nbsp; [覽](#覽) &nbsp;·&nbsp; [適用](#適用) &nbsp;·&nbsp; [器](#器) &nbsp;·&nbsp; [法](#法) &nbsp;·&nbsp; [沿革](#沿革) &nbsp;·&nbsp; [問](#問)</sub>

<br><br>

<img src="docs/assets/seal-xicheng.png" alt="西城閒人" width="72"/>

<br></div>

---

## 序 <a id="序"></a>

凡治行政後勤者，事不患多，患其不知誰為之、至何時、是否已畢。

本倉收一套**多用戶任務／分派／提醒工作台**：負責人分派工作至成員與節點，成員登錄只見自己與協作之事；節點逐項勾選，狀態隨之而進；涉他人之發起、刪除、完結、重開，皆歸負責人審批；每日晨時以郵件催辦，未勾者不厭其煩，已畢者不復相擾。

全器不假框架：**一頁 HTML 為面，一 Node 服務為樞（僅內置模組），Supabase（PostgREST）為簿**，另有純標準庫 Python 發信器一枚，可置於任一常開之機。

<sub>※ 本倉為**通用可部署版本**：不含任何內部網址、品牌素材或私有配置；以 `PUBLIC_URL` 指定自有站址，以本機忽略檔配置寄信與右下角品牌入口即可。頁面左上角版本角標（現為 `V1.14 (2026-12-29)`）可驗是否載入最新，配合 Ctrl+F5。</sub>

<br>

## 覽 <a id="覽"></a>

<sub>※ 下列特點皆見於 V1.14 現行版本；頁面與文件一律以角色稱呼，不書真實人名。</sub>

| 號 | 特點 | 要目 |
|---|---|---|
| 〇一 | **角色與所見** | 負責人可觀全員、分派與審批；普通成員只見本人主辦、協作及掛名節點之事。口令以 `scrypt` 加鹽哈希，令牌用 HMAC，登出／改口令之吊銷持久化於 `settings`，重啟不失效 |
| 〇二 | **節點驅動狀態** | 任務拆為節點；全部節點勾畢，僅涉本人即直接完結，涉他人則自動轉完結申請；取消勾選自動退回。已完結者不再計逾期，歸入「已完成」分組 |
| 〇三 | **審批閉環** | 人人可發起／刪除／完結；只涉本人直接生效，涉及他人須負責人審批，申請存於 `settings`（`approval:<id>`），無新表新列。批准完結時複核全部節點，未勾畢則返回 409 `NODES_NOT_DONE`，杜絕誤歸檔 |
| 〇四 | **重開與時限** | 已完結任務之重開須經負責人審批（負責人與主辦人可直開）；`tasks.completed_at` 記完成時刻、退回時清空；逾 24 小時未處理之 `complete`／`publish`／`delete`／`reopen` 四類申請分類提醒負責人，普通成員不收 |
| 〇五 | **歸檔感知與代完結** | 卡片同時示「節點 x/y · 全任務 a/b」，並列出其餘未勾節點之歸屬人；負責人可確認後直接完結（`POST /api/task/forceClose`）。代為置完成之節點記 `closed_via='boss_force'` 並顯示「代完結」徽標，經本人重勾／重開即清除；歸檔前播退場動效、歸檔後自動展開「已完成」並短暫高亮 |
| 〇六 | **溝通未讀** | 評論掛於事項級；他人新評論亮「未讀 N」徽標與頂欄全局「溝通提醒」入口，點擊直達並定位新評論，會話內保留「新」標籤。已讀遊標存 `settings`（`cmt_read:<memberId>`），單調不回退、CAS 樂觀鎖防多端競態；「全部標為已讀」一次 CAS 原子合併；45 秒增量輪詢只替換槽位，不重建整頁、不搶焦點 |
| 〇七 | **日常操作** | 人員／看板／管理三視圖、任務詳情卡、評論、搜尋、篩選、排序、置頂、導出、活動日誌、主辦／協作拆分、優先級文字徽標、主辦人可編輯本人主辦任務（非主辦成員唯讀）、編輯軟鎖與衝突草稿，桌面浮層與手機響應式兼備 |
| 〇八 | **每日催辦** | 服務端只「算提醒＋記待辦」，不持 SMTP 憑據；發信由獨立 `sender/send_daily.py` 為之，按人按日冪等，空清單絕不發空信。未讀溝通併入既有每日郵件（不增封數），自檢郵件與彙總回執皆降噪 |
| 〇九 | **審批結果閉環** | 頂欄「我的申請」對全體可見，成員只讀本人申請與駁回原因 `note`，無審批按鈕；`appr_seen:<memberId>` 遊標 CAS 記錄已讀結果，首登寫基線免歷史紅點轟炸，新批准／新駁回經 45 秒輪詢亮紅點，換端重登仍生效 |
| 一〇 | **新分派提醒** | `nodes.assigned_at` / `assigned_by` 區分新加與改派節點（只改名稱或截止日不刷新）；卡片琥珀「新派 N」膠囊＋節點行「新派」高亮，與紅色評論未讀區分；`node_assign:<memberId>` 遊標 CAS 持久化，併入每日郵件且與臨期節點按 id 去重；存量節點 `assigned_at` 留空不偽造 |
| 一一 | **卡牆與動效** | 負責人「人員視圖」預設緊湊摘要卡牆（一屏看全員、逾期／待辦／完成度／2 條最急事項）＋點擊下鑽明細面板；電腦拖拽與觸屏「↑ 置頂」雙通道排序、我的順序／按工作壓力排（逾期數→待辦數）／恢復默認；卡牆重排 FLIP 歸位動效與三處導航滑動指示器、視圖入場錯峰動效，皆尊重系統減少動態效果 |
| 一二 | **手機端重排與入口** | 管理頁任務卡標題與操作分欄（三按鈕豎排、文字單行）、首屏常駐「＋發起」、詳情／編輯改為底部面板且鎖背景滾動並保持勾選位置與焦點、熱區 ≥40×40 與輸入 16px、Toast 與底部導航不重疊、切視圖只留單層淡入；右下角平臺膠囊可由本機配置換用自訂圖標、文案與跳轉地址，隨平臺明／暗底自動配字色，保留原圓角與懸浮提示 |

<br>

## 適用 <a id="適用"></a>

| 場景 | 為何相宜 |
|---|---|
| **行政後勤、辦公室、活動籌備等小型團隊（約 5–30 人）** | 一人分派、多人協作，節點即驗收標準；無須為其另置重型專案管理系統 |
| **任務需跨人接力、崗責需留痕者** | 主辦／協作／節點歸屬清晰，活動日誌與 `completed_at` 可回溯 |
| **涉他人變動須上級把關者** | 發起、刪除、完結、重開四事皆有審批閉環，申請進度與批駁結果紅點對當事人可見，權限隔離逐項核驗 |
| **習慣郵件催辦、不常駐即時通訊者** | 每日 08:30 定時按人彙總逾期／當日／次日事項及未讀溝通，不增郵件封數；事已勾畢、話已讀畢即不再發 |

<sub>※ **不宜之處**：需企業 SSO、多租戶隔離、高並發強一致寫入、真實附件上傳，或完整工作流引擎（會簽、條件分支、並行網關）者，本器未備。</sub>

<sub>※ **已知取捨**：狀態並發為「後寫覆蓋」，無全庫樂觀鎖（僅已讀遊標用 CAS）；令牌存 `localStorage`，XSS 防護取平台 WAF＋後端連結協議白名單＋前端轉義三層；登入節流與冪等快取為單實例內存；附件為 `http/https` 白名單連結式，非檔案上傳。</sub>

<br>

## 器 <a id="器"></a>

<sub>※ 倉庫根即本目錄；真實配置、發信狀態、上線 QA 證據含私隱與生產元信息，皆為 `.gitignore` 所擯。</sub>

| 號 | 路徑 | 內容 | 入 Git |
|---|---|---|:---:|
| 〇一 | `app/index.html` | 單檔前端：登錄、人員／看板／管理三視圖、詳情卡、評論、搜尋、篩選、排序、置頂、導出、活動日誌、角色管理 | 是 |
| 〇二 | `app/server.js` | Node 服務端（僅內置模組）：HMAC 令牌、權限、PostgREST 讀寫、提醒計算、發信待辦與審批／未讀介面 | 是 |
| 〇三 | `app/package.json` | 版本單一來源 `version` 與 Node ≥ 20 約束 | 是 |
| 〇四 | `sender/send_daily.py` | 每日郵件提醒發信器，純標準庫；`--send`／`--dry-run`／`--test-self`／`--help` | 是 |
| 〇五 | `sender/reminder_config.json.example` | 配置樣例；複製為 `reminder_config.json` 並填 SMTP 授權碼（已忽略） | 是 |
| 〇六 | `sender/run.bat` · `run-send-daily-*.cmd` · `.vbs` | 人工雙擊與 Windows 任務計劃之無窗啟動器 | 是 |
| 〇七 | `migrations/` | 冪等 DDL：`2026-12-24-tasks-completed-at.sql`、`2026-12-25-nodes-closed-via.sql`、`2026-12-25-nodes-assigned.sql` | 是 |
| 〇八 | `tests/prelaunch/` | 本地回歸：服務端 32 項、Chromium E2E 67 項（含 390／360px 真觸屏與手機幾何門禁）、發信器 15 項、無障礙掃描；`mock_stack.js` 全程內存 mock，不碰線上 | 是 |
| 〇九 | `tests/*.py` | 歷史線上腳本，僅作歸檔；口令改由環境變量讀取 | 是 |
| 一〇 | `docs/assets/` | 本頁橫幅與朱印素材 | 是 |
| — | `sender/reminder_config.json` · `send_state.json` | SMTP 憑據與發信冪等狀態 | 否 |
| — | `app/capsule-config.json` | 右下角品牌膠囊的本機配置（`targetUrl`、`iconUrl`、`label`、`ariaLabel`）；含內部地址與品牌素材，不入库 | 否 |
| — | `qa/` 下之備份、截圖、發布回執與 `release-v*.md` | 生產元信息與成員資料，只留本機 | 否 |

<br>

## 法 <a id="法"></a>

### 數據與部署

數據表（`schema: tenant_*`，頁面綁定 Supabase）：`members` `tasks` `nodes` `task_members` `comments` `wflog` `reminders` `settings`。平臺注入 `SUPABASE_URL` / `SUPABASE_ANON_KEY`，`PUBLIC_URL` 定站址；新表命名須避開平臺佔用名（`activity` 曾衝突，故用 `wflog`）。

1. 改 `app/` → 於 QW Pages 發佈動態頁（入口 `server.js`）。
2. 結構變更以 `apply_migration` 行冪等 DDL；平臺禁 `NOTIFY pgrst`，PostgREST 會自動識別新列。
3. 頁面左上角版本角標與 `app/package.json` 的 `version` 對應，更新後 Ctrl+F5 驗證。

### 郵件提醒

配置文件 `sender/reminder_config.json`（由 `.example` 複製），填 `smtp_user`、`smtp_pass`（QQ 郵箱 SMTP 授權碼）、`owner_email`、`boss_code`；收件人須於「設置」填真實郵箱。命令**必須顯式指定模式**，無參或未知參數只印用法並以退出碼 `2` 結束，絕不發信：

```powershell
python sender/send_daily.py --send        # 正式發送（當天冪等，已排除已發）
python sender/send_daily.py --dry-run     # 演練（不發信、不連 SMTP、不寫狀態）
python sender/send_daily.py --test-self   # 自檢（只發負責人一封，標明測試郵件）
python sender/send_daily.py --help        # 用法
```

<sub>※ 狀態存 `sender/send_state.json`：SMTP 成功後先寫本地狀態，再調 `/api/confirm`；確認失敗下次僅補確認，不重複發信。狀態檔損毀或不可寫時停止，勿刪之以「強行重發」。彙總回執預設 `summary_mode: "issues"`，唯異常時發。</sub>

<sub>※ Windows 任務計劃 `QW-AdminWorkbench-DailyReminder` 每日 08:30 以 `--send` 運行（僅當前 Windows 用戶登錄時可跑）；停用：`schtasks /Delete /TN "QW-AdminWorkbench-DailyReminder" /F`。`run.bat` 末尾 `pause`，只供人工雙擊，勿用於無人值守。</sub>

### 品牌膠囊

`app/server.js` 於 `GET /capsule-config.json` 提供本機配置（`app/capsule-config.json`，已忽略，部署時隨包放置）；無此檔時前端保持平臺默認膠囊，源碼與公倉皆不含內部地址或品牌圖標。`iconUrl` 只接受 `data:image/`、`/` 或 `https://` 開頭；字色依膠囊底色亮度自動切換明／暗，桌面指針設備略降字重與對比。點擊與 Enter／Space 在捕獲階段攔截平臺默認跳轉，改開配置之 `targetUrl`。

### 回歸之門

```powershell
node tests/prelaunch/server_check.js
$env:PYTHONIOENCODING='utf-8'
python tests/prelaunch/ui_regression.py
python tests/prelaunch/mail_check.py
python tests/prelaunch/a11y_local.py     # axe 無障礙掃描（需聯網取 axe-core）
```

<sub>※ V1.14 基線：服務端 **34/34**、UI E2E **71/71**（含手機端觸屏與幾何門禁、日期/狀態展示與詳情位置保持、彈層疊放順序）、發信器 **15/15**、axe **0 違規**。詳見 `tests/prelaunch/README.md`。</sub>

<br>

## 沿革 <a id="沿革"></a>

<sub>※ 點到為止；逐版上線記錄、證據與回滾路徑見本機 `qa/`。</sub>

| 版 | 日期 | 迭代要目 |
|---|---|---|
| **V1.0** | 2026-12-23 | 版本規範重開，確立單一來源 `APP_VERSION` 與帶日期角標；回歸腳本跟進桌面控件選擇器 |
| **V1.1** | 2026-12-23 | 人人可發起／刪除／完結：僅涉本人直接生效，涉他人轉負責人審批（`settings` 存申請與審批面板） |
| **V1.2** | 2026-12-24 | 節點驅動狀態與已完成歸檔顯示：全勾自動完結／轉審批、重開退回；完成後不顯逾期、劃線不劃人名、優先級改文字徽標 |
| **V1.3** | 2026-12-24 | 完結與重開治理：批准時複核節點防誤歸檔、重開審批、`completed_at`、逾 24h 審批提醒、令牌吊銷持久化、發信日誌 |
| **V1.4** | 2026-12-25 | 歸檔感知與動效：全任務節點計數與剩餘歸屬提示、`forceClose`、退場／高亮動效；郵件降噪（自檢標識、異常才發彙總、拒發空信） |
| **V1.5** | 2026-12-25 | 溝通未讀紅點：事項級未讀徽標與頂欄全局入口、已讀遊標 CAS 防競態、45 秒局部增量輪詢，手機端首屏可見 |
| **V1.6** | 2026-12-25 | 審批結果閉環：「我的申請」與結果紅點、駁回原因可見；未讀溝通併入每日郵件、逾 24h 提醒擴至四類；`closed_via` 代完結留痕；全部標已讀與交互精修 |
| **V1.7** | 2026-12-25 | 新增／改派節點提醒：`assigned_at` / `assigned_by`、琥珀「新派 N」與節點行高亮、併入每日郵件；修復輪詢亮角標後詳情未刷新節點；390／360px 觸屏專項驗證 |
| **V1.8** | 2026-12-25 | 負責人「人員視圖」緊湊卡牆改版：摘要卡牆＋下鑽明細面板、拖拽／置頂雙通道排序、我的順序／按風險排／恢復默認，普通成員保持單人明細 |
| **V1.9** | 2026-12-25 | 卡牆重排 FLIP 歸位動效（拖拽、置頂、排序切換共用），尊重減少動態效果偏好 |
| **V1.10** | 2026-12-25 | 視圖切換動效：三處導航條統一滑動選中指示器、`viewIn` 入場與看板列／卡牆錯峰上浮 |
| **V1.11** | 2026-12-25 | 手機端重排與交互修復（P0／P1／動效）：管理卡分欄、首屏主入口、底部面板與焦點保持、熱區與字號、Toast 避讓、單層淡入；新增 12 項 390／360px 幾何門禁；右下角品牌入口改為本機配置驅動並自適應明暗底；「按風險排」更名「按工作壓力排」；全倉去除實例網址與本機路徑，成通用可部署版本 |
| **V1.12** | 2026-12-25 | 日期與狀態口徑修復：看板／人員視圖／詳情的節點與任務截止日固定顯示完整日期（已完成保留、未設截止明示、僅臨期疊相對標籤）；人員卡牆與明細顯示真實狀態並帶截止日；「創建於」與 CSV 按本地時區；詳情改優先級／推進狀態保持滾動與焦點；完結審核中任務的節點逾期不計入個人卡；新增節點截止日前端預填且去除後端隱式繼承；「全部負責人」更名「全部相關人員」；新增 3 項回歸（33／69） |
| **V1.13** | 2026-12-27 | 彈層疊放順序修復：`openBox` 依開啟順序遞增 `z-index`，修復手機端在成員卡片（mMember）內點事項時詳情（mDetail）被压在下方、看似「點了沒反應」的問題；首頁審批入口改為純文字（「審批」／「申請」＋計數徽章），去除易誤解的 🗂 圖標；新增 2 項回歸閘門（69→71） |
| **V1.14** | 2026-12-29 | 主辦人編輯權限補全：`task/lock`、`task/lock/heartbeat`、`task/lock/release`、`task/update` 由僅負責人放寬為「負責人或任務主辦人」，詳情頁對主辦人顯示「編輯」並使用「保存修改」；主辦人編輯直接改「已完成」仍走完結審批；協作人/節點參與人不再看到會 403 的「推進到已完成」按鈕；同步修正「負責人負責人」文案重字 |
| **V1.15** | 2026-12-29 | 朱印換為書法款 `seal-xicheng.png`（替代 SVG 方框款），README 兩處引圖與 `.gitignore` 白名單同步更新 |
| *前期 v25–v35* | 2026-12-23 | 優先級徽標與排序、主辦／協作拆分、主辦人可編輯本人主辦任務（非主辦成員唯讀）、編輯軟鎖與衝突草稿、節點進度摺疊、左側篩選浮層、視圖切換動效 |

<br>

## 問 <a id="問"></a>

<details>
<summary>為何「節點 2/2」勾完仍未歸檔？</summary>
<br>卡片只展示該成員名下節點，而服務端歸檔條件是任務**全部**節點完成。V1.4 起卡片並示「全任務 a/b」並列出其餘未勾節點歸屬人；負責人可確認後「直接完結」。
</details>

<details>
<summary>為何每天仍收到工作提醒郵件？</summary>
<br>`/api/pending` 彙總逾期／今日／明日截止之未完成節點，並將未讀溝通併入同一封日報（不增封數），每日 08:30 按人按日冪等續發；查看完畢或勾畢後次日不再出現。自檢郵件已標明「測試郵件，非真實待辦」，彙總回執預設僅在異常時發送。
</details>

<details>
<summary>為何「我的申請」出現紅點？</summary>
<br>首次啟用時寫入當前時間基線，歷史已處理申請不亮紅點；其後新批准／新駁回才會點亮「新結果 N」。打開「我的申請」面板即自動標已讀並持久化，羅列駁回原因 `note`。
</details>

<details>
<summary>為何卡片出現琥珀色「新派 N」？</summary>
<br>有別人新增或改派了尚未完成的節點給你；只改名稱或截止日期不會刷新。點進詳情可定位新派節點並自動標已讀，次日郵件亦會隨日報列出；自己派給自己不亮。
</details>

<details>
<summary>公開倉是否包含真實郵箱、口令或生產數據？</summary>
<br>不含。`sender/reminder_config.json`、`send_state.json`、`qa/` 下備份、截圖、發布回執與逐版上線記錄皆由 `.gitignore` 擯除；`reminder_config.json.example` 僅為佔位文本。
</details>

<details>
<summary>此倉可以直接自建部署嗎？</summary>
<br>源碼齊備，但需自備 QW Pages（或兼容 Node 託管）與 Supabase 實例，按 `migrations/` 建表並注入環境變量；本地回歸可先以 `tests/prelaunch/mock_stack.js` 在內存中跑通，不碰線上數據。
</details>

<br>

---

<div align="center">

<img src="docs/assets/seal-xicheng.png" alt="西城閒人" width="60"/>

<br>

<sub>紙承墨，墨載意，意馭器</sub>
<br><sub>西城閒人 · 識</sub>
<br><sub>本專案尚未附許可文件，使用與再發布從後續聲明 · © 2026 ・ LEE20260315</sub>

</div>
