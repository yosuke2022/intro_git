# 団体間照会・回答システム プロトタイプ — 実装契約（全エージェント共通）

仕様書: https://claude.ai/artifact/DNr5h2uk192FRwh8ebPRTj （要点は本書に転記済み）

## 0. 方針
- 外部依存なし（pip install 不可）。Python 3.13 標準ライブラリ + 既存の `reportlab`(PDF) と `openpyxl`(xlsx) のみ。
- サーバ: `http.server.ThreadingHTTPServer` + `sqlite3`。起動 `python3 server.py` → http://localhost:8000
- 画面: `static/` 配下の素の HTML/CSS/JS（ビルド不要、CDN不可）。グラフは自前の SVG。
- すべて日本語UI。架空の団体名・ドメインのみ使用（実在団体を名乗らない）。
- メール送信は実際には行わず `outbox` テーブルに記録し、画面「送信メール（デモ）」で見せる。
- 認証はデモ用：ログイン画面で利用者を選ぶだけ（cookie `uid`）。

## 1. ファイル分担
| ファイル | 担当 |
| --- | --- |
| `server.py`（HTTP・ルーティング・API）, `db.py`（スキーマ・シード・クエリ）, `logic.py`（宛先解決・集計・リマインド・検証） | backend エージェント |
| `pdf.py` | pdf エージェント |
| `static/index.html`, `static/app.js`, `static/style.css` | frontend エージェント |
| `tests/` | QA エージェント（後工程） |

他者のファイルは編集しない。インタフェースは本書が正。

## 2. データモデル（SQLite, `data.db`）
```
orgs(id INTEGER PK, name, kind TEXT  -- '自治体'|'国'|'法人'|'その他'
     , ident TEXT  -- 地方公共団体コード or 法人番号
     , domain TEXT, network TEXT -- 'internet'|'lgwan'|'both'
     , verified INTEGER, industry TEXT, region TEXT, size INTEGER  -- 人口 or 従業員数
     , stamps TEXT JSON -- 決裁欄 例 ["担当","係長","課長"])
users(id PK, name, email, org_id, role TEXT -- 'org_admin'|'member')
addresses(id PK, org_id, unit_name, email, label, field TEXT -- 業務分野 '代表'|'防災'|'統計'|'物流'|'環境' 等
          , active INTEGER, verified_at TEXT)
address_members(address_id, user_id)
inquiries(id PK, from_address_id, title, body, deadline TEXT 'YYYY-MM-DD',
          status TEXT 'draft'|'sent'|'closed', form TEXT JSON,
          allow_late INTEGER, allow_amend INTEGER, share_results INTEGER, hide_respondents INTEGER,
          reminder_offsets TEXT JSON  -- 期限からの日数 例 [-3,-1,0,1]
          , reminder_target TEXT 'unanswered'|'unopened', created_at, sent_at)
recipients(id PK, inquiry_id, to_address_id, status TEXT, opened_at, draft TEXT JSON, draft_updated_at,
           forwarded_to_address_id, decline_reason)
  -- status: 'unopened'|'drafting'|'approving'|'answered'|'amended'|'declined'|'forwarded'
answers(id PK, recipient_id, version INTEGER, data TEXT JSON, confirmed_at, user_id, address_id, approval_match INTEGER)
approval_pdfs(id PK, recipient_id, code TEXT, data_hash TEXT, version_label INTEGER, created_at)
messages(id PK, inquiry_id, recipient_id NULL, from_address_id, body, is_public_qa INTEGER, created_at)
outbox(id PK, to_email, subject, body, kind 'notify'|'remind'|'invite'|'forward', network 'internet'|'lgwan', inquiry_id, created_at)
reminder_log(inquiry_id, offset_days, run_date)
audit(id PK, at, user_id, address_id, action, target)
```
「期限超過」は status ではなく派生表示（deadline < today かつ未回答）。

