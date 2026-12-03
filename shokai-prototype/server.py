"""団体間照会・回答システム（プロトタイプ）HTTP サーバ。

起動: python3 server.py [--reset]   環境変数 PORT（既定 8000）, DB_PATH
"""
import json
import mimetypes
import os
import re
import sys
import threading
import time
import traceback
from datetime import date, datetime
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

import db
import logic

STATIC_DIR = os.path.join(db.BASE_DIR, "static")


class ApiError(Exception):
    def __init__(self, status, message, extra=None):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra or {}


class FileResponse:
    """JSON 以外の応答（PDF / CSV / xlsx）"""
    def __init__(self, data, ctype, filename=None):
        self.data, self.ctype, self.filename = data, ctype, filename


# ---------- ルーティング ----------
ROUTES = []  # (method, regex, func, needs_address)


def route(method, pattern, address=False):
    def deco(fn):
        ROUTES.append((method, re.compile("^" + pattern + "$"), fn, address))
        return fn
    return deco


class Ctx:
    """1リクエスト分の文脈"""
    def __init__(self, conn, user, address, body, query):
        self.conn, self.user, self.address, self.body, self.query = conn, user, address, body, query

    def q(self, name, default=None):
        return self.query.get(name, [default])[0]


def now_min():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def jload(s, default=None):
    return json.loads(s) if s else default


def addr_public(a):
    return {"id": a["id"], "email": a["email"], "label": a["label"], "unit_name": a["unit_name"], "field": a["field"]}


def require_admin(c):
    if c.user["role"] != "org_admin":
        raise ApiError(403, "この操作は組織管理者のみ行えます。")


def get_inquiry(c, iid, sender_only=True):
    """照会を取得し閲覧権限を確認。sender_only=False なら宛先も可。"""
    inq = logic.inquiry_row(c.conn, iid)
    if not inq:
        raise ApiError(404, "照会が見つかりません。")
    is_sender = inq["from_address_id"] == c.address["id"]
    if not is_sender:
        rec = db.row(c.conn, "SELECT id FROM recipients WHERE inquiry_id=? AND to_address_id=?", (iid, c.address["id"]))
        if sender_only or not rec or inq["status"] == "draft":
            raise ApiError(403, "この照会を見る権限がありません。照会元の業務アドレスに切り替えてください。")
    inq["is_sender"] = is_sender
    return inq


def get_recipient(c, rid):
    r = db.row(c.conn, "SELECT * FROM recipients WHERE id=?", (rid,))
    if not r:
        raise ApiError(404, "回答先が見つかりません。")
    if r["to_address_id"] != c.address["id"]:
        raise ApiError(403, "この照会への回答権限がありません。宛先の業務アドレスに切り替えてください。")
    inq = logic.inquiry_row(c.conn, r["inquiry_id"])
    r["draft"] = jload(r["draft"])
    return r, inq


# ---------- 認証・基本 ----------
@route("GET", "/api/demo-users")
def demo_users(c):
    return db.rows(c.conn, """SELECT u.id, u.name, o.name AS org_name, u.role FROM users u
                             JOIN orgs o ON o.id=u.org_id ORDER BY u.org_id, u.id""")


@route("POST", "/api/login")
def login(c):
    u = db.row(c.conn, "SELECT * FROM users WHERE id=?", (c.body.get("user_id"),))
    if not u:
        raise ApiError(400, "利用者を選んでください。")
    db.audit(c.conn, u["id"], None, "login", f"user:{u['id']}")
    c.set_cookie = f"uid={u['id']}; Path=/; HttpOnly; SameSite=Lax"
    return {"ok": True, "user": u}


@route("POST", "/api/logout")
def logout(c):
    c.set_cookie = "uid=; Path=/; Max-Age=0; SameSite=Lax"
    return {"ok": True}


@route("GET", "/api/me")
def me(c):
    org = db.row(c.conn, "SELECT * FROM orgs WHERE id=?", (c.user["org_id"],))
    org["stamps"] = jload(org["stamps"], [])
    addrs = db.rows(c.conn, """SELECT a.id, a.email, a.label, a.unit_name, a.field, o.name AS org_name, o.network
                               FROM address_members m JOIN addresses a ON a.id=m.address_id JOIN orgs o ON o.id=a.org_id
                               WHERE m.user_id=? AND a.active=1 ORDER BY a.id""", (c.user["id"],))
    return {"user": c.user, "org": org, "addresses": addrs}


@route("GET", "/api/fields")
def fields(c):
    return logic.FIELDS


@route("GET", "/api/directory")
def directory(c):
    out = []
    for o in db.rows(c.conn, "SELECT * FROM orgs WHERE verified=1 ORDER BY id"):
        addrs = db.rows(c.conn, "SELECT * FROM addresses WHERE org_id=? AND active=1 ORDER BY id", (o["id"],))
        out.append({"id": o["id"], "name": o["name"], "kind": o["kind"], "region": o["region"],
                    "industry": o["industry"], "network": o["network"], "addresses": [addr_public(a) for a in addrs]})
    return out


@route("GET", "/api/groups")
def groups(c):
    return logic.groups(c.conn)


