"""PDF 出力（団体間照会・回答システム プロトタイプ）

CONTRACT.md 5章のインタフェース:
    build_approval_pdf(ctx) -> bytes   回答案（決裁用）
    build_inquiry_pdf(ctx)  -> bytes   照会文（照会側の決裁用）
    build_report_pdf(ctx)   -> bytes   集計レポート

reportlab のみ使用。日本語は内蔵 CID フォント（HeiseiKakuGo-W5 / HeiseiMin-W3）。A4 縦。
"""

import io
import sys
from xml.sax.saxutils import escape as _xml_escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas as _canvas
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.graphics.shapes import Drawing, String
from reportlab.graphics.charts.barcharts import HorizontalBarChart
from reportlab.graphics.charts.linecharts import HorizontalLineChart

# ---------------------------------------------------------------- fonts

GOTHIC = "HeiseiKakuGo-W5"
MINCHO = "HeiseiMin-W3"
for _f in (GOTHIC, MINCHO):
    try:
        pdfmetrics.getFont(_f)
    except KeyError:
        pdfmetrics.registerFont(UnicodeCIDFont(_f))

# ---------------------------------------------------------------- palette (落ち着いた青系)

C_PRIMARY = colors.HexColor("#1F4E8C")
C_ACCENT = colors.HexColor("#3A78C2")
C_LIGHT = colors.HexColor("#E8F0FA")
C_HEAD = colors.HexColor("#D5E3F5")
C_GRID = colors.HexColor("#9DB3CF")
C_TEXT = colors.HexColor("#1A1A1A")
C_MUTED = colors.HexColor("#5A6775")
C_WARN = colors.HexColor("#8A5A00")

PAGE_W, PAGE_H = A4
MARGIN_X = 18 * mm
CONTENT_W = PAGE_W - 2 * MARGIN_X

# ---------------------------------------------------------------- styles

_BASE = ParagraphStyle("base", fontName=GOTHIC, fontSize=9.5, leading=14.5,
                       textColor=C_TEXT, wordWrap="CJK")
ST = {
    "body": _BASE,
    "body_min": ParagraphStyle("body_min", parent=_BASE, fontName=MINCHO, fontSize=10, leading=15),
    "small": ParagraphStyle("small", parent=_BASE, fontSize=8, leading=11, textColor=C_MUTED),
    "title": ParagraphStyle("title", parent=_BASE, fontSize=17, leading=22, textColor=C_PRIMARY,
                            spaceAfter=2 * mm),
    "h2": ParagraphStyle("h2", parent=_BASE, fontSize=11.5, leading=16, textColor=colors.white),
    "h3": ParagraphStyle("h3", parent=_BASE, fontSize=10.5, leading=15, textColor=C_PRIMARY),
    "cell": ParagraphStyle("cell", parent=_BASE, fontSize=9, leading=13),
    "cell_head": ParagraphStyle("cell_head", parent=_BASE, fontSize=9, leading=13, textColor=C_PRIMARY),
    "cell_c": ParagraphStyle("cell_c", parent=_BASE, fontSize=9, leading=13, alignment=TA_CENTER),
    "cell_r": ParagraphStyle("cell_r", parent=_BASE, fontSize=9, leading=13, alignment=TA_RIGHT),
    "stamp": ParagraphStyle("stamp", parent=_BASE, fontSize=7.5, leading=9, alignment=TA_CENTER),
    "big": ParagraphStyle("big", parent=_BASE, fontSize=14, leading=20, textColor=C_PRIMARY),
    "note": ParagraphStyle("note", parent=_BASE, fontSize=8.5, leading=12, textColor=C_WARN),
    "empty": ParagraphStyle("empty", parent=_BASE, fontSize=9, leading=13, textColor=C_MUTED),
}

TYPE_LABELS = {
    "single": "単一選択",
    "multi": "複数選択",
    "number": "数値",
    "date": "日付",
    "text": "記述（1行）",
    "textarea": "記述（複数行）",
    "table": "表",
}


# ---------------------------------------------------------------- helpers

def esc(value):
    """ユーザ入力を Paragraph 用にエスケープし、改行を <br/> に。"""
    if value is None:
        return ""
    s = str(value).replace("\r\n", "\n").replace("\r", "\n")
    return _xml_escape(s).replace("\n", "<br/>")


def P(text, style="body"):
    """エスケープ済み（またはマークアップ）文字列から Paragraph。"""
    return Paragraph(text, ST[style] if isinstance(style, str) else style)


def PT(value, style="body"):
    """生テキスト（ユーザ入力）から Paragraph。"""
    return P(esc(value), style)


def fmt_num(v):
    if v is None or v == "":
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if f == int(f) and abs(f) < 1e15:
        return f"{int(f):,}"
    return f"{f:,.2f}".rstrip("0").rstrip(".")


def _is_empty(v):
    if v is None:
        return True
    if isinstance(v, str) and v.strip() == "":
        return True
    if isinstance(v, (list, tuple)) and len(v) == 0:
        return True
    return False


