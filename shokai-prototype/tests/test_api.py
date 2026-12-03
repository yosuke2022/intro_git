"""API の結合テスト（標準ライブラリ unittest のみ）。

サーバを一時ディレクトリの DB で別プロセス起動（--reset でシード投入）し、
urllib + cookie jar で主要な筋書きを順に確認する。

実行: cd shokai-prototype && python3 -m unittest discover -s tests -v
"""
import http.cookiejar
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# シードデータの ID（db.py の ORGS / ADDRS / USERS の並び順で決まる）
U_TANAKA, U_SATO, U_YAMAMOTO, U_YOSHIDA = 1, 2, 7, 11
A_PREF_BOUSAI, A_PREF_TOUKEI = 2, 3           # みどり県 防災危機管理課 / 統計調査課
A_AOBA_BOUSAI, A_KAWASE_BOUSAI, A_YAMA_DAIHYO = 5, 8, 9
A_HIKARI_DAIHYO, A_HIKARI_UNKOU = 13, 14       # ひかり運輸 代表 / 運行管理部
INQ1, INQ2, INQ3 = 1, 2, 3


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Resp:
    def __init__(self, status, headers, body):
        self.status, self.headers, self.body = status, headers, body

    @property
    def ctype(self):
        return self.headers.get("Content-Type", "")

    def json(self):
        return json.loads(self.body.decode("utf-8"))


class Client:
    """1人の利用者（cookie jar 付き）"""

    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.address_id = None

    def request(self, method, path, body=None, address_id="default", headers=None):
        h = {"Accept": "application/json"}
        aid = self.address_id if address_id == "default" else address_id
        if aid is not None:
            h["X-Address-Id"] = str(aid)
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=h)
        try:
            with self.opener.open(req, timeout=30) as r:
                return Resp(r.status, r.headers, r.read())
        except urllib.error.HTTPError as e:
            return Resp(e.code, e.headers, e.read())

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.request("POST", path, body if body is not None else {}, **kw)

    def put(self, path, body=None, **kw):
        return self.request("PUT", path, body if body is not None else {}, **kw)

    def login(self, user_id, address_id=None):
        r = self.post("/api/login", {"user_id": user_id}, address_id=None)
        assert r.status == 200, r.body
        self.address_id = address_id
        return r