# ---------- 受信・送信一覧 ----------
@route("GET", "/api/inbox", address=True)
def inbox(c):
    out = []
    for r in db.rows(c.conn, """SELECT r.id AS recipient_id, r.inquiry_id, r.status, i.title, i.deadline,
                                o.name AS from_org, a.unit_name AS from_unit
                                FROM recipients r JOIN inquiries i ON i.id=r.inquiry_id
                                JOIN addresses a ON a.id=i.from_address_id JOIN orgs o ON o.id=a.org_id
                                WHERE r.to_address_id=? AND i.status<>'draft'""", (c.address["id"],)):
        r["overdue"] = logic.is_overdue(r["deadline"], r["status"])
        r["days_left"] = logic.days_left(r["deadline"])
        out.append(r)
    out.sort(key=lambda x: (x["deadline"] or "9999", x["recipient_id"]))
    return out


def progress(conn, iid):
    recs = db.rows(conn, "SELECT status FROM recipients WHERE inquiry_id=? AND status<>'forwarded'", (iid,))
    total = len(recs)
    answered = sum(1 for r in recs if r["status"] in logic.ANSWERED)
    return total, answered, logic.rate(answered, total)


@route("GET", "/api/sent", address=True)
def sent(c):
    out = []
    for i in db.rows(c.conn, "SELECT id, title, status, deadline FROM inquiries WHERE from_address_id=?", (c.address["id"],)):
        i["total"], i["answered"], i["rate"] = progress(c.conn, i["id"])
        out.append(i)
    out.sort(key=lambda x: (x["deadline"] or "9999", x["id"]))
    return out


# ---------- 照会（照会元） ----------
INQ_FIELDS = ("title", "body", "deadline", "form", "allow_late", "allow_amend", "share_results",
              "hide_respondents", "reminder_offsets", "reminder_target")


def inquiry_values(body, base=None):
    """リクエストから照会の値を取り出して検証"""
    v = dict(base or {})
    for k in INQ_FIELDS:
        if k in body:
            v[k] = body[k]
    v.setdefault("form", {"questions": []})
    if not str(v.get("title") or "").strip():
        raise ApiError(400, "件名を入力してください。", {"fields": {"title": "件名を入力してください。"}})
    dl = v.get("deadline")
    if dl:
        try:
            date.fromisoformat(dl)
        except (TypeError, ValueError):
            raise ApiError(400, "期限は「2026-12-03」の形式で入力してください。",
                           {"fields": {"deadline": "期限は「2026-12-03」の形式で入力してください。"}})
    err = logic.validate_form(v["form"])
    if err:
        raise ApiError(400, err, {"fields": {"form": err}})
    offs = v.get("reminder_offsets", [-3, -1, 0, 1])
    if not isinstance(offs, list) or not all(isinstance(x, int) and not isinstance(x, bool) for x in offs):
        raise ApiError(400, "リマインドの日数は整数の一覧で指定してください（例: [-3,-1,0,1]）。")
    v["reminder_offsets"] = offs
    if v.get("reminder_target") not in ("unanswered", "unopened"):
        v["reminder_target"] = "unanswered"
    for k in ("allow_late", "allow_amend", "share_results", "hide_respondents"):
        v[k] = 1 if v.get(k) else 0
    return v


@route("POST", "/api/inquiries", address=True)
def create_inquiry(c):
    v = inquiry_values(c.body, {"allow_late": 1, "allow_amend": 1})
    cur = c.conn.execute("""INSERT INTO inquiries(from_address_id,title,body,deadline,status,form,allow_late,allow_amend,
                            share_results,hide_respondents,reminder_offsets,reminder_target,created_at)
                            VALUES(?,?,?,?,'draft',?,?,?,?,?,?,?,?)""",
                         (c.address["id"], v["title"], v.get("body") or "", v.get("deadline"),
                          json.dumps(v["form"], ensure_ascii=False), v["allow_late"], v["allow_amend"],
                          v["share_results"], v["hide_respondents"], json.dumps(v["reminder_offsets"]),
                          v["reminder_target"], db.now_str()))
    db.audit(c.conn, c.user["id"], c.address["id"], "save", f"inquiry:{cur.lastrowid} create")
    return {"id": cur.lastrowid}


@route("PUT", r"/api/inquiries/(\d+)", address=True)
def update_inquiry(c, iid):
    inq = get_inquiry(c, iid)
    if inq["status"] != "draft":
        raise ApiError(400, "送付済みの照会は変更できません。")
    v = inquiry_values(c.body, {k: inq[k] for k in INQ_FIELDS})
    c.conn.execute("""UPDATE inquiries SET title=?,body=?,deadline=?,form=?,allow_late=?,allow_amend=?,share_results=?,
                      hide_respondents=?,reminder_offsets=?,reminder_target=? WHERE id=?""",
                   (v["title"], v.get("body") or "", v.get("deadline"), json.dumps(v["form"], ensure_ascii=False),
                    v["allow_late"], v["allow_amend"], v["share_results"], v["hide_respondents"],
                    json.dumps(v["reminder_offsets"]), v["reminder_target"], iid))
    db.audit(c.conn, c.user["id"], c.address["id"], "save", f"inquiry:{iid} update")
    return {"id": iid}


def public_qa(conn, iid):
    return db.rows(conn, "SELECT id, body, created_at FROM messages WHERE inquiry_id=? AND is_public_qa=1 ORDER BY id", (iid,))