def is_visible(question, answer):
    """show_if 条件の評価。条件が偽なら False。"""
    cond = question.get("show_if")
    if not cond or not isinstance(cond, dict):
        return True
    target = (answer or {}).get(cond.get("q"))
    if "equals" in cond:
        want = cond.get("equals")
        if isinstance(target, list):
            return want in target
        return target == want
    if "in" in cond and isinstance(cond.get("in"), list):
        if isinstance(target, list):
            return any(t in cond["in"] for t in target)
        return target in cond["in"]
    return True


def section_bar(text):
    """青帯の見出し。"""
    t = Table([[P(esc(text), "h2")]], colWidths=[CONTENT_W])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), C_PRIMARY),
        ("LEFTPADDING", (0, 0), (-1, -1), 3 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 1.2 * mm),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.6 * mm),
    ]))
    return t


def grid_style(header_rows=1, header_cols=0, extra=None):
    cmds = [
        ("GRID", (0, 0), (-1, -1), 0.5, C_GRID),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 2 * mm),
        ("RIGHTPADDING", (0, 0), (-1, -1), 2 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 1.0 * mm),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.4 * mm),
    ]
    if header_rows:
        cmds.append(("BACKGROUND", (0, 0), (-1, header_rows - 1), C_HEAD))
    if header_cols:
        cmds.append(("BACKGROUND", (0, 0), (header_cols - 1, -1), C_HEAD))
    if extra:
        cmds.extend(extra)
    return TableStyle(cmds)


def kv_table(rows, key_w=32 * mm, width=CONTENT_W):
    """項目名/値 の2列表。rows=[(key, flowable_or_text)]"""
    data = []
    for k, v in rows:
        data.append([P(esc(k), "cell_head"), v if not isinstance(v, (str, int, float, type(None))) else PT(v, "cell")])
    t = Table(data, colWidths=[key_w, width - key_w])
    t.setStyle(grid_style(header_rows=0, header_cols=1, extra=[("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return t


def stamp_box(stamps):
    """押印欄（ラベル行 + 18mm 角の枠）。"""
    stamps = [s for s in (stamps or []) if s is not None] or ["担当", "係長", "課長"]
    box = 18 * mm
    data = [[PT(s, "stamp") for s in stamps], ["" for _ in stamps]]
    t = Table(data, colWidths=[box] * len(stamps), rowHeights=[5.5 * mm, box])
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.7, C_PRIMARY),
        ("BACKGROUND", (0, 0), (-1, 0), C_LIGHT),
        ("VALIGN", (0, 0), (-1, 0), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, 0), 0),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 1),
        ("LEFTPADDING", (0, 0), (-1, -1), 0.5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0.5),
    ]))
    t.hAlign = "RIGHT"
    return t, box * len(stamps)


def header_block(left_flowables, stamps):
    """左に見出し、右上に決裁欄。"""
    st, sw = stamp_box(stamps)
    left_w = CONTENT_W - sw - 4 * mm
    t = Table([[left_flowables, st]], colWidths=[left_w, CONTENT_W - left_w])
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (1, 0), (1, 0), "RIGHT"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    return t


def inquiry_meta(inq, extra_rows=None):
    inq = inq or {}
    from_txt = " ".join(x for x in [inq.get("from_org") or "", inq.get("from_unit") or ""] if x)
    rows = [
        ("照会元", from_txt or "—"),
        ("照会元アドレス", inq.get("from_email") or "—"),
        ("件名", inq.get("title") or "—"),
        ("回答期限", inq.get("deadline") or "—"),
    ]
    rows.extend(extra_rows or [])
    return kv_table(rows)


def body_box(text):
    t = Table([[PT(text or "（本文なし）", "body_min")]], colWidths=[CONTENT_W])
    t.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.5, C_GRID),
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FAFCFF")),
        ("LEFTPADDING", (0, 0), (-1, -1), 4 * mm),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5 * mm),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3 * mm),
    ]))
    return t


# ---------------------------------------------------------------- page decoration

class _NumberedCanvas(_canvas.Canvas):
    """「n / N」形式のページ番号のため、保存時に総ページ数を確定させる canvas。"""

    footer_fn = None  # (canvas, page_no, page_count) -> None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_pages = []

    def showPage(self):
        self._saved_pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved_pages)
        for state in self._saved_pages:
            self.__dict__.update(state)
            if self.footer_fn:
                self.footer_fn(self, self._pageNumber, total)
            super().showPage()
        super().save()


def _make_canvas(footer_fn):
    return type("_Canvas", (_NumberedCanvas,), {"footer_fn": staticmethod(footer_fn)})


def _draw_footer(c, left_lines, page_no, total, header_text=None):
    c.saveState()
    y0 = 14 * mm
    c.setStrokeColor(C_GRID)
    c.setLineWidth(0.5)
    c.line(MARGIN_X, y0 + 4.5 * mm, PAGE_W - MARGIN_X, y0 + 4.5 * mm)
    c.setFillColor(C_MUTED)
    y = y0 + 1 * mm
    for i, line in enumerate(left_lines):
        size = 7.5
        c.setFont(GOTHIC, size)
        # 幅に収まらない場合は縮小
        maxw = CONTENT_W - 22 * mm
        while size > 5 and pdfmetrics.stringWidth(line, GOTHIC, size) > maxw:
            size -= 0.25
            c.setFont(GOTHIC, size)
        c.drawString(MARGIN_X, y - i * 3.8 * mm, line)
    c.setFont(GOTHIC, 8)
    c.drawRightString(PAGE_W - MARGIN_X, y0 + 1 * mm, f"{page_no} / {total}")
    if header_text:
        c.setFont(GOTHIC, 7)
        c.drawRightString(PAGE_W - MARGIN_X, PAGE_H - 9 * mm, header_text)
    c.restoreState()


