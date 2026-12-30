#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
行政后勤工作台 - 每日提醒发信器（本地/任意常开电脑，纯标准库，无第三方依赖）

  python send_daily.py --send        # 正式发送（必须显式指定；当天已确认的人不重复发）
  python send_daily.py --dry-run     # 演练：登录+取清单+组装，不发送、不写状态（无需 SMTP）
  python send_daily.py --test-self   # 自检：只给 owner_email 发一封样例，验证 SMTP
  python send_daily.py --help

安全性：未知/缺失参数一律退出（码 2）；SMTP 发送成功后先在本地记录
send_state.json，再向工作台确认。确认失败时下次只补确认，不会再次发信。
"""
import json, os, re, sys, smtplib, urllib.request, urllib.error
from datetime import date, timedelta, datetime, timezone
from email.mime.text import MIMEText
from email.header import Header
from email.utils import formataddr

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(HERE, "reminder_config.json")
USAGE = """用法（必须且只能指定一个模式）：
  python send_daily.py --send        正式发送提醒邮件（显式确认发送）
  python send_daily.py --send-extra  16:30 增量提醒：只发「新分派待处理」与未读沟通
  python send_daily.py --weekly      给 owner_email 发送上周工作周报
  python send_daily.py --dry-run     演练，不连接 SMTP、不写发送状态
  python send_daily.py --test-self   只给 owner_email 发送一封样例自检
  python send_daily.py --help        显示本帮助