@route("GET", r"/api/inquiries/(\d+)", address=True)
def inquiry_detail(c, iid):
    inq = get_inquiry(c, iid, sender_only=False)
    out = {k: inq[k] for k in ("id", "title", "body", "deadline", "status", "form", "allow_late", "allow_amend",
                               "share_results", "hide_respondents", "reminder_offsets", "reminder_target",
                               "created_at", "sent_at", "from_address_id", "from_org", "from_unit", "from_email")}
    out["is_sender"] = inq["is_sender"]
    out["public_qa"] = public_qa(c.conn, iid)
    if inq["is_sender"]:
        recs = logic.recipient_rows(c.conn, iid, include_forwarded=True)
        out["recipients"] = [{"recipient_id": r["id"], "org": r["org_name"], "unit": r["unit_name"], "email": r["email"],
                              "status": r["status"], "opened_at": r["opened_at"]} for r in recs]
        out["messages"] = db.rows(c.conn, """SELECT m.id, m.recipient_id, m.body, m.is_public_qa, m.created_at,
                                  m.from_address_id, o.name || ' ' || a.unit_name AS from_label
                                  FROM messages m JOIN addresses a ON a.id=m.from_address_id JOIN orgs o ON o.id=a.org_id
                                  WHERE m.inquiry_id=? ORDER BY m.id""", (iid,))
    return out


@route("POST", r"/api/inquiries/(\d+)/send", address=True)
def send_inquiry(c, iid):
    inq = get_inquiry(c, iid)
    if inq["status"] != "draft":
        raise ApiError(400, "この照会はすでに送付済みです。")
    if not inq["deadline"]:
        raise ApiError(400, "回答期限を設定してから送付してください。")
    if not inq["form"].get("questions"):
        raise ApiError(400, "設問を1つ以上追加してから送付してください。")
    b = c.body
    ids = logic.resolve_addresses(c.conn, b.get("address_ids"), b.get("org_ids"), b.get("group_ids"), b.get("field"))
    ids = [a for a in ids if a != inq["from_address_id"]]
    if not ids:
        raise ApiError(400, "宛先がありません。団体またはグループを1つ以上選んでください。")
    for aid in ids:
        c.conn.execute("INSERT INTO recipients(inquiry_id,to_address_id,status) VALUES(?,?,'unopened')", (iid, aid))
        logic.mail_to_address(c.conn, aid, f"【照会】{inq['title']}（期限 {inq['deadline']}）",
                              f"{inq['from_org']} {inq['from_unit']} から照会が届いています。\n"
                              f"回答期限：{inq['deadline']}\nシステムにログインしてご確認ください。", "notify", iid)
    c.conn.execute("UPDATE inquiries SET status='sent', sent_at=? WHERE id=?", (db.now_str(), iid))
    db.audit(c.conn, c.user["id"], c.address["id"], "send", f"inquiry:{iid} recipients:{len(ids)}")
    return {"sent": len(ids)}


@route("GET", r"/api/inquiries/(\d+)/inquiry\.pdf", address=True)
def inquiry_pdf(c, iid):
    inq = get_inquiry(c, iid, sender_only=False)
    total, _, _ = progress(c.conn, iid)
    import pdf
    data = pdf.build_inquiry_pdf({"inquiry": logic.inquiry_pdf_dict(inq), "form": inq["form"],
                                  "recipients_count": total, "stamps": jload(inq["from_stamps"], []),
                                  "generated_at": now_min()})
    return FileResponse(data, "application/pdf", f"照会文_{iid}.pdf")


@route("GET", r"/api/inquiries/(\d+)/status", address=True)
def inquiry_status(c, iid):
    inq = get_inquiry(c, iid)
    recs = logic.recipient_rows(c.conn, iid)
    counts = {s: 0 for s in logic.STATUS_JA if s != "forwarded"}
    out_recs = []
    for r in recs:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
        out_recs.append({"recipient_id": r["id"], "org": r["org_name"], "unit": r["unit_name"], "email": r["email"],
                         "status": r["status"], "opened_at": r["opened_at"],
                         "confirmed_at": r["latest"]["confirmed_at"] if r["latest"] else None,
                         "overdue": logic.is_overdue(inq["deadline"], r["status"]),
                         "reminders_sent": logic.reminders_sent(c.conn, iid, r["email"])})
    answered = sum(1 for r in recs if r["status"] in logic.ANSWERED)
    return {"total": len(recs), "answered": answered, "rate": logic.rate(answered, len(recs)), "counts": counts,
            "overdue": sum(1 for r in out_recs if r["overdue"]), "recipients": out_recs,
            "timeline": logic.timeline(recs, inq)}


@route("POST", r"/api/inquiries/(\d+)/remind", address=True)
def manual_remind(c, iid):
    inq = get_inquiry(c, iid)
    ids = c.body.get("recipient_ids") or []
    n = 0
    for rid in ids:
        r = db.row(c.conn, "SELECT * FROM recipients WHERE id=? AND inquiry_id=?", (rid, iid))
        if not r or r["status"] in logic.CLOSED:
            continue
        logic.mail_to_address(c.conn, r["to_address_id"], logic.remind_subject(inq),
                              logic.remind_body(inq, note=c.body.get("note") or ""), "remind", iid)
        n += 1
    if not n:
        raise ApiError(400, "リマインドできる宛先がありません。回答待ちの宛先を選んでください。")
    db.audit(c.conn, c.user["id"], c.address["id"], "remind", f"inquiry:{iid} manual sent:{n}")
    return {"sent": n}


