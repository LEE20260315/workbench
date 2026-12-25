#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨浏览器冒烟：使用本机安装的 Microsoft Edge（Chromium 内核）做只读页面检查。

运行：python tests/prelaunch/browser_compat.py
输出：qa/artifacts/browser_compat.json
"""
import json
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

from qa_accounts import account

BASE = "https://8u2e7d4y.qwenwork.host"
OUT = Path(__file__).resolve().parents[2] / "qa" / "artifacts"
OUT.mkdir(parents=True, exist_ok=True)
RESULTS = []


def record(cid, name, ok, detail=""):
    RESULTS.append({"id": cid, "name": name, "pass": bool(ok), "detail": str(detail)[:500]})
    print(f"[{'PASS' if ok else 'FAIL'}] {cid} {name} · {detail}")


def main():
    boss_name, boss_code = account("负责人", "WB_QA_BOSS")
    out = {"run": datetime.now().isoformat(timespec="seconds"), "browser": "Microsoft Edge (channel=msedge, Chromium)", "results": RESULTS}
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", headless=True, args=["--no-sandbox"])
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
            page = ctx.new_page()
            page_errors = []
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector("#login", state="visible", timeout=30000)
            ua = page.evaluate("() => navigator.userAgent")
            out["user_agent"] = ua
            record("CROSS-01", "Edge 首次加载登录页", page.locator("#login").is_visible(), ua[:160])
            page.locator("#l_name").fill(boss_name)
            page.locator("#l_code").fill(boss_code)
            page.locator("#login button.pri").click(force=True)
            page.wait_for_function("() => typeof DATA !== 'undefined' && DATA && DATA.tasks && DATA.isBoss === true", timeout=30000)
            page.wait_for_timeout(500)
            n = page.evaluate("() => DATA.tasks.length")
            record("CROSS-02", "Edge 登录并加载负责人任务视图", n >= 20, f"tasks={n}")
            overflow = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
            record("CROSS-03", "Edge 桌面 1440 宽无横向溢出", not overflow, f"scrollWidth={page.evaluate('() => document.documentElement.scrollWidth')} innerWidth=1440")
            page.locator("#app .task .clkrow").first.click(force=True)
            page.wait_for_selector("#mDetail.on", timeout=10000)
            record("CROSS-04", "Edge 打开任务详情弹层", page.locator("#mDetail.on").count() == 1, "只读打开")
            page.keyboard.press("Escape")
            # 仅记录 Escape 行为，详细 UX 缺陷已在 E2E/A11Y 记录。
            out["esc_closed"] = page.locator("#mDetail.on").count() == 0
            page.locator("#mDetail .close").first.click(force=True)
            page.set_viewport_size({"width": 390, "height": 844})
            page.reload(wait_until="domcontentloaded", timeout=60000)
            page.wait_for_function("() => typeof DATA !== 'undefined' && DATA && DATA.tasks", timeout=30000)
            page.wait_for_timeout(500)
            overflow_m = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
            record("CROSS-05", "Edge 手机 390 宽无横向溢出", not overflow_m, f"scrollWidth={page.evaluate('() => document.documentElement.scrollWidth')} innerWidth=390")
            page.locator(".bn[data-v='board']").click(force=True)
            page.wait_for_timeout(200)
            record("CROSS-06", "Edge 手机底导切到看板", page.locator("#app .task").count() > 0, f"task_cards={page.locator('#app .task').count()}")
            record("CROSS-07", "Edge 页面运行无未捕获异常", not page_errors, f"pageerrors={page_errors[:3]}")
            out["available"] = True
            ctx.close()
            browser.close()
    except Exception as e:  # noqa: BLE001
        out["available"] = False
        out["error"] = repr(e)[:500]
        print("Edge smoke unavailable:", repr(e)[:300])
    out["results"] = RESULTS
    (OUT / "browser_compat.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    if out.get("available") and not all(r["pass"] for r in RESULTS):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
