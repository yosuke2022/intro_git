"""データベース（SQLite）：スキーマ・接続・共通クエリ・シードデータ。"""
import json
import os
import sqlite3
from datetime import date, datetime, timedelta

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def db_path():
    return os.environ.get("DB_PATH") or os.path.join(BASE_DIR, "data.db")


SCHEMA = """
CREATE TABLE IF NOT EXISTS orgs(
  id INTEGER PRIMARY KEY, name TEXT, kind TEXT, ident TEXT, domain TEXT, network TEXT,
  verified INTEGER, industry TEXT, region TEXT, size INTEGER, stamps TEXT);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, name TEXT, email TEXT, org_id INTEGER, role TEXT);
CREATE TABLE IF NOT EXISTS addresses(
  id INTEGER PRIMARY KEY, org_id INTEGER, unit_name TEXT, email TEXT, label TEXT, field TEXT,
  active INTEGER DEFAULT 1, verified_at TEXT);
CREATE TABLE IF NOT EXISTS address_members(address_id INTEGER, user_id INTEGER,
  PRIMARY KEY(address_id, user_id));
CREATE TABLE IF NOT EXISTS inquiries(
  id INTEGER PRIMARY KEY, from_address_id INTEGER, title TEXT, body TEXT, deadline TEXT,
  status TEXT, form TEXT, allow_late INTEGER, allow_amend INTEGER, share_results INTEGER,
  hide_respondents INTEGER, reminder_offsets TEXT, reminder_target TEXT, created_at TEXT, sent_at TEXT);
CREATE TABLE IF NOT EXISTS recipients(
  id INTEGER PRIMARY KEY, inquiry_id INTEGER, to_address_id INTEGER, status TEXT, opened_at TEXT,
  draft TEXT, draft_updated_at TEXT, forwarded_to_address_id INTEGER, decline_reason TEXT);
CREATE TABLE IF NOT EXISTS answers(
  id INTEGER PRIMARY KEY, recipient_id INTEGER, version INTEGER, data TEXT, confirmed_at TEXT,
  user_id INTEGER, address_id INTEGER, approval_match INTEGER);
CREATE TABLE IF NOT EXISTS approval_pdfs(
  id INTEGER PRIMARY KEY, recipient_id INTEGER, code TEXT, data_hash TEXT, version_label INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, inquiry_id INTEGER, recipient_id INTEGER, from_address_id INTEGER,
  body TEXT, is_public_qa INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS outbox(
  id INTEGER PRIMARY KEY, to_email TEXT, subject TEXT, body TEXT, kind TEXT, network TEXT,
  inquiry_id INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS reminder_log(inquiry_id INTEGER, offset_days INTEGER, run_date TEXT);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY, at TEXT, user_id INTEGER, address_id INTEGER, action TEXT, target TEXT);
"""