def _build(story, footer_fn, title):
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4,
        leftMargin=MARGIN_X, rightMargin=MARGIN_X,
        topMargin=13 * mm, bottomMargin=23 * mm,
        title=title, author="団体間照会・回答システム",
    )
    doc.build(story, canvasmaker=_make_canvas(footer_fn))
    return buf.getvalue()


# ---------------------------------------------------------------- answers

def _table_grid(rows, columns, values, width=None, fmt=fmt_num, empty="—"):
    rows = list(rows or [])
    columns = list(columns or [])
    values = values if isinstance(values, list) else []
    head = [P("", "cell")] + [PT(c, "cell_c") for c in columns]
    data = [head]
    for i, r in enumerate(rows):
        rv = values[i] if i < len(values) and isinstance(values[i], list) else []
        line = [PT(r, "cell_head")]
        for j in range(len(columns)):
            v = rv[j] if j < len(rv) else None
            line.append(P(esc(fmt(v)) if v is not None and v != "" else empty, "cell_r"))
        data.append(line)
    width = width or CONTENT_W
    first = min(40 * mm, width * 0.35)
    other = (width - first) / max(1, len(columns))
    t = Table(data, colWidths=[first] + [other] * len(columns))
    t.setStyle(grid_style(header_rows=1, header_cols=1, extra=[
        ("BACKGROUND", (0, 0), (0, 0), C_LIGHT),
    ]))
    return t


def format_answer(q, value, width):
    """設問と回答値から表示用 flowable を返す。"""
    t = q.get("type")
    if t == "table":
        if _is_empty(value) or not any(
            isinstance(r, list) and any(v is not None and v != "" for v in r) for r in value
        ):
            return P("（未入力）", "empty")
        return _table_grid(q.get("rows"), q.get("columns"), value, width=width)
    if _is_empty(value):
        return P("（未入力）", "empty")
    if t == "multi":
        if isinstance(value, list):
            return PT("、".join(str(v) for v in value), "cell")
        return PT(value, "cell")
    if t == "number":
        unit = q.get("unit") or ""
        return PT(f"{fmt_num(value)}{(' ' + unit) if unit else ''}", "cell")
    if isinstance(value, list):
        return PT("、".join(str(v) for v in value), "cell")
    return PT(value, "cell")


# ---------------------------------------------------------------- approval PDF

def _responder_table(org, unit, email):
    w = [CONTENT_W * 0.3, CONTENT_W * 0.3, CONTENT_W * 0.4]
    t = Table([[P("団体名", "cell_head"), P("部署名", "cell_head"), P("業務アドレス", "cell_head")],
               [PT(org or "—", "cell"), PT(unit or "—", "cell"), PT(email or "—", "cell")]], colWidths=w)
    t.setStyle(grid_style())
    return t


def build_approval_pdf(ctx):
    ctx = ctx or {}
    inq = ctx.get("inquiry") or {}
    form = ctx.get("form") or {}
    answer = ctx.get("answer") or {}
    resp = ctx.get("responder") or {}
    version = ctx.get("version")
    code = ctx.get("code") or "—"
    gen = ctx.get("generated_at") or ""
    org, unit, email = resp.get("org_name") or "", resp.get("unit_name") or "", resp.get("email") or ""

    story = []
    head_left = [
        P("団体間照会・回答システム", "small"),
        Spacer(1, 1.5 * mm),
        P("回答案（決裁用）", "title"),
        P(f"版番号 第{esc(version if version is not None else '—')}版　／　照合用コード "
          f"<font name='{GOTHIC}' color='#1F4E8C'>{esc(code)}</font>", "body"),
        P(f"出力日時 {esc(gen)}", "small"),
    ]
    story.append(header_block(head_left, ctx.get("stamps")))
    story.append(Spacer(1, 3 * mm))

    story.append(section_bar("照会の内容"))
    story.append(Spacer(1, 2 * mm))
    story.append(inquiry_meta(inq))
    story.append(Spacer(1, 3 * mm))
    story.append(P("照会本文", "h3"))
    story.append(Spacer(1, 1 * mm))
    story.append(body_box(inq.get("body")))
    story.append(Spacer(1, 4 * mm))

    story.append(section_bar("回答案"))
    story.append(Spacer(1, 2 * mm))
    qcol = 58 * mm
    acol = CONTENT_W - qcol
    data = [[P("設問", "cell_head"), P("回答", "cell_head")]]
    no = 0
    for q in form.get("questions") or []:
        if not is_visible(q, answer):
            continue
        no += 1
        req = " <font color='#B03030'>*</font>" if q.get("required") else ""
        qtext = P(f"Q{no}. {esc(q.get('label') or '')}{req}", "cell")
        data.append([qtext, format_answer(q, answer.get(q.get("id")), acol - 4 * mm)])
    if no == 0:
        data.append([P("—", "cell"), P("設問がありません", "empty")])
    t = Table(data, colWidths=[qcol, acol], repeatRows=1)
    t.setStyle(grid_style(header_rows=1, extra=[
        ("VALIGN", (0, 1), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 1), (0, -1), C_LIGHT),
    ]))
    story.append(t)
    story.append(Spacer(1, 2 * mm))
    story.append(P("* は必須の設問です。表示条件により対象外となった設問は省略しています。", "small"))
    story.append(Spacer(1, 2 * mm))

    story.append(KeepTogether([
        section_bar("回答する組織（業務アドレス）"),
        Spacer(1, 1 * mm),
        _responder_table(org, unit, email),
    ]))

    note = f"この回答案は {org} {unit}（{email}）として回答される予定です"
    line1 = f"回答案（決裁用）　版番号 第{version if version is not None else '—'}版　照合用コード {code}　出力日時 {gen}"

    def footer(c, n, total):
        _draw_footer(c, [line1, note], n, total, header_text=f"照合用コード {code}")

    return _build(story, footer, "回答案（決裁用）")