## 3. フォーム定義（inquiries.form）と回答値
```json
{"questions":[
 {"id":"q1","type":"single","label":"BCPを策定していますか","required":true,"options":["策定済","策定中","未策定"]},
 {"id":"q2","type":"multi","label":"備蓄品目","options":["水","食料","毛布"]},
 {"id":"q3","type":"number","label":"備蓄水量","unit":"L","min":0,"max":1000000,"required":true},
 {"id":"q4","type":"date","label":"策定日","show_if":{"q":"q1","equals":"策定済"}},
 {"id":"q5","type":"text","label":"担当部署名"},
 {"id":"q6","type":"textarea","label":"課題"},
 {"id":"q7","type":"table","label":"車両台数","rows":["トラック","バン"],"columns":["保有","うち稼働"]}
]}
```
回答値 `data` = `{qid: value}`。single→文字列、multi→文字列配列、number→数値、date→'YYYY-MM-DD'、text/textarea→文字列、table→`[[数値|null,...],...]`（rows×columns）。show_if 条件が偽の設問は検証・集計しない。

## 4. 集計結果の形（`logic.aggregate()` の戻り値。frontend と pdf が描画に使う）
```json
{"inquiry_id":1,"as_of":"2026-12-03 10:00","total":7,"answered":5,"rate":71.4,
 "timeline":[{"date":"2026-12-01","cumulative":2}, ...],
 "questions":[
  {"id":"q1","label":"...","type":"choice","multi":false,"n":5,"counts":[{"option":"策定済","count":3}, ...]},
  {"id":"q3","label":"...","type":"number","unit":"L","n":5,"sum":..,"avg":..,"min":..,"max":..,"median":..,
     "by_org":[{"org":"あおば市","value":1200}, ...]},
  {"id":"q7","label":"...","type":"table","rows":[..],"columns":[..],"totals":[[..],[..]],
     "by_org":[{"org":"..","values":[[..]]}]},
  {"id":"q5","label":"...","type":"list","items":[{"org":"..","value":".."}]}
 ]}
```
`by_org`/`items` の `org` 表示名は「団体名 部署名」。`hide_respondents=1` のとき照会元以外には団体名を「回答者A,B..」に置換。
フィルタ: クエリ `kind`（団体種別）, `region` で回答団体を絞る。

## 5. PDF インタフェース（`pdf.py`。backend が呼ぶ）
すべて `bytes` を返す。日本語フォントは reportlab 内蔵 CID フォント `HeiseiKakuGo-W5` / `HeiseiMin-W3`。A4縦。
```python
build_approval_pdf(ctx) -> bytes
# ctx = {"inquiry":{"title","body","deadline","from_org","from_unit","from_email"},
#        "form":{"questions":[...]}, "answer":{qid: value},
#        "responder":{"org_name","unit_name","email"},
#        "version":int,         # 回答案の版番号（確定済み版数+1）
#        "code":"A1B2-C3D4",    # 照合用コード
#        "stamps":["担当","係長","課長"], "generated_at":"2026-12-03 10:00"}
# 構成: 右上に決裁欄（stamps 分の押印枠）→ 件名「回答案（決裁用）」→ 照会元・件名・期限 → 照会本文
#      → 設問ごとに「設問 / 回答」表（show_if で非表示の設問は省く、table は表で） → 回答組織・業務アドレス
#      → フッタに 版番号・照合用コード・出力日時・「この回答案は ○○ として回答される予定です」

build_inquiry_pdf(ctx) -> bytes
# ctx = {"inquiry":{...同上}, "form":{...}, "recipients_count":int, "stamps":[...], "generated_at":str}
# 照会側の内部決裁用：照会文 + 設問一覧 + 宛先数 + 決裁欄

build_report_pdf(ctx) -> bytes
# ctx = {"inquiry":{...}, "aggregate": <4章の形>, "generated_at":str}
# 集計レポート：表紙情報（件名・時点・回答率「n団体中m団体 x%」※速報値の明記）
#   → 回答率推移の折れ線 → 設問ごと：choice=横棒、number=統計値表+団体別棒、table=合計表、list=一覧表
#   グラフは reportlab.graphics で描く。
```

## 6. HTTP API（JSON。`/api/*`）
共通: cookie `uid` 必須（`/api/demo-users`,`/api/login` 除く）。業務アドレスとして動く操作はヘッダ `X-Address-Id` 必須で、サーバは本人がそのアドレスの担当か検証（違えば 403）。エラーは `{"error":"日本語メッセージ"}` + 4xx。

