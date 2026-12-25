#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上线前浏览器端到端探索（Playwright / Chromium，目标当前线上）。

一条完整业务链路：负责人登录 → UI 建任务（协作+节点+链接）→ 搜索/导出/评论 →
成员登录 → 节点完成/评论/推进 → 负责人清理。另做移动端与基础可访问性观察。
只创建唯一 ZZZ_QA 临时任务并在 finally 里经 API 兜底删除；不修改成员、不发信。
输出：qa/artifacts/ui_e2e.json 及截图/CSV。
"""
import csv
import io
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

from playwright.sync_api import sync_playwright

from qa_accounts import account

BASE = "https://your-workbench.example"
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "qa" / "artifacts"
OUT.mkdir(parents=True, exist_ok=True)
RUN = datetime.now().strftime("%m%d-%H%M%S")
TAG = f"ZZZ_QA_{RUN}_E2E"
TITLE = f'=1+1 <img src=x onerror="window.__qaXss=1"> {TAG}'
COMMENT_XSS = f'<img src=x onerror="window.__qaXss=3"> 负责人评论_{RUN}'
RESULTS = []
NOTES = []
SCREENSHOTS = []
CONSOLE_ERRORS = []
PAGE_ERRORS = []
DIALOGS = []
CREATED_ID = None

ACCOUNTS = {
    "boss": account("负责人", "WB_QA_BOSS"),
    "boss2": account("刘忠光", "WB_QA_MEMBER_C"),
    "member": account("成员乙", "WB_QA_MEMBER_B"),
    "mobile": account("李嘉颖", "WB_QA_MEMBER_A"),
}


def record(cid, group, name, ok, detail="", severity="", expected=""):
    RESULTS.append({"id": cid, "group": group, "name": name, "pass": bool(ok), "expected": expected, "detail": str(detail)[:700], "severity": severity})
    print(f"[{'PASS' if ok else 'FAIL'}] {cid} {group} · {name} · {str(detail)[:240]}")


def note(s):
    NOTES.append(s)


def http_api(path, body=None, token=None, method=None, timeout=30):
    h = {"Content-Type": "application/json", "User-Agent": "workbench-prelaunch-ui-qa/1.0"}
    if token:
        h["Authorization"] = "Bearer " + token
    req = urllib.request.Request(BASE + path, data=(json.dumps(body).encode("utf-8") if body is not None else None), headers=h, method=method or ("POST" if body is not None else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode("utf-8", "replace")
            return r.status, (json.loads(txt) if txt else {})
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")
        try:
            return e.code, (json.loads(txt) if txt else {})
        except Exception:  # noqa: BLE001
            return e.code, {"raw": txt[:300]}
    except Exception as e:  # noqa: BLE001
        return -1, {"raw": repr(e)}


def api_login(name, code):
    st, js = http_api("/api/login", {"name": name, "code": code})
    return js.get("token") if isinstance(js, dict) else None


def save_result():
    payload = {
        "base": BASE, "run": RUN, "tag": TAG, "title": TITLE,
        "results": RESULTS, "notes": NOTES, "screenshots": SCREENSHOTS,
        "console_errors": CONSOLE_ERRORS[-20:], "page_errors": PAGE_ERRORS[-20:], "dialogs": DIALOGS[-20:],
    }
    (OUT / "ui_e2e.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def attach(page, label):
    def on_dialog(d):
        DIALOGS.append({"page": label, "type": d.type, "message": d.message[:300]})
        d.accept()
    page.on("dialog", on_dialog)
    page.on("pageerror", lambda e: PAGE_ERRORS.append(f"{label}: {e}"))
    page.on("console", lambda m: CONSOLE_ERRORS.append(f"{label}: {m.text[:300]}") if m.type == "error" else None)


def shot(page, name, full=False):
    p = OUT / name
    page.screenshot(path=str(p), full_page=full)
    SCREENSHOTS.append(name)
    return p


def tid(page, title):
    return page.evaluate("(title) => { const t = (typeof DATA !== 'undefined' && DATA) ? DATA.tasks.find(x => x.title === title) : null; return t ? t.id : null; }", title)


def close_setup_if_open(page, label):
    page.wait_for_timeout(700)
    if page.evaluate("() => document.getElementById('mSetup').classList.contains('on')"):
        note(f"{label}: 自动打开“欢迎加入/设置邮箱”弹层")
        btn = page.locator("#mSetup button", has_text="稍后再说")
        if btn.count():
            btn.first.click()
            page.wait_for_timeout(250)
        return True
    return False


def wait_app(page, role_text):
    page.wait_for_selector("#hd", state="visible", timeout=30000)
    page.wait_for_function("(roleText) => { const el = document.getElementById('who'); return el && el.textContent.includes(roleText); }", arg=role_text, timeout=30000)
    page.wait_for_function("() => typeof DATA !== 'undefined' && DATA && Array.isArray(DATA.tasks)", timeout=30000)


def login_ui(page, name, code, press_enter=False):
    page.wait_for_selector("#login", state="visible", timeout=30000)
    page.locator("#l_name").fill(name)
    page.locator("#l_code").fill(code)
    if press_enter:
        page.locator("#l_code").press("Enter")
        page.wait_for_timeout(800)
    # hover 的 translateY 过渡会让 Playwright 的稳定性检查反复重试；force 仍等待可见/可用
    page.locator("#login button.pri").click(force=True)


def main():
    global CREATED_ID
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--disable-dev-shm-usage"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", accept_downloads=True, reduced_motion="reduce")
        page = ctx.new_page()
        attach(page, "boss")
        try:
            page.goto(BASE + "/", wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(1000)
            page.wait_for_selector("#login", state="visible", timeout=30000)
            record("E2E-01", "入口/登录", "线上首页正常渲染登录表单", page.locator("#l_name").is_visible() and page.locator("#l_code").is_visible() and page.locator("#login button.pri").is_visible(), "登录输入框+按钮可见", "blocker")
            shot(page, "login-desktop-qa.png")
            note("login: 初始焦点=" + str(page.evaluate("() => document.activeElement && document.activeElement.id || document.activeElement.tagName")))
            record("A11Y-01", "可访问性", "登录页首个输入框默认获得焦点", str(page.evaluate("() => document.activeElement && document.activeElement.id || ''")) == "l_name", "初始焦点=" + str(page.evaluate("() => document.activeElement && (document.activeElement.id || document.activeElement.tagName)")), "low")

            # Enter 键是否提交
            login_ui(page, *ACCOUNTS["boss"], press_enter=True)
            still_login = page.locator("#login").is_visible() and not page.locator("#hd").is_visible()
            record("LOGIN-01", "入口/登录", "输入口令后按 Enter 可提交登录", not still_login, "按 Enter 后仍停在登录页" if still_login else "已进入工作台", "medium", "Enter 可登录")
            if still_login:
                page.locator("#login button.pri").click(force=True)
            wait_app(page, "负责人视图")
            boss_setup_auto = close_setup_if_open(page, "负责人")
            note(f"负责人登录后自动设置弹层：{boss_setup_auto}")
            page.wait_for_timeout(300)
            shot(page, "boss-people-desktop.png", full=True)
            boss_total = page.evaluate("() => DATA.tasks.length")
            boss_members = page.evaluate("() => DATA.members.length")
            note(f"UI baseline boss tasks={boss_total} members={boss_members}")
            record("E2E-02", "人员视图", "负责人看到人员视图与发起入口", page.locator("#btnTask").is_visible() and page.locator("#tabAdmin").is_visible() and page.locator("#app .card").count() >= 3, f"cards={page.locator('#app .card').count()} tabs=ok", "blocker")
            ov = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
            record("LAYOUT-01", "兼容/布局", "1440 宽桌面人员视图无横向溢出", not ov, f"scrollWidth={page.evaluate('() => document.documentElement.scrollWidth')} innerWidth={page.evaluate('() => window.innerWidth')}", "low")

            # 负责人提醒弹层：只预览，不点击复制/重置
            page.locator("#hd button", has_text="今日提醒").click()
            page.wait_for_selector("#mRem.on", timeout=10000)
            page.wait_for_function("() => { const r = document.getElementById('rlist'); return r && !r.textContent.includes('计算中'); }", timeout=15000)
            rem_text = page.locator("#rlist").inner_text()
            record("E2E-03", "今日提醒", "负责人可打开今日提醒预览", len(rem_text) > 0 and page.locator("#remActions").is_visible(), f"items_text_len={len(rem_text)} actions_visible={page.locator('#remActions').is_visible()}", "high")
            page.locator("#mRem .close").click()
            page.wait_for_timeout(200)

            # 设置弹层可打开并且有当前信息（绝不保存）
            page.locator("#hd button", has_text="设置").click()
            page.wait_for_selector("#mSetup.on", timeout=10000)
            record("E2E-04", "设置", "设置弹层显示当前姓名", page.locator("#s_name").input_value() == "负责人", f"s_name={page.locator('#s_name').input_value()}", "medium")
            page.locator("#mSetup button", has_text="稍后再说").click()
            page.wait_for_timeout(200)

            # 创建任务：负责人+协作人+节点+链接+说明
            page.locator("#btnTask").click()
            page.wait_for_selector("#mTask.on", timeout=10000)
            page.locator("#t_title").fill(TITLE)
            page.locator("#t_cat").select_option(label="其他")
            page.locator("#t_pri").select_option(label="高")
            page.locator("#t_owner").select_option(label="负责人")
            chip = page.locator("#t_collab label.chip", has_text="成员乙")
            chip.locator("input[type=checkbox]").check()
            page.locator("#mTask button", has_text="加一个节点").click()
            row = page.locator("#tNodes .nrow").first
            row.locator(".nname").fill("QA节点_" + RUN)
            row.locator(".nmem").select_option(label="成员乙")
            row.locator(".ndue").fill((date.today() + timedelta(days=2)).isoformat())
            page.locator("#mTask button", has_text="加一个链接").click()
            lrow = page.locator("#tLinks .lrow").first
            lrow.locator(".lname").fill("QA文档_" + RUN)
            lrow.locator(".lurl").fill("https://example.com/qa")
            page.locator("#t_desc").fill("上线前 QA 临时任务，验证后自动删除")
            shot(page, "task-form-desktop.png")
            page.locator("#mTask button", has_text="保存并分派").click()
            # 等弹层关闭或错误文案
            save_err = ""
            for _ in range(80):
                if not page.evaluate("() => document.getElementById('mTask').classList.contains('on')"):
                    break
                err_text = page.locator("#t_msg").inner_text().strip()
                if err_text:
                    save_err = err_text
                    break
                page.wait_for_timeout(200)
            created_ok = not save_err and not page.evaluate("() => document.getElementById('mTask').classList.contains('on')")
            record("E2E-05", "任务 CRUD", "负责人通过 UI 创建协作任务并保存", created_ok, f"save_err={save_err or '无'}", "blocker")
            if not created_ok:
                shot(page, "task-form-error.png")
                if save_err:
                    note("保存任务失败：" + save_err)
                return 2
            page.wait_for_function("(title) => typeof DATA !== 'undefined' && DATA && DATA.tasks.some(t => t.title === title)", arg=TITLE, timeout=20000)
            CREATED_ID = tid(page, TITLE)
            task = page.evaluate("(id) => DATA.tasks.find(t => t.id === id)", CREATED_ID)
            names = page.evaluate("(ids) => ids.map(id => (DATA.members.find(m => m.id === id) || {}).name || '')", task.get("owners", []))
            member_expected = page.evaluate("() => (DATA.members.find(m => m.name === '成员乙') || {}).id")
            node = (task.get("nodes") or [{}])[0]
            record("E2E-06", "任务 CRUD", "新任务包含协作人、节点、链接和说明", "成员乙" in names and task.get("ttype") == "collab" and node.get("member_id") == member_expected and len(task.get("links") or []) == 1 and bool(task.get("description")), f"task_id={CREATED_ID} owners={names} ttype={task.get('ttype')} node_member={node.get('member_id')} links={len(task.get('links') or [])}", "high")

            # 筛选与搜索
            page.locator("#fCat").select_option(label="其他")
            page.wait_for_timeout(250)
            cat_filter_ok = page.evaluate("() => DATA.tasks.filter(matchQ).filter(matchF).every(t => t.category === '其他')") and page.locator("#qcount").inner_text().startswith("显示 ")
            record("E2E-07", "筛选排序", "类别筛选只保留所选类别并显示计数", bool(cat_filter_ok), f"qcount={page.locator('#qcount').inner_text()}", "medium")
            page.locator("#qclear").click()
            page.wait_for_timeout(200)
            page.locator("#q").fill(TAG)
            page.wait_for_function("() => { const q = document.getElementById('qcount'); return q && q.textContent.startsWith('显示 1 / 共'); }", timeout=10000)
            record("E2E-08", "筛选排序", "搜索唯一临时任务返回 1 条", page.locator("#qcount").inner_text().startswith("显示 1 / 共"), page.locator("#qcount").inner_text(), "high")
            record("SEC-01", "输入安全", "任务标题中的 HTML 字面展示、未生成 img 且未执行脚本", page.locator("#app img").count() == 0 and page.evaluate("() => typeof window.__qaXss === 'undefined'") and "<img src=x" in page.locator("#app").inner_text(), f"app_img={page.locator('#app img').count()} qaXss={page.evaluate('() => window.__qaXss ?? null')}", "critical")
            shot(page, "boss-search-desktop.png", full=True)

            # CSV 导出：保留原始字节供解析，但用 .txt 扩展名避免被表格软件自动当公式执行
            csv_path = OUT / "task-export.probe.txt"
            with page.expect_download(timeout=15000) as dl:
                page.locator("#toolbar button", has_text="导出 CSV").click()
            download = dl.value
            download.save_as(str(csv_path))
            raw = csv_path.read_text(encoding="utf-8-sig")
            rows = list(csv.reader(io.StringIO(raw)))
            exported_title = rows[1][1] if len(rows) > 1 and len(rows[1]) > 1 else ""
            record("EXPORT-01", "导出", "搜索后导出 CSV 可下载并可解析", len(rows) >= 2 and len(rows[0]) == 14 and rows[0][1] == "标题", f"filename={download.suggested_filename} rows={len(rows)} cols={len(rows[0])}", "medium")
            dangerous = exported_title.lstrip().startswith(("=", "+", "-", "@"))
            record("SEC-02", "导出安全", "CSV 不把用户输入当公式（公式触发字符已中和）", not dangerous, f"exported_title={exported_title[:120]!r}", "high", "导出标题不以 = + - @ 开头")
            note("CSV line2 prefix: " + raw.splitlines()[1][:180] if len(raw.splitlines()) > 1 else "CSV 无第二行")

            # 详情弹层
            page.locator("#app .task .tt.clkrow").first.click()
            page.wait_for_selector("#mDetail.on", timeout=10000)
            page.wait_for_function("() => { const c = document.getElementById('cmtList'); return c && !c.textContent.includes('加载…'); }", timeout=15000)
            heading = page.locator("#mDetail h3").inner_text()
            record("E2E-09", "任务详情", "点击任务打开详情并加载沟通/动态区", page.locator("#mDetail.on").count() == 1 and heading == TITLE and page.locator("#cmtList").count() == 1 and page.locator("#actList").count() == 1, f"heading_len={len(heading)}", "high")
            record("SEC-03", "输入安全", "任务详情对标题进行转义（无注入 img/脚本）", page.locator("#mDetail img").count() == 0 and page.evaluate("() => typeof window.__qaXss === 'undefined'"), f"detail_img={page.locator('#mDetail img').count()} qaXss={page.evaluate('() => window.__qaXss ?? null')}", "critical")
            modal_role = page.locator("#mDetail").get_attribute("role")
            aria_modal = page.locator("#mDetail").get_attribute("aria-modal")
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            esc_closed = not page.evaluate("() => document.getElementById('mDetail').classList.contains('on')")
            record("A11Y-02", "可访问性", "详情模态框有 dialog 语义且 Escape 可关闭", bool(modal_role == "dialog" and aria_modal == "true" and esc_closed), f"role={modal_role} aria-modal={aria_modal} esc_closed={esc_closed}", "low")

            # 评论：文字带 HTML，用 Enter 提交
            page.locator("#cmtInput").fill(COMMENT_XSS)
            page.locator("#cmtInput").press("Enter")
            page.wait_for_function("() => { const c = document.getElementById('cmtList'); return c && c.textContent.includes('负责人评论'); }", timeout=15000)
            comment_body = page.locator("#cmtList .cmt-b").last.inner_text()
            record("E2E-10", "沟通记录", "负责人在详情内按 Enter 发送评论并立即显示", "负责人评论" in comment_body, f"body={comment_body[:100]!r}", "high")
            record("SEC-04", "输入安全", "评论内容中的 HTML 被转义、不执行脚本", page.locator("#cmtList img").count() == 0 and page.evaluate("() => typeof window.__qaXss === 'undefined'") and "<img src=x" in comment_body, f"cmt_img={page.locator('#cmtList img').count()} qaXss={page.evaluate('() => window.__qaXss ?? null')}", "critical")
            shot(page, "task-detail-desktop.png")

            # 负责人推进状态
            adv = page.locator("#mDetail .dfoot button.pri")
            record("E2E-11", "状态流转", "负责人详情内显示推进按钮", adv.count() == 1 and "推进到" in adv.first.inner_text(), f"buttons={adv.count()}", "medium")
            adv.first.click()
            page.wait_for_function("(id) => { const t = DATA.tasks.find(x => x.id === id); return t && t.status === 'doing'; }", arg=CREATED_ID, timeout=15000)
            page.wait_for_timeout(500)
            record("E2E-12", "状态流转", "负责人推进到「进行中」后数据刷新", page.evaluate("(id) => DATA.tasks.find(x => x.id === id).status", CREATED_ID) == "doing", "todo → doing", "high")
            page.locator("#mDetail .close").click()
            page.wait_for_timeout(200)

            # 清除搜索
            page.locator("#qclear").click()
            page.wait_for_function("() => { const q = document.getElementById('q'); return q && q.value === '' && document.getElementById('qcount').textContent === ''; }", timeout=10000)
            restored = page.evaluate("() => DATA.tasks.filter(matchQ).filter(matchF).length")
            total_now = page.evaluate("() => DATA.tasks.length")
            record("E2E-13", "筛选排序", "清除搜索恢复完整任务列表", restored == total_now, f"restored={restored} total={total_now} baseline_before_create={boss_total}", "medium")

            # 跨账号共用浏览器：把搜索词留给自己，再看普通成员登录后是否继承
            page.locator("#q").fill(TAG)
            page.wait_for_function("() => document.getElementById('qcount').textContent.startsWith('显示 1 / 共')", timeout=10000)
            page.locator("#hd button", has_text="退出").click()
            page.wait_for_selector("#login", state="visible", timeout=10000)
            token_cleared = page.evaluate("() => localStorage.getItem('wb_token') === null")
            record("LOGIN-02", "认证", "退出登录清除本地令牌并回到登录页", token_cleared and page.locator("#login").is_visible(), f"token_cleared={token_cleared}", "high")

            # 成员乙（协作人）登录
            _, member_before = http_api("/api/bootstrap", token=api_login(*ACCOUNTS["member"]))
            m_total = len(member_before.get("tasks", []))
            note(f"UI baseline member 成员乙 tasks={m_total}")
            login_ui(page, *ACCOUNTS["member"])
            wait_app(page, "个人视图")
            mem_setup_auto = close_setup_if_open(page, "成员乙")
            note(f"成员乙登录后自动设置弹层：{mem_setup_auto}")
            page.wait_for_timeout(300)
            inherited = page.locator("#q").input_value()
            qcount_text = page.locator("#qcount").inner_text()
            record("UX-01", "多用户/交接", "共享浏览器退出后，下一位用户不继承上一位的搜索筛选", inherited == "" and page.evaluate("() => DATA.tasks.filter(matchQ).filter(matchF).length") == m_total, f"上一位搜索词={inherited!r} qcount={qcount_text!r} 当前成员任务={m_total}", "medium", "新会话从空筛选开始")
            shot(page, "member-stale-filter.png")
            page.locator("#qclear").click()
            page.wait_for_timeout(200)
            record("ROLE-01", "权限/界面", "普通成员界面隐藏管理与发起入口", not page.locator("#btnTask").is_visible() and not page.locator("#btnAdd").is_visible() and not page.locator("#tabAdmin").is_visible(), f"btnTask={page.locator('#btnTask').is_visible()} tabAdmin={page.locator('#tabAdmin').is_visible()}", "high")
            page.locator("#q").fill(TAG)
            page.wait_for_function("() => document.getElementById('qcount').textContent.startsWith('显示 1 / 共')", timeout=10000)
            page.locator("#app .task .tt.clkrow").first.click()
            page.wait_for_selector("#mDetail.on", timeout=10000)
            page.wait_for_function("() => { const c = document.getElementById('cmtList'); return c && !c.textContent.includes('加载…'); }", timeout=15000)
            record("E2E-14", "多用户协作", "协作成员可见负责人新建的任务及节点", page.locator("#mDetail .node").count() == 1 and page.locator("#mDetail .node").inner_text().find("QA节点") >= 0, f"nodes={page.locator('#mDetail .node').count()}", "blocker")

            # 成员勾选自己的节点
            cb = page.locator("#mDetail .node input[type=checkbox]").first
            cb_enabled = cb.is_enabled()
            if cb_enabled:
                cb.check()
                try:
                    page.wait_for_function("(id) => { const t = DATA.tasks.find(x => x.id === id); return t && t.nodes && t.nodes[0] && t.nodes[0].done === true; }", arg=CREATED_ID, timeout=15000)
                except Exception as e:  # noqa: BLE001
                    note("成员勾选节点等待刷新失败：" + str(e)[:200])
            done_member = page.evaluate("(id) => { const t = DATA.tasks.find(x => x.id === id); return !!(t && t.nodes[0] && t.nodes[0].done); }", CREATED_ID)
            record("E2E-15", "多用户协作", "节点执行人可勾选自己的节点且状态已持久化", cb_enabled and done_member, f"checkbox_enabled={cb_enabled} done={done_member}", "high")

            # 成员评论
            page.locator("#cmtInput").fill("QA成员回复_" + RUN)
            page.locator(".cmtadd button", has_text="发送").click()
            page.wait_for_function("() => { const c = document.getElementById('cmtList'); return c && c.textContent.includes('QA成员回复'); }", timeout=15000)
            record("E2E-16", "多用户协作", "协作成员可发送评论并在详情即时看到", "QA成员回复" in page.locator("#cmtList").inner_text(), f"comments={page.locator('#cmtList .cmt').count()}", "high")

            # 成员推进状态（当前 doing → review）
            adv_m = page.locator("#mDetail .dfoot button.pri", has_text="推进到")
            member_adv_visible = adv_m.count() > 0
            if member_adv_visible:
                adv_m.first.click()
                try:
                    page.wait_for_function("(id) => { const t = DATA.tasks.find(x => x.id === id); return t && t.status === 'review'; }", arg=CREATED_ID, timeout=15000)
                except Exception as e:  # noqa: BLE001
                    note("成员推进状态等待失败：" + str(e)[:200])
            member_status = page.evaluate("(id) => DATA.tasks.find(x => x.id === id).status", CREATED_ID)
            record("E2E-17", "多用户协作", "协作成员推进进行中 → 待验收", member_adv_visible and member_status == "review", f"button={member_adv_visible} status={member_status}", "medium")
            shot(page, "member-task-detail.png")
            page.locator("#mDetail .close").click()
            page.wait_for_timeout(200)

            # 负责人重新登录，用 UI 管理视图删除
            page.locator("#hd button", has_text="退出").click()
            page.wait_for_selector("#login", state="visible", timeout=10000)
            login_ui(page, *ACCOUNTS["boss"])
            wait_app(page, "负责人视图")
            close_setup_if_open(page, "负责人-二次")
            page.wait_for_timeout(250)
            page.locator("#q").fill(TAG)
            page.wait_for_function("() => document.getElementById('qcount').textContent.startsWith('显示 1 / 共')", timeout=10000)
            page.locator(".tab[data-v='admin']").click()
            page.wait_for_selector("#app .atask", timeout=10000)
            row_ui = page.locator("#app .atask", has_text=TAG)
            record("E2E-18", "管理", "负责人管理视图可筛选到临时任务并看到删除入口", row_ui.count() == 1 and row_ui.locator("button", has_text="删除").count() == 1, f"matching_rows={row_ui.count()}", "medium")
            before_dialogs = len(DIALOGS)
            row_ui.locator("button", has_text="删除").click()
            page.wait_for_function("(id) => !DATA.tasks.some(t => t.id === id)", arg=CREATED_ID, timeout=20000)
            page.wait_for_timeout(400)
            deleted_ok = page.evaluate("(id) => !DATA.tasks.some(t => t.id === id)", CREATED_ID)
            _, after_boot = http_api("/api/bootstrap", token=api_login(*ACCOUNTS["boss"]))
            api_gone = not any(t.get("id") == CREATED_ID for t in after_boot.get("tasks", []))
            record("E2E-19", "任务 CRUD", "负责人经 UI 确认删除临时任务并持久移除", deleted_ok and api_gone, f"ui_gone={deleted_ok} api_gone={api_gone}", "high")
            if deleted_ok and api_gone:
                CREATED_ID = None
            asked = any("确定删除该任务" in d["message"] for d in DIALOGS[before_dialogs:])
            record("E2E-20", "任务 CRUD", "删除前有明确确认提示", asked, f"dialogs={[d['message'][:50] for d in DIALOGS[before_dialogs:]]}", "medium")
            shot(page, "admin-search-after-delete.png", full=True)

            record("CONSOLE-01", "稳定性", "关键 E2E 流程未出现未捕获页面异常", not PAGE_ERRORS, f"page_errors={len(PAGE_ERRORS)} last={PAGE_ERRORS[-1:] or '无'}", "high")
        except Exception as e:  # noqa: BLE001
            record("E2E-ABORT", "执行", "E2E 主流程未异常中止", False, f"{type(e).__name__}: {str(e)[:500]}", "blocker")
            try:
                shot(page, "e2e-failure.png")
                note("E2E 失败页面 HTML 片段：" + page.content()[:1000].replace("\n", " "))
            except Exception:  # noqa: BLE001
                pass
        finally:
            # 兜底删除临时任务，防止脚本中途失败遗留
            try:
                boss_token = api_login(*ACCOUNTS["boss"])
                if CREATED_ID and boss_token:
                    st, _ = http_api("/api/task/delete", {"id": CREATED_ID}, token=boss_token)
                    note(f"finally cleanup API task/delete id={CREATED_ID} -> HTTP {st}")
                    CREATED_ID = None
            except Exception as e:  # noqa: BLE001
                note("finally cleanup failed: " + str(e)[:300])
            save_result()
            ctx.close()

        # -------------------- mobile --------------------
        try:
            mctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
            mp = mctx.new_page()
            attach(mp, "mobile")
            mp.goto(BASE + "/", wait_until="domcontentloaded", timeout=45000)
            mp.wait_for_selector("#login", state="visible", timeout=30000)
            mp.wait_for_timeout(800)
            overflow_login = mp.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
            note(f"mobile login innerWidth={mp.evaluate('() => window.innerWidth')} scrollWidth={mp.evaluate('() => document.documentElement.scrollWidth')}")
            shot(mp, "login-mobile.png")
            record("MOB-01", "移动端", "390 宽手机登录页无横向溢出", not overflow_login and mp.locator("#login button.pri").is_visible(), f"overflow={overflow_login}", "medium")
            login_ui(mp, *ACCOUNTS["mobile"])
            wait_app(mp, "个人视图")
            close_setup_if_open(mp, "李嘉颖-mobile")
            mp.wait_for_timeout(400)
            overflow_people = mp.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
            shot(mp, "member-mobile-people.png", full=True)
            record("MOB-02", "移动端", "手机成员人员视图无横向溢出", not overflow_people, f"scrollWidth={mp.evaluate('() => document.documentElement.scrollWidth')} / innerWidth={mp.evaluate('() => window.innerWidth')}", "medium")
            bn_visible = mp.locator("#bottomnav").is_visible()
            bn_box = mp.locator("#bottomnav").bounding_box()
            record("MOB-03", "移动端", "底部导航在手机视口可见且完整落在屏内", bn_visible and bn_box is not None and bn_box["x"] >= -1 and bn_box["x"] + bn_box["width"] <= 391 and bn_box["y"] + bn_box["height"] <= 845, f"box={bn_box}", "medium")
            mp.locator("#bottomnav .bn[data-v='board']").click()
            mp.wait_for_timeout(500)
            overflow_board = mp.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
            shot(mp, "member-mobile-board.png", full=True)
            record("MOB-04", "移动端", "手机可切换到任务看板且无横向溢出", mp.locator("#bottomnav .bn[data-v='board']").get_attribute("class").find("on") >= 0 and not overflow_board, f"overflow={overflow_board} tasks={mp.locator('#app .task').count()}", "medium")
            mp.locator("#app .task .tt.clkrow").first.click()
            mp.wait_for_selector("#mDetail.on", timeout=10000)
            mp.wait_for_timeout(500)
            box = mp.locator("#mDetailBox").bounding_box()
            in_view = box is not None and box["x"] >= -1 and box["x"] + box["width"] <= 391 and box["y"] >= -1 and box["height"] <= 845
            shot(mp, "member-mobile-detail.png")
            record("MOB-05", "移动端", "手机详情弹层在屏内并可见", mp.locator("#mDetail").is_visible() and mp.locator("#mDetailBox h3").is_visible() and in_view, f"box={box}", "medium")
            if mp.locator("#mDetail .close").count():
                mp.locator("#mDetail .close").click()
            mctx.close()
        except Exception as e:  # noqa: BLE001
            record("MOB-ABORT", "移动端", "移动端检查未异常中止", False, f"{type(e).__name__}: {str(e)[:500]}", "medium")

        browser.close()

    save_result()
    fails = [r for r in RESULTS if not r["pass"]]
    print(f"\nSUMMARY: {len(RESULTS)-len(fails)}/{len(RESULTS)} PASS; FAIL={len(fails)}")
    for r in fails:
        print("  -", r["id"], r["severity"], r["name"], "|", r["detail"][:180])
    note("pageerrors=" + str(len(PAGE_ERRORS)) + " consoleerrors=" + str(len(CONSOLE_ERRORS)))
    return 0 if not (fails or PAGE_ERRORS) else 1


if __name__ == "__main__":
    sys.exit(main())
