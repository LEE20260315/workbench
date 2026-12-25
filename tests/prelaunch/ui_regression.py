#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地上线前浏览器回归（Playwright/Chromium）。

启动 tests/prelaunch/mock_stack.js：内存 PostgREST + 真实 app/server.js。
不连接线上、不读生产口令、不写真实数据。覆盖旧 UI 基线中的 6 个失败项，
并补一轮负责人→成员→负责人的完整本地 E2E 冒烟。
产物：qa/artifacts/regression_ui.json、少量本地截图/导出探针。
"""
import csv
import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "qa" / "artifacts"
ART.mkdir(parents=True, exist_ok=True)
OUT = ART / "regression_ui.json"
RUN = datetime.now().strftime("%m%d-%H%M%S")
TAG = f"ZZZ_QA_LOCAL_{RUN}_E2E"
TITLE = f'=1+1 <img src=x onerror="window.__qaXss=1"> {TAG}'
COMMENT_BOSS = f'<img src=x onerror="window.__qaXss=3"> 本地负责人评论_{RUN}'
COMMENT_MEMBER = f"本地成员回复_{RUN}"

RESULTS = []
SCREENSHOTS = []
PAGE_ERRORS = []
CONSOLE_ERRORS = []
DIALOGS = []
CREATED_ID = None
BASE = None


def record(cid, name, ok, detail="", severity="medium"):
    RESULTS.append({"id": cid, "name": name, "pass": bool(ok), "detail": str(detail)[:1000], "severity": severity})
    print(f"[{'PASS' if ok else 'FAIL'}] {cid} {name} · {str(detail)[:260]}")


def shot(page, name, full=False):
    p = ART / name
    page.screenshot(path=str(p), full_page=full)
    SCREENSHOTS.append(name)
    return p


def attach(page, label):
    page.on("dialog", lambda d: (DIALOGS.append({"page": label, "type": d.type, "message": d.message[:300]}), d.accept()))
    page.on("pageerror", lambda e: PAGE_ERRORS.append(f"{label}: {e}"))
    def on_console(m):
        if m.type == "error":
            CONSOLE_ERRORS.append(f"{label}: {m.text[:300]}")
    page.on("console", on_console)


def wait_app(page, role_text):
    page.wait_for_selector("#hd", state="visible", timeout=30000)
    page.wait_for_function("(roleText) => { const el = document.getElementById('who'); return el && el.textContent.includes(roleText); }", arg=role_text, timeout=30000)
    page.wait_for_function("() => typeof DATA !== 'undefined' && DATA && Array.isArray(DATA.tasks)", timeout=30000)


def click_view(page, v):
    for sel in (f'.rn[data-v="{v}"]', f'.tab[data-v="{v}"]', f'#bottomnav .bn[data-v="{v}"]'):
        loc = page.locator(sel)
        try:
            if loc.count() and loc.first.is_visible():
                loc.first.click()
                return True
        except Exception:
            pass
    return False


def close_setup_if_open(page, label=""):
    page.wait_for_timeout(500)
    if page.evaluate("() => { const m=document.getElementById('mSetup'); return !!(m && m.classList.contains('on')); }"):
        btn = page.locator("#mSetup button", has_text="稍后再说")
        if btn.count():
            btn.first.click()
            page.wait_for_timeout(250)
        return True
    return False


def login_ui(page, name, code, enter=True):
    page.wait_for_selector("#login", state="visible", timeout=30000)
    page.locator("#l_name").fill(name)
    page.locator("#l_code").fill(code)
    if enter:
        page.locator("#l_code").press("Enter")
    else:
        page.locator("#login button.pri").click(force=True)


def api(base, path, body=None, token=None, method=None):
    h = {"Content-Type": "application/json", "User-Agent": "workbench-prelaunch-local-ui/1.0"}
    if token:
        h["Authorization"] = "Bearer " + token
    req = urllib.request.Request(base + path, data=(json.dumps(body).encode("utf-8") if body is not None else None), headers=h, method=method or ("POST" if body is not None else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            txt = r.read().decode("utf-8", "replace")
            return r.status, (json.loads(txt) if txt else {})
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")
        try:
            return e.code, (json.loads(txt) if txt else {})
        except Exception:
            return e.code, {"raw": txt[:300]}
    except Exception as e:
        return -1, {"raw": repr(e)}


def api_login(base, name, code):
    st, js = api(base, "/api/login", {"name": name, "code": code})
    return js.get("token") if isinstance(js, dict) else None


def start_stack():
    proc = subprocess.Popen(
        ["node", str(ROOT / "tests" / "prelaunch" / "mock_stack.js")],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )
    q = queue.Queue()

    def pump():
        try:
            for line in proc.stdout:
                q.put(line)
        except Exception as e:  # noqa: BLE001
            q.put(json.dumps({"error": repr(e)}) + "\n")

    threading.Thread(target=pump, daemon=True).start()
    deadline = time.time() + 40
    lines = []
    while time.time() < deadline:
        try:
            line = q.get(timeout=1)
        except queue.Empty:
            if proc.poll() is not None:
                break
            continue
        lines.append(line.rstrip())
        try:
            data = json.loads(line)
            if data.get("ready"):
                return proc, data
        except Exception:
            pass
        if proc.poll() is not None:
            break
    try:
        proc.kill()
    except Exception:
        pass
    raise RuntimeError("mock stack did not start: " + " | ".join(lines[-20:]))


def stop_stack(proc):
    if not proc:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=15)
        else:
            proc.terminate()
    except Exception:
        pass
    try:
        proc.wait(timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def save_results(browser_version=""):
    payload = {
        "ranAt": datetime.now().isoformat(),
        "base": "local mock PostgREST + real app/server.js",
        "tag": TAG, "title": TITLE, "browser": browser_version,
        "total": len(RESULTS), "pass": len([r for r in RESULTS if r["pass"]]),
        "fail": len([r for r in RESULTS if not r["pass"]]),
        "results": RESULTS, "screenshots": SCREENSHOTS,
        "pageErrors": PAGE_ERRORS[-20:], "consoleErrors": CONSOLE_ERRORS[-20:],
        "dialogs": DIALOGS[-20:],
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    global BASE, CREATED_ID
    stack, info = start_stack()
    BASE = info["base"]
    proc_for_cleanup = stack
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--disable-dev-shm-usage"])
            version = browser.version
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", accept_downloads=True, reduced_motion="reduce")
            page = ctx.new_page()
            attach(page, "boss")
            try:
                page.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                page.wait_for_selector("#login", state="visible", timeout=30000)
                page.wait_for_timeout(500)
                active = page.evaluate("() => document.activeElement && document.activeElement.id || ''")
                record("UI-01", "登录页首输入框初始获得焦点（旧 A11Y-01）", active == "l_name", f"active={active}", "low")
                shot(page, "ui_local_login.png")

                # 错误口令：停留在登录页并显示错误
                login_ui(page, "董理", "wrong-code", enter=False)
                try:
                    page.wait_for_function("() => { const e=document.getElementById('l_err'); return e && e.textContent.trim().length>0; }", timeout=10000)
                except Exception:
                    pass
                err = page.locator("#l_err").inner_text().strip()
                record("UI-02", "错误口令给出可见提示且不进入工作台", bool(err) and page.locator("#login").is_visible() and not page.locator("#hd").is_visible(), f"err={err[:80]}", "medium")

                # 口令框 Enter 登录（旧 LOGIN-01）
                page.locator("#l_code").fill("boss-code")
                page.locator("#l_code").press("Enter")
                try:
                    wait_app(page, "负责人视图")
                    entered = True
                except Exception as e:  # noqa: BLE001
                    entered = False
                    record("UI-03", "口令框按 Enter 可提交登录（旧 LOGIN-01）", False, f"未进入: {str(e)[:120]}", "high")
                    shot(page, "ui_local_login_enter_failed.png")
                if entered:
                    record("UI-03", "口令框按 Enter 可提交登录（旧 LOGIN-01）", True, "已进入负责人视图", "high")
                    close_setup_if_open(page, "董理")
                    page.wait_for_timeout(300)
                    record("UI-04", "负责人视图与发起入口可见", page.locator("#btnTask").is_visible() and (page.locator("#rnAdmin").is_visible() or page.locator("#tabAdmin").is_visible()), f"tasks={page.evaluate('() => DATA.tasks.length')}", "high")

                    # 新功能：优先级文字徽标、默认优先级排序、节点/看板折叠、详情内调优先级
                    pri_texts = page.locator("#app .pridot").all_inner_texts()
                    pri_order = page.evaluate("() => sortTasks(DATA.tasks).map(t => t.id)")
                    record("UI-24", "优先级以文字徽标显示，默认按优先级排序", set(["高优先级", "中优先级", "低优先级"]).issubset(set(pri_texts)) and pri_order[:4] == [1, 3, 2, 4], f"labels={pri_texts} order={pri_order}", "high")

                    t1 = page.locator("#app .task", has_text="任务一").first
                    people_open = "collapsed" not in (t1.locator(".nodes-wrap").get_attribute("class") or "") and t1.locator(".node", has_text="节点一").is_visible()
                    people_label = t1.locator('.foldbtn[data-node-task="1"]').inner_text().strip()
                    t1.locator('.foldbtn[data-node-task="1"]').click()
                    page.wait_for_timeout(120)
                    people_collapsed = "collapsed" in (t1.locator(".nodes-wrap").get_attribute("class") or "")
                    t1.locator('.foldbtn[data-node-task="1"]').click()
                    page.wait_for_timeout(120)
                    people_reopened = "collapsed" not in (t1.locator(".nodes-wrap").get_attribute("class") or "") and t1.locator(".node", has_text="节点一").is_visible()
                    record("UI-25", "人员视图节点默认展开并显示完成进度，点击可收起再展开", people_open and people_reopened and people_collapsed and "节点 0/1" in people_label, f"open={people_open} collapsed={people_collapsed} reopened={people_reopened} label={people_label}", "medium")

                    click_view(page, "board")
                    page.wait_for_selector("#app .card", timeout=10000)
                    b1 = page.locator("#app .task", has_text="任务一").first
                    board_collapsed = "collapsed" in (b1.locator(".nodes-wrap").get_attribute("class") or "")
                    board_label = b1.locator('.foldbtn[data-node-task="1"]').inner_text().strip()
                    b1.locator('.foldbtn[data-node-task="1"]').click()
                    page.wait_for_timeout(120)
                    board_open = "collapsed" not in (b1.locator(".nodes-wrap").get_attribute("class") or "") and b1.locator(".node", has_text="节点一").is_visible()
                    b1.locator('.foldbtn[data-node-task="1"]').click()
                    page.wait_for_timeout(120)
                    board_reclosed = "collapsed" in (b1.locator(".nodes-wrap").get_attribute("class") or "")
                    record("UI-30", "看板任务节点默认收起、显示完成进度且可展开再收起", board_collapsed and board_open and board_reclosed and "节点 0/1" in board_label, f"collapsed={board_collapsed} open={board_open} reclosed={board_reclosed} label={board_label}", "medium")
                    done_card = page.locator("#app .card", has=page.locator('.colhd[data-col="done"]')).first
                    done_hd = done_card.locator(".colhd")
                    done_init = done_hd.get_attribute("aria-expanded") == "false" and "collapsed" in (done_card.locator(".col-body").get_attribute("class") or "")
                    done_hd.click()
                    page.wait_for_timeout(120)
                    done_expanded = done_hd.get_attribute("aria-expanded") == "true"
                    stored_open = page.evaluate("() => JSON.parse(localStorage.getItem('wb_board_collapsed')||'{}').done === false")
                    done_hd.click()
                    page.wait_for_timeout(120)
                    done_reclosed = done_hd.get_attribute("aria-expanded") == "false"
                    click_view(page, "people")
                    page.wait_for_selector("#app .pridot", timeout=10000)
                    record("UI-26", "看板已完成列默认收起，点击可展开并记住偏好", done_init and done_expanded and stored_open and done_reclosed, f"init={done_init} expanded={done_expanded} stored={stored_open} reclosed={done_reclosed}", "medium")

                    t1.locator(".tt.clkrow").click()
                    page.wait_for_selector("#mDetail.on", timeout=10000)
                    cur_pri = page.locator("#mDetail .pri-opt.on").inner_text().strip()
                    page.locator("#mDetail .pri-opt", has_text="低").click()
                    page.wait_for_function("() => { const b=document.querySelector('#mDetail .pri-opt.on'); return DATA.tasks.find(t=>t.id===1).priority==='低' && b && b.textContent.trim()==='低'; }", timeout=10000)
                    low_ok = page.locator("#mDetail .pri-opt.on").inner_text().strip() == "低"
                    page.locator("#mDetail .pri-opt", has_text="高").click()
                    page.wait_for_function("() => { const b=document.querySelector('#mDetail .pri-opt.on'); return DATA.tasks.find(t=>t.id===1).priority==='高' && b && b.textContent.trim()==='高'; }", timeout=10000)
                    high_ok = page.locator("#mDetail .pri-opt.on").inner_text().strip() == "高"
                    page.keyboard.press("Escape")
                    page.wait_for_function("() => !document.getElementById('mDetail').classList.contains('on')", timeout=10000)
                    record("UI-27", "负责人可在任务详情点击调整优先级并持久化", cur_pri == "高" and low_ok and high_ok, f"initial={cur_pri} low={low_ok} high={high_ok}", "high")

                    boss_token = api_login(BASE, "董理", "boss-code")
                    st_up, _up = api(BASE, "/api/member/update", {"member_id": 4, "role": "boss"}, token=boss_token)
                    wang_token = api_login(BASE, "王五", "wangwu-code") if st_up == 200 else None
                    try:
                        t1 = page.locator("#app .task", has_text="任务一").first
                        t1.locator(".tt.clkrow").click()
                        page.wait_for_selector("#mDetail.on", timeout=10000)
                        page.locator("#mDetail button", has_text="编辑").click()
                        page.wait_for_selector("#mTask.on", timeout=10000)
                        page.wait_for_function("() => typeof TASK_LOCK !== 'undefined' && !!TASK_LOCK && !!TASK_LOCK.token", timeout=10000)
                        st_c, conflict = api(BASE, "/api/task/lock", {"task_id": 1}, token=wang_token)
                        lock_ok = st_c == 423 and conflict.get("code") == "LOCKED"
                        page.keyboard.press("Escape")
                        page.wait_for_function("() => !document.getElementById('mTask').classList.contains('on')", timeout=10000)
                        released = False
                        for _ in range(25):
                            st_r, lk = api(BASE, "/api/task/lock", {"task_id": 1}, token=wang_token)
                            if st_r == 200:
                                released = True
                                api(BASE, "/api/task/lock/release", {"task_id": 1, "token": lk.get("token")}, token=wang_token)
                                break
                            time.sleep(0.2)
                        record("UI-28", "负责人编辑任务时他人被软锁拒绝，关闭后释放", lock_ok and released, f"promote={st_up} conflict={st_c} code={conflict.get('code')} holder={((conflict.get('lock') or {}).get('holder_name'))} released={released}", "high")
                    finally:
                        api(BASE, "/api/task/lock/force", {"task_id": 1}, token=boss_token)
                        api(BASE, "/api/member/update", {"member_id": 4, "role": "member"}, token=boss_token)

                    # 软锁丢失：保存被拒但草稿保留，可查看最新内容
                    conflict_visible = draft_kept = latest_ok = False
                    try:
                        t1 = page.locator("#app .task", has_text="任务一").first
                        t1.locator(".tt.clkrow").click()
                        page.wait_for_selector("#mDetail.on", timeout=10000)
                        page.locator("#mDetail button", has_text="编辑").click()
                        page.wait_for_selector("#mTask.on", timeout=10000)
                        page.wait_for_function("() => typeof TASK_LOCK !== 'undefined' && !!TASK_LOCK && !!TASK_LOCK.token", timeout=10000)
                        draft_title = "任务一（冲突草稿）"
                        page.locator("#t_title").fill(draft_title)
                        draft_text = page.evaluate("() => taskDraftText()")
                        api(BASE, "/api/task/lock/force", {"task_id": 1}, token=boss_token)
                        page.locator("#t_save").click()
                        page.wait_for_function("() => { const b=document.getElementById('t_conflict'); return b && !b.hidden && document.getElementById('t_save').disabled; }", timeout=10000)
                        conflict_visible = page.locator("#t_conflict").is_visible()
                        draft_kept = page.locator("#t_title").input_value() == draft_title and draft_title in draft_text
                        page.locator("#t_conflict button", has_text="查看最新内容").click()
                        page.wait_for_function("() => { const b=document.getElementById('t_conflict_latest'); return b && !b.hidden && b.textContent.includes('最新内容') && !b.textContent.includes('加载中'); }", timeout=10000)
                        latest = page.locator("#t_conflict_latest").inner_text()
                        latest_ok = "任务一" in latest and draft_title not in latest and "节点" in latest
                        shot(page, "ui_local_lock_conflict.png")
                    except Exception as e:  # noqa: BLE001
                        print("conflict test error:", e)
                    finally:
                        page.keyboard.press("Escape")
                        page.wait_for_timeout(300)
                        api(BASE, "/api/task/lock/force", {"task_id": 1}, token=boss_token)
                    record("UI-31", "编辑权丢失时保存被拒、草稿保留且可查看最新内容", conflict_visible and draft_kept and latest_ok, f"visible={conflict_visible} draft={draft_kept} latest={latest_ok}", "high")

                    # 建任务：负责人 + 协作人张三 + 节点 + 链接 + 说明
                    page.locator("#btnTask").click()
                    page.wait_for_selector("#mTask.on", timeout=10000)
                    page.locator("#t_title").fill(TITLE)
                    page.locator("#t_cat").select_option(label="其他")
                    page.locator("#t_pri").select_option(label="高")
                    page.locator("#t_owner").select_option(label="董理")
                    chip = page.locator("#t_collab label.chip", has_text="张三")
                    chip.locator("input[type=checkbox]").check()
                    page.locator("#mTask button", has_text="加一个节点").click()
                    row = page.locator("#tNodes .nrow").first
                    row.locator(".nname").fill("本地回归节点_" + RUN)
                    row.locator(".nmem").select_option(label="张三")
                    row.locator(".ndue").fill((date.today() + timedelta(days=2)).isoformat())
                    page.locator("#mTask button", has_text="加一个链接").click()
                    lrow = page.locator("#tLinks .lrow").first
                    lrow.locator(".lname").fill("本地回归链接")
                    lrow.locator(".lurl").fill("https://example.com/qa")
                    page.locator("#t_desc").fill("本地临时任务，验证后删除")
                    shot(page, "ui_local_task_form.png")
                    page.locator("#mTask button", has_text="保存并分派").click()
                    save_err = ""
                    for _ in range(80):
                        if not page.evaluate("() => document.getElementById('mTask').classList.contains('on')"):
                            break
                        msg = page.locator("#t_msg").inner_text().strip()
                        if msg:
                            save_err = msg
                            break
                        page.wait_for_timeout(200)
                    created_ok = not save_err and not page.evaluate("() => document.getElementById('mTask').classList.contains('on')")
                    record("UI-05", "负责人经 UI 创建协作任务并保存", created_ok, f"save_err={save_err or '无'}", "blocker")
                    if created_ok:
                        page.wait_for_function("(title) => typeof DATA !== 'undefined' && DATA && DATA.tasks.some(t => t.title === title)", arg=TITLE, timeout=20000)
                        CREATED_ID = page.evaluate("(title) => DATA.tasks.find(t => t.title === title).id", TITLE)
                        task = page.evaluate("(id) => DATA.tasks.find(t => t.id === id)", CREATED_ID)
                        names = page.evaluate("(ids) => ids.map(id => (DATA.members.find(m => m.id === id) || {}).name || '')", task.get("owners", []))
                        collab_names = page.evaluate("(ids) => ids.map(id => (DATA.members.find(m => m.id === id) || {}).name || '')", task.get("collaborators", []))
                        member_id = page.evaluate("() => (DATA.members.find(m => m.name === '张三') || {}).id")
                        node = (task.get("nodes") or [{}])[0]
                        ok_fields = "张三" in collab_names and "董理" in names and "张三" not in names and task.get("ttype") == "collab" and node.get("member_id") == member_id and len(task.get("links") or []) == 1 and bool(task.get("description"))
                        record("UI-06", "新任务包含协作人、节点、链接和说明", ok_fields, f"id={CREATED_ID} owners={names} collaborators={collab_names} ttype={task.get('ttype')} node_member={node.get('member_id')} links={len(task.get('links') or [])}", "high")

                        # 搜索 + XSS 字面显示
                        page.locator("#q").fill(TAG)
                        page.wait_for_function("() => { const q=document.getElementById('qcount'); return q && q.textContent.startsWith('显示 1 / 共'); }", timeout=10000)
                        record("UI-07", "搜索唯一临时任务返回 1 条", page.locator("#qcount").inner_text().startswith("显示 1 / 共"), page.locator("#qcount").inner_text(), "high")
                        xss_ok = page.locator("#app img").count() == 0 and page.evaluate("() => typeof window.__qaXss === 'undefined'") and "<img src=x" in page.locator("#app").inner_text()
                        record("UI-08", "任务标题 HTML 按字面显示且不执行脚本", xss_ok, f"app_img={page.locator('#app img').count()} qaXss={page.evaluate('() => window.__qaXss ?? null')}", "critical")

                        # CSV 导出公式中和（旧 SEC-02）
                        csv_path = ART / "local_export_probe.txt"
                        with page.expect_download(timeout=15000) as dl:
                            page.locator("#toolbar button", has_text="导出 CSV").click()
                        download = dl.value
                        download.save_as(str(csv_path))
                        raw = csv_path.read_text(encoding="utf-8-sig")
                        rows = list(csv.reader(io.StringIO(raw)))
                        exported_title = ""
                        for r in rows[1:]:
                            if len(r) > 1 and TAG in r[1]:
                                exported_title = r[1]
                                break
                        dangerous = exported_title.lstrip().startswith(("=", "+", "-", "@"))
                        record("UI-09", "搜索后导出 CSV 可下载且可解析", len(rows) >= 2 and len(rows[0]) == 14 and exported_title, f"filename={download.suggested_filename} rows={len(rows)} cols={len(rows[0])}", "medium")
                        record("UI-10", "CSV 标题公式前缀已中和（旧 SEC-02）", bool(exported_title) and not dangerous and exported_title.startswith("'=1+1"), f"exported_title={exported_title[:100]!r}", "high")

                        # 详情 modal 语义 + Escape（旧 A11Y-02）
                        page.locator("#app .task .tt.clkrow").first.click()
                        page.wait_for_selector("#mDetail.on", timeout=10000)
                        page.wait_for_function("() => { const c=document.getElementById('cmtList'); return c && !c.textContent.includes('加载…'); }", timeout=15000)
                        role = page.locator("#mDetail").get_attribute("role")
                        aria_modal = page.locator("#mDetail").get_attribute("aria-modal")
                        page.wait_for_timeout(150)
                        focus_in_modal = page.evaluate("() => !!(document.activeElement && document.activeElement.closest('#mDetail'))")
                        heading_ok = page.locator("#mDetail h3").inner_text() == TITLE
                        shot(page, "ui_local_detail.png")
                        page.keyboard.press("Escape")
                        page.wait_for_timeout(250)
                        esc_closed = not page.evaluate("() => document.getElementById('mDetail').classList.contains('on')")
                        record("UI-11", "详情模态框有 dialog 语义、初始焦点在框内且 Escape 可关闭（旧 A11Y-02）", role == "dialog" and aria_modal == "true" and focus_in_modal and esc_closed and heading_ok, f"role={role} aria-modal={aria_modal} focus_in_modal={focus_in_modal} esc_closed={esc_closed} heading_ok={heading_ok}", "low")

                        # 重新打开：评论 + Enter 发送 + XSS
                        page.locator("#app .task .tt.clkrow").first.click()
                        page.wait_for_selector("#mDetail.on", timeout=10000)
                        page.wait_for_function("() => { const c=document.getElementById('cmtList'); return c && !c.textContent.includes('加载…'); }", timeout=15000)
                        page.locator("#cmtInput").fill(COMMENT_BOSS)
                        page.locator("#cmtInput").press("Enter")
                        page.wait_for_function("() => { const c=document.getElementById('cmtList'); return c && c.textContent.includes('本地负责人评论'); }", timeout=15000)
                        comment_body = page.locator("#cmtList .cmt-b").last.inner_text()
                        xss_cmt_ok = page.locator("#cmtList img").count() == 0 and page.evaluate("() => typeof window.__qaXss === 'undefined'") and "<img src=x" in comment_body
                        record("UI-12", "负责人按 Enter 发送评论，HTML 被转义且不执行脚本", "本地负责人评论" in comment_body and xss_cmt_ok, f"body={comment_body[:80]!r} qaXss={page.evaluate('() => window.__qaXss ?? null')}", "high")

                        # 负责人推进状态 todo → doing
                        adv = page.locator("#mDetail .dfoot button.pri")
                        adv_clicked = False
                        if adv.count():
                            adv.first.click()
                            adv_clicked = True
                            page.wait_for_function("(id) => { const t=DATA.tasks.find(x => x.id===id); return t && t.status==='doing'; }", arg=CREATED_ID, timeout=15000)
                        record("UI-13", "负责人详情内推进状态 todo → doing", adv_clicked and page.evaluate("(id) => DATA.tasks.find(x => x.id===id).status", CREATED_ID) == "doing", f"button={adv_clicked}", "medium")
                        page.locator("#mDetail .close").click()
                        page.wait_for_timeout(200)

                        # 清除搜索恢复全量（旧 E2E-13）
                        page.locator("#qclear").click()
                        page.wait_for_function("() => { const q=document.getElementById('q'); return q && q.value==='' && document.getElementById('qcount').textContent===''; }", timeout=10000)
                        restored = page.evaluate("() => DATA.tasks.filter(matchQ).filter(matchF).length")
                        total = page.evaluate("() => DATA.tasks.length")
                        record("UI-14", "清除搜索恢复完整任务列表（旧 E2E-13）", restored == total, f"restored={restored} total={total}", "medium")

                        # 共享浏览器交接：留下筛选后退出（旧 UX-01）
                        page.locator("#q").fill(TAG)
                        page.wait_for_function("() => document.getElementById('qcount').textContent.startsWith('显示 1 / 共')", timeout=10000)
                        page.locator("#hd button", has_text="退出").click()
                        page.wait_for_selector("#login", state="visible", timeout=10000)
                        token_cleared = page.evaluate("() => localStorage.getItem('wb_token') === null")
                        record("UI-15", "退出登录清除本地令牌并回到登录页", token_cleared and page.locator("#login").is_visible(), f"token_cleared={token_cleared}", "high")

                        # 张三登录：不继承筛选、只见参与任务
                        login_ui(page, "张三", "zhangsan-code")
                        wait_app(page, "个人视图")
                        close_setup_if_open(page, "张三")
                        page.wait_for_timeout(300)
                        inherited = page.locator("#q").input_value()
                        member_ids = page.evaluate("() => DATA.tasks.map(t => t.id)")
                        member_total = page.evaluate("() => DATA.tasks.length")
                        filter_ok = page.evaluate("() => DATA.tasks.filter(matchQ).filter(matchF).length") == member_total
                        stale_filter = inherited == "" and filter_ok
                        record("UI-16", "共享浏览器退出后，下一位用户不继承上一位搜索筛选（旧 UX-01）", stale_filter, f"inherited={inherited!r} visible={page.evaluate('() => DATA.tasks.filter(matchQ).filter(matchF).length')} total={member_total}", "medium")
                        btn_appr_txt = page.locator("#btnAppr").inner_text()
                        record("UI-17", "普通成员只见自己参与的任务；管理页签隐藏、可见「我的申请」入口（V1.6 放开本人申请查询）", CREATED_ID in member_ids and 2 not in member_ids and page.locator("#btnTask").is_visible() and page.locator("#btnAppr").is_visible() and "我的申请" in btn_appr_txt and not page.locator("#tabAdmin").is_visible() and not page.locator("#rnAdmin").is_visible(), f"ids={member_ids} btnTask={page.locator('#btnTask').is_visible()} btnAppr={btn_appr_txt!r} tabAdmin={page.locator('#tabAdmin').is_visible()} rnAdmin={page.locator('#rnAdmin').is_visible()}", "high")
                        page.locator("#q").fill(TAG)
                        page.wait_for_function("() => document.getElementById('qcount').textContent.startsWith('显示 1 / 共')", timeout=10000)
                        page.locator("#app .task .tt.clkrow").first.click()
                        page.wait_for_selector("#mDetail.on", timeout=10000)
                        page.wait_for_function("() => { const c=document.getElementById('cmtList'); return c && !c.textContent.includes('加载…'); }", timeout=15000)
                        cb = page.locator("#mDetail .node input[type=checkbox]").first
                        cb_enabled = cb.count() > 0 and cb.is_enabled()
                        done_member = False
                        if cb_enabled:
                            cb.check()
                            page.wait_for_function("(id) => { const t=DATA.tasks.find(x=>x.id===id); return t && t.nodes && t.nodes[0] && t.nodes[0].done===true; }", arg=CREATED_ID, timeout=15000)
                            done_member = page.evaluate("(id) => { const t=DATA.tasks.find(x=>x.id===id); return !!(t && t.nodes[0] && t.nodes[0].done); }", CREATED_ID)
                        record("UI-18", "协作成员可勾选自己的节点且持久化", cb_enabled and done_member, f"checkbox_enabled={cb_enabled} done={done_member}", "high")

                        page.locator("#cmtInput").fill(COMMENT_MEMBER)
                        page.locator(".cmtadd button", has_text="发送").click()
                        page.wait_for_function("() => { const c=document.getElementById('cmtList'); return c && c.textContent.includes('本地成员回复'); }", timeout=15000)
                        record("UI-19", "协作成员可发评论并在详情即时看到", COMMENT_MEMBER in page.locator("#cmtList").inner_text(), f"comments={page.locator('#cmtList .cmt').count()}", "high")

                        adv_m = page.locator("#mDetail .dfoot button.pri", has_text="推进到")
                        member_adv = adv_m.count() > 0
                        closing_state = page.evaluate("(id) => { const t=DATA.tasks.find(x=>x.id===id); return {closing:!!(t&&t.closing), status:t&&t.status, pending:((DATA.approvals||[]).some(a=>a.kind==='complete'&&a.status==='pending'&&+a.task_id===+id))}; }", CREATED_ID)
                        closing_badge = page.locator("#mDetail .dmeta .pill", has_text="完结审核中").count() > 0
                        record("UI-20", "协作成员勾完最后一个节点后自动提交完结申请（待负责人审批，不再手动推进）", (not member_adv) and closing_state.get("closing") and closing_state.get("pending") and closing_state.get("status") == "doing" and closing_badge, f"button={member_adv} closing={closing_state} badge={closing_badge}", "medium")
                        page.locator("#mDetail .close").click()
                        page.wait_for_timeout(200)

                        # 退出成员，负责人重新登录，经管理视图删除
                        page.locator("#hd button", has_text="退出").click()
                        page.wait_for_selector("#login", state="visible", timeout=10000)
                        login_ui(page, "董理", "boss-code")
                        wait_app(page, "负责人视图")
                        close_setup_if_open(page, "董理-二次")
                        page.wait_for_timeout(250)
                        page.locator("#q").fill(TAG)
                        page.wait_for_function("() => document.getElementById('qcount').textContent.startsWith('显示 1 / 共')", timeout=10000)
                        click_view(page, "admin")
                        page.wait_for_selector("#app .atask", timeout=10000)
                        row_ui = page.locator("#app .atask", has_text=TAG)
                        record("UI-21", "负责人管理视图可筛选到临时任务并看到删除入口", row_ui.count() == 1 and row_ui.locator("button", has_text="删除").count() == 1, f"matching_rows={row_ui.count()}", "medium")
                        before = len(DIALOGS)
                        if row_ui.count() == 1:
                            row_ui.locator("button", has_text="删除").click()
                            page.wait_for_function("(id) => !DATA.tasks.some(t => t.id === id)", arg=CREATED_ID, timeout=20000)
                            page.wait_for_timeout(300)
                            deleted_ui = page.evaluate("(id) => !DATA.tasks.some(t => t.id===id)", CREATED_ID)
                            token = api_login(BASE, "董理", "boss-code")
                            st, boot = api(BASE, "/api/bootstrap", token=token)
                            api_gone = st == 200 and not any(t.get("id") == CREATED_ID for t in boot.get("tasks", []))
                            asked = any("确定删除该任务" in d["message"] for d in DIALOGS[before:])
                            record("UI-22", "负责人经 UI 删除临时任务并持久移除，删除前有确认", deleted_ui and api_gone and asked, f"ui_gone={deleted_ui} api_gone={api_gone} confirm={asked}", "high")
                            if deleted_ui and api_gone:
                                CREATED_ID = None
                        else:
                            record("UI-22", "负责人经 UI 删除临时任务并持久移除，删除前有确认", False, "未找到唯一临时任务行", "high")
                        shot(page, "ui_local_admin.png", full=True)

                        record("UI-23", "关键浏览器流程无未捕获页面异常", not PAGE_ERRORS, f"page_errors={len(PAGE_ERRORS)} last={PAGE_ERRORS[-1:] or '无'} console_errors={len(CONSOLE_ERRORS)}", "high")
                    else:
                        shot(page, "ui_local_create_failed.png")
                        record("UI-23", "关键浏览器流程无未捕获页面异常", not PAGE_ERRORS, f"page_errors={len(PAGE_ERRORS)}", "high")
            except Exception as e:  # noqa: BLE001
                record("UI-ABORT", "主流程未异常中止", False, f"{type(e).__name__}: {str(e)[:500]}", "blocker")
                try:
                    shot(page, "ui_local_failure.png")
                except Exception:
                    pass
            finally:
                # 兜底清理临时任务（本地 mock 栈内）
                if CREATED_ID:
                    try:
                        token = api_login(BASE, "董理", "boss-code")
                        if token:
                            api(BASE, "/api/task/delete", {"id": CREATED_ID}, token=token)
                    except Exception as e:  # noqa: BLE001
                        print("cleanup failed:", e)
                ctx.close()

            # 移动端冒烟（只读/登录，不写数据）
            try:
                mctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                mp = mctx.new_page()
                attach(mp, "mobile")
                mp.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                mp.wait_for_selector("#login", state="visible", timeout=30000)
                mp.wait_for_timeout(600)
                overflow_login = mp.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
                shot(mp, "ui_local_mobile_login.png")
                record("MOB-01", "390 宽移动端登录页无横向溢出", not overflow_login and mp.locator("#login button.pri").is_visible(), f"overflow={overflow_login}", "medium")
                login_ui(mp, "张三", "zhangsan-code")
                wait_app(mp, "个人视图")
                close_setup_if_open(mp, "张三-mobile")
                mp.wait_for_timeout(400)
                overflow_people = mp.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
                record("MOB-02", "390 宽移动端成员人员视图无横向溢出", not overflow_people, f"scrollWidth={mp.evaluate('() => document.documentElement.scrollWidth')} innerWidth={mp.evaluate('() => window.innerWidth')}", "medium")
                bn = mp.locator("#bottomnav")
                bn_box = bn.bounding_box() if bn.count() else None
                record("MOB-03", "390 宽移动端底部导航可见且在屏内", bn.is_visible() and bn_box is not None and bn_box["x"] >= -1 and bn_box["x"] + bn_box["width"] <= 391, f"box={bn_box}", "medium")
                mp.locator("#bottomnav .bn[data-v='board']").click()
                mp.wait_for_timeout(400)
                overflow_board = mp.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
                record("MOB-04", "390 宽移动端可切换到任务看板且无横向溢出", not overflow_board and "on" in (mp.locator("#bottomnav .bn[data-v='board']").get_attribute("class") or ""), f"overflow={overflow_board} tasks={mp.locator('#app .task').count()}", "medium")
                mctx.close()
            except Exception as e:  # noqa: BLE001
                record("MOB-ABORT", "移动端冒烟未异常中止", False, f"{type(e).__name__}: {str(e)[:500]}", "medium")

            # 协作人视角：可见任务，但优先级调整按钮禁用
            try:
                cctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                cp = cctx.new_page()
                attach(cp, "collaborator")
                cp.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                cp.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(cp, "李四", "lisi-code")
                wait_app(cp, "个人视图")
                close_setup_if_open(cp, "李四")
                cp.locator("#app .task", has_text="协作任务三").first.locator(".tt.clkrow").click()
                cp.wait_for_selector("#mDetail.on", timeout=10000)
                disabled_n = cp.locator("#mDetail .pri-opt:disabled").count()
                hint = cp.locator("#mDetail .pri-hint").inner_text().strip()
                record("UI-29", "协作人可见任务但优先级调整按钮禁用并有权限提示", disabled_n == 3 and "仅主办人或负责人" in hint, f"disabled={disabled_n} hint={hint}", "medium")
                cctx.close()
            except Exception as e:  # noqa: BLE001
                record("UI-29", "协作人可见任务但优先级调整按钮禁用并有权限提示", False, f"{type(e).__name__}: {str(e)[:400]}", "medium")

            # 已完成归档 / 逾期显示 / 划线范围：负责人经 API 建一个仅涉张三的逾期 solo 任务，勾完节点自动完结
            try:
                past = (datetime.now(timezone(timedelta(hours=8))).date() - timedelta(days=3)).isoformat()
                bt = api_login(BASE, "董理", "boss-code")
                st_a, add_a = api(BASE, "/api/task/add", {"title": TAG + "_归档验证", "owners": [2], "due_date": past, "nodes": [{"name": "归档节点", "member_id": 2, "due_date": past}]}, token=bt)
                arch_id = add_a.get("task_id") if isinstance(add_a, dict) else None
                st_bt, boot_t = api(BASE, "/api/bootstrap", token=bt)
                node_a = next((n for t in boot_t.get("tasks", []) if t.get("id") == arch_id for n in t.get("nodes", [])), None)
                st_tg, _tg = api(BASE, "/api/node/toggle", {"id": node_a["id"], "done": True}, token=bt) if node_a else (-1, {})
                st_bs, boot_s = api(BASE, "/api/bootstrap", token=bt)
                arch_done = any(t.get("id") == arch_id and t.get("status") == "done" for t in boot_s.get("tasks", []))
                dctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                dp = dctx.new_page()
                attach(dp, "archive")
                dp.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                dp.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(dp, "张三", "zhangsan-code")
                wait_app(dp, "个人视图")
                close_setup_if_open(dp, "张三-archive")
                dp.wait_for_timeout(300)
                hd = dp.locator("#app .archhd").first
                hd_text = hd.inner_text()
                body = dp.locator("#app .arch-body").first
                init_collapsed = "collapsed" in (body.get_attribute("class") or "")
                init_box = body.bounding_box()
                init_hidden = bool(init_box) and init_box["height"] <= 1 and body.get_attribute("aria-hidden") == "true"
                hd.click()
                dp.wait_for_timeout(350)
                expanded = "collapsed" not in (dp.locator("#app .arch-body").first.get_attribute("class") or "")
                exp_box = dp.locator("#app .arch-body").first.bounding_box()
                exp_height = bool(exp_box) and exp_box["height"] > 10
                arch_task = dp.locator("#app .arch-body .task", has_text=TAG + "_归档验证").first
                shown = arch_task.is_visible()
                node = arch_task.locator(".node.done", has_text="归档节点").first
                styles = node.evaluate("el => { const s=[...el.querySelectorAll(':scope > span')]; return { n: s.length, deco: s.map(x=>getComputedStyle(x).textDecorationLine), texts: s.map(x=>x.textContent.trim()) }; }")
                name_not_struck = len(styles["deco"]) >= 2 and "line-through" in styles["deco"][0] and "line-through" not in styles["deco"][1]
                overdue_pills = [x for x in arch_task.locator(".pill").all_inner_texts() if "逾期" in x]
                no_overdue = len(overdue_pills) == 0
                hd.click()
                dp.wait_for_timeout(350)
                recollapsed = "collapsed" in (dp.locator("#app .arch-body").first.get_attribute("class") or "")
                record("UI-35", "已完成任务默认归档折叠、可展开；完成后不再显示逾期且划线不划到人名", arch_done and init_collapsed and init_hidden and expanded and exp_height and shown and name_not_struck and no_overdue and recollapsed, f"done={arch_done} init_collapsed={init_collapsed} hidden={init_hidden} box={init_box} expanded={expanded} exp_height={exp_box and exp_box['height']} shown={shown} styles={styles} overdue={overdue_pills} recollapsed={recollapsed} hd={hd_text!r}", "medium")
                dctx.close()
                if arch_id:
                    api(BASE, "/api/task/delete", {"id": arch_id}, token=bt)
            except Exception as e:  # noqa: BLE001
                record("UI-35", "已完成任务默认归档折叠、可展开；完成后不再显示逾期且划线不划到人名", False, f"{type(e).__name__}: {str(e)[:400]}", "medium")

            # 审批闭环：成员发起(涉他人→待审批 / solo→直接发布) → 负责人 UI 批准
            a_submit = a_draft = a_direct = a_badge = a_approved = False
            err_appr = ""
            try:
                actx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                ap = actx.new_page()
                attach(ap, "approval")
                ap.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                ap.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(ap, "张三", "zhangsan-code")
                wait_app(ap, "个人视图")
                close_setup_if_open(ap, "张三-appr")
                ap.wait_for_timeout(300)
                # 1) 涉及他人 → 转待审批
                ap.locator("#btnTask").click()
                ap.wait_for_selector("#mTask.on", timeout=10000)
                ap.fill("#t_title", TAG + "_待审批")
                ap.locator("#t_collab .chip", has_text="李四").locator("input").check()
                ap.locator("#t_save").click()
                ap.wait_for_function("() => (DATA.approvals||[]).some(a => a.kind==='publish' && a.title.indexOf('_待审批')>-1)", timeout=15000)
                a_submit = ap.evaluate("() => DATA.tasks.every(t => t.title.indexOf('_待审批') === -1)")
                a_draft = ap.locator("#app .task", has_text="⏳").count() >= 1 and "审核中" in ap.locator("#app").inner_text()
                # 2) 只涉本人 → 直接发布
                ap.locator("#btnTask").click()
                ap.wait_for_selector("#mTask.on", timeout=10000)
                ap.fill("#t_title", TAG + "_自助")
                ap.locator("#t_save").click()
                ap.wait_for_function("(tag) => DATA.tasks.some(t => t.title === tag + '_自助')", arg=TAG, timeout=15000)
                a_direct = True
                ap.locator("#hd button", has_text="退出").click()
                ap.wait_for_selector("#login", state="visible", timeout=10000)
                # 3) 负责人：待审批徽标 → 审批面板 → 批准 → 真实落库
                login_ui(ap, "董理", "boss-code")
                wait_app(ap, "负责人视图")
                close_setup_if_open(ap, "董理-appr")
                ap.wait_for_timeout(300)
                badge = ap.locator("#btnAppr").inner_text()
                a_badge = "待审批" in badge and "（1）" in badge
                ap.locator("#btnAppr").click()
                ap.wait_for_selector("#mAppr.on", timeout=10000)
                card = ap.locator("#apprList .rmt", has_text=TAG + "_待审批")
                card.locator("button", has_text="批准").first.click()
                ap.wait_for_function("(tag) => DATA.tasks.some(t => t.title === tag + '_待审批')", arg=TAG, timeout=15000)
                a_approved = True
                actx.close()
            except Exception as e:  # noqa: BLE001
                err_appr = f"{type(e).__name__}: {str(e)[:300]}"
            record("UI-32", "成员发起涉他人任务转待审批且不提前落库", a_submit and a_draft, f"pending={a_submit} draft_card={a_draft} {err_appr}", "high")
            record("UI-33", "成员发起仅涉本人任务直接发布", a_direct, f"direct={a_direct} {err_appr}", "high")
            record("UI-34", "负责人待审批徽标可见并经审批面板批准后任务真实发布", a_badge and a_approved, f"badge={a_badge} approved={a_approved} {err_appr}", "high")
            try:
                bt = api_login(BASE, "董理", "boss-code")
                if bt:
                    st_b, boot_b = api(BASE, "/api/bootstrap", token=bt)
                    if st_b == 200:
                        for t in boot_b.get("tasks", []):
                            if str(t.get("title", "")).startswith(TAG):
                                api(BASE, "/api/task/delete", {"id": t["id"]}, token=bt)
            except Exception as e:  # noqa: BLE001
                print("approval cleanup failed:", e)

            # 管理视图归档口径：已完成默认隐藏、可切换显示（含完成时间）
            try:
                bt3 = api_login(BASE, "董理", "boss-code")
                st_m3, boot_m3 = api(BASE, "/api/bootstrap", token=bt3)
                bid = None
                for m in boot_m3.get("members", []):
                    if m.get("role") == "boss":
                        bid = m.get("id"); break
                st_add3, add3 = api(BASE, "/api/task/add", {"title": TAG + "_管理归档", "owners": [bid], "nodes": [{"name": "管理归档节点", "member_id": bid}]}, token=bt3)
                adm_id = add3.get("task_id") if isinstance(add3, dict) else None
                st_b4, boot4 = api(BASE, "/api/bootstrap", token=bt3)
                nd4 = next((n for t in boot4.get("tasks", []) if t.get("id") == adm_id for n in t.get("nodes", [])), None)
                st_tg4, tg4 = api(BASE, "/api/node/toggle", {"id": nd4["id"], "done": True}, token=bt3) if nd4 else (-1, {})
                st_b5, boot5 = api(BASE, "/api/bootstrap", token=bt3)
                adm_done = any(t.get("id") == adm_id and t.get("status") == "done" and t.get("completed_at") for t in boot5.get("tasks", []))
                adctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                adp = adctx.new_page(); attach(adp, "admin-archive")
                adp.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                adp.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(adp, "董理", "boss-code")
                wait_app(adp, "负责人视图")
                close_setup_if_open(adp, "董理-admin")
                adp.wait_for_timeout(300)
                click_view(adp, "admin")
                adp.wait_for_selector("#btnAdminDone", timeout=10000)
                adp.wait_for_timeout(300)
                hidden_by_default = adp.locator("#app .atask", has_text=TAG + "_管理归档").count() == 0
                btn0 = adp.locator("#btnAdminDone")
                pressed0 = btn0.get_attribute("aria-pressed")
                label0 = btn0.inner_text()
                btn0.click()
                adp.wait_for_timeout(350)
                shown = adp.locator("#app .atask", has_text=TAG + "_管理归档").count() == 1
                meta_text = adp.locator("#app .atask", has_text=TAG + "_管理归档").first.inner_text()
                has_done_meta = ("已完成" in meta_text) and ("完成 " in meta_text)
                pressed1 = adp.locator("#btnAdminDone").get_attribute("aria-pressed")
                adp.locator("#btnAdminDone").click()
                adp.wait_for_timeout(350)
                rehidden = adp.locator("#app .atask", has_text=TAG + "_管理归档").count() == 0
                adctx.close()
                record("UI-36", "管理视图默认隐藏已完成任务、可一键显示（含完成时间）再隐藏", adm_done and hidden_by_default and pressed0 == "false" and "显示已完成" in label0 and shown and has_done_meta and pressed1 == "true" and rehidden, f"done={adm_done} hidden_by_default={hidden_by_default} pressed0={pressed0} label0={label0!r} shown={shown} meta={meta_text[:120]!r} pressed1={pressed1} rehidden={rehidden}", "medium")
                if adm_id:
                    api(BASE, "/api/task/delete", {"id": adm_id}, token=bt3)
            except Exception as e:  # noqa: BLE001
                record("UI-36", "管理视图默认隐藏已完成任务、可一键显示（含完成时间）再隐藏", False, f"{type(e).__name__}: {str(e)[:400]}", "medium")

            # 重开审批 UI：成员取消已完成任务的节点 → 提示需负责人审批 → 负责人面板见「重开申请」并批准 → 任务退回进行中
            try:
                bt2 = api_login(BASE, "董理", "boss-code")
                st_m2, boot_m2 = api(BASE, "/api/bootstrap", token=bt2)
                zid = lid = None
                for m in boot_m2.get("members", []):
                    if m.get("name") == "张三": zid = m.get("id")
                    if m.get("name") == "李四": lid = m.get("id")
                st_c, created = api(BASE, "/api/task/add", {"title": TAG + "_重开审批", "owners": [zid], "nodes": [{"name": "重开验证节点", "member_id": lid}]}, token=bt2)
                ro_id = created.get("task_id") if isinstance(created, dict) else None
                st_b2, boot2 = api(BASE, "/api/bootstrap", token=bt2)
                nd2 = next((n for t in boot2.get("tasks", []) if t.get("id") == ro_id for n in t.get("nodes", [])), None)
                st_tg2, tg2 = api(BASE, "/api/node/toggle", {"id": nd2["id"], "done": True}, token=bt2) if nd2 else (-1, {})
                st_b3, boot3 = api(BASE, "/api/bootstrap", token=bt2)
                ro_done = any(t.get("id") == ro_id and t.get("status") == "done" for t in boot3.get("tasks", []))
                rctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                rp = rctx.new_page(); attach(rp, "reopen-member")
                rp.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                rp.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(rp, "李四", "lisi-code")
                wait_app(rp, "个人视图")
                close_setup_if_open(rp, "李四-reopen")
                rp.wait_for_timeout(300)
                rp.locator("#app .archhd").first.click()
                rp.wait_for_timeout(350)
                rtask = rp.locator("#app .task", has_text=TAG + "_重开审批").first
                rtask.locator(".tt.clkrow").click()
                rp.wait_for_selector("#mDetail.on", timeout=10000)
                cb = rp.locator("#mDetail .node", has_text="重开验证节点").locator("input[type=checkbox]").first
                cb.uncheck()
                rp.wait_for_timeout(700)
                toast_txt = rp.evaluate("() => { const el=document.getElementById('toasts'); return el ? el.innerText : ''; }")
                dlg_msg = next((d["message"] for d in reversed(DIALOGS) if "重开" in d.get("message", "")), "") or toast_txt
                ro_alert = ("负责人" in dlg_msg or "待审批" in dlg_msg) and "重开" in dlg_msg
                st_a2, appr2 = api(BASE, "/api/approvals", token=bt2)
                pend2 = [a for a in (appr2 if isinstance(appr2, list) else []) if a.get("kind") == "reopen" and a.get("task_id") == ro_id and a.get("status") == "pending"]
                st_b6, boot6 = api(BASE, "/api/bootstrap", token=bt2)
                ro_still_done = any(t.get("id") == ro_id and t.get("status") == "done" for t in boot6.get("tasks", []))
                rctx.close()
                bctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                bp = bctx.new_page(); attach(bp, "reopen-boss")
                bp.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                bp.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(bp, "董理", "boss-code")
                wait_app(bp, "负责人视图")
                close_setup_if_open(bp, "董理-reopen")
                bp.wait_for_timeout(300)
                bp.locator("#btnAppr").click()
                bp.wait_for_selector("#mAppr.on", timeout=10000)
                bp.wait_for_function("(tag) => { const el = document.querySelector('#apprList'); return !!(el && el.innerText.includes(tag + '_重开审批') && el.innerText.includes('重开申请')); }", arg=TAG, timeout=15000)
                rcard = bp.locator("#apprList .rmt", has_text=TAG + "_重开审批").first
                card_text = rcard.inner_text()
                ro_card = ("重开申请" in card_text) and ("申请重开节点：重开验证节点" in card_text)
                rcard.locator("button", has_text="批准").first.click()
                bp.wait_for_function("(id) => DATA.tasks.some(t => t.id === id && t.status === 'doing')", arg=ro_id, timeout=15000)
                ro_approved = True
                bctx.close()
                record("UI-37", "成员取消已完成任务节点转「重开申请」提示，负责人审批面板可见节点名并批准后任务退回进行中", ro_done and ro_alert and len(pend2) == 1 and ro_still_done and ro_card and ro_approved, f"done={ro_done} alert={ro_alert} msg={dlg_msg[:60]!r} pend={len(pend2)} still_done={ro_still_done} card={card_text[:160]!r} approved={ro_approved}", "high")
                if ro_id:
                    api(BASE, "/api/task/delete", {"id": ro_id}, token=bt2)
            except Exception as e:  # noqa: BLE001
                record("UI-37", "成员取消已完成任务节点转「重开申请」提示，负责人审批面板可见节点名并批准后任务退回进行中", False, f"{type(e).__name__}: {str(e)[:400]}", "high")

            # UI-38：人物视图显示全任务进度与剩余节点提示；负责人勾完自有节点后确认直接完结，且播退场动画再归入已展开「已完成」
            try:
                bt38 = api_login(BASE, "董理", "boss-code")
                st_a38, add38 = api(BASE, "/api/task/add", {"title": TAG + "_部分归档", "owners": [2], "collaborators": [3], "nodes": [{"name": "自有节点甲", "member_id": 2}, {"name": "他人节点乙", "member_id": 3}]}, token=bt38)
                t38 = add38.get("task_id") if isinstance(add38, dict) else None
                ctx38 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="no-preference")
                p38 = ctx38.new_page(); attach(p38, "partial-arch")
                p38.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                p38.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(p38, "董理", "boss-code")
                wait_app(p38, "负责人视图")
                close_setup_if_open(p38, "董理-38")
                p38.wait_for_function("() => VIEW==='people'", timeout=10000)
                p38.wait_for_timeout(300)
                card_zs = p38.locator("#app .card", has=p38.locator(".mname", has_text="张三")).first
                tblock = card_zs.locator(".task", has_text=TAG + "_部分归档").first
                fold_txt = tblock.locator(".foldbtn").inner_text()
                hint_txt = tblock.locator(".resthint").inner_text() if tblock.locator(".resthint").count() else ""
                has_btn = tblock.locator("[data-force-close]").count() == 1
                shows_all = ("全任务 0/2" in fold_txt) and ("他人节点乙" in hint_txt) and has_btn
                dlg_n0 = len(DIALOGS)
                tblock.locator(".node", has_text="自有节点甲").locator("input[type=checkbox]").check()
                p38.wait_for_selector(f'#app .task.completing[data-task="{t38}"]', state="attached", timeout=3000)
                saw_completing = True
                p38.wait_for_selector(f'#app .arch-body .task[data-task="{t38}"]', state="attached", timeout=10000)
                after_state = p38.evaluate("""(tid) => {
                    const t = DATA.tasks.find(x => x.id === tid);
                    const arch = [...document.querySelectorAll('.arch-body')].find(b => !b.classList.contains('collapsed') && b.querySelector('.task[data-task="'+tid+'"]'));
                    const glow = arch ? arch.querySelectorAll('.task.just-done').length : 0;
                    return { status: t && t.status, archOpen: !!arch, glow, toasts: (document.getElementById('toasts')||{}).innerText || '' };
                }""", t38)
                confirms38 = [d["message"] for d in DIALOGS[dlg_n0:] if d["type"] == "confirm" and "直接完结" in d["message"]]
                ok38 = (shows_all and saw_completing and after_state["status"] == "done" and after_state["archOpen"]
                        and after_state["glow"] >= 1 and "已归档到「已完成」" in after_state["toasts"] and len(confirms38) == 1)
                shot(p38, "ui38-archive.png")
                record("UI-38", "人物视图全任务计数/剩余提示/负责人直接完结确认 + 退场动画后归入已展开已完成并高亮", ok38,
                       f"fold={fold_txt!r} hint={hint_txt[:70]!r} state={after_state} confirms={len(confirms38)}", "high")
                ctx38.close()
                if t38:
                    api(BASE, "/api/task/delete", {"id": t38}, token=bt38)
            except Exception as e:  # noqa: BLE001
                record("UI-38", "人物视图全任务计数/剩余提示/负责人直接完结确认 + 归档动效", False, f"{type(e).__name__}: {str(e)[:400]}", "high")

            # UI-39：看板视图全部节点勾完自动归档 → 已完成列自动展开、卡片带 just-done 高亮与 toast（无确认弹窗）
            try:
                bt39 = api_login(BASE, "董理", "boss-code")
                st_a39, add39 = api(BASE, "/api/task/add", {"title": TAG + "_看板归档", "owners": [2], "nodes": [{"name": "看板唯一节点", "member_id": 2}]}, token=bt39)
                t39 = add39.get("task_id") if isinstance(add39, dict) else None
                ctx39 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="no-preference")
                p39 = ctx39.new_page(); attach(p39, "board-arch")
                p39.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                p39.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(p39, "董理", "boss-code")
                wait_app(p39, "负责人视图")
                close_setup_if_open(p39, "董理-39")
                click_view(p39, "board")
                p39.wait_for_selector(f'#app .col-body .task[data-task="{t39}"]', state="attached", timeout=10000)
                fold39 = p39.locator(f'#app .task[data-task="{t39}"] .foldbtn').first
                if fold39.get_attribute("aria-expanded") != "true":
                    fold39.click()
                    p39.wait_for_timeout(250)
                dlg_n1 = len(DIALOGS)
                p39.locator(f'#app .task[data-task="{t39}"] input[type=checkbox]').first.check()
                p39.wait_for_selector(f'#app [data-donecol] .task[data-task="{t39}"]', state="attached", timeout=10000)
                st39 = p39.evaluate("""(tid) => {
                    const col = document.querySelector('[data-donecol]');
                    const card = col && col.querySelector('.task[data-task="'+tid+'"]');
                    return { status: DATA.tasks.find(x => x.id===tid)?.status, expanded: col && !col.classList.contains('collapsed'),
                             glow: !!(card && card.classList.contains('just-done')), toasts: (document.getElementById('toasts')||{}).innerText || '' };
                }""", t39)
                new_confirm = [d for d in DIALOGS[dlg_n1:] if d["type"] == "confirm"]
                ok39 = (st39["status"] == "done" and st39["expanded"] and st39["glow"]
                        and "已归档到「已完成」" in st39["toasts"] and not new_confirm)
                record("UI-39", "看板视图勾完自动归档：已完成列自动展开、just-done 高亮、toast 提示且无多余确认", ok39,
                       f"state={st39} extraConfirm={len(new_confirm)}", "high")
                ctx39.close()
                if t39:
                    api(BASE, "/api/task/delete", {"id": t39}, token=bt39)
            except Exception as e:  # noqa: BLE001
                record("UI-39", "看板视图勾完自动归档动效", False, f"{type(e).__name__}: {str(e)[:400]}", "high")

            # UI-40：别人发评论 → 原地轮询亮红点（不重建卡片 DOM）+ 顶栏全局入口 → 点击红点定位新评论并标已读
            try:
                bt40 = api_login(BASE, "董理", "boss-code")
                lt40 = api_login(BASE, "李四", "lisi-code")
                st_c40, add40 = api(BASE, "/api/task/add", {"title": TAG + "_红点闭环", "owners": [2], "collaborators": [3], "nodes": [{"name": "红点验证节点", "member_id": 2}]}, token=bt40)
                t40 = add40.get("task_id") if isinstance(add40, dict) else None
                ctx_a = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai")
                pa = ctx_a.new_page(); attach(pa, "unread-receiver")
                pa.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                pa.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(pa, "张三", "zhangsan-code")
                wait_app(pa, "个人视图")
                close_setup_if_open(pa, "张三-40")
                pa.wait_for_selector(f'#app .task[data-task="{t40}"]', state="attached", timeout=10000)
                pa.evaluate("() => { document.querySelectorAll('[data-cmt-slot]').forEach(el => { el.__domMark = 'orig'; }); }")
                card_dom_mark = pa.evaluate(f"() => document.querySelector('#app .task[data-task=\"{t40}\"]').__domMark || 'node-mark'")
                pa.evaluate(f"() => {{ document.querySelector('#app .task[data-task=\"{t40}\"]').__keep = 1; }}")

                # 李四通过接口发一条评论给张三；李四自己不应因此亮红点
                api(BASE, "/api/comment", {"task_id": t40, "body": "张三麻烦更新一下最新进度"}, token=lt40)
                ctx_b = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai")
                pb = ctx_b.new_page(); attach(pb, "unread-author")
                pb.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                pb.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(pb, "李四", "lisi-code")
                wait_app(pb, "个人视图")
                close_setup_if_open(pb, "李四-40")
                author_self_unread = pb.evaluate(f"() => !!(UNREAD_CMT[{t40}] && UNREAD_CMT[{t40}].count > 0)")

                # 张三不刷新页面，仅触发增量轮询：红点应在原卡片槽位出现，卡片 DOM 节点未被替换
                pa.evaluate("() => pollUnread()")
                pa.wait_for_selector(f'[data-cmt-slot="{t40}"] .cmtbadge.unread', state="visible", timeout=10000)
                same_dom = pa.evaluate(f"() => document.querySelector('#app .task[data-task=\"{t40}\"]').__keep === 1")
                badge_txt = pa.locator(f'[data-cmt-slot="{t40}"] .cmtbadge.unread').first.inner_text()
                top_btn_vis = pa.locator("#btnCmtUnread").is_visible()
                top_btn_txt = pa.locator("#btnCmtUnread").inner_text()
                shot(pa, "ui40-unread-badge.png")
                # 点击红点徽章：打开详情、新评论带 .new 高亮与「新」标、红点和顶栏入口消除，服务端游标已持久化
                pa.locator(f'[data-cmt-slot="{t40}"] .cmtbadge.unread').first.click()
                pa.wait_for_selector("#mDetail.on", state="visible", timeout=10000)
                pa.wait_for_selector("#cmtList .cmt.new", state="attached", timeout=10000)
                new_cnt = pa.locator("#cmtList .cmt.new").count()
                new_tag_txt = pa.locator("#cmtList .cmt.new .cmt-newtag").first.inner_text() if pa.locator("#cmtList .cmt.new .cmt-newtag").count() else ""
                pa.wait_for_function("(tid) => !UNREAD_CMT[tid]", arg=t40, timeout=10000)
                pa.wait_for_timeout(600)
                cleared_ui = (not pa.locator(f'[data-cmt-slot="{t40}"] .cmtbadge.unread').count()) and (not pa.locator("#btnCmtUnread").is_visible())
                st_r40, bt_r40 = api(BASE, "/api/bootstrap", token=api_login(BASE, "张三", "zhangsan-code"))
                persisted_read = not ((bt_r40.get("unread_comments") or {}).get(str(t40)) or bt_r40.get("unread_comments", {}).get(t40))
                ok40 = (card_dom_mark == "node-mark" and not author_self_unread and same_dom and "未读" in badge_txt
                        and top_btn_vis and "沟通提醒" in top_btn_txt and new_cnt == 1 and new_tag_txt == "新"
                        and cleared_ui and persisted_read)
                record("UI-40", "沟通未读闭环：他人评论轮询原地亮红点（不重建卡片）→点红点定位新评论→已读持久化消除、作者自身不亮", ok40,
                       f"author_self={author_self_unread} same_dom={same_dom} badge={badge_txt!r} top={top_btn_txt!r} new={new_cnt} cleared={cleared_ui} persisted={persisted_read}", "high")
                pa.close(); pb.close(); ctx_a.close(); ctx_b.close()
                if t40:
                    api(BASE, "/api/task/delete", {"id": t40}, token=bt40)
            except Exception as e:  # noqa: BLE001
                record("UI-40", "沟通未读红点闭环", False, f"{type(e).__name__}: {str(e)[:400]}", "high")

            # UI-41：顶栏「沟通提醒」面板汇总多条未读、点条目进详情消红点；手机 390px 下有未读时页面无横向溢出
            try:
                bt41 = api_login(BASE, "董理", "boss-code")
                lt41 = api_login(BASE, "李四", "lisi-code")
                tids41 = []
                for suffix in ("_汇总甲", "_汇总乙"):
                    _, r = api(BASE, "/api/task/add", {"title": TAG + suffix, "owners": [2], "collaborators": [3], "nodes": [{"name": "汇总节点", "member_id": 2}]}, token=bt41)
                    tids41.append(r.get("task_id"))
                for tid, msg in zip(tids41, ["第一条意见内容", "第二条意见内容"]):
                    st_c, _ = api(BASE, "/api/comment", {"task_id": tid, "body": msg}, token=lt41)
                    assert st_c == 200, f"准备评论失败 HTTP {st_c}"
                ctx41 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p41 = ctx41.new_page(); attach(p41, "unread-panel")
                p41.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                p41.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(p41, "张三", "zhangsan-code")
                wait_app(p41, "个人视图")
                close_setup_if_open(p41, "张三-41")
                p41.locator("#btnCmtUnread").click()
                p41.wait_for_selector("#mUnread.on", state="visible", timeout=10000)
                items = p41.locator("#unreadList .uc-item")
                list_count_ok = all(p41.locator(f'#unreadList .uc-item[data-uc-task="{t}"]').count() == 1 for t in tids41 if t)
                p41.locator(f'#unreadList .uc-item[data-uc-task="{tids41[0]}"]').first.click()
                p41.wait_for_selector("#mDetail.on", state="visible", timeout=10000)
                p41.wait_for_selector(f"#cmtList .cmt", state="attached", timeout=10000)
                body_ok = "第一条意见内容" in p41.locator("#cmtList").inner_text()
                p41.wait_for_timeout(500)
                remaining_after_one = p41.evaluate(f"() => (UNREAD_CMT[{tids41[0]}] ? 1 : 0) + (UNREAD_CMT[{tids41[1]}] ? 1 : 0)")
                p41.keyboard.press("Escape")
                p41.wait_for_timeout(300)
                ctx41.close()

                # 390px 移动端：张三有未读（tids41[1] 尚未读）时，顶栏提示可见且文档无横向滚动
                mctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN", timezone_id="Asia/Shanghai", is_mobile=True, has_touch=True, reduced_motion="reduce")
                mp = mctx.new_page(); attach(mp, "unread-mobile")
                mp.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                mp.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(mp, "张三", "zhangsan-code")
                wait_app(mp, "个人视图")
                close_setup_if_open(mp, "张三-41m")
                mp.wait_for_selector("#btnCmtUnread", state="visible", timeout=10000)
                # 手机端红点按钮必须在首屏无需横向滚动即完整可见（不能被排在右侧滚出视口）
                in_view = mp.evaluate("() => { const b = document.getElementById('btnCmtUnread').getBoundingClientRect(); return b.left >= 0 && b.right <= window.innerWidth; }")
                overflow = mp.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
                m_badge = mp.locator(f'[data-cmt-slot="{tids41[1]}"] .cmtbadge.unread').count() >= 1
                shot(mp, "ui41-mobile-unread.png")
                mctx.close()
                ok41 = list_count_ok and body_ok and remaining_after_one == 1 and (not overflow) and m_badge and in_view
                record("UI-41", "顶栏未读沟通面板汇总列表/点击跳转消除 + 390px 手机端红点首屏完整可见且无横向溢出", ok41,
                       f"list_ok={list_count_ok} body_ok={body_ok} remain={remaining_after_one} overflow={overflow} m_badge={m_badge} in_view={in_view}", "high")
                for tid in tids41:
                    if tid:
                        api(BASE, "/api/task/delete", {"id": tid}, token=bt41)
            except Exception as e:  # noqa: BLE001
                record("UI-41", "沟通提醒面板与移动端", False, f"{type(e).__name__}: {str(e)[:400]}", "high")

            # UI-42：成员「我的申请」入口 + 驳回结果红点（轮询出现）→ 点开看到原因并消除，无审批按钮
            try:
                bctx42 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p42 = bctx42.new_page(); attach(p42, "my-appr")
                p42.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                p42.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(p42, "张三", "zhangsan-code")
                wait_app(p42, "个人视图")
                close_setup_if_open(p42, "张三-42")
                p42.wait_for_timeout(300)
                p42.locator("#btnTask").click()
                p42.wait_for_selector("#mTask.on", timeout=10000)
                p42.fill("#t_title", TAG + "_我的申请闭环")
                p42.locator("#t_collab .chip", has_text="李四").locator("input").check()
                p42.locator("#t_save").click()
                p42.wait_for_function("(tag) => (DATA.approvals||[]).some(a => a.kind==='publish' && a.title.indexOf(tag)>-1)", arg=TAG + "_我的申请闭环", timeout=15000)
                has_prog_btn = p42.locator("#app button", has_text="查看进度").count() >= 1
                has_appr_entry = p42.locator("#btnAppr").is_visible() and "我的申请" in p42.locator("#btnAppr").inner_text()
                bt42 = api_login(BASE, "董理", "boss-code")
                _, rows42 = api(BASE, "/api/approvals", token=bt42)
                target42 = next(a for a in rows42 if a.get("title") == TAG + "_我的申请闭环" and a.get("status") == "pending")
                api(BASE, "/api/approval/resolve", {"id": target42["id"], "action": "reject", "note": "预算不足请先压缩报价"}, token=bt42)
                p42.evaluate("() => pollUnread()")
                p42.wait_for_function("() => document.getElementById('btnAppr').classList.contains('appr-unread')", timeout=10000)
                btn_txt_red = p42.locator("#btnAppr").inner_text()
                p42.locator("#btnAppr").click()
                p42.wait_for_selector("#mAppr.on", state="visible", timeout=10000)
                p42.wait_for_function("() => { const el=document.getElementById('apprList'); return el && el.innerText.includes('预算不足请先压缩报价'); }", timeout=10000)
                list_txt = p42.locator("#apprList").inner_text()
                titles42 = p42.locator("#apprTitle").inner_text()
                btn_labels = p42.locator("#apprList button").all_inner_texts()
                no_judge_btns = not any(x in ("批准", "驳回") for x in btn_labels)
                p42.wait_for_timeout(700)
                cleared_red = "appr-unread" not in (p42.locator("#btnAppr").get_attribute("class") or "")
                st_r42, b_r42 = api(BASE, "/api/bootstrap", token=api_login(BASE, "张三", "zhangsan-code"))
                persisted0 = b_r42.get("appr_result_unread") == 0
                ok42 = (has_prog_btn and has_appr_entry and "新结果" in btn_txt_red and "我的申请" in titles42
                        and "已驳回" in list_txt and "预算不足请先压缩报价" in list_txt and no_judge_btns and cleared_red and persisted0)
                record("UI-42", "成员「我的申请」入口/进度按钮 + 驳回原因展示 + 结果红点轮询出现与打开消除持久化、无越权审批按钮", ok42,
                       f"prog={has_prog_btn} entry={has_appr_entry} red={btn_txt_red!r} cleared={cleared_red} persisted={persisted0} btns={btn_labels}", "high")
                bctx42.close()
            except Exception as e:  # noqa: BLE001
                record("UI-42", "成员我的申请与结果红点", False, f"{type(e).__name__}: {str(e)[:400]}", "high")

            # UI-43：代完结 closed_via 标签（本人勾无标、代勾有标、重勾清标）+ advanceStatus toast 不弹 alert + 重置按钮移到管理视图
            try:
                bt43 = api_login(BASE, "董理", "boss-code")
                _, add43 = api(BASE, "/api/task/add", {"title": TAG + "_代完结标签", "owners": [2], "collaborators": [3], "nodes": [{"name": "节点甲本人", "member_id": 2}, {"name": "节点乙代勾", "member_id": 3}]}, token=bt43)
                t43 = add43.get("task_id")
                ctx43 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p43 = ctx43.new_page(); attach(p43, "closedvia")
                p43.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                p43.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(p43, "董理", "boss-code")
                wait_app(p43, "负责人视图")
                close_setup_if_open(p43, "董理-43")
                # 张三本人先勾自己的甲节点（成员勾自己节点不触发老板直完结），老板随后对剩余乙节点点「直接完结」
                ztok43 = api_login(BASE, "张三", "zhangsan-code")
                _, b43_pre = api(BASE, "/api/bootstrap", token=bt43)
                nA43 = next(n for t in b43_pre["tasks"] if t["id"] == t43 for n in t["nodes"] if n["name"] == "节点甲本人")
                api(BASE, "/api/node/toggle", {"id": nA43["id"], "done": True}, token=ztok43)
                p43.evaluate("() => load(true)")
                p43.wait_for_function("(tid) => { const t=DATA.tasks.find(x=>x.id===tid); return t && t.nodes.find(n=>n.name==='节点甲本人').done && t.status!=='done'; }", arg=t43, timeout=10000)
                card43 = p43.locator("#app .card", has=p43.locator(".mname", has_text="张三")).first.locator(".task", has_text=TAG + "_代完结标签").first
                fb43 = card43.locator(".foldbtn")
                if fb43.get_attribute("aria-expanded") != "true":
                    fb43.click(); p43.wait_for_timeout(200)
                card43.locator("[data-force-close]").first.click()
                p43.wait_for_selector(f'#app .arch-body .task[data-task="{t43}"]', state="attached", timeout=10000)
                p43.evaluate("(tid) => openDetail(tid)", t43)
                p43.wait_for_selector("#mDetail.on", state="visible", timeout=10000)
                tag_a = p43.locator("#mDetail .node", has_text="节点甲本人").locator(".closedvia-tag").count()
                tag_b = p43.locator("#mDetail .node", has_text="节点乙代勾").locator(".closedvia-tag").count()
                tag_b_txt = p43.locator("#mDetail .node", has_text="节点乙代勾").locator(".closedvia-tag").inner_text() if tag_b else ""
                shot(p43, "ui43-closedvia.png")
                p43.keyboard.press("Escape"); p43.wait_for_timeout(250)
                # 手动重开节点乙 → closed_via 清空，代完结标签消失
                api(BASE, "/api/node/toggle", {"id": next(n["id"] for t in api(BASE, "/api/bootstrap", token=bt43)[1]["tasks"] if t["id"] == t43 for n in t["nodes"] if n["name"] == "节点乙代勾"), "done": False}, token=bt43)
                _, b43 = api(BASE, "/api/bootstrap", token=bt43)
                nB_after = next(n for t in b43["tasks"] if t["id"] == t43 for n in t["nodes"] if n["name"] == "节点乙代勾")
                cv_cleared = not nB_after.get("closed_via")

                # advanceStatus 转审批改 toast：把任务推到 review 再由成员张三推进到 done（转完结审批）
                api(BASE, "/api/node/toggle", {"id": nB_after["id"], "done": True}, token=bt43)  # 张三甲勾/乙勾齐（单人勾齐协作任务会转审批，稍后撤销）
                # 直接重置任务为 review 状态用于测试推进按钮
                _, add43b = api(BASE, "/api/task/add", {"title": TAG + "_推进toast", "owners": [2], "collaborators": [3], "nodes": [{"name": "推进甲", "member_id": 2}]}, token=bt43)
                t43b = add43b.get("task_id")
                api(BASE, "/api/task/status", {"id": t43b, "status": "review"}, token=bt43)
                ctx43m = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                pm43 = ctx43m.new_page(); attach(pm43, "advance-toast")
                pm43.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                pm43.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(pm43, "张三", "zhangsan-code")
                wait_app(pm43, "个人视图")
                close_setup_if_open(pm43, "张三-43m")
                dlg_before = len(DIALOGS)
                pm43.evaluate("(tid) => openDetail(tid)", t43b)
                pm43.wait_for_selector("#mDetail.on", state="visible", timeout=10000)
                adv_btn = pm43.locator("#mDetail .dfoot button.pri", has_text="推进到")
                adv_btn.click()
                pm43.wait_for_function("() => { const el=document.getElementById('toasts'); return el && el.innerText.includes('待负责人'); }", timeout=10000)
                no_alert_adv = len(DIALOGS) == dlg_before
                ctx43m.close()

                # mRem 无重置按钮；管理视图有重置按钮
                p43.evaluate("() => openReminders()")
                p43.wait_for_selector("#mRem.on", state="visible", timeout=10000)
                no_reset_in_rem = p43.locator("#mRem button", has_text="重置今日已发").count() == 0
                rem_hint = p43.locator("#remHint").inner_text()
                p43.keyboard.press("Escape"); p43.wait_for_timeout(250)
                p43.evaluate("() => setView('admin')")
                p43.wait_for_timeout(300)
                has_reset_in_admin = p43.locator("#app button", has_text="重置今日已发").count() == 1
                ctx43.close()
                ok43 = (tag_a == 0 and tag_b == 1 and tag_b_txt == "代完结" and cv_cleared and no_alert_adv
                        and no_reset_in_rem and "负责人" in rem_hint and has_reset_in_admin)
                record("UI-43", "代完结标识显示与重勾清除 + advanceStatus 转审批 toast 化 + 重置今日已发移至管理视图", ok43,
                       f"tagA={tag_a} tagB={tag_b} cleared={cv_cleared} noAlert={no_alert_adv} noResetRem={no_reset_in_rem} adminReset={has_reset_in_admin}", "high")
                for tid in (t43, t43b):
                    if tid:
                        api(BASE, "/api/task/delete", {"id": tid}, token=bt43)
            except Exception as e:  # noqa: BLE001
                import traceback; traceback.print_exc()
                record("UI-43", "代完结标识与交互小项", False, f"{type(e).__name__}: {str(e)[:400]}", "high")

            # UI-44：会话内「新」标签保留 + 发评论不误标旧评论为「新」 + 未读面板「全部标为已读」持久化
            try:
                bt44 = api_login(BASE, "董理", "boss-code")
                lt44 = api_login(BASE, "李四", "lisi-code")
                tids44 = []
                for s in ("_留存甲", "_留存乙"):
                    _, r = api(BASE, "/api/task/add", {"title": TAG + s, "owners": [2], "collaborators": [3], "nodes": [{"name": "留存节点", "member_id": 2}]}, token=bt44)
                    tids44.append(r.get("task_id"))
                api(BASE, "/api/comment", {"task_id": tids44[0], "body": "第一条待看的新意见"}, token=lt44)
                api(BASE, "/api/comment", {"task_id": tids44[1], "body": "第二个任务的未读意见"}, token=lt44)
                ctx44 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p44 = ctx44.new_page(); attach(p44, "fresh-keep")
                p44.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                p44.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(p44, "张三", "zhangsan-code")
                wait_app(p44, "个人视图")
                close_setup_if_open(p44, "张三-44")
                p44.wait_for_function("(tid) => !!UNREAD_CMT[tid]", arg=tids44[0], timeout=10000)
                p44.evaluate("(tid) => openDetail(tid, true)", tids44[0])
                p44.wait_for_selector("#mDetail.on #cmtList .cmt.new", state="attached", timeout=10000)
                first_new_cnt = p44.locator("#cmtList .cmt.new").count()
                p44.keyboard.press("Escape")
                p44.wait_for_timeout(350)
                # 第二次普通打开（不带 fromUnread）→ 会话内仍保留「新」标记
                p44.evaluate("(tid) => openDetail(tid)", tids44[0])
                p44.wait_for_selector("#mDetail.on #cmtList .cmt", state="attached", timeout=10000)
                p44.wait_for_timeout(300)
                second_new_cnt = p44.locator("#cmtList .cmt.new").count()
                # 张三回复一条 → 回复后不应把别人的历史评论误标为「新」
                p44.fill("#cmtInput", "收到，我来跟进")
                p44.locator("#cmtSend").click()
                p44.wait_for_function("() => !CMT_SUBMITTING && document.getElementById('cmtList') && document.getElementById('cmtList').innerText.includes('收到，我来跟进')", timeout=10000)
                after_reply_new = p44.locator("#cmtList .cmt.new").count()
                p44.keyboard.press("Escape"); p44.wait_for_timeout(300)
                # 打开未读面板点击「全部标为已读」
                p44.locator("#btnCmtUnread").click()
                p44.wait_for_selector("#mUnread.on", state="visible", timeout=10000)
                all_btn_vis = p44.locator("#btnCmtAllRead").is_visible()
                p44.locator("#btnCmtAllRead").click()
                p44.wait_for_function("() => Object.keys(UNREAD_CMT).length === 0", timeout=10000)
                p44.wait_for_timeout(600)
                hdr_hidden = not p44.locator("#btnCmtUnread").is_visible()
                _, u_srv = api(BASE, "/api/comments/unread", token=api_login(BASE, "张三", "zhangsan-code"))
                srv_empty = not (u_srv.get("unread") or {})
                ctx44.close()
                ok44 = (first_new_cnt == 1 and second_new_cnt == 1 and after_reply_new == 0 and all_btn_vis and hdr_hidden and srv_empty)
                record("UI-44", "会话内保留「新」标记/回复后清除 + 未读面板全部标已读（本地与服务器同步清空）", ok44,
                       f"first={first_new_cnt} reopen={second_new_cnt} afterReplyNew={after_reply_new} allBtn={all_btn_vis} hdrHidden={hdr_hidden} srvEmpty={srv_empty}", "high")
                for tid in tids44:
                    if tid:
                        api(BASE, "/api/task/delete", {"id": tid}, token=bt44)
            except Exception as e:  # noqa: BLE001
                record("UI-44", "会话新标记与全部已读", False, f"{type(e).__name__}: {str(e)[:400]}", "high")

            browser.close()
    finally:
        save_results()
        stop_stack(proc_for_cleanup)

    fails = [r for r in RESULTS if not r["pass"]]
    print(f"\nSUMMARY: {len(RESULTS)-len(fails)}/{len(RESULTS)} PASS; FAIL={len(fails)}")
    for r in fails:
        print("  -", r["id"], r["severity"], r["name"], "|", r["detail"][:240])
    print("artifact:", OUT)
    return 0 if not fails else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        record("UI-START", "本地 mock 栈/浏览器可启动", False, f"{type(e).__name__}: {str(e)[:600]}", "blocker")
        try:
            save_results()
        except Exception:
            pass
        print("artifact:", OUT)
        sys.exit(2)