def results_access(c, iid):
    """集計の閲覧権限（照会元、または share_results=1 の宛先）。マスク要否も返す。"""
    inq = get_inquiry(c, iid, sender_only=False)
    if not inq["is_sender"] and not inq["share_results"]:
        raise ApiError(403, "この照会の集計結果は公開されていません。")
    return inq, (not inq["is_sender"] and bool(inq["hide_respondents"]))


@route("GET", r"/api/inquiries/(\d+)/aggregate", address=True)
def aggregate(c, iid):
    _, masked = results_access(c, iid)
    return logic.aggregate(c.conn, iid, c.q("kind"), c.q("region"), masked)


@route("GET", r"/api/inquiries/(\d+)/answers/(\d+)", address=True)
def answer_detail(c, iid, rid):
    inq = get_inquiry(c, iid)
    r = next((x for x in logic.recipient_rows(c.conn, iid, include_forwarded=True) if x["id"] == rid), None)
    if not r:
        raise ApiError(404, "回答先が見つかりません。")
    versions = db.rows(c.conn, """SELECT a.version, a.data, a.confirmed_at, a.approval_match, u.name AS user_name
                                  FROM answers a LEFT JOIN users u ON u.id=a.user_id
                                  WHERE a.recipient_id=? ORDER BY a.version""", (rid,))
    for v in versions:
        v["data"] = jload(v["data"], {})
        v["approval_match"] = None if v["approval_match"] is None else bool(v["approval_match"])
    return {"recipient_id": rid, "org": r["org_name"], "unit": r["unit_name"], "email": r["email"],
            "status": r["status"], "decline_reason": r["decline_reason"], "form": inq["form"],
            "latest": versions[-1] if versions else None, "versions": versions}


@route("GET", r"/api/inquiries/(\d+)/export\.csv", address=True)
def export_csv(c, iid):
    get_inquiry(c, iid)
    lines = logic.export_table(c.conn, iid, c.q("kind"), c.q("region"))
    return FileResponse(logic.to_csv(lines), "text/csv; charset=utf-8", f"回答一覧_{iid}.csv")