# ---------------------------------------------------------------- inquiry PDF

def _question_detail(q):
    t = q.get("type")
    parts = []
    if t in ("single", "multi"):
        opts = q.get("options") or []
        if opts:
            parts.append("選択肢：" + "、".join(esc(o) for o in opts))
    if t == "number":
        bits = []
        if q.get("unit"):
            bits.append(f"単位 {esc(q.get('unit'))}")
        if q.get("min") is not None or q.get("max") is not None:
            bits.append(f"範囲 {esc(fmt_num(q.get('min')))}〜{esc(fmt_num(q.get('max')))}")
        if bits:
            parts.append("、".join(bits))
    if t == "date":
        parts.append("形式 YYYY-MM-DD")
    if t == "table":
        parts.append("行：" + "、".join(esc(r) for r in q.get("rows") or []))
        parts.append("列：" + "、".join(esc(c) for c in q.get("columns") or []))
    cond = q.get("show_if")
    if isinstance(cond, dict) and cond.get("q"):
        parts.append(f"表示条件：{esc(cond.get('q'))} が「{esc(cond.get('equals', ''))}」のとき")
    return "<br/>".join(parts) if parts else "—"


def build_inquiry_pdf(ctx):
    ctx = ctx or {}
    inq = ctx.get("inquiry") or {}
    form = ctx.get("form") or {}
    gen = ctx.get("generated_at") or ""
    count = ctx.get("recipients_count")

    story = []
    head_left = [
        P("団体間照会・回答システム", "small"),
        Spacer(1, 1.5 * mm),
        P("照会文（決裁用）", "title"),
        P(esc(inq.get("title") or ""), "h3"),
        P(f"出力日時 {esc(gen)}", "small"),
    ]
    story.append(header_block(head_left, ctx.get("stamps")))
    story.append(Spacer(1, 5 * mm))

    story.append(section_bar("照会の概要"))
    story.append(Spacer(1, 2 * mm))
    story.append(inquiry_meta(inq, extra_rows=[
        ("宛先数", f"{count}件" if count is not None else "—"),
    ]))
    story.append(Spacer(1, 3 * mm))
    story.append(P("照会文", "h3"))
    story.append(Spacer(1, 1 * mm))
    story.append(body_box(inq.get("body")))
    story.append(Spacer(1, 5 * mm))

    story.append(section_bar("回答フォーム（設問一覧）"))
    story.append(Spacer(1, 2 * mm))
    qs = form.get("questions") or []
    data = [[P("No.", "cell_c"), P("設問", "cell_head"), P("種類", "cell_head"),
             P("必須", "cell_c"), P("内容", "cell_head")]]
    for i, q in enumerate(qs, 1):
        data.append([
            P(str(i), "cell_c"),
            PT(q.get("label") or "", "cell"),
            PT(TYPE_LABELS.get(q.get("type"), q.get("type") or ""), "cell"),
            P("<font color='#B03030'>必須</font>" if q.get("required") else "", "cell_c"),
            P(_question_detail(q), "cell"),
        ])
    if not qs:
        data.append([P("", "cell"), P("設問がありません", "empty"), "", "", ""])
    widths = [10 * mm, 52 * mm, 24 * mm, 12 * mm]
    widths.append(CONTENT_W - sum(widths))
    t = Table(data, colWidths=widths, repeatRows=1)
    t.setStyle(grid_style(header_rows=1, extra=[("VALIGN", (0, 1), (-1, -1), "TOP")]))
    story.append(t)

    title = inq.get("title") or ""
    line1 = f"照会文（決裁用）　{title}　宛先数 {count if count is not None else '—'}件　出力日時 {gen}"

    def footer(c, n, total):
        _draw_footer(c, [line1], n, total)

    return _build(story, footer, "照会文（決裁用）")


# ---------------------------------------------------------------- charts

CHART_COLORS = [colors.HexColor(h) for h in
                ["#3A78C2", "#6FA0D8", "#1F4E8C", "#A9C6EA", "#4C8C9E", "#8FB3D9"]]


