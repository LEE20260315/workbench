#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上线前 API 冒烟 / 权限 / 验证测试（只创建 ZZZ_QA 临时任务并在 finally 中清理）。

运行：python tests/prelaunch/api_qa.py
输出：qa/artifacts/api_qa.json
"""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from qa_accounts import account

BASE = "https://your-workbench.example"
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "qa" / "artifacts"
OUT.mkdir(parents=True, exist_ok=True)
RUN = datetime.now().strftime("%m%d-%H%M%S")
TAG = "ZZZ_QA_" + RUN

ACCOUNTS = {
    "boss": account("负责人", "WB_QA_BOSS"),
    "a": account("李嘉颖", "WB_QA_MEMBER_A"),
    "b": account("成员乙", "WB_QA_MEMBER_B"),
    "c": account("刘忠光", "WB_QA_MEMBER_C"),
}
RESULTS = []
NOTES = []


def record(cid, group, name, ok, detail="", severity="", expected=""):
    RESULTS.append(
        {
            "id": cid,
            "group": group,
            "name": name,
            "pass": bool(ok),
            "expected": expected,
            "detail": str(detail)[:500],
            "severity": severity,
        }
    )
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {cid} {group} · {name}" + (f" · {str(detail)[:160]}" if detail else ""))


def call(path, body=None, token=None, method=None, headers=None, timeout=30):
    h = {"Content-Type": "application/json", "User-Agent": "workbench-prelaunch-qa/1.0"}
    if token:
        h["Authorization"] = "Bearer " + token
    if headers:
        h.update(headers)
    m = method or ("POST" if body is not None else "GET")
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers=h, method=m)
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            status, rh = r.status, dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        status, rh = e.code, dict(e.headers)
    except Exception as e:  # noqa: BLE001 - report network errors as failed probes
        return {"status": -1, "json": {}, "text": repr(e), "elapsed_ms": round((time.perf_counter() - start) * 1000)}
    text = raw.decode("utf-8", "replace")
    try:
        js = json.loads(text) if text else {}
    except json.JSONDecodeError:
        js = {}
    return {"status": status, "json": js, "text": text, "headers": rh, "elapsed_ms": round((time.perf_counter() - start) * 1000)}


def login(name, code):
    r = call("/api/login", {"name": name, "code": code})
    tok = r["json"].get("token") if isinstance(r["json"], dict) else None
    return tok, r


def task_by_id(bootstrap, tid):
    return next((x for x in bootstrap.get("tasks", []) if x.get("id") == tid), None)


def main():
    tokens = {}
    profiles = {}
    for key, (name, code) in ACCOUNTS.items():
        tok, login_res = login(name, code)
        tokens[key] = tok
        profiles[key] = {"name": name, "status": login_res["status"]}
        print(f"login {key}: status={login_res['status']} token={'yes' if tok else 'no'}")
    record("AUTH-01", "认证", "负责人账号可登录", bool(tokens["boss"]), f"HTTP {profiles['boss']['status']}", "blocker")
    record("AUTH-02", "认证", "普通成员账号可登录", bool(tokens["a"]), f"HTTP {profiles['a']['status']}", "blocker")
    if not tokens["boss"] or not tokens["a"]:
        save()
        print("无法建立登录基线，停止写操作测试。")
        return 2

    boss = tokens["boss"]
    member = tokens["a"]

    # ---------- baseline / smoke ----------
    anon = call("/api/bootstrap")
    record("AUTH-03", "认证", "未登录访问 bootstrap 被拒", anon["status"] == 401, f"HTTP {anon['status']}", "high", "401")
    tampered = boss[:-4] + ("AAAA" if boss[-4:] != "AAAA" else "BBBB")
    tampered_res = call("/api/bootstrap", token=tampered)
    record("AUTH-04", "认证", "篡改令牌被拒", tampered_res["status"] == 401, f"HTTP {tampered_res['status']}", "high", "401")
    bad = call("/api/login", {"name": ACCOUNTS["boss"][0], "code": "QA-WRONG-" + RUN})
    record("AUTH-05", "认证", "错误口令被拒", bad["status"] == 401, f"HTTP {bad['status']}", "high", "401")

    for path in ("/server.js", "/package.json"):
        r = call(path)
        record("INFO-01", "信息暴露", f"静态源文件 {path} 不应可下载", r["status"] == 404, f"HTTP {r['status']} len={len(r['text'])}", "medium", "404")
    home = call("/")
    record("SMOKE-01", "冒烟", "首页可访问且包含登录入口", home["status"] == 200 and "login" in home["text"], f"HTTP {home['status']} len={len(home['text'])}", "blocker")
    headers_lower = {k.lower(): v for k, v in home.get("headers", {}).items()}
    missing_sec = [h for h in ("x-content-type-options", "referrer-policy", "permissions-policy") if h not in headers_lower]
    record("SMOKE-02", "冒烟", "基础安全响应头齐全", not missing_sec, "缺少: " + ", ".join(missing_sec) if missing_sec else "齐全", "low")

    b0 = call("/api/bootstrap", token=boss)
    m0 = call("/api/bootstrap", token=member)
    bt, mt = b0["json"], m0["json"]
    record("SMOKE-03", "冒烟", "负责人 bootstrap 返回 200 且结构完整", b0["status"] == 200 and bt.get("role") == "boss" and isinstance(bt.get("tasks"), list) and isinstance(bt.get("members"), list), f"HTTP {b0['status']} tasks={len(bt.get('tasks', []))} members={len(bt.get('members', []))}", "blocker")
    record("SMOKE-04", "冒烟", "成员 bootstrap 返回 200 且为成员角色", m0["status"] == 200 and mt.get("role") == "member" and not mt.get("isBoss"), f"HTTP {m0['status']} role={mt.get('role')} tasks={len(mt.get('tasks', []))}", "blocker")
    baseline_tasks = len(bt.get("tasks", []))
    baseline_members = len(bt.get("members", []))
    baseline_comment_total = sum(t.get("comment_count", 0) for t in bt.get("tasks", []))
    NOTES.append(f"baseline tasks={baseline_tasks} members={baseline_members} comment_total={baseline_comment_total}")
    boss_id = bt.get("me")
    member_id = mt.get("me")

    # response time sample (read-only)
    lat = [call("/api/bootstrap", token=boss)["elapsed_ms"] for _ in range(8)]
    lat_sorted = sorted(lat)
    record("PERF-01", "性能", "bootstrap 响应时间中位数 < 1500ms", lat_sorted[len(lat_sorted) // 2] < 1500, f"sample={lat} median={lat_sorted[len(lat_sorted) // 2]}ms", "low")

    # ---------- member isolation (read-only) ----------
    own_ids = {t["id"] for t in mt.get("tasks", [])}
    allowed = set()
    for t in mt.get("tasks", []):
        allowed.add(t["id"])
    foreign_tasks = [t for t in bt.get("tasks", []) if t["id"] not in own_ids]
    foreign = foreign_tasks[0] if foreign_tasks else None
    others_leak = [m for m in mt.get("members", []) if m.get("id") != member_id and ("email" in m)]
    record("ISO-01", "权限隔离", "成员 bootstrap 不含他人邮箱", not others_leak, f"leaked={len(others_leak)}", "high")
    record("ISO-02", "权限隔离", "成员 bootstrap 只返回与本人相关的任务", len(mt.get("tasks", [])) < baseline_tasks and len(mt.get("tasks", [])) > 0, f"member={len(mt.get('tasks', []))} boss={baseline_tasks}", "high")
    # every returned task must have me as owner (task_members) or node assignee
    bad_scope = []
    for t in mt.get("tasks", []):
        if member_id not in (t.get("owners") or []) and not any(n.get("member_id") == member_id for n in t.get("nodes", [])):
            bad_scope.append(t.get("id"))
    record("ISO-03", "权限隔离", "成员返回的每个任务均有本人参与关系", not bad_scope, f"unrelated_returned={bad_scope}", "high")

    # global activity leak (read-only)
    act = call("/api/activity", token=member)
    act_rows = act["json"] if isinstance(act["json"], list) else []
    act_task_ids = {a.get("task_id") for a in act_rows if a.get("task_id")}
    leaked_activity = sorted(act_task_ids - own_ids)
    record("ISO-04", "权限隔离", "成员不能读取全公司动态/未参与任务动态", act["status"] in (400, 403, 404) or not leaked_activity, f"HTTP {act['status']} rows={len(act_rows)} task_ids={len(act_task_ids)} outside_my_tasks={len(leaked_activity)}", "high", "仅返回有权任务动态")

    # ---------- temp task: cross-user write/read checks ----------
    created_id = None
    owner_comment_id = None
    orphan_comment_id = None
    created = call(
        "/api/task/add",
        {
            "title": TAG + "_API",
            "category": "其他",
            "priority": "中",
            "owners": [boss_id],
            "collaborators": [],
            "nodes": [{"name": TAG + "_节点", "member_id": boss_id}],
            "description": "上线前 QA 临时任务；验证后自动删除",
            "links": [],
        },
        token=boss,
    )
    created_id = created["json"].get("task_id") if isinstance(created["json"], dict) else None
    record("CRUD-01", "核心流程", "负责人可创建带节点的临时任务", created["status"] == 200 and bool(created_id), f"HTTP {created['status']} task_id={created_id}", "blocker")
    try:
        if not created_id:
            return 2
        bb = call("/api/bootstrap", token=boss)["json"]
        mb = call("/api/bootstrap", token=member)["json"]
        t_boss = task_by_id(bb, created_id) or {}
        t_mem = task_by_id(mb, created_id)
        record("CRUD-02", "核心流程", "新任务在负责人端可见且带节点", bool(t_boss) and len(t_boss.get("nodes", [])) == 1 and t_boss.get("title") == TAG + "_API", f"nodes={len(t_boss.get('nodes', []))}", "high")
        record("ISO-05", "权限隔离", "无关成员 bootstrap 看不到该临时任务", t_mem is None, f"visible={bool(t_mem)}", "high")
        node_id = t_boss["nodes"][0]["id"]

        c_owner = call("/api/comment", {"task_id": created_id, "body": TAG + "_负责人私密评论"}, token=boss)
        owner_comment_id = c_owner["json"].get("id") if isinstance(c_owner["json"], dict) else None
        record("CRUD-03", "核心流程", "负责人可给任务添加评论", c_owner["status"] == 200 and bool(owner_comment_id), f"HTTP {c_owner['status']}", "high")

        # nonparticipant direct read / write
        c_read = call(f"/api/comments?task_id={created_id}", token=member)
        c_rows = c_read["json"] if isinstance(c_read["json"], list) else []
        record("ISO-06", "权限隔离", "无关成员不能直接读取该任务评论", c_read["status"] in (403, 404), f"HTTP {c_read['status']} rows={len(c_rows)}", "critical", "403/404")
        c_write = call("/api/comment", {"task_id": created_id, "body": TAG + "_越权写入"}, token=member)
        record("ISO-07", "权限隔离", "无关成员不能给该任务写评论", c_write["status"] == 403, f"HTTP {c_write['status']} body={c_write['text'][:80]}", "critical", "403")
        c_read2 = call(f"/api/comments?task_id={created_id}", token=boss)
        rows2 = c_read2["json"] if isinstance(c_read2["json"], list) else []
        injected = [c for c in rows2 if c.get("body") == TAG + "_越权写入"]
        record("ISO-08", "权限隔离", "越权评论应未落库（负责人视角）", not injected, f"unauthorized_rows={len(injected)} total_rows={len(rows2)}", "critical")

        a_read = call(f"/api/activity?task_id={created_id}", token=member)
        a_rows = a_read["json"] if isinstance(a_read["json"], list) else []
        record("ISO-09", "权限隔离", "无关成员不能读取该任务的动态记录", a_read["status"] in (403, 404), f"HTTP {a_read['status']} rows={len(a_rows)}", "high", "403/404")

        own = call("/api/node/toggle", {"id": node_id, "done": True}, token=member)
        record("ISO-10", "越权写保护", "成员不能勾选他人节点", own["status"] == 403, f"HTTP {own['status']}", "critical", "403")
        st = call("/api/task/status", {"id": created_id, "status": "doing"}, token=member)
        record("ISO-11", "越权写保护", "无关成员不能改任务状态", st["status"] == 403, f"HTTP {st['status']}", "critical", "403")
        pin = call("/api/task/pin", {"id": created_id, "pinned": True}, token=member)
        record("ISO-12", "越权写保护", "成员不能置顶任务", pin["status"] == 403, f"HTTP {pin['status']}", "high", "403")
        upd = call("/api/task/update", {"id": created_id, "title": "hacked"}, token=member)
        record("ISO-13", "越权写保护", "成员不能编辑任务", upd["status"] == 403, f"HTTP {upd['status']}", "critical", "403")
        dele = call("/api/task/delete", {"id": created_id}, token=member)
        record("ISO-14", "越权写保护", "成员不能删除任务", dele["status"] == 403, f"HTTP {dele['status']}", "critical", "403")
        add_m = call("/api/member/add", {"name": TAG + "_非法成员"}, token=member)
        record("ISO-15", "越权写保护", "成员不能添加账号", add_m["status"] == 403, f"HTTP {add_m['status']}", "critical", "403")
        upd_m = call("/api/member/update", {"member_id": boss_id, "role": "member"}, token=member)
        record("ISO-16", "越权写保护", "成员不能修改他人角色", upd_m["status"] == 403, f"HTTP {upd_m['status']}", "critical", "403")
        pend = call("/api/pending", token=member)
        record("ISO-17", "越权写保护", "成员不能读取全量待发送清单", pend["status"] == 403, f"HTTP {pend['status']}", "high", "403")
        conf = call("/api/confirm", {"member_id": member_id, "channel": "email", "status": "sent"}, token=member)
        record("ISO-18", "越权写保护", "成员不能伪造发信确认", conf["status"] == 403, f"HTTP {conf['status']}", "high", "403")
        reset = call("/api/confirm/reset", {}, token=member)
        record("ISO-19", "越权写保护", "成员不能重置当日发信记录", reset["status"] == 403, f"HTTP {reset['status']}", "high", "403")
        if owner_comment_id:
            dc = call("/api/comment/delete", {"id": owner_comment_id}, token=member)
            record("ISO-20", "越权写保护", "成员不能删除他人评论", dc["status"] == 403, f"HTTP {dc['status']}", "high", "403")

        # member reminder scope
        rem = call("/api/reminders/preview", token=member)
        rem_items = rem["json"].get("items", []) if isinstance(rem["json"], dict) else []
        wrong_people = [i.get("name") for i in rem_items if i.get("name") != ACCOUNTS["a"][0]]
        record("REM-01", "提醒", "成员提醒预览只包含本人", rem["status"] == 200 and not wrong_people, f"HTTP {rem['status']} items={len(rem_items)} others={wrong_people}", "high")

        # validation
        v1 = call("/api/task/add", {"title": "   ", "owners": [boss_id]}, token=boss)
        record("VAL-01", "输入校验", "空标题被拒", v1["status"] == 400, f"HTTP {v1['status']}", "medium", "400")
        v2 = call("/api/task/status", {"id": created_id, "status": "bogus"}, token=boss)
        record("VAL-02", "输入校验", "非法任务状态被拒", v2["status"] == 400, f"HTTP {v2['status']}", "medium", "400")
        v3 = call("/api/comment", {"task_id": created_id, "body": "   "}, token=boss)
        record("VAL-03", "输入校验", "空评论被拒", v3["status"] == 400, f"HTTP {v3['status']}", "medium", "400")
        v4 = call("/api/comment", {"task_id": 999999999, "body": "x"}, token=boss)
        record("VAL-04", "输入校验", "向不存在的任务写评论返回客户端错误且不泄露内部错误", v4["status"] in (400, 403, 404), f"HTTP {v4['status']} body={v4['text'][:120]}", "medium", "400/403/404")
        if v4["status"] == 200 and isinstance(v4["json"], dict):
            orphan_comment_id = v4["json"].get("id")

        # login throttle on a non-existent name only, never a real account
        fake = "QA_NO_SUCH_USER_" + RUN
        statuses = []
        for _ in range(15):
            statuses.append(call("/api/login", {"name": fake, "code": "x"})["status"])
        record("AUTH-06", "认证", "同一 IP+姓名 连续失败后触发节流", statuses[-1] == 429 and 429 in statuses, f"statuses={statuses}", "medium", "15 次内出现 429")
        # x-forwarded-for is commonly overwritten by an edge; record behavior only
        byp = [call("/api/login", {"name": fake, "code": "x"}, headers={"X-Forwarded-For": f"203.0.113.{i}"})["status"] for i in range(3)]
        NOTES.append(f"rate-limit with spoofed X-Forwarded-For returned {byp}")
        record("AUTH-07", "认证", "伪造 X-Forwarded-For 不应绕过登录节流", all(x == 429 for x in byp), f"statuses={byp}", "low", "均 429")
    finally:
        if created_id:
            deleted = call("/api/task/delete", {"id": created_id}, token=boss)
            print("cleanup delete:", deleted["status"], deleted["text"][:100])
        if orphan_comment_id:
            od = call("/api/comment/delete", {"id": orphan_comment_id}, token=boss)
            print("cleanup orphan comment:", orphan_comment_id, od["status"], od["text"][:100])
        after = call("/api/bootstrap", token=boss)
        at = after["json"]
        remaining = [t for t in at.get("tasks", []) if t.get("id") == created_id]
        leftover_tag = [t.get("id") for t in at.get("tasks", []) if str(t.get("title", "")).startswith(TAG)]
        c_left = call(f"/api/comments?task_id={created_id}", token=boss) if created_id else {"status": 0, "json": []}
        a_left = call(f"/api/activity?task_id={created_id}", token=boss) if created_id else {"status": 0, "json": []}
        record("CLEAN-01", "清理", "临时任务及节点已清理", created_id is None or (not remaining and not leftover_tag), f"remaining={len(remaining)} left_tag={leftover_tag} tasks={len(at.get('tasks', []))}/{baseline_tasks}", "blocker")
        c_left_rows = c_left.get("json") if isinstance(c_left.get("json"), list) else []
        a_left_rows = a_left.get("json") if isinstance(a_left.get("json"), list) else []
        record("CLEAN-02", "清理", "临时任务评论已级联清理", not c_left_rows, f"comments={len(c_left_rows)}", "medium")
        record("CLEAN-03", "数据一致性", "删除任务不应留下指向已删除任务的孤儿动态", not a_left_rows, f"activity={len(a_left_rows)} rows={[r.get('action') for r in a_left_rows]}", "medium", "0")
        NOTES.append(f"after cleanup tasks={len(at.get('tasks', []))} expected={baseline_tasks}")
    save()
    fails = [r for r in RESULTS if not r["pass"]]
    print(f"\nSUMMARY: {len(RESULTS)-len(fails)}/{len(RESULTS)} PASS; FAIL={len(fails)}")
    for r in fails:
        print("  -", r["id"], r["severity"], r["name"], "|", r["detail"])
    return 0 if not fails else 1


def save():
    payload = {"base": BASE, "run": RUN, "tag": TAG, "results": RESULTS, "notes": NOTES}
    (OUT / "api_qa.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
