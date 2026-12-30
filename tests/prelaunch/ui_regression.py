#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地上线前浏览器回归（Playwright/Chromium）。

启动 tests/prelaunch/mock_stack.js：内存 PostgREST + 真实 app/server.js。
不连接线上、不读生产口令、不写真实数据。覆盖旧 UI 基线中的 6 个失败项，
并补一轮负责人→成员→负责人的完整本地 E2E 冒烟。
产物：qa/artifacts/regression_ui.json、少量本地截图/导出探针。
"""
import csv
import datetime as _dt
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


def accept_app_dialog(page, label="app-dialog", timeout=3500):
    """V1.11 应用内确认/提示弹层：记录为等价原生 confirm/alert 并点确定。"""
    try:
        page.wait_for_selector("#mDialog.on", state="visible", timeout=timeout)
    except Exception:
        return False
    dlg = page.locator("#mDialog.on")
    title = dlg.locator("#dlgTitle").inner_text()
    body = dlg.locator(".dlg-body").inner_text() if dlg.locator(".dlg-body").count() else ""
    btns = dlg.locator(".box-ft button")
    kind = "alert" if btns.count() == 1 else "confirm"
    DIALOGS.append({"page": label, "type": kind, "message": (title + " " + body).strip()[:300]})
    btns.last.click()
    page.wait_for_function("() => !document.getElementById('mDialog').classList.contains('on')", timeout=6000)
    return True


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
                login_ui(page, "负责人", "wrong-code", enter=False)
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
                    close_setup_if_open(page, "负责人")
                    page.wait_for_timeout(300)
                    record("UI-04", "负责人视图与发起入口可见", page.locator("#btnTask").is_visible() and (page.locator("#rnAdmin").is_visible() or page.locator("#tabAdmin").is_visible()), f"tasks={page.evaluate('() => DATA.tasks.length')}", "high")

                    # 卡片组件细节（优先级徽标/节点折叠/详情/软锁）在全明细视图下回归；紧凑卡墙由 UI-46/MOB-07 专测
                    page.evaluate("() => setPeopleLayout('full')")
                    page.wait_for_selector("#app .pridot", timeout=10000)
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

                    boss_token = api_login(BASE, "负责人", "boss-code")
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
                        accept_app_dialog(page, "dirty-close")
                        page.wait_for_timeout(300)
                        api(BASE, "/api/task/lock/force", {"task_id": 1}, token=boss_token)
                    record("UI-31", "编辑权丢失时保存被拒、草稿保留且可查看最新内容", conflict_visible and draft_kept and latest_ok, f"visible={conflict_visible} draft={draft_kept} latest={latest_ok}", "high")

                    # 建任务：负责人 + 协作人张三 + 节点 + 链接 + 说明
                    page.locator("#btnTask").click()
                    page.wait_for_selector("#mTask.on", timeout=10000)
                    page.locator("#t_title").fill(TITLE)
                    page.locator("#t_cat").select_option(label="其他")
                    page.locator("#t_pri").select_option(label="高")
                    page.locator("#t_owner").select_option(label="负责人")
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
                        ok_fields = "张三" in collab_names and "负责人" in names and "张三" not in names and task.get("ttype") == "collab" and node.get("member_id") == member_id and len(task.get("links") or []) == 1 and bool(task.get("description"))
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
                        login_ui(page, "负责人", "boss-code")
                        wait_app(page, "负责人视图")
                        close_setup_if_open(page, "负责人-二次")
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
                            accept_app_dialog(page, "boss-delete")
                            page.wait_for_function("(id) => !DATA.tasks.some(t => t.id === id)", arg=CREATED_ID, timeout=20000)
                            page.wait_for_timeout(300)
                            deleted_ui = page.evaluate("(id) => !DATA.tasks.some(t => t.id===id)", CREATED_ID)
                            token = api_login(BASE, "负责人", "boss-code")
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
                        token = api_login(BASE, "负责人", "boss-code")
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
                # V1.17 C1：成员端不再有「人员/看板」概念，底部导航整体隐藏；主区为「我的工作」
                bn_visible = mp.evaluate("() => !!document.getElementById('bottomnav').getClientRects().length")
                mine_ok = mp.evaluate("() => !!document.querySelector('#app .mine')")
                record("MOB-03", "390 宽移动端成员端底部导航按 C1 隐藏、主区为「我的工作」分组",
                       (not bn_visible) and mine_ok, f"bnVisible={bn_visible} mine={mine_ok}", "medium")
                # 看板切换能力改由负责人端验证（MOB-04b），成员端只校验无横向溢出
                overflow_people2 = mp.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
                record("MOB-04", "390 宽移动端成员端我的工作视图无横向溢出", not overflow_people2,
                       f"overflow={overflow_people2} tasks={mp.locator('#app .task').count()}", "medium")
                mctx.close()
                # MOB-04b：负责人端手机可切看板且无横向溢出
                bctx4 = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                            locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                bp4 = bctx4.new_page(); attach(bp4, "mob04b")
                bp4.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(bp4, "负责人", "boss-code")
                wait_app(bp4, "负责人视图")
                close_setup_if_open(bp4, "boss-mob04b")
                bp4.locator("#bottomnav .bn[data-v='board']").click()
                bp4.wait_for_timeout(500)
                ovf4b = bp4.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
                on4b = "on" in (bp4.locator("#bottomnav .bn[data-v='board']").get_attribute("class") or "")
                bctx4.close()
                record("MOB-04b", "390 宽负责人端可切换到任务看板且无横向溢出", (not ovf4b) and on4b,
                       f"overflow={ovf4b} on={on4b}", "medium")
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
                bt = api_login(BASE, "负责人", "boss-code")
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
                styles = node.evaluate("el => { const nm=el.querySelector('.node-name'); const tg=el.querySelector('.node-l2 .tag'); return { n: el.querySelectorAll('.node-name').length, nameDeco: nm?getComputedStyle(nm).textDecorationLine:'', tagDeco: tg?getComputedStyle(tg).textDecorationLine:'', texts: [...el.querySelectorAll('.node-name,.node-l2 .tag')].map(x=>x.textContent.trim()) }; }")
                name_not_struck = styles["n"] == 1 and styles["nameDeco"] == "line-through" and styles["tagDeco"] != "line-through"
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
                accept_app_dialog(ap, "publish-pending")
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
                login_ui(ap, "负责人", "boss-code")
                wait_app(ap, "负责人视图")
                close_setup_if_open(ap, "负责人-appr")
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
                bt = api_login(BASE, "负责人", "boss-code")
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
                bt3 = api_login(BASE, "负责人", "boss-code")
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
                login_ui(adp, "负责人", "boss-code")
                wait_app(adp, "负责人视图")
                close_setup_if_open(adp, "负责人-admin")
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
                bt2 = api_login(BASE, "负责人", "boss-code")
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
                login_ui(bp, "负责人", "boss-code")
                wait_app(bp, "负责人视图")
                close_setup_if_open(bp, "负责人-reopen")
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
                bt38 = api_login(BASE, "负责人", "boss-code")
                st_a38, add38 = api(BASE, "/api/task/add", {"title": TAG + "_部分归档", "owners": [2], "collaborators": [3], "nodes": [{"name": "自有节点甲", "member_id": 2}, {"name": "他人节点乙", "member_id": 3}]}, token=bt38)
                t38 = add38.get("task_id") if isinstance(add38, dict) else None
                ctx38 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="no-preference")
                p38 = ctx38.new_page(); attach(p38, "partial-arch")
                p38.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                p38.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(p38, "负责人", "boss-code")
                wait_app(p38, "负责人视图")
                close_setup_if_open(p38, "负责人-38")
                p38.wait_for_function("() => VIEW==='people'", timeout=10000)
                p38.wait_for_timeout(300)
                p38.locator(".pw-card", has=p38.locator(".pw-pname", has_text="张三")).first.locator(".pw-bodybtn").click()
                p38.wait_for_selector("#peopleFocusPanel .task", state="attached", timeout=10000)
                card_zs = p38.locator("#peopleFocusPanel")
                tblock = card_zs.locator(".task", has_text=TAG + "_部分归档").first
                fold_txt = tblock.locator(".foldbtn").inner_text()
                hint_txt = tblock.locator(".resthint").inner_text() if tblock.locator(".resthint").count() else ""
                has_btn = tblock.locator("[data-force-close]").count() == 1
                shows_all = ("全任务 0/2" in fold_txt) and ("他人节点乙" in hint_txt) and has_btn
                dlg_n0 = len(DIALOGS)
                tblock.locator(".node", has_text="自有节点甲").locator("input[type=checkbox]").check()
                accept_app_dialog(p38, "force-close")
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
                bt39 = api_login(BASE, "负责人", "boss-code")
                st_a39, add39 = api(BASE, "/api/task/add", {"title": TAG + "_看板归档", "owners": [2], "nodes": [{"name": "看板唯一节点", "member_id": 2}]}, token=bt39)
                t39 = add39.get("task_id") if isinstance(add39, dict) else None
                ctx39 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="no-preference")
                p39 = ctx39.new_page(); attach(p39, "board-arch")
                p39.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                p39.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(p39, "负责人", "boss-code")
                wait_app(p39, "负责人视图")
                close_setup_if_open(p39, "负责人-39")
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
                bt40 = api_login(BASE, "负责人", "boss-code")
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
                bt41 = api_login(BASE, "负责人", "boss-code")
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
                accept_app_dialog(p42, "publish-pending")
                has_prog_btn = p42.locator("#app button", has_text="查看进度").count() >= 1
                has_appr_entry = p42.locator("#btnAppr").is_visible() and "我的申请" in p42.locator("#btnAppr").inner_text()
                bt42 = api_login(BASE, "负责人", "boss-code")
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
                bt43 = api_login(BASE, "负责人", "boss-code")
                _, add43 = api(BASE, "/api/task/add", {"title": TAG + "_代完结标签", "owners": [2], "collaborators": [3], "nodes": [{"name": "节点甲本人", "member_id": 2}, {"name": "节点乙代勾", "member_id": 3}]}, token=bt43)
                t43 = add43.get("task_id")
                ctx43 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p43 = ctx43.new_page(); attach(p43, "closedvia")
                p43.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                p43.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(p43, "负责人", "boss-code")
                wait_app(p43, "负责人视图")
                close_setup_if_open(p43, "负责人-43")
                # 张三本人先勾自己的甲节点（成员勾自己节点不触发老板直完结），老板随后对剩余乙节点点「直接完结」
                ztok43 = api_login(BASE, "张三", "zhangsan-code")
                _, b43_pre = api(BASE, "/api/bootstrap", token=bt43)
                nA43 = next(n for t in b43_pre["tasks"] if t["id"] == t43 for n in t["nodes"] if n["name"] == "节点甲本人")
                api(BASE, "/api/node/toggle", {"id": nA43["id"], "done": True}, token=ztok43)
                p43.evaluate("() => load(true)")
                p43.wait_for_function("(tid) => { const t=DATA.tasks.find(x=>x.id===tid); return t && t.nodes.find(n=>n.name==='节点甲本人').done && t.status!=='done'; }", arg=t43, timeout=10000)
                p43.locator(".pw-card", has=p43.locator(".pw-pname", has_text="张三")).first.locator(".pw-bodybtn").click()
                p43.wait_for_timeout(200)
                card43 = p43.locator("#peopleFocusPanel .task", has_text=TAG + "_代完结标签").first
                fb43 = card43.locator(".foldbtn")
                if fb43.get_attribute("aria-expanded") != "true":
                    fb43.click(); p43.wait_for_timeout(200)
                card43.locator("[data-force-close]").first.click()
                accept_app_dialog(p43, "force-close-43")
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
                bt44 = api_login(BASE, "负责人", "boss-code")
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

            # UI-45：编辑任务新增/改派节点 → 原卡片槽位原地亮「新派 N」→ 点击进详情定位高亮节点并标记已知悉
            try:
                bt45 = api_login(BASE, "负责人", "boss-code")
                _, add45 = api(BASE, "/api/task/add", {"title": TAG + "_新派通知", "owners": [2], "collaborators": [3], "nodes": [{"name": "原有李四节点", "member_id": 3}]}, token=bt45)
                t45 = add45.get("task_id")
                ctx45 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p45 = ctx45.new_page(); attach(p45, "new-assign")
                p45.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                p45.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(p45, "张三", "zhangsan-code")
                wait_app(p45, "个人视图")
                close_setup_if_open(p45, "张三-45")
                p45.wait_for_selector(f'#app .task[data-task="{t45}"]', state="attached", timeout=10000)
                p45.evaluate(f"() => {{ document.querySelector('#app .task[data-task=\"{t45}\"]').__keepNode = 'yes'; }}")
                _, b45 = api(BASE, "/api/bootstrap", token=bt45)
                curT45 = next(t for t in b45["tasks"] if t["id"] == t45)
                payload45 = [{"id": n["id"], "name": n["name"], "member_id": n["member_id"], "due_date": n["due_date"], "done": n["done"]} for n in curT45["nodes"]]
                payload45.append({"id": None, "name": "刚刚加给张三的节点", "member_id": 2, "due_date": None, "done": False})
                api(BASE, "/api/task/update", {"id": t45, "nodes": payload45}, token=bt45)
                p45.evaluate("() => pollUnread()")
                p45.wait_for_selector(f'[data-assign-slot="{t45}"] .assign-btn', state="visible", timeout=10000)
                assign_btn_txt = p45.locator(f'[data-assign-slot="{t45}"] .assign-btn').first.inner_text()
                same_dom45 = p45.evaluate(f"() => document.querySelector('#app .task[data-task=\"{t45}\"]').__keepNode === 'yes'")
                shot(p45, "ui45-assign-badge.png")
                p45.locator(f'[data-assign-slot="{t45}"] .assign-btn').first.click()
                p45.wait_for_selector("#mDetail.on .node.new-assign", state="attached", timeout=10000)
                fresh_node_visible = p45.locator("#mDetail .node.new-assign", has_text="刚刚加给张三的节点").count() == 1
                new_node_tags = p45.locator("#mDetail .newassign-tag").count()
                p45.wait_for_function("(tid) => !ASSIGN_UNREAD[tid]", arg=t45, timeout=10000)
                p45.wait_for_timeout(600)
                slot_cleared = p45.locator(f'[data-assign-slot="{t45}"] .assign-btn').count() == 0
                _, bz45 = api(BASE, "/api/bootstrap", token=api_login(BASE, "张三", "zhangsan-code"))
                srv_cleared = not (bz45.get("assign_unread") or {}).get(str(t45))
                ok45 = "新派 1" in assign_btn_txt and same_dom45 and fresh_node_visible and new_node_tags == 1 and slot_cleared and srv_cleared
                record("UI-45", "新增节点派给他人→原地亮「新派 N」胶囊（不重建卡片）→点胶囊高亮新节点并持久消除", ok45,
                       f"btn={assign_btn_txt!r} sameDom={same_dom45} tags={new_node_tags} cleared={slot_cleared}/{srv_cleared}", "high")
                ctx45.close()
                api(BASE, "/api/task/delete", {"id": t45}, token=bt45)
            except Exception as e:  # noqa: BLE001
                import traceback; traceback.print_exc()
                record("UI-45", "新分派节点提醒闭环", False, f"{type(e).__name__}: {str(e)[:400]}", "high")

            # MOB-05：390px 真触屏模拟——同一张卡同时压测「未读沟通红点 + 新派胶囊 + 剩余提示」+ 详情弹窗触屏发评论
            try:
                btM5 = api_login(BASE, "负责人", "boss-code")
                ltM5 = api_login(BASE, "李四", "lisi-code")
                _, addM5 = api(BASE, "/api/task/add", {"title": TAG + "_手机综合卡", "owners": [2], "collaborators": [3], "nodes": [{"name": "李四未勾的尾部节点名称较长", "member_id": 3}]}, token=btM5)
                tM5 = addM5.get("task_id")
                _, bM5 = api(BASE, "/api/bootstrap", token=btM5)
                curM5 = next(t for t in bM5["tasks"] if t["id"] == tM5)
                api(BASE, "/api/task/update", {"id": tM5, "nodes": [{"id": curM5["nodes"][0]["id"], "name": curM5["nodes"][0]["name"], "member_id": 3, "done": False}, {"name": "刚分派给张三的新节点", "member_id": 2, "done": False}]}, token=btM5)
                api(BASE, "/api/comment", {"task_id": tM5, "body": "手机上也要能看到这条未读沟通"}, token=ltM5)

                mctx5 = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN", timezone_id="Asia/Shanghai", is_mobile=True, has_touch=True, reduced_motion="reduce")
                mp5 = mctx5.new_page(); attach(mp5, "mob5")
                mp5.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                mp5.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(mp5, "张三", "zhangsan-code")
                wait_app(mp5, "个人视图")
                close_setup_if_open(mp5, "张三-m5")
                mp5.locator(f'[data-assign-slot="{tM5}"] .assign-btn').first.wait_for(state="visible", timeout=10000)
                overflow_m5 = mp5.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
                # 卡片内三类提示同时可见且不超出卡片右边界
                cardM5 = mp5.locator(f'#app .task[data-task="{tM5}"]').first
                cbox = cardM5.bounding_box()
                u_badge_vis = cardM5.locator(".cmtbadge.unread").is_visible()
                a_btn_vis = cardM5.locator(".assign-btn").is_visible()
                rest_vis = cardM5.locator(".resthint").is_visible()
                rbox = cardM5.locator(".resthint").bounding_box()
                in_card_ok = bool(cbox and rbox and rbox["x"] >= cbox["x"] - 1 and rbox["x"] + rbox["width"] <= cbox["x"] + cbox["width"] + 1)
                # 顶栏沟通提醒按钮手机首屏完整可见
                hdr_cmt_ok = mp5.evaluate("() => { const b=document.getElementById('btnCmtUnread').getBoundingClientRect(); return b.width>0 && b.left>=0 && b.right<=window.innerWidth; }")
                shot(mp5, "mob05-card.png")
                # 先测沟通提醒面板与「全部标为已读」（避免后续打开详情把唯一未读评论读掉导致按钮隐藏），并验证新派胶囊独立保留
                mp5.locator("#btnCmtUnread").tap()
                mp5.wait_for_selector("#mUnread.on", state="visible", timeout=10000)
                abox = mp5.locator("#btnCmtAllRead").bounding_box()
                abtn_fit = bool(abox and abox["width"] > 0 and abox["x"] >= -1 and abox["x"] + abox["width"] <= 391)
                shot(mp5, "mob05-unread.png")
                mp5.locator("#btnCmtAllRead").tap()
                mp5.wait_for_function("() => Object.keys(UNREAD_CMT).length === 0", timeout=10000)
                mp5.keyboard.press("Escape"); mp5.wait_for_timeout(350)
                assign_survives_comment_read = cardM5.locator(".assign-btn").is_visible()
                # 触屏点击新派胶囊 → 详情高亮新节点 + 触屏发送评论
                cardM5.locator(".assign-btn").first.tap()
                mp5.wait_for_selector("#mDetail.on .node.new-assign .newassign-tag", state="attached", timeout=10000)
                mbox = mp5.locator("#mDetail .box").first.bounding_box()
                mbox_fit = bool(mbox and mbox["width"] <= 391 and mbox["x"] >= -1)
                shot(mp5, "mob05-detail.png")
                mp5.fill("#cmtInput", "手机端发送测试意见")
                mp5.locator("#cmtSend").tap()
                mp5.wait_for_function("() => !CMT_SUBMITTING && document.getElementById('cmtList').innerText.includes('手机端发送测试意见')", timeout=10000)
                mp5.keyboard.press("Escape"); mp5.wait_for_timeout(350)
                overflow_after = mp5.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
                mctx5.close()
                okM5 = (not overflow_m5 and not overflow_after and u_badge_vis and a_btn_vis and rest_vis and in_card_ok and hdr_cmt_ok and mbox_fit and abtn_fit and assign_survives_comment_read)
                record("MOB-05", "390触屏：未读/新派/剩余提示同卡共存不溢出+点新派进详情+发评论+全部已读触屏可用", okM5,
                       f"ovf={overflow_m5}/{overflow_after} u/a/r={u_badge_vis}/{a_btn_vis}/{rest_vis} inCard={in_card_ok} hdr={hdr_cmt_ok} mboxFit={mbox_fit} abtnFit={abtn_fit}", "high")
                api(BASE, "/api/task/delete", {"id": tM5}, token=btM5)
            except Exception as e:  # noqa: BLE001
                import traceback; traceback.print_exc()
                record("MOB-05", "390触屏综合交互", False, f"{type(e).__name__}: {str(e)[:400]}", "high")

            # MOB-06：负责人 390px 卡片「直接完结」按钮在卡内可点 + 360px 窄屏手机无横向溢出
            try:
                btM6 = api_login(BASE, "负责人", "boss-code")
                _, addM6 = api(BASE, "/api/task/add", {"title": TAG + "_负责人手机卡", "owners": [2], "collaborators": [3], "nodes": [{"name": "甲节点", "member_id": 2}, {"name": "乙节点待他人", "member_id": 3}]}, token=btM6)
                tM6 = addM6.get("task_id")
                zt6 = api_login(BASE, "张三", "zhangsan-code")
                bM6 = api(BASE, "/api/bootstrap", token=btM6)[1]
                nA6 = next(n["id"] for t in bM6["tasks"] if t["id"] == tM6 for n in t["nodes"] if n["name"] == "甲节点")
                api(BASE, "/api/node/toggle", {"id": nA6, "done": True}, token=zt6)

                mctx6 = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN", timezone_id="Asia/Shanghai", is_mobile=True, has_touch=True, reduced_motion="reduce")
                mp6 = mctx6.new_page(); attach(mp6, "mob6")
                mp6.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                mp6.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(mp6, "负责人", "boss-code")
                wait_app(mp6, "负责人视图")
                close_setup_if_open(mp6, "负责人-m6")
                mp6.locator(".pw-card", has=mp6.locator(".pw-pname", has_text="张三")).first.locator(".pw-bodybtn").tap()
                mp6.wait_for_selector("#mMember.on", state="visible", timeout=10000)
                mp6.wait_for_selector("#mMember .restbtn", state="visible", timeout=10000)
                cardB6 = mp6.locator(f'#mMember .task[data-task="{tM6}"]').first
                restBtn6 = cardB6.locator(".restbtn").first
                restBtn6.wait_for(state="visible", timeout=10000)
                cb6 = cardB6.bounding_box(); rb6 = restBtn6.bounding_box()
                btn_in_card = bool(cb6 and rb6 and rb6["x"] >= cb6["x"] - 1 and rb6["x"] + rb6["width"] <= cb6["x"] + cb6["width"] + 1)
                shot(mp6, "mob06-boss-card.png")
                restBtn6.tap()
                accept_app_dialog(mp6, "mob6-force-close")
                mp6.locator("#mMember .close").tap()
                mp6.wait_for_function("() => !document.getElementById('mMember').classList.contains('on')", timeout=10000)
                mp6.locator("#bottomnav .bn[data-v='board']").tap()
                mp6.wait_for_selector(f'#app .task[data-task="{tM6}"]', state="attached", timeout=10000)
                ovf_boss = mp6.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
                mctx6.close()

                sctx = browser.new_context(viewport={"width": 360, "height": 740}, locale="zh-CN", timezone_id="Asia/Shanghai", is_mobile=True, has_touch=True, reduced_motion="reduce")
                sp = sctx.new_page(); attach(sp, "mob6-360")
                sp.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                sp.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(sp, "张三", "zhangsan-code")
                wait_app(sp, "个人视图")
                close_setup_if_open(sp, "张三-360")
                ovf_360 = sp.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
                sctx.close()
                api(BASE, "/api/task/delete", {"id": tM6}, token=btM6)
                record("MOB-06", "负责人390触屏点「直接完结」按钮在卡内可触按 + 360窄屏无横向溢出", (btn_in_card and not ovf_boss and not ovf_360),
                       f"btnInCard={btn_in_card} ovfBoss={ovf_boss} ovf360={ovf_360}", "high")
            except Exception as e:  # noqa: BLE001
                import traceback; traceback.print_exc()
                record("MOB-06", "手机端直接完结与360窄屏", False, f"{type(e).__name__}: {str(e)[:400]}", "high")

            # UI-46：负责人紧凑卡墙：首屏全员可见容量、点卡下钻切换、↑置顶、按工作压力、HTML5拖拽排序持久化、全明细切换与刷新记忆
            try:
                ctx46 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p46 = ctx46.new_page(); attach(p46, "pw-wall")
                p46.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                p46.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(p46, "负责人", "boss-code")
                wait_app(p46, "负责人视图")
                close_setup_if_open(p46, "负责人-46")
                p46.evaluate("() => { try { ['wb_people_layout','wb_people_sort','wb_people_order','wb_people_focus'].forEach(k=>localStorage.removeItem(k)); } catch(e){} }")
                p46.evaluate("() => { PEOPLE_MODE='wall'; PEOPLE_SORT_MODE='manual'; PEOPLE_ORDER=[]; render(); }")
                p46.wait_for_selector("#app .pw-card", state="attached", timeout=10000)
                cap = p46.evaluate("""() => {
                    const cards = [...document.querySelectorAll('#app .pw-card')];
                    const inFirst = cards.filter(c => { const r = c.getBoundingClientRect(); return r.top >= 0 && r.bottom <= window.innerHeight; }).length;
                    return { total: cards.length, inFirst, hasPanel: !!document.getElementById('peopleFocusPanel') };
                }""")
                active_cnt = p46.evaluate("() => DATA.members.filter(m => m.active !== false).length")
                # 点李四卡片 → 下钻面板原地切换到李四
                li_id = p46.evaluate("() => DATA.members.find(m => m.name === '李四').id")
                p46.locator(f'.pw-card[data-people-card="{li_id}"] .pw-bodybtn').click()
                panel_mid = p46.locator("#peopleFocusPanel").get_attribute("data-focus-mid")
                panel_hdr = p46.locator("#peopleFocusPanel .mname").first.inner_text()
                focus_ok = int(panel_mid or 0) == int(li_id) and "李四" in panel_hdr
                # ↑ 置顶按钮：把赵六置顶并写入 localStorage
                zhao_id = p46.evaluate("() => DATA.members.find(m => m.name === '赵六').id")
                p46.locator(f'.pw-card[data-people-card="{zhao_id}"] .pw-pin').click()
                first_after_pin = p46.locator("#app .pw-card").first.get_attribute("data-people-card")
                saved_order = p46.evaluate("() => JSON.parse(localStorage.getItem('wb_people_order') || '[]')")
                pin_ok = int(first_after_pin or 0) == int(zhao_id) and saved_order[0] == zhao_id
                # 按工作压力：逾期数从左到右、从上到下非递增
                p46.locator("button", has_text="按工作压力").first.click()
                ovs = p46.locator("#app .pw-card .pw-stats b").all_inner_texts()
                # 每张卡 3 个数字，第 1 个是逾期
                ov_seq = [int(ovs[i]) for i in range(0, len(ovs), 3)]
                risk_ok = all(ov_seq[i] >= ov_seq[i+1] for i in range(len(ov_seq)-1)) and p46.evaluate("() => PEOPLE_SORT_MODE") == "risk"
                # 真实 HTML5 拖拽：拖赵六手柄到李四卡片上 → 顺序改变并写入 localStorage
                p46.locator("button", has_text="我的顺序").first.click()
                order_before = p46.evaluate("() => JSON.parse(localStorage.getItem('wb_people_order') || '[]')")
                src_sel = f'[data-pdrag="{zhao_id}"]'
                tgt_sel = f'.pw-card[data-people-card="{li_id}"]'
                p46.drag_and_drop(src_sel, tgt_sel)
                p46.wait_for_timeout(300)
                order_after = p46.evaluate("() => JSON.parse(localStorage.getItem('wb_people_order') || '[]')")
                drag_changed = order_after != order_before and zhao_id in order_after and li_id in order_after
                # 切换「全明细视图」再切回，且刷新后记住偏好
                p46.locator("#app .pw-seg button", has_text="全明细视图").click()
                p46.wait_for_selector("#app .card[data-people-full]", state="attached", timeout=10000)
                full_mode_ok = p46.evaluate("() => PEOPLE_MODE === 'full'") and p46.locator("#app .card[data-people-full]").count() >= 1
                p46.locator("#app .pw-seg button", has_text="紧凑卡墙").click()
                p46.wait_for_selector("#app .pw-card", state="attached", timeout=10000)
                shot(p46, "ui46-wall-desktop.png")
                p46.reload(wait_until="domcontentloaded")
                p46.wait_for_function("() => typeof DATA !== 'undefined' && DATA && document.querySelectorAll('#app .pw-card').length > 0", timeout=30000)
                reload_ok = p46.evaluate("() => PEOPLE_MODE === 'wall'")
                ctx46.close()
                # 全部成员首屏可见（一屏看全员的硬指标）
                all_fit_first_screen = cap["total"] == active_cnt and cap["inFirst"] == active_cnt
                ok46 = all_fit_first_screen and cap["hasPanel"] and focus_ok and pin_ok and risk_ok and drag_changed and full_mode_ok and reload_ok
                record("UI-46", "紧凑卡墙一屏看全员 + 下钻切换 + ↑置顶 + 工作压力排 + 拖拽排序持久化 + 全明细切换记忆", ok46,
                       f"firstScreen={cap['inFirst']}/{cap['total']} focus={focus_ok} pin={pin_ok} risk={risk_ok} drag={drag_changed} fullToggle={full_mode_ok} reload={reload_ok}", "high")
            except Exception as e:  # noqa: BLE001
                import traceback; traceback.print_exc()
                record("UI-46", "紧凑总览卡墙与排序", False, f"{type(e).__name__}: {str(e)[:400]}", "high")

            # MOB-07：390px 触屏：点摘要卡下钻明细、↑置顶按钮触屏可用、切全明细无横向溢出
            try:
                mctx7 = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN", timezone_id="Asia/Shanghai", is_mobile=True, has_touch=True, reduced_motion="reduce")
                mp7 = mctx7.new_page(); attach(mp7, "mob-wall")
                mp7.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                mp7.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(mp7, "负责人", "boss-code")
                wait_app(mp7, "负责人视图")
                close_setup_if_open(mp7, "负责人-m7")
                mp7.evaluate("() => { PEOPLE_MODE='wall'; render(); }")
                mp7.wait_for_selector("#app .pw-card", state="attached", timeout=10000)
                ovf_wall = mp7.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
                two_cols = mp7.evaluate("() => { const c = document.querySelectorAll('#app .pw-card'); if (c.length < 2) return false; return Math.abs(c[0].getBoundingClientRect().top - c[1].getBoundingClientRect().top) < 2; }")
                w_id = mp7.evaluate("() => DATA.members.find(m => m.name === '王五').id")
                mp7.locator(f'.pw-card[data-people-card="{w_id}"] .pw-bodybtn').tap()
                mp7.wait_for_function("(id) => { const m=document.getElementById('mMember'); return m && m.classList.contains('on') && m.getAttribute('data-focus-mid') === String(id); }", arg=w_id, timeout=10000)
                panel_visible = mp7.locator("#mMember").is_visible()
                mp7.locator("#mMember").screenshot(path=str(ART / "mob07-wall-panel.png"))
                mp7.locator("#mMember .close").tap()
                mp7.wait_for_function("() => !document.getElementById('mMember').classList.contains('on')", timeout=10000)
                # ↑置顶触屏可点
                mp7.evaluate("() => window.scrollTo(0, 0)")
                mp7.wait_for_timeout(200)
                mp7.locator(f'.pw-card[data-people-card="{w_id}"] .pw-pin').tap()
                pin_first_m = mp7.locator("#app .pw-card").first.get_attribute("data-people-card")
                # 切全明细视图手机端无溢出再切回
                mp7.evaluate("() => setPeopleLayout('full')")
                mp7.wait_for_timeout(250)
                ovf_full = mp7.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
                mp7.evaluate("() => setPeopleLayout('wall')")
                mp7.wait_for_timeout(250)
                shot(mp7, "mob07-wall-mobile.png")
                mctx7.close()
                okM7 = (not ovf_wall and two_cols and panel_visible and int(pin_first_m or 0) == int(w_id) and not ovf_full)
                record("MOB-07", "390触屏卡墙无溢出、点卡下钻明细、↑置顶触屏可用、全明细切换无溢出", okM7,
                       f"ovf={ovf_wall}/{ovf_full} panel={panel_visible} pinFirst={pin_first_m}", "high")
            except Exception as e:  # noqa: BLE001
                import traceback; traceback.print_exc()
                record("MOB-07", "手机端紧凑卡墙", False, f"{type(e).__name__}: {str(e)[:400]}", "high")

            # UI-47：卡墙重排 FLIP 动效（拖拽落位/置顶有真实位移过渡；减少动态偏好下跳过动画）
            try:
                bt47 = api_login(BASE, "负责人", "boss-code")
                ctx47 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="no-preference")
                p47 = ctx47.new_page(); attach(p47, "pw-flip")
                p47.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                p47.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(p47, "负责人", "boss-code")
                wait_app(p47, "负责人视图")
                close_setup_if_open(p47, "负责人-47")
                p47.evaluate("() => { PEOPLE_MODE='wall'; PEOPLE_SORT_MODE='manual'; PEOPLE_ORDER=[]; render(); }")
                p47.wait_for_selector("#app .pw-card", state="attached", timeout=10000)
                ids47 = p47.evaluate("() => [...document.querySelectorAll('#app .pw-card')].map(c => +c.getAttribute('data-people-card'))")
                src47, tgt47 = ids47[0], ids47[2]
                p47.drag_and_drop(f'[data-pdrag="{src47}"]', f'.pw-card[data-people-card="{tgt47}"]')
                p47.wait_for_selector("#app .pw-card.pw-flip", state="attached", timeout=2000)
                motion = p47.evaluate("() => { const el=document.querySelector('.pw-card.pw-flip'); return el ? getComputedStyle(el).transform : 'none'; }")
                has_matrix = motion.startswith("matrix")
                p47.wait_for_function("() => !document.querySelector('#app .pw-card.pw-flip')", timeout=3000)
                order47 = p47.evaluate("() => JSON.parse(localStorage.getItem('wb_people_order')||'[]')")
                landed = order47[0] == tgt47 or src47 in order47[:3]
                p47.wait_for_timeout(150)
                p47.locator(f'.pw-card[data-people-card="{ids47[3]}"] .pw-pin').click()
                pin_flips = p47.wait_for_selector("#app .pw-card.pw-flip", state="attached", timeout=2000) is not None
                ctx47.close()

                rctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                rp = rctx.new_page(); attach(rp, "pw-noflip")
                rp.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                rp.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(rp, "负责人", "boss-code")
                wait_app(rp, "负责人视图")
                close_setup_if_open(rp, "负责人-r47")
                rp.evaluate("() => { PEOPLE_MODE='wall'; PEOPLE_SORT_MODE='manual'; render(); }")
                rp.locator("button", has_text="按工作压力").first.click()
                rp.wait_for_timeout(120)
                no_anim_when_reduce = rp.locator("#app .pw-card.pw-flip").count() == 0
                rctx.close()
                ok47 = has_matrix and landed and pin_flips and no_anim_when_reduce
                record("UI-47", "卡墙拖拽落位与置顶有 FLIP 位移过渡（computed transform=matrix）且动画后清理；减少动态偏好时跳过动画", ok47,
                       f"matrix={motion[:28]!r} landed={landed} pinFlip={pin_flips} reduceSkip={no_anim_when_reduce}", "medium")
            except Exception as e:  # noqa: BLE001
                import traceback; traceback.print_exc()
                record("UI-47", "卡墙重排 FLIP 动效", False, f"{type(e).__name__}: {str(e)[:400]}", "medium")

            # UI-48：视图切换动效——页签滑动指示器跟随 + #app viewIn 入场 + 手机端药丸对齐 + 减少动态偏好下全部关闭
            try:
                ctx48 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="no-preference")
                p48 = ctx48.new_page(); attach(p48, "view-anim")
                p48.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                p48.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(p48, "负责人", "boss-code")
                wait_app(p48, "负责人视图")
                close_setup_if_open(p48, "负责人-48")
                # 1440 宽屏下顶部 .segmented 隐藏，实际可见的是左侧栏 .railnav 切换条
                ind_state = p48.evaluate("""() => { const i=document.querySelector('#railnav > .seg-ind'); if(!i) return null;
                    const a=document.querySelector('#railnav .rn.on').getBoundingClientRect(), r=i.getBoundingClientRect();
                    return { show:i.classList.contains('show'), alignX:Math.abs(r.left-a.left)<2, alignW:Math.abs(r.width-a.width)<2, dur:getComputedStyle(i).transitionDuration }; }""")
                before_t = p48.evaluate("() => getComputedStyle(document.querySelector('#railnav > .seg-ind')).transform")
                click_view(p48, "board")
                anim_running = p48.evaluate("() => { const a=document.getElementById('app'); return { cls:a.classList.contains('anim-in'), name:getComputedStyle(a).animationName }; }")
                p48.wait_for_timeout(450)
                after_state = p48.evaluate("""() => { const i=document.querySelector('#railnav > .seg-ind');
                    const a=document.querySelector('#railnav .rn.on').getBoundingClientRect(), r=i.getBoundingClientRect();
                    return { alignX:Math.abs(r.left-a.left)<2, alignW:Math.abs(r.width-a.width)<2, t:getComputedStyle(i).transform }; }""")
                click_view(p48, "people")
                p48.wait_for_timeout(450)
                back_ok = p48.evaluate("() => { const i=document.querySelector('#railnav > .seg-ind'); const a=document.querySelector('#railnav .rn.on').getBoundingClientRect(), r=i.getBoundingClientRect(); return Math.abs(r.left-a.left)<2; }")
                ctx48.close()

                mctx8 = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, locale="zh-CN", reduced_motion="no-preference")
                mp8 = mctx8.new_page(); attach(mp8, "view-anim-m")
                mp8.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                mp8.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(mp8, "负责人", "boss-code")
                wait_app(mp8, "负责人视图")
                close_setup_if_open(mp8, "负责人-m8")
                mp8.wait_for_timeout(300)
                mp8.locator("#bottomnav .bn", has_text="看板").tap()
                mp8.wait_for_timeout(500)
                mob = mp8.evaluate("""() => { const w=document.getElementById('bottomnav'); const i=w.querySelector(':scope > .seg-ind'); const a=w.querySelector('.bn.on');
                    if(!i||!a) return { ok:false }; const ir=i.getBoundingClientRect(), ar=a.getBoundingClientRect();
                    return { ok:true, alignX:Math.abs(ir.left-ar.left)<2, alignW:Math.abs(ir.width-ar.width)<2,
                             bnBg:getComputedStyle(a).backgroundColor, ovf:document.documentElement.scrollWidth>window.innerWidth }; }""")
                mp8.screenshot(path=str(ART / "ui48-mobile-pill.png"))
                mctx8.close()

                rctx8 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", reduced_motion="reduce")
                rp8 = rctx8.new_page(); attach(rp8, "view-anim-r")
                rp8.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                rp8.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(rp8, "负责人", "boss-code")
                wait_app(rp8, "负责人视图")
                close_setup_if_open(rp8, "负责人-r8")
                click_view(rp8, "board")
                rp8.wait_for_timeout(200)
                reduce_ok = rp8.evaluate("""() => { const i=document.querySelector('#railnav > .seg-ind'); const a=document.getElementById('app');
                    const cs=getComputedStyle(i), an=getComputedStyle(a).animationName;
                    const ar=document.querySelector('#railnav .rn.on').getBoundingClientRect(), r=i.getBoundingClientRect();
                    return (cs.transitionDuration==='0s'||cs.transitionDuration==='0.000s') && (an==='none') && Math.abs(r.left-ar.left)<2; }""")
                rctx8.close()

                ok48 = (ind_state and ind_state["show"] and ind_state["alignX"] and ind_state["alignW"] and "0.34s" in ind_state["dur"]
                        and anim_running["cls"] and anim_running["name"] == "viewIn"
                        and after_state["alignX"] and after_state["alignW"] and after_state["t"] != before_t and back_ok
                        and mob.get("ok") and mob["alignX"] and mob["alignW"] and mob["bnBg"] in ("rgba(0, 0, 0, 0)", "transparent") and not mob["ovf"]
                        and reduce_ok)
                record("UI-48", "视图切换动效：页签滑动指示器对齐跟随 + viewIn 入场动画 + 手机底部药丸滑动 + 减少动态偏好下瞬时到位且无动画", ok48,
                       f"init={ind_state} anim={anim_running} moved={after_state['t']!=before_t} back={back_ok} mob={mob} reduce={reduce_ok}", "medium")
            except Exception as e:  # noqa: BLE001
                import traceback; traceback.print_exc()
                record("UI-48", "视图切换动效", False, f"{type(e).__name__}: {str(e)[:400]}", "medium")

            # UI-49：V1.12 日期展示与状态口径（普通/已完成/无日期节点与任务、人员卡真实状态、时区、相关筛选文案、新节点预填）
            ui49_ids = []
            try:
                bt49 = api_login(BASE, "负责人", "boss-code")
                wt49 = api_login(BASE, "王五", "wangwu-code")
                day49 = datetime.now(timezone(timedelta(hours=8))).date()
                d10 = (day49 + timedelta(days=10)).isoformat()
                d0 = day49.isoformat()
                dp3 = (day49 - timedelta(days=3)).isoformat()
                dp2 = (day49 - timedelta(days=2)).isoformat()

                def mk49(title, body):
                    payload = dict({"title": title}, **body)
                    st, js = api(BASE, "/api/task/add", payload, token=bt49)
                    tid = js.get("task_id") if isinstance(js, dict) else None
                    if tid:
                        ui49_ids.append(tid)
                    return st, tid

                _, idA = mk49("日期展示_远期任务", {"owners": [4], "due_date": d10, "nodes": [
                    {"name": "远期显式节点", "member_id": 4, "due_date": d10},
                    {"name": "未填日期节点", "member_id": 4}]})
                _, idB = mk49("日期展示_已完成", {"owners": [2], "due_date": dp3, "nodes": [
                    {"name": "已完成节点", "member_id": 2, "due_date": dp3}]})
                boot49 = api(BASE, "/api/bootstrap", None, token=bt49)[1]
                nodeB49 = next((n for t in boot49.get("tasks", []) if t.get("id") == idB for n in t.get("nodes", [])), {})
                api(BASE, "/api/node/toggle", {"id": nodeB49.get("id"), "done": True}, token=bt49)
                _, idC = mk49("日期展示_完结审核中", {"owners": [4], "collaborators": [3], "due_date": dp2, "nodes": [
                    {"name": "收尾逾期节点", "member_id": 4, "due_date": dp2}]})
                api(BASE, "/api/task/status", {"id": idC, "status": "done"}, token=wt49)
                _, idP = mk49("日期展示_今天任务", {"owners": [5], "due_date": d0, "nodes": [
                    {"name": "今日节点", "member_id": 5, "due_date": d0}]})
                _, idQ = mk49("日期展示_进行中任务", {"owners": [5], "due_date": d10, "nodes": [
                    {"name": "进行节点", "member_id": 5, "due_date": d10}]})
                api(BASE, "/api/task/status", {"id": idQ, "status": "doing"}, token=bt49)
                _, idE = mk49("日期展示_无截止任务", {"owners": [5], "nodes": [
                    {"name": "无期节点", "member_id": 5}]})
                boot49b = api(BASE, "/api/bootstrap", None, token=bt49)[1]
                tmap49 = {t["id"]: t for t in boot49b.get("tasks", [])}
                tree_ok = (all(tmap49.get(x) for x in (idA, idB, idC, idP, idQ, idE))
                           and tmap49[idB]["status"] == "done"
                           and any(n["id"] == nodeB49.get("id") and n["done"] for n in tmap49[idB]["nodes"])
                           and bool(tmap49[idC].get("closing"))
                           and tmap49[idQ]["status"] == "doing")

                c49 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai",
                                          accept_downloads=True, reduced_motion="reduce")
                p49 = c49.new_page(); attach(p49, "v112-date-desktop")
                p49.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                p49.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(p49, "负责人", "boss-code")
                wait_app(p49, "负责人视图")
                close_setup_if_open(p49, "负责人-49")
                p49.wait_for_timeout(250)

                label_ok = p49.evaluate("""() => { const o=document.getElementById('fOwner');
                    return !!o && [...o.options].some(x=>x.textContent==='全部相关人员') && ![...o.options].some(x=>x.textContent==='全部负责人'); }""")
                tz_ok = p49.evaluate("""() => localDate('2026-12-24T17:30:00Z')==='2026-12-25' && localDateTime('2026-12-24T17:30:00Z')==='2026-12-25 01:30'""")

                click_view(p49, "board")
                p49.wait_for_selector('#app .task[data-task="%s"]' % idA, timeout=10000)
                p49.locator('.colhd[data-col="done"]').click()
                p49.wait_for_timeout(320)
                for tid in (idA, idB, idC, idE):
                    wrap_cls = p49.evaluate("""(tid) => { const t=document.querySelector('#app .task[data-task="'+tid+'"]'); return t?(t.querySelector('.nodes-wrap')||{}).className||'':''; }""", tid)
                    if "collapsed" in wrap_cls:
                        p49.locator('.foldbtn[data-node-task="%s"]' % tid).first.click()
                        p49.wait_for_timeout(120)
                board49 = p49.evaluate("""(ids) => {
                    const grab = id => { const task=document.querySelector('#app .task[data-task="'+id+'"]'); if(!task) return null;
                        const meta=task.querySelector('.task-meta');
                        return {
                            meta: meta?meta.innerText.replace(/\\s+/g,' ').trim():'',
                            due: meta&&meta.querySelector('.tm-due')?meta.querySelector('.tm-due').innerText.trim():'',
                            done: meta&&meta.querySelector('.tm-done')?meta.querySelector('.tm-done').innerText.trim():'',
                            nodes: [...task.querySelectorAll('.node')].map(n=>({
                                name:((n.querySelector('.node-name')||{}).textContent||'').trim(),
                                date:((n.querySelector('.node-date')||{}).textContent||'').trim(),
                                doneAt:((n.querySelector('.node-done-at')||{}).textContent||'').trim(),
                                pills:[...n.querySelectorAll('.pill')].map(x=>x.textContent.trim())
                            }))
                        };
                    };
                    return {A:grab(ids.A), B:grab(ids.B), C:grab(ids.C), E:grab(ids.E)};
                }""", {"A": idA, "B": idB, "C": idC, "E": idE})
                B49, C49, A49, E49 = board49["B"], board49["C"], board49["A"], board49["E"]
                board_ok = (bool(A49) and bool(B49) and bool(C49) and bool(E49)
                            and A49["due"] == f"截止 {d10}" and not A49["done"]
                            and any(n["name"] == "远期显式节点" and n["date"] == f"截止 {d10}" and not n["pills"] for n in A49["nodes"])
                            and any(n["name"] == "未填日期节点" and n["date"] == "未设截止" for n in A49["nodes"])
                            and B49["due"] == f"截止 {dp3}" and B49["done"].startswith("完成于 ")
                            and any(n["name"] == "已完成节点" and n["date"] == f"截止 {dp3}" and n["doneAt"].startswith("完成 ") and not n["pills"] for n in B49["nodes"])
                            and C49["due"] == f"截止 {dp2}" and any(n["name"] == "收尾逾期节点" and n["date"] == f"截止 {dp2}" and not n["pills"] for n in C49["nodes"])
                            and E49["due"] == "未设截止" and any(n["name"] == "无期节点" and n["date"] == "未设截止" for n in E49["nodes"]))

                # 详情弹窗：节点日期与「未设截止」、创建于按本地时区
                p49.locator('#app .task[data-task="%s"] .tt.clkrow' % idA).click()
                p49.wait_for_selector("#mDetail.on", timeout=10000)
                p49.wait_for_timeout(200)
                detail49 = p49.evaluate("""() => { const box=document.querySelector('#mDetail');
                    return { dates:[...box.querySelectorAll('.node .node-date')].map(x=>x.textContent.trim()),
                             pills:[...box.querySelectorAll('.node .pill')].map(x=>x.textContent.trim()),
                             cells:Object.fromEntries([...box.querySelectorAll('.dgrid > div')].map(d=>[d.querySelector('span').textContent.trim(), d.querySelector('b').textContent.trim()])) }; }""")
                detail_ok = (f"截止 {d10}" in detail49["dates"] and "未设截止" in detail49["dates"]
                             and detail49["pills"] == [] and detail49["cells"].get("截止日期", "").split("（")[0] == d10)
                p49.evaluate("""(id) => { const t=DATA.tasks.find(x=>x.id===id); t.__origCreated=t.created_at; t.created_at='2026-12-24T17:30:00Z'; openDetail(id); }""", idA)
                p49.wait_for_timeout(260)
                created_text = p49.evaluate("""() => { const d=[...document.querySelectorAll('#mDetail .dgrid > div')].find(x=>x.querySelector('span').textContent.trim()==='创建于'); return d?d.querySelector('b').textContent.trim():''; }""")
                p49.evaluate("""(id) => { const t=DATA.tasks.find(x=>x.id===id); if(t&&t.__origCreated){ t.created_at=t.__origCreated; delete t.__origCreated; } closeBox('mDetail'); }""", idA)
                p49.wait_for_timeout(260)
                created_ok = created_text == "2026-12-25"

                # CSV 导出「创建」列同样按本地时区
                csv_ok = False
                try:
                    with p49.expect_download(timeout=15000) as dl49:
                        p49.evaluate("""(id) => { const t=DATA.tasks.find(x=>x.id===id); const o=t.created_at; t.created_at='2026-12-24T17:30:00Z'; try { exportCSV(); } finally { t.created_at=o; } }""", idA)
                    dl49_path = dl49.value.path()
                    rows49 = list(csv.reader(io.StringIO(Path(dl49_path).read_text(encoding="utf-8-sig"))))
                    rowA49 = next((r for r in rows49 if len(r) > 5 and r[1] == "日期展示_远期任务"), None)
                    csv_ok = rowA49 is not None and rowA49[-1] == "2026-12-25"
                except Exception as e:  # noqa: BLE001
                    csv_ok = False
                    created_text += f" csv_err={type(e).__name__}:{str(e)[:100]}"

                # 人员视图 · 紧凑卡墙：真实状态胶囊 + 截止日期（含相对胶囊）；closing 任务逾期不计入个人卡
                click_view(p49, "people")
                p49.wait_for_selector('#app .pw-card[data-people-card="4"]', timeout=10000)
                p49.wait_for_timeout(150)
                wall49 = p49.evaluate("""() => {
                    const grab = id => { const c=document.querySelector('#app .pw-card[data-people-card="'+id+'"]'); if(!c) return null;
                        const stats={}; c.querySelectorAll('.pw-stats > div').forEach(d=>stats[d.querySelector('span').textContent.trim()]=d.querySelector('b').textContent.trim());
                        return { stats, urg:[...c.querySelectorAll('.pw-urg')].map(u=>({
                            pill:(u.querySelector('.pill')||{}).textContent||'', title:(u.querySelector('.pw-urg-title')||{}).textContent||'',
                            due:(u.querySelector('.pw-urg-due')||{}).textContent||'', tag:(u.querySelector('.pw-urg-tag')||{}).textContent||'' })) };
                    };
                    return {w:grab(4), z:grab(5)};
                }""")
                W49, Z49 = wall49["w"], wall49["z"]
                wall_ok = bool(W49) and bool(Z49) and W49["stats"].get("逾期") == "0"
                if wall_ok:
                    w_by = {u["title"]: u for u in W49["urg"]}
                    z_by = {u["title"]: u for u in Z49["urg"]}
                    wall_ok = (w_by.get("日期展示_完结审核中", {}).get("pill") == "待开始"
                               and w_by["日期展示_完结审核中"]["due"] == f"截止 {dp2}" and not w_by["日期展示_完结审核中"]["tag"]
                               and w_by.get("日期展示_远期任务", {}).get("pill") == "待开始"
                               and w_by["日期展示_远期任务"]["due"] == f"截止 {d10}" and not w_by["日期展示_远期任务"]["tag"]
                               and z_by.get("日期展示_今天任务", {}).get("pill") == "待开始"
                               and z_by["日期展示_今天任务"]["due"] == f"截止 {d0}" and z_by["日期展示_今天任务"]["tag"] == "今天"
                               and z_by.get("日期展示_进行中任务", {}).get("pill") == "进行中"
                               and z_by["日期展示_进行中任务"]["due"] == f"截止 {d10}" and not z_by["日期展示_进行中任务"]["tag"])

                # 推进到待验收后人员视图状态同步，全明细卡补真实状态
                api(BASE, "/api/task/status", {"id": idQ, "status": "review"}, token=bt49)
                p49.evaluate("() => load(true)")
                p49.wait_for_function("(id) => { const t=DATA.tasks.find(x=>x.id===id); return t && t.status==='review'; }", arg=idQ, timeout=10000)
                p49.wait_for_selector('#app .pw-card[data-people-card="5"]', timeout=10000)
                p49.wait_for_timeout(150)
                q_pill = p49.evaluate("""() => { const c=document.querySelector('#app .pw-card[data-people-card="5"]'); if(!c) return '';
                    const u=[...c.querySelectorAll('.pw-urg')].find(x=>(x.querySelector('.pw-urg-title')||{}).textContent==='日期展示_进行中任务'); return u?(u.querySelector('.pill')||{}).textContent:''; }""")
                p49.locator("#app .pw-seg button", has_text="全明细视图").click()
                p49.wait_for_selector('#app [data-people-full="5"]', timeout=10000)
                full49 = p49.evaluate("""(ids) => {
                    const grab=(mid,tid)=>{ const card=document.querySelector('#app [data-people-full="'+mid+'"]'); if(!card) return null;
                        const task=card.querySelector('.task[data-task="'+tid+'"]'); if(!task) return null;
                        return { pills:[...task.querySelectorAll('.tt-tags .pill')].map(x=>x.textContent.trim()),
                                 due:(task.querySelector('.task-meta .tm-due')||{}).textContent||'',
                                 nodes:[...task.querySelectorAll('.node .node-date')].map(x=>x.textContent.trim()) }; };
                    return {Q:grab(5,ids.Q), P:grab(5,ids.P), C:grab(4,ids.C), A:grab(4,ids.A), E:grab(5,ids.E)};
                }""", {"Q": idQ, "P": idP, "C": idC, "A": idA, "E": idE})
                full_ok = (q_pill == "待验收"
                           and bool(full49["Q"]) and "待验收" in full49["Q"]["pills"] and full49["Q"]["due"] == f"截止 {d10}"
                           and bool(full49["P"]) and "待开始" in full49["P"]["pills"] and full49["P"]["due"] == f"截止 {d0}"
                           and f"截止 {d0}" in full49["P"]["nodes"]
                           and bool(full49["C"]) and "待开始" in full49["C"]["pills"] and full49["C"]["due"] == f"截止 {dp2}"
                           and bool(full49["A"]) and "待开始" in full49["A"]["pills"] and full49["A"]["due"] == f"截止 {d10}"
                           and bool(full49["E"]) and full49["E"]["due"] == "未设截止" and "未设截止" in full49["E"]["nodes"])

                # 管理页 meta：普通/已完成日期与「未设截止」统一
                click_view(p49, "admin")
                p49.wait_for_selector('#app .atask[data-task="%s"]' % idA, timeout=10000)
                p49.locator("#btnAdminDone").click()
                p49.wait_for_selector('#app .atask[data-task="%s"]' % idB, timeout=10000)
                admin49 = p49.evaluate("""(ids) => { const get=id=>{const c=document.querySelector('#app .atask[data-task="'+id+'"]');return c?(c.querySelector('.a-meta')||{}).innerText.replace(/\\s+/g,' ').trim():''};
                    return {A:get(ids.A), B:get(ids.B), E:get(ids.E)}; }""", {"A": idA, "B": idB, "E": idE})
                admin_ok = (f"截止 {d10}" in admin49["A"] and f"截止 {dp3}" in admin49["B"] and "完成 " in admin49["B"] and "未设截止" in admin49["E"])

                # 发起任务新增节点：前端预填当前任务截止日（可见、可改、可清空）
                p49.evaluate("() => openTask()")
                p49.wait_for_selector("#mTask.on", timeout=8000)
                p49.wait_for_timeout(150)
                p49.locator('#mTask button[onclick="addNode()"]').click()
                p49.wait_for_timeout(100)
                pre1 = p49.evaluate("""() => { const d=document.getElementById('t_due').value; const r=[...document.querySelectorAll('#tNodes .nrow')].pop(); return {d, nd:r?r.querySelector('.ndue').value:''}; }""")
                p49.locator("#t_due").fill(d10)
                p49.locator('#mTask button[onclick="addNode()"]').click()
                p49.wait_for_timeout(100)
                pre2 = p49.evaluate("""() => { const d=document.getElementById('t_due').value; const r=[...document.querySelectorAll('#tNodes .nrow')].pop(); return {d, nd:r?r.querySelector('.ndue').value:''}; }""")
                prefill_ok = bool(pre1["d"]) and pre1["nd"] == pre1["d"] and pre2["nd"] == d10
                p49.evaluate("() => closeBox('mTask')")
                p49.wait_for_timeout(220)

                ok49 = tree_ok and label_ok and tz_ok and board_ok and detail_ok and created_ok and csv_ok and wall_ok and full_ok and admin_ok and prefill_ok
                record("UI-49", "日期展示统一：节点/任务普通与已完成日期、未设截止、详情与CSV本地日期、人员卡真实状态与closing逾期口径、筛选文案、新节点预填",
                       ok49, f"tree={tree_ok} label={label_ok} tz={tz_ok} board={board_ok} detail={detail_ok} created={created_ok}({created_text}) csv={csv_ok} wall={wall_ok} full={full_ok} admin={admin_ok} prefill={prefill_ok}({pre1},{pre2}) B={B49} C={C49} A={A49} E={E49} wall49={wall49} full49={full49} admin49={admin49}", "high")
                c49.close()
            except Exception as e:  # noqa: BLE001
                import traceback; traceback.print_exc()
                record("UI-49", "日期展示统一与状态/时区口径", False, f"{type(e).__name__}: {str(e)[:400]}", "high")
            finally:
                try:
                    bt49c = api_login(BASE, "负责人", "boss-code")
                    for tid in ui49_ids:
                        api(BASE, "/api/task/delete", {"id": tid}, token=bt49c)
                except Exception:
                    pass

            # UI-50：详情内调整优先级 / 推进状态后保持滚动位置与焦点（390/360 真触屏）
            id50 = None
            try:
                bt50 = api_login(BASE, "负责人", "boss-code")
                day50 = datetime.now(timezone(timedelta(hours=8))).date()
                d10b = (day50 + timedelta(days=10)).isoformat()
                nodes50 = [{"name": f"日期核对节点{i:02d}", "member_id": 1, "due_date": d10b if i % 2 == 0 else None} for i in range(1, 19)]
                st50, js50 = api(BASE, "/api/task/add", {"title": "日期展示_状态保持测试", "owners": [1], "due_date": d10b,
                                                         "description": "用于移动端详情滚动与焦点保持的门禁任务。", "nodes": nodes50}, token=bt50)
                id50 = js50.get("task_id") if isinstance(js50, dict) else None
                ok50 = bool(id50)
                det50 = ""
                for mw in (390, 360):
                    c50 = browser.new_context(viewport={"width": mw, "height": 844}, is_mobile=True, has_touch=True,
                                              locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                    p50 = c50.new_page(); attach(p50, f"v112-detail-{mw}")
                    p50.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                    p50.wait_for_selector("#login", state="visible", timeout=30000)
                    login_ui(p50, "负责人", "boss-code")
                    wait_app(p50, "负责人视图")
                    close_setup_if_open(p50, f"负责人-50-{mw}")
                    p50.evaluate("(id) => openDetail(id)", id50)
                    p50.wait_for_selector("#mDetail.on", timeout=10000)
                    p50.wait_for_timeout(300)
                    b_pri = p50.evaluate("""(id) => { const b=document.querySelector('#mDetail .box-bd');
                        const before={scrollable:b.scrollHeight>b.clientHeight+120, max:Math.round(b.scrollHeight-b.clientHeight)};
                        b.scrollTop=Math.min(260, Math.max(120, b.scrollHeight-b.clientHeight-40));
                        before.st=Math.round(b.scrollTop); before.pri=(DATA.tasks.find(x=>x.id===id)||{}).priority||'中';
                        window.__qa50scrollable=before.scrollable; return before; }""", id50)
                    target_pri = "低" if b_pri["pri"] == "高" else "高"
                    p50.evaluate("(pri) => document.querySelector('#mDetail .pri-opt[data-pri=\"'+pri+'\"]').click()", target_pri)
                    p50.wait_for_function("([id,pri]) => { const t=DATA.tasks.find(x=>x.id===id); const btn=document.querySelector('#mDetail .pri-opt[data-pri=\"'+pri+'\"]'); return t && t.priority===pri && !PRIORITY_BUSY && btn && btn.getAttribute('aria-pressed')==='true' && document.activeElement===btn; }", arg=[id50, target_pri], timeout=12000)
                    a_pri = p50.evaluate("""() => { const b=document.querySelector('#mDetail .box-bd'); const a=document.activeElement;
                        return {st:Math.round(b.scrollTop), focusPri:!!(a&&a.classList&&a.classList.contains('pri-opt')), pri:a&&a.dataset?a.dataset.pri:null, txt:a?a.textContent.trim():''}; }""")
                    pri_ok = bool(b_pri["scrollable"]) and abs(a_pri["st"] - b_pri["st"]) <= 4 and a_pri["focusPri"] and a_pri["pri"] == target_pri

                    b_adv = p50.evaluate("""() => { const b=document.querySelector('#mDetail .box-bd');
                        b.scrollTop=Math.min(220, Math.max(100, b.scrollHeight-b.clientHeight-50));
                        return {st:Math.round(b.scrollTop), status:(DATA.tasks.find(x=>x.id===%d)||{}).status}; }""" % id50)
                    p50.evaluate("() => document.querySelector('#mDetail .box-ft button.pri').click()")
                    p50.wait_for_function("(id) => { const t=DATA.tasks.find(x=>x.id===id); const b=document.querySelector('#mDetail .box-ft button.pri'); return t && t.status==='doing' && b && document.activeElement===b; }", arg=id50, timeout=12000)
                    a_adv = p50.evaluate("""() => { const b=document.querySelector('#mDetail .box-bd'); const a=document.activeElement;
                        return {st:Math.round(b.scrollTop), focusPri:!!(a&&a.classList&&a.classList.contains('pri')), txt:a?a.textContent.trim():''}; }""")
                    adv_ok = b_adv["status"] == "todo" and abs(a_adv["st"] - b_adv["st"]) <= 4 and a_adv["focusPri"] and "待验收" in a_adv["txt"]
                    ok50 = ok50 and pri_ok and adv_ok
                    det50 += f" [{mw}] pri={b_pri}->{a_pri} ok={pri_ok}; adv={b_adv}->{a_adv} ok={adv_ok};"
                    c50.close()
                    # 重新建一个 todo 任务给下一档宽度复用前无需重置（350 仅跑一次；360 前把状态改回 todo）
                    if mw == 390:
                        api(BASE, "/api/task/status", {"id": id50, "status": "todo"}, token=bt50)
                record("UI-50", "手机详情弹窗内调整优先级 / 推进状态后滚动位置保持、焦点回到对应按钮（不跳顶）", ok50, det50, "high")
            except Exception as e:  # noqa: BLE001
                import traceback; traceback.print_exc()
                record("UI-50", "手机详情弹窗调整优先级/推进状态后滚动与焦点保持", False, f"{type(e).__name__}: {str(e)[:400]}", "high")
            finally:
                try:
                    if id50:
                        api(BASE, "/api/task/delete", {"id": id50}, token=api_login(BASE, "负责人", "boss-code"))
                except Exception:
                    pass

            # MOB-08~13：V1.11 手机几何与交互门禁（360/390 两档、真触屏、no-preference 动效）
            try:
                for mw in (390, 360):
                    vctx = browser.new_context(viewport={"width": mw, "height": 844}, is_mobile=True, has_touch=True,
                                               locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="no-preference")
                    vp = vctx.new_page(); attach(vp, f"v111-{mw}")
                    vp.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                    vp.wait_for_selector("#login", state="visible", timeout=30000)
                    login_ui(vp, "负责人", "boss-code")
                    wait_app(vp, "负责人视图")
                    close_setup_if_open(vp, f"负责人-v111-{mw}")
                    vp.wait_for_timeout(350)

                    # MOB-08：首屏主入口（＋发起）不滚动就在屏内且无横向溢出
                    entry = vp.evaluate("""() => {
                      const b=document.getElementById('btnTask'), r=b.getBoundingClientRect();
                      return {left:+r.left.toFixed(1),right:+r.right.toFixed(1),w:+r.width.toFixed(1),h:+r.height.toFixed(1),
                              vis:b.getClientRects().length>0,ovf:document.documentElement.scrollWidth>window.innerWidth+1,
                              hdH:+document.getElementById('hd').getBoundingClientRect().height.toFixed(1)};
                    }""")
                    record(f"MOB-08-{mw}", f"{mw}px 首屏「＋发起」主入口完整在屏内、不靠横向滚动",
                           entry["vis"] and entry["left"] >= 0 and entry["right"] <= mw + 1 and not entry["ovf"],
                           f"entry={entry}", "high")

                    # MOB-09：管理页任务卡按钮竖排、文字单行、标题列 ≥200px
                    vp.locator("#bottomnav .bn[data-v='admin']").tap()
                    vp.wait_for_selector("#app .atask[data-task]", timeout=10000)
                    vp.wait_for_timeout(250)
                    card = vp.evaluate("""() => {
                      const c=document.querySelector('#app .atask[data-task]'), main=c.querySelector('.a-main'), title=c.querySelector('.a-title');
                      const bs=[...c.querySelectorAll('.a-ops button')].map(b=>{const r=b.getBoundingClientRect();return {x:+r.x.toFixed(1),y:+r.y.toFixed(1),w:+r.width.toFixed(1),h:+r.height.toFixed(1),th:+b.scrollHeight.toFixed(1)}});
                      const sec=document.querySelector('#app .sec'), sr=sec.getBoundingClientRect();
                      return {mainW:+main.getBoundingClientRect().width.toFixed(1),titleH:+title.getBoundingClientRect().height.toFixed(1),btns:bs,secH:+sr.height.toFixed(1),ovf:document.documentElement.scrollWidth>window.innerWidth+1};
                    }""")
                    bs = card["btns"]
                    stacked = (len(bs) == 3 and bs[1]["y"] > bs[0]["y"] + bs[0]["h"] - 1
                               and bs[2]["y"] > bs[1]["y"] + bs[1]["h"] - 1
                               and max(abs(b["x"] - bs[0]["x"]) for b in bs) < 2)
                    single_line = all(b["h"] < 46 and b["h"] <= 44 for b in bs) and all(b["th"] <= 44 for b in bs)
                    record(f"MOB-09-{mw}", f"{mw}px 管理任务卡三按钮竖排、按钮内文字单行、标题列 ≥200px",
                           stacked and single_line and card["mainW"] >= 200 and card["titleH"] <= 60 and not card["ovf"],
                           f"card={card} stacked={stacked}", "high")

                    # MOB-10：点击热区 ≥40×40 与可见输入控件字号 ≥16px
                    vp.locator("#app .atask[data-task] .a-ops button").nth(1).tap()
                    vp.wait_for_selector("#mTask.on", timeout=10000)
                    vp.wait_for_timeout(250)
                    hot = vp.evaluate("""() => {
                      const sel='#hd .hdr-more,#hd .hdr-chip,#hd .hdr-cta,#app .a-ops button,#app .pinbtn,#app .foldbtn,#app .pw-pin,#app .pw-seg button,#mTask .close,#mTask .box-ft button,#bottomnav .bn';
                      const bad=[...document.querySelectorAll(sel)].filter(e=>e.getClientRects().length).map(e=>{const r=e.getBoundingClientRect();return {t:e.innerText.trim().slice(0,12),w:+r.width.toFixed(1),h:+r.height.toFixed(1)}}).filter(x=>x.w<40||x.h<40);
                      const small=[...document.querySelectorAll('#mTask input:not([type=hidden]):not([type=checkbox]):not([type=radio]),#mTask select,#mTask textarea,#q,.fsel')].filter(e=>e.getClientRects().length>0).map(e=>({id:e.id||e.className,fs:+parseFloat(getComputedStyle(e).fontSize).toFixed(1)})).filter(x=>x.fs<16);
                      return {bad,small,bodyOverflow:getComputedStyle(document.body).overflow};
                    }""")
                    record(f"MOB-10-{mw}", f"{mw}px 可点控件热区 ≥40×40、输入控件字号 ≥16px、弹窗锁背景滚动",
                           not hot["bad"] and not hot["small"] and hot["bodyOverflow"] == "hidden",
                           f"hot={hot}", "high")
                    # 遮罩点击关闭非脏表单
                    vp.mouse.click(4, 4)
                    vp.wait_for_function("() => !document.getElementById('mTask').classList.contains('on')", timeout=8000)

                    # MOB-11：详情弹窗滚到底勾选节点，scrollTop 保持且焦点不飞到「关闭」
                    vp.locator("#bottomnav .bn[data-v='board']").tap()
                    vp.wait_for_timeout(300)
                    vp.locator("#app .task .tt.clkrow").first.tap()
                    vp.wait_for_selector("#mDetail.on", timeout=10000)
                    vp.wait_for_timeout(300)
                    before = vp.evaluate("""() => {
                      const bd=document.querySelector('#mDetail .box-bd');
                      bd.scrollTop=Math.max(0,bd.scrollHeight-bd.clientHeight-40);
                      const cb=[...bd.querySelectorAll('input[type=checkbox]:not([disabled])')].pop();
                      if(cb)cb.dataset.gate='1';
                      return {st:bd.scrollTop,has:!!cb,node:cb?cb.getAttribute('data-node'):null};
                    }""")
                    if before["has"]:
                        vp.evaluate("() => { const c=document.querySelector('#mDetail input[data-gate]'); if(c){ c.focus({preventScroll:true}); c.click(); } }")
                        vp.wait_for_timeout(1200)
                    after = vp.evaluate("""() => {
                      const bd=document.querySelector('#mDetail .box-bd');
                      const a=document.activeElement;
                      return {st:bd?bd.scrollTop:null, focusNode:a&&a.dataset?a.dataset.node:null, closeFocus:!!(a&&a.classList&&a.classList.contains('close')), bodyOverflow:getComputedStyle(document.body).overflow};
                    }""")
                    record(f"MOB-11-{mw}", f"{mw}px 详情弹窗底部勾选节点后滚动位置与焦点保持、背景滚动锁定",
                           before["has"] and abs(after["st"] - before["st"]) <= 4 and str(after["focusNode"]) == str(before["node"]) and not after["closeFocus"] and after["bodyOverflow"] == "hidden",
                           f"before={before} after={after}", "high")
                    # 遮罩点击关闭详情（非脏表单）
                    vp.mouse.click(4, 4)
                    vp.wait_for_function("() => !document.getElementById('mDetail').classList.contains('on')", timeout=8000)

                    # MOB-12：Toast 与底部导航零重叠；滚到底最后一张卡完整露在导航上方
                    vp.evaluate("() => window.toast && toast('几何断言')")
                    vp.wait_for_timeout(150)
                    geo = vp.evaluate("""() => {
                      const q=s=>{const e=document.querySelector(s);if(!e)return null;const r=e.getBoundingClientRect();return {l:r.left,t:r.top,r:r.right,b:r.bottom,w:r.width,h:r.height}};
                      const nav=q('#bottomnav'), toast=q('#toasts .toast:not(.out)');
                      const inter=nav&&toast?Math.max(0,Math.min(nav.r,toast.r)-Math.max(nav.l,toast.l))*Math.max(0,Math.min(nav.b,toast.b)-Math.max(nav.t,toast.t)):0;
                      window.scrollTo(0,document.body.scrollHeight);
                      const cards=[...document.querySelectorAll('#app .task,#app .card,#app .atask')];
                      const last=cards.length?cards[cards.length-1].getBoundingClientRect().bottom:0;
                      return {nav,toast,inter:+inter.toFixed(1),lastBottom:+last.toFixed(1),navTop:nav?+nav.t.toFixed(1):null};
                    }""")
                    record(f"MOB-12-{mw}", f"{mw}px Toast 与底部导航无重叠、列表底部卡片完整露在导航上方",
                           geo["inter"] == 0 and geo["navTop"] is not None and geo["lastBottom"] <= geo["navTop"] + 1,
                           f"geo={geo}", "high")

                    # MOB-13：切视图无父子双层位移动画；reduce 下完全无动画
                    vp.locator("#bottomnav .bn[data-v='people']").tap()
                    vp.wait_for_timeout(300)
                    anim = vp.evaluate("""() => {
                      const app=getComputedStyle(document.getElementById('app'));
                      const kids=[...document.querySelectorAll('#app .pw-card,#app .grid .card,#app .atask,#app .task')];
                      return {name:app.animationName,dur:app.animationDuration,kidAnims:[...new Set(kids.map(k=>getComputedStyle(k).animationName))]};
                    }""")
                    vp.locator("#bottomnav .bn[data-v='board']").tap()
                    anim2 = vp.evaluate("""() => {
                      const app=getComputedStyle(document.getElementById('app'));
                      const kids=[...document.querySelectorAll('#app .card,#app .task')];
                      return {name:app.animationName,dur:app.animationDuration,kidAnims:[...new Set(kids.map(k=>getComputedStyle(k).animationName))]};
                    }""")
                    no_double = (anim["name"] == "viewIn" and float(anim["dur"].replace("s", "")) <= 0.21
                                 and all(x == "none" for x in anim["kidAnims"])
                                 and anim2["name"] == "viewIn" and all(x == "none" for x in anim2["kidAnims"]))
                    rctx13 = browser.new_context(viewport={"width": mw, "height": 844}, is_mobile=True, has_touch=True,
                                                 locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                    rp13 = rctx13.new_page(); attach(rp13, f"v111-reduce-{mw}")
                    rp13.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                    rp13.wait_for_selector("#login", state="visible", timeout=30000)
                    login_ui(rp13, "负责人", "boss-code")
                    wait_app(rp13, "负责人视图")
                    close_setup_if_open(rp13, f"负责人-r13-{mw}")
                    rp13.locator("#bottomnav .bn[data-v='board']").tap()
                    reduce_anim = rp13.evaluate("""() => ({app:getComputedStyle(document.getElementById('app')).animationName,
                        kids:[...new Set([...document.querySelectorAll('#app .card,#app .task')].map(k=>getComputedStyle(k).animationName))]})""")
                    rctx13.close()
                    record(f"MOB-13-{mw}", f"{mw}px 切视图只留一层轻量淡入、无子元素叠加位移动画，reduce 下完全无动画",
                           no_double and reduce_anim["app"] == "none" and all(x == "none" for x in reduce_anim["kids"]),
                           f"anim={anim} anim2={anim2} reduce={reduce_anim}", "medium")

                    # MOB-14：V1.13 弹层叠放顺序——成员卡片内点事项，详情必须盖在卡片之上（修复"点了没反应"）；
                    #        关闭详情后成员卡片仍在；顶栏审批入口手机端为纯文字标签（无孤立 emoji）
                    vp.locator("#bottomnav .bn[data-v='people']").tap()
                    vp.wait_for_timeout(300)
                    tapped = False
                    for _c in range(6):
                        cards = vp.locator("#app .pw-card .pw-bodybtn")
                        if _c >= cards.count():
                            break
                        cards.nth(_c).tap()
                        vp.wait_for_selector("#mMember.on", state="visible", timeout=8000)
                        vp.wait_for_timeout(250)
                        if vp.locator("#mMember .task .tt.clkrow").count() > 0:
                            tapped = True
                            break
                        vp.locator("#mMember .close").tap()
                        vp.wait_for_function("() => !document.getElementById('mMember').classList.contains('on')", timeout=8000)
                    stack_ok = False
                    stack_info = {"tapped": tapped}
                    if tapped:
                        vp.locator("#mMember .task .tt.clkrow").first.tap()
                        vp.wait_for_selector("#mDetail.on", state="visible", timeout=8000)
                        vp.wait_for_timeout(300)
                        stack_info = vp.evaluate("""() => {
                          const md=document.getElementById('mDetail'),mm=document.getElementById('mMember');
                          const zmd=+getComputedStyle(md).zIndex,zmm=+getComputedStyle(mm).zIndex;
                          const h=document.getElementById('detailTitle').getBoundingClientRect();
                          const hit=document.elementFromPoint(h.left+h.width/2,h.top+h.height/2);
                          const btn=document.getElementById('btnAppr');
                          const ls=btn?btn.querySelector('.lbl-s'):null;
                          return {zmd,zmm,front:!!hit&&!!(hit.closest&&hit.closest('#mDetail')),
                                  lbl:(ls?ls.textContent.trim():''),lblVis:!!(ls&&ls.getClientRects().length),
                                  emojiOnly:!!(ls&&/\\p{Extended_Pictographic}/u.test(ls.textContent))};
                        }""")
                        stack_ok = (stack_info["zmd"] > stack_info["zmm"] and stack_info["front"]
                                    and stack_info["lbl"] and not stack_info["emojiOnly"])
                        vp.keyboard.press("Escape")
                        vp.wait_for_function("() => !document.getElementById('mDetail').classList.contains('on')", timeout=8000)
                        mm_still = vp.evaluate("() => document.getElementById('mMember').classList.contains('on')")
                        stack_ok = stack_ok and mm_still
                        stack_info["mmAfterEsc"] = mm_still
                        vp.locator("#mMember .close").tap()
                        vp.wait_for_function("() => !document.getElementById('mMember').classList.contains('on')", timeout=8000)
                    record(f"MOB-14-{mw}", f"{mw}px 成员卡片内点事项详情盖在上层、Esc 只关详情；审批入口手机短标签为纯文字",
                           stack_ok, f"stack={stack_info}", "high")
                    vctx.close()
            except Exception as e:  # noqa: BLE001
                import traceback; traceback.print_exc()
                record("MOB-GATE", "V1.11 手机几何与交互门禁", False, f"{type(e).__name__}: {str(e)[:500]}", "high")

            # UI-51：V1.16 人员视图分段切换（紧凑卡墙↔全明细、我的顺序↔按工作压力）
            # 必须有滑动指示器 + 过渡动效，且桌面与手机同一套手感
            try:
                seg51 = {}
                for tag51, vw, vh, mob in (("desk", 1440, 900, False), ("mob", 390, 844, True)):
                    c51 = browser.new_context(viewport={"width": vw, "height": vh}, is_mobile=mob, has_touch=mob,
                                              locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="no-preference")
                    p51 = c51.new_page(); attach(p51, f"v115-seg-{tag51}")
                    p51.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                    p51.wait_for_selector("#login", state="visible", timeout=30000)
                    login_ui(p51, "负责人", "boss-code")
                    wait_app(p51, "负责人视图")
                    close_setup_if_open(p51, f"负责人-seg-{tag51}")
                    click_view(p51, "people")
                    p51.wait_for_timeout(400)
                    m51 = p51.evaluate("""() => {
                      const seg=document.querySelector('.pw-seg[aria-label="人员视图显示模式"]');
                      const sort=document.querySelector('.pw-seg[aria-label="成员顺序"]');
                      const pick=w=>{const ind=w?w.querySelector('.pw-ind'):null;const on=w?w.querySelector('button.on'):null;
                        return {has:!!ind,show:!!ind&&ind.classList.contains('show'),w:ind?+parseFloat(ind.style.width||0):0,
                                dur:ind?getComputedStyle(ind).transitionDuration:'',bg:on?getComputedStyle(on).backgroundColor:'',
                                label:on?on.textContent.trim():''}};
                      return {mode:pick(seg), sort:pick(sort)};
                    }""")
                    # 点「全明细视图」→ 整块重建 DOM，指示器应从旧位置滑过去、内容层淡入
                    p51.locator('.pw-seg[aria-label="人员视图显示模式"] button').filter(has_text="全明细视图").first.click()
                    p51.wait_for_timeout(80)
                    mid = p51.evaluate("""() => {
                      const app=document.getElementById('app');
                      const seg=document.querySelector('.pw-seg[aria-label="人员视图显示模式"]');
                      return {mode:PEOPLE_MODE, appAnim:getComputedStyle(app).animationName, ind:!!(seg&&seg.querySelector('.pw-ind'))};
                    }""")
                    p51.wait_for_timeout(450)
                    after = p51.evaluate("""() => {
                      const seg=document.querySelector('.pw-seg[aria-label="人员视图显示模式"]');
                      const on=seg?seg.querySelector('button.on'):null;
                      return {label:on?on.textContent.trim():'', grid:!!document.querySelector('#app .grid .card'), mode:PEOPLE_MODE};
                    }""")
                    p51.locator('.pw-seg[aria-label="人员视图显示模式"] button').filter(has_text="紧凑卡墙").first.click()
                    p51.wait_for_timeout(450)
                    back = p51.evaluate("""() => ({mode:PEOPLE_MODE, cards:document.querySelectorAll('#app .pw-card').length,
                        ind:!!document.querySelector('.pw-seg[aria-label="人员视图显示模式"] .pw-ind')})""")
                    seg51[tag51] = {"before": m51, "mid": mid, "after": after, "back": back}
                    c51.close()
                d51, o51 = seg51["desk"], seg51["mob"]
                ok51 = (d51["before"]["mode"]["has"] and d51["before"]["mode"]["show"] and d51["before"]["mode"]["w"] > 20
                        and d51["before"]["mode"]["dur"] not in ("0s", "")
                        and d51["before"]["sort"]["has"] and d51["before"]["sort"]["show"] and d51["before"]["sort"]["w"] > 20
                        and d51["mid"]["appAnim"] == "viewIn" and d51["mid"]["ind"]
                        and d51["after"]["label"] == "全明细视图" and d51["after"]["grid"]
                        and d51["back"]["mode"] == "wall" and d51["back"]["cards"] > 0 and d51["back"]["ind"]
                        and o51["before"]["mode"]["has"] and o51["before"]["mode"]["show"] and o51["before"]["mode"]["w"] > 20
                        and o51["mid"]["appAnim"] == "viewIn" and o51["after"]["label"] == "全明细视图"
                        and o51["back"]["mode"] == "wall" and o51["back"]["cards"] > 0)
                record("UI-51", "V1.16 人员视图分段切换：紧凑卡墙↔全明细/排序指示器滑动过渡，桌面与手机同一套动效",
                       ok51, f"desk={d51} mob={o51}", "medium")
            except Exception as e:  # noqa: BLE001
                import traceback; traceback.print_exc()
                record("UI-51", "V1.16 分段切换指示器与过渡动效", False, f"{type(e).__name__}: {str(e)[:400]}", "medium")

            # UI-52：V1.16 成员编辑自己主办任务时，成员关系锁定（主办/协作/节点执行人不可改、不能加删节点），
            # 但标题等基础字段仍能保存——防止删协作人变 solo 后绕过完结审批
            id52 = None
            try:
                bt52 = api_login(BASE, "负责人", "boss-code")
                st52, js52 = api(BASE, "/api/task/add", {"title": TAG + "_成员编辑锁", "owners": [2], "collaborators": [3],
                                                         "nodes": [{"name": "外人节点", "member_id": 3}, {"name": "本人节点", "member_id": 2}]}, token=bt52)
                id52 = js52.get("task_id") if isinstance(js52, dict) else None
                c52 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN",
                                          timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p52 = c52.new_page(); attach(p52, "v115-member-edit-lock")
                p52.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                p52.wait_for_selector("#login", state="visible", timeout=30000)
                login_ui(p52, "张三", "zhangsan-code")
                wait_app(p52, "个人视图")
                close_setup_if_open(p52, "张三-52")
                p52.wait_for_function("(tid) => typeof DATA!=='undefined' && !!DATA.tasks.find(t=>t.id===tid)", arg=id52, timeout=15000)
                p52.evaluate("(tid) => openTask(tid)", id52)
                p52.wait_for_selector("#mTask.on", timeout=10000)
                p52.wait_for_timeout(300)
                lock52 = p52.evaluate("""() => {
                  const addBtn=document.querySelector('#mTask button[onclick="addNode()"]');
                  const delBtns=[...document.querySelectorAll('#tNodes .nrow button.mini')].filter(b=>b.getClientRects().length);
                  return {ownerDis:document.getElementById('t_owner').disabled,
                          collabAll:[...document.querySelectorAll('#t_collab input')].every(i=>i.disabled),
                          collabN:document.querySelectorAll('#t_collab input').length,
                          nmemAll:[...document.querySelectorAll('#tNodes .nmem')].every(s=>s.disabled),
                          nmemN:document.querySelectorAll('#tNodes .nmem').length,
                          addHidden:addBtn?addBtn.style.display:'missing',
                          delVisible:delBtns.length,
                          hint:(document.getElementById('t_apprhint')||{}).textContent||''};
                }""")
                new_title = TAG + "_成员编辑锁_已改名"
                p52.locator("#t_title").fill(new_title)
                p52.locator("#t_save").click()
                p52.wait_for_function("() => !document.getElementById('mTask').classList.contains('on')", timeout=15000)
                p52.wait_for_timeout(600)
                bt52b = api_login(BASE, "负责人", "boss-code")
                st_b, bs = api(BASE, "/api/bootstrap", token=bt52b)
                t52 = next((t for t in (bs.get("tasks") or []) if t.get("id") == id52), None)
                keep52 = bool(t52) and t52.get("title") == new_title and t52.get("owners") == [2] and sorted(t52.get("collaborators") or []) == [3] \
                    and sorted(n.get("member_id") for n in (t52.get("nodes") or [])) == [2, 3]
                ok52 = (lock52["ownerDis"] and lock52["collabAll"] and lock52["collabN"] >= 1
                        and lock52["nmemAll"] and lock52["nmemN"] == 2
                        and lock52["addHidden"] == "none" and lock52["delVisible"] == 0
                        and "需负责人操作" in lock52["hint"] and keep52)
                shot(p52, "ui52-member-edit-lock.png")
                record("UI-52", "V1.16 成员编辑本人主办任务：成员关系锁定（主办/协作/节点执行人不可改、不能增删节点）但标题可保存、成员关系不变",
                       ok52, f"lock={lock52} keep={keep52} task={t52}", "high")
                c52.close()
            except Exception as e:  # noqa: BLE001
                import traceback; traceback.print_exc()
                record("UI-52", "V1.16 成员编辑表单成员关系锁定", False, f"{type(e).__name__}: {str(e)[:400]}", "high")
            finally:
                try:
                    if id52:
                        api(BASE, "/api/task/delete", {"id": id52}, token=api_login(BASE, "负责人", "boss-code"))
                except Exception:
                    pass

            # ===== 批次 A（V1.17）：手机端 UI 缺陷修复 A1/A2/A3/A4/A5/A6 =====
            mobA = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN", has_touch=True,
                                       is_mobile=True, timezone_id="Asia/Shanghai", reduced_motion="reduce")
            pA = mobA.new_page(); attach(pA, "v117-mobile")
            try:
                pA.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(pA, "负责人", "boss-code")
                wait_app(pA, "负责人视图")
                close_setup_if_open(pA, "boss-A")

                # ---- UI-53：A1 手机看板右侧标签不再被 .col-inner 裁切（390 宽） ----
                ok53, det53 = False, ""
                try:
                    click_view(pA, "board"); pA.wait_for_timeout(700)
                    m53 = pA.evaluate("""() => {
                      const cols=[...document.querySelectorAll('.col-inner')].map(el=>({sw:el.scrollWidth,cw:el.clientWidth}));
                      const gaps=[...document.querySelectorAll('.tt.clkrow')].slice(0,8).map(r=>{
                        const card=r.closest('.card'); const pill=r.querySelector('.pill-nt');
                        if(!card||!pill) return null;
                        return Math.round(card.getBoundingClientRect().right-pill.getBoundingClientRect().right);
                      }).filter(v=>v!=null);
                      return {cols, minGap:gaps.length?Math.min(...gaps):null, n:gaps.length};
                    }""")
                    bad53 = [c for c in m53["cols"] if c["sw"] > c["cw"] + 1]
                    ok53 = (not bad53) and (m53["minGap"] is not None) and m53["minGap"] >= 14
                    det53 = f"overflow={bad53} minGap={m53['minGap']} n={m53['n']}"
                    shot(pA, "ui53-board-clip.png")
                except Exception as e:  # noqa: BLE001
                    det53 = f"{type(e).__name__}: {str(e)[:300]}"
                record("UI-53", "A1 手机看板（390）任务行右侧「协作/独立」标签不被卡片裁切（col-inner 无横向溢出、留白 ≥14px）",
                       ok53, det53, "high")

                # ---- UI-54：A2 触屏端成员顺序条（可见、≥44px、上移/下移生效并持久化、边界安全） ----
                ok54, det54 = False, ""
                try:
                    click_view(pA, "people"); pA.wait_for_timeout(800)
                    g54 = pA.evaluate("""() => {
                      const orders=[...document.querySelectorAll('.pw-order')].filter(e=>e.getClientRects().length);
                      const sizes=[...document.querySelectorAll('.pw-order .pw-move')].map(b=>{const r=b.getBoundingClientRect();return [Math.round(r.width),Math.round(r.height)]});
                      const pins=[...document.querySelectorAll('.pw-pin')].filter(e=>e.getClientRects().length).length;
                      const cards=document.querySelectorAll('.pw-card[data-people-card]').length;
                      return {orders:orders.length, sizes, pins, cards, ids:(typeof orderedPeopleIds==='function'?orderedPeopleIds():[])};
                    }""")
                    ids0 = [str(x) for x in g54["ids"]]
                    first_id = g54["ids"][0] if g54["ids"] else None
                    second_id = g54["ids"][1] if len(g54["ids"]) > 1 else None
                    # 边界：首张卡「上移」应无变化
                    pA.locator(f'.pw-card[data-people-card="{first_id}"] .pw-move').first.click(); pA.wait_for_timeout(500)
                    ids_after_up = [str(x) for x in pA.evaluate("() => orderedPeopleIds()")]
                    # 首张卡「下移」应与第二位互换
                    moved = False
                    if second_id is not None:
                        pA.locator(f'.pw-card[data-people-card="{first_id}"] .pw-move').nth(1).click()
                        pA.wait_for_timeout(600)
                        ids_after_down = [str(x) for x in pA.evaluate("() => orderedPeopleIds()")]
                        moved = len(ids_after_down) > 1 and ids_after_down[0] == str(second_id) and ids_after_down[1] == str(first_id)
                    # 刷新后持久化
                    pA.reload(wait_until="domcontentloaded", timeout=30000); wait_app(pA, "负责人视图"); pA.wait_for_timeout(800)
                    ids_reload = [str(x) for x in pA.evaluate("() => orderedPeopleIds()")]
                    persist = moved and ids_reload[:2] == [str(second_id), str(first_id)]
                    minbtn = min([min(s) for s in g54["sizes"]]) if g54["sizes"] else 0
                    ok54 = (g54["orders"] == g54["cards"] and g54["cards"] >= 2 and minbtn >= 44
                            and ids_after_up == ids0 and moved and persist and g54["pins"] >= 1)
                    det54 = f"orders={g54['orders']} cards={g54['cards']} minBtn={minbtn} pins={g54['pins']} upNoop={ids_after_up==ids0} moved={moved} persist={persist}"
                    shot(pA, "ui54-mobile-order.png")
                except Exception as e:  # noqa: BLE001
                    det54 = f"{type(e).__name__}: {str(e)[:300]}"
                record("UI-54", "A2 触屏端成员顺序条：可见、按钮 ≥44px、上移/下移生效且刷新后保持、首尾边界不报错、原「置顶」按钮保留可用",
                       ok54, det54, "high")

                # ---- UI-55：A3 手机端 4 处热区 ≥44px（看板列头 / 人员工具条 / 管理页显示已完成 / 优先级按钮） ----
                ok55, det55 = False, ""
                try:
                    h55 = {}
                    click_view(pA, "board"); pA.wait_for_timeout(600)
                    h55["colhd"] = pA.evaluate("() => {const e=document.querySelector('.colhd'); return e?Math.round(e.getBoundingClientRect().height):0}")
                    click_view(pA, "people"); pA.wait_for_timeout(600)
                    h55["pwReset"] = pA.evaluate("() => {const e=document.querySelector('.pw-bar .mini.ghost'); return e?Math.round(e.getBoundingClientRect().height):0}")
                    click_view(pA, "admin"); pA.wait_for_timeout(700)
                    h55["adminDone"] = pA.evaluate("() => {const e=document.getElementById('btnAdminDone'); return e?Math.round(e.getBoundingClientRect().height):0}")
                    tid55 = pA.evaluate("() => {const t=DATA.tasks.find(x=>x.status!=='done'); return t?t.id:null}")
                    if tid55:
                        pA.evaluate("(tid) => openDetail(tid)", tid55)
                        pA.wait_for_selector("#mDetail.on", timeout=10000); pA.wait_for_timeout(400)
                        h55["priOpt"] = pA.evaluate("() => {const e=document.querySelector('#mDetail .pri-opt'); return e?Math.round(e.getBoundingClientRect().height):0}")
                    ok55 = all(v >= 44 for v in h55.values() if v is not None) and h55.get("priOpt", 0) >= 44
                    det55 = str(h55)
                    shot(pA, "ui55-tap-targets.png")
                except Exception as e:  # noqa: BLE001
                    det55 = f"{type(e).__name__}: {str(e)[:300]}"
                record("UI-55", "A3 手机端热区 ≥44px：看板列头 colhd / 人员「恢复默认」/ 管理页「显示已完成」/ 详情优先级按钮", ok55, det55, "high")

                # ---- UI-56：A4 手机端最小字号（正文 ≥11px、辅助标签 ≥12px、无文字被裁） ----
                ok56, det56 = False, ""
                try:
                    if pA.evaluate("() => !!document.getElementById('mDetail').classList.contains('on')"):
                        pA.evaluate("() => closeBox('mDetail')"); pA.wait_for_timeout(300)
                    f56 = pA.evaluate("""() => {
                      const KEY='.pill,.tag,.cmtbadge,.closedvia-tag,.newassign-tag,.assign-btn,.stats span,.pw-stats span,.pw-urg-l2,.pw-pcat,.pw-foot,.task-meta,.node-date,.dgrid span,.act-t';
                      const keyBad=[...document.querySelectorAll(KEY)].map(e=>({c:e.className,fs:parseFloat(getComputedStyle(e).fontSize)}))
                        .filter(o=>o.fs<12).map(o=>o.c+'='+o.fs);
                      const all=[...document.querySelectorAll('#app *')].filter(e=>e.children.length===0&&(e.textContent||'').trim())
                        .map(e=>parseFloat(getComputedStyle(e).fontSize)).filter(v=>v>0);
                      const minAll=all.length?Math.min(...all):0;
                      const clip=[...document.querySelectorAll('.pw-pills,.pw-urg')].filter(e=>e.scrollWidth>e.clientWidth+2).length;
                      return {keyBad:keyBad.slice(0,6), minAll, clip, n:all.length};
                    }""")
                    ok56 = (not f56["keyBad"]) and f56["minAll"] >= 11 and f56["clip"] == 0
                    det56 = f"keyBad={f56['keyBad']} minAll={f56['minAll']} clip={f56['clip']} n={f56['n']}"
                    shot(pA, "ui56-fonts.png")
                except Exception as e:  # noqa: BLE001
                    det56 = f"{type(e).__name__}: {str(e)[:300]}"
                record("UI-56", "A4 手机端最小字号：辅助标签 ≥12px、其余正文 ≥11px、卡面 pill/urg 文字不被裁", ok56, det56, "high")
            finally:
                try:
                    mobA.close()
                except Exception:
                    pass

            # ---- UI-57：A5 请求失败可重试 / 超时提示 / 离线提示 ----
            ok57, det57 = False, ""
            try:
                c57 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN",
                                          timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p57 = c57.new_page(); attach(p57, "v117-api-fail")
                p57.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p57, "负责人", "boss-code")
                wait_app(p57, "负责人视图")
                close_setup_if_open(p57, "boss-57")
                # ① bootstrap 500 → 重试按钮 → 恢复
                p57.route("**/api/bootstrap", lambda route: route.fulfill(status=500, content_type="application/json",
                                                                          body='{"error":"boom"}'))
                p57.evaluate("() => load()")
                p57.wait_for_selector("#app .empty button", timeout=15000)
                retry_txt = p57.locator("#app .empty").inner_text()
                p57.unroute("**/api/bootstrap")
                p57.locator("#app .empty button").click()
                p57.wait_for_function("() => document.querySelectorAll('#app .pw-card,#app .card').length>0", timeout=20000)
                # ② 超时：把超时压到 1ms，abort 路径必须转成中文「请求超时」
                p57.evaluate("() => { window.__apiTimeoutMs = 1; }")
                p57.evaluate("() => load()")
                p57.wait_for_function("() => (document.getElementById('app').textContent||'').includes('请求超时')", timeout=15000)
                to_txt = p57.locator("#app").inner_text()
                p57.evaluate("() => { delete window.__apiTimeoutMs; }")
                p57.evaluate("() => load()")
                p57.wait_for_function("() => document.querySelectorAll('#app .pw-card,#app .card').length>0", timeout=20000)
                # ③ 离线提示
                p57.evaluate("() => { window.dispatchEvent(new Event('offline')); }")
                p57.wait_for_function("() => (document.getElementById('toasts')||{}).textContent && document.getElementById('toasts').textContent.includes('网络已断开')", timeout=8000)
                ok57 = ("重试" in retry_txt) and ("请求超时" in to_txt)
                det57 = f"retry='{retry_txt[:60]}' timeout='{to_txt[:80]}'"
                shot(p57, "ui57-api-fail.png")
                c57.close()
            except Exception as e:  # noqa: BLE001
                det57 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-57", "A5 请求失败显示「重试」并可恢复、超时提示「请求超时」、断网提示「网络已断开」",
                   ok57, det57, "high")

            # ---- UI-58：A6 截止日期快捷选项 + 中文回显（含星期）+ 详情显示星期 ----
            ok58, det58 = False, ""
            id58 = None
            bt58 = None
            try:
                bt58 = api_login(BASE, "负责人", "boss-code")
                d58 = (_dt.date.today() + _dt.timedelta(days=1)).isoformat()
                _, js58 = api(BASE, "/api/task/add", {"title": "ZZZ_QA_日期回显", "owners": [2], "due_date": d58,
                                                       "nodes": [{"name": "回显节点", "member_id": 2, "due_date": d58}]}, token=bt58)
                id58 = js58.get("task_id") if isinstance(js58, dict) else None
                c58 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN",
                                          timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p58 = c58.new_page(); attach(p58, "v117-date-quick")
                p58.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p58, "负责人", "boss-code")
                wait_app(p58, "负责人视图")
                close_setup_if_open(p58, "boss-58")
                p58.evaluate("() => openTask(null)")
                p58.wait_for_selector("#mTask.on", timeout=10000); p58.wait_for_timeout(400)
                p58.locator("#t_due_quick button", has_text="明天").first.click(); p58.wait_for_timeout(250)
                v_morrow = p58.evaluate("() => document.getElementById('t_due').value")
                echo1 = p58.evaluate("() => document.getElementById('t_due_echo').textContent")
                expect = p58.evaluate("""() => {const b=new Date(DATA.today+'T00:00:00');b.setDate(b.getDate()+1);
                  return b.getFullYear()+'-'+String(b.getMonth()+1).padStart(2,'0')+'-'+String(b.getDate()).padStart(2,'0')}""")
                p58.locator("#t_due_quick button", has_text="清除").first.click(); p58.wait_for_timeout(250)
                v_clear = p58.evaluate("() => document.getElementById('t_due').value")
                echo2 = p58.evaluate("() => document.getElementById('t_due_echo').textContent")
                p58.evaluate("() => closeBox('mTask')"); p58.wait_for_timeout(400)
                # 详情：截止日期带「（周X）」；用自建任务确保存在带截止的任务
                p58.evaluate("() => load(true)")
                p58.wait_for_function("(tid) => typeof DATA!=='undefined' && DATA.tasks.some(t=>t.id===tid)", arg=id58, timeout=20000)
                p58.evaluate("(tid) => openDetail(tid)", id58)
                p58.wait_for_selector("#mDetail.on", timeout=10000); p58.wait_for_timeout(400)
                dgrid = p58.evaluate("() => {const d=[...document.querySelectorAll('#mDetail .dgrid>div')].find(x=>x.textContent.includes('截止日期'));return d?d.textContent:''}")
                week_ok = ("（周" in dgrid) and ("）" in dgrid) and (d58 in dgrid)
                ok58 = (v_morrow == expect) and ("周" in echo1) and (v_clear == "") and ("未设截止" in echo2) and week_ok
                det58 = f"morrow={v_morrow}/{expect} echo1='{echo1}' clear='{v_clear}' echo2='{echo2}' dgrid='{dgrid[:50]}'"
                shot(p58, "ui58-date.png")
                c58.close()
            except Exception as e:  # noqa: BLE001
                det58 = f"{type(e).__name__}: {str(e)[:400]}"
            finally:
                if id58:
                    try:
                        api(BASE, "/api/task/delete", {"id": id58}, token=(bt58 or api_login(BASE, "负责人", "boss-code")))
                    except Exception:
                        pass
            record("UI-58", "A6 截止日期「明天/清除」快捷按钮生效、回显含星期、详情截止日期带（周X）",
                   ok58, det58, "medium")

            # ===== 批次 B（V1.17）：手机首屏与信息密度 B1/B2/B3/B4 =====
            # ---- UI-59：B1 手机端筛选收进弹层（桌面不受影响） ----
            ok59, det59 = False, ""
            try:
                c59 = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN", timezone_id="Asia/Shanghai",
                                          is_mobile=True, has_touch=True, accept_downloads=True, reduced_motion="reduce")
                p59 = c59.new_page(); attach(p59, "v117-filter-sheet")
                p59.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p59, "负责人", "boss-code")
                wait_app(p59, "负责人视图")
                close_setup_if_open(p59, "boss-59")
                p59.evaluate("() => setPeopleLayout('full')")
                p59.wait_for_timeout(500)
                v59 = p59.evaluate("""() => {
                  const vis=e=>!!(e&&e.getClientRects().length);
                  const fsel=[...document.querySelectorAll('#toolbar .fsel')].filter(vis).length;
                  const btn=document.getElementById('btnFilterSheet');
                  return {fselVis:fsel, btnVis:vis(btn), btnH:btn?Math.round(btn.getBoundingClientRect().height):0};
                }""")
                p59.click("#btnFilterSheet"); p59.wait_for_selector("#mFilter.on", timeout=10000); p59.wait_for_timeout(300)
                p59.select_option("#sf_status", "doing"); p59.wait_for_timeout(200)
                apply_txt = p59.inner_text("#flt_apply")
                p59.click("#flt_apply"); p59.wait_for_timeout(500)
                s59 = p59.evaluate("""() => {
                  const vis=[...document.querySelectorAll('#app .task[data-task]')].map(e=>+e.getAttribute('data-task'));
                  const exp=(typeof DATA!=='undefined'?DATA.tasks.filter(t=>matchQ(t)&&matchF(t)).map(t=>t.id):[]);
                  return {
                  closed:!document.getElementById('mFilter').classList.contains('on'),
                  status:(typeof F!=='undefined'?F.status:null),
                  rows:vis.length, expect:exp.length, expIds:exp,
                  total:(typeof DATA!=='undefined'?DATA.tasks.length:-1),
                  ls:(localStorage.getItem('wb_filters')||''),
                  badge:(document.getElementById('fltn')||{}).textContent
                }}""")
                # 重置 → 应用 → 恢复全量
                p59.click("#btnFilterSheet"); p59.wait_for_selector("#mFilter.on", timeout=10000); p59.wait_for_timeout(200)
                p59.click("#mFilter button:has-text('重置')"); p59.wait_for_timeout(200)
                p59.click("#flt_apply"); p59.wait_for_timeout(500)
                r59 = p59.evaluate("""() => {const vis=[...document.querySelectorAll('#app .task[data-task]')].map(e=>+e.getAttribute('data-task'));
                  const exp=DATA.tasks.filter(t=>matchQ(t)&&matchF(t)).map(t=>t.id);
                  return {status:(typeof F!=='undefined'?F.status:null), ids:vis, expAll:exp,
                  rows:vis.length, total:DATA.tasks.length,
                  badge:(document.getElementById('fltn')||{}).textContent}}""")
                c59.close()
                c59d = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai",
                                           reduced_motion="reduce")
                p59d = c59d.new_page(); attach(p59d, "v117-filter-desktop")
                p59d.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p59d, "负责人", "boss-code")
                wait_app(p59d, "负责人视图")
                close_setup_if_open(p59d, "boss-59d")
                d59 = p59d.evaluate("""() => {const vis=e=>!!(e&&e.getClientRects().length);
                  return {fselVis:[...document.querySelectorAll('#toolbar .fsel')].filter(vis).length,
                          btnVis:vis(document.getElementById('btnFilterSheet'))};}""")
                c59d.close()
                ok59 = (v59["fselVis"] == 0 and v59["btnVis"] and v59["btnH"] >= 44
                        and ("项" in apply_txt) and s59["closed"] and s59["status"] == "doing"
                        and s59["rows"] == s59["expect"] and s59["expect"] < s59["total"]
                        and "doing" in s59["ls"] and s59["badge"] == "1"
                        and r59["status"] == "" and set(r59["ids"]) == set(r59["expAll"]) and not r59["badge"]
                        and d59["fselVis"] == 4 and not d59["btnVis"])
                det59 = (f"mob={{fselVis:{v59['fselVis']},btn:{v59['btnVis']},{v59['btnH']}px,apply:'{apply_txt}'}} "
                         f"after={{closed:{s59['closed']},status:{s59['status']},rows:{s59['rows']}/{s59['expect']}/{s59['total']},badge:{s59['badge']}}} "
                         f"reset={{status:{r59['status']},rows:{r59['rows']}/{len(r59.get('expAll',[]))},ids:{r59['ids']},exp:{r59.get('expAll')},badge:{r59['badge']}}} desk={d59}")
            except Exception as e:  # noqa: BLE001
                det59 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-59", "B1 手机端筛选收进弹层：工具栏 4 个 select 隐藏、筛选按钮 ≥44px、应用生效并持久化、徽标计数、重置恢复、桌面端不变",
                   ok59, det59, "high")

            # ---- UI-60：B2 手机端导出 CSV 移入「⋯」菜单 ----
            ok60, det60 = False, ""
            try:
                c60 = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN", timezone_id="Asia/Shanghai",
                                          is_mobile=True, has_touch=True, accept_downloads=True, reduced_motion="reduce")
                p60 = c60.new_page(); attach(p60, "v117-more-export")
                p60.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p60, "负责人", "boss-code")
                wait_app(p60, "负责人视图")
                close_setup_if_open(p60, "boss-60")
                e60 = p60.evaluate("""() => {const vis=e=>!!(e&&e.getClientRects().length);
                  const btn=[...document.querySelectorAll('#toolbar .mini.ghost')].find(b=>(b.getAttribute('onclick')||'').includes('exportCSV'));
                  return {toolbarExport:vis(btn), mmExport:vis(document.getElementById('mmExport'))};}""")
                p60.click("#btnMore"); p60.wait_for_timeout(300)
                mm_vis = p60.evaluate("() => !!document.getElementById('mmExport').getClientRects().length")
                dl_ok = False
                try:
                    with p60.expect_download(timeout=15000) as dl:
                        p60.click("#mmExport")
                    dl_ok = bool(dl.value.suggested_filename.endswith(".csv"))
                except Exception:
                    dl_ok = False
                c60.close()
                ok60 = (not e60["toolbarExport"]) and (not e60["mmExport"]) and mm_vis and dl_ok
                det60 = f"toolbarExport={e60['toolbarExport']} mmClosed={e60['mmExport']} mmOpen={mm_vis} download={dl_ok}"
            except Exception as e:  # noqa: BLE001
                det60 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-60", "B2 手机端导出 CSV 收进「⋯」菜单：工具栏按钮隐藏、菜单项可见并触发下载", ok60, det60, "medium")

            # ---- UI-61：B3 手机端统计块压成一行 ----
            ok61, det61 = False, ""
            try:
                c61 = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN", timezone_id="Asia/Shanghai",
                                          is_mobile=True, has_touch=True, reduced_motion="reduce")
                p61 = c61.new_page(); attach(p61, "v117-stats")
                p61.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p61, "负责人", "boss-code")
                wait_app(p61, "负责人视图")
                close_setup_if_open(p61, "boss-61")
                pw_h = p61.evaluate("""() => {const e=document.querySelector('.pw-stats'); if(!e)return 0;
                  const r=e.getBoundingClientRect(); return Math.round(r.height);}""")
                pw_dbg = p61.evaluate("""() => {const e=document.querySelector('.pw-stats'); if(!e)return {};
                  const k=e.firstElementChild; const cs=getComputedStyle(e); const ks=k?getComputedStyle(k):{};
                  return {box:cs.display+'/'+cs.padding+'/'+cs.gridTemplateColumns, kid:(ks.display||'')+'/'+(ks.flexDirection||''),
                          kidH:k?Math.round(k.getBoundingClientRect().height):0,
                          bH:e.querySelector('b')?Math.round(e.querySelector('b').getBoundingClientRect().height):0,
                          sH:e.querySelector('span')?Math.round(e.querySelector('span').getBoundingClientRect().height):0};}""")
                p61.evaluate("() => setPeopleLayout('full')"); p61.wait_for_timeout(500)
                s61 = p61.evaluate("""() => {const e=document.querySelector('.stats'); if(!e)return null;
                  const r=e.getBoundingClientRect();
                  const cells=[...e.querySelectorAll('div')].map(d=>({b:(d.querySelector('b')||{}).textContent,s:(d.querySelector('span')||{}).textContent,w:Math.round(d.getBoundingClientRect().width)}));
                  return {h:Math.round(r.height), cells, lines:e.getBoundingClientRect().height>44};}""")
                c61.close()
                ok61 = (pw_h and pw_h <= 34) and bool(s61) and s61["h"] <= 44 and len(s61["cells"]) == 3 and all(c["b"] and c["s"] for c in s61["cells"])
                det61 = f"pwStats={pw_h} dbg={pw_dbg} stats={s61['h'] if s61 else None} cells={s61['cells'] if s61 else None}"
            except Exception as e:  # noqa: BLE001
                det61 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-61", "B3 手机端统计块压缩：.stats ≤44px、.pw-stats ≤34px，三项数字与标签完整可见",
                   ok61, det61, "high")

            # ---- UI-62：B4 360×640 人员工具条精简且无溢出 ----
            ok62, det62 = False, ""
            try:
                c62 = browser.new_context(viewport={"width": 360, "height": 640}, locale="zh-CN", timezone_id="Asia/Shanghai",
                                          is_mobile=True, has_touch=True, reduced_motion="reduce")
                p62 = c62.new_page(); attach(p62, "v117-360-toolbar")
                p62.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p62, "负责人", "boss-code")
                wait_app(p62, "负责人视图")
                close_setup_if_open(p62, "boss-62")
                p62.wait_for_timeout(600)
                q62 = p62.evaluate("""() => {const bar=document.querySelector('.pw-bar'); const tb=document.getElementById('toolbar');
                  const rst=document.querySelector('.pw-reset'); const lbl=rst?rst.querySelector('.lbl-l'):null;
                  const over=(e)=>({sw:e.scrollWidth, cw:e.clientWidth});
                  const kids=[...bar.querySelectorAll(':scope > *')].map(e=>({c:e.className, w:Math.round(e.getBoundingClientRect().width), r:Math.round(e.getBoundingClientRect().right)}));
                  return {bar:over(bar), tb:over(tb), kids, resetW:rst?Math.round(rst.getBoundingClientRect().width):0,
                          lblVis:!!(lbl&&lbl.getClientRects().length), bodyOver:document.documentElement.scrollWidth};}""")
                c62.close()
                ok62 = (q62["bar"]["sw"] <= q62["bar"]["cw"] + 1 and q62["tb"]["sw"] <= q62["tb"]["cw"] + 1
                        and q62["bodyOver"] <= 360 + 1 and q62["resetW"] >= 40 and not q62["lblVis"]
                        and all(k["r"] <= 360 for k in q62["kids"]))
                det62 = f"bar={q62['bar']} toolbar={q62['tb']} resetW={q62['resetW']} lblVis={q62['lblVis']} docW={q62['bodyOver']} kids={q62['kids']}"
            except Exception as e:  # noqa: BLE001
                det62 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-62", "B4 360×640 人员工具条：恢复默认只留图标、工具条与卡墙无横向溢出、元素不出屏",
                   ok62, det62, "medium")

            # ===== 批次 C（V1.17）：成员端信息架构 C1/C2/C3/C4 =====
            # ---- UI-64：C1 成员端隐藏三套导航与「人员」概念（负责人不受影响） ----
            ok64, det64 = False, ""
            try:
                def _nav_state(ctx_page):
                    return ctx_page.evaluate("""() => {const vis=e=>!!(e&&e.getClientRects().length);
                      return {rail:vis(document.getElementById('railnav')), bn:vis(document.getElementById('bottomnav')),
                              seg:vis(document.querySelector('.segmented')),
                              peopleNavVisible:[...document.querySelectorAll('.tab,.rn,.bn')].filter(e=>(e.textContent||'').includes('人员')&&vis(e)).length,
                              rlabel:(document.querySelector('.railhead .rlabel')||{}).textContent,
                              mine:!!document.querySelector('#app .mine'), member:document.body.classList.contains('is-member')};}""")
                def _login_shot(name, code, role_text, vw, vh, tag, mobile=False):
                    ctx = browser.new_context(viewport={"width": vw, "height": vh}, locale="zh-CN", timezone_id="Asia/Shanghai",
                                              is_mobile=mobile, has_touch=mobile, reduced_motion="reduce")
                    pg = ctx.new_page(); attach(pg, tag)
                    pg.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                    login_ui(pg, name, code)
                    wait_app(pg, role_text)
                    close_setup_if_open(pg, tag); pg.wait_for_timeout(500)
                    st = _nav_state(pg)
                    ctx.close()
                    return st
                m64 = _login_shot("张三", "zhangsan-code", "个人视图", 1440, 900, "v117-member-nav")
                b64 = _login_shot("负责人", "boss-code", "负责人视图", 1440, 900, "v117-boss-nav")
                m64m = _login_shot("张三", "zhangsan-code", "个人视图", 390, 844, "v117-member-nav-m", mobile=True)
                b64m = _login_shot("负责人", "boss-code", "负责人视图", 390, 844, "v117-boss-nav-m", mobile=True)
                ok64 = ((not m64["rail"]) and m64["rlabel"] == "筛选" and m64["mine"] and m64["member"]
                        and not m64["peopleNavVisible"]
                        and (not m64m["bn"]) and (not m64m["peopleNavVisible"]) and m64m["mine"]
                        and b64["rail"] and b64["rlabel"] == "筛选 · 全局" and b64["peopleNavVisible"] >= 1 and not b64["member"]
                        and b64m["bn"] and b64m["peopleNavVisible"] >= 1 and not b64m["member"])
                det64 = f"deskMember={m64} deskBoss={b64} mobMember={m64m} mobBoss={b64m}"
            except Exception as e:  # noqa: BLE001
                det64 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-64", "C1 成员端隐藏三套导航与「人员」概念（只留筛选），负责人端导航完全不变",
                   ok64, det64, "high")

            # ---- UI-65：C2 成员端「我的工作」分组（逾期优先、按状态归组、无遗漏无重复、已完成可折叠） ----
            ok65, det65 = False, ""
            try:
                c65 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p65 = c65.new_page(); attach(p65, "v117-mine")
                p65.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p65, "张三", "zhangsan-code")
                wait_app(p65, "个人视图")
                close_setup_if_open(p65, "zs-65"); p65.wait_for_timeout(600)
                g65 = p65.evaluate("""() => {
                  const me=DATA.me, td=DATA.today;
                  const myT=DATA.tasks.filter(t=>(t.owners||[]).includes(me)||(t.collaborators||[]).includes(me)||t.nodes.some(n=>n.member_id===me));
                  const open=myT.filter(t=>t.status!=='done');
                  const over=open.filter(t=>{const g=taskDueTag(t,td);return g&&g.c==='p-over'}).map(t=>t.id);
                  const secs=[...document.querySelectorAll('#app .mine-sec')].map(e=>e.getAttribute('data-sec'));
                  const inSec=(k)=>[...document.querySelectorAll('#app .mine-sec[data-sec="'+k+'"] .task[data-task]')].map(e=>+e.getAttribute('data-task'));
                  const all=[...document.querySelectorAll('#app .mine-sec .task[data-task]')].map(e=>+e.getAttribute('data-task'));
                  const arch=document.querySelector('#app .archhd');
                  return {openIds:open.map(t=>t.id), overIds:over, secs, inOver:inSec('overdue'), allIds:all,
                          hasArch:!!arch, archOpen:arch?arch.getAttribute('aria-expanded'):null,
                          stats:[...document.querySelectorAll('#app .mine .stats b')].map(e=>e.textContent)};}""")
                # 已完成折叠：点一下应切换 aria-expanded 与 arch-body.collapsed
                arch_before = g65["archOpen"]
                if g65["hasArch"]:
                    p65.click("#app .archhd"); p65.wait_for_timeout(400)
                    arch_after = p65.evaluate("""() => {const a=document.querySelector('#app .archhd'); const b=document.querySelector('#app .arch-body');
                      return {exp:a?a.getAttribute('aria-expanded'):null, collapsed:b?b.classList.contains('collapsed'):null};}""")
                    p65.click("#app .archhd"); p65.wait_for_timeout(400)
                else:
                    arch_after = {"exp": None, "collapsed": None}
                c65.close()
                no_dup = len(g65["allIds"]) == len(set(g65["allIds"]))
                covered = set(g65["allIds"]) == set(g65["openIds"])
                over_first = (not g65["overIds"]) or (g65["secs"] and g65["secs"][0] == "overdue")
                over_match = set(g65["inOver"]) == set(g65["overIds"])
                sec_ok = all(s in ("overdue", "todo", "doing", "review", "misc") for s in g65["secs"])
                arch_ok = (not g65["hasArch"]) or (arch_after["exp"] in ("true", "false") and arch_after["collapsed"] is not None)
                ok65 = no_dup and covered and over_first and over_match and sec_ok and arch_ok and bool(g65["stats"])
                det65 = (f"secs={g65['secs']} open={len(g65['openIds'])} over={g65['overIds']} inOver={g65['inOver']} "
                         f"all={g65['allIds']} dup={not no_dup} cover={covered} arch={arch_before}->{arch_after} stats={g65['stats']}")
            except Exception as e:  # noqa: BLE001
                det65 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-65", "C2 成员端「我的工作」：逾期分组置顶、按状态归组不重不漏、已完成折叠可用、统计同步",
                   ok65, det65, "high")

            # ---- UI-66：C3 成员端无「相关人员」筛选与导出（负责人端保留） ----
            ok66, det66 = False, ""
            try:
                def _f_state(pg):
                    return pg.evaluate("""() => {const vis=e=>!!(e&&e.getClientRects().length);
                      const ex=[...document.querySelectorAll('#toolbar .mini.ghost')].find(b=>(b.getAttribute('onclick')||'').includes('exportCSV'));
                      return {owner:vis(document.getElementById('fOwner')), sf:vis(document.getElementById('sf_owner')),
                              exp:vis(ex)};}""")
                c66 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p66 = c66.new_page(); attach(p66, "v117-member-filters")
                p66.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p66, "张三", "zhangsan-code")
                wait_app(p66, "个人视图")
                close_setup_if_open(p66, "zs-66"); p66.wait_for_timeout(400)
                m66 = _f_state(p66)
                c66.close()
                c66b = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p66b = c66b.new_page(); attach(p66b, "v117-boss-filters")
                p66b.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p66b, "负责人", "boss-code")
                wait_app(p66b, "负责人视图")
                close_setup_if_open(p66b, "boss-66"); p66b.wait_for_timeout(400)
                b66 = _f_state(p66b)
                c66b.close()
                ok66 = (not m66["owner"]) and (not m66["sf"]) and (not m66["exp"]) and b66["owner"] and b66["exp"]
                det66 = f"member={m66} boss={b66}"
            except Exception as e:  # noqa: BLE001
                det66 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-66", "C3 成员端隐藏「相关人员」筛选（含筛选弹层镜像）与导出 CSV，负责人端保留",
                   ok66, det66, "medium")

            # ---- UI-67：C4 成员端桌面容器宽度 ≤880 且左对齐 ----
            ok67, det67 = False, ""
            try:
                c67 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p67 = c67.new_page(); attach(p67, "v117-member-width")
                p67.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p67, "张三", "zhangsan-code")
                wait_app(p67, "个人视图")
                close_setup_if_open(p67, "zs-67"); p67.wait_for_timeout(500)
                w67 = p67.evaluate("""() => {const g=document.querySelector('#app .grid'); if(!g)return null;
                  const r=g.getBoundingClientRect(); const a=document.getElementById('app');
                  const ar=a.getBoundingClientRect(); const cs=getComputedStyle(a);
                  const innerLeft=ar.left+parseFloat(cs.paddingLeft||0);
                  return {w:Math.round(r.width), left:Math.round(r.left), appInnerLeft:Math.round(innerLeft),
                  appW:Math.round(ar.width)};}""")
                c67.close()
                ok67 = bool(w67) and w67["w"] <= 880 and abs(w67["left"] - w67["appInnerLeft"]) <= 2
                det67 = str(w67)
            except Exception as e:  # noqa: BLE001
                det67 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-67", "C4 成员端桌面任务容器宽度 ≤880px 且与筛选栏左对齐（不居中）", ok67, det67, "medium")

            # ===== 批次 D（V1.17）：看板与信息表达 D1/D2/D3/D4/D5/D6/D7 =====
            # ---- UI-68：D1 宽屏看板四列并排、窄屏纵向 ----
            ok68, det68 = False, ""
            try:
                c68 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p68 = c68.new_page(); attach(p68, "v117-board-cols")
                p68.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p68, "负责人", "boss-code")
                wait_app(p68, "负责人视图")
                close_setup_if_open(p68, "boss-68")
                click_view(p68, "board"); p68.wait_for_timeout(600)
                geo = {}
                for w in (1440, 1280, 1100):
                    p68.set_viewport_size({"width": w, "height": 900}); p68.wait_for_timeout(450)
                    geo[w] = p68.evaluate("""() => {const cs=[...document.querySelectorAll('.board-cols > .card')].map(e=>{const r=e.getBoundingClientRect();return {t:Math.round(r.top),l:Math.round(r.left),w:Math.round(r.width)}});
                      return {cards:cs, n:cs.length, ovf:document.documentElement.scrollWidth>window.innerWidth+1};}""")
                c68.close()
                def _wide(g):
                    if g["n"] != 4: return False
                    tops = {c["t"] for c in g["cards"]}
                    lefts = [c["l"] for c in g["cards"]]
                    return len(tops) == 1 and lefts == sorted(lefts) and len(set(lefts)) == 4 and not g["ovf"]
                ok68 = _wide(geo[1440]) and _wide(geo[1280]) and (geo[1100]["n"] == 4) and (len({c["t"] for c in geo[1100]["cards"]}) == 4) and not geo[1100]["ovf"]
                det68 = f"1440={[c['t'] for c in geo[1440]['cards']]}/{[c['l'] for c in geo[1440]['cards']]} 1280tops={len({c['t'] for c in geo[1280]['cards']})} 1100tops={len({c['t'] for c in geo[1100]['cards']})}"
            except Exception as e:  # noqa: BLE001
                det68 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-68", "D1 看板 ≥1200px 四列并排（top 相同、left 递增、无溢出），≤1199px 仍纵向堆叠",
                   ok68, det68, "high")

            # ---- UI-69：D2 看板任务行显示主办人 ----
            ok69, det69 = False, ""
            try:
                c69 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p69 = c69.new_page(); attach(p69, "v117-board-owner")
                p69.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p69, "负责人", "boss-code")
                wait_app(p69, "负责人视图")
                close_setup_if_open(p69, "boss-69")
                click_view(p69, "board"); p69.wait_for_timeout(600)
                o69 = p69.evaluate("""() => {const rows=[...document.querySelectorAll('#app .task[data-task]')];
                  const t=rows.map(r=>{const id=+r.getAttribute('data-task');const task=DATA.tasks.find(x=>x.id===id);
                    const tags=[...r.querySelectorAll('.tt-tags .tag')].map(e=>e.textContent.trim());
                    return {id, owners:(task&&task.owners)||[], tags};});
                  return {rows:t.slice(0,10), total:rows.length};}""")
                c69.close()
                bad = []
                for r in o69["rows"]:
                    owner_tags = [x for x in r["tags"] if x.startswith("主办")]
                    if r["owners"]:
                        if len(owner_tags) != 1 or "主办 " not in owner_tags[0]:
                            bad.append(r)
                    else:
                        if owner_tags:
                            bad.append(r)
                ok69 = o69["total"] > 0 and not bad
                det69 = f"rows={o69['total']} bad={bad[:3]} sample={o69['rows'][:2]}"
            except Exception as e:  # noqa: BLE001
                det69 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-69", "D2 看板任务行显示「主办 X」（多人折叠为「X 等 N 人」），无主办人不渲染",
                   ok69, det69, "medium")

            # ---- UI-70：D3 空列紧凑（padding 10px，高度 ≤60） ----
            ok70, det70 = False, ""
            try:
                c70 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p70 = c70.new_page(); attach(p70, "v117-empty-col")
                p70.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p70, "负责人", "boss-code")
                wait_app(p70, "负责人视图")
                close_setup_if_open(p70, "boss-70")
                click_view(p70, "board"); p70.wait_for_timeout(500)
                p70.select_option("#fStatus", "todo"); p70.wait_for_timeout(600)
                e70 = p70.evaluate("""() => {const es=[...document.querySelectorAll('.col-body .empty')];
                  return {n:es.length, hs:es.map(e=>Math.round(e.getBoundingClientRect().height)),
                          pad:es.length?getComputedStyle(es[0]).padding:'-'};}""")
                c70.close()
                ok70 = e70["n"] >= 1 and all(h <= 60 for h in e70["hs"]) and e70["pad"] == "10px"
                det70 = str(e70)
            except Exception as e:  # noqa: BLE001
                det70 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-70", "D3 看板空列紧凑：空态 padding 10px、高度 ≤60px", ok70, det70, "low")

            # ---- UI-71：D4 排序语义改名（成员顺序 / 任务：按优先级） ----
            ok71, det71 = False, ""
            try:
                c71 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p71 = c71.new_page(); attach(p71, "v117-sort-labels")
                p71.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p71, "负责人", "boss-code")
                wait_app(p71, "负责人视图")
                close_setup_if_open(p71, "boss-71"); p71.wait_for_timeout(500)
                l71 = p71.evaluate("""() => {
                  const seg=document.querySelector('.pw-seg[aria-label="成员顺序"]');
                  const f=document.getElementById('fSort');
                  const s=document.getElementById('sf_sort');
                  return {seg:!!seg, segBtn:seg?[...seg.querySelectorAll('button')].map(b=>b.textContent.trim()):[],
                          fOpts:f?[...f.options].map(o=>o.textContent.trim()):[], fVals:f?[...f.options].map(o=>o.value):[],
                          sfOpts:s?[...s.options].map(o=>o.textContent.trim()):[],
                          oldSeg:!!document.querySelector('.pw-seg[aria-label="人员排序方式"]')};}""")
                c71.close()
                ok71 = (l71["seg"] and not l71["oldSeg"] and l71["segBtn"] == ["我的顺序", "按工作压力"]
                        and all("任务：" in o for o in l71["fOpts"]) and l71["fVals"] == ["pri", "due", "new"]
                        and all("任务：" in o for o in l71["sfOpts"]))
                det71 = str(l71)
            except Exception as e:  # noqa: BLE001
                det71 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-71", "D4 排序语义改名：人员分段 aria-label「成员顺序」、按钮「按工作压力」，任务排序 option 带「任务：」前缀且 value 不变",
                   ok71, det71, "medium")

            # ---- UI-72：D5 详情底部不再有「关闭」（标题栏关闭保留） ----
            ok72, det72 = False, ""
            try:
                c72 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p72 = c72.new_page(); attach(p72, "v117-detail-footer")
                p72.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p72, "负责人", "boss-code")
                wait_app(p72, "负责人视图")
                close_setup_if_open(p72, "boss-72")
                tid72 = p72.evaluate("() => {const t=DATA.tasks.find(x=>x.status!=='done'); return t?t.id:null}")
                p72.evaluate("(tid) => openDetail(tid)", tid72)
                p72.wait_for_selector("#mDetail.on", timeout=10000); p72.wait_for_timeout(400)
                d72 = p72.evaluate("""() => {const m=document.getElementById('mDetail');
                  const foot=m.querySelector('.dfoot');
                  const btns=foot?[...foot.querySelectorAll('button')].map(b=>b.textContent.trim()):[];
                  const hd=m.querySelector('.box-hd .close');
                  return {btns, hdClose:hd?hd.textContent.trim():'', hdVis:!!(hd&&hd.getClientRects().length),
                          footW:foot?Math.round(foot.getBoundingClientRect().width):0};}""")
                p72.set_viewport_size({"width": 390, "height": 844}); p72.wait_for_timeout(400)
                m72 = p72.evaluate("""() => {const foot=document.querySelector('#mDetail .dfoot'); const pri=foot?foot.querySelector('button.pri'):null;
                  const fr=foot?foot.getBoundingClientRect():null; const pr=pri?pri.getBoundingClientRect():null;
                  return {priFullRow:!!(fr&&pr&&pr.width>=fr.width*0.9), fw:fr?Math.round(fr.width):0, pw:pr?Math.round(pr.width):0, btns:foot?[...foot.querySelectorAll('button')].map(b=>b.textContent.trim()):[]};}""")
                c72.close()
                ok72 = (("关闭" not in d72["btns"]) and d72["hdVis"] and "关闭" in d72["hdClose"]
                        and ("关闭" not in m72["btns"]) and m72["priFullRow"])
                det72 = f"desk={d72} mob={m72}"
            except Exception as e:  # noqa: BLE001
                det72 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-72", "D5 详情底部去掉「关闭」（标题栏 ✕ 关闭保留），手机端主按钮仍独占一行",
                   ok72, det72, "medium")

            # ---- UI-73：D6 沟通输入改多行（Shift+Enter 换行不发送、Enter 发送并复位） ----
            ok73, det73 = False, ""
            try:
                c73 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p73 = c73.new_page(); attach(p73, "v117-cmt-textarea")
                p73.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p73, "负责人", "boss-code")
                wait_app(p73, "负责人视图")
                close_setup_if_open(p73, "boss-73")
                tid73 = p73.evaluate("() => {const t=DATA.tasks.find(x=>x.status!=='done'); return t?t.id:null}")
                p73.evaluate("(tid) => openDetail(tid)", tid73)
                p73.wait_for_selector("#mDetail.on", timeout=10000); p73.wait_for_timeout(600)
                tag73 = p73.evaluate("() => document.getElementById('cmtInput').tagName")
                n_before = p73.evaluate("() => document.querySelectorAll('#cmtList .cmt').length")
                p73.locator("#cmtInput").click()
                p73.keyboard.type("第一行")
                p73.keyboard.down("Shift"); p73.keyboard.press("Enter"); p73.keyboard.up("Shift")
                p73.keyboard.type("第二行")
                p73.wait_for_timeout(200)
                v73 = p73.evaluate("() => {const e=document.getElementById('cmtInput');return {val:e.value, h:Math.round(e.getBoundingClientRect().height)};}")
                n_after_shift = p73.evaluate("() => document.querySelectorAll('#cmtList .cmt').length")
                # 长文本：高度应增长且不超过 120
                p73.fill("#cmtInput", "\n".join(["行%d" % i for i in range(12)]))
                p73.dispatch_event("#cmtInput", "input"); p73.wait_for_timeout(300)
                h_long = p73.evaluate("() => Math.round(document.getElementById('cmtInput').getBoundingClientRect().height)")
                # Enter 发送
                p73.fill("#cmtInput", "QA-V1.17-多行输入验证"); p73.dispatch_event("#cmtInput", "input")
                p73.locator("#cmtInput").press("Enter")
                p73.wait_for_function("() => document.querySelectorAll('#cmtList .cmt').length > 0", timeout=20000)
                p73.wait_for_timeout(600)
                a73 = p73.evaluate("""() => {const e=document.getElementById('cmtInput');
                  const rows=[...document.querySelectorAll('#cmtList .cmt .cmt-b')].map(x=>x.textContent);
                  return {val:e.value, h:Math.round(e.getBoundingClientRect().height), rows};}""")
                c73.close()
                ok73 = (tag73 == "TEXTAREA" and "\n" in v73["val"] and n_after_shift == n_before
                        and v73["h"] >= 38 and h_long <= 122 and
                        a73["val"] == "" and a73["h"] <= 42 and any("多行输入验证" in r for r in a73["rows"]))
                det73 = f"tag={tag73} shiftVal={v73['val']!r} h={v73['h']} longH={h_long} before/afterShift={n_before}/{n_after_shift} afterSend={a73}"
            except Exception as e:  # noqa: BLE001
                det73 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-73", "D6 沟通输入改多行：Shift+Enter 换行不发送、高度随内容增长且 ≤120px、Enter 发送后清空并复位高度",
                   ok73, det73, "high")

            # ---- UI-74：D7 详情信息栅格（桌面 3–4 列、手机 2 列） ----
            ok74, det74 = False, ""
            try:
                c74 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p74 = c74.new_page(); attach(p74, "v117-dgrid")
                p74.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p74, "负责人", "boss-code")
                wait_app(p74, "负责人视图")
                close_setup_if_open(p74, "boss-74")
                tid74 = p74.evaluate("() => {const t=DATA.tasks.find(x=>x.status!=='done'); return t?t.id:null}")
                p74.evaluate("(tid) => openDetail(tid)", tid74)
                p74.wait_for_selector("#mDetail.on", timeout=10000); p74.wait_for_timeout(400)
                cols = p74.evaluate("""() => {const d=document.querySelector('#mDetail .dgrid'); if(!d)return null;
                  const tops=[...d.children].map(e=>Math.round(e.getBoundingClientRect().top));
                  const rows={};tops.forEach(t=>{rows[t]=(rows[t]||0)+1});
                  return {n:d.children.length, per:Object.values(rows), cols:getComputedStyle(d).gridTemplateColumns.split(' ').length};}""")
                p74.set_viewport_size({"width": 390, "height": 844}); p74.wait_for_timeout(500)
                cols_m = p74.evaluate("""() => {const d=document.querySelector('#mDetail .dgrid'); if(!d)return null;
                  const tops=[...d.children].map(e=>Math.round(e.getBoundingClientRect().top));
                  const rows={};tops.forEach(t=>{rows[t]=(rows[t]||0)+1});
                  return {n:d.children.length, per:Object.values(rows)};}""")
                c74.close()
                ok74 = bool(cols) and cols["n"] >= 3 and max(cols["per"]) >= 3 and bool(cols_m) and max(cols_m["per"]) == 2
                det74 = f"desk={cols} mob={cols_m}"
            except Exception as e:  # noqa: BLE001
                det74 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-74", "D7 详情信息栅格：桌面单行 3–4 项、手机两列", ok74, det74, "low")

            # ---- UI-75：E1 批量操作（负责人 · 看板；逐条端点、跳过不可推进项、不产生审批） ----
            ok75, det75 = False, ""
            made75 = []
            try:
                bt75 = api_login(BASE, "负责人", "boss-code")
                today75 = api(BASE, "/api/bootstrap", None, token=bt75)[1]["today"]
                for i in (1, 2):
                    st75, js75 = api(BASE, "/api/task/add", {"title": f"QA-V117-批量-{i}", "owners": [2], "due_date": today75,
                                                             "nodes": [{"name": "确认", "member_id": 2, "due_date": today75}]}, token=bt75)
                    made75.append(js75.get("task_id"))
                c75 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p75 = c75.new_page(); attach(p75, "v117-batch")
                p75.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p75, "负责人", "boss-code")
                wait_app(p75, "负责人视图")
                close_setup_if_open(p75, "boss-75")
                click_view(p75, "board"); p75.wait_for_timeout(500)
                vis_before = p75.evaluate("() => {const b=document.getElementById('btnBatch'); return b?getComputedStyle(b).display:'none'}")
                p75.locator("#btnBatch").click(); p75.wait_for_timeout(400)
                bar_on = p75.evaluate("() => getComputedStyle(document.getElementById('batchBar')).display==='flex'")
                # 勾选：两条新建的待开始 + 一条已完成的（应被跳过）
                done_id = p75.evaluate("() => {const t=DATA.tasks.find(x=>x.status==='done'); return t?t.id:null}")
                p75.evaluate("""(ids) => { ids.forEach(id=>{ const ck=document.querySelector('.task[data-task="'+id+'"] .batchck'); if(ck){ck.checked=true; ck.dispatchEvent(new Event('change',{bubbles:true}))} }); }""", made75)
                if done_id:
                    p75.evaluate("""(id) => { const ck=document.querySelector('.task[data-task="'+id+'"] .batchck'); if(ck){ck.checked=true; ck.dispatchEvent(new Event('change',{bubbles:true}))} }""", done_id)
                cnt_txt = p75.inner_text("#batchCount")
                p75.locator("#batchAdvDoing").click()
                p75.wait_for_timeout(2600)
                st75 = {t["id"]: t["status"] for t in api(BASE, "/api/bootstrap", None, token=bt75)[1]["tasks"]}
                approvals = api(BASE, "/api/bootstrap", None, token=bt75)[1].get("approvals", [])
                appr_n = len([a for a in approvals if a.get("status") == "pending" and a.get("task_id") in made75])
                toast_txt = p75.evaluate("() => {const t=document.querySelector('.toast,#toast'); return t?t.textContent:''}")
                c75.close()
                moved = all(st75.get(i) == "doing" for i in made75)
                ok75 = (vis_before != "none") and bar_on and cnt_txt.strip().endswith("3 项") and moved and appr_n == 0
                det75 = f"btn={vis_before} bar={bar_on} cnt={cnt_txt} status={[st75.get(i) for i in made75]} appr={appr_n} toast={toast_txt[:60]}"
            except Exception as e:  # noqa: BLE001
                det75 = f"{type(e).__name__}: {str(e)[:400]}"
            finally:
                for tid in made75:
                    try:
                        api(BASE, "/api/task/delete", {"id": tid}, token=api_login(BASE, "负责人", "boss-code"))
                    except Exception:
                        pass
            record("UI-75", "E1 批量推进：仅负责人+看板可见入口、批量条出现、勾 3 项推进后 2 项转进行中且已完成的被跳过、不产生审批", ok75, det75, "high")

            # ---- UI-76：E2 保存并再添一条（新建态显示；保存后弹层不关、标题清空、类别保留、焦点回标题） ----
            ok76, det76 = False, ""
            made76 = []
            try:
                bt76 = api_login(BASE, "负责人", "boss-code")
                c76 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p76 = c76.new_page(); attach(p76, "v117-savemore")
                p76.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p76, "负责人", "boss-code")
                wait_app(p76, "负责人视图")
                close_setup_if_open(p76, "boss-76")
                p76.evaluate("() => { if(window.MODAL_STACK&&MODAL_STACK.length) closeBox(modalTop()); openTask(0); }")
                p76.wait_for_selector("#mTask.on", timeout=10000); p76.wait_for_timeout(400)
                more_vis = p76.evaluate("() => {const b=document.getElementById('t_save_more'); return b?getComputedStyle(b).display:'none'}")
                p76.locator("#t_title").fill("QA-V117-再添一条")
                p76.locator("#t_cat").select_option("会务")
                p76.locator("#t_save_more").click()
                p76.wait_for_timeout(2200)
                state76 = p76.evaluate("""() => ({open:document.getElementById('mTask').classList.contains('on'),
                  title:document.getElementById('t_title').value, cat:document.getElementById('t_cat').value,
                  focus:document.activeElement?document.activeElement.id:'', hint:document.getElementById('t_node_hint')?document.getElementById('t_node_hint').textContent:''})""")
                tasks76 = api(BASE, "/api/bootstrap", None, token=bt76)[1]["tasks"]
                hit = [t for t in tasks76 if t["title"] == "QA-V117-再添一条"]
                made76 = [t["id"] for t in hit]
                # 编辑态不显示
                if made76:
                    p76.evaluate("(id) => { closeBox('mTask'); openTask(id); }", made76[0])
                    p76.wait_for_selector("#mTask.on", timeout=10000); p76.wait_for_timeout(700)
                    edit_more = p76.evaluate("() => {const b=document.getElementById('t_save_more'); return b?getComputedStyle(b).display:'none'}")
                else:
                    edit_more = "n/a"
                c76.close()
                ok76 = (more_vis != "none" and state76["open"] and state76["title"] == "" and state76["cat"] == "会务"
                        and state76["focus"] == "t_title" and len(made76) == 1 and edit_more == "none")
                det76 = f"more={more_vis} state={state76} created={made76} editMore={edit_more}"
            except Exception as e:  # noqa: BLE001
                det76 = f"{type(e).__name__}: {str(e)[:400]}"
            finally:
                for tid in made76:
                    try:
                        api(BASE, "/api/task/delete", {"id": tid}, token=api_login(BASE, "负责人", "boss-code"))
                    except Exception:
                        pass
            record("UI-76", "E2 保存并再添一条：新建态可见、保存后弹层不关/标题清空/类别保留/焦点回标题、生成 1 条任务；编辑态隐藏", ok76, det76, "medium")

            # ---- UI-77：E3 节点截止继承任务截止（未手动改过的跟随，手动改过的不覆盖） ----
            ok77, det77 = False, ""
            try:
                c77 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p77 = c77.new_page(); attach(p77, "v117-node-due")
                p77.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p77, "负责人", "boss-code")
                wait_app(p77, "负责人视图")
                close_setup_if_open(p77, "boss-77")
                p77.evaluate("() => { if(window.MODAL_STACK&&MODAL_STACK.length) closeBox(modalTop()); openTask(0); }")
                p77.wait_for_selector("#mTask.on", timeout=10000); p77.wait_for_timeout(300)
                r77 = p77.evaluate("""() => {
                  const setDue=(v)=>{const d=document.getElementById('t_due');d.value=v;d.dispatchEvent(new Event('change',{bubbles:true}));};
                  setDue('2027-01-05'); addNode();
                  const row=document.querySelector('#tNodes .nrow'); const nd=row.querySelector('.ndue');
                  const inherit1=nd.value;
                  setDue('2027-01-06'); const inherit2=nd.value;
                  nd.value='2027-01-07'; nd.dispatchEvent(new Event('change',{bubbles:true}));
                  setDue('2027-01-08'); const manual=nd.value;
                  return {inherit1, inherit2, manual, hint:(document.getElementById('t_node_hint')||{}).textContent||'', touched:row.dataset.touched};}""")
                c77.close()
                ok77 = (r77["inherit1"] == "2027-01-05" and r77["inherit2"] == "2027-01-06"
                        and r77["manual"] == "2027-01-07" and r77["touched"] == "1" and "跟随任务截止" in r77["hint"])
                det77 = str(r77)
            except Exception as e:  # noqa: BLE001
                det77 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-77", "E3 节点截止继承：任务截止变化时未手动改的节点自动跟随、手动改过的不覆盖、提示文案在位", ok77, det77, "medium")

            # ---- UI-78：E4 新建禁用「已完成」，编辑放开 ----
            ok78, det78 = False, ""
            try:
                c78 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p78 = c78.new_page(); attach(p78, "v117-doneopt")
                p78.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p78, "负责人", "boss-code")
                wait_app(p78, "负责人视图")
                close_setup_if_open(p78, "boss-78")
                p78.evaluate("() => { if(window.MODAL_STACK&&MODAL_STACK.length) closeBox(modalTop()); openTask(0); }")
                p78.wait_for_selector("#mTask.on", timeout=10000); p78.wait_for_timeout(300)
                new_dis = p78.evaluate("() => document.querySelector('#t_st option[value=\"done\"]').disabled")
                tid78 = p78.evaluate("() => {const t=DATA.tasks.find(x=>x.status!=='done'); return t?t.id:null}")
                p78.evaluate("(id) => { closeBox('mTask'); openTask(id); }", tid78)
                p78.wait_for_selector("#mTask.on", timeout=10000)
                p78.wait_for_function("() => !document.querySelector('#t_st option[value=\"done\"]').disabled", timeout=15000)
                edit_dis = p78.evaluate("() => document.querySelector('#t_st option[value=\"done\"]').disabled")
                c78.close()
                ok78 = bool(new_dis) and (edit_dis is False)
                det78 = f"newDisabled={new_dis} editDisabled={edit_dis}"
            except Exception as e:  # noqa: BLE001
                det78 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-78", "E4 新建/复制态不能直接选「已完成」，编辑态可选", ok78, det78, "medium")

            # ---- UI-79：E5 手机管理页删除按钮为描边样式，点击弹确认含任务标题 ----
            ok79, det79 = False, ""
            try:
                c79 = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN", timezone_id="Asia/Shanghai", is_mobile=True, has_touch=True, reduced_motion="reduce")
                p79 = c79.new_page(); attach(p79, "v117-mob-del")
                p79.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p79, "负责人", "boss-code")
                wait_app(p79, "负责人视图")
                close_setup_if_open(p79, "boss-79")
                click_view(p79, "admin"); p79.wait_for_timeout(600)
                btn79 = p79.locator(".a-ops button.danger").first
                style79 = btn79.evaluate("e => {const s=getComputedStyle(e); return {bg:s.backgroundColor, border:s.borderTopWidth, color:s.color}}")
                title79 = p79.evaluate("() => {const t=DATA.tasks[0]; return t?t.title:''}")
                before79 = len(DIALOGS)
                btn79.click()
                got = accept_app_dialog(p79, "mob-del-79")
                msg79 = " ".join(d["message"] for d in DIALOGS[before79:])
                c79.close()
                ok79 = (style79["bg"] in ("rgba(0, 0, 0, 0)", "transparent")) and float(style79["border"].replace("px", "")) >= 1 and got and (title79 in msg79)
                det79 = f"style={style79} dlg={got} msg={msg79[:80]}"
            except Exception as e:  # noqa: BLE001
                det79 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-79", "E5 手机管理页删除按钮改描边（非实心红底），点击仍弹确认且文案含任务标题", ok79, det79, "low")

            # ---- UI-84：E6 复制为新任务（新建态、标题带副本、状态待开始、截止与节点 due 全空、原任务不变） ----
            ok84, det84 = False, ""
            made84 = []
            try:
                bt84 = api_login(BASE, "负责人", "boss-code")
                boot84 = api(BASE, "/api/bootstrap", None, token=bt84)[1]
                src = next((t for t in boot84["tasks"] if t["nodes"] and t["status"] != "done"), None)
                c84 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p84 = c84.new_page(); attach(p84, "v117-copy")
                p84.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p84, "负责人", "boss-code")
                wait_app(p84, "负责人视图")
                close_setup_if_open(p84, "boss-84")
                p84.evaluate("(id) => openDetail(id)", src["id"])
                p84.wait_for_selector("#mDetail.on", timeout=10000); p84.wait_for_timeout(400)
                has_btn = p84.locator("#mDetail button", has_text="复制为新任务").count() > 0
                p84.locator("#mDetail button", has_text="复制为新任务").first.click()
                p84.wait_for_selector("#mTask.on", timeout=10000); p84.wait_for_timeout(500)
                f84 = p84.evaluate("""() => ({title:document.getElementById('t_title').value,
                  st:document.getElementById('t_st').value, due:document.getElementById('t_due').value,
                  ndues:[...document.querySelectorAll('#tNodes .ndue')].map(e=>e.value),
                  ndone:[...document.querySelectorAll('#tNodes .ndone')].map(e=>e.value),
                  big:document.getElementById('mtTitle')?document.getElementById('mtTitle').textContent:''})""")
                p84.locator("#t_save").click()
                p84.wait_for_timeout(2200)
                boot84b = api(BASE, "/api/bootstrap", None, token=bt84)[1]
                copy = [t for t in boot84b["tasks"] if t["title"] == src["title"] + "（副本）"]
                made84 = [t["id"] for t in copy]
                orig = next((t for t in boot84b["tasks"] if t["id"] == src["id"]), {})
                copy_nodes_due_empty = bool(copy) and all((n.get("due_date") in (None, "")) for n in copy[0].get("nodes", []))
                c84.close()
                ok84 = (has_btn and f84["title"].endswith("（副本）") and f84["st"] == "todo" and f84["due"] == ""
                        and all(x in ("", None) for x in f84["ndues"]) and all(x == "false" for x in f84["ndone"])
                        and len(copy) == 1 and copy_nodes_due_empty and orig.get("title") == src["title"] and orig.get("status") == src["status"])
                det84 = f"btn={has_btn} form={f84} copy={[(t['id'], t['status']) for t in copy]} orig={orig.get('title')}/{orig.get('status')}"
            except Exception as e:  # noqa: BLE001
                det84 = f"{type(e).__name__}: {str(e)[:400]}"
            finally:
                for tid in made84:
                    try:
                        api(BASE, "/api/task/delete", {"id": tid}, token=api_login(BASE, "负责人", "boss-code"))
                    except Exception:
                        pass
            record("UI-84", "E6 复制为新任务：详情有入口、副本标题带「（副本）」、状态待开始、任务与节点截止全空、原任务不变", ok84, det84, "medium")

            # ---- UI-80：F7 诊断面板 + F8 微信禁用 + 示例邮箱标注 ----
            ok80, det80 = False, ""
            try:
                c80 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p80 = c80.new_page(); attach(p80, "v117-diag")
                p80.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p80, "负责人", "boss-code")
                wait_app(p80, "负责人视图")
                close_setup_if_open(p80, "boss-80")
                click_view(p80, "admin")
                p80.wait_for_selector("#remDiag", timeout=10000)
                p80.wait_for_function("() => (document.getElementById('remDiag')||{}).textContent && document.getElementById('remDiag').textContent.includes('最近一次成功发信')", timeout=15000)
                d80 = p80.evaluate("""() => ({diag:document.getElementById('remDiag').textContent.trim().slice(0,160),
                  exMail:[...document.querySelectorAll('.amember .meta')].some(e=>e.textContent.includes('示例邮箱')),
                  exWx:(()=>{const w=document.getElementById('f_wx'); if(!w)return null;
                    const lab=w.closest('label'); return {disabled:w.disabled, txt:lab?lab.textContent.trim():'', checked:w.checked};})()})""")
                c80.close()
                ok80 = ("最近一次成功发信" in d80["diag"] and d80["exMail"]
                        and d80["exWx"] and d80["exWx"]["disabled"] is True
                        and "暂未启用" in d80["exWx"]["txt"] and d80["exWx"]["checked"] is False)
                det80 = str(d80)
            except Exception as e:  # noqa: BLE001
                det80 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-80", "F7 诊断面板显示最近发信时间/将发与跳过名单；F8 微信汇总复选框禁用且文案「暂未启用」；示例邮箱单独标出", ok80, det80, "medium")

            # ---- UI-82：G2 骨架屏（首屏有骨架、无「加载中…」文字、数据到达后消失） ----
            ok82, det82 = False, ""
            try:
                raw = urllib.request.urlopen(BASE + "/", timeout=10).read().decode("utf-8", "replace")
                i82 = raw.find('<div id="app">')
                seg82 = raw[i82:i82 + 400] if i82 >= 0 else ""
                sk_in_html = seg82.count('class="card sk"')
                has_loading_text = ("加载中…" in seg82) or ('id="app"><div class="empty"' in raw)
                c82 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
                p82 = c82.new_page(); attach(p82, "v117-skeleton")
                p82.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p82, "负责人", "boss-code")
                wait_app(p82, "负责人视图")
                p82.wait_for_function("() => document.querySelectorAll('#app .pw-card,#app .card').length > 0", timeout=20000)
                after = p82.evaluate("() => ({sk:document.querySelectorAll('#app .sk').length, anim:getComputedStyle(document.querySelector('#app .sk .sk-l')||document.body).animationName})")
                c82.close()
                ok82 = sk_in_html >= 3 and (not has_loading_text) and after["sk"] == 0
                det82 = f"html_sk={sk_in_html} loadingText={has_loading_text} after={after}"
            except Exception as e:  # noqa: BLE001
                det82 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-82", "G2 骨架屏：首屏含 3 个骨架卡且无「加载中…」文字，数据到达后骨架消失", ok82, det82, "low")

            # ---- UI-83：G3 手机弹层标题栏下滑关闭（mDetail 关；mTask 不关；表单区下滑不关） ----
            ok83, det83 = False, ""
            try:
                c83 = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN", timezone_id="Asia/Shanghai", is_mobile=True, has_touch=True, reduced_motion="reduce")
                p83 = c83.new_page(); attach(p83, "v117-swipe")
                p83.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(p83, "负责人", "boss-code")
                wait_app(p83, "负责人视图")
                close_setup_if_open(p83, "boss-83")
                swipe = """(args) => {
                  const modal=document.getElementById(args.id); const host=modal.querySelector(args.sel);
                  const mk=(t,y)=>new TouchEvent(t,{bubbles:true,cancelable:true,touches:[new Touch({identifier:1,target:host,clientX:10,clientY:y,pageX:10,pageY:y})]});
                  host.dispatchEvent(mk('touchstart',100)); host.dispatchEvent(mk('touchmove',100+args.dy)); host.dispatchEvent(mk('touchend',100+args.dy));
                  return true;}"""
                tid83 = p83.evaluate("() => {const t=DATA.tasks.find(x=>x.status!=='done'); return t?t.id:null}")
                p83.evaluate("(tid) => openDetail(tid)", tid83)
                p83.wait_for_selector("#mDetail.on", timeout=10000); p83.wait_for_timeout(400)
                p83.evaluate(swipe, {"id": "mDetail", "sel": ".box-hd", "dy": 120})
                p83.wait_for_timeout(900)
                detail_closed = p83.evaluate("() => !document.getElementById('mDetail').classList.contains('on')")
                # mTask 下滑不关闭
                p83.evaluate("() => { if(window.MODAL_STACK&&MODAL_STACK.length) closeBox(modalTop()); openTask(0); }")
                p83.wait_for_selector("#mTask.on", timeout=10000); p83.wait_for_timeout(400)
                p83.evaluate(swipe, {"id": "mTask", "sel": ".box-hd", "dy": 120})
                p83.wait_for_timeout(700)
                task_kept = p83.evaluate("() => document.getElementById('mTask').classList.contains('on')")
                # 表单区（.box-bd）下滑不关闭详情
                p83.evaluate("() => { closeBox('mTask'); openDetail(DATA.tasks.find(x=>x.status!=='done').id); }")
                p83.wait_for_selector("#mDetail.on", timeout=10000); p83.wait_for_timeout(500)
                p83.evaluate(swipe, {"id": "mDetail", "sel": ".box-bd", "dy": 160})
                p83.wait_for_timeout(700)
                body_kept = p83.evaluate("() => document.getElementById('mDetail').classList.contains('on')")
                c83.close()
                ok83 = detail_closed and task_kept and body_kept
                det83 = f"detailClosed={detail_closed} taskKept={task_kept} bodyKept={body_kept}"
            except Exception as e:  # noqa: BLE001
                det83 = f"{type(e).__name__}: {str(e)[:400]}"
            record("UI-83", "G3 手机弹层下滑关闭：详情标题栏下滑 120px 关闭；mTask 不绑定；表单内容区下滑不关闭", ok83, det83, "medium")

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
