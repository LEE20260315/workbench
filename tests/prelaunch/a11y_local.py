#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地上线前 axe-core WCAG 扫描（Playwright/Chromium，仅本地 mock + 真实 server.js）。

不连接线上、不写真实数据。输出 qa/artifacts/a11y_local.json。
运行：python tests/prelaunch/a11y_local.py
"""
import json
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ui_regression import start_stack, stop_stack, login_ui, close_setup_if_open  # noqa: E402

ART = ROOT / "qa" / "artifacts"
ART.mkdir(parents=True, exist_ok=True)
AXE_URL = "https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js"
RESULTS = []
SNAPSHOTS = []


def scan(page, label, context=None):
    js = """async (sel) => {
        const root = sel ? document.querySelector(sel) : document;
        if (!root) return { error: 'missing context ' + sel };
        const res = await axe.run(root, { runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] } });
        return { violations: res.violations.map(v => ({ id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.length, targets: v.nodes.slice(0, 5).map(n => n.target), summaries: v.nodes.slice(0, 2).map(n => n.failureSummary || '') })), incomplete: res.incomplete.length };
    }"""
    res = page.evaluate(js, context)
    print(f"=== {label} ===")
    if res.get("error"):
        print("ERROR:", res["error"])
        SNAPSHOTS.append({"label": label, "error": res["error"]})
        return
    print(f"violations={len(res.get('violations', []))} incomplete={res.get('incomplete', 0)}")
    for v in res.get("violations", []):
        RESULTS.append({"page": label, **v})
        print(f"[FAIL] {v['id']} ({v.get('impact')}) x{v['nodes']} · {v.get('help')} · targets={v.get('targets')}")
        if v.get("summaries"):
            print("   ", (v["summaries"][0] or "")[:260].replace("\n", " "))
    SNAPSHOTS.append({"label": label, "violations": len(res.get("violations", [])), "incomplete": res.get("incomplete", 0)})


def main():
    axe_src = urllib.request.urlopen(AXE_URL, timeout=30).read().decode("utf-8")
    stack, info = start_stack()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
            page = ctx.new_page()
            page.goto(info["base"] + "/", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector("#login", state="visible", timeout=30000)
            page.add_script_tag(content=axe_src)
            scan(page, "登录页")
            name, code = info["users"]["boss"]
            login_ui(page, name, code, enter=True)
            page.wait_for_function("() => typeof DATA !== 'undefined' && DATA && DATA.tasks && DATA.isBoss === true", timeout=30000)
            close_setup_if_open(page)
            page.wait_for_timeout(400)
            scan(page, "负责人人员视图（紧凑卡墙）")
            if page.locator("#app .task .clkrow").count():
                page.locator("#app .task .clkrow").first.click()
                page.wait_for_selector("#mDetail.on", timeout=10000)
            else:
                page.evaluate("() => { const t = DATA.tasks.find(x => x.status !== 'done') || DATA.tasks[0]; if (t) openDetail(t.id); }")
                page.wait_for_selector("#mDetail.on", timeout=10000)
            page.wait_for_timeout(500)
            scan(page, "任务详情弹层", "#mDetail")
            page.keyboard.press("Escape")
            page.wait_for_function("() => !document.getElementById('mDetail').classList.contains('on')", timeout=5000)
            if page.locator("#tabAdmin").is_visible():
                page.locator("#tabAdmin").click()
                page.wait_for_timeout(300)
                scan(page, "负责人管理视图")
            ctx.close()
            browser.close()
    finally:
        stop_stack(stack)
    out = {"run": datetime.now().isoformat(timespec="seconds"), "engine": "axe-core 4.10.2", "tags": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"], "snapshots": SNAPSHOTS, "results": RESULTS, "note": "本地 mock + 真实 app/server.js；仅 Chromium 1440×900；axe 结果需人工复核。"}
    (ART / "a11y_local.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSUMMARY: {len(RESULTS)} violation types across {len([s for s in SNAPSHOTS if 'violations' in s])} snapshots")


if __name__ == "__main__":
    main()