def _short(s, n=14):
    s = str(s or "")
    return s if len(s) <= n else s[: n - 1] + "…"


def _nice_max(v):
    if v <= 0:
        return 1
    import math
    exp = 10 ** math.floor(math.log10(v))
    for m in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if v <= m * exp:
            return m * exp
    return 10 * exp


def hbar_chart(labels, values_in, width=CONTENT_W, value_fmt=fmt_num, unit=""):
    labels = [str(l) for l in labels]
    values = []
    for v in values_in:
        try:
            values.append(float(v or 0))
        except (TypeError, ValueError):
            values.append(0.0)
    n = max(1, len(values))
    # 1ページに収まるよう棒の太さを調整（件数が多い場合は呼び出し側で間引く）
    bar_h = max(3.2 * mm, min(7 * mm, 190 * mm / n))
    fsize = 8 if bar_h >= 5 * mm else 6.5
    shown = [_short(l, 18) for l in labels]
    longest = max([pdfmetrics.stringWidth(l, GOTHIC, fsize) for l in shown] + [0])
    label_w = min(72 * mm, max(24 * mm, longest + 6 * mm))
    h = n * bar_h + 14 * mm
    d = Drawing(width, h)
    ch = HorizontalBarChart()
    ch.x = label_w
    ch.y = 8 * mm
    ch.width = width - label_w - 22 * mm
    ch.height = n * bar_h
    # 上から順に並ぶよう逆順
    ch.data = [list(reversed(values))]
    ch.categoryAxis.categoryNames = list(reversed(shown))
    ch.categoryAxis.labels.fontName = GOTHIC
    ch.categoryAxis.labels.fontSize = fsize
    ch.categoryAxis.labels.boxAnchor = "e"
    ch.categoryAxis.labels.dx = -2
    ch.categoryAxis.strokeColor = C_GRID
    ch.categoryAxis.tickLeft = 0
    vmax = max(values) if values else 0
    ch.valueAxis.valueMin = 0
    ch.valueAxis.valueMax = _nice_max(vmax * 1.05)
    ch.valueAxis.labels.fontName = GOTHIC
    ch.valueAxis.labels.fontSize = 7
    ch.valueAxis.labelTextFormat = lambda v: fmt_num(v)
    ch.valueAxis.strokeColor = C_GRID
    ch.valueAxis.gridStrokeColor = colors.HexColor("#E3EAF3")
    ch.valueAxis.visibleGrid = 1
    ch.bars[0].fillColor = C_ACCENT
    ch.bars[0].strokeColor = None
    ch.barWidth = bar_h * 0.6
    ch.groupSpacing = bar_h * 0.4
    ch.barLabelFormat = lambda v: value_fmt(v) + (unit or "")
    ch.barLabels.fontName = GOTHIC
    ch.barLabels.fontSize = min(7.5, fsize)
    ch.barLabels.fillColor = C_TEXT
    ch.barLabels.boxAnchor = "w"
    ch.barLabels.dx = 3
    d.add(ch)
    return d