| Method Path | 用途 / 入出力 |
| --- | --- |
| GET /api/demo-users | `[{id,name,org_name,role}]` ログイン選択用 |
| POST /api/login `{user_id}` / POST /api/logout | cookie 設定/削除 |
| GET /api/me | `{user, org, addresses:[{id,email,label,unit_name,field,org_name,network}]}` 本人担当の業務アドレス |
| GET /api/fields | 業務分野一覧 `["代表","防災","統計","物流","環境"]` |
| GET /api/directory | 認証済み団体 `[{id,name,kind,region,industry,network,addresses:[{id,email,label,unit_name,field}]}]` |
| GET /api/groups | 宛先グループ `[{id,name,org_ids}]`（例 みどり県内の全市町村 / 全自治体 / みどり県物流協会の会員企業 / 全団体） |
| GET /api/inbox | 現アドレス宛の照会 `[{recipient_id,inquiry_id,title,from_org,from_unit,deadline,status,overdue,days_left}]` 期限が近い順 |
| GET /api/sent | 現アドレスが出した照会 `[{id,title,status,deadline,total,answered,rate}]` |
| POST /api/inquiries | 下書き作成 body: `{title,body,deadline,form,allow_late,allow_amend,share_results,hide_respondents,reminder_offsets,reminder_target}` → `{id}` |
| PUT /api/inquiries/{id} | 下書き更新（送付前のみ） |
| GET /api/inquiries/{id} | 照会詳細（照会元または宛先のみ閲覧可）。照会元には `recipients` 含む。`public_qa` 含む |
| POST /api/inquiries/{id}/send | `{address_ids:[], org_ids:[], group_ids:[], field:"防災"}` → 宛先解決（org は field のアドレス、無ければ '代表'）、recipients 作成、outbox に notify（宛先 org.network が lgwan なら network='lgwan'）→ `{sent:n}` |
| GET /api/inquiries/{id}/inquiry.pdf | 照会文PDF |
| GET /api/inquiries/{id}/status | `{total,answered,rate,counts:{status:n},overdue, recipients:[{recipient_id,org,unit,email,status,opened_at,confirmed_at,overdue,reminders_sent}], timeline}` |
| POST /api/inquiries/{id}/remind | `{recipient_ids:[], note:""}` 手動リマインド → `{sent:n}` |
| GET /api/inquiries/{id}/aggregate?kind=&region= | 4章の形 |
| GET /api/inquiries/{id}/answers/{recipient_id} | 照会元が個別回答（最新確定版＋版履歴）を見る |
| GET /api/inquiries/{id}/export.csv / export.xlsx / report.pdf | 出力（xlsx は openpyxl、1行1団体、table は「設問-行-列」列に展開） |
| POST /api/inquiries/{id}/qa | `{body, recipient_id?, public:bool}` 照会元の回答・Q&A公開 |
| GET /api/recipients/{rid} | 回答側：`{inquiry, form, draft, versions:[{version,confirmed_at}], status, messages, public_qa, approval:{code,version_label,created_at}|null, responder:{org_name,unit_name,email}}`。初回で opened_at を記録し unopened→drafting |
| PUT /api/recipients/{rid}/draft | `{data}` 自動保存 → `{saved_at}` |
| GET /api/recipients/{rid}/approval.pdf | 決裁用PDF。approval_pdfs に code と data_hash を記録、status→approving |
| POST /api/recipients/{rid}/confirm | 必須・型チェック（エラーは `{"error":..,"fields":{qid:msg}}` 400）→ answers に新版、status answered（2版目以降 amended）、`{version, approval_match:bool|null}`（最新決裁PDFの hash と一致したか）。期限後は allow_late=0 なら 400。確定済みの再確定は allow_amend=0 なら 400 |
| POST /api/recipients/{rid}/decline | `{reason}` |
| POST /api/recipients/{rid}/forward | `{address_id}` 同一団体内の別アドレスへ。新 recipient を作成し元は forwarded |
| POST /api/recipients/{rid}/messages | `{body}` 照会元への質問 |
| GET /api/admin/addresses | 組織管理者：自団体のアドレス一覧＋担当者 |
| POST /api/admin/addresses | `{unit_name,email,label,field,member_ids}`。ドメインが org.domain と不一致、またはフリーメール（gmail.com, yahoo.co.jp, outlook.com, icloud.com 等）なら 400。作成時 outbox に確認メール |
| PUT /api/admin/addresses/{id} / DELETE | 更新 / 無効化 |
| GET /api/admin/users | 自団体の利用者 |
| GET /api/outbox | デモ用：全送信メール（新しい順） |
| POST /api/dev/run-reminders `{date}` | 指定日を「今日」とみなしてリマインド実行 → `{sent:n}` |
| GET /api/audit | 組織管理者：自団体の監査ログ |