class ApiScenarioTest(unittest.TestCase):
    """シード状態から順に進む筋書き。メソッド名の番号順に実行される。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="shokai-test-")
        cls.port = free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, PORT=str(cls.port), DB_PATH=os.path.join(cls.tmp, "test.db"),
                   PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1")
        cls.log = open(os.path.join(cls.tmp, "server.log"), "w+")
        cls.proc = subprocess.Popen([sys.executable, "server.py", "--reset"], cwd=PROJECT_DIR, env=env,
                                    stdout=cls.log, stderr=subprocess.STDOUT)
        deadline = time.time() + 20
        while True:
            try:
                with urllib.request.urlopen(cls.base + "/api/demo-users", timeout=2) as r:
                    if r.status == 200:
                        break
            except OSError:
                pass
            if cls.proc.poll() is not None or time.time() > deadline:
                cls.log.seek(0)
                out = cls.log.read()
                cls._stop()
                raise RuntimeError("サーバが起動しませんでした:\n" + out)
            time.sleep(0.2)
        cls.sato = Client(cls.base)
        cls.sato.login(U_SATO, A_PREF_BOUSAI)
        cls.yoshida = Client(cls.base)
        cls.yoshida.login(U_YOSHIDA, A_HIKARI_DAIHYO)
        cls.tanaka = Client(cls.base)
        cls.tanaka.login(U_TANAKA, A_PREF_BOUSAI)
        cls.state = {}

    @classmethod
    def _stop(cls):
        if cls.proc.poll() is None:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
                cls.proc.wait()
        cls.log.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def tearDownClass(cls):
        cls._stop()

    # ---------- 補助 ----------
    def ok(self, r, status=200):
        self.assertEqual(r.status, status, r.body.decode("utf-8", "replace")[:500])
        return r.json() if "json" in r.ctype else r

    def status_of(self, client, iid):
        return self.ok(client.get(f"/api/inquiries/{iid}/status"))

    # ---------- 認証・基本 ----------
    def test_00_unauthenticated_is_401(self):
        anon = Client(self.base)
        r = anon.get("/api/me", address_id=None)
        self.assertEqual(r.status, 401)
        self.assertIn("error", r.json())
        self.assertEqual(anon.get("/api/inbox", address_id=A_PREF_BOUSAI).status, 401)
        # ログイン不要の一覧は見える
        users = self.ok(anon.get("/api/demo-users", address_id=None))
        self.assertTrue(any(u["id"] == U_SATO and u["org_name"] == "みどり県" for u in users))

    def test_01_login_me_inbox(self):
        c = Client(self.base)
        r = c.login(U_SATO)
        self.assertIn("uid", [ck.name for ck in c.jar])
        me = self.ok(c.get("/api/me", address_id=None))
        self.assertEqual(me["user"]["id"], U_SATO)
        self.assertEqual(me["org"]["name"], "みどり県")
        self.assertEqual([a["id"] for a in me["addresses"]], [A_PREF_BOUSAI, A_PREF_TOUKEI])
        # 統計調査課には あおば市からの照会3 が未開封で届いている
        inbox = self.ok(c.get("/api/inbox", address_id=A_PREF_TOUKEI))
        item = next(x for x in inbox if x["inquiry_id"] == INQ3)
        self.assertEqual(item["status"], "unopened")
        self.assertEqual(item["from_org"], "あおば市")
        self.assertFalse(item["overdue"])
        # 防災危機管理課は照会1の照会元
        sent = self.ok(c.get("/api/sent", address_id=A_PREF_BOUSAI))
        s1 = next(x for x in sent if x["id"] == INQ1)
        self.assertEqual((s1["total"], s1["answered"], s1["rate"]), (5, 3, 60.0))
        # ログアウトで 401 に戻る
        self.ok(c.post("/api/logout", address_id=None))
        self.assertEqual(c.get("/api/me", address_id=None).status, 401)

    def test_02_address_not_mine_is_403(self):
        r = self.sato.get("/api/inbox", address_id=A_AOBA_BOUSAI)
        self.assertEqual(r.status, 403)
        self.assertIn("error", r.json())
        # 他人宛の回答ページも 403
        self.assertEqual(self.sato.get("/api/recipients/1", address_id=A_PREF_BOUSAI).status, 403)
        # 照会元でない人は status を見られない
        self.assertEqual(self.yoshida.get(f"/api/inquiries/{INQ1}/status").status, 403)
        # アドレス未指定は 400
        self.assertEqual(self.sato.get("/api/inbox", address_id=None).status, 400)

    def test_03_overdue_in_inbox(self):
        inbox = self.ok(self.yoshida.get("/api/inbox", address_id=A_HIKARI_UNKOU))
        item = next(x for x in inbox if x["inquiry_id"] == INQ2)
        self.assertTrue(item["overdue"])
        self.assertEqual(item["days_left"], -1)

    # ---------- 回答の流れ（ひかり運輸 代表 → 照会1） ----------
    def test_10_recipient_answer_flow(self):
        y = self.yoshida
        inbox = self.ok(y.get("/api/inbox"))
        item = next(x for x in inbox if x["inquiry_id"] == INQ1)
        self.assertEqual(item["status"], "drafting")
        rid = item["recipient_id"]
        self.state["rid"] = rid

        detail = self.ok(y.get(f"/api/recipients/{rid}"))
        self.assertEqual(detail["inquiry"]["title"], "災害時物資輸送体制に関する調査")
        self.assertEqual(len(detail["form"]["questions"]), 7)
        self.assertEqual(detail["responder"]["org_name"], "株式会社ひかり運輸")
        self.assertIsNone(detail["approval"])

        # 下書き保存
        answer = {"q1": "策定中", "q2": ["食料", "水"], "q3": "500", "q5": "運行管理部",
                  "q6": "燃料の確保", "q7": [[30, 25], ["5", ""]]}
        saved = self.ok(y.put(f"/api/recipients/{rid}/draft", {"data": answer}))
        self.assertIn("saved_at", saved)
        self.assertEqual(self.ok(y.get(f"/api/recipients/{rid}"))["draft"], answer)

        # 決裁用 PDF
        pdf = y.get(f"/api/recipients/{rid}/approval.pdf")
        self.assertEqual(pdf.status, 200)
        self.assertTrue(pdf.ctype.startswith("application/pdf"))
        self.assertTrue(pdf.body.startswith(b"%PDF"))
        detail = self.ok(y.get(f"/api/recipients/{rid}"))
        self.assertEqual(detail["status"], "approving")
        self.assertEqual(detail["approval"]["version_label"], 1)
        self.assertRegex(detail["approval"]["code"], r"^[0-9A-F]{4}-[0-9A-F]{4}$")

        # 必須未入力（明示した data で検証される）→ 400 と fields
        r = y.post(f"/api/recipients/{rid}/confirm", {"data": {"q2": ["水"]}})
        self.assertEqual(r.status, 400)
        err = r.json()
        self.assertIn("error", err)
        self.assertEqual(set(err["fields"]), {"q1", "q3"})
        # 範囲外・型違い
        r = y.post(f"/api/recipients/{rid}/confirm", {"data": {"q1": "策定中", "q3": "たくさん"}})
        self.assertEqual(r.status, 400)
        self.assertIn("q3", r.json()["fields"])
        r = y.post(f"/api/recipients/{rid}/confirm", {"data": {"q1": "策定中", "q3": -1}})
        self.assertEqual(r.status, 400)
        self.assertIn("q3", r.json()["fields"])

        # data 省略 → 保存済み下書きで確定。決裁PDFと一致
        res = self.ok(y.post(f"/api/recipients/{rid}/confirm"))
        self.assertEqual(res, {"version": 1, "approval_match": True})
        detail = self.ok(y.get(f"/api/recipients/{rid}"))
        self.assertEqual(detail["status"], "answered")
        self.assertEqual(detail["answer"]["q3"], 500)              # 数値に正規化
        self.assertEqual(detail["answer"]["q2"], ["水", "食料"])     # 選択肢順に整列
        self.assertEqual(detail["answer"]["q7"], [[30, 25], [5, None]])

        st = self.status_of(self.sato, INQ1)
        self.assertEqual((st["total"], st["answered"]), (5, 4))
        self.assertEqual(st["rate"], 80.0)
        mine = next(x for x in st["recipients"] if x["recipient_id"] == rid)
        self.assertEqual(mine["status"], "answered")
        self.assertIsNotNone(mine["confirmed_at"])

    def test_11_amendment_after_change(self):
        y, rid = self.yoshida, self.state["rid"]
        changed = dict(self.ok(y.get(f"/api/recipients/{rid}"))["answer"], q3=700)
        self.ok(y.put(f"/api/recipients/{rid}/draft", {"data": changed}))
        res = self.ok(y.post(f"/api/recipients/{rid}/confirm"))
        self.assertEqual(res, {"version": 2, "approval_match": False})
        detail = self.ok(y.get(f"/api/recipients/{rid}"))
        self.assertEqual(detail["status"], "amended")
        self.assertEqual([v["version"] for v in detail["versions"]], [1, 2])
        # 照会元は版履歴と approval_match を見られる
        ans = self.ok(self.sato.get(f"/api/inquiries/{INQ1}/answers/{rid}"))
        self.assertEqual([v["approval_match"] for v in ans["versions"]], [True, False])
        self.assertEqual(ans["latest"]["data"]["q3"], 700)
        # 訂正済も回答済として数える
        self.assertEqual(self.status_of(self.sato, INQ1)["answered"], 4)

    # ---------- 照会元：状況・集計・出力 ----------
    def test_20_sender_status(self):
        st = self.status_of(self.sato, INQ1)
        self.assertEqual(st["total"], 5)
        self.assertEqual(st["answered"], 4)
        self.assertAlmostEqual(st["rate"], round(4 * 100 / 5, 1))
        self.assertEqual(st["counts"]["answered"], 3)
        self.assertEqual(st["counts"]["amended"], 1)
        self.assertEqual(st["counts"]["approving"], 1)
        self.assertEqual(sum(st["counts"].values()), st["total"])
        self.assertEqual(st["overdue"], 0)
        self.assertEqual(st["timeline"][-1]["cumulative"], 4)
        cum = [p["cumulative"] for p in st["timeline"]]
        self.assertEqual(cum, sorted(cum))
        self.assertGreaterEqual(len(st["timeline"]), 3)

    def test_21_sender_aggregate(self):
        agg = self.ok(self.sato.get(f"/api/inquiries/{INQ1}/aggregate"))
        self.assertEqual((agg["total"], agg["answered"], agg["rate"]), (5, 4, 80.0))
        qs = {q["id"]: q for q in agg["questions"]}
        q1 = {c["option"]: c["count"] for c in qs["q1"]["counts"]}
        self.assertEqual(q1, {"策定済": 2, "策定中": 2, "未策定": 0})
        self.assertEqual(qs["q1"]["n"], 4)
        self.assertFalse(qs["q1"]["multi"])
        q2 = {c["option"]: c["count"] for c in qs["q2"]["counts"]}
        self.assertTrue(qs["q2"]["multi"])
        self.assertEqual(q2, {"水": 4, "食料": 3, "毛布": 1})
        q3 = qs["q3"]
        nums = [120000, 25000, 3000, 700]
        self.assertEqual(q3["n"], 4)
        self.assertEqual(q3["sum"], sum(nums))
        self.assertEqual(q3["min"], 700)
        self.assertEqual(q3["max"], 120000)
        self.assertAlmostEqual(q3["avg"], sum(nums) / 4)
        self.assertEqual(q3["median"], (3000 + 25000) / 2)
        self.assertIn("株式会社ひかり運輸 総務部", [b["org"] for b in q3["by_org"]])
        # show_if（策定済のみ）: q4 は策定済の2団体だけ
        self.assertEqual(qs["q4"]["type"], "list")
        self.assertEqual(qs["q4"]["n"], 2)
        q7 = qs["q7"]
        self.assertEqual(q7["type"], "table")
        self.assertEqual(q7["totals"], [[12 + 3 + 45 + 30, 10 + 2 + 40 + 25], [8 + 2 + 20 + 5, 6 + 2 + 18]])
        # フィルタ（団体種別=法人）
        agg2 = self.ok(self.sato.get(f"/api/inquiries/{INQ1}/aggregate?kind=" + urllib.parse.quote("法人")))
        self.assertEqual((agg2["total"], agg2["answered"]), (2, 2))

    def test_22_exports(self):
        s = self.sato
        csv = s.get(f"/api/inquiries/{INQ1}/export.csv")
        self.assertEqual(csv.status, 200)
        self.assertTrue(csv.ctype.startswith("text/csv"))
        text = csv.body.decode("utf-8-sig")
        lines = text.strip().split("\r\n")
        self.assertEqual(len(lines), 1 + 5)
        self.assertIn("車両台数-トラック-保有", lines[0])
        xlsx = s.get(f"/api/inquiries/{INQ1}/export.xlsx")
        self.assertEqual(xlsx.status, 200)
        self.assertEqual(xlsx.ctype, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertTrue(xlsx.body.startswith(b"PK"))
        for name in ("report.pdf", "inquiry.pdf"):
            r = s.get(f"/api/inquiries/{INQ1}/{name}")
            self.assertEqual(r.status, 200, name)
            self.assertTrue(r.ctype.startswith("application/pdf"), name)
            self.assertTrue(r.body.startswith(b"%PDF"), name)
        # ダウンロード用に ?address_id= でも指定できる
        r = s.get(f"/api/inquiries/{INQ1}/report.pdf?address_id={A_PREF_BOUSAI}", address_id=None)
        self.assertEqual(r.status, 200)
        self.assertTrue(r.body.startswith(b"%PDF"))
        # 照会元以外は出力できない
        self.assertEqual(self.yoshida.get(f"/api/inquiries/{INQ1}/export.csv").status, 403)

    # ---------- 照会の作成・送付 ----------
    def test_30_compose_and_send(self):
        s = self.sato
        deadline = (date.today() + timedelta(days=14)).isoformat()
        form = {"questions": [
            {"id": "q1", "type": "single", "label": "避難所の数は足りていますか", "required": True,
             "options": ["足りている", "不足"]},
            {"id": "q2", "type": "number", "label": "避難所数", "unit": "か所", "min": 0},
        ]}
        # 件名なしは 400
        r = s.post("/api/inquiries", {"title": " ", "form": form})
        self.assertEqual(r.status, 400)
        self.assertIn("title", r.json()["fields"])
        iid = self.ok(s.post("/api/inquiries", {"title": "避難所の状況調査", "body": "ご回答ください。",
                                                "deadline": deadline, "form": form}))["id"]
        self.state["new_iid"] = iid
        self.ok(s.put(f"/api/inquiries/{iid}", {"body": "期限までにご回答ください。"}))
        self.assertTrue(s.get(f"/api/inquiries/{iid}/inquiry.pdf").body.startswith(b"%PDF"))

        groups = self.ok(s.get("/api/groups"))
        muni = next(g for g in groups if g["name"] == "みどり県内の全市町村")
        res = self.ok(s.post(f"/api/inquiries/{iid}/send", {"group_ids": [muni["id"]], "field": "防災"}))
        self.assertEqual(res["sent"], 3)
        # 二重送付は 400、送付後の変更も 400
        self.assertEqual(s.post(f"/api/inquiries/{iid}/send", {"group_ids": [muni["id"]]}).status, 400)
        self.assertEqual(s.put(f"/api/inquiries/{iid}", {"title": "x"}).status, 400)

        detail = self.ok(s.get(f"/api/inquiries/{iid}"))
        self.assertEqual(detail["status"], "sent")
        emails = {r["email"]: r for r in detail["recipients"]}
        # 防災アドレスがある団体はそこへ、無い団体（やまびこ村）は代表へ
        self.assertEqual(set(emails), {"kikikanri@city.aoba.example", "bousai@town.kawase.example",
                                       "daihyo@vill.yamabiko.example"})
        self.assertTrue(all(r["status"] == "unopened" for r in detail["recipients"]))

        out = [m for m in self.ok(s.get("/api/outbox")) if m["inquiry_id"] == iid and m["kind"] == "notify"]
        net = {m["to_email"]: m["network"] for m in out}
        self.assertEqual(net, {"kikikanri@city.aoba.example": "internet",   # both → internet
                               "bousai@town.kawase.example": "lgwan",
                               "daihyo@vill.yamabiko.example": "lgwan"})
        # 宛先側（山本 / やまびこ村 代表）の受信箱に届く
        yam = Client(self.base)
        yam.login(U_YAMAMOTO, A_YAMA_DAIHYO)
        self.assertIn(iid, [x["inquiry_id"] for x in self.ok(yam.get("/api/inbox"))])
        st = self.status_of(s, iid)
        self.assertEqual((st["total"], st["answered"], st["rate"]), (3, 0, 0.0))

    # ---------- リマインド ----------
    def test_40_run_reminders_idempotent(self):
        s = self.sato
        inq1 = self.ok(s.get(f"/api/inquiries/{INQ1}"))
        day = (date.fromisoformat(inq1["deadline"]) - timedelta(days=3)).isoformat()   # 3日前のリマインド
        before = len([m for m in self.ok(s.get("/api/outbox")) if m["kind"] == "remind"])
        first = self.ok(s.post("/api/dev/run-reminders", {"date": day}, address_id=None))
        # 照会1の未回答は 決裁中（やまびこ村）の1件のみ
        self.assertEqual(first["sent"], 1)
        again = self.ok(s.post("/api/dev/run-reminders", {"date": day}, address_id=None))
        self.assertEqual(again["sent"], 0)
        reminds = [m for m in self.ok(s.get("/api/outbox")) if m["kind"] == "remind"]
        self.assertEqual(len(reminds), before + 1)
        self.assertEqual(reminds[0]["to_email"], "daihyo@vill.yamabiko.example")
        self.assertEqual(reminds[0]["network"], "lgwan")
        self.assertEqual(s.post("/api/dev/run-reminders", {"date": "12/03"}, address_id=None).status, 400)

    def test_41_manual_remind(self):
        st = self.status_of(self.sato, INQ1)
        waiting = [r["recipient_id"] for r in st["recipients"] if r["status"] not in ("answered", "amended")]
        res = self.ok(self.sato.post(f"/api/inquiries/{INQ1}/remind", {"recipient_ids": waiting, "note": "よろしくお願いします"}))
        self.assertEqual(res["sent"], len(waiting))
        answered = [r["recipient_id"] for r in st["recipients"] if r["status"] == "answered"]
        self.assertEqual(self.sato.post(f"/api/inquiries/{INQ1}/remind", {"recipient_ids": answered}).status, 400)

    # ---------- 組織管理 ----------
    def test_50_admin_address_domain_check(self):
        t = self.tanaka
        base = {"unit_name": "企画部 企画課", "label": "企画課", "field": "統計", "member_ids": [U_TANAKA]}
        r = t.post("/api/admin/addresses", dict(base, email="kikaku@city.aoba.example"), address_id=None)
        self.assertEqual(r.status, 400)
        self.assertIn("email", r.json()["fields"])
        self.assertIn("pref.midori.example", r.json()["error"])
        r = t.post("/api/admin/addresses", dict(base, email="midori.kikaku@gmail.com"), address_id=None)
        self.assertEqual(r.status, 400)
        self.assertIn("フリーメール", r.json()["error"])
        res = self.ok(t.post("/api/admin/addresses", dict(base, email="kikaku@pref.midori.example"), address_id=None))
        aid = res["id"]
        addrs = self.ok(t.get("/api/admin/addresses", address_id=None))
        new = next(a for a in addrs if a["id"] == aid)
        self.assertEqual([m["id"] for m in new["members"]], [U_TANAKA])
        # 重複は 400
        self.assertEqual(t.post("/api/admin/addresses", dict(base, email="kikaku@pref.midori.example"),
                                address_id=None).status, 400)
        # 確認メールが outbox に記録される
        invites = [m for m in self.ok(t.get("/api/outbox", address_id=None)) if m["kind"] == "invite"]
        self.assertEqual(invites[0]["to_email"], "kikaku@pref.midori.example")
        # 担当者に入った田中さんの me に出る
        me = self.ok(t.get("/api/me", address_id=None))
        self.assertIn(aid, [a["id"] for a in me["addresses"]])
        # 監査ログ
        audit = self.ok(t.get("/api/audit", address_id=None))
        self.assertTrue(any(a["action"] == "address_create" for a in audit))

    def test_51_admin_only(self):
        self.assertEqual(self.sato.get("/api/admin/addresses", address_id=None).status, 403)
        self.assertEqual(self.sato.post("/api/admin/addresses", {"unit_name": "x", "email": "x@pref.midori.example",
                                                                 "field": "代表"}, address_id=None).status, 403)


if __name__ == "__main__":
    unittest.main()