def line_chart(timeline, total, width=CONTENT_W, height=58 * mm):
    pts = [t for t in (timeline or []) if isinstance(t, dict)]
    d = Drawing(width, height)
    ch = HorizontalLineChart()
    ch.x = 14 * mm
    ch.y = 12 * mm
    ch.width = width - 22 * mm
    ch.height = height - 20 * mm
    vals = [float(t.get("cumulative") or 0) for t in pts]
    ch.data = [vals]
    names = [str(t.get("date") or "")[5:] if len(str(t.get("date") or "")) >= 10
             else str(t.get("date") or "") for t in pts]
    ch.categoryAxis.categoryNames = names
    ch.categoryAxis.labels.fontName = GOTHIC
    ch.categoryAxis.labels.fontSize = 7.5
    ch.categoryAxis.labels.dy = -2
    ch.categoryAxis.strokeColor = C_GRID
    if len(names) > 12:
        step = (len(names) + 11) // 12
        ch.categoryAxis.categoryNames = [nm if i % step == 0 else "" for i, nm in enumerate(names)]
    top = max([total or 0] + vals)
    ch.valueAxis.valueMin = 0
    step = max(1, int(_nice_max(top) / 5)) if top > 5 else 1
    ch.valueAxis.valueMax = max(1, -(-int(top) // step) * step)
    ch.valueAxis.valueStep = step
    ch.valueAxis.labels.fontName = GOTHIC
    ch.valueAxis.labels.fontSize = 7.5
    ch.valueAxis.labelTextFormat = lambda v: fmt_num(v)
    ch.valueAxis.strokeColor = C_GRID
    ch.valueAxis.visibleGrid = 1
    ch.valueAxis.gridStrokeColor = colors.HexColor("#E3EAF3")
    ch.lines[0].strokeColor = C_ACCENT
    ch.lines[0].strokeWidth = 2
    from reportlab.graphics.widgets.markers import makeMarker
    ch.lines[0].symbol = makeMarker("FilledCircle", size=4, fillColor=C_PRIMARY, strokeColor=C_PRIMARY)
    if len(vals) <= 14:
        ch.lineLabelFormat = lambda v: fmt_num(v)
    ch.lineLabels.fontName = GOTHIC
    ch.lineLabels.fontSize = 7
    ch.lineLabels.fillColor = C_PRIMARY
    ch.lineLabels.dy = 6
    d.add(ch)
    d.add(String(ch.x, height - 5 * mm, "累計回答数（団体）", fontName=GOTHIC, fontSize=7.5,
                 fillColor=C_MUTED))
    return d


# ---------------------------------------------------------------- report PDF

def _q_header(no, q):
    unit = f"（単位：{esc(q.get('unit'))}）" if q.get("type") == "number" and q.get("unit") else ""
    n = q.get("n")
    ntxt = f"<font size='8' color='#5A6775'>　回答数 {esc(fmt_num(n))}</font>" if n is not None else ""
    t = Table([[P(f"Q{no}. {esc(q.get('label') or '')}{unit}{ntxt}", "h3")]], colWidths=[CONTENT_W])
    t.setStyle(TableStyle([
        ("LINEBELOW", (0, 0), (-1, -1), 1, C_ACCENT),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5 * mm),
    ]))
    return t


MAX_BARS = 55


def _to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _report_choice(q):
    counts = [c for c in (q.get("counts") or []) if isinstance(c, dict)]
    if not counts or not q.get("n"):
        return [P("まだ回答がありません", "empty")]
    n = _to_float(q.get("n"))
    shown = counts[:MAX_BARS]
    out = [hbar_chart([c.get("option") for c in shown], [c.get("count") or 0 for c in shown])]
    data = [[P("選択肢", "cell_head"), P("件数", "cell_r"), P("割合", "cell_r")]]
    for c in counts:
        cnt = _to_float(c.get("count"))
        pct = f"{cnt / n * 100:.1f}%" if n else "—"
        data.append([PT(c.get("option"), "cell"), P(fmt_num(cnt), "cell_r"), P(pct, "cell_r")])
    t = Table(data, colWidths=[CONTENT_W - 60 * mm, 30 * mm, 30 * mm])
    t.setStyle(grid_style())
    out += [Spacer(1, 1 * mm), t]
    if q.get("multi"):
        out += [Spacer(1, 1 * mm), P("複数選択のため、割合の合計は100%を超えることがあります。", "small")]
    return out


def _report_number(q):
    if not q.get("n"):
        return [P("まだ回答がありません", "empty")]
    unit = q.get("unit") or ""

    def u(v):
        return f"{fmt_num(v)} {unit}".strip() if v is not None else "—"

    heads = ["回答数", "合計", "平均", "最小", "最大", "中央値"]
    vals = [fmt_num(q.get("n")), u(q.get("sum")), u(q.get("avg")), u(q.get("min")),
            u(q.get("max")), u(q.get("median"))]
    w = CONTENT_W / len(heads)
    t = Table([[P(h, "cell_c") for h in heads], [PT(v, "cell_c") for v in vals]], colWidths=[w] * len(heads))
    t.setStyle(grid_style())
    out = [t]
    by_org = [b for b in (q.get("by_org") or []) if isinstance(b, dict) and b.get("value") is not None]
    if by_org:
        note = "団体別"
        if len(by_org) > MAX_BARS:
            by_org = sorted(by_org, key=lambda b: _to_float(b.get("value")), reverse=True)[:MAX_BARS]
            note = f"団体別（値の大きい上位{MAX_BARS}団体を表示）"
        out += [Spacer(1, 2 * mm), P(note, "small"),
                hbar_chart([b.get("org") for b in by_org], [b.get("value") for b in by_org],
                           unit=(" " + unit) if unit else "")]
    return out


def _report_table(q):
    rows, cols = q.get("rows") or [], q.get("columns") or []
    totals = q.get("totals")
    has = isinstance(totals, list) and any(
        isinstance(r, list) and any(v not in (None, "") for v in r) for r in totals)
    if not has and not q.get("n"):
        return [P("まだ回答がありません", "empty")]
    out = [P("合計", "small"), _table_grid(rows, cols, totals or [], width=CONTENT_W * 0.75)]
    out[-1].hAlign = "LEFT"
    return out


def _report_list(q):
    items = [i for i in (q.get("items") or []) if isinstance(i, dict)
             and not _is_empty(i.get("value"))]
    if not items:
        return [P("まだ回答がありません", "empty")]
    data = [[P("団体", "cell_head"), P("回答", "cell_head")]]
    for it in items:
        v = it.get("value")
        if isinstance(v, list):
            v = "、".join(str(x) for x in v)
        data.append([PT(it.get("org"), "cell"), PT(v, "cell")])
    t = Table(data, colWidths=[55 * mm, CONTENT_W - 55 * mm], repeatRows=1)
    t.setStyle(grid_style(extra=[("VALIGN", (0, 1), (-1, -1), "TOP")]))
    return [t]


def build_report_pdf(ctx):
    ctx = ctx or {}
    inq = ctx.get("inquiry") or {}
    agg = ctx.get("aggregate") or {}
    gen = ctx.get("generated_at") or ""
    total = agg.get("total") or 0
    answered = agg.get("answered") or 0
    rate = agg.get("rate")
    if rate is None:
        rate = round(answered / total * 100, 1) if total else 0
    as_of = agg.get("as_of") or gen

    story = [
        P("団体間照会・回答システム", "small"),
        Spacer(1, 1.5 * mm),
        P("集計レポート", "title"),
        P(esc(inq.get("title") or ""), "big"),
        Spacer(1, 4 * mm),
        inquiry_meta(inq, extra_rows=[("集計時点", as_of or "—")]),
        Spacer(1, 5 * mm),
    ]

    # 回答率
    rate_txt = fmt_num(rate)
    rate_p = P(f"<font size='16' color='#1F4E8C'>{esc(fmt_num(total))}団体中"
               f"{esc(fmt_num(answered))}団体 回答済（{esc(rate_txt)}%）</font>", "body")
    bar_w = CONTENT_W - 8 * mm
    try:
        frac = max(0.0, min(1.0, float(rate) / 100.0))
    except (TypeError, ValueError):
        frac = 0.0
    bar = Drawing(bar_w, 6 * mm)
    from reportlab.graphics.shapes import Rect
    bar.add(Rect(0, 1 * mm, bar_w, 4 * mm, fillColor=C_LIGHT, strokeColor=None, rx=2, ry=2))
    if frac > 0:
        bar.add(Rect(0, 1 * mm, bar_w * frac, 4 * mm, fillColor=C_ACCENT, strokeColor=None, rx=2, ry=2))
    box = Table([[P("回答率", "h3")], [rate_p], [bar],
                 [P(f"{esc(as_of)} 時点の速報値です。今後の回答により数値は変わります。", "note")]],
                colWidths=[CONTENT_W])
    box.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.7, C_GRID),
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F6F9FD")),
        ("LEFTPADDING", (0, 0), (-1, -1), 4 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 1.5 * mm),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5 * mm),
    ]))
    story += [box, Spacer(1, 5 * mm)]

    story.append(section_bar("回答数の推移"))
    story.append(Spacer(1, 2 * mm))
    timeline = agg.get("timeline") or []
    if timeline and any((t or {}).get("cumulative") for t in timeline):
        story.append(line_chart(timeline, total))
    else:
        story.append(P("まだ回答がありません", "empty"))
    story.append(Spacer(1, 5 * mm))

    # 見出し帯がページ末尾に取り残されないよう、最初の設問ブロックと一緒に置く
    pending = [section_bar("設問ごとの集計"), Spacer(1, 3 * mm)]
    qs = agg.get("questions") or []
    if not qs:
        story.append(KeepTogether(pending + [P("集計対象の設問がありません", "empty")]))
        pending = []
    for i, q in enumerate(qs, 1):
        t = q.get("type")
        if t == "choice":
            body = _report_choice(q)
        elif t == "number":
            body = _report_number(q)
        elif t == "table":
            body = _report_table(q)
        else:
            body = _report_list(q)
        # 設問の見出し・グラフ・表はなるべく同じページに（収まらなければ自動で分割）
        story.append(KeepTogether(pending + [_q_header(i, q), Spacer(1, 2 * mm)] + body))
        pending = []
        story.append(Spacer(1, 6 * mm))

    title = inq.get("title") or ""
    line1 = f"集計レポート　{title}　{as_of} 時点の速報値　出力日時 {gen}"

    def footer(c, n, total_pages):
        _draw_footer(c, [line1], n, total_pages)

    return _build(story, footer, "集計レポート")


