#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Live post-release browser smoke for V34 (owner login only; no data writes)."""
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "qa" / "artifacts"
CFG = json.loads((ROOT / "sender" / "reminder_config.json").read_text(encoding="utf-8"))
BASE = CFG["site"].rstrip("/")
RESULTS = []
PAGE_ERRORS = []
CONSOLE_ERRORS = []


def rec(cid, name, ok, detail="", expected=""):
    RESULTS.append({"id": cid, "name": name, "pass": bool(ok), "expected": expected, "detail": str(detail)[:700]})
    print(("[PASS] " if ok else "[FAIL] ") + cid + " " + name + " · " + str(detail)[:240])


def close_setup(page):
    page.wait_for_timeout(400)
    opened = page.evaluate("() => { const m=document.getElementById('mSetup'); return !!(m && m.classList.contains('on')); }")
    if opened:
        btn = page.locator("#mSetup button", has_text="稍后再说")
        if btn.count():
            btn.first.click()
            page.wait_for_timeout(250)


def one_view(browser, label, viewport):
    ctx = browser.new_context(viewport=viewport, locale="zh-CN", user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36")
    page = ctx.new_page()
    errors, console = [], []
    page.on("pageerror", lambda e: errors.append(str(e)[:300]))
    page.on("dialog", lambda d: d.accept())
    page.on("console", lambda m: console.append(m.text[:300]) if m.type == "error" else None)
    try:
        resp = page.goto(BASE + "/", wait_until="domcontentloaded", timeout=45000)
        page.wait_for_selector("#login", state="visible", timeout=30000)
        rec("UI-" + label + "-01", "login screen renders", resp is not None and resp.status == 200 and page.locator("#l_name").is_visible() and page.locator("#l_code").is_visible(), "HTTP %s" % (resp.status if resp else "none"), "HTTP 200 + login inputs visible")
        badge = page.locator("#ver").inner_text().strip()
        rec("UI-" + label + "-02", "version badge shows v25", badge == "v25", badge, "v25")
        overflow_login = page.evaluate("() => Math.round(document.documentElement.scrollWidth - window.innerWidth)")
        page.screenshot(path=str(ART / ("live_v34_login_%s.png" % label)), full_page=True)

        page.locator("#l_name").fill(CFG["boss_name"])
        page.locator("#l_code").fill(CFG["boss_code"])
        page.locator("#l_code").press("Enter")
        page.wait_for_selector("#hd", state="visible", timeout=30000)
        page.wait_for_function("() => typeof DATA !== 'undefined' && DATA && Array.isArray(DATA.tasks)", timeout=30000)
        page.wait_for_timeout(900)
        close_setup(page)
        state = page.evaluate("() => ({role:ROLE, tasks:DATA.tasks.length, isBoss:DATA.isBoss, badge:document.getElementById('ver').textContent, who:document.getElementById('who') && document.getElementById('who').textContent, overflow:Math.round(document.documentElement.scrollWidth-window.innerWidth), loginHidden:getComputedStyle(document.getElementById('login')).display==='none'})")
        rec("UI-" + label + "-03", "owner logs in with Enter and real data renders", state.get("role") == "boss" and state.get("isBoss") is True and state.get("tasks", 0) > 0 and state.get("loginHidden") is True, json.dumps(state, ensure_ascii=False), "role=boss, tasks>0, login hidden")
        rec("UI-" + label + "-04", "no horizontal overflow after login", abs(state.get("overflow", 999)) <= 1, "overflow=%spx (login=%spx), viewport=%sx%s" % (state.get("overflow"), overflow_login, viewport["width"], viewport["height"]), "overflow <= 1px")
        page.screenshot(path=str(ART / ("live_v34_board_%s.png" % label)), full_page=True)
        rec("UI-" + label + "-05", "no uncaught page errors", len(errors) == 0, "; ".join(errors) or "none", "none")
        # Platform-injected scripts may emit unrelated console errors; record them separately for review.
        rec("UI-" + label + "-06", "no app console errors", len(console) == 0, "; ".join(console) or "none", "none")
        return {"label": label, "viewport": viewport, "loginOverflow": overflow_login, "loggedInState": state, "pageErrors": errors, "consoleErrors": console}
    finally:
        ctx.close()


def main():
    out = {"startedAt": datetime.now().isoformat(timespec="seconds"), "base": BASE, "results": [], "views": []}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            out["views"].append(one_view(browser, "desktop", {"width": 1440, "height": 900}))
            out["views"].append(one_view(browser, "mobile", {"width": 390, "height": 844}))
        finally:
            browser.close()
    out["finishedAt"] = datetime.now().isoformat(timespec="seconds")
    out["passed"] = sum(1 for r in RESULTS if r["pass"])
    out["failed"] = sum(1 for r in RESULTS if not r["pass"])
    out["total"] = len(RESULTS)
    out["results"] = RESULTS
    (ART / "live_ui_v34.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("SUMMARY %d/%d passed, %d failed" % (out["passed"], out["total"], out["failed"]))
    return 0 if out["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