未知参数或没有参数时不会发送任何邮件，并以退出码 2 结束。"""
MODES = {"--send": "send", "--send-extra": "send_extra", "--weekly": "weekly", "--dry-run": "dry", "--test-self": "test"}


class ApiError(RuntimeError):
    pass


def parse_mode(argv):
    if len(argv) == 1 and argv[0] in ("-h", "--help"):
        print(USAGE)
        return "help"
    if len(argv) == 1 and argv[0] in MODES:
        return MODES[argv[0]]
    if len(argv) == 0:
        print("未指定运行模式；未发送任何邮件。", file=sys.stderr)
    elif len(argv) == 1:
        print("未知参数：%s；未发送任何邮件。" % argv[0], file=sys.stderr)
    else:
        print("参数过多；未发送任何邮件。", file=sys.stderr)
    print(USAGE, file=sys.stderr)
    return None


def load_cfg():
    if not os.path.exists(CFG):
        raise RuntimeError("缺少 reminder_config.json（从 reminder_config.json.example 复制并填写）")
    try:
        with open(CFG, encoding="utf-8") as f:
            c = json.load(f)
    except Exception as e:
        raise RuntimeError("reminder_config.json 读取/解析失败：%s" % e)
    if not isinstance(c, dict):
        raise RuntimeError("reminder_config.json 必须是对象")
    return c


def http_json(url, data=None, headers=None, method=None):
    req = urllib.request.Request(url, method=method or ("POST" if data is not None else "GET"))
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    body = json.dumps(data).encode("utf-8") if data is not None else None
    try:
        with urllib.request.urlopen(req, body, timeout=30) as r:
            raw = r.read().decode("utf-8") or "{}"
            return json.loads(raw)
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")
        try:
            detail = json.loads(detail).get("error") or detail
        except Exception:
            pass
        raise ApiError("HTTP %s: %s" % (e.code, str(detail)[:300]))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise ApiError("网络或响应错误：%s" % e)


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def render_html(name, today, entries, site):
    """渲染单人提醒卡片。所有动态值（含站点地址）必须经过 esc 后才能放进 HTML。"""
    from collections import OrderedDict
    groups = OrderedDict()
    for e in entries:
        key = (e.get("cat", "任务"), e.get("task", ""))
        g = groups.setdefault(key, {"nodes": [], "task_overdue": None, "approvals": [], "comments": [], "escalates": []})
        if e.get("type") == "node":
            g["nodes"].append(e)
        elif e.get("type") == "approval":
            g["approvals"].append(e)
        elif e.get("type") == "comment":
            g["comments"].append(e)
        elif e.get("type") == "escalate":
            g["escalates"].append(e)
        else:
            g["task_overdue"] = e
    RED = "#c15b4d"; AMBER = "#b3853f"
    cards = []
    for (cat, task), g in groups.items():
        od = bool(g["task_overdue"]) or bool(g.get("approvals")) or bool(g.get("escalates")) or any(n.get("overdue") for n in g["nodes"])
        bar = RED if od else AMBER
        inner = []
        if g["task_overdue"]:
            inner.append("<div style='margin:3px 0;color:%s;font-weight:700;font-size:14px'>%s（你负责）</div>" % (RED, esc(g["task_overdue"]["tag"])))
        for es in g.get("escalates") or []:
            titles = "、".join([str(x) for x in (es.get("titles") or [])][:8])
            inner.append("<div style='margin:6px 0;font-size:14px;color:#3d382f'>· %d 项%s<span style='color:%s;font-weight:700;margin-left:8px'>%s</span></div>%s"
                         % (int(es.get("count") or 0), esc(es.get("task", "逾期超过 3 天")), RED, esc(es.get("tag", "")),
                            ("<div style='margin:4px 0 0 14px;font-size:13px;color:#6c675d'>%s</div>" % esc(titles)) if titles else ""))
        for ap in g.get("approvals") or []:
            titles = "、".join([str(x) for x in (ap.get("titles") or [])][:8])
            inner.append("<div style='margin:6px 0;font-size:14px;color:#3d382f'>· %d 项待处理<span style='color:%s;font-weight:700;margin-left:8px'>%s</span></div>%s"
                         % (int(ap.get("count") or 1), RED, esc(ap.get("tag", "")),
                            ("<div style='margin:4px 0 0 14px;font-size:13px;color:#6c675d'>%s</div>" % esc(titles)) if titles else ""))
        for cm in g.get("comments") or []:
            inner.append("<div style='margin:6px 0;font-size:14px;color:#3d382f'>· %s 条新沟通意见<span style='color:%s;font-weight:700;margin-left:8px'>最新：%s</span></div>"
                         % (int(cm.get("count") or 1), AMBER, esc(cm.get("author") or "同事")))
        for n in g["nodes"]:
            sc = RED if n.get("overdue") else AMBER
            inner.append("<div style='margin:6px 0;font-size:14px;color:#3d382f'>· %s<span style='color:%s;font-weight:700;margin-left:8px'>%s</span></div>" % (esc(n["node"]), sc, esc(n["tag"])))
        cards.append("<div style='margin:12px 0;padding:13px 15px;background:#faf7f0;border-left:4px solid %s;border-radius:8px'>"
                     "<div style='font:700 15px/1.4 sans-serif;color:#221f1a'>[%s] %s</div>%s</div>"
                     % (bar, esc(cat), esc(task), "".join(inner)))
    site_esc = esc(site)
    btn = ("<div style='margin:22px 0 4px'><a href='%s' style='display:inline-block;padding:13px 24px;"
           "background:#2f6f5f;color:#ffffff;text-decoration:none;border-radius:10px;"
            "font:600 15px sans-serif'>打开工作台查看 / 处理 →</a></div>" % site_esc)
    return ("<!doctype html><html><body style=\"margin:0;padding:22px;background:#f4f1ea;"
            "font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif\">"
            "<div style='max-width:560px;margin:0 auto;background:#fffdf8;border:1px solid rgba(34,31,26,.10);"
            "border-radius:16px;padding:24px 26px'>"
            "<div style='font:700 20px/1.3 serif;color:#221f1a'>行政后勤工作台</div>"
            "<div style='margin-top:8px;color:#6c675d;font-size:14px'>%s，%s 早上好。今天有 "
            "<b style='color:#221f1a'>%d</b> 项需要你跟进：</div>"
            "<div style='margin-top:16px'>%s</div>%s"
            "<div style='margin-top:18px;padding-top:14px;border-top:1px solid rgba(34,31,26,.10);color:#6c675d;font-size:13px;line-height:1.7'>"
            "对应事项处理或沟通查看后，次日不再提醒（当天不重复发送）。<br>若按钮无法点击，请复制此地址到浏览器打开：<br>"
            "<a href='%s' style='color:#2f6f5f;font-weight:600;word-break:break-all;font-size:14px'>%s</a></div>"
            "</div></body></html>" % (esc(name), esc(today), len(entries), "".join(cards), btn, site_esc, site_esc))


def build_msg(name, email, subject, body, from_email, is_html=False):
    m = MIMEText(body, "html" if is_html else "plain", "utf-8")
    m["From"] = formataddr(("行政后勤工作台", from_email))
    m["To"] = formataddr((name, email))
    m["Subject"] = Header(subject, "utf-8")
    return m.as_string()


def confirm_sent(site, hdr, member_id, channel="email"):
    """向工作台确认已发。只有明确得到 {ok:true} 才算成功，其余都抛错。"""
    r = http_json(site + "/api/confirm", {"member_id": member_id, "channel": channel, "status": "sent"},
                  {"Content-Type": "application/json", **hdr}, method="POST")
    if not isinstance(r, dict) or r.get("ok") is not True:
        raise ApiError("确认接口未返回 ok")


def state_path_for(cfg):
    p = cfg.get("state_file") or "send_state.json"
    return p if os.path.isabs(p) else os.path.join(HERE, p)


def load_state(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            raise ValueError("状态文件根节点不是对象")
        return d
    except Exception as e:
        # 状态文件损坏时宁可不发，也不能当成“今天都没发过”全量重发。
        raise RuntimeError("发送状态文件读取失败（为避免重复发信，已停止）：%s：%s" % (path, e))


def save_state(path, state):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2, sort_keys=True)
    os.replace(tmp, path)


def state_key(today, member_id, channel="email"):
    return "%s|%s|%s" % (today, int(member_id), channel)


class _Tee:
    """把标准输出同时写到屏幕与日志文件；写日志失败不影响发信。"""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, s):
        for st in self.streams:
            try:
                st.write(s)
            except Exception:
                pass
        return len(s) if s else 0

    def flush(self):
        for st in self.streams:
            try:
                st.flush()
            except Exception:
                pass


def log_path_for(cfg):
    p = cfg.get("log_file") or "send_log.txt"
    return p if os.path.isabs(p) else os.path.join(HERE, p)


def run_with_log(cfg):
    """正式入口（__main__）：本次运行的完整输出追加到 send_log.txt，便于事后排查 0 发送/跳过原因。"""
    path = log_path_for(cfg)
    try:
        # 简单轮转：超过 512KB 保留上一份
        if os.path.exists(path) and os.path.getsize(path) > 512 * 1024:
            old = path + ".old"
            if os.path.exists(old):
                os.remove(old)
            os.replace(path, old)
        f = open(path, "a", encoding="utf-8")
    except Exception:
        return main()
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    f.write("\n===== %s 开始 =====\n" % stamp)
    f.flush()
    orig_out, orig_err = sys.stdout, sys.stderr
    sys.stdout = _Tee(orig_out, f)
    sys.stderr = _Tee(orig_err, f)
    try:
        code = main()
        sys.stdout.write("===== 结束，退出码：%s =====\n" % code)
        return code
    finally:
        sys.stdout, sys.stderr = orig_out, orig_err
        try:
            f.close()
        except Exception:
            pass


def prune_state(state, today):
    try:
        keep_from = date.fromisoformat(today) - timedelta(days=7)
    except Exception:
        return
    for k in list(state):
        try:
            d = date.fromisoformat(k.split("|", 1)[0])
        except Exception:
            del state[k]
            continue
        if d < keep_from:
            del state[k]


def send_weekly(c, site, hdr, rep):
    """F5：上周工作周报（只发 owner_email；空数据也发，明确写“上周无完成项”）。"""
    to = c.get("owner_email") or c.get("smtp_user")
    if not to or "@" not in str(to):
        print("配置错误：--weekly 需要 owner_email 作为收件人", file=sys.stderr)
        return 1
    frm, to_ = rep.get("from", ""), rep.get("to", "")
    done, od, nw = rep.get("done") or [], rep.get("overdue") or [], rep.get("due_next_week") or []
    lines = ["【工作台】上周工作周报 %s ~ %s" % (frm, to_), ""]
    lines.append("一、上周完成（%d 项）" % len(done))
    lines += ["· %s（%s）" % (d.get("title"), str(d.get("completed_at") or "")[:10]) for d in done] or ["· 上周无完成项"]
    lines += ["", "二、当前逾期（%d 项）" % len(od)]
    lines += ["· %s（截止 %s）" % (d.get("title"), d.get("due_date")) for d in od] or ["· 无逾期"]
    lines += ["", "三、本周到期（%d 项）" % len(nw)]
    lines += ["· %s（截止 %s）" % (d.get("title"), d.get("due_date")) for d in nw] or ["· 本周暂无到期"]
    lines += ["", "────────────", "打开工作台查看：%s" % site]
    body = "\n".join(lines)
    try:
        srv = smtplib.SMTP_SSL(c.get("smtp_host", "smtp.qq.com"), c.get("smtp_port", 465), timeout=30)
        try:
            srv.login(c["smtp_user"], c["smtp_pass"])
            srv.sendmail(c["smtp_user"], [to], build_msg(c["boss_name"], to, "【工作台】上周工作周报 %s ~ %s" % (frm, to_), body, c["smtp_user"]))
        finally:
            try:
                srv.quit()
            except Exception:
                pass
    except KeyError as e:
        print("配置错误：--weekly 缺少 SMTP 配置项 %s" % e, file=sys.stderr)
        return 1
    except Exception as e:
        print("周报发送失败：%s" % e, file=sys.stderr)
        return 1
    print("✅ 周报已发往：", to, "；完成 %d / 逾期 %d / 本周到期 %d" % (len(done), len(od), len(nw)))
    return 0


def main(argv=None):
    mode = parse_mode(sys.argv[1:] if argv is None else argv)
    if mode is None:
        return 2
    if mode == "help":
        return 0
    try:
        c = load_cfg()
    except Exception as e:
        print("配置错误：%s" % e, file=sys.stderr)
        return 1
    site = str(c.get("site") or "").rstrip("/")
    if not re.match(r"^https?://[^\s/]+", site):
        print("配置错误：site 必须是 http(s):// 地址", file=sys.stderr)
        return 1
    if not c.get("boss_name") or not c.get("boss_code"):
        print("配置错误：缺少 boss_name 或 boss_code", file=sys.stderr)
        return 1

    channel = "extra" if mode == "send_extra" else "email"
    try:
        tok = http_json(site + "/api/login", {"name": c["boss_name"], "code": c["boss_code"]}, {"Content-Type": "application/json"})
        if not isinstance(tok, dict) or not tok.get("token"):
            raise ApiError((tok or {}).get("error") if isinstance(tok, dict) else "登录响应格式不正确")
        hdr = {"Authorization": "Bearer " + tok["token"]}
        if mode == "weekly":
            rep = http_json(site + "/api/report/weekly", headers=hdr)
            if not isinstance(rep, dict) or not isinstance(rep.get("counts"), dict):
                raise ApiError("周报响应格式不正确")
        else:
            pend = http_json(site + "/api/pending" + ("?channel=extra" if channel == "extra" else ""), headers=hdr)
            if not isinstance(pend, dict) or not isinstance(pend.get("items"), list):
                raise ApiError("待发送清单响应格式不正确")
    except ApiError as e:
        print("登录或获取待发送清单失败：%s" % e)
        return 1

    if mode == "weekly":
        return send_weekly(c, site, hdr, rep)

    items = pend.get("items", []); today = pend.get("today", "")
    print("登录成功：%s；%s待发送：%d 人" % (c["boss_name"], "16:30 增量" if channel == "extra" else "今日", len(items)))
    for it in items:
        print("   -", it.get("name"), it.get("email"))
    for ex in (pend.get("excluded") or []):
        print("   [未列入发送清单] %s：%s" % (ex.get("name"), ex.get("reason")))

    if mode == "test":
        to = c.get("owner_email") or c.get("smtp_user")
        if not to or "@" not in str(to):
            print("配置错误：--test-self 需要 owner_email 或 smtp_user 作为收件人", file=sys.stderr)
            return 1
        sample = [
            {"type": "node", "cat": "会务", "task": "会务接待", "node": "重要会议/来访接待组织", "tag": "已逾期1天", "overdue": True},
            {"type": "node", "cat": "会务", "task": "会务接待", "node": "会务用品采购与会议室管理", "tag": "明天截止", "overdue": False},
            {"type": "task", "cat": "行政", "task": "文件传送", "tag": "整体已逾期1天", "overdue": True},
            {"type": "node", "cat": "信息化", "task": "信息化平台建设与维护", "node": "各类信息化平台维护与安全巡检排障", "tag": "今天截止", "overdue": False},
        ]
        body = ("<div style='max-width:560px;margin:0 auto 10px;padding:10px 14px;background:#fdf3e7;"
                "border:1px solid #e7d4ab;border-radius:10px;color:#8a6524;font-size:13px'>"
                "⚠ 这是一封邮件通道自检测试邮件，下方为示例数据，<b>不是真实待办</b>，无需处理。</div>"
                ) + render_html(c["boss_name"], today, sample, site)
        try:
            srv = smtplib.SMTP_SSL(c.get("smtp_host", "smtp.qq.com"), c.get("smtp_port", 465), timeout=30)
            try:
                srv.login(c["smtp_user"], c["smtp_pass"])
                srv.sendmail(c["smtp_user"], [to], build_msg(c["boss_name"], to, "【工作台】邮件自检（测试邮件，非真实待办） " + today, body, c["smtp_user"], True))
            finally:
                try:
                    srv.quit()
                except Exception:
                    pass
        except KeyError as e:
            print("配置错误：--test-self 缺少 SMTP 配置项 %s" % e, file=sys.stderr)
            return 1
        except Exception as e:
            print("自检邮件发送失败：%s" % e, file=sys.stderr)
            return 1
        print("✅ 自检邮件已发往：", to)
        return 0

    if mode == "dry":
        print("\n[dry-run] 不实际发送、不写发送状态。将发送 %d 封（HTML 卡片式，含工作台链接）。" % len(items))
        for it in items:
            entries = it.get("entries") or []
            # 真正渲染一遍，提前暴露模板异常；仅保留在内存，不发送。
            if entries:
                render_html(it["name"], today, entries, site)
            print("   收件人：%s <%s>  条目数：%d" % (it["name"], it.get("email"), len(entries)))
        print("[dry-run] 管线正常。正式发送请显式使用 --send。")
        return 0

    state_file = state_path_for(c)
    try:
        state = load_state(state_file)
        prune_state(state, today)
        save_state(state_file, state)
    except Exception as e:
        print("发送状态初始化失败，未发送任何邮件：%s" % e, file=sys.stderr)
        return 1

    # 先补记今天“邮件已发成功、但上次确认失败”的人；这些人绝不重发邮件。
    reconciled_ids = set()
    for key in [k for k, v in state.items() if k.startswith(today + "|") and v.get("status") == "unconfirmed"]:
        rec = state[key]
        try:
            confirm_sent(site, hdr, rec["member_id"], rec.get("channel", "email"))
        except Exception as e:
            print("补确认失败（下次再试，不会重发邮件）：%s %s" % (rec.get("name"), e))
        else:
            state.pop(key, None)
            try:
                save_state(state_file, state)
            except Exception as e:
                print("警告：补确认成功但本地状态保存失败：%s" % e)
            print("补确认成功：%s" % rec.get("name"))
            reconciled_ids.add(int(rec["member_id"]))

    # pending 是补确认之前取的；刚刚补确认成功的人已算“今天已发”，不能在本轮再次发送。
    if reconciled_ids:
        items = [it for it in items if int(it.get("member_id", -1)) not in reconciled_ids]

    if not items:
        print("今天没有需要发送的提醒。")
        return 0

    from_email = c["smtp_user"]
    try:
        server = smtplib.SMTP_SSL(c.get("smtp_host", "smtp.qq.com"), c.get("smtp_port", 465), timeout=30)
        server.login(from_email, c["smtp_pass"])
    except KeyError as e:
        print("配置错误：正式发送缺少 SMTP 配置项 %s" % e, file=sys.stderr)
        return 1
    except Exception as e:
        print("SMTP 连接或登录失败：%s" % e, file=sys.stderr)
        return 1

    sent, unconfirmed, uncertain, skipped = [], [], [], []
    try:
        for it in items:
            name = it.get("name") or str(it.get("member_id"))
            email = it.get("email")
            if not email or "@" not in str(email):
                skipped.append(name + "（无/错误邮箱）")
                continue
            key = state_key(today, it["member_id"], channel)
            rec = state.get(key) or {}
            if rec.get("status") == "unconfirmed":
                print("跳过重发：%s 上次邮件已发出，只是尚未补确认成功" % name)
                skipped.append(name + "（上次已发未确认）")
                continue
            if rec.get("status") == "sending":
                print("跳过发送：%s 上次发信中断，结果不确定，请人工核对后再清理状态文件对应条目" % name)
                skipped.append(name + "（上次发送结果不确定）")
                continue
            entries = it.get("entries") or []
            if entries:
                body = render_html(name, today, entries, site); is_html = True
            elif str(it.get("content") or "").strip():
                body = it.get("content", ""); is_html = False
            else:
                # 绝不允许发出空正文的邮件（历史上出现过“没有内容”的收件）。
                print("跳过发送：%s 清单条目与正文均为空（数据异常，请检查 /api/pending）" % name)
                skipped.append(name + "（空内容）")
                continue
            msg = build_msg(name, email, "【工作台】%s 今日待办 %s" % (name, today), body, from_email, is_html)
            now = datetime.now(timezone.utc).isoformat()
            state[key] = {"status": "sending", "member_id": it["member_id"], "name": name, "email": email,
                          "channel": channel, "started_at": now}
            try:
                save_state(state_file, state)
            except Exception as e:
                print("写发送状态失败，停止本轮发送：%s" % e, file=sys.stderr)
                skipped.append(name + "（状态文件不可写）")
                break
            try:
                server.sendmail(from_email, [email], msg)
            except Exception as e:
                # 发送明确失败：撤销占用，下一次可重试。
                state.pop(key, None)
                try:
                    save_state(state_file, state)
                except Exception as se:
                    print("警告：发信失败且状态回滚失败，下次可能会跳过此人：%s" % se, file=sys.stderr)
                print("发信失败：", name, e)
                skipped.append(name + "（发送失败）")
                continue
            state[key].update({"status": "unconfirmed", "sent_at": datetime.now(timezone.utc).isoformat()})
            try:
                save_state(state_file, state)
            except Exception as e:
                print("严重：邮件已发出但发送状态保存失败，停止发送；下次重跑前请人工确认：%s %s" % (name, e), file=sys.stderr)
                uncertain.append(name)
                break
            try:
                confirm_sent(site, hdr, it["member_id"], channel)
            except Exception as e:
                print("邮件已发出但工作台确认失败，下次只补确认、不重发：%s %s" % (name, e))
                unconfirmed.append(name)
                continue
            state.pop(key, None)
            try:
                save_state(state_file, state)
            except Exception as e:
                print("警告：邮件已确认但本地状态保存失败（下次仅会补确认，不会重发）：%s" % e)
            sent.append(name)
    finally:
        try:
            server.quit()
        except Exception:
            pass

    # 汇总回执降噪：默认 issues＝只有出现异常（未确认/不确定/跳过失败）才给 owner 发回执；
    # always＝每天都发；off＝从不发。可在 reminder_config.json 里配 "summary_mode"。
    summary_mode = str(c.get("summary_mode") or "issues").lower()
    has_issues = bool(unconfirmed or uncertain or skipped)
    # F3：16:30 增量不发汇总回执（避免一天两封回执），异常只写本机日志
    want_summary = channel != "extra" and ((summary_mode == "always") or (summary_mode == "issues" and has_issues))
    if c.get("owner_email") and want_summary:
        summary = ("本邮件是工作台每日提醒的自动发信回执，不是待办，无需处理。\n"
                   "（回执频率可在 sender/reminder_config.json 里用 summary_mode 调整：issues=仅有异常时发（默认）/ always=每天都发 / off=关闭）\n\n")
        summary += "今日已发送并确认：" + ("、".join(sent) or "无")
        if unconfirmed:
            summary += "；已发出但工作台未确认（下次只补确认）：" + "、".join(unconfirmed)
        if uncertain:
            summary += "；发送状态未知（请人工核对，勿盲目重跑）：" + "、".join(uncertain)
        if skipped:
            summary += "；跳过/失败：" + "、".join(skipped)
        try:
            server = smtplib.SMTP_SSL(c.get("smtp_host", "smtp.qq.com"), c.get("smtp_port", 465), timeout=30)
            server.login(from_email, c["smtp_pass"])
            try:
                server.sendmail(from_email, [c["owner_email"]], build_msg(c["boss_name"], c["owner_email"], "【工作台】每日发信汇总 " + today, summary, from_email))
            finally:
                try:
                    server.quit()
                except Exception:
                    pass
        except Exception as e:
            print("汇总发送失败：%s" % e)

    print("已发送并确认：", "、".join(sent) or "无")
    if unconfirmed:
        print("已发送未确认（下次只补确认）：", "、".join(unconfirmed))
    if uncertain:
        print("发送结果不确定（请人工核对）：", "、".join(uncertain))
    if skipped:
        print("未发送/跳过：", "、".join(skipped))
    return 1 if (unconfirmed or uncertain or skipped) else 0


if __name__ == "__main__":
    _cfg = None
    try:
        _cfg = load_cfg()
    except Exception:
        pass
    sys.exit(run_with_log(_cfg or {}))
