#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上线前提醒邮件链路回归（完全本地：假 HTTP API + 假 SMTP，不连接真实服务）。

运行：python tests/prelaunch/mail_check.py
输出：qa/artifacts/mail_check.json
"""
import contextlib
import importlib.util
import io
import json
import shutil
import smtplib
import tempfile
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "qa" / "artifacts"
OUT.mkdir(parents=True, exist_ok=True)
SRC = ROOT / "sender" / "send_daily.py"
TODAY = "2026-12-23"
RESULTS = []


def record(cid, name, ok, detail="", severity="medium"):
    RESULTS.append({"id": cid, "name": name, "pass": bool(ok), "detail": str(detail)[:1200], "severity": severity})
    print(f"[{'PASS' if ok else 'FAIL'}] {cid} {name} · {str(detail)[:300]}")


def _mime_parts(raw):
    import email
    from email.header import decode_header, make_header
    m = email.message_from_string(raw)
    subj = str(make_header(decode_header(m.get("Subject") or "")))
    payload = m.get_payload(decode=True)
    body = payload.decode(m.get_content_charset() or "utf-8", "replace") if payload is not None else (m.get_payload() or "")
    return subj, body


def item(mid, name, email, entries=None):
    return {
        "member_id": mid, "name": name, "email": email,
        "entries": entries if entries is not None else [{"type": "node", "cat": "会务", "task": "会务接待", "node": "场地确认", "tag": "今天截止", "overdue": False}],
        "content": "fallback",
    }


class FakeApi:
    """本地假工作台 API：登录 / 待发送清单 / 确认。状态保存在内存。"""

    def __init__(self):
        self.items = []
        self.extra_items = None      # /api/pending?channel=extra 的独立清单（None → 复用 items）
        self.report = None           # /api/report/weekly 返回值
        self.today = TODAY
        self.confirm_fail = 0       # 接下来 N 次 /api/confirm 返回 500
        self.confirm_ok_false = False
        self.login_fail = False
        self.pending_fail = False
        self.confirmed = set()
        self.calls = []
        self.lock = threading.Lock()
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code, obj):
                raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _auth_ok(self):
                return self.headers.get("Authorization") == "Bearer test-token"

            def do_GET(self):
                with api.lock:
                    api.calls.append(("GET", self.path, None, self.headers.get("Authorization")))
                if self.path.startswith("/api/report/weekly"):
                    if not self._auth_ok():
                        return self._send(401, {"error": "unauthorized"})
                    return self._send(200, api.report or {"from": "", "to": "", "done": [], "overdue": [],
                                                          "due_next_week": [], "counts": {"done": 0, "overdue": 0, "due_next_week": 0}})
                if not (self.path == "/api/pending" or self.path.startswith("/api/pending?channel=")):
                    return self._send(404, {"error": "not found"})
                if not self._auth_ok():
                    return self._send(401, {"error": "unauthorized"})
                if api.pending_fail:
                    return self._send(503, {"error": "pending temporarily unavailable"})
                want_extra = self.path.endswith("channel=extra")
                with api.lock:
                    src = (api.extra_items if (want_extra and api.extra_items is not None) else api.items)
                    out = [it for it in src if it["member_id"] not in api.confirmed]
                return self._send(200, {"today": api.today, "items": out})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else {}
                except Exception:
                    body = None
                with api.lock:
                    api.calls.append(("POST", self.path, body, self.headers.get("Authorization")))
                if self.path == "/api/login":
                    if api.login_fail:
                        return self._send(401, {"error": "bad login"})
                    return self._send(200, {"token": "test-token", "user": {"id": 99, "name": "负责人", "role": "boss"}})
                if self.path == "/api/confirm":
                    if not self._auth_ok():
                        return self._send(401, {"error": "unauthorized"})
                    if not isinstance(body, dict) or "member_id" not in body:
                        return self._send(400, {"error": "member_id required"})
                    with api.lock:
                        if api.confirm_fail > 0:
                            api.confirm_fail -= 1
                            return self._send(500, {"error": "confirm write failed"})
                        if api.confirm_ok_false:
                            return self._send(200, {"ok": False})
                        api.confirmed.add(body["member_id"])
                    return self._send(200, {"ok": True})
                return self._send(404, {"error": "not found"})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class SenderEnv:
    """在临时目录复制一份 sender 代码与配置，确保测试绝不读写仓库/生产配置。"""

    def __init__(self, api, *, smtp_config=True, extra=None):
        self.api = api
        self.td = tempfile.TemporaryDirectory(prefix="wb-sender-test-")
        self.dir = Path(self.td.name)
        shutil.copy2(SRC, self.dir / "send_daily.py")
        self.cfg = {"site": self.api.url, "boss_name": "负责人", "boss_code": "test-code"}
        if smtp_config:
            self.cfg.update({"smtp_host": "fake.smtp", "smtp_port": 465, "smtp_user": "bot@test.local", "smtp_pass": "secret"})
        if extra:
            self.cfg.update(extra)
        self.write_cfg()

    def write_cfg(self):
        (self.dir / "reminder_config.json").write_text(json.dumps(self.cfg, ensure_ascii=False), encoding="utf-8")

    @property
    def state_path(self):
        return self.dir / "send_state.json"

    def read_state(self):
        if not self.state_path.exists():
            return None
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def load_module(self):
        spec = importlib.util.spec_from_file_location("send_daily_test_%d" % id(self), self.dir / "send_daily.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def run(self, args, *, smtp_fail=0):
        mod = self.load_module()
        mailbox = []
        instances = []
        fail_left = [smtp_fail]

        class FakeSMTP:
            def __init__(self, host, port, timeout=30):
                instances.append((host, port, timeout))
                self.host = host

            def login(self, user, password):
                return None

            def sendmail(self, from_addr, to_addrs, msg):
                if fail_left[0] > 0:
                    fail_left[0] -= 1
                    raise smtplib.SMTPException("simulated smtp failure")
                mailbox.append({"from": from_addr, "to": list(to_addrs), "msg": msg})

            def quit(self):
                return None

        orig = mod.smtplib.SMTP_SSL
        mod.smtplib.SMTP_SSL = FakeSMTP
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = mod.main(args)
        finally:
            mod.smtplib.SMTP_SSL = orig
        return {"code": code, "out": out.getvalue(), "err": err.getvalue(), "mailbox": mailbox,
                "instances": instances, "state": self.read_state()}

    def close(self):
        self.td.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def html_check(api):
    """直接载入模块检查 HTML 转义，包含站点地址中的引号/尖括号攻击。"""
    with SenderEnv(api) as env:
        mod = env.load_module()
        payload = '<img src=x onerror="alert(1)">&<script>alert(2)</script>'
        evil_site = 'https://workbench.test/?a=1&b=" onmouseover="alert(3)"><script>alert(4)</script>'
        html = mod.render_html(payload, TODAY, [
            {"type": "node", "cat": payload, "task": payload, "node": payload, "tag": payload, "overdue": True},
            {"type": "task", "cat": payload, "task": payload, "tag": payload, "overdue": True},
        ], evil_site)
        ok = ("<img" not in html and "<script>" not in html and "&lt;img" in html and "&amp;" in html
              and 'onmouseover="alert' not in html and "&quot;" in html and "&lt;script&gt;alert(4)" in html)
        record("MAIL-02", "邮件 HTML 对任务、节点、状态与站点地址全部转义（含引号）", ok,
               f"raw_img={'<img' in html}; raw_script={'<script>' in html}; site_quoted_escaped={'&quot;' in html}")


def main():
    api = FakeApi()
    try:
        # 1. 合法 dry-run：只走 HTTP，不使用 SMTP、不写状态，即使配置没有 SMTP 字段也能跑。
        with SenderEnv(api, smtp_config=False) as env:
            api.calls.clear(); api.items = [item(1, "负责人", "a@test.local"), item(2, "成员乙", "b@test.local")]
            r = env.run(["--dry-run"])
            posts = [c for c in api.calls if c[0] == "POST"]
            ok = (r["code"] == 0 and "管线正常" in r["out"] and "[dry-run]" in r["out"]
                  and not r["instances"] and not env.state_path.exists()
                  and any(c[1] == "/api/login" for c in posts) and all(c[1] != "/api/confirm" for c in posts))
            record("MAIL-01", "--dry-run 可取清单并渲染，但不进 SMTP、不确认、不写发送状态", ok,
                   f"exit={r['code']}; smtp_init={len(r['instances'])}; state_exists={env.state_path.exists()}; stderr={r['err'].strip()[-160:]!r}", "high")

        html_check(api)

        # 2. 参数 fail-closed：无参数、拼错参数、多参数都退出 2，且绝不碰 HTTP/SMTP。
        with SenderEnv(api, smtp_config=False) as env:
            cases = [([], "no args"), (["--dryrun"], "typo"), (["--dry-run", "--send"], "multiple"), (["send"], "bare word")]
            details = []
            ok_all = True
            for args, label in cases:
                api.calls.clear()
                r = env.run(args)
                good = (r["code"] == 2 and not r["instances"] and not api.calls and not env.state_path.exists())
                ok_all = ok_all and good
                details.append(f"{label}: exit={r['code']}, calls={len(api.calls)}, smtp={len(r['instances'])}")
            record("MAIL-03", "缺少/拼错/多个参数均直接退出码 2，不会误入正式发送", ok_all, "; ".join(details), "high")

        # 3. 正常发送 + 确认；默认 summary_mode=issues（无异常不发汇总回执，减少负责人收到的邮件噪音）。
        api.calls.clear(); api.items = [item(1, "负责人", "boss@test.local"), item(2, "成员乙", "tang@test.local")]
        api.confirmed.clear(); api.confirm_fail = 0; api.confirm_ok_false = False
        with SenderEnv(api, extra={"owner_email": "owner@test.local"}) as env:
            r = env.run(["--send"])
            tos = [m["to"][0] for m in r["mailbox"]]
            confirms = [c[2]["member_id"] for c in api.calls if c[1] == "/api/confirm"]
            ok = (r["code"] == 0 and sorted(tos) == ["boss@test.local", "tang@test.local"]
                  and sorted(confirms) == [1, 2] and r["state"] == {})
            record("MAIL-04", "--send 正常发送两封提醒并逐个确认、状态清空；默认无异常不发汇总回执", ok,
                   f"exit={r['code']}; to={tos}; confirms={confirms}; state={r['state']}; stderr={r['err'].strip()[-160:]!r}", "high")

        # 4. SMTP 已成功但确认失败：首次不标记已确认、写 unconfirmed；第二次只补确认，绝不重发邮件。
        api.items = [item(7, "王强", "wang@test.local")]
        api.confirmed.clear()
        api.calls.clear()
        api.confirm_fail = 1
        with SenderEnv(api) as env:
            r1 = env.run(["--send"])
            state1 = r1["state"] or {}
            key = f"{TODAY}|7|email"
            first_ok = (r1["code"] == 1 and len(r1["mailbox"]) == 1 and state1.get(key, {}).get("status") == "unconfirmed")
            r2 = env.run(["--send"])
            confirms = [c for c in api.calls if c[1] == "/api/confirm"]
            second_ok = (r2["code"] == 0 and len(r2["mailbox"]) == 0 and len(confirms) == 2
                         and api.confirmed == {7} and r2["state"] == {})
            record("MAIL-05", "SMTP 已成功但确认失败：下次只补确认、不重发邮件", first_ok and second_ok,
                   f"run1: exit={r1['code']}, mails={len(r1['mailbox'])}, state={state1.get(key, {}).get('status')}; "
                   f"run2: exit={r2['code']}, mails={len(r2['mailbox'])}, confirms={len(confirms)}, state={r2['state']}", "high")
    finally:
        api.close()
    try:
        # 5. 确认持续失败：第二次依然只补确认，不重发。
        api2 = FakeApi(); api2.items = [item(8, "持续失败", "fail@test.local")]; api2.confirm_fail = 99
        try:
            with SenderEnv(api2) as env:
                a = env.run(["--send"]); b = env.run(["--send"])
                ok = (a["code"] == 1 and len(a["mailbox"]) == 1 and b["code"] == 1 and len(b["mailbox"]) == 0
                      and (b["state"] or {}).get(f"{TODAY}|8|email", {}).get("status") == "unconfirmed")
                record("MAIL-06", "确认持续失败时重复运行仍不重发，并保持未确认状态", ok,
                       f"run1 mails={len(a['mailbox'])}, run2 mails={len(b['mailbox'])}, run2 exit={b['code']}")
        finally:
            api2.close()

        # 6. /api/confirm 返回 HTTP 200 但 {ok:false}，也不能当作确认成功。
        api3 = FakeApi(); api3.items = [item(9, "假成功", "okfalse@test.local")]; api3.confirm_ok_false = True
        try:
            with SenderEnv(api3) as env:
                a = env.run(["--send"])
                ok = (a["code"] == 1 and len(a["mailbox"]) == 1
                      and (a["state"] or {}).get(f"{TODAY}|9|email", {}).get("status") == "unconfirmed")
                record("MAIL-07", "/api/confirm 返回非 ok 时按失败处理并留待补确认", ok,
                       f"exit={a['code']}; state={a['state']}; mails={len(a['mailbox'])}")
        finally:
            api3.close()

        # 7. SMTP 明确失败不占位：状态回滚，下一次可以重试并成功。
        api4 = FakeApi(); api4.items = [item(10, "重试", "retry@test.local")]
        try:
            with SenderEnv(api4) as env:
                a = env.run(["--send"], smtp_fail=1)
                b = env.run(["--send"])
                ok = (a["code"] == 1 and len(a["mailbox"]) == 0 and a["state"] == {}
                      and b["code"] == 0 and len(b["mailbox"]) == 1 and b["state"] == {})
                record("MAIL-08", "SMTP 明确失败会回滚状态，下次重试可成功", ok,
                       f"run1 exit={a['code']}, mails={len(a['mailbox'])}, state={a['state']}; run2 exit={b['code']}, mails={len(b['mailbox'])}")
        finally:
            api4.close()

        # 8. 上次发送中断（状态 sending）或状态文件损坏：失败关闭，不自动重发。
        api5 = FakeApi(); api5.items = [item(11, "中断", "crash@test.local")]
        try:
            with SenderEnv(api5) as env:
                env.state_path.write_text(json.dumps({f"{TODAY}|11|email": {"status": "sending", "member_id": 11, "name": "中断"}}), encoding="utf-8")
                a = env.run(["--send"])
                with SenderEnv(api5) as env2:
                    env2.state_path.write_text("not-json", encoding="utf-8")
                    b = env2.run(["--send"])
                ok = (a["code"] == 1 and len(a["mailbox"]) == 0 and b["code"] == 1 and len(b["mailbox"]) == 0
                      and "状态" in (b["out"] + b["err"]))
                record("MAIL-09", "上次发送结果不确定或状态文件损坏时失败关闭，不盲目重发", ok,
                       f"sending: exit={a['code']}, mails={len(a['mailbox'])}; corrupt: exit={b['code']}, mails={len(b['mailbox'])}")
        finally:
            api5.close()

        # 9. 登录/清单接口失败时干净退出 1，不初始化 SMTP。
        api6 = FakeApi(); api6.items = [item(12, "接口失败", "api@test.local")]; api6.pending_fail = True
        try:
            with SenderEnv(api6) as env:
                a = env.run(["--send"])
                ok = a["code"] == 1 and not a["instances"] and not a["mailbox"]
                record("MAIL-10", "待发送清单接口失败时退出 1，不连接 SMTP、不发送", ok,
                       f"exit={a['code']}; smtp_init={len(a['instances'])}")
        finally:
            api6.close()

        # 10. 自检模式只给 owner_email 发一封；标题与正文显著标注测试，不写业务确认/状态。
        api7 = FakeApi(); api7.items = []
        try:
            with SenderEnv(api7, extra={"owner_email": "owner@test.local"}) as env:
                a = env.run(["--test-self"])
                confirms = [c for c in api7.calls if c[1] == "/api/confirm"]
                subj, body = _mime_parts(a["mailbox"][0]["msg"]) if a["mailbox"] else ("", "")
                marked = "测试邮件" in subj and "不是真实待办" in body
                ok = (a["code"] == 0 and len(a["mailbox"]) == 1 and a["mailbox"][0]["to"] == ["owner@test.local"]
                      and not confirms and a["state"] is None and marked)
                record("MAIL-11", "--test-self 只给负责人发样例，标题/正文明确标测试，不写确认/状态", ok,
                       f"exit={a['code']}; to={[m['to'] for m in a['mailbox']]}; subj={subj!r}; marked={marked}; confirms={len(confirms)}")
        finally:
            api7.close()

        # 12. 空清单条目且无正文的数据异常：绝不发空邮件，返回非零并跳过确认。
        api9 = FakeApi(); api9.items = [item(20, "空数据", "empty@test.local")]
        api9.items[0]["entries"] = []; api9.items[0]["content"] = "   "
        try:
            with SenderEnv(api9, extra={"owner_email": "owner@test.local", "summary_mode": "off"}) as env:
                a = env.run(["--send"])
                ok = (a["code"] == 1 and a["mailbox"] == [] and not api9.confirmed and "空内容" in a["out"])
                record("MAIL-13", "条目与正文均为空时跳过发送、不发空邮件、不写确认", ok,
                       f"exit={a['code']}; mails={len(a['mailbox'])}; out={a['out'].strip()[-120:]!r}", "high")
        finally:
            api9.close()

        # 13. summary_mode：always 正常发回执；off 即使异常也不发回执；issues 异常时发回执并标"不是待办"。
        try:
            apiA = FakeApi(); apiA.items = [item(21, "甲", "a@test.local")]
            with SenderEnv(apiA, extra={"owner_email": "owner@test.local", "summary_mode": "always"}) as env:
                r = env.run(["--send"])
                always_ok = sorted(m["to"][0] for m in r["mailbox"]) == ["a@test.local", "owner@test.local"]
            apiB = FakeApi(); apiB.items = [item(22, "乙", "b@test.local")]; apiB.confirm_fail = 9
            with SenderEnv(apiB, extra={"owner_email": "owner@test.local", "summary_mode": "off"}) as env:
                r = env.run(["--send"])
                off_ok = [m["to"][0] for m in r["mailbox"]] == ["b@test.local"]
            apiC = FakeApi(); apiC.items = [item(23, "丙", "c@test.local")]; apiC.confirm_fail = 9
            with SenderEnv(apiC, extra={"owner_email": "owner@test.local"}) as env:
                r = env.run(["--send"])
                summaries = [m for m in r["mailbox"] if m["to"][0] == "owner@test.local"]
                if summaries:
                    sj, sb = _mime_parts(summaries[0]["msg"])
                    issues_ok = len(summaries) == 1 and "每日发信汇总" in sj and "不是待办" in sb and "丙" in sb
                else:
                    issues_ok = False
            ok = always_ok and off_ok and issues_ok
            record("MAIL-14", "summary_mode 三档语义：always 发 / off 不发 / issues 仅异常发且注明不是待办", ok,
                   f"always={always_ok}; off={off_ok}; issues={issues_ok}", "medium")
        except Exception as e:
            record("MAIL-14", "summary_mode 三档语义", False, repr(e), "medium")

        # 11b. HTML 模板渲染新条目类型：未读沟通卡片 + 按类型命名的审批卡片 + 通用页脚说明
        apiM = FakeApi()
        try:
            with SenderEnv(apiM) as env:
                mod = env.load_module()
                html = mod.render_html("张三", TODAY, [
                    {"type": "comment", "cat": "后勤", "task": "水电核算", "count": 2, "author": "负责人", "tag": "2 条未读沟通"},
                    {"type": "approval", "cat": "审批", "task": "发布申请待审批", "kind": "publish", "count": 1, "titles": ["年会采购"], "tag": "已超24小时", "overdue": True},
                    {"type": "approval", "cat": "审批", "task": "完结申请待审批", "kind": "complete", "count": 3, "titles": ["绿化养护"], "tag": "已超24小时", "overdue": True},
                ], "https://workbench.test")
            ok = ("2 条新沟通意见" in html and "最新：负责人" in html
                  and "[审批] 发布申请待审批" in html and "[审批] 完结申请待审批" in html
                  and "年会采购" in html and "绿化养护" in html
                  and "当天不重复发送" in html and "勾选完成后，次日不再提醒" not in html)
            record("MAIL-15", "HTML 邮件模板渲染未读沟通与分类型审批卡片、页脚说明更新准确", ok, f"len={len(html)}", "medium")
        finally:
            apiM.close()

        # 16. F3 16:30 增量：只取 ?channel=extra、确认写 channel=extra、不写 email 键、不发汇总、幂等
        apiE = FakeApi()
        apiE.items = [item(41, "全量甲", "a@test.local")]
        apiE.extra_items = [item(42, "增量乙", "b@test.local",
                                 entries=[{"type": "comment", "cat": "后勤", "task": "水电核算", "count": 1, "author": "负责人", "tag": "1 条未读沟通"}])]
        try:
            with SenderEnv(apiE, extra={"owner_email": "owner@test.local", "summary_mode": "always"}) as env:
                r1 = env.run(["--send-extra"])
                tos1 = [m["to"][0] for m in r1["mailbox"]]
                gets = [c[1] for c in apiE.calls if c[0] == "GET"]
                conf = [c[2] for c in apiE.calls if c[1] == "/api/confirm"]
                r2 = env.run(["--send-extra"])
                ok = (r1["code"] == 0 and tos1 == ["b@test.local"]
                      and any(g.endswith("channel=extra") for g in gets)
                      and conf and all((c or {}).get("channel") == "extra" for c in conf)
                      and not [t for t in tos1 if t == "owner@test.local"]     # 增量不发汇总回执
                      and f"{TODAY}|42|extra" not in (r1["state"] or {})
                      and r2["code"] == 0 and len(r2["mailbox"]) == 0)          # 幂等：同一天第二次不重发
            detail = f"tos={tos1}; conf={conf}; run2_mails={len(r2['mailbox'])}; state={r1['state']}"
            empty_ok = True
            apiE2 = FakeApi(); apiE2.items = [item(43, "全量丙", "c@test.local")]; apiE2.extra_items = []
            try:
                with SenderEnv(apiE2, extra={"owner_email": "owner@test.local"}) as env:
                    r3 = env.run(["--send-extra"])
                    empty_ok = r3["code"] == 0 and len(r3["mailbox"]) == 0 and not r3["instances"]
            finally:
                apiE2.close()
            record("MAIL-16", "F3 --send-extra：只取 extra 清单、确认写 extra 通道、不发汇总、当天不重发、空清单不连 SMTP",
                   ok and empty_ok, detail + f"; empty_exit/ok={empty_ok}", "high")
        except Exception as e:
            record("MAIL-16", "F3 --send-extra 增量模式", False, repr(e), "high")
        finally:
            apiE.close()

        # 17. F5 --weekly：只发 owner_email，含完成/逾期/本周到期三段，空数据也发
        apiW = FakeApi()
        apiW.report = {"from": "2026-12-21", "to": "2026-12-27",
                       "done": [{"title": "绿化养护", "completed_at": "2026-12-22T10:00:00+08:00"}],
                       "overdue": [{"title": "水电核算", "due_date": "2026-12-26"}],
                       "due_next_week": [{"title": "年会采购", "due_date": "2026-12-31"}],
                       "counts": {"done": 1, "overdue": 1, "due_next_week": 1}}
        try:
            with SenderEnv(apiW, extra={"owner_email": "owner@test.local"}) as env:
                r = env.run(["--weekly"])
                tos = [m["to"][0] for m in r["mailbox"]]
                subj, body = _mime_parts(r["mailbox"][0]["msg"]) if r["mailbox"] else ("", "")
                ok = (r["code"] == 0 and tos == ["owner@test.local"]
                      and "周报" in subj and "2026-12-21" in subj
                      and "一、上周完成（1 项）" in body and "绿化养护" in body
                      and "二、当前逾期（1 项）" in body and "水电核算" in body
                      and "三、本周到期（1 项）" in body and "年会采购" in body)
                apiW.report = {"from": "2026-12-21", "to": "2026-12-27", "done": [], "overdue": [],
                               "due_next_week": [], "counts": {"done": 0, "overdue": 0, "due_next_week": 0}}
                r2 = env.run(["--weekly"])
                s2, b2 = _mime_parts(r2["mailbox"][0]["msg"]) if r2["mailbox"] else ("", "")
                ok = ok and r2["code"] == 0 and "上周无完成项" in b2
            record("MAIL-17", "F5 --weekly：只发 owner_email、三段分区与标题正确、空数据也发并写明上周无完成项", ok,
                   f"to={tos}; subj={subj[:40]}; empty_ok={'上周无完成项' in (b2 or '')}", "medium")
        except Exception as e:
            record("MAIL-17", "F5 --weekly 周报", False, repr(e), "medium")
        finally:
            apiW.close()

        # 18. F1/F2 新文案渲染：任务级「整体今天截止」不重复“整体”，升级条目按 N 项 + 标题呈现
        apiR = FakeApi()
        try:
            with SenderEnv(apiR) as env:
                mod = env.load_module()
                html = mod.render_html("张三", TODAY, [
                    {"type": "task", "cat": "行政", "task": "文件传送", "tag": "整体今天截止", "overdue": False},
                    {"type": "task", "cat": "行政", "task": "档案归档", "tag": "整体已逾期2天", "overdue": True},
                    {"type": "escalate", "cat": "逾期升级", "task": "逾期超过 3 天", "count": 2,
                     "titles": ["绿化养护", "水电核算"], "tag": "已超3天", "overdue": True},
                ], "https://workbench.test")
            ok = ("整体今天截止（你负责）" in html and "整体 整体" not in html
                  and "2 项逾期超过 3 天" in html and "绿化养护" in html and "已超3天" in html
                  and "[逾期升级] 逾期超过 3 天" in html)
            record("MAIL-18", "F1/F2 文案渲染：任务级截止不重复「整体」、升级条目显示 N 项+前 8 条标题", ok, f"len={len(html)}", "medium")
        finally:
            apiR.close()

        # 11. 状态文件损坏的检查在上面，此处再检查空 pending 的正式发送正常退出 0。
        api8 = FakeApi(); api8.items = []
        try:
            with SenderEnv(api8) as env:
                a = env.run(["--send"])
                ok = a["code"] == 0 and len(a["mailbox"]) == 0 and a["state"] == {} and not a["instances"]
                record("MAIL-12", "没有待发送人员时 --send 正常退出 0，不连接 SMTP", ok,
                       f"exit={a['code']}; mails={len(a['mailbox'])}; smtp_init={len(a['instances'])}")
        finally:
            api8.close()
    finally:
        pass

    payload_out = {
        "run": datetime.now().isoformat(timespec="seconds"),
        "scope": "全部本地化：FakeApi(127.0.0.1 临时端口) + Fake SMTP；未连接真实服务、未发送任何邮件、未读写真实配置/业务数据",
        "results": RESULTS,
    }
    (OUT / "mail_check.json").write_text(json.dumps(payload_out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSUMMARY: {sum(r['pass'] for r in RESULTS)}/{len(RESULTS)} PASS; FAIL={sum(not r['pass'] for r in RESULTS)}")
    if not all(r["pass"] for r in RESULTS):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