# ---------- 接続・クエリ補助 ----------
def connect():
    conn = sqlite3.connect(db_path(), timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def rows(conn, sql, args=()):
    return [dict(r) for r in conn.execute(sql, args)]


def row(conn, sql, args=()):
    r = conn.execute(sql, args).fetchone()
    return dict(r) if r else None


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def audit(conn, user_id, address_id, action, target):
    conn.execute("INSERT INTO audit(at,user_id,address_id,action,target) VALUES(?,?,?,?,?)",
                 (now_str(), user_id, address_id, action, target))


def address_info(conn, address_id):
    """アドレス＋団体情報（表示・送信に使う）"""
    return row(conn, """SELECT a.*, o.name AS org_name, o.network AS network, o.kind AS org_kind,
                        o.region AS org_region, o.domain AS org_domain, o.stamps AS org_stamps
                        FROM addresses a JOIN orgs o ON o.id=a.org_id WHERE a.id=?""", (address_id,))


def init(reset=False):
    """DB を用意する。無ければ（または reset 時）作成してシード投入。"""
    path = db_path()
    if reset and os.path.exists(path):
        os.remove(path)
        for ext in ("-wal", "-shm", "-journal"):
            if os.path.exists(path + ext):
                os.remove(path + ext)
    fresh = not os.path.exists(path)
    conn = connect()
    conn.executescript(SCHEMA)
    if fresh or row(conn, "SELECT COUNT(*) AS n FROM orgs")["n"] == 0:
        seed(conn)
    conn.commit()
    conn.close()


# ---------- シードデータ（すべて架空） ----------
DEMO_FORM = {"questions": [
    {"id": "q1", "type": "single", "label": "BCPを策定していますか", "required": True,
     "options": ["策定済", "策定中", "未策定"]},
    {"id": "q2", "type": "multi", "label": "備蓄品目", "options": ["水", "食料", "毛布"]},
    {"id": "q3", "type": "number", "label": "備蓄水量", "unit": "L", "min": 0, "max": 1000000, "required": True},
    {"id": "q4", "type": "date", "label": "策定日", "show_if": {"q": "q1", "equals": "策定済"}},
    {"id": "q5", "type": "text", "label": "担当部署名"},
    {"id": "q6", "type": "textarea", "label": "課題"},
    {"id": "q7", "type": "table", "label": "車両台数", "rows": ["トラック", "バン"], "columns": ["保有", "うち稼働"]},
]}

FORM2 = {"questions": [
    {"id": "q1", "type": "number", "label": "12月の車両稼働率見込み", "unit": "%", "min": 0, "max": 100, "required": True},
    {"id": "q2", "type": "single", "label": "臨時便の受託", "required": True, "options": ["可能", "一部可能", "困難"]},
    {"id": "q3", "type": "table", "label": "ドライバー数", "rows": ["正社員", "契約社員"], "columns": ["12月見込み"]},
    {"id": "q4", "type": "textarea", "label": "協会への要望"},
]}

FORM3 = {"questions": [
    {"id": "q1", "type": "number", "label": "今年度の補助金申請件数", "unit": "件", "min": 0, "required": True},
    {"id": "q2", "type": "text", "label": "担当課名"},
    {"id": "q3", "type": "textarea", "label": "備考"},
]}

STAMPS_PREF = ["担当", "課長補佐", "課長"]
STAMPS_CITY = ["担当", "係長", "課長"]
STAMPS_CORP = ["担当", "部長"]

# 団体: (name, kind, ident, domain, network, industry, region, size, stamps)
ORGS = [
    ("みどり県", "自治体", "990001", "pref.midori.example", "both", "", "県全域", 1200000, STAMPS_PREF),
    ("あおば市", "自治体", "992011", "city.aoba.example", "both", "", "中央地域", 310000, STAMPS_CITY),
    ("かわせ町", "自治体", "993421", "town.kawase.example", "lgwan", "", "北部地域", 18000, STAMPS_CITY),
    ("やまびこ村", "自治体", "993831", "vill.yamabiko.example", "lgwan", "", "北部地域", 2400, ["担当", "課長"]),
    ("株式会社さくら物流", "法人", "9000000000001", "sakura-logi.example", "internet", "運輸業", "中央地域", 850, STAMPS_CORP),
    ("株式会社ひかり運輸", "法人", "9000000000002", "hikari-unyu.example", "internet", "運輸業", "南部地域", 320, STAMPS_CORP),
    ("一般社団法人みどり県物流協会", "その他", "9000000000003", "midori-logi-assn.example", "internet", "業界団体", "中央地域", 12, ["担当", "事務局長"]),
]

# アドレス: org_index -> [(unit_name, local, label, field)]
ADDRS = {
    0: [("総務部 総務課", "daihyo", "みどり県 代表", "代表"),
        ("防災危機管理課", "bousai", "防災危機管理課", "防災"),
        ("統計調査課", "toukei", "統計調査課", "統計")],
    1: [("総務課", "daihyo", "あおば市 代表", "代表"),
        ("危機管理課", "kikikanri", "危機管理課", "防災"),
        ("企画課 統計係", "toukei", "企画課 統計係", "統計")],
    2: [("総務課", "daihyo", "かわせ町 代表", "代表"),
        ("総務課 防災係", "bousai", "総務課 防災係", "防災")],
    3: [("総務課", "daihyo", "やまびこ村 代表", "代表"),
        ("産業建設課", "kankyo", "産業建設課（環境）", "環境")],
    4: [("総務部", "info", "さくら物流 代表", "代表"),
        ("物流企画部", "logi", "物流企画部", "物流")],
    5: [("総務部", "info", "ひかり運輸 代表", "代表"),
        ("運行管理部", "unkou", "運行管理部", "物流")],
    6: [("事務局", "office", "物流協会 事務局", "代表"),
        ("業務部", "gyomu", "物流協会 業務部", "物流")],
}

# 利用者: org_index -> [(name, local, role, [address_index...])]
USERS = {
    0: [("田中 一郎", "tanaka", "org_admin", [0, 1]), ("佐藤 花子", "sato", "member", [1, 2])],
    1: [("鈴木 健太", "suzuki", "org_admin", [0, 1, 2]), ("高橋 美咲", "takahashi", "member", [1])],
    2: [("伊藤 誠", "ito", "org_admin", [0, 1]), ("渡辺 由美", "watanabe", "member", [1])],
    3: [("山本 大輔", "yamamoto", "org_admin", [0, 1]), ("中村 さくら", "nakamura", "member", [0])],
    4: [("小林 翔", "kobayashi", "org_admin", [0, 1]), ("加藤 恵", "kato", "member", [1])],
    5: [("吉田 拓也", "yoshida", "org_admin", [0, 1]), ("山田 綾", "yamada", "member", [1])],
    6: [("佐々木 修", "sasaki", "org_admin", [0, 1]), ("松本 彩", "matsumoto", "member", [1])],
}


def seed(conn):
    import logic  # 循環 import を避けるため遅延

    today = date.today()

    def d(n):  # 今日 + n 日
        return (today + timedelta(days=n)).isoformat()

    def ts(n, hm="10:00"):
        return f"{d(n)} {hm}:00"

    org_ids, addr_ids = [], {}
    for i, (name, kind, ident, domain, net, ind, region, size, stamps) in enumerate(ORGS):
        cur = conn.execute("""INSERT INTO orgs(name,kind,ident,domain,network,verified,industry,region,size,stamps)
                              VALUES(?,?,?,?,?,1,?,?,?,?)""",
                           (name, kind, ident, domain, net, ind, region, size, json.dumps(stamps, ensure_ascii=False)))
        org_ids.append(cur.lastrowid)
        addr_ids[i] = []
        for unit, local, label, field in ADDRS[i]:
            cur = conn.execute("""INSERT INTO addresses(org_id,unit_name,email,label,field,active,verified_at)
                                  VALUES(?,?,?,?,?,1,?)""",
                               (org_ids[i], unit, f"{local}@{domain}", label, field, ts(-60)))
            addr_ids[i].append(cur.lastrowid)
        for uname, local, role, alist in USERS[i]:
            cur = conn.execute("INSERT INTO users(name,email,org_id,role) VALUES(?,?,?,?)",
                               (uname, f"{local}@{domain}", org_ids[i], role))
            for ai in alist:
                conn.execute("INSERT INTO address_members VALUES(?,?)", (addr_ids[i][ai], cur.lastrowid))

    def A(org_i, addr_i):
        return addr_ids[org_i][addr_i]

    def new_inquiry(from_addr, title, body, deadline, form, sent_n, **opts):
        cur = conn.execute("""INSERT INTO inquiries(from_address_id,title,body,deadline,status,form,allow_late,
              allow_amend,share_results,hide_respondents,reminder_offsets,reminder_target,created_at,sent_at)
              VALUES(?,?,?,?,'sent',?,?,?,?,?,?,?,?,?)""",
                           (from_addr, title, body, deadline, json.dumps(form, ensure_ascii=False),
                            opts.get("allow_late", 1), opts.get("allow_amend", 1), opts.get("share_results", 0),
                            opts.get("hide_respondents", 0), json.dumps([-3, -1, 0, 1]), "unanswered",
                            ts(sent_n - 1, "16:00"), ts(sent_n, "09:30")))
        return cur.lastrowid

    def add_recipient(inq, addr, status, sent_n, title, opened=None, draft=None):
        info = address_info(conn, addr)
        cur = conn.execute("""INSERT INTO recipients(inquiry_id,to_address_id,status,opened_at,draft,draft_updated_at)
                              VALUES(?,?,?,?,?,?)""",
                           (inq, addr, status, opened, json.dumps(draft, ensure_ascii=False) if draft else None,
                            opened if draft else None))
        conn.execute("""INSERT INTO outbox(to_email,subject,body,kind,network,inquiry_id,created_at)
                        VALUES(?,?,?,?,?,?,?)""",
                     (info["email"], f"【照会】{title}", f"{info['org_name']} {info['unit_name']} 御中\n照会が届いています。システムにログインしてご確認ください。",
                      "notify", logic.mail_network(info["network"]), inq, ts(sent_n, "09:30")))
        return cur.lastrowid

    def add_answer(rid, form, data, at, user_local_idx, addr, with_pdf):
        clean, _ = logic.validate_answer(form, data)
        h = logic.data_hash(clean)
        match = None
        if with_pdf:
            conn.execute("INSERT INTO approval_pdfs(recipient_id,code,data_hash,version_label,created_at) VALUES(?,?,?,?,?)",
                         (rid, logic.new_code(), h, 1, at))
            match = 1
        uid = row(conn, "SELECT user_id FROM address_members WHERE address_id=? ORDER BY user_id LIMIT 1", (addr,))["user_id"]
        conn.execute("""INSERT INTO answers(recipient_id,version,data,confirmed_at,user_id,address_id,approval_match)
                        VALUES(?,1,?,?,?,?,?)""", (rid, json.dumps(clean, ensure_ascii=False), at, uid, addr, match))
        conn.execute("UPDATE recipients SET draft=? WHERE id=?", (json.dumps(clean, ensure_ascii=False), rid))
        conn.execute("INSERT INTO audit(at,user_id,address_id,action,target) VALUES(?,?,?,?,?)",
                     (at, uid, addr, "confirm", f"recipient:{rid} v1"))

    # --- 照会1: みどり県 防災 → 全市町村＋物流2社（宛先分野=防災、無い団体は代表） ---
    t1 = "災害時物資輸送体制に関する調査"
    q1 = new_inquiry(A(0, 1), t1,
                     "日頃より県の防災行政にご協力いただきありがとうございます。\n"
                     "大規模災害時の物資輸送体制を検討するため、各団体の備蓄状況と輸送車両についてお伺いします。\n"
                     "ご多忙のところ恐れ入りますが、期限までにご回答ください。",
                     d(5), DEMO_FORM, -6, share_results=1)
    r_aoba = add_recipient(q1, A(1, 1), "answered", -6, t1, ts(-5, "11:20"))
    r_kawase = add_recipient(q1, A(2, 1), "answered", -6, t1, ts(-4, "09:10"))
    r_yama = add_recipient(q1, A(3, 0), "approving", -6, t1, ts(-2, "13:00"),
                           {"q1": "未策定", "q2": ["水", "毛布"], "q3": 8000, "q5": "総務課",
                            "q6": "職員数が少なく、輸送の担い手確保が難しい。", "q7": [[1, 1], [0, 0]]})
    r_sakura = add_recipient(q1, A(4, 0), "answered", -6, t1, ts(-3, "15:30"))
    r_hikari = add_recipient(q1, A(5, 0), "drafting", -6, t1, ts(-1, "10:05"), {"q1": "未策定", "q3": 500})

    add_answer(r_aoba, DEMO_FORM, {"q1": "策定済", "q2": ["水", "食料", "毛布"], "q3": 120000, "q4": "2023-04-01",
                                   "q5": "危機管理課", "q6": "大型車両の運転手確保が課題。", "q7": [[12, 10], [8, 6]]},
               ts(-3, "10:15"), 0, A(1, 1), True)
    add_answer(r_kawase, DEMO_FORM, {"q1": "策定中", "q2": ["水", "食料"], "q3": 25000, "q5": "総務課 防災係",
                                     "q6": "物資集積拠点の確保。", "q7": [[3, 2], [2, 2]]},
               ts(-2, "14:40"), 0, A(2, 1), False)
    add_answer(r_sakura, DEMO_FORM, {"q1": "策定済", "q2": ["水"], "q3": 3000, "q4": "2022-10-01",
                                     "q5": "総務部 安全管理課", "q6": "自治体との輸送協定の見直し。", "q7": [[45, 40], [20, 18]]},
               ts(-1, "09:05"), 0, A(4, 0), True)
    # やまびこ村は決裁用PDF出力済（決裁中）
    yama_clean, _ = logic.validate_answer(DEMO_FORM, json.loads(row(conn, "SELECT draft FROM recipients WHERE id=?", (r_yama,))["draft"]))
    conn.execute("INSERT INTO approval_pdfs(recipient_id,code,data_hash,version_label,created_at) VALUES(?,?,?,?,?)",
                 (r_yama, logic.new_code(), logic.data_hash(yama_clean), 1, ts(-1, "16:20")))
    # Q&A
    conn.execute("INSERT INTO messages(inquiry_id,recipient_id,from_address_id,body,is_public_qa,created_at) VALUES(?,?,?,?,?,?)",
                 (q1, None, A(0, 1), "Q. 備蓄水量には飲料用以外も含めますか。\nA. 飲料用のみでお願いします。", 1, ts(-4, "17:00")))
    conn.execute("INSERT INTO messages(inquiry_id,recipient_id,from_address_id,body,is_public_qa,created_at) VALUES(?,?,?,?,?,?)",
                 (q1, r_hikari, A(5, 0), "車両台数の「うち稼働」は12月1日時点の台数でよいでしょうか。", 0, ts(-1, "10:30")))

    # --- 照会2: 物流協会 → 物流2社（期限超過デモ） ---
    t2 = "年末繁忙期の稼働見込み"
    q2 = new_inquiry(A(6, 1), t2, "会員各社の年末繁忙期の稼働見込みを取りまとめ、県との連絡調整に活用します。",
                     d(-1), FORM2, -8, hide_respondents=1, share_results=1)
    r2_sakura = add_recipient(q2, A(4, 1), "answered", -8, t2, ts(-6, "10:00"))
    r2_hikari = add_recipient(q2, A(5, 1), "unopened", -8, t2)
    add_answer(r2_sakura, FORM2, {"q1": 92, "q2": "一部可能", "q3": [[120], [30]], "q4": "臨時駐車スペースの情報共有をお願いしたい。"},
               ts(-3, "11:45"), 0, A(4, 1), True)
    # 過去のリマインド実行記録
    for off, who in ((-3, [r2_sakura, r2_hikari]), (-1, [r2_hikari]), (0, [r2_hikari])):
        run = d(-1 + off)
        conn.execute("INSERT INTO reminder_log VALUES(?,?,?)", (q2, off, run))
        for rid in who:
            addr = row(conn, "SELECT to_address_id FROM recipients WHERE id=?", (rid,))["to_address_id"]
            info = address_info(conn, addr)
            conn.execute("""INSERT INTO outbox(to_email,subject,body,kind,network,inquiry_id,created_at)
                            VALUES(?,?,?,?,?,?,?)""",
                         (info["email"], f"【リマインド】{t2}（期限 {d(-1)}）",
                          f"{info['org_name']} {info['unit_name']} 御中\n照会「{t2}」の回答期限が近づいています。",
                          "remind", logic.mail_network(info["network"]), q2, f"{run} 08:00:00"))

    # --- 照会3: あおば市 → みどり県 統計（未開封） ---
    t3 = "補助金申請件数の照会"
    q3 = new_inquiry(A(1, 2), t3, "市の統計資料作成のため、県所管補助金の今年度申請件数をご教示ください。",
                     d(10), FORM3, 0)
    add_recipient(q3, A(0, 2), "unopened", 0, t3)

    # 監査ログ（送付）
    for inq, addr, n in ((q1, A(0, 1), -6), (q2, A(6, 1), -8), (q3, A(1, 2), 0)):
        uid = row(conn, "SELECT user_id FROM address_members WHERE address_id=? ORDER BY user_id LIMIT 1", (addr,))["user_id"]
        conn.execute("INSERT INTO audit(at,user_id,address_id,action,target) VALUES(?,?,?,?,?)",
                     (ts(n, "09:30"), uid, addr, "send", f"inquiry:{inq}"))
