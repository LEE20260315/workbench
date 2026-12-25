#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上线前自动可访问性扫描（axe-core，只读，不创建/修改业务数据）。

运行：python tests/prelaunch/a11y_axe.py
输出：qa/artifacts/a11y_axe.json
"""
import json
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

from qa_accounts import account

BASE = "https://8u2e7d4y.qwenwork.host"
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "qa" / "artifacts"
OUT.mkdir(parents=True, exist_ok=True)
AXE_URL = "https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js"
RESULTS = []


def add(page_label, res):
    vs = res.get("violations", [])
    for v in vs:
        RESULTS.append({
            "page": page_label,
            "id": v.get("id"),
            "impact": v.get("impact"),
            "help": v.get("help"),
            "nodes": len(v.get("nodes", [])),
            "targets": [n.get("target") for n in v.get("nodes", [])[:5]],
            "summary": (v.get("nodes", [{}])[0].get("failureSummary") or "")[:600],
        })
        print(f"[FAIL] {page_label} · {v.get('id')} ({v.get('impact')}) ×{len(v.get('nodes', []))} · {v.get('help')}")
    if not vs:
        print(f"[PASS] {page_label} · axe 未报告 WCAG A/AA 违规")


def scan(page, label):
    res = page.evaluate("""async () => await axe.run(document, {
        runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] }
    })""")
    add(label, res)
    return {"url": page.url, "violations": len(res.get("violations", [])), "incomplete": len(res.get("incomplete", []))}


def main():
    src = urllib.request.urlopen(AXE_URL, timeout=30).read().decode("utf-8")
    boss_name, boss_code = account("负责人", "WB_QA_BOSS")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
        page = ctx.new_page()
        snapshots = []
        page.goto(BASE + "/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector("#login", state="visible", timeout=30000)
        page.wait_for_timeout(900)
        page.add_script_tag(content=src)
        snapshots.append({"label": "登录页", **scan(page, "登录页")})

        page.locator("#l_name").fill(boss_name)
        page.locator("#l_code").fill(boss_code)
        page.locator("#login button.pri").click(force=True)
        page.wait_for_function("() => typeof DATA !== 'undefined' && DATA && DATA.tasks && DATA.isBoss === true", timeout=30000)
        page.wait_for_timeout(500)
        snapshots.append({"label": "负责人人员视图", **scan(page, "负责人人员视图")})

        # 打开一个任务详情，扫描动态 DOM 中的弹层内容。
        if page.locator("#app .task .clkrow").count():
            page.locator("#app .task .clkrow").first.click(force=True)
            page.wait_for_selector("#mDetail.on", timeout=10000)
            page.wait_for_timeout(1200)
            snapshots.append({"label": "任务详情弹层", **scan(page, "任务详情弹层")})
        ctx.close()
        browser.close()

    out = {
        "run": datetime.now().isoformat(timespec="seconds"),
        "engine": "axe-core 4.10.2",
        "tags": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"],
        "snapshots": snapshots,
        "results": RESULTS,
        "note": "仅 Chromium 1440×900；未覆盖 Firefox/WebKit/读屏软件真实使用；axe 结果需人工复核。",
    }
    (OUT / "a11y_axe.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSUMMARY: {len(RESULTS)} violation types across {len(snapshots)} snapshots")
    if RESULTS:
        sys.exit(1)


if __name__ == "__main__":
    main()
