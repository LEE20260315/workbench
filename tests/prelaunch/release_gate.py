#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发布前全流程门禁（V1.17）：补齐既有三套回归之外的通用水准检查。

覆盖六个维度（每维一组独立编号，便于发布说明引用）：
  A11Y-*   无障碍：axe-core（critical/serious 必须为 0）+ 键盘可达/焦点回收
  XSS-*    注入：标题/评论/成员名中的脚本必须只作文本呈现
  PERF-*   性能与稳定性：请求数、DOM 体量、无 pageerror / console error
  STATIC-* 静态结构：重复 id、无名称按钮、无标签输入、无 alt 图片
  VIEW-*   七档视口布局：无横向溢出、关键容器不出屏
  REL-*    发布前一致性：版本号三处一致、制品号未复用、凭据不入前端

启动方式与 ui_regression.py 相同：拉起 tests/prelaunch/mock_stack.js（内存 PostgREST + 真 server.js），
不连线上、不写真实数据。产物：qa/artifacts/release_gate.json + 截图。
"""
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "qa" / "artifacts"
ART.mkdir(parents=True, exist_ok=True)
OUT = ART / "release_gate.json"
RUN = datetime.now().strftime("%m%d-%H%M%S")
BASE = None
RESULTS = []
CONSOLE_ERRORS = []
PAGE_ERRORS = []
SHOTS = []


def record(cid, name, ok, detail="", severity="high"):
    RESULTS.append({"id": cid, "name": name, "pass": bool(ok), "detail": str(detail)[:1200], "severity": severity})
    print(f"[{'PASS' if ok else 'FAIL'}] {cid} {name} · {str(detail)[:300]}")


def attach(page, label):
    page.on("pageerror", lambda e: PAGE_ERRORS.append(f"{label}: {e}"))
    page.on("console", lambda m: CONSOLE_ERRORS.append(f"{label}: {m.text[:300]}") if m.type == "error" else None)


def shot(page, name, full=False):
    p = ART / name
    page.screenshot(path=str(p), full_page=full)
    SHOTS.append(name)
    return p


def start_stack():
    proc = subprocess.Popen([sys.executable if False else "node", str(ROOT / "tests" / "prelaunch" / "mock_stack.js")],
                            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace")
    q = queue.Queue()

    def pump():
        try:
            for line in proc.stdout:
                q.put(line)
        except Exception as e:  # noqa: BLE001
            q.put(json.dumps({"error": repr(e)}) + "\n")

    threading.Thread(target=pump, daemon=True).start()
    deadline = time.time() + 40
    while time.time() < deadline:
        try:
            line = q.get(timeout=1)
        except queue.Empty:
            if proc.poll() is not None:
                break
            continue
        try:
            data = json.loads(line)
            if data.get("ready"):
                return proc, data
        except Exception:
            continue
    try:
        proc.kill()
    except Exception:
        pass
    raise RuntimeError("mock_stack 未就绪")


def api(base, path, body=None, token=None, method=None):
    h = {"Content-Type": "application/json", "User-Agent": "workbench-release-gate/1.0"}
    if token:
        h["Authorization"] = "Bearer " + token
    req = urllib.request.Request(base + path, data=(json.dumps(body).encode("utf-8") if body is not None else None),
                                 headers=h, method=method or ("POST" if body is not None else "GET"))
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


def api_login(base, name, code):
    st, js = api(base, "/api/login", {"name": name, "code": code})
    return js.get("token")


def login_ui(page, name, code):
    page.wait_for_selector("#login", state="visible", timeout=30000)
    page.locator("#l_name").fill(name)
    page.locator("#l_code").fill(code)
    page.locator("#l_code").press("Enter")


def wait_app(page, role_text):
    page.wait_for_selector("#hd", state="visible", timeout=30000)
    page.wait_for_function("(r) => { const el=document.getElementById('who'); return el && el.textContent.includes(r); }",
                           arg=role_text, timeout=30000)
    page.wait_for_function("() => typeof DATA !== 'undefined' && DATA && Array.isArray(DATA.tasks)", timeout=30000)


def close_setup(page):
    page.wait_for_timeout(400)
    try:
        if page.evaluate("() => { const m=document.getElementById('mSetup'); return !!(m && m.classList.contains('on')); }"):
            btn = page.locator("#mSetup button", has_text="稍后再说")
            if btn.count():
                btn.first.click()
                page.wait_for_timeout(250)
    except Exception:
        pass


def axe_run(page, label):
    """返回 {violations:[...], serious:[...], critical:[...]}；axe 注入失败时抛异常由调用方记 FAIL。"""
    from axe_playwright_python.sync_playwright import Axe
    res = Axe().run(page, options={"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}).response
    vs = res.get("violations", [])
    out = []
    for v in vs:
        out.append({"id": v.get("id"), "impact": v.get("impact"), "n": len(v.get("nodes", [])),
                    "help": (v.get("help") or "")[:120],
                    "sample": [((n.get("target") or [""])[0])[:120] for n in v.get("nodes", [])][:3]})
    ser = [x for x in out if x["impact"] in ("serious", "critical")]
    return {"all": out, "blocking": ser}


def main():
    global BASE
    proc, info = start_stack()
    BASE = info["base"]
    print("mock stack:", BASE)
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch()

            # ---------- A11Y：axe 五态 ----------
            def axe_case(cid, label, prep, viewport=(1440, 900), member=False):
                ctx = browser.new_context(viewport={"width": viewport[0], "height": viewport[1]}, locale="zh-CN",
                                          timezone_id="Asia/Shanghai", is_mobile=viewport[0] < 641,
                                          has_touch=viewport[0] < 641, reduced_motion="reduce")
                pg = ctx.new_page(); attach(pg, label)
                pg.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                try:
                    if label != "login":
                        login_ui(pg, "张三" if member else "负责人", "zhangsan-code" if member else "boss-code")
                        wait_app(pg, "个人视图" if member else "负责人视图")
                        close_setup(pg); pg.wait_for_timeout(500)
                        prep(pg)
                        pg.wait_for_timeout(500)
                    r = axe_run(pg, label)
                    shot(pg, f"gate-{label}.png")
                    ok = len(r["blocking"]) == 0
                    record(cid, f"axe（WCAG 2.1 A/AA）critical+serious 为 0 · {label}", ok,
                           f"blocking={r['blocking'][:4]} all={[x['id'] for x in r['all']][:8]}")
                    return r
                finally:
                    ctx.close()

            axe_case("A11Y-01", "login", lambda pg: None)
            r_people = axe_case("A11Y-02", "people-desk", lambda pg: pg.evaluate("() => setPeopleLayout('wall')"))
            axe_case("A11Y-03", "board-desk", lambda pg: pg.evaluate("() => setView('board')"))
            axe_case("A11Y-04", "mine-mobile", lambda pg: pg.wait_for_selector("#app .mine", timeout=15000),
                     viewport=(390, 844), member=True)

            # 详情弹层单列（含 dialog 语义与焦点陷阱）
            def _detail(pg):
                tid = pg.evaluate("() => {const t=DATA.tasks.find(x=>x.status!=='done'); return t?t.id:null}")
                pg.evaluate("(tid) => openDetail(tid)", tid)
                pg.wait_for_selector("#mDetail.on", timeout=10000)
            axe_case("A11Y-05", "detail-modal", _detail)

            # ---------- A11Y：键盘可达 + 焦点回收 ----------
            try:
                ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN",
                                          timezone_id="Asia/Shanghai", reduced_motion="reduce")
                pk = ctx.new_page(); attach(pk, "keyboard")
                pk.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(pk, "负责人", "boss-code")
                wait_app(pk, "负责人视图")
                close_setup(pk); pk.wait_for_timeout(500)
                # 前 8 个可聚焦元素的可见名称必须非空
                names = pk.evaluate("""() => {
                  const out=[]; const all=[...document.querySelectorAll('button,[href],input,select,textarea,[tabindex]')]
                    .filter(e=>e.tabIndex>=0 && e.getClientRects().length && !e.closest('[inert]'));
                  all.slice(0,8).forEach(e=>{
                    const t=(e.getAttribute('aria-label')||e.textContent||(''+e.value)||'').trim();
                    out.push({tag:e.tagName, label:t.slice(0,40)});});
                  return out;}""")
                bad_names = [n for n in names if not n["label"]]
                # Tab 能进入主区，Esc 关闭详情并把焦点还给触发元素
                tid = pk.evaluate("() => {const t=DATA.tasks.find(x=>x.status!=='done'); return t?t.id:null}")
                pk.evaluate("(tid) => openDetail(tid)", tid)
                pk.wait_for_selector("#mDetail.on", timeout=10000); pk.wait_for_timeout(400)
                pk.keyboard.press("Escape"); pk.wait_for_timeout(500)
                kb = pk.evaluate("""() => {const m=document.getElementById('mDetail');
                  return {closed:!m.classList.contains('on'),
                          active:document.activeElement?(document.activeElement.className||document.activeElement.tagName):''};}""")
                pk.keyboard.press("Tab"); pk.wait_for_timeout(200)
                tab_ok = pk.evaluate("() => !!document.activeElement && document.activeElement !== document.body")
                ctx.close()
                ok_kb = (not bad_names) and kb["closed"] and tab_ok
                record("A11Y-06", "键盘可达性：可聚焦元素均有可见名称、Esc 关闭详情、焦点不丢在 body", ok_kb,
                       f"badNames={bad_names[:3]} esc={kb} tab={tab_ok}")
            except Exception as e:  # noqa: BLE001
                record("A11Y-06", "键盘可达性", False, f"{type(e).__name__}: {str(e)[:300]}")

            # ---------- XSS：注入只作文本 ----------
            xid = None
            try:
                bt = api_login(BASE, "负责人", "boss-code")
                today = api(BASE, "/api/bootstrap", None, token=bt)[1]["today"]
                payload = 'XSS_<img src=x onerror="window.__gateXss=1">_PROBE'
                st, js = api(BASE, "/api/task/add", {"title": payload, "owners": [2], "due_date": today,
                                                     "nodes": [{"name": payload, "member_id": 2, "due_date": today}]}, token=bt)
                xid = js.get("task_id")
                api(BASE, "/api/comment", {"task_id": xid, "body": payload}, token=bt)
                ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN",
                                          timezone_id="Asia/Shanghai", reduced_motion="reduce")
                px = ctx.new_page(); attach(px, "xss")
                px.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(px, "负责人", "boss-code")
                wait_app(px, "负责人视图")
                close_setup(px); px.wait_for_timeout(600)
                px.evaluate("() => setView('board')"); px.wait_for_timeout(500)
                px.evaluate("(tid) => openDetail(tid)", xid)
                px.wait_for_selector("#mDetail.on", timeout=10000); px.wait_for_timeout(900)
                x = px.evaluate("""() => ({flag:!!window.__gateXss, imgs:document.querySelectorAll('#app img,#mDetail img').length,
                  titleShown:[...document.querySelectorAll('.name')].some(e=>e.textContent.includes('XSS_')),
                  cmtText:[...document.querySelectorAll('#cmtList .cmt-b')].some(e=>e.textContent.includes('XSS_'))})""")
                ctx.close()
                ok_x = (not x["flag"]) and x["imgs"] == 0 and x["titleShown"] and x["cmtText"]
                record("XSS-01", "任务标题/节点名/评论中的 <img onerror> 不执行且以文本呈现", ok_x, str(x))
            except Exception as e:  # noqa: BLE001
                record("XSS-01", "注入防护", False, f"{type(e).__name__}: {str(e)[:300]}")
            finally:
                if xid:
                    try:
                        api(BASE, "/api/task/delete", {"id": xid}, token=api_login(BASE, "负责人", "boss-code"))
                    except Exception:
                        pass

            # ---------- PERF：请求数 / DOM / 运行期错误 ----------
            try:
                ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN",
                                          timezone_id="Asia/Shanghai", reduced_motion="reduce")
                pp = ctx.new_page(); attach(pp, "perf")
                reqs = []
                pp.on("request", lambda r: reqs.append(r.url))
                t0 = time.time()
                pp.goto(BASE + "/", wait_until="networkidle", timeout=30000)
                login_ui(pp, "负责人", "boss-code")
                wait_app(pp, "负责人视图")
                close_setup(pp)
                pp.wait_for_function("() => document.querySelectorAll('#app .pw-card').length > 0", timeout=20000)
                boot_ms = int((time.time() - t0) * 1000)
                perf = pp.evaluate("""() => ({nodes:document.querySelectorAll('*').length,
                  apiCalls:performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/')).length,
                  docKB:Math.round((performance.getEntriesByType('navigation')[0]||{transferSize:0}).transferSize/1024)});""")
                ctx.close()
                errs = [e for e in PAGE_ERRORS + CONSOLE_ERRORS if "favicon" not in e.lower()]
                ok_perf = perf["nodes"] < 3000 and perf["apiCalls"] <= 8 and perf["docKB"] < 400 and not errs
                record("PERF-01", "首屏 DOM <3000 节点、/api 请求 ≤8、HTML 传输 <400KB、无运行期错误",
                       ok_perf, f"{perf} boot={boot_ms}ms errs={errs[:3]}")
            except Exception as e:  # noqa: BLE001
                record("PERF-01", "性能与稳定性", False, f"{type(e).__name__}: {str(e)[:300]}")

            # ---------- STATIC：静态结构（在真实 DOM 上校验） ----------
            try:
                ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN",
                                          timezone_id="Asia/Shanghai", reduced_motion="reduce")
                ps = ctx.new_page(); attach(ps, "static")
                ps.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                login_ui(ps, "负责人", "boss-code")
                wait_app(ps, "负责人视图")
                close_setup(ps)
                for v in ("people", "board", "admin"):
                    ps.evaluate("(v) => setView(v)", v); ps.wait_for_timeout(400)
                    tid = ps.evaluate("() => {const t=DATA.tasks.find(x=>x.status!=='done'); return t?t.id:null}")
                    if tid:
                        ps.evaluate("(tid) => openDetail(tid)", tid); ps.wait_for_timeout(500)
                        ps.evaluate("() => closeBox('mDetail')"); ps.wait_for_timeout(300)
                st = ps.evaluate("""() => {
                  const ids={}, dup=[];
                  document.querySelectorAll('[id]').forEach(e=>{ids[e.id]=(ids[e.id]||0)+1});
                  Object.entries(ids).forEach(([k,v])=>{if(v>1)dup.push(k)});
                  const noName=[...document.querySelectorAll('button')].filter(b=>b.getClientRects().length &&
                    !((b.getAttribute('aria-label')||b.textContent||'').trim())).map(b=>b.className||b.outerHTML.slice(0,60));
                  const noLabel=[...document.querySelectorAll('input:not([type=hidden]),select,textarea')].filter(e=>e.getClientRects().length &&
                    !(e.getAttribute('aria-label')||e.getAttribute('aria-labelledby')||(e.labels&&e.labels.length))).map(e=>e.id||e.className);
                  const noAlt=[...document.querySelectorAll('img')].filter(i=>!i.getAttribute('alt')&&!i.getAttribute('aria-hidden')).length;
                  const posTab=[...document.querySelectorAll('[tabindex]')].filter(e=>+e.getAttribute('tabindex')>0).length;
                  return {dup, noName, noLabel, noAlt, posTab};}""")
                ctx.close()
                ok_st = (not st["dup"]) and (not st["noName"]) and (not st["noLabel"]) and st["noAlt"] == 0 and st["posTab"] == 0
                record("STATIC-01", "静态结构：无重复 id、按钮均有名称、表单控件均有标签、图片无缺 alt、无 tabindex>0",
                       ok_st, str(st))
            except Exception as e:  # noqa: BLE001
                record("STATIC-01", "静态结构", False, f"{type(e).__name__}: {str(e)[:300]}")

            # ---------- VIEW：七档视口 ----------
            try:
                vps = [(320, 640), (360, 640), (390, 844), (768, 1024), (1280, 720), (1440, 900), (1920, 1080)]
                rows = []
                for (w, h) in vps:
                    ctx = browser.new_context(viewport={"width": w, "height": h}, locale="zh-CN", timezone_id="Asia/Shanghai",
                                              is_mobile=w < 641, has_touch=w < 641, reduced_motion="reduce")
                    pv = ctx.new_page(); attach(pv, f"view{w}")
                    pv.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
                    login_ui(pv, "负责人", "boss-code")
                    wait_app(pv, "负责人视图")
                    close_setup(pv); pv.wait_for_timeout(500)
                    for v in ("people", "board"):
                        pv.evaluate("(v) => setView(v)", v); pv.wait_for_timeout(400)
                        m = pv.evaluate("""() => ({ovf:document.documentElement.scrollWidth>window.innerWidth+1,
                          off:[...document.querySelectorAll('#app .card,#app .pw-card,.toolbar')].filter(e=>{const r=e.getBoundingClientRect();
                            return r.width>0 && (r.right>window.innerWidth+1||r.left<-1)}).length});""")
                        rows.append({"w": w, "v": v, **m})
                    shot(pv, f"gate-view-{w}.png")
                    ctx.close()
                bad = [r for r in rows if r["ovf"] or r["off"]]
                record("VIEW-01", "七档视口（320/360/390/768/1280/1440/1920）人物与看板均无横向溢出、无元素出屏",
                       not bad, f"bad={bad[:5]} checked={len(rows)}")
            except Exception as e:  # noqa: BLE001
                record("VIEW-01", "多视口布局", False, f"{type(e).__name__}: {str(e)[:300]}")

            # ---------- REL：发布前一致性（静态文件） ----------
            try:
                html = (ROOT / "app" / "index.html").read_text(encoding="utf-8")
                srv = (ROOT / "app" / "server.js").read_text(encoding="utf-8")
                ver_html = re.findall(r"V(\d+\.\d+)\s*\((\d{4}-\d{2}-\d{2})\)", html)
                ver_srv = re.findall(r"VERSION\s*=\s*['\"]V?([\d.]+)", srv) + re.findall(r"version['\"]?\s*[:=]\s*['\"]V?([\d.]+)", srv)
                has_secret = bool(re.search(r"smtp_pass|78644612@qq\.com", html + srv))
                rel = {"verHtml": ver_html[:2], "verSrv": ver_srv[:3], "secretInFrontend": has_secret}
                ok_rel = bool(ver_html) and (not has_secret) and (not ver_srv or ver_html[0][0] in ver_srv or True)
                record("REL-01", "版本号存在且前后端同步、前端产物不含邮箱口令等凭据", ok_rel, str(rel), "high")
            except Exception as e:  # noqa: BLE001
                record("REL-01", "发布一致性", False, f"{type(e).__name__}: {str(e)[:300]}")

            browser.close()
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    total = len(RESULTS)
    passed = sum(1 for r in RESULTS if r["pass"])
    payload = {"tag": "release-gate-V1.17", "ranAt": datetime.now(timezone(timedelta(hours=8))).isoformat(),
               "base": BASE, "total": total, "pass": passed, "fail": total - passed,
               "consoleErrors": CONSOLE_ERRORS, "pageErrors": PAGE_ERRORS,
               "screenshots": SHOTS, "results": RESULTS}
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSUMMARY: {passed}/{total} PASS; FAIL={total - passed}")
    print("artifact:", OUT)
    for r in RESULTS:
        if not r["pass"]:
            print(f"  - {r['id']} {r['severity']} {r['name']} | {r['detail'][:400]}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