サーバは `static/` を `/` で配信（`/` → index.html）。リマインドは起動時と 60 秒ごとに `run_reminders(today)` を実行。

## 7. シードデータ（`db.py` で `data.db` が無ければ作成。今日=実行日基準の相対日付）
団体（すべて verified=1, 架空）:
- みどり県（自治体, network both, domain pref.midori.example）
- あおば市（自治体, both, city.aoba.example）、かわせ町（自治体, lgwan, town.kawase.example）、やまびこ村（自治体, lgwan, vill.yamabiko.example）
- 株式会社さくら物流（法人, internet, sakura-logi.example, industry 運輸業）、株式会社ひかり運輸（法人, internet, hikari-unyu.example）
- 一般社団法人みどり県物流協会（その他, internet, midori-logi-assn.example）
各団体に 代表 アドレスと 1〜2 個の業務アドレス（防災・物流・統計 等）、各アドレスに担当者1〜2名（うち1名 org_admin）。
デモ用照会:
1. みどり県 防災危機管理課 → 全市町村＋物流2社「災害時物資輸送体制に関する調査」期限=今日+5日、設問は3章の例7問。3団体が回答済（値は多様に）、1団体 作成中、1団体 決裁中、残り未開封。timeline が数日にまたがるよう confirmed_at をずらす。
2. みどり県物流協会 → 物流2社「年末繁忙期の稼働見込み」期限=今日-1日（期限超過デモ）、1社回答済。
3. あおば市 → みどり県「補助金申請件数の照会」宛先にみどり県の統計アドレス、未開封（みどり県側の受信デモ）。

## 8. 画面（frontend）
ハッシュルーティングの SPA。ヘッダ：システム名・現在の業務アドレス切替（`ログイン者名 / ○○市 ○○課 (addr)`）・ログアウト。
- `#/login` 利用者を選ぶだけ
- `#/home` 「回答が必要な照会」「出した照会」を期限順カード。主ボタン1つ「照会を作成する」
- `#/answer/{rid}` 左に照会本文・添付・Q&A、右に回答フォーム。上部ステッパー「① 入力 → ② 決裁用PDF → ③ 組織として回答」。自動保存表示「保存しました 10:32」。主ボタンは段階で1つ（入力中=「決裁用PDFを出力」、PDF出力後=「組織として回答する」）。確認ダイアログ「○○市 ○○課（addr）として回答します」。副操作：回答できない／他の業務アドレスに回す／照会元に質問。確定後は「回答済」表示と控えPDF、allow_amend なら「訂正する」
- `#/compose` ウィザード「① 内容 → ② 回答フォーム → ③ 宛先 → ④ 期限とリマインド → ⑤ 確認して送付」。フォーム設計は設問追加（種類選択）・並べ替え・必須・選択肢編集・表の行列編集。宛先はグループ/団体チェック＋業務分野。確認画面に「回答者から見た画面」プレビュー、照会文PDF。
- `#/status/{id}` 回答率バー「7団体中5団体 回答済 71%」、状況別件数チップ、宛先一覧（状況で絞り込み、チェックして手動リマインド）、回答率推移の折れ線(SVG)、個別回答の閲覧
- `#/aggregate/{id}` 設問ごとの集計＋SVGグラフ（choice=横棒、number=統計値＋団体別棒、table=合計表、list=一覧）、団体種別/地域フィルタ、出力ボタン（Excel/CSV/PDFレポート）
- `#/admin` 業務アドレスの一覧・追加（ドメイン検証エラーを表示）・担当者割当、監査ログ
- `#/outbox` 送信メール（デモ）一覧。LGWAN/インターネットのバッジ。「リマインドを今すぐ実行（日付指定）」ボタン
デザイン原則：一画面一目的、主ボタンは1つだけ強調、専門用語を避ける（「状況」「回答する」）、エラーはその場に直し方と一緒に、キーボード操作・フォーカス可視・コントラスト確保。色は落ち着いた青系、白背景、16px 本文。
