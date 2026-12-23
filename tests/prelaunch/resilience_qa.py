#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上线前并发/幂等/异常输入测试（仅写 ZZZ_QA 临时任务，finally 清理）。

运行：python tests/prelaunch/resilience_qa.py
输出：qa/artifacts/resilience_qa.json

说明：生产环境 API 没有测试专用租户。本脚本会短暂创建两个临时任务并删除，
会产生少量指向已删除任务的动态记录（当前删除接口的既有缺陷）。
"""
import json
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from threading import Barrier

from api_qa import ACCOUNTS, BASE, call, login, task_by_id

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "qa" / "artifacts"
OUT.mkdir(parents=True, exist_ok=True)
RUN = datetime.now().strftime("%m%d-%H%M%S")
TAG = "ZZZ_QA_" + RUN + "_RESIL"
RESULTS = []
NOTES = []


def record(cid, group, name, ok, detail="", severity="", expected=""):
    RESULTS.append({
        "id": cid, "group": group, "name": name, "pass": bool(ok),
        "detail": str(detail)[:700], "severity": severity, "expected": expected,
    })
    print(f"[{'PASS' if ok else 'FAIL'}] {cid} {group} · {name}" + (f" · {detail}" if detail else ""))


def parallel(fn_a, fn_b):
    """用 Barrier 让两个请求尽量同时发出，返回 (result_a, result_b)。"""
    barrier = Barrier(2)

    def wrapped(fn):
        barrier.wait(timeout=10)
        return fn()

    with ThreadPoolExecutor(max_workers=2) as ex:
        fa = ex.submit(wrapped, fn_a)
        fb = ex.submit(wrapped, fn_b)
        return fa.result(timeout=40), fb.result(timeout=40)


def raw_call(path, raw, content_type="application/json", token=None):
    h = {"Content-Type": content_type, "User-Agent": "workbench-prelaunch-qa/1.0"}
    if token:
        h["Authorization"] = "Bearer " + token
    req = urllib.request.Request(BASE + path, data=raw, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return -1, repr(e)


def main():
    boss_tok, boss_login = login(*ACCOUNTS["boss"])
    member_name, member_code = ACCOUNTS["a"]
    member_tok, member_login = login(member_name, member_code)
    if not boss_tok or not member_tok:
        print("无法登录，停止。", boss_login["status"], member_login["status"])
        return 2
    b0 = call("/api/bootstrap", token=boss_tok)["json"]
    m0 = call("/api/bootstrap", token=member_tok)["json"]
    boss_id, member_id = b0["me"], m0["me"]
    baseline = len(b0.get("tasks", []))
    NOTES.append(f"baseline tasks={baseline} boss_id={boss_id} member_id={member_id}")
    tag_tasks_before = [t["id"] for t in b0.get("tasks", []) if str(t.get("title", "")).startswith(TAG)]
    if tag_tasks_before:
        print("发现同标签残留，停止以免误删：", tag_tasks_before)
        return 2

    # ---------- 只读/无落库的异常输入 ----------
    st, text = raw_call("/api/login", b"{")
    ok = 400 <= st < 500 and "Traceback" not in text
    record("RES-05", "异常输入", "畸形 JSON 返回 4xx 且不泄露内部异常", ok, f"HTTP {st} body={text[:180]!r}", "medium", "4xx")

    inj_statuses = []
    for name in ("' OR 1=1 --", '" OR "1"="1', "admin'--", "QA_SQLI_" + RUN):
        r = call("/api/login", {"name": name, "code": "x"})
        inj_statuses.append(r["status"])
    # 带引号的载荷被边缘 WAF 以 HTML 403 拦下，其余返回 401；两者都表示未认证成功。
    record("RES-06", "安全输入", "登录姓名注入载荷不能绕过认证", all(s in (401, 403) for s in inj_statuses),
           f"statuses={inj_statuses}（前两项为边缘 403 HTML，后两项为应用 401 JSON）", "high", "全部 401/403")

    unk = call("/api/qa-no-such-route", token=boss_tok)
    record("RES-07", "异常输入", "未知 API 路由返回 JSON 404", unk["status"] == 404, f"HTTP {unk['status']} body={unk['text'][:100]}", "low", "404")

    # 登出只在浏览器清 token；服务端不存在注销接口，旧 token 仍可调用。
    logout = call("/api/logout", {}, token=member_tok)
    old_still = call("/api/bootstrap", token=member_tok)
    record("RES-08", "会话生命周期", "登出后旧 token 应立即失效", logout["status"] in (200, 204) and old_still["status"] == 401,
           f"POST /api/logout -> HTTP {logout['status']}; 旧 token bootstrap -> HTTP {old_still['status']}", "medium", "logout 2xx 并让旧 token 401")

    # ---------- 并发重复提交（需要临时任务） ----------
    payload = {
        "title": TAG + "_重复提交",
        "category": "其他",
        "priority": "中",
        "owners": [member_id],
        "collaborators": [],
        "nodes": [{"name": TAG + "_重复节点", "member_id": member_id}],
        "description": "上线前并发 QA 临时任务，验证后自动删除",
        "links": [],
    }
    ids = []
    try:
        r1, r2 = parallel(
            lambda: call("/api/task/add", payload, token=boss_tok),
            lambda: call("/api/task/add", payload, token=boss_tok),
        )
        for r in (r1, r2):
            if r["status"] == 200 and isinstance(r["json"], dict) and r["json"].get("task_id"):
                ids.append(r["json"]["task_id"])
        unique_ids = sorted(set(ids))
        dup_ok = len(unique_ids) == 1 and (r1["status"] == 200 or r2["status"] == 200)
        record("RES-01", "幂等性", "同一双击/超时的并发建任务只生成一个任务",
               dup_ok,
               f"statuses=[{r1['status']},{r2['status']}] task_ids={unique_ids} (共{len(unique_ids)}个)",
               "medium", "仅一个成功或返回同一 id")
        NOTES.append(f"concurrent add responses: [{r1['status']}, {r2['status']}], ids={unique_ids}")
        if not unique_ids:
            print("临时任务未创建，跳过后续并发写测试。")
            return 2

        tid = unique_ids[0]
        # 等待读取一致性
        time.sleep(0.4)
        bb = call("/api/bootstrap", token=boss_tok)["json"]
        t = task_by_id(bb, tid)
        if not t or not t.get("nodes"):
            print("临时任务/节点尚未可见，停止后续写测试。", tid)
            return 2
        node_id = t["nodes"][0]["id"]

        # 两个并发相同评论
        comment_body = TAG + "_重复评论"
        c1, c2 = parallel(
            lambda: call("/api/comment", {"task_id": tid, "body": comment_body}, token=member_tok),
            lambda: call("/api/comment", {"task_id": tid, "body": comment_body}, token=member_tok),
        )
        c_ids = [r["json"].get("id") for r in (c1, c2) if isinstance(r["json"], dict) and r["json"].get("id")]
        rows = call(f"/api/comments?task_id={tid}", token=boss_tok)["json"]
        same = [x for x in rows if x.get("body") == comment_body] if isinstance(rows, list) else []
        record("RES-02", "幂等性", "同一评论并发/双击提交只保存一条",
               len(same) == 1 and len(c_ids) == 1,
               f"statuses=[{c1['status']},{c2['status']}] comment_ids={c_ids} rows_for_same_body={len(same)}",
               "medium", "1 条")

        # 两个并发完成同一节点
        n1, n2 = parallel(
            lambda: call("/api/node/toggle", {"id": node_id, "done": True}, token=member_tok),
            lambda: call("/api/node/toggle", {"id": node_id, "done": True}, token=member_tok),
        )
        time.sleep(0.3)
        bb2 = call("/api/bootstrap", token=boss_tok)["json"]
        t2 = task_by_id(bb2, tid) or {}
        node_after = next((n for n in t2.get("nodes", []) if n.get("id") == node_id), {})
        all_ok = n1["status"] == 200 and n2["status"] == 200 and node_after.get("done") is True
        record("RES-03", "并发一致性", "两成员/两次并发完成同一节点无 5xx 且最终为已完成",
               all_ok, f"statuses=[{n1['status']},{n2['status']}] final_done={node_after.get('done')}", "low", "200 且最终 done=true")
        # 并发状态变更：最后写入者覆盖是本次观察项，无冲突检测不算崩溃。
        s1, s2 = parallel(
            lambda: call("/api/task/status", {"id": tid, "status": "doing"}, token=member_tok),
            lambda: call("/api/task/status", {"id": tid, "status": "review"}, token=member_tok),
        )
        time.sleep(0.3)
        bb3 = call("/api/bootstrap", token=boss_tok)["json"]
        t3 = task_by_id(bb3, tid) or {}
        record("RES-04", "并发一致性（观察）", "两个并发状态修改都被接受且最终为其中一值",
               s1["status"] == 200 and s2["status"] == 200 and t3.get("status") in ("doing", "review"),
               f"statuses=[{s1['status']},{s2['status']}] final={t3.get('status')}；无版本号/冲突提示，后写覆盖先写",
               "", "无 5xx；记录 last-write-wins 风险")
    finally:
        # 清理所有临时任务（按标签全量兜底）
        cur = call("/api/bootstrap", token=boss_tok)
        cur_tasks = cur["json"].get("tasks", []) if isinstance(cur["json"], dict) else []
        cleanup_ids = sorted(set(ids) | {t["id"] for t in cur_tasks if str(t.get("title", "")).startswith(TAG)})
        for cid in cleanup_ids:
            dr = call("/api/task/delete", {"id": cid}, token=boss_tok)
            print("cleanup delete", cid, dr["status"], dr["text"][:80])
        after = call("/api/bootstrap", token=boss_tok)["json"]
        left = [t["id"] for t in after.get("tasks", []) if str(t.get("title", "")).startswith(TAG)]
        record("CLEAN-01", "清理", "临时任务全部删除，任务总数回到基线",
               not left and len(after.get("tasks", [])) == baseline,
               f"left={left} tasks={len(after.get('tasks', []))} baseline={baseline}", "blocker")
        orphan = {}
        for cid in cleanup_ids:
            ar = call(f"/api/activity?task_id={cid}", token=boss_tok)
            rows = ar["json"] if isinstance(ar["json"], list) else []
            orphan[cid] = {"count": len(rows), "actions": [r.get("action") for r in rows]}
        NOTES.append(f"orphan activity after cleanup: {orphan}")
        print("orphan activity after cleanup:", json.dumps(orphan, ensure_ascii=False)[:1200])
        total_orphans = sum(v["count"] for v in orphan.values())
        record("CLEAN-02", "数据一致性", "删除任务后不留下指向已删除任务的动态记录",
               total_orphans == 0, f"orphan_rows={total_orphans} by_task={ {k: v['count'] for k, v in orphan.items()} }", "medium", "0")
        after_act = call("/api/activity", token=boss_tok)
        if isinstance(after_act["json"], list):
            NOTES.append(f"boss global activity rows after test={len(after_act['json'])}")

    save()
    fails = [r for r in RESULTS if not r["pass"]]
    print(f"\nSUMMARY: {len(RESULTS)-len(fails)}/{len(RESULTS)} PASS; FAIL={len(fails)}")
    for r in fails:
        print(" -", r["id"], r["severity"], r["name"], "|", r["detail"])
    return 0 if not fails else 1


def save():
    payload = {"base": BASE, "run": RUN, "tag": TAG, "results": RESULTS, "notes": NOTES}
    (OUT / "resilience_qa.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    try:
        rc = main()
    finally:
        # 如果中途异常（非 return），尽力清理同标签任务，避免 QA 数据残留。
        try:
            tok, _ = login(*ACCOUNTS["boss"])
            if tok:
                boot = call("/api/bootstrap", token=tok)
                if isinstance(boot.get("json"), dict):
                    for t in boot["json"].get("tasks", []):
                        if str(t.get("title", "")).startswith(TAG):
                            dr = call("/api/task/delete", {"id": t["id"]}, token=tok)
                            print("emergency cleanup", t.get("id"), dr["status"])
        except Exception as e:  # noqa: BLE001
            print("emergency cleanup error:", repr(e))
        save()
    sys.exit(rc)