# ---------------------------------------------------------------- sample

SAMPLE_FORM = {"questions": [
    {"id": "q1", "type": "single", "label": "BCPを策定していますか", "required": True,
     "options": ["策定済", "策定中", "未策定"]},
    {"id": "q2", "type": "multi", "label": "備蓄品目", "options": ["水", "食料", "毛布"]},
    {"id": "q3", "type": "number", "label": "備蓄水量", "unit": "L", "min": 0, "max": 1000000, "required": True},
    {"id": "q4", "type": "date", "label": "策定日", "show_if": {"q": "q1", "equals": "策定済"}},
    {"id": "q5", "type": "text", "label": "担当部署名"},
    {"id": "q6", "type": "textarea", "label": "課題"},
    {"id": "q7", "type": "table", "label": "車両台数", "rows": ["トラック", "バン"], "columns": ["保有", "うち稼働"]},
]}

SAMPLE_INQUIRY = {
    "title": "災害時物資輸送体制に関する調査",
    "body": ("各位\n\n日頃より本県の防災行政にご協力いただきありがとうございます。\n"
             "大規模災害時の物資輸送体制を検討するため、各団体の備蓄状況および車両の保有状況について"
             "照会いたします。\nお手数ですが、期限までにご回答ください。\n\n"
             "※ 数値は 2026年11月末時点 でお答えください。<特記事項> があれば「課題」欄に記入願います。\n\n"
             "みどり県 防災危機管理課"),
    "deadline": "2026-12-08",
    "from_org": "みどり県",
    "from_unit": "防災危機管理課",
    "from_email": "bousai@pref.midori.example",
}


