"""業務ロジック：回答の検証・正規化、宛先解決、集計、リマインド、出力。"""
import csv
import hashlib
import io
import json
import re
import secrets
import statistics
import unicodedata
from datetime import date, datetime, timedelta

import db

FIELDS = ["代表", "防災", "統計", "物流", "環境"]
FREEMAIL = {"gmail.com", "googlemail.com", "yahoo.co.jp", "yahoo.com", "outlook.com", "outlook.jp",
            "hotmail.com", "hotmail.co.jp", "live.jp", "icloud.com", "me.com", "mac.com", "aol.com",
            "docomo.ne.jp", "ezweb.ne.jp", "au.com", "softbank.ne.jp", "i.softbank.jp", "proton.me"}
ANSWERED = ("answered", "amended")
CLOSED = ("answered", "amended", "declined", "forwarded")  # 回答待ちでない状態


def mail_network(org_network):
    """団体のネットワーク種別からメール経路を決める"""
    return "lgwan" if org_network == "lgwan" else "internet"


def new_code():
    a = secrets.token_hex(2).upper()
    b = secrets.token_hex(2).upper()
    return f"{a}-{b}"


def data_hash(clean):
    s = json.dumps(clean, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def today():
    return date.today()


def is_overdue(deadline, status, on=None):
    on = on or today()
    return bool(deadline) and deadline < on.isoformat() and status not in CLOSED


def days_left(deadline, on=None):
    if not deadline:
        return None
    try:
        return (date.fromisoformat(deadline) - (on or today())).days
    except ValueError:
        return None


# ---------- 回答の検証・正規化 ----------
def _is_empty(v):
    if v is None or v == "" or v == []:
        return True
    if isinstance(v, list) and all(isinstance(r, list) and all(c is None or c == "" for c in r) for r in v):
        return True
    return False


def _to_number(v):
    """数値または数値文字列を int/float に。変換できなければ ValueError。"""
    if isinstance(v, bool):
        raise ValueError
    if isinstance(v, (int, float)):
        n = v
    elif isinstance(v, str):
        s = unicodedata.normalize("NFKC", v).replace(",", "").strip()
        if not re.fullmatch(r"-?\d+(\.\d+)?", s):
            raise ValueError
        n = float(s)
    else:
        raise ValueError
    if isinstance(n, float) and n.is_integer():
        n = int(n)
    return n


def is_visible(q, data):
    """show_if 条件を評価（条件なしは常に表示）"""
    cond = q.get("show_if")
    if not cond:
        return True
    v = data.get(cond.get("q"))
    if "equals" in cond:
        target = cond["equals"]
        return target in v if isinstance(v, list) else v == target
    if "in" in cond:
        return v in cond["in"]
    return True


def _fmt_num(n):
    return f"{n:,}" if isinstance(n, int) else str(n)


def validate_answer(form, data):
    """回答を検証して (clean, errors) を返す。
    clean: 型を正規化し、非表示・空の設問を除いたもの（ハッシュ計算にも使う）
    errors: {qid: 直し方つきメッセージ}"""
    data = data if isinstance(data, dict) else {}
    questions = (form or {}).get("questions", [])
    conv, errors = {}, {}
    for q in questions:
        qid, t, v = q.get("id"), q.get("type"), data.get(q.get("id"))
        if _is_empty(v):
            continue
        try:
            if t == "number":
                conv[qid] = _to_number(v)
            elif t == "multi":
                conv[qid] = [str(x) for x in v] if isinstance(v, list) else [str(v)]
            elif t == "table":
                if not isinstance(v, list):
                    raise ValueError
                nr, nc = len(q.get("rows", [])), len(q.get("columns", []))
                grid = []
                for i in range(nr):
                    src = v[i] if i < len(v) and isinstance(v[i], list) else []
                    line = []
                    for j in range(nc):
                        c = src[j] if j < len(src) else None
                        if c is None or (isinstance(c, str) and c.strip() == ""):
                            line.append(None)
                        else:
                            try:
                                line.append(_to_number(c))
                            except ValueError:
                                errors[qid] = (f"表の「{q['rows'][i]}／{q['columns'][j]}」は半角数字で入力してください"
                                               "（例: 12）。該当がなければ 0 を入力してください。")
                                line.append(c)
                    grid.append(line)
                conv[qid] = grid
            else:
                conv[qid] = v if isinstance(v, str) else str(v)
        except (ValueError, TypeError):
            if t == "number":
                errors[qid] = "半角数字で入力してください（例: 1200）。単位や文字は入れないでください。"
            else:
                errors[qid] = "回答の形式が正しくありません。入力し直してください。"

    clean = {}
    for q in questions:
        qid, t = q.get("id"), q.get("type")
        if not is_visible(q, conv):
            errors.pop(qid, None)  # 非表示の設問は検証しない
            continue
        v = conv.get(qid)
        if qid in errors:
            continue
        if v is None or _is_empty(v):
            if q.get("required"):
                errors[qid] = {
                    "single": "選択肢から1つ選んでください。",
                    "multi": "当てはまるものを1つ以上選んでください。",
                    "number": "数値を入力してください（該当がなければ 0）。",
                    "date": "日付を入力してください（例: 2026-12-03）。",
                    "table": "表の数値を入力してください（該当がなければ 0）。",
                }.get(t, "この設問は回答が必要です。入力してください。")
            continue
        if t == "number":
            lo, hi, unit = q.get("min"), q.get("max"), q.get("unit", "")
            if (lo is not None and v < lo) or (hi is not None and v > hi):
                if lo is not None and hi is not None:
                    errors[qid] = f"{_fmt_num(lo)}{unit}以上{_fmt_num(hi)}{unit}以下の数値を入力してください。"
                elif lo is not None:
                    errors[qid] = f"{_fmt_num(lo)}{unit}以上の数値を入力してください。"
                else:
                    errors[qid] = f"{_fmt_num(hi)}{unit}以下の数値を入力してください。"
                continue
        elif t == "date":
            ok = bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", v))
            if ok:
                try:
                    date.fromisoformat(v)
                except ValueError:
                    ok = False
            if not ok:
                errors[qid] = "日付は「2026-12-03」の形式（年-月-日）で、実在する日付を入力してください。"
                continue
        elif t == "single":
            if v not in q.get("options", []):
                errors[qid] = "表示されている選択肢の中から選んでください。"
                continue
        elif t == "multi":
            opts = q.get("options", [])
            if any(x not in opts for x in v):
                errors[qid] = "表示されている選択肢の中から選んでください。"
                continue
            v = [o for o in opts if o in v]  # 選択肢の順に並べる
        elif t == "table":
            if q.get("required") and any(c is None for r in v for c in r):
                errors[qid] = "表のすべての欄に数値を入力してください（該当がなければ 0）。"
                continue
            lo, hi = q.get("min"), q.get("max")
            bad = [c for r in v for c in r if c is not None and ((lo is not None and c < lo) or (hi is not None and c > hi))]
            if bad:
                errors[qid] = "表の数値が入力できる範囲を超えています。値を確認してください。"
                continue
        clean[qid] = v
    return clean, errors


def validate_form(form):
    """照会側のフォーム定義の簡易チェック。エラー文字列または None"""
    if not isinstance(form, dict) or not isinstance(form.get("questions"), list):
        return "回答フォームの形式が正しくありません。"
    seen = set()
    for i, q in enumerate(form["questions"], 1):
        if not isinstance(q, dict) or not q.get("id") or q.get("type") not in (
                "single", "multi", "number", "date", "text", "textarea", "table"):
            return f"{i}問目の設問の種類が正しくありません。"
        if q["id"] in seen:
            return f"{i}問目の設問IDが重複しています。"
        seen.add(q["id"])
        if not str(q.get("label", "")).strip():
            return f"{i}問目の設問文を入力してください。"
        if q["type"] in ("single", "multi") and not q.get("options"):
            return f"{i}問目「{q['label']}」の選択肢を1つ以上入力してください。"
        if q["type"] == "table" and (not q.get("rows") or not q.get("columns")):
            return f"{i}問目「{q['label']}」の表の行と列を入力してください。"
    return None


# ---------- 宛先 ----------
def groups(conn):
    """宛先グループ（団体データから算出）"""
    orgs = db.rows(conn, "SELECT id,name,kind,industry FROM orgs WHERE verified=1 ORDER BY id")
    munis = [o["id"] for o in orgs if o["kind"] == "自治体" and not o["name"].endswith(("県", "都", "道", "府"))]
    return [
        {"id": 1, "name": "みどり県内の全市町村", "org_ids": munis},
        {"id": 2, "name": "全自治体", "org_ids": [o["id"] for o in orgs if o["kind"] == "自治体"]},
        {"id": 3, "name": "みどり県物流協会の会員企業",
         "org_ids": [o["id"] for o in orgs if o["kind"] == "法人" and o["industry"] == "運輸業"]},
        {"id": 4, "name": "全団体", "org_ids": [o["id"] for o in orgs]},
    ]


def resolve_addresses(conn, address_ids, org_ids, group_ids, field):
    """宛先指定をアドレスIDの一覧へ。団体指定は field のアドレス、無ければ代表。"""
    result = []
    for aid in address_ids or []:
        a = db.row(conn, """SELECT a.id FROM addresses a JOIN orgs o ON o.id=a.org_id
                            WHERE a.id=? AND a.active=1 AND o.verified=1""", (aid,))
        if a:
            result.append(a["id"])
    oids = list(org_ids or [])
    gmap = {g["id"]: g for g in groups(conn)}
    for gid in group_ids or []:
        if gid in gmap:
            oids += gmap[gid]["org_ids"]
    for oid in oids:
        addrs = db.rows(conn, """SELECT a.id, a.field FROM addresses a JOIN orgs o ON o.id=a.org_id
                                 WHERE a.org_id=? AND a.active=1 AND o.verified=1 ORDER BY a.id""", (oid,))
        pick = next((a for a in addrs if field and a["field"] == field), None) \
            or next((a for a in addrs if a["field"] == "代表"), None) or (addrs[0] if addrs else None)
        if pick:
            result.append(pick["id"])
    seen, out = set(), []
    for a in result:
        if a not in seen:
            seen.add(a)
            out.append(a)
    return out


def send_mail(conn, to_email, subject, body, kind, network, inquiry_id=None):
    """メール送信の代わりに outbox に記録する"""
    conn.execute("""INSERT INTO outbox(to_email,subject,body,kind,network,inquiry_id,created_at)
                    VALUES(?,?,?,?,?,?,?)""", (to_email, subject, body, kind, network, inquiry_id, db.now_str()))


def mail_to_address(conn, address_id, subject, body, kind, inquiry_id=None):
    info = db.address_info(conn, address_id)
    send_mail(conn, info["email"], subject, f"{info['org_name']} {info['unit_name']} 御中\n\n{body}",
              kind, mail_network(info["network"]), inquiry_id)


# ---------- 照会・回答の参照 ----------
def inquiry_row(conn, inquiry_id):
    inq = db.row(conn, """SELECT i.*, a.unit_name AS from_unit, a.email AS from_email, o.name AS from_org,
                          o.id AS from_org_id, o.stamps AS from_stamps
                          FROM inquiries i JOIN addresses a ON a.id=i.from_address_id JOIN orgs o ON o.id=a.org_id
                          WHERE i.id=?""", (inquiry_id,))
    if inq:
        inq["form"] = json.loads(inq["form"] or '{"questions":[]}')
        inq["reminder_offsets"] = json.loads(inq["reminder_offsets"] or "[]")
    return inq


def inquiry_pdf_dict(inq):
    return {k: inq.get(k) for k in ("title", "body", "deadline", "from_org", "from_unit", "from_email")}


def recipient_rows(conn, inquiry_id, kind=None, region=None, include_forwarded=False):
    """宛先一覧（団体・アドレス・最新確定回答つき）"""
    sql = """SELECT r.*, a.email, a.unit_name, a.org_id, o.name AS org_name, o.kind AS org_kind, o.region AS org_region
             FROM recipients r JOIN addresses a ON a.id=r.to_address_id JOIN orgs o ON o.id=a.org_id
             WHERE r.inquiry_id=?"""
    args = [inquiry_id]
    if not include_forwarded:
        sql += " AND r.status<>'forwarded'"
    if kind:
        sql += " AND o.kind=?"
        args.append(kind)
    if region:
        sql += " AND o.region=?"
        args.append(region)
    out = db.rows(conn, sql + " ORDER BY r.id", args)
    for r in out:
        r["latest"] = latest_answer(conn, r["id"])
        first = db.row(conn, "SELECT confirmed_at FROM answers WHERE recipient_id=? ORDER BY version LIMIT 1", (r["id"],))
        r["first_confirmed_at"] = first["confirmed_at"] if first else None
    return out


def latest_answer(conn, rid):
    a = db.row(conn, "SELECT * FROM answers WHERE recipient_id=? ORDER BY version DESC LIMIT 1", (rid,))
    if a:
        a["data"] = json.loads(a["data"] or "{}")
    return a


def timeline(recips, inq):
    """回答（初回確定）の累積推移。送付日〜今日（または最終確定日）を日ごとに。"""
    dates = sorted(r["first_confirmed_at"][:10] for r in recips
                   if r["status"] in ANSWERED and r["first_confirmed_at"])
    start = (inq.get("sent_at") or inq.get("created_at") or db.now_str())[:10]
    if dates and dates[0] < start:
        start = dates[0]
    end = max([today().isoformat()] + dates[-1:])
    d0, d1 = date.fromisoformat(start), date.fromisoformat(end)
    days = [(d0 + timedelta(days=i)).isoformat() for i in range((d1 - d0).days + 1)]
    if len(days) > 62:  # 長期間は変化点だけ
        days = sorted(set(dates + [start, end]))
    return [{"date": dd, "cumulative": sum(1 for x in dates if x <= dd)} for dd in days]


def rate(answered, total):
    return round(answered * 100.0 / total, 1) if total else 0.0


def respondent_labels(recips, masked):
    """表示名「団体名 部署名」、マスク時は「回答者A,B..」"""
    labels = {}
    for i, r in enumerate(recips):
        if masked:
            labels[r["id"]] = "回答者" + (chr(ord("A") + i) if i < 26 else str(i + 1))
        else:
            labels[r["id"]] = f"{r['org_name']} {r['unit_name']}"
    return labels


# ---------- 集計 ----------
def _num(v):
    return int(v) if isinstance(v, float) and v.is_integer() else (round(v, 2) if isinstance(v, float) else v)


def aggregate(conn, inquiry_id, kind=None, region=None, masked=False):
    inq = inquiry_row(conn, inquiry_id)
    recips = recipient_rows(conn, inquiry_id, kind or None, region or None)
    answered = [r for r in recips if r["status"] in ANSWERED and r["latest"]]
    labels = respondent_labels(recips, masked)
    out = {"inquiry_id": inquiry_id, "as_of": datetime.now().strftime("%Y-%m-%d %H:%M"),
           "total": len(recips), "answered": len(answered), "rate": rate(len(answered), len(recips)),
           "timeline": timeline(recips, inq), "questions": []}
    for q in inq["form"].get("questions", []):
        t = q.get("type")
        vals = []  # (label, value)
        for r in answered:
            data = r["latest"]["data"]
            if not is_visible(q, data):
                continue
            v = data.get(q["id"])
            if not _is_empty(v):
                vals.append((labels[r["id"]], v))
        base = {"id": q["id"], "label": q.get("label", "")}
        if t in ("single", "multi"):
            counts = {o: 0 for o in q.get("options", [])}
            for _, v in vals:
                for x in (v if isinstance(v, list) else [v]):
                    counts[x] = counts.get(x, 0) + 1
            base.update({"type": "choice", "multi": t == "multi", "n": len(vals),
                         "counts": [{"option": k, "count": c} for k, c in counts.items()]})
        elif t == "number":
            nums = [v for _, v in vals if isinstance(v, (int, float))]
            base.update({"type": "number", "unit": q.get("unit", ""), "n": len(nums),
                         "sum": _num(sum(nums)) if nums else None,
                         "avg": _num(round(sum(nums) / len(nums), 2)) if nums else None,
                         "min": min(nums) if nums else None, "max": max(nums) if nums else None,
                         "median": _num(statistics.median(nums)) if nums else None,
                         "by_org": [{"org": lb, "value": v} for lb, v in vals if isinstance(v, (int, float))]})
        elif t == "table":
            rws, cols = q.get("rows", []), q.get("columns", [])
            totals = [[0 for _ in cols] for _ in rws]
            for _, grid in vals:
                for i in range(len(rws)):
                    for j in range(len(cols)):
                        try:
                            c = grid[i][j]
                        except (IndexError, TypeError):
                            c = None
                        if isinstance(c, (int, float)):
                            totals[i][j] += c
            base.update({"type": "table", "n": len(vals), "rows": rws, "columns": cols,
                         "totals": [[_num(c) for c in r] for r in totals],
                         "by_org": [{"org": lb, "values": g} for lb, g in vals]})
        else:
            base.update({"type": "list", "n": len(vals), "items": [{"org": lb, "value": v} for lb, v in vals]})
        out["questions"].append(base)
    return out


# ---------- 出力（CSV / Excel） ----------
def export_table(conn, inquiry_id, kind=None, region=None):
    """1行1団体の表（ヘッダ行, データ行...）"""
    inq = inquiry_row(conn, inquiry_id)
    qs = inq["form"].get("questions", [])
    header = ["団体名", "部署名", "業務アドレス", "団体種別", "地域", "状況", "確定日時", "版"]
    for q in qs:
        if q.get("type") == "table":
            header += [f"{q['label']}-{r}-{c}" for r in q.get("rows", []) for c in q.get("columns", [])]
        else:
            header.append(q["label"] + (f"（{q['unit']}）" if q.get("unit") else ""))
    lines = [header]
    for r in recipient_rows(conn, inquiry_id, kind or None, region or None):
        la = r["latest"]
        data = la["data"] if la else {}
        line = [r["org_name"], r["unit_name"], r["email"], r["org_kind"], r["org_region"], STATUS_JA.get(r["status"], r["status"]),
                la["confirmed_at"] if la else "", la["version"] if la else ""]
        for q in qs:
            v = data.get(q["id"])
            if q.get("type") == "table":
                for i in range(len(q.get("rows", []))):
                    for j in range(len(q.get("columns", []))):
                        try:
                            c = v[i][j]
                        except (IndexError, TypeError):
                            c = None
                        line.append("" if c is None else c)
            elif isinstance(v, list):
                line.append("、".join(v))
            else:
                line.append("" if v is None else v)
        lines.append(line)
    return lines


def to_csv(lines):
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\r\n").writerows(lines)
    return ("﻿" + buf.getvalue()).encode("utf-8")  # Excel 用に BOM 付き


def to_xlsx(lines, title):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "回答一覧"
    for line in lines:
        ws.append(line)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DCE6F2")
    for i, col in enumerate(ws.columns, 1):
        width = max(len(str(c.value or "")) for c in col)
        ws.column_dimensions[col[0].column_letter].width = min(max(10, width * 2), 50)
    ws.freeze_panes = "B2"
    info = wb.create_sheet("照会情報")
    info.append(["件名", title])
    info.append(["出力日時", datetime.now().strftime("%Y-%m-%d %H:%M")])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


STATUS_JA = {"unopened": "未開封", "drafting": "作成中", "approving": "決裁中", "answered": "回答済",
             "amended": "訂正済", "declined": "回答不可", "forwarded": "転送済"}


# ---------- リマインド ----------
def run_reminders(conn, on):
    """on（date）を今日とみなし、期限からの日数が一致するリマインドを送る。送信件数を返す。"""
    on_s = on.isoformat()
    sent = 0
    for inq in db.rows(conn, "SELECT id FROM inquiries WHERE status='sent'"):
        inq = inquiry_row(conn, inq["id"])
        if not inq["deadline"]:
            continue
        dl = date.fromisoformat(inq["deadline"])
        for off in inq["reminder_offsets"]:
            if (dl + timedelta(days=int(off))) != on:
                continue
            if db.row(conn, "SELECT 1 AS x FROM reminder_log WHERE inquiry_id=? AND offset_days=?", (inq["id"], off)):
                continue
            targets = ("unopened",) if inq["reminder_target"] == "unopened" else ("unopened", "drafting", "approving")
            ph = ",".join("?" * len(targets))
            recs = db.rows(conn, f"SELECT * FROM recipients WHERE inquiry_id=? AND status IN ({ph})", (inq["id"], *targets))
            for r in recs:
                mail_to_address(conn, r["to_address_id"], remind_subject(inq), remind_body(inq, off), "remind", inq["id"])
                sent += 1
            conn.execute("INSERT INTO reminder_log VALUES(?,?,?)", (inq["id"], off, on_s))
            db.audit(conn, None, inq["from_address_id"], "remind", f"inquiry:{inq['id']} offset:{off} sent:{len(recs)}")
    conn.commit()
    return sent


def remind_subject(inq):
    return f"【リマインド】{inq['title']}（期限 {inq['deadline']}）"


def remind_body(inq, off=None, note=""):
    if off is None:
        when = ""
    elif off < 0:
        when = f"回答期限まであと{-off}日です。"
    elif off == 0:
        when = "本日が回答期限です。"
    else:
        when = f"回答期限を{off}日過ぎています。"
    text = f"{inq['from_org']} {inq['from_unit']} からの照会「{inq['title']}」について、回答をお願いします。{when}"
    if note:
        text += f"\n\n照会元からのメッセージ：\n{note}"
    return text + "\nシステムにログインしてご確認ください。"


def reminders_sent(conn, inquiry_id, email):
    return db.row(conn, "SELECT COUNT(*) AS n FROM outbox WHERE inquiry_id=? AND to_email=? AND kind='remind'",
                  (inquiry_id, email))["n"]


# ---------- アドレス検証 ----------
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@([A-Za-z0-9\-]+\.)+[A-Za-z0-9\-]+$")


def check_address_email(email, org_domain):
    """業務アドレスのメール検証。問題があればメッセージを返す。"""
    email = (email or "").strip()
    if not EMAIL_RE.match(email):
        return "メールアドレスの形式が正しくありません（例: bousai@city.example）。"
    dom = email.split("@", 1)[1].lower()
    if dom in FREEMAIL:
        return f"フリーメール（{dom}）は業務アドレスに使えません。団体のドメイン（@{org_domain}）のアドレスを入力してください。"
    if dom != org_domain.lower() and not dom.endswith("." + org_domain.lower()):
        return f"団体のドメインと一致しません。@{org_domain} のアドレスを入力してください。"
    return None