@route("GET", r"/api/inquiries/(\d+)/export\.xlsx", address=True)
def export_xlsx(c, iid):
    inq = get_inquiry(c, iid)
    lines = logic.export_table(c.conn, iid, c.q("kind"), c.q("region"))
    return FileResponse(logic.to_xlsx(lines, inq["title"]),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", f"回答一覧_{iid}.xlsx")


@route("GET", r"/api/inquiries/(\d+)/report\.pdf", address=True)
def report_pdf(c, iid):
    inq, masked = results_access(c, iid)
    agg = logic.aggregate(c.conn, iid, c.q("kind"), c.q("region"), masked)
    import pdf
    data = pdf.build_report_pdf({"inquiry": logic.inquiry_pdf_dict(inq), "aggregate": agg, "generated_at": now_min()})
    return FileResponse(data, "application/pdf", f"集計レポート_{iid}.pdf")


@route("POST", r"/api/inquiries/(\d+)/qa", address=True)
def post_qa(c, iid):
    inq = get_inquiry(c, iid)
    body = str(c.body.get("body") or "").strip()
    if not body:
        raise ApiError(400, "本文を入力してください。")
    rid = c.body.get("recipient_id")
    if rid and not db.row(c.conn, "SELECT id FROM recipients WHERE id=? AND inquiry_id=?", (rid, iid)):
        raise ApiError(400, "宛先が見つかりません。")
    public = 1 if c.body.get("public") else 0
    cur = c.conn.execute("""INSERT INTO messages(inquiry_id,recipient_id,from_address_id,body,is_public_qa,created_at)
                            VALUES(?,?,?,?,?,?)""", (iid, rid, c.address["id"], body, public, db.now_str()))
    if rid and not public:
        r = db.row(c.conn, "SELECT to_address_id FROM recipients WHERE id=?", (rid,))
        logic.mail_to_address(c.conn, r["to_address_id"], f"【照会元から回答】{inq['title']}",
                              "照会元からメッセージが届きました。システムでご確認ください。", "notify", iid)
    return {"id": cur.lastrowid}


# ---------- 回答（宛先側） ----------
def responder(conn, address_id):
    a = db.address_info(conn, address_id)
    return {"org_name": a["org_name"], "unit_name": a["unit_name"], "email": a["email"]}


@route("GET", r"/api/recipients/(\d+)", address=True)
def recipient_detail(c, rid):
    r, inq = get_recipient(c, rid)
    if not r["opened_at"]:
        r["opened_at"] = db.now_str()
        c.conn.execute("UPDATE recipients SET opened_at=? WHERE id=?", (r["opened_at"], rid))
    if r["status"] == "unopened":
        r["status"] = "drafting"
        c.conn.execute("UPDATE recipients SET status='drafting' WHERE id=?", (rid,))
    versions = db.rows(c.conn, "SELECT version, confirmed_at FROM answers WHERE recipient_id=? ORDER BY version", (rid,))
    latest = logic.latest_answer(c.conn, rid)
    ap = db.row(c.conn, """SELECT code, version_label, created_at FROM approval_pdfs WHERE recipient_id=?
                           ORDER BY id DESC LIMIT 1""", (rid,))
    msgs = db.rows(c.conn, """SELECT m.id, m.body, m.created_at, m.from_address_id, o.name || ' ' || a.unit_name AS from_label
                              FROM messages m JOIN addresses a ON a.id=m.from_address_id JOIN orgs o ON o.id=a.org_id
                              WHERE m.recipient_id=? AND m.is_public_qa=0 ORDER BY m.id""", (rid,))
    for m in msgs:
        m["from_me"] = m["from_address_id"] == c.address["id"]
    inquiry = {k: inq[k] for k in ("id", "title", "body", "deadline", "from_org", "from_unit", "from_email",
                                   "allow_late", "allow_amend", "share_results", "hide_respondents", "status")}
    inquiry["overdue"] = logic.is_overdue(inq["deadline"], r["status"])
    inquiry["days_left"] = logic.days_left(inq["deadline"])
    return {"recipient_id": rid, "inquiry": inquiry, "form": inq["form"],
            "draft": r["draft"] if r["draft"] is not None else (latest["data"] if latest else {}),
            "draft_updated_at": r["draft_updated_at"],
            "versions": versions, "answer": latest["data"] if latest else None,
            "status": r["status"], "decline_reason": r["decline_reason"], "messages": msgs,
            "public_qa": public_qa(c.conn, inq["id"]), "approval": ap, "responder": responder(c.conn, r["to_address_id"])}


def check_writable(r):
    if r["status"] in ("forwarded", "declined"):
        raise ApiError(400, "この照会は転送済み／回答不可として処理済みのため、変更できません。")


@route("PUT", r"/api/recipients/(\d+)/draft", address=True)
def save_draft(c, rid):
    r, _ = get_recipient(c, rid)
    check_writable(r)
    data = c.body.get("data")
    if not isinstance(data, dict):
        raise ApiError(400, "保存する回答（data）がありません。")
    saved = db.now_str()
    c.conn.execute("UPDATE recipients SET draft=?, draft_updated_at=?, status=CASE WHEN status='unopened' THEN 'drafting' ELSE status END, "
                   "opened_at=COALESCE(opened_at, ?) WHERE id=?",
                   (json.dumps(data, ensure_ascii=False), saved, saved, rid))
    db.audit(c.conn, c.user["id"], c.address["id"], "save", f"recipient:{rid} draft")
    return {"saved_at": saved}


@route("GET", r"/api/recipients/(\d+)/approval\.pdf", address=True)
def approval_pdf(c, rid):
    r, inq = get_recipient(c, rid)
    check_writable(r)
    clean, _ = logic.validate_answer(inq["form"], r["draft"] or {})
    nver = db.row(c.conn, "SELECT COUNT(*) AS n FROM answers WHERE recipient_id=?", (rid,))["n"] + 1
    code = logic.new_code()
    addr = db.address_info(c.conn, r["to_address_id"])
    import pdf
    data = pdf.build_approval_pdf({"inquiry": logic.inquiry_pdf_dict(inq), "form": inq["form"], "answer": clean,
                                   "responder": responder(c.conn, r["to_address_id"]), "version": nver, "code": code,
                                   "stamps": jload(addr["org_stamps"], []), "generated_at": now_min()})
    c.conn.execute("INSERT INTO approval_pdfs(recipient_id,code,data_hash,version_label,created_at) VALUES(?,?,?,?,?)",
                   (rid, code, logic.data_hash(clean), nver, db.now_str()))
    # 回答済み（訂正の決裁中）は回答済みのまま扱い、集計・リマインド対象から外れないようにする
    c.conn.execute("UPDATE recipients SET status='approving' WHERE id=? AND status NOT IN ('answered','amended')", (rid,))
    db.audit(c.conn, c.user["id"], c.address["id"], "approval_pdf", f"recipient:{rid} code:{code}")
    return FileResponse(data, "application/pdf", f"決裁用_回答案_{rid}_v{nver}.pdf")


@route("POST", r"/api/recipients/(\d+)/confirm", address=True)
def confirm(c, rid):
    r, inq = get_recipient(c, rid)
    check_writable(r)
    nans = db.row(c.conn, "SELECT COUNT(*) AS n FROM answers WHERE recipient_id=?", (rid,))["n"]
    if nans and not inq["allow_amend"]:
        raise ApiError(400, "この照会は回答後の訂正が認められていません。訂正が必要な場合は照会元に連絡してください。")
    if inq["deadline"] and inq["deadline"] < logic.today().isoformat() and not inq["allow_late"]:
        raise ApiError(400, "回答期限を過ぎているため回答できません。照会元に連絡してください。")
    data = c.body.get("data") if isinstance(c.body.get("data"), dict) else (r["draft"] or {})
    clean, errors = logic.validate_answer(inq["form"], data)
    if errors:
        raise ApiError(400, "入力内容を確認してください", {"fields": errors})
    h = logic.data_hash(clean)
    ap = db.row(c.conn, "SELECT data_hash FROM approval_pdfs WHERE recipient_id=? ORDER BY id DESC LIMIT 1", (rid,))
    match = None if not ap else (ap["data_hash"] == h)
    version = nans + 1
    now = db.now_str()
    c.conn.execute("""INSERT INTO answers(recipient_id,version,data,confirmed_at,user_id,address_id,approval_match)
                      VALUES(?,?,?,?,?,?,?)""", (rid, version, json.dumps(clean, ensure_ascii=False), now,
                                                 c.user["id"], c.address["id"], None if match is None else int(match)))
    c.conn.execute("UPDATE recipients SET status=?, draft=?, draft_updated_at=? WHERE id=?",
                   ("answered" if version == 1 else "amended", json.dumps(clean, ensure_ascii=False), now, rid))
    db.audit(c.conn, c.user["id"], c.address["id"], "confirm", f"recipient:{rid} v{version} match:{match}")
    return {"version": version, "approval_match": match}


@route("POST", r"/api/recipients/(\d+)/decline", address=True)
def decline(c, rid):
    r, inq = get_recipient(c, rid)
    check_writable(r)
    if r["status"] in logic.ANSWERED:
        raise ApiError(400, "回答済みの照会は「回答できない」にできません。")
    reason = str(c.body.get("reason") or "").strip()
    if not reason:
        raise ApiError(400, "回答できない理由を入力してください。", {"fields": {"reason": "理由を入力してください。"}})
    c.conn.execute("UPDATE recipients SET status='declined', decline_reason=? WHERE id=?", (reason, rid))
    logic.mail_to_address(c.conn, inq["from_address_id"], f"【回答不可】{inq['title']}",
                          f"{c.address['org_name']} {c.address['unit_name']} から回答できない旨の連絡がありました。\n理由：{reason}",
                          "notify", inq["id"])
    db.audit(c.conn, c.user["id"], c.address["id"], "decline", f"recipient:{rid}")
    return {"ok": True}


@route("POST", r"/api/recipients/(\d+)/forward", address=True)
def forward(c, rid):
    r, inq = get_recipient(c, rid)
    check_writable(r)
    if r["status"] in logic.ANSWERED:
        raise ApiError(400, "回答済みの照会は回せません。")
    to = db.row(c.conn, "SELECT * FROM addresses WHERE id=? AND active=1", (c.body.get("address_id"),))
    if not to or to["org_id"] != c.address["org_id"] or to["id"] == r["to_address_id"]:
        raise ApiError(400, "同じ団体の別の業務アドレスを選んでください。")
    if db.row(c.conn, "SELECT id FROM recipients WHERE inquiry_id=? AND to_address_id=? AND status<>'forwarded'",
              (inq["id"], to["id"])):
        raise ApiError(400, "選んだ業務アドレスにはすでにこの照会が届いています。")
    cur = c.conn.execute("INSERT INTO recipients(inquiry_id,to_address_id,status,draft) VALUES(?,?,'unopened',?)",
                         (inq["id"], to["id"], json.dumps(r["draft"], ensure_ascii=False) if r["draft"] else None))
    c.conn.execute("UPDATE recipients SET status='forwarded', forwarded_to_address_id=? WHERE id=?", (to["id"], rid))
    logic.mail_to_address(c.conn, to["id"], f"【照会（転送）】{inq['title']}（期限 {inq['deadline']}）",
                          f"{c.address['unit_name']} から照会「{inq['title']}」が回されました。システムでご確認ください。",
                          "forward", inq["id"])
    db.audit(c.conn, c.user["id"], c.address["id"], "forward", f"recipient:{rid} -> address:{to['id']}")
    return {"ok": True, "recipient_id": cur.lastrowid}


@route("POST", r"/api/recipients/(\d+)/messages", address=True)
def recipient_message(c, rid):
    r, inq = get_recipient(c, rid)
    body = str(c.body.get("body") or "").strip()
    if not body:
        raise ApiError(400, "質問の内容を入力してください。", {"fields": {"body": "質問の内容を入力してください。"}})
    cur = c.conn.execute("""INSERT INTO messages(inquiry_id,recipient_id,from_address_id,body,is_public_qa,created_at)
                            VALUES(?,?,?,?,0,?)""", (inq["id"], rid, c.address["id"], body, db.now_str()))
    logic.mail_to_address(c.conn, inq["from_address_id"], f"【質問】{inq['title']}",
                          f"{c.address['org_name']} {c.address['unit_name']} から質問が届きました。\n\n{body}", "notify", inq["id"])
    return {"id": cur.lastrowid}


# ---------- 組織管理 ----------
def admin_addresses_list(conn, org_id):
    out = db.rows(conn, "SELECT * FROM addresses WHERE org_id=? ORDER BY id", (org_id,))
    for a in out:
        a["members"] = db.rows(conn, """SELECT u.id, u.name FROM address_members m JOIN users u ON u.id=m.user_id
                                        WHERE m.address_id=? ORDER BY u.id""", (a["id"],))
    return out


@route("GET", "/api/admin/addresses")
def admin_addresses(c):
    require_admin(c)
    return admin_addresses_list(c.conn, c.user["org_id"])


def set_members(c, aid, member_ids):
    if member_ids is None:
        return
    valid = {u["id"] for u in db.rows(c.conn, "SELECT id FROM users WHERE org_id=?", (c.user["org_id"],))}
    if any(m not in valid for m in member_ids):
        raise ApiError(400, "担当者は自団体の利用者から選んでください。")
    c.conn.execute("DELETE FROM address_members WHERE address_id=?", (aid,))
    for m in member_ids:
        c.conn.execute("INSERT OR IGNORE INTO address_members VALUES(?,?)", (aid, m))


def check_address_body(c, b, org, current_id=None):
    if not str(b.get("unit_name") or "").strip():
        raise ApiError(400, "部署名を入力してください。", {"fields": {"unit_name": "部署名を入力してください。"}})
    err = logic.check_address_email(b.get("email"), org["domain"])
    if err:
        raise ApiError(400, err, {"fields": {"email": err}})
    if b.get("field") not in logic.FIELDS:
        raise ApiError(400, "業務分野を一覧から選んでください。", {"fields": {"field": "業務分野を一覧から選んでください。"}})
    dup = db.row(c.conn, "SELECT id FROM addresses WHERE lower(email)=lower(?) AND id<>?", (b["email"].strip(), current_id or 0))
    if dup:
        raise ApiError(400, "このメールアドレスはすでに登録されています。", {"fields": {"email": "すでに登録されています。"}})


@route("POST", "/api/admin/addresses")
def admin_create_address(c):
    require_admin(c)
    org = db.row(c.conn, "SELECT * FROM orgs WHERE id=?", (c.user["org_id"],))
    b = c.body
    check_address_body(c, b, org)
    cur = c.conn.execute("INSERT INTO addresses(org_id,unit_name,email,label,field,active,verified_at) VALUES(?,?,?,?,?,1,NULL)",
                         (org["id"], b["unit_name"].strip(), b["email"].strip(), (b.get("label") or b["unit_name"]).strip(), b["field"]))
    aid = cur.lastrowid
    set_members(c, aid, b.get("member_ids") or [])
    logic.send_mail(c.conn, b["email"].strip(), "【確認】業務アドレスの登録",
                    f"{org['name']} {b['unit_name']} の業務アドレスとして登録されました。\n心当たりがない場合は組織管理者に連絡してください。",
                    "invite", logic.mail_network(org["network"]))
    db.audit(c.conn, c.user["id"], None, "address_create", f"address:{aid} {b['email'].strip()}")
    return {"id": aid}


@route("PUT", r"/api/admin/addresses/(\d+)")
def admin_update_address(c, aid):
    require_admin(c)
    a = db.row(c.conn, "SELECT * FROM addresses WHERE id=? AND org_id=?", (aid, c.user["org_id"]))
    if not a:
        raise ApiError(404, "業務アドレスが見つかりません。")
    org = db.row(c.conn, "SELECT * FROM orgs WHERE id=?", (c.user["org_id"],))
    b = {**a, **{k: v for k, v in c.body.items() if k in ("unit_name", "email", "label", "field", "active")}}
    check_address_body(c, b, org, aid)
    c.conn.execute("UPDATE addresses SET unit_name=?, email=?, label=?, field=?, active=? WHERE id=?",
                   (b["unit_name"].strip(), b["email"].strip(), (b.get("label") or b["unit_name"]).strip(), b["field"],
                    1 if b.get("active") else 0, aid))
    set_members(c, aid, c.body.get("member_ids"))
    db.audit(c.conn, c.user["id"], None, "address_update", f"address:{aid}")
    return {"id": aid}


@route("DELETE", r"/api/admin/addresses/(\d+)")
def admin_delete_address(c, aid):
    require_admin(c)
    if not db.row(c.conn, "SELECT id FROM addresses WHERE id=? AND org_id=?", (aid, c.user["org_id"])):
        raise ApiError(404, "業務アドレスが見つかりません。")
    c.conn.execute("UPDATE addresses SET active=0 WHERE id=?", (aid,))
    db.audit(c.conn, c.user["id"], None, "address_disable", f"address:{aid}")
    return {"ok": True}


@route("GET", "/api/admin/users")
def admin_users(c):
    require_admin(c)
    return db.rows(c.conn, "SELECT id, name, email, role FROM users WHERE org_id=? ORDER BY id", (c.user["org_id"],))


@route("GET", "/api/audit")
def audit_log(c):
    require_admin(c)
    org = c.user["org_id"]
    return db.rows(c.conn, """SELECT au.id, au.at, au.user_id, u.name AS user_name, au.address_id, a.email AS address_email,
                              au.action, au.target FROM audit au
                              LEFT JOIN users u ON u.id=au.user_id LEFT JOIN addresses a ON a.id=au.address_id
                              WHERE u.org_id=? OR (au.user_id IS NULL AND a.org_id=?)
                              ORDER BY au.at DESC, au.id DESC LIMIT 500""", (org, org))


# ---------- デモ用 ----------
@route("GET", "/api/outbox")
def outbox(c):
    return db.rows(c.conn, "SELECT * FROM outbox ORDER BY created_at DESC, id DESC")


@route("POST", "/api/dev/run-reminders")
def dev_reminders(c):
    try:
        on = date.fromisoformat(c.body.get("date") or logic.today().isoformat())
    except (TypeError, ValueError):
        raise ApiError(400, "日付は「2026-12-03」の形式で指定してください。")
    return {"sent": logic.run_reminders(c.conn, on)}


# ---------- HTTP ハンドラ ----------
PUBLIC = {"/api/demo-users", "/api/login"}


class Handler(BaseHTTPRequestHandler):
    server_version = "ShokaiPrototype/0.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_PUT(self):
        self.dispatch("PUT")

    def do_DELETE(self):
        self.dispatch("DELETE")

    def send_body(self, status, data, ctype, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def send_json(self, status, obj, headers=None):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_body(status, data, "application/json; charset=utf-8", {"Cache-Control": "no-store", **(headers or {})})

    def dispatch(self, method):
        url = urlparse(self.path)
        if not url.path.startswith("/api/"):
            return self.serve_static(url.path) if method == "GET" else self.send_json(405, {"error": "許可されていない操作です。"})
        conn = db.connect()
        try:
            status, result, headers = self.handle_api(conn, method, url)
            conn.commit()
        except ApiError as e:
            conn.rollback()
            status, result, headers = e.status, {"error": e.message, **e.extra}, {}
        except ImportError:
            conn.rollback()
            traceback.print_exc()
            status, result, headers = 503, {"error": "PDF出力機能を準備中です。しばらくしてからお試しください。"}, {}
        except Exception:
            conn.rollback()
            traceback.print_exc()
            status, result, headers = 500, {"error": "サーバでエラーが発生しました。時間をおいて再度お試しください。"}, {}
        finally:
            conn.close()
        if isinstance(result, FileResponse):
            h = {"Cache-Control": "no-store"}
            if result.filename:
                h["Content-Disposition"] = f"inline; filename=\"download\"; filename*=UTF-8''{quote(result.filename)}"
            self.send_body(status, result.data, result.ctype, h)
        else:
            self.send_json(status, result, headers)

    def handle_api(self, conn, method, url):
        # ルート検索
        found = None
        path_matched = False
        for m, rx, fn, needs_addr in ROUTES:
            mt = rx.match(url.path)
            if mt:
                path_matched = True
                if m == method:
                    found = (fn, needs_addr, [int(g) for g in mt.groups()])
                    break
        if not found:
            raise ApiError(405 if path_matched else 404, "許可されていない操作です。" if path_matched else "見つかりません。")
        fn, needs_addr, args = found
        query = parse_qs(url.query)

        # 本文
        body = {}
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            raw = self.rfile.read(length)
            try:
                body = json.loads(raw.decode("utf-8")) if raw.strip() else {}
            except (ValueError, UnicodeDecodeError):
                raise ApiError(400, "リクエストの形式が正しくありません（JSON）。")
            if not isinstance(body, dict):
                raise ApiError(400, "リクエストの形式が正しくありません（JSON）。")

        # 認証（cookie uid）
        user = None
        if url.path not in PUBLIC:
            ck = cookies.SimpleCookie(self.headers.get("Cookie") or "")
            uid = ck["uid"].value if "uid" in ck else ""
            user = db.row(conn, "SELECT * FROM users WHERE id=?", (uid,)) if uid.isdigit() else None
            if not user and url.path != "/api/logout":
                raise ApiError(401, "ログインしてください。")

        # 業務アドレス（X-Address-Id ヘッダ、ダウンロード用に ?address_id= も可）
        address = None
        if needs_addr:
            raw_aid = self.headers.get("X-Address-Id") or query.get("address_id", [""])[0]
            if not str(raw_aid).isdigit():
                raise ApiError(400, "業務アドレスを選んでください。")
            address = db.row(conn, """SELECT a.*, o.name AS org_name FROM address_members m
                                       JOIN addresses a ON a.id=m.address_id JOIN orgs o ON o.id=a.org_id
                                       WHERE m.address_id=? AND m.user_id=? AND a.active=1""", (int(raw_aid), user["id"]))
            if not address:
                raise ApiError(403, "この業務アドレスの担当者ではありません。担当の業務アドレスに切り替えてください。")

        c = Ctx(conn, user, address, body, query)
        c.set_cookie = None
        result = fn(c, *args)
        headers = {"Set-Cookie": c.set_cookie} if c.set_cookie else {}
        return 200, result, headers

    def serve_static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        full = os.path.realpath(os.path.join(STATIC_DIR, path.lstrip("/")))
        root = os.path.realpath(STATIC_DIR)
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return self.send_body(404, "見つかりません".encode("utf-8"), "text/plain; charset=utf-8")
        ext = os.path.splitext(full)[1].lower()
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
                 ".svg": "image/svg+xml"}.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
        with open(full, "rb") as f:
            data = f.read()
        self.send_body(200, data, ctype, {"Cache-Control": "no-cache"})


# ---------- リマインド定期実行 ----------
def reminder_loop():
    while True:
        try:
            conn = db.connect()
            try:
                n = logic.run_reminders(conn, logic.today())
                if n:
                    print(f"[reminder] {n} 件送信", flush=True)
            finally:
                conn.close()
        except Exception:
            traceback.print_exc()
        time.sleep(60)


def main():
    db.init(reset="--reset" in sys.argv)
    threading.Thread(target=reminder_loop, daemon=True).start()
    port = int(os.environ.get("PORT", "8000"))
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"団体間照会・回答システム: http://localhost:{port}  (DB: {db.db_path()})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