def _sample_ctxs():
    approval = {
        "inquiry": SAMPLE_INQUIRY,
        "form": SAMPLE_FORM,
        "answer": {
            "q1": "策定済", "q2": ["水", "食料"], "q3": 12500, "q4": "2024-04-01",
            "q5": "", "q6": "備蓄倉庫の老朽化が進んでいる。\n輸送車両の燃料確保（72時間分）が課題。",
            "q7": [[12, 9], [5, None]],
        },
        "responder": {"org_name": "あおば市", "unit_name": "危機管理課", "email": "kiki@city.aoba.example"},
        "version": 1, "code": "A1B2-C3D4", "stamps": ["担当", "係長", "課長補佐", "課長"],
        "generated_at": "2026-12-03 10:00",
    }
    inquiry = {
        "inquiry": SAMPLE_INQUIRY, "form": SAMPLE_FORM, "recipients_count": 5,
        "stamps": ["担当", "係長", "課長"], "generated_at": "2026-12-03 10:00",
    }
    agg = {
        "inquiry_id": 1, "as_of": "2026-12-03 10:00", "total": 7, "answered": 5, "rate": 71.4,
        "timeline": [
            {"date": "2026-11-28", "cumulative": 1}, {"date": "2026-11-29", "cumulative": 1},
            {"date": "2026-11-30", "cumulative": 2}, {"date": "2026-12-01", "cumulative": 3},
            {"date": "2026-12-02", "cumulative": 4}, {"date": "2026-12-03", "cumulative": 5},
        ],
        "questions": [
            {"id": "q1", "label": "BCPを策定していますか", "type": "choice", "multi": False, "n": 5,
             "counts": [{"option": "策定済", "count": 3}, {"option": "策定中", "count": 1},
                        {"option": "未策定", "count": 1}]},
            {"id": "q2", "label": "備蓄品目", "type": "choice", "multi": True, "n": 5,
             "counts": [{"option": "水", "count": 5}, {"option": "食料", "count": 4},
                        {"option": "毛布", "count": 2}]},
            {"id": "q3", "label": "備蓄水量", "type": "number", "unit": "L", "n": 5,
             "sum": 41300, "avg": 8260, "min": 800, "max": 20000, "median": 6000,
             "by_org": [{"org": "あおば市 危機管理課", "value": 12500},
                        {"org": "かわせ町 総務課", "value": 2000},
                        {"org": "やまびこ村 住民課", "value": 800},
                        {"org": "株式会社さくら物流 総務部", "value": 20000},
                        {"org": "株式会社ひかり運輸 安全管理室", "value": 6000}]},
            {"id": "q4", "label": "策定日", "type": "list", "n": 3,
             "items": [{"org": "あおば市 危機管理課", "value": "2024-04-01"},
                       {"org": "株式会社さくら物流 総務部", "value": "2023-10-15"},
                       {"org": "株式会社ひかり運輸 安全管理室", "value": "2025-02-01"}]},
            {"id": "q5", "label": "担当部署名", "type": "list", "n": 0, "items": []},
            {"id": "q6", "label": "課題", "type": "list", "n": 3,
             "items": [{"org": "あおば市 危機管理課",
                        "value": "備蓄倉庫の老朽化が進んでいる。\n輸送車両の燃料確保（72時間分）が課題。"},
                       {"org": "かわせ町 総務課", "value": "職員数が少なく、夜間の初動体制に不安がある。"},
                       {"org": "株式会社さくら物流 総務部", "value": "ドライバー不足 & 中継拠点の確保"}]},
            {"id": "q7", "label": "車両台数", "type": "table", "n": 5,
             "rows": ["トラック", "バン"], "columns": ["保有", "うち稼働"],
             "totals": [[148, 121], [37, 30]],
             "by_org": []},
        ],
    }
    report = {"inquiry": SAMPLE_INQUIRY, "aggregate": agg, "generated_at": "2026-12-03 10:00"}
    empty_agg = {"inquiry_id": 1, "as_of": "2026-12-03 10:00", "total": 7, "answered": 0, "rate": 0,
                 "timeline": [], "questions": [
                     {"id": "q1", "label": "BCPを策定していますか", "type": "choice", "multi": False, "n": 0,
                      "counts": [{"option": "策定済", "count": 0}]},
                     {"id": "q3", "label": "備蓄水量", "type": "number", "unit": "L", "n": 0, "by_org": []},
                     {"id": "q7", "label": "車両台数", "type": "table", "n": 0, "rows": ["トラック"],
                      "columns": ["保有"], "totals": [[None]]},
                     {"id": "q5", "label": "担当部署名", "type": "list", "items": []}]}
    report_empty = {"inquiry": SAMPLE_INQUIRY, "aggregate": empty_agg, "generated_at": "2026-12-03 10:00"}
    return approval, inquiry, report, report_empty


if __name__ == "__main__":
    import os
    out = sys.argv[1] if len(sys.argv) > 1 else "."
    os.makedirs(out, exist_ok=True)
    a, i, r, re_ = _sample_ctxs()
    for name, fn, c in [("approval.pdf", build_approval_pdf, a), ("inquiry.pdf", build_inquiry_pdf, i),
                        ("report.pdf", build_report_pdf, r), ("report_empty.pdf", build_report_pdf, re_)]:
        path = os.path.join(out, name)
        with open(path, "wb") as f:
            f.write(fn(c))
        print("wrote", path)
