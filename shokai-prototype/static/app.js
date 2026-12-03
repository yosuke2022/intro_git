/* 団体間照会・回答システム — 画面（素の JavaScript、ハッシュルーティング） */
(function () {
  'use strict';

  // ======================================================================
  // 定数
  // ======================================================================
  const STATUS_LABEL = {
    unopened: '未開封', drafting: '作成中', approving: '決裁中', answered: '回答済',
    amended: '訂正済', declined: '回答不可', forwarded: '転送済',
  };
  const STATUS_ORDER = ['unopened', 'drafting', 'approving', 'answered', 'amended', 'declined', 'forwarded'];
  const DONE_STATUSES = ['answered', 'amended'];
  const CLOSED_STATUSES = ['answered', 'amended', 'declined', 'forwarded'];
  const INQ_STATUS_LABEL = { draft: '下書き', sent: '受付中', closed: '終了' };
  const QTYPES = [
    { type: 'single', label: '選択（1つ）', desc: '選択肢から1つ選ぶ' },
    { type: 'multi', label: '選択（複数）', desc: '当てはまるものをすべて選ぶ' },
    { type: 'number', label: '数値', desc: '数を入力（単位つき）' },
    { type: 'date', label: '日付', desc: '日付を選ぶ' },
    { type: 'text', label: '短い文章', desc: '1行で入力' },
    { type: 'textarea', label: '長い文章', desc: '複数行で入力' },
    { type: 'table', label: '表', desc: '行×列に数値を入力' },
  ];
  const QTYPE_LABEL = Object.fromEntries(QTYPES.map((t) => [t.type, t.label]));
  const REMINDER_CHOICES = [
    { v: -3, label: '3日前' }, { v: -1, label: '前日' }, { v: 0, label: '当日' }, { v: 1, label: '翌日（未回答のみ）' },
  ];
  const MAIL_KIND = { notify: '照会のお知らせ', remind: 'リマインド', invite: '招待', forward: '回付' };
  const AUDIT_LABEL = { login: 'ログイン', logout: 'ログアウト', send: '照会を送付', save: '照会を保存', create: '照会を作成', confirm: '回答を確定', decline: '回答できないと連絡', forward: '他の業務アドレスに回付', remind: 'リマインド送信', approval_pdf: '決裁用PDFを出力', draft: '回答を一時保存', message: '質問を送信', qa: 'Q&Aを掲載', address_create: '業務アドレスを追加', address_update: '業務アドレスを更新', address_disable: '業務アドレスを無効化' };
  const ORG_KINDS = ['自治体', '国', '法人', 'その他'];
  const LS_ADDR = 'shokai.addressId';
  const LS_COMPOSE = 'shokai.compose';

  const state = {
    me: null,
    addressId: null,
    cache: {},
    flash: null,
    routeToken: 0,
    beforeLeave: null, // 画面を離れる前に実行（自動保存の書き出しなど）
  };

  // ======================================================================
  // 小物
  // ======================================================================
  const $ = (sel, root) => (root || document).querySelector(sel);

  function lsGet(k) { try { return window.localStorage.getItem(k); } catch (e) { return null; } }
  function lsSet(k, v) {
    try { if (v == null) window.localStorage.removeItem(k); else window.localStorage.setItem(k, v); } catch (e) { /* 保存できなくても動作は続ける */ }
  }

  function h(tag, attrs) {
    const el = document.createElement(tag);
    const kids = Array.prototype.slice.call(arguments, 2);
    let deferredValue;
    if (attrs) {
      for (const k of Object.keys(attrs)) {
        const v = attrs[k];
        if (v == null || v === false) continue;
        if (k === 'class') el.className = v;
        else if (k.slice(0, 2) === 'on' && typeof v === 'function') el.addEventListener(k.slice(2), v);
        else if (k === 'dataset') Object.assign(el.dataset, v);
        else if (k === 'value') deferredValue = v;
        else if (k === 'checked' || k === 'disabled' || k === 'selected' || k === 'hidden' || k === 'required' || k === 'open') el[k] = !!v;
        else if (v === true) el.setAttribute(k, '');
        else el.setAttribute(k, String(v));
      }
    }
    append(el, kids);
    if (deferredValue !== undefined) el.value = deferredValue;
    return el;
  }
  function append(el, kids) {
    for (const k of flat(kids)) {
      if (k == null || k === false || k === true) continue;
      el.appendChild(k instanceof Node ? k : document.createTextNode(String(k)));
    }
    return el;
  }
  function setKids(el) { el.textContent = ''; return append(el, Array.prototype.slice.call(arguments, 1)); }
  function flat(a) { return a.reduce((acc, x) => (Array.isArray(x) ? acc.concat(flat(x)) : acc.concat([x])), []); }

  const SVGNS = 'http://www.w3.org/2000/svg';
  function s(tag, attrs) {
    const el = document.createElementNS(SVGNS, tag);
    if (attrs) for (const k of Object.keys(attrs)) { if (attrs[k] != null) el.setAttribute(k, String(attrs[k])); }
    for (const k of flat(Array.prototype.slice.call(arguments, 2))) {
      if (k == null || k === false) continue;
      el.appendChild(k instanceof Node ? k : document.createTextNode(String(k)));
    }
    return el;
  }

  let uidSeq = 0;
  const uid = (p) => (p || 'id') + '-' + (++uidSeq);
  const clone = (o) => (o == null ? o : JSON.parse(JSON.stringify(o)));
  const pad2 = (n) => String(n).padStart(2, '0');
  const WD = ['日', '月', '火', '水', '木', '金', '土'];

  function todayStr() { const d = new Date(); return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()); }
  function addDays(ymd, n) {
    const p = parseYmd(ymd); if (!p) return ymd;
    const d = new Date(p.y, p.m - 1, p.d + n);
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
  }
  function parseYmd(s0) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s0 || ''));
    return m ? { y: +m[1], m: +m[2], d: +m[3] } : null;
  }
  function fmtDate(s0, withYear) {
    const p = parseYmd(s0); if (!p) return s0 || '—';
    const w = WD[new Date(p.y, p.m - 1, p.d).getDay()];
    return (withYear ? p.y + '年' : '') + p.m + '月' + p.d + '日（' + w + '）';
  }
  function parseDT(s0) {
    if (!s0) return null;
    const str = String(s0);
    const m = /^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?/.exec(str);
    if (!m) { const d = new Date(str); return isNaN(d) ? null : d; }
    if (/Z|[+-]\d{2}:?\d{2}$/.test(str)) { const d = new Date(str); if (!isNaN(d)) return d; }
    return new Date(+m[1], +m[2] - 1, +m[3], +(m[4] || 0), +(m[5] || 0), +(m[6] || 0));
  }
  function fmtDT(s0) {
    const d = parseDT(s0); if (!d) return s0 ? String(s0) : '—';
    return (d.getMonth() + 1) + '/' + d.getDate() + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }
  function fmtHM(d) { return pad2(d.getHours()) + ':' + pad2(d.getMinutes()); }
  // 今日以外に保存したものは日付も付ける
  function fmtSaved(d) { const n = new Date(); return (d.toDateString() === n.toDateString() ? '' : (d.getMonth() + 1) + '/' + d.getDate() + ' ') + fmtHM(d); }
  function fmtNum(n, digits) {
    if (n == null || n === '' || isNaN(n)) return '—';
    return Number(n).toLocaleString('ja-JP', { maximumFractionDigits: digits == null ? 1 : digits });
  }
  function pct(r) { return r == null || isNaN(r) ? '0' : (Math.round(Number(r) * 10) / 10).toString(); }

  function statusChip(st) { return h('span', { class: 'chip st-' + st }, STATUS_LABEL[st] || st || '—'); }
  function netBadge(net) {
    if (net === 'lgwan') return h('span', { class: 'badge-net badge-lgwan' }, 'LGWAN');
    if (net === 'both') return h('span', { class: 'badge-net badge-lgwan' }, 'LGWAN・インターネット');
    return h('span', { class: 'badge-net badge-internet' }, 'インターネット');
  }
  function dueChip(item) {
    if (item.overdue) return h('span', { class: 'chip badge-overdue' }, '期限超過');
    const dl = item.days_left;
    if (dl == null) return null;
    if (dl === 0) return h('span', { class: 'chip badge-soon' }, '今日まで');
    if (dl > 0 && dl <= 3) return h('span', { class: 'chip badge-soon' }, 'あと' + dl + '日');
    if (dl > 3) return h('span', { class: 'muted small' }, 'あと' + dl + '日');
    return null;
  }
  function notice(kind, title, body, icon) {
    const icons = { info: 'i', success: '✓', warn: '!', danger: '!' };
    return h('div', { class: 'notice ' + kind, role: kind === 'danger' ? 'alert' : null },
      h('span', { class: 'n-icon', 'aria-hidden': 'true' }, icon || icons[kind] || 'i'),
      h('div', { class: 'n-body' }, title ? h('div', { class: 'n-title' }, title) : null, body));
  }
  function empty(title, guide, action) {
    return h('div', { class: 'empty' }, h('div', { class: 'e-title' }, title), guide ? h('p', {}, guide) : null, action || null);
  }
  function progressBar(rate, big, label) {
    const r = Math.max(0, Math.min(100, Number(rate) || 0));
    return h('div', { class: 'progress' + (big ? ' big' : ''), role: 'progressbar', 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-valuenow': Math.round(r), 'aria-label': label || '回答率' },
      h('span', { style: 'width:' + r + '%' }));
  }
  function addrLabel(a) { return [a.org_name, a.unit_name].filter(Boolean).join(' ') + (a.email ? '（' + a.email + '）' : ''); }
  function currentAddress() { return (state.me && state.me.addresses || []).find((a) => String(a.id) === String(state.addressId)) || null; }
  function withAddr(url) {
    if (!state.addressId) return url;
    return url + (url.indexOf('?') >= 0 ? '&' : '?') + 'address_id=' + encodeURIComponent(state.addressId);
  }
  function go(hash) { if (location.hash === hash) router(); else location.hash = hash; }

  // ======================================================================
  // 通知（トースト）
  // ======================================================================
  function toast(msg, type, opts) {
    type = type || 'info'; opts = opts || {};
    const root = $('#toasts');
    if (type === 'success') root.querySelectorAll('.toast.error').forEach((x) => x.remove());
    let timer;
    const close = () => { clearTimeout(timer); t.remove(); };
    const t = h('div', { class: 'toast ' + type, role: type === 'error' ? 'alert' : 'status' },
      h('span', {}, msg),
      opts.action ? h('button', { type: 'button', class: 'toast-action', onclick: () => { close(); opts.action.fn(); } }, opts.action.label) : null,
      h('button', { type: 'button', class: 'toast-close', 'aria-label': '閉じる', onclick: close }, '×'));
    root.appendChild(t);
    timer = setTimeout(close, opts.timeout || (type === 'error' ? 9000 : 4500));
  }

  // ======================================================================
  // API
  // ======================================================================
  class ApiError extends Error {
    constructor(status, message, fields) { super(message); this.status = status; this.fields = fields || null; }
  }
  async function api(method, path, body, opts) {
    opts = opts || {};
    const headers = { Accept: 'application/json' };
    if (state.addressId && !opts.noAddr) headers['X-Address-Id'] = String(state.addressId);
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    let res;
    try {
      res = await fetch(path, { method, headers, credentials: 'same-origin', body: body !== undefined ? JSON.stringify(body) : undefined });
    } catch (e) {
      if (!opts.quiet) toast('サーバに接続できませんでした。通信状況を確認して、もう一度お試しください。', 'error');
      throw new ApiError(0, 'サーバに接続できませんでした。');
    }
    let data = null;
    const ct = res.headers.get('content-type') || '';
    if (ct.indexOf('json') >= 0) { try { data = await res.json(); } catch (e) { data = null; } }
    if (!res.ok) {
      const msg = (data && data.error) || httpMessage(res.status);
      const err = new ApiError(res.status, msg, data && data.fields);
      if (res.status === 401 && !opts.allow401) {
        state.me = null;
        if (!/^#\/login/.test(location.hash)) { toast('ログインしてください。', 'info'); location.hash = '#/login'; }
        throw err;
      }
      if (!opts.quiet) toast(msg, 'error');
      throw err;
    }
    return data;
  }
  function httpMessage(st) {
    if (st === 403) return 'この操作を行う権限がありません。業務アドレスの切り替えを確認してください。';
    if (st === 404) return '対象が見つかりませんでした。';
    if (st >= 500) return 'サーバで問題が起きました。時間をおいてもう一度お試しください。';
    return '処理できませんでした（' + st + '）。';
  }
  async function cached(key, path) {
    if (state.cache[key]) return state.cache[key];
    const v = await api('GET', path);
    state.cache[key] = v;
    return v;
  }

  async function loadMe() {
    const me = await api('GET', '/api/me', undefined, { noAddr: true, allow401: true, quiet: true });
    state.me = me;
    const addrs = me.addresses || [];
    const saved = lsGet(LS_ADDR);
    const found = addrs.find((a) => String(a.id) === String(saved));
    state.addressId = found ? found.id : (addrs[0] ? addrs[0].id : null);
    if (state.addressId != null) lsSet(LS_ADDR, String(state.addressId));
    return me;
  }

  // ======================================================================
  // ダイアログ（Esc で閉じる・フォーカスを閉じ込める）
  // ======================================================================
  function openDialog(o) {
    const prevFocus = document.activeElement;
    const titleId = uid('dlg-title');
    let closed = false;
    let resolveFn;
    const done = new Promise((r) => { resolveFn = r; });
    const footer = h('div', { class: 'dlg-foot' });
    const body = h('div', { class: 'dlg-body' }, o.body);
    const dlg = h('div', { class: 'dlg' + (o.wide ? ' wide' : ''), role: o.alert ? 'alertdialog' : 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId },
      h('div', { class: 'dlg-head' },
        h('h2', { id: titleId, tabindex: '-1' }, o.title),
        h('button', { type: 'button', class: 'dlg-close', 'aria-label': '閉じる', onclick: () => close(false) }, '×')),
      body, footer);
    const backdrop = h('div', { class: 'dlg-backdrop', onmousedown: (e) => { if (e.target === backdrop && !o.noBackdropClose) close(false); } }, dlg);

    function close(result) {
      if (closed) return; closed = true;
      document.removeEventListener('keydown', onKey, true);
      backdrop.remove();
      if (prevFocus && prevFocus.focus && document.contains(prevFocus)) prevFocus.focus();
      resolveFn(result);
    }
    function onKey(e) {
      if (e.key === 'Escape') { e.preventDefault(); close(false); return; }
      if (e.key === 'Tab') {
        const f = Array.from(dlg.querySelectorAll('a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])')).filter((x) => x.offsetParent !== null);
        if (!f.length) return;
        const first = f[0], last = f[f.length - 1];
        if (e.shiftKey && (document.activeElement === first || !dlg.contains(document.activeElement))) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    }
    const cancelBtn = h('button', { type: 'button', class: 'btn', onclick: () => close(false) }, o.cancelText || 'やめる');
    if (!o.noCancel) footer.appendChild(cancelBtn);
    let primaryBtn = null;
    (o.actions || []).forEach((a) => {
      const b = h('button', { type: 'button', class: 'btn ' + (a.kind || '') }, a.label);
      b.addEventListener('click', async () => {
        const btns = footer.querySelectorAll('button');
        btns.forEach((x) => { x.disabled = true; });
        const orig = b.textContent;
        b.textContent = '処理しています…';
        let r;
        try { r = await a.onClick({ close, body }); } catch (e) { r = false; }
        if (!closed) { btns.forEach((x) => { x.disabled = false; }); b.textContent = orig; }
        if (r !== false && !closed) close(r === undefined ? true : r);
      });
      footer.appendChild(b);
      if (a.kind && a.kind.indexOf('primary') >= 0) primaryBtn = b;
    });
    document.addEventListener('keydown', onKey, true);
    $('#dialog-root').appendChild(backdrop);
    const firstInput = body.querySelector('input:not([type=hidden]):not([disabled]), textarea, select');
    (firstInput || primaryBtn || cancelBtn).focus();
    return { close, done, body };
  }
  function closeAllDialogs() { setKids($('#dialog-root')); }

  // ======================================================================
  // SVG グラフ（横棒・縦棒・折れ線）
  // ======================================================================
  const CH = { c1: '#1f5fa8', c2: '#6c9bd2', grid: '#e3e8ef', axis: '#a9b4c2', text: '#3b4554' };
  function niceMax(v) {
    if (!v || v <= 0) return 1;
    const p = Math.pow(10, Math.floor(Math.log10(v)));
    const f = v / p;
    const n = f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10;
    return n * p;
  }
  function trunc(t, n) { t = String(t); return t.length > n ? t.slice(0, n - 1) + '…' : t; }
  function textWidth(t, px) { // 全角=1em、半角=0.6em のざっくり見積もり
    let w = 0; for (const ch of String(t)) w += /[\x20-\x7e]/.test(ch) ? 0.6 : 1;
    return w * px;
  }
  function chartWrap(svg, W) { svg.setAttribute('style', 'max-width:' + W + 'px'); return svg; }

  function hbarChart(items, o) {
    o = o || {};
    const W = o.width || 680, rowH = 34, barH = 20, top = 6, bottom = 30;
    const labelMax = 18;
    const labelW = Math.min(240, Math.max(80, Math.max.apply(null, items.map((i) => textWidth(trunc(i.label, labelMax), 13)).concat([40])) + 16));
    const valW = 96;
    const plotW = W - labelW - valW;
    let maxV = o.max != null ? o.max : niceMax(Math.max.apply(null, items.map((i) => Number(i.value) || 0).concat([0])));
    let ticks = 4;
    if (o.integer) { maxV = Math.max(1, Math.ceil(maxV)); if (maxV <= 8) ticks = maxV; else { maxV = Math.ceil(maxV / 4) * 4; } }
    const H = top + items.length * rowH + bottom;
    const x = (v) => labelW + (maxV ? (v / maxV) * plotW : 0);
    const svg = s('svg', { class: 'chart', viewBox: '0 0 ' + W + ' ' + H, width: W, height: H, role: 'img', 'aria-label': o.ariaLabel || '横棒グラフ' });
    svg.appendChild(s('title', {}, o.ariaLabel || '横棒グラフ'));
    for (let i = 0; i <= ticks; i++) {
      const v = maxV * i / ticks, gx = x(v);
      svg.appendChild(s('line', { x1: gx, x2: gx, y1: top, y2: H - bottom + 4, stroke: i === 0 ? CH.axis : CH.grid, 'stroke-width': 1 }));
      svg.appendChild(s('text', { x: gx, y: H - 10, 'text-anchor': 'middle', class: 'axis-label' }, fmtNum(v) + (o.axisUnit || '')));
    }
    items.forEach((it, i) => {
      const y = top + i * rowH;
      const v = Number(it.value) || 0;
      const lbl = s('text', { x: labelW - 10, y: y + rowH / 2 + 5, 'text-anchor': 'end', class: 'cat' }, trunc(it.label, labelMax));
      if (String(it.label).length > labelMax) lbl.appendChild(s('title', {}, it.label));
      svg.appendChild(lbl);
      const w = Math.max(v > 0 ? 2 : 0, x(v) - labelW);
      svg.appendChild(s('rect', { x: labelW, y: y + (rowH - barH) / 2, width: w, height: barH, rx: 3, fill: it.color || CH.c1 }));
      svg.appendChild(s('text', { x: labelW + w + 8, y: y + rowH / 2 + 5, class: 'val' }, it.text != null ? it.text : fmtNum(v) + (o.unit || '')));
    });
    return chartWrap(svg, W);
  }

  function barChart(items, o) {
    o = o || {};
    const W = o.width || 680, H = o.height || 260, l = 56, r = 16, t = 22, b = 48;
    const maxV = niceMax(Math.max.apply(null, items.map((i) => Number(i.value) || 0).concat([0])));
    const plotW = W - l - r, plotH = H - t - b;
    const slot = plotW / Math.max(1, items.length);
    const bw = Math.min(56, slot * 0.6);
    const y = (v) => t + plotH - (v / maxV) * plotH;
    const svg = s('svg', { class: 'chart', viewBox: '0 0 ' + W + ' ' + H, width: W, height: H, role: 'img', 'aria-label': o.ariaLabel || '棒グラフ' });
    svg.appendChild(s('title', {}, o.ariaLabel || '棒グラフ'));
    for (let i = 0; i <= 4; i++) {
      const v = maxV * i / 4;
      svg.appendChild(s('line', { x1: l, x2: W - r, y1: y(v), y2: y(v), stroke: i === 0 ? CH.axis : CH.grid }));
      svg.appendChild(s('text', { x: l - 8, y: y(v) + 4, 'text-anchor': 'end', class: 'axis-label' }, fmtNum(v)));
    }
    if (o.unit) svg.appendChild(s('text', { x: l - 8, y: 12, 'text-anchor': 'end', class: 'axis-label' }, '（' + o.unit + '）'));
    const maxChars = Math.max(3, Math.floor(slot / 13));
    items.forEach((it, i) => {
      const cx = l + slot * i + slot / 2, v = Number(it.value) || 0;
      svg.appendChild(s('rect', { x: cx - bw / 2, y: y(v), width: bw, height: Math.max(0, y(0) - y(v)), rx: 3, fill: CH.c1 }));
      svg.appendChild(s('text', { x: cx, y: y(v) - 6, 'text-anchor': 'middle', class: 'val' }, fmtNum(v)));
      const lbl = s('text', { x: cx, y: H - b + 20, 'text-anchor': 'middle', class: 'cat' }, trunc(it.label, maxChars));
      lbl.appendChild(s('title', {}, it.label));
      svg.appendChild(lbl);
    });
    return chartWrap(svg, W);
  }

  function lineChart(points, o) {
    o = o || {};
    const W = o.width || 680, H = o.height || 250, l = 48, r = 24, t = 24, b = 40;
    const plotW = W - l - r, plotH = H - t - b;
    const maxV = o.yMax || niceMax(Math.max.apply(null, points.map((p) => p.value).concat([1])));
    const svg = s('svg', { class: 'chart', viewBox: '0 0 ' + W + ' ' + H, width: W, height: H, role: 'img', 'aria-label': o.ariaLabel || '折れ線グラフ' });
    svg.appendChild(s('title', {}, o.ariaLabel || '折れ線グラフ'));
    const ys = (v) => t + plotH - (v / maxV) * plotH;
    const step = maxV <= 10 ? (maxV <= 5 ? 1 : 2) : maxV / 4;
    for (let v = 0; v <= maxV + 1e-9; v += step) {
      svg.appendChild(s('line', { x1: l, x2: W - r, y1: ys(v), y2: ys(v), stroke: v === 0 ? CH.axis : CH.grid }));
      svg.appendChild(s('text', { x: l - 8, y: ys(v) + 4, 'text-anchor': 'end', class: 'axis-label' }, fmtNum(v)));
    }
    if (o.yLabel) svg.appendChild(s('text', { x: l - 8, y: 12, 'text-anchor': 'end', class: 'axis-label' }, o.yLabel));
    if (o.target != null) {
      svg.appendChild(s('line', { x1: l, x2: W - r, y1: ys(o.target), y2: ys(o.target), stroke: CH.c2, 'stroke-dasharray': '5 4' }));
      svg.appendChild(s('text', { x: W - r, y: ys(o.target) - 6, 'text-anchor': 'end', class: 'axis-label' }, o.targetLabel || ''));
    }
    if (!points.length) {
      svg.appendChild(s('text', { x: W / 2, y: H / 2, 'text-anchor': 'middle', class: 'axis-label' }, 'まだ回答がありません'));
      return chartWrap(svg, W);
    }
    const ts = points.map((p) => { const d = parseDT(p.x); return d ? d.getTime() : 0; });
    const t0 = Math.min.apply(null, ts), t1 = Math.max.apply(null, ts);
    const xs = (i) => (t1 === t0 ? l + plotW / 2 : l + ((ts[i] - t0) / (t1 - t0)) * plotW);
    const pts = points.map((p, i) => [xs(i), ys(p.value)]);
    const area = 'M' + pts[0][0] + ',' + ys(0) + ' ' + pts.map((p) => 'L' + p[0] + ',' + p[1]).join(' ') + ' L' + pts[pts.length - 1][0] + ',' + ys(0) + ' Z';
    svg.appendChild(s('path', { d: area, fill: CH.c1, opacity: 0.08 }));
    svg.appendChild(s('path', { d: 'M' + pts.map((p) => p[0] + ',' + p[1]).join(' L'), fill: 'none', stroke: CH.c1, 'stroke-width': 2.5, 'stroke-linejoin': 'round' }));
    const every = Math.ceil(points.length / 8);
    points.forEach((p, i) => {
      svg.appendChild(s('circle', { cx: pts[i][0], cy: pts[i][1], r: 4.5, fill: '#fff', stroke: CH.c1, 'stroke-width': 2.5 }));
      svg.appendChild(s('text', { x: pts[i][0], y: pts[i][1] - 10, 'text-anchor': 'middle', class: 'val' }, fmtNum(p.value)));
      if (i % every === 0 || i === points.length - 1) {
        const d = parseDT(p.x);
        svg.appendChild(s('text', { x: pts[i][0], y: H - 14, 'text-anchor': 'middle', class: 'axis-label' }, d ? (d.getMonth() + 1) + '/' + d.getDate() : p.x));
      }
    });
    return chartWrap(svg, W);
  }

  // ======================================================================
  // 回答フォーム（回答画面・プレビュー共通）
  // ======================================================================
  function isEmptyVal(q, v) {
    if (v == null || v === '') return true;
    if (q.type === 'multi') return !Array.isArray(v) || v.length === 0;
    if (q.type === 'table') return !Array.isArray(v) || !v.some((row) => Array.isArray(row) && row.some((c) => c != null && c !== ''));
    if (q.type === 'number') return typeof v !== 'number' || isNaN(v);
    if (typeof v === 'string') return v.trim() === '';
    return false;
  }
  function visibleMap(qs, data) {
    const vis = {};
    for (const q of qs) {
      let v = true;
      if (q.show_if && q.show_if.q) {
        if (vis[q.show_if.q] === false) v = false;
        else {
          const val = data[q.show_if.q];
          v = Array.isArray(val) ? val.indexOf(q.show_if.equals) >= 0 : val === q.show_if.equals;
        }
      }
      vis[q.id] = v;
    }
    return vis;
  }
  function validateAnswer(form, data) {
    const qs = (form && form.questions) || [];
    const vis = visibleMap(qs, data);
    const errs = {};
    const REQ = { single: '選択肢から1つ選んでください。', multi: '当てはまるものを1つ以上選んでください。', number: '数値を入力してください。', date: '日付を選んでください。', text: '回答を入力してください。', textarea: '回答を入力してください。', table: '表に数値を入力してください。' };
    for (const q of qs) {
      if (!vis[q.id]) continue;
      const v = data[q.id];
      if (isEmptyVal(q, v)) { if (q.required) errs[q.id] = '必須の設問です。' + (REQ[q.type] || ''); continue; }
      if (q.type === 'number') {
        if (q.min != null && q.min !== '' && v < Number(q.min) || q.max != null && q.max !== '' && v > Number(q.max)) {
          errs[q.id] = rangeText(q) + 'の範囲で入力してください（いまの値：' + fmtNum(v, 4) + '）。';
        }
      }
    }
    return errs;
  }
  function rangeText(q) {
    const u = q.unit || '';
    const hasMin = q.min != null && q.min !== '', hasMax = q.max != null && q.max !== '';
    if (hasMin && hasMax) return fmtNum(q.min, 4) + u + '〜' + fmtNum(q.max, 4) + u + ' ';
    if (hasMin) return fmtNum(q.min, 4) + u + ' 以上 ';
    if (hasMax) return fmtNum(q.max, 4) + u + ' 以下 ';
    return '';
  }

  function renderForm(form, data, opts) {
    opts = opts || {};
    const qs = (form && form.questions) || [];
    const prefix = uid('f');
    const nodes = {};
    const wrap = h('div', { class: 'qform' });
    const changed = () => { updateVis(); if (opts.onChange) opts.onChange(data); };
    qs.forEach((q, i) => { const n = renderQuestion(q, i, data, prefix, opts, changed, qs); nodes[q.id] = n; wrap.appendChild(n.el); });
    if (!qs.length) wrap.appendChild(empty('設問がありません', opts.emptyGuide || null));
    function updateVis() { const vis = visibleMap(qs, data); qs.forEach((q) => { nodes[q.id].el.hidden = !vis[q.id]; }); }
    function setErrors(errs) { errs = errs || {}; qs.forEach((q) => nodes[q.id].setError(errs[q.id])); }
    updateVis();
    setErrors(opts.errors);
    return {
      el: wrap,
      setErrors,
      focusFirstError() {
        for (const q of qs) { const n = nodes[q.id]; if (n.hasError() && !n.el.hidden) { n.el.scrollIntoView({ block: 'center' }); n.focus(); return true; } }
        return false;
      },
    };
  }

  function renderQuestion(q, idx, data, prefix, opts, changed, qs) {
    const id = prefix + '-' + q.id;
    const errId = id + '-err';
    const ro = !!opts.readOnly;
    const errEl = h('div', { class: 'field-error', id: errId, hidden: true });
    const head = h('div', { class: 'q-head' },
      h('span', { class: 'q-num' }, '問' + (idx + 1)),
      h('span', { class: 'q-label', id: id + '-label' }, q.label || '（設問文なし）'),
      q.required ? h('span', { class: 'req' }, '必須') : null,
      q.show_if && q.show_if.q ? h('span', { class: 'q-cond' }, condText(q, qs)) : null);
    let control;
    let focusTarget;
    const set = (v) => { data[q.id] = v; changed(); clearErr(); };

    if (q.type === 'single' || q.type === 'multi') {
      const multi = q.type === 'multi';
      const list = h('div', { class: 'choice-list' + ((q.options || []).length <= 4 && (q.options || []).every((o) => String(o).length <= 8) ? ' inline' : '') });
      (q.options || []).forEach((opt, oi) => {
        const cur = data[q.id];
        const checked = multi ? Array.isArray(cur) && cur.indexOf(opt) >= 0 : cur === opt;
        const inp = h('input', {
          type: multi ? 'checkbox' : 'radio', name: id, id: id + '-o' + oi, value: opt, checked, disabled: ro,
          onchange: () => {
            if (multi) {
              const boxes = list.querySelectorAll('input');
              set(Array.from(boxes).filter((b) => b.checked).map((b) => b.value));
            } else set(opt);
          },
        });
        if (oi === 0) focusTarget = inp;
        list.appendChild(h('label', { class: 'choice', for: id + '-o' + oi }, inp, h('span', {}, opt)));
      });
      control = h('fieldset', { 'aria-describedby': errId }, h('legend', { class: 'visually-hidden' }, q.label), list);
      if (!multi && !q.required && !ro) {
        control.appendChild(h('button', { type: 'button', class: 'btn link small', onclick: () => { list.querySelectorAll('input').forEach((b) => { b.checked = false; }); set(null); } }, '選択を取り消す'));
      }
      if (multi) control.insertBefore(h('p', { class: 'hint' }, '当てはまるものをすべて選んでください。'), list);
    } else if (q.type === 'number') {
      const v = data[q.id];
      const inp = h('input', {
        type: 'number', id, step: 'any', inputmode: 'decimal', value: v == null ? '' : String(v), disabled: ro,
        min: q.min != null && q.min !== '' ? q.min : null, max: q.max != null && q.max !== '' ? q.max : null,
        'aria-labelledby': id + '-label', 'aria-describedby': errId + ' ' + id + '-hint',
        oninput: () => { const raw = inp.value.trim(); set(raw === '' ? null : Number(raw)); },
      });
      focusTarget = inp;
      const rt = rangeText(q);
      control = h('div', {},
        h('p', { class: 'hint', id: id + '-hint' }, '半角数字で入力してください。' + (rt ? rt.trim() + 'の範囲です。' : '')),
        h('div', { class: 'with-unit' }, inp, q.unit ? h('span', { class: 'unit' }, q.unit) : null));
    } else if (q.type === 'date') {
      const inp = h('input', { type: 'date', id, class: 'input-w-s', value: data[q.id] || '', disabled: ro, 'aria-labelledby': id + '-label', 'aria-describedby': errId, onchange: () => set(inp.value || null) });
      focusTarget = inp;
      control = inp;
    } else if (q.type === 'text' || q.type === 'textarea') {
      const inp = h(q.type === 'text' ? 'input' : 'textarea', {
        type: q.type === 'text' ? 'text' : null, id, value: data[q.id] || '', disabled: ro,
        'aria-labelledby': id + '-label', 'aria-describedby': errId, oninput: () => set(inp.value),
      });
      focusTarget = inp;
      control = inp;
    } else if (q.type === 'table') {
      const rows = q.rows || [], cols = q.columns || [];
      let m = data[q.id];
      if (!Array.isArray(m)) m = rows.map(() => cols.map(() => null));
      const tbl = h('table', { class: 'table-input', 'aria-labelledby': id + '-label' },
        h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, h('span', { class: 'visually-hidden' }, '項目')), cols.map((c) => h('th', { scope: 'col' }, c)))),
        h('tbody', {}, rows.map((rname, ri) => h('tr', {}, h('th', { scope: 'row' }, rname), cols.map((cname, ci) => {
          const cur = m[ri] && m[ri][ci];
          const inp = h('input', {
            type: 'number', step: 'any', inputmode: 'decimal', value: cur == null ? '' : String(cur), disabled: ro,
            'aria-label': rname + '・' + cname,
            oninput: () => {
              const mm = Array.isArray(data[q.id]) ? clone(data[q.id]) : rows.map(() => cols.map(() => null));
              while (mm.length < rows.length) mm.push(cols.map(() => null));
              const raw = inp.value.trim();
              mm[ri][ci] = raw === '' ? null : Number(raw);
              set(mm);
            },
          });
          if (!focusTarget) focusTarget = inp;
          return h('td', {}, inp);
        })))));
      control = h('div', { 'aria-describedby': errId }, h('p', { class: 'hint' }, '各欄に数値を入力してください。該当しない欄は空欄のままで構いません。'), h('div', { style: 'overflow-x:auto' }, tbl));
    } else {
      control = h('p', { class: 'muted' }, 'この形式の設問は表示できません。');
    }
    const el = h('div', { class: 'q', dataset: { qid: q.id } }, head, control, errEl);
    let has = false;
    function setError(msg) {
      has = !!msg;
      errEl.hidden = !msg; errEl.textContent = msg || '';
      el.classList.toggle('is-error', !!msg);
      el.querySelectorAll('input, textarea, select').forEach((x) => { if (msg) x.setAttribute('aria-invalid', 'true'); else x.removeAttribute('aria-invalid'); });
    }
    function clearErr() { if (has) setError(null); }
    return { el, setError, hasError: () => has, focus: () => focusTarget && focusTarget.focus() };
  }
  function condText(q, qs) {
    const idx = qs.findIndex((x) => x.id === q.show_if.q);
    return idx >= 0 ? '問' + (idx + 1) + 'で「' + q.show_if.equals + '」の場合' : '条件つき';
  }

  function fmtAnswerValue(q, v) {
    if (isEmptyVal(q, v)) return h('span', { class: 'na' }, '（未回答）');
    if (q.type === 'multi') return v.join('、');
    if (q.type === 'number') return fmtNum(v, 4) + (q.unit ? ' ' + q.unit : '');
    if (q.type === 'date') return fmtDate(v, true);
    if (q.type === 'textarea') return h('div', { class: 'inq-body' }, v);
    if (q.type === 'table') {
      const rows = q.rows || [], cols = q.columns || [];
      return h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, ''), cols.map((c) => h('th', {}, c)))),
        h('tbody', {}, rows.map((r, ri) => h('tr', {}, h('th', {}, r), cols.map((c, ci) => h('td', { class: 'num' }, v[ri] && v[ri][ci] != null ? fmtNum(v[ri][ci], 4) : '—'))))));
    }
    return String(v);
  }
  function renderAnswerSummary(form, data) {
    const qs = (form && form.questions) || [];
    data = data || {};
    const vis = visibleMap(qs, data);
    return h('table', { class: 'answer-summary' }, h('tbody', {}, qs.filter((q) => vis[q.id]).map((q) => h('tr', {},
      h('th', { scope: 'row' }, '問' + (qs.indexOf(q) + 1) + ' ' + q.label),
      h('td', {}, fmtAnswerValue(q, data[q.id]))))));
  }

  // ======================================================================
  // ステッパー
  // ======================================================================
  function stepper(steps, current, opts) {
    opts = opts || {};
    return h('ol', { class: 'stepper', 'aria-label': opts.label || '手順' }, steps.map((name, i) => {
      const n = i + 1;
      const done = opts.allDone || n < current;
      const cls = done ? 'done' : n === current ? 'current' : '';
      const inner = [h('span', { class: 'dot', 'aria-hidden': 'true' }, done ? '✓' : String(n)), h('span', { class: 'step-text' }, name)];
      const label = '手順' + n + '：' + name + (done ? '（済）' : n === current ? '（いまここ）' : '');
      const clickable = opts.onClick && opts.canGo && opts.canGo(n) && n !== current;
      return h('li', { class: cls, 'aria-current': n === current && !opts.allDone ? 'step' : null },
        clickable ? h('button', { type: 'button', 'aria-label': label + ' に移動', onclick: () => opts.onClick(n) }, inner) : h('span', { class: 'row', style: 'gap:10px;flex-wrap:nowrap', 'aria-label': label }, inner));
    }));
  }

  // ======================================================================
  // ヘッダ
  // ======================================================================
  function renderHeader(route) {
    const hd = $('#app-header');
    if (!state.me || route === 'login') { hd.hidden = true; setKids(hd); return; }
    hd.hidden = false;
    const me = state.me;
    const isAdmin = me.user && me.user.role === 'org_admin';
    const navItems = [['home', 'ホーム'], ['compose', '照会を作成'], ['outbox', '送信メール（デモ）']];
    if (isAdmin) navItems.push(['admin', '管理']);
    const addrs = me.addresses || [];
    const sel = h('select', { id: 'addr-switch', 'aria-describedby': 'addr-switch-hint', title: '操作する業務アドレスを切り替える' },
      addrs.map((a) => h('option', { value: String(a.id), selected: String(a.id) === String(state.addressId) }, addrLabel(a))));
    sel.addEventListener('change', async () => {
      if (state.beforeLeave) { try { await state.beforeLeave(); } catch (e) { /* 続行 */ } state.beforeLeave = null; }
      state.addressId = sel.value; lsSet(LS_ADDR, sel.value);
      state.cache = {};
      const a = currentAddress();
      toast((a ? addrLabel(a) : '業務アドレス') + ' に切り替えました。', 'success');
      if (/^#\/(answer|status|aggregate|compose\/)/.test(location.hash)) go('#/home'); else router();
    });
    setKids(hd, h('div', { class: 'bar' },
      h('a', { class: 'brand', href: '#/home' }, h('span', { class: 'brand-mark', 'aria-hidden': 'true' }, '照'), '団体間照会・回答'),
      h('nav', { class: 'nav', 'aria-label': 'メインメニュー' }, navItems.map(([r, label]) => h('a', { href: '#/' + r, 'aria-current': route === r ? 'page' : null }, label))),
      h('div', { class: 'who' },
        h('span', { class: 'who-name' }, (me.user && me.user.name) || '', ' さん'),
        addrs.length ? h('div', { class: 'addr-switch' }, h('label', { for: 'addr-switch', class: 'visually-hidden' }, '操作する業務アドレス'), sel)
          : h('span', { class: 'muted small' }, '担当の業務アドレスがありません'),
        h('span', { id: 'addr-switch-hint', class: 'visually-hidden' }, '切り替えると、その業務アドレスの照会が表示されます'),
        h('button', { type: 'button', class: 'btn small', onclick: logout }, 'ログアウト'))));
  }
  async function logout() {
    try { await api('POST', '/api/logout', {}, { noAddr: true, quiet: true }); } catch (e) { /* 失敗しても画面上はログアウト */ }
    state.me = null; state.cache = {};
    go('#/login');
  }

  // ======================================================================
  // ルーター
  // ======================================================================
  const routes = {};
  const TITLES = { login: 'ログイン', home: 'ホーム', answer: '回答する', compose: '照会を作成', status: '照会の状況', aggregate: '集計', admin: '管理', outbox: '送信メール（デモ）' };

  async function router() {
    const token = ++state.routeToken;
    if (state.beforeLeave) { const f = state.beforeLeave; state.beforeLeave = null; try { await f(); } catch (e) { /* 続行 */ } }
    closeAllDialogs();
    const parts = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent);
    const name = parts[0] || 'home';
    const main = $('#main');
    if (name !== 'login' && !state.me) {
      try { await loadMe(); } catch (e) {
        if (token !== state.routeToken) return;
        if (e.status === 401 || e.status === 403) { location.hash = '#/login'; return; }
        renderHeader('login');
        setKids(main, h('div', { class: 'card' }, notice('danger', 'サーバに接続できません', h('p', {}, 'サーバが起動しているか確認してから、再読み込みしてください。')), h('button', { class: 'btn', onclick: () => router() }, 'もう一度試す')));
        return;
      }
    }
    if (token !== state.routeToken) return;
    renderHeader(name);
    const fn = routes[name] || routes.notfound;
    setKids(main, h('div', { class: 'loading', role: 'status' }, '読み込んでいます…'));
    document.title = (TITLES[name] || '') + '｜団体間照会・回答システム';
    let node;
    try { node = await fn(parts.slice(1)); } catch (e) {
      if (token !== state.routeToken) return;
      if (e && e.status === 401) return;
      node = h('div', { class: 'card' }, notice('danger', '表示できませんでした', h('p', {}, (e && e.message) || '不明なエラーです。')),
        h('div', { class: 'row' }, h('a', { class: 'btn', href: '#/home' }, 'ホームに戻る'), h('button', { class: 'btn', onclick: () => router() }, 'もう一度読み込む')));
      if (!(e instanceof ApiError)) console.warn(e);
    }
    if (token !== state.routeToken) return;
    setKids(main, node);
    if (!state.keepScroll) window.scrollTo(0, 0);
    state.keepScroll = false;
    const h1 = main.querySelector('h1');
    if (h1 && !main.contains(document.activeElement)) { h1.setAttribute('tabindex', '-1'); h1.focus({ preventScroll: true }); }
  }
  function rerender(keepScroll) { state.keepScroll = !!keepScroll; return router(); }

  routes.notfound = async () => h('div', { class: 'card' }, h('h1', {}, 'ページが見つかりません'), h('p', {}, 'アドレスが正しいか確認してください。'), h('a', { class: 'btn primary', href: '#/home' }, 'ホームに戻る'));

  function needAddress() {
    return h('div', { class: 'card' }, h('h1', {}, '担当の業務アドレスがありません'),
      notice('info', null, h('p', {}, '照会の受け取りや作成には、業務アドレスの担当者として登録されている必要があります。組織の管理者に「業務アドレスの担当者に追加してほしい」と依頼してください。')));
  }
  function pageHead(title, sub, actions, crumb) {
    return h('div', { class: 'page-head' },
      h('div', {}, crumb ? h('div', { class: 'crumb' }, crumb) : null, h('h1', {}, title), sub ? h('p', { class: 'sub' }, sub) : null),
      actions ? h('div', { class: 'row' }, actions) : null);
  }
  const homeCrumb = () => h('a', { href: '#/home' }, '‹ ホームに戻る');

  // ======================================================================
  // ログイン
  // ======================================================================
  routes.login = async () => {
    const users = await api('GET', '/api/demo-users', undefined, { noAddr: true });
    const byOrg = {};
    (users || []).forEach((u) => { (byOrg[u.org_name] = byOrg[u.org_name] || []).push(u); });
    const login = async (u, btn) => {
      btn.disabled = true;
      try {
        await api('POST', '/api/login', { user_id: u.id }, { noAddr: true });
        state.me = null; state.cache = {};
        await loadMe();
        toast(u.name + ' さんとしてログインしました。', 'success');
        go('#/home');
      } catch (e) { btn.disabled = false; }
    };
    return h('div', { class: 'login-wrap' },
      h('div', { class: 'login-head' },
        h('div', { class: 'brand-mark', 'aria-hidden': 'true' }, '照'),
        h('h1', {}, '団体間照会・回答システム'),
        h('p', { class: 'muted' }, 'デモ用のログインです。操作する人を選んでください。')),
      Object.keys(byOrg).length ? Object.keys(byOrg).map((org) => h('section', { class: 'login-org' },
        h('h2', {}, org),
        h('div', { class: 'user-grid' }, byOrg[org].map((u) => {
          const b = h('button', { type: 'button', class: 'user-btn' },
            h('span', { class: 'u-name' }, u.name),
            h('span', { class: 'u-role' }, u.role === 'org_admin' ? '組織管理者' : '担当者'));
          b.addEventListener('click', () => login(u, b));
          return b;
        })))) : empty('利用者が登録されていません', 'サーバのデータを初期化してください。'));
  };

  // ======================================================================
  // ホーム
  // ======================================================================
  routes.home = async () => {
    if (!currentAddress()) return needAddress();
    const [inbox, sent] = await Promise.all([api('GET', '/api/inbox'), api('GET', '/api/sent')]);
    const a = currentAddress();
    const todo = (inbox || []).filter((x) => CLOSED_STATUSES.indexOf(x.status) < 0);
    const done = (inbox || []).filter((x) => CLOSED_STATUSES.indexOf(x.status) >= 0);
    const inboxItem = (x) => {
      const cls = x.overdue ? 'overdue' : DONE_STATUSES.indexOf(x.status) >= 0 ? 'done' : x.days_left != null && x.days_left <= 3 ? 'soon' : '';
      return h('a', { class: 'item ' + cls, href: '#/answer/' + x.recipient_id },
        h('div', {},
          h('div', { class: 'item-title' }, x.title),
          h('div', { class: 'item-meta' }, h('span', {}, '照会元：' + [x.from_org, x.from_unit].filter(Boolean).join(' ')))),
        h('div', { class: 'item-side' },
          h('div', { class: 'row', style: 'gap:6px' }, dueChip(x), statusChip(x.status)),
          h('span', { class: 'item-due' }, '期限 ' + fmtDate(x.deadline))));
    };
    const sentItem = (x) => {
      const isDraft = x.status === 'draft';
      const href = isDraft ? '#/compose/' + x.id : '#/status/' + x.id;
      const overdue = !isDraft && x.deadline < todayStr() && x.answered < x.total;
      return h('div', { class: 'item' + (overdue ? ' overdue' : '') },
        h('div', {},
          h('a', { class: 'item-title', href }, x.title),
          h('div', { class: 'item-meta' }, h('span', {}, '期限 ' + fmtDate(x.deadline)), h('span', { class: 'chip st-' + x.status }, INQ_STATUS_LABEL[x.status] || x.status), overdue ? h('span', { class: 'chip badge-overdue' }, '期限超過') : null)),
        h('div', { class: 'item-side' }, isDraft ? h('span', { class: 'muted small' }, 'まだ送付していません') : h('div', { class: 'progress-mini' },
          progressBar(x.rate, false, x.title + ' の回答率'),
          h('span', { class: 'nowrap small' }, x.total + '団体中' + x.answered + '団体 ' + pct(x.rate) + '%'))),
        h('div', { class: 'item-actions' }, isDraft
          ? h('a', { class: 'btn small', href }, '続きを作成する')
          : [h('a', { class: 'btn small', href: '#/status/' + x.id }, '状況を見る'), h('a', { class: 'btn small', href: '#/aggregate/' + x.id }, '集計を見る')]));
    };
    return h('div', {},
      h('div', { class: 'hero' },
        h('div', {}, h('h1', {}, 'こんにちは、' + ((state.me.user && state.me.user.name) || '') + ' さん'),
          h('p', {}, a.org_name + ' ' + a.unit_name + '（' + a.email + '）として操作しています。')),
        h('a', { class: 'btn primary', href: '#/compose' }, '照会を作成する')),
      h('div', { class: 'section-title' }, h('h2', {}, '回答が必要な照会', h('span', { class: 'muted small' }, '　' + todo.length + '件')), h('span', { class: 'muted small' }, '期限が近い順')),
      todo.length ? h('div', { class: 'item-list' }, todo.map(inboxItem))
        : empty('回答が必要な照会はありません', '新しい照会が届くと、ここに表示されます。メールでもお知らせします。'),
      done.length ? h('details', { class: 'mt' }, h('summary', { class: 'btn link' }, '対応が終わった照会（' + done.length + '件）を表示'), h('div', { class: 'item-list mt' }, done.map(inboxItem))) : null,
      h('div', { class: 'section-title' }, h('h2', {}, '出した照会', h('span', { class: 'muted small' }, '　' + (sent || []).length + '件'))),
      (sent || []).length ? h('div', { class: 'item-list' }, (sent || []).slice().sort((p, q) => String(p.deadline).localeCompare(String(q.deadline))).map(sentItem))
        : empty('まだ照会を出していません', '「照会を作成する」から、ほかの団体に調査や確認を依頼できます。'));
  };

  // ======================================================================
  // 回答画面
  // ======================================================================
  routes.answer = async (args) => {
    if (!currentAddress()) return needAddress();
    const rid = args[0];
    const r = await api('GET', '/api/recipients/' + encodeURIComponent(rid));
    const inq = r.inquiry || {};
    const form = r.form || inq.form || { questions: [] };
    const versions = r.versions || [];
    const responder = r.responder || {};
    const flash = state.flash && String(state.flash.rid) === String(rid) ? state.flash : null;
    state.flash = null;
    const ui = state.answerUi && String(state.answerUi.rid) === String(rid) ? state.answerUi : { rid, amending: false };
    state.answerUi = ui;
    const isDone = DONE_STATUSES.indexOf(r.status) >= 0;
    const overdue = inq.deadline && inq.deadline < todayStr();
    const lateBlocked = overdue && !Number(inq.allow_late);
    const head = pageHead(inq.title || '照会', h('span', {}, '照会元：' + [inq.from_org, inq.from_unit].filter(Boolean).join(' ') + '　期限：' + fmtDate(inq.deadline, true) + ' ', overdue && !isDone ? h('span', { class: 'chip badge-overdue' }, '期限超過') : null), null, homeCrumb());

    // --- 左：照会の内容 ---
    const side = h('div', { class: 'stack' },
      h('section', { class: 'card', 'aria-labelledby': 'inq-h' },
        h('h2', { id: 'inq-h' }, '照会の内容'),
        h('div', { class: 'inq-body' }, inq.body || ''),
        h('dl', { class: 'kv mt' },
          h('dt', {}, '照会元'), h('dd', {}, [inq.from_org, inq.from_unit].filter(Boolean).join(' ')),
          inq.from_email ? [h('dt', {}, '連絡先'), h('dd', {}, inq.from_email)] : null,
          h('dt', {}, '回答期限'), h('dd', {}, fmtDate(inq.deadline, true)),
          h('dt', {}, '回答の名義'), h('dd', {}, [responder.org_name, responder.unit_name].filter(Boolean).join(' ')))),
      qaCard(r));

    if (r.status === 'declined') {
      return h('div', {}, head, stepper(['入力', '決裁用PDF', '組織として回答'], 1),
        notice('info', '「回答できない」と連絡済みです', h('div', {}, r.decline_reason ? h('p', {}, '理由：' + r.decline_reason) : null, h('p', {}, '照会元には連絡が届いています。'))),
        h('div', { class: 'split' }, side, h('div', { class: 'card' }, h('h2', {}, '回答内容'), renderAnswerSummary(form, r.draft || {}))));
    }
    if (r.status === 'forwarded') {
      return h('div', {}, head,
        notice('info', 'この照会は他の業務アドレスに回しました', h('p', {}, '回した先で回答されます。この業務アドレスでの対応は不要です。')),
        h('div', { class: 'split' }, side, h('div', { class: 'card' }, h('h2', {}, '回答内容'), renderAnswerSummary(form, r.draft || {}))));
    }

    // --- 回答済み（訂正中でない） ---
    if (isDone && !ui.amending) {
      const latest = versions[versions.length - 1];
      const canAmend = Number(inq.allow_amend) && !lateBlocked;
      const resultBox = flash ? h('section', { class: 'card result-box', 'aria-live': 'polite' },
        h('div', { class: 'big-check', 'aria-hidden': 'true' }, '✓'),
        h('h2', {}, '回答しました' + (flash.version ? '（第' + flash.version + '版）' : '')),
        h('p', { class: 'muted' }, [responder.org_name, responder.unit_name].filter(Boolean).join(' ') + ' として、' + [inq.from_org, inq.from_unit].filter(Boolean).join(' ') + ' に届きました。'),
        flash.approval_match === true ? notice('success', '決裁した版と同じ内容です', h('p', {}, '決裁用PDFを出力したときの内容のまま回答しました。'))
          : flash.approval_match === false ? notice('warn', '決裁後に内容が変わっています', h('p', {}, '決裁用PDFを出力した後に回答内容が変更されました。必要に応じて決裁をやり直し、「訂正する」から回答し直してください。'))
            : notice('info', '決裁用PDFは出力されていません', h('p', {}, '決裁を経ずに回答しました。必要に応じて控えを印刷して保管してください。'))) : null;
      return h('div', {}, head,
        stepper(['入力', '決裁用PDF', '組織として回答'], 3, { allDone: true }),
        resultBox,
        notice('success', (r.status === 'amended' ? '訂正して回答済み' : '回答済み') + (latest ? '（第' + latest.version + '版・' + fmtDT(latest.confirmed_at) + '）' : ''),
          h('p', {}, canAmend ? '内容に誤りがあった場合は「訂正する」から直せます。訂正すると新しい版として照会元に届きます。' : Number(inq.allow_amend) ? '期限を過ぎたため、訂正はできません。照会元に連絡してください。' : 'この照会は回答後の訂正を受け付けていません。誤りがある場合は「照会元に質問」から連絡してください。')),
        h('div', { class: 'split' }, side,
          h('div', { class: 'stack' },
            h('section', { class: 'card' }, h('h2', {}, '回答した内容'), renderAnswerSummary(form, r.draft || r.answer || {})),
            versions.length ? h('section', { class: 'card' }, h('h2', {}, '回答の履歴'),
              h('ul', { class: 'versions' }, versions.slice().reverse().map((v) => h('li', {}, h('strong', {}, '第' + v.version + '版'), h('span', { class: 'muted' }, fmtDT(v.confirmed_at) + ' に回答')))) ) : null,
            h('div', { class: 'action-bar' },
              h('span', { class: 'status-text' }, '控えが必要な場合は印刷してください。'),
              h('span', { class: 'spacer' }),
              h('button', { type: 'button', class: 'btn', onclick: () => window.print() }, '控えを印刷'),
              canAmend ? h('button', { type: 'button', class: 'btn', onclick: () => { ui.amending = true; rerender(); } }, '訂正する') : null,
              h('a', { class: 'btn primary', href: '#/home' }, 'ホームに戻る')))));
    }

    // --- 入力中（または訂正中） ---
    const data = clone(r.draft || r.answer || {}) || {};
    const approvalValid = r.approval && Number(r.approval.version_label || 1) > versions.length;
    const st = {
      approved: !!approvalValid,
      approvedSnapshot: approvalValid ? JSON.stringify(data) : null,
      errors: {},
      saveState: r.draft_updated_at ? { kind: 'ok', text: '保存しました ' + fmtSaved(parseDT(r.draft_updated_at) || new Date()) } : { kind: '', text: '入力すると自動で保存されます' },
    };
    let timer = null, pending = false, saving = null;
    const saveEl = h('span', { class: 'save-state', 'aria-live': 'polite' });
    const changedWarn = h('div', {});
    const actionSlot = h('div', { class: 'row', style: 'margin-left:auto' });
    const stepSlot = h('div', {});

    async function saveNow() {
      if (!pending) return saving;
      clearTimeout(timer); pending = false;
      setSave('busy', '保存しています…');
      const body = { data: clone(data) };
      saving = api('PUT', '/api/recipients/' + rid + '/draft', body, { quiet: true }).then((res) => {
        const at = res && res.saved_at ? parseDT(res.saved_at) : null;
        setSave('ok', '保存しました ' + fmtHM(at || new Date()));
      }).catch((e) => {
        pending = true;
        setSave('err', '保存できませんでした（' + (e.message || '通信エラー') + '）。入力内容はこの画面に残っています。');
        if (e.status !== 401) toast('自動保存に失敗しました。通信状況を確認してください。', 'error');
      });
      return saving;
    }
    function setSave(kind, text) { st.saveState = { kind, text }; saveEl.className = 'save-state ' + kind; saveEl.textContent = text; }
    function scheduleSave() { pending = true; setSave('busy', '入力中…'); clearTimeout(timer); timer = setTimeout(saveNow, 800); }
    state.beforeLeave = () => saveNow();

    const fv = renderForm(form, data, { onChange: () => { scheduleSave(); paint(); } });

    function paint() {
      const step = st.approved ? 3 : 1;
      setKids(stepSlot, stepper(['入力', '決裁用PDF', '組織として回答'], step));
      const changedAfter = st.approved && st.approvedSnapshot !== JSON.stringify(data);
      setKids(changedWarn, changedAfter ? notice('warn', '決裁用PDFを出力した後に内容を変更しました', h('p', {}, '決裁をやり直す場合は「決裁用PDFを出し直す」を押してください。このまま回答すると、決裁した内容と異なる旨が記録されます。')) : '');
      const btns = [];
      if (!st.approved) {
        btns.push(h('button', { type: 'button', class: 'btn link', onclick: confirmFlow }, '決裁が不要な場合はそのまま回答'));
        btns.push(h('button', { type: 'button', class: 'btn primary', onclick: pdfFlow }, '決裁用PDFを出力'));
      } else {
        btns.push(h('button', { type: 'button', class: 'btn', onclick: pdfFlow }, '決裁用PDFを出し直す'));
        btns.push(h('button', { type: 'button', class: 'btn primary', onclick: confirmFlow, disabled: lateBlocked }, ui.amending ? '訂正して回答する' : '組織として回答する'));
      }
      setKids(actionSlot, ...btns);
    }

    function checkInputs() {
      const errs = validateAnswer(form, data);
      fv.setErrors(errs);
      const n = Object.keys(errs).length;
      if (n) { toast('直してほしい項目が ' + n + ' つあります。赤く表示された設問を確認してください。', 'error'); fv.focusFirstError(); }
      return n === 0;
    }

    async function pdfFlow() {
      if (!checkInputs()) return;
      const w = window.open('', '_blank');
      pending = true; await saveNow();
      if (st.saveState.kind === 'err') { if (w) w.close(); return; }
      const url = withAddr('/api/recipients/' + rid + '/approval.pdf');
      if (w) { try { w.opener = null; } catch (e) { /* noop */ } w.location.href = url; }
      else toast('ポップアップが止められました。ブラウザの設定で許可するか、もう一度押してください。', 'error', { action: { label: 'PDFを開く', fn: () => window.open(url, '_blank') } });
      st.approved = true;
      st.approvedSnapshot = JSON.stringify(data);
      paint();
      toast('決裁用PDFを別のタブで開きました。決裁が済んだら「組織として回答する」を押してください。', 'success', { timeout: 7000 });
    }

    async function confirmFlow() {
      if (lateBlocked) { toast('期限を過ぎているため回答できません。照会元に連絡してください。', 'error'); return; }
      if (!checkInputs()) return;
      await saveNow();
      const changedAfter = st.approved && st.approvedSnapshot !== JSON.stringify(data);
      const nextVer = versions.length + 1;
      const ok = await openDialog({
        title: ui.amending ? '訂正した内容で回答します' : '組織として回答します',
        body: h('div', {},
          h('div', { class: 'confirm-who' },
            h('div', { class: 'lead' }, '次の名義で回答します'),
            h('dl', { class: 'kv' },
              h('dt', {}, '団体'), h('dd', {}, responder.org_name || '—'),
              h('dt', {}, '部署'), h('dd', {}, responder.unit_name || '—'),
              h('dt', {}, '業務アドレス'), h('dd', {}, responder.email || '—'))),
          h('dl', { class: 'kv' },
            h('dt', {}, '回答先'), h('dd', {}, [inq.from_org, inq.from_unit].filter(Boolean).join(' ')),
            h('dt', {}, '照会'), h('dd', {}, inq.title || ''),
            h('dt', {}, '版'), h('dd', {}, '第' + nextVer + '版')),
          changedAfter ? h('div', { class: 'mt' }, notice('warn', '決裁後に内容が変わっています', h('p', {}, '決裁用PDFを出力した後に変更があります。このまま回答してよいか確認してください。'))) : null,
          !st.approved ? h('div', { class: 'mt' }, notice('info', null, h('p', {}, '決裁用PDFを出力せずに回答します。'))) : null,
          h('p', { class: 'mt' }, Number(inq.allow_amend) ? '回答はすぐに照会元に届きます。期限内であれば後から訂正できます。' : '回答はすぐに照会元に届きます。この照会は回答後に訂正できません。')),
        actions: [{
          label: '回答する', kind: 'primary',
          onClick: async () => {
            try {
              const res = await api('POST', '/api/recipients/' + rid + '/confirm', { data: clone(data) }, { quiet: true });
              state.flash = { rid, version: res && res.version, approval_match: res ? res.approval_match : null };
              ui.amending = false;
              return true;
            } catch (e) {
              if (e.fields) {
                fv.setErrors(e.fields);
                toast('回答できませんでした。赤く表示された設問を直してください。', 'error');
                setTimeout(() => fv.focusFirstError(), 50);
                return true;
              }
              toast(e.message || '回答できませんでした。', 'error');
              return true;
            }
          },
        }],
      }).done;
      if (ok && state.flash) { state.beforeLeave = null; rerender(); }
    }

    setSave(st.saveState.kind, st.saveState.text);
    paint();

    const sideActions = h('section', { class: 'card side-actions', 'aria-labelledby': 'side-h' },
      h('h2', { id: 'side-h' }, 'ほかの対応'),
      h('p', { class: 'hint' }, '回答の担当でない場合や、内容が分からない場合はこちら。'),
      h('button', { type: 'button', class: 'btn', onclick: () => forwardFlow(rid, saveNow) }, '他の業務アドレスに回す'),
      h('button', { type: 'button', class: 'btn', onclick: () => askFlow(rid) }, '照会元に質問'),
      h('button', { type: 'button', class: 'btn danger', onclick: () => declineFlow(rid) }, '回答できない'));
    side.appendChild(sideActions);

    return h('div', {}, head, stepSlot,
      ui.amending ? notice('info', '訂正中です', h('div', {}, h('p', {}, '内容を直して回答すると、第' + (versions.length + 1) + '版として照会元に届きます。'), h('button', { type: 'button', class: 'btn small', onclick: async () => { await saveNow(); ui.amending = false; rerender(); } }, '訂正をやめる'))) : null,
      lateBlocked ? notice('danger', '回答期限を過ぎています', h('p', {}, 'この照会は期限後の回答を受け付けていません。どうしても回答が必要な場合は「照会元に質問」から連絡してください。')) : null,
      h('div', { class: 'split' }, side,
        h('div', {},
          h('section', { class: 'card', 'aria-labelledby': 'form-h' },
            h('div', { class: 'q-card-head' }, h('h2', { id: 'form-h' }, '回答'), h('span', { class: 'muted small' }, '入力内容は自動で保存されます')),
            fv.el),
          changedWarn,
          h('div', { class: 'action-bar' }, saveEl, actionSlot))));
  };

  function qaCard(r) {
    const qa = r.public_qa || [];
    const msgs = r.messages || [];
    if (!qa.length && !msgs.length) return null;
    return h('section', { class: 'card', 'aria-labelledby': 'qa-h' },
      h('h2', { id: 'qa-h' }, '質問と回答'),
      qa.length ? h('div', {}, h('h3', { class: 'small muted' }, '全員に公開されたQ&A'), qa.map(qaItem)) : null,
      msgs.length ? h('div', { class: qa.length ? 'mt' : '' }, h('h3', { class: 'small muted' }, 'この照会でのやりとり'), msgs.map(qaItem)) : null);
  }
  function qaItem(m) {
    const mine = m.from_me != null ? !!m.from_me : (m.from_address_id != null && String(m.from_address_id) === String(state.addressId));
    const who = mine ? 'あなた（' + (m.from_label || '') + '）' : (m.from_label || m.from || (m.from_address_id != null ? '照会元' : ''));
    return h('div', { class: 'qa-item' },
      m.question ? h('div', { class: 'qa-q' }, 'Q. ' + m.question) : null,
      h('div', { class: m.question ? 'qa-a' : 'qa-q' }, (m.question ? 'A. ' : '') + (m.body || m.answer || '')),
      h('div', { class: 'qa-meta' }, [who, fmtDT(m.created_at)].filter(Boolean).join('・')));
  }

  async function declineFlow(rid) {
    const ta = h('textarea', { id: 'decline-reason', 'aria-describedby': 'decline-err' });
    const err = h('div', { class: 'field-error', id: 'decline-err', hidden: true });
    const ok = await openDialog({
      title: '回答できないことを連絡します',
      body: h('div', {},
        h('p', {}, '照会元に「回答できない」旨と理由が届きます。担当が違う場合は「他の業務アドレスに回す」を使ってください。'),
        h('div', { class: 'field' }, h('label', { for: 'decline-reason' }, '理由', h('span', { class: 'req' }, '必須')),
          h('p', { class: 'hint' }, '例：該当する施設がないため、回答できる内容がありません。'), ta, err)),
      actions: [{
        label: '回答できないと連絡する', kind: 'danger-solid',
        onClick: async () => {
          if (!ta.value.trim()) { err.hidden = false; err.textContent = '理由を入力してください。'; ta.setAttribute('aria-invalid', 'true'); ta.focus(); return false; }
          try { await api('POST', '/api/recipients/' + rid + '/decline', { reason: ta.value.trim() }); return true; } catch (e) { return false; }
        },
      }],
    }).done;
    if (ok) { toast('照会元に連絡しました。', 'success'); state.beforeLeave = null; rerender(); }
  }

  async function forwardFlow(rid, saveNow) {
    let dir;
    try { dir = await cached('directory', '/api/directory'); } catch (e) { return; }
    const myOrgId = state.me.org && state.me.org.id;
    const myOrg = (dir || []).find((o) => String(o.id) === String(myOrgId)) || (dir || []).find((o) => o.name === (currentAddress() || {}).org_name);
    const cands = ((myOrg && myOrg.addresses) || []).filter((a) => String(a.id) !== String(state.addressId));
    const name = 'fwd-' + rid;
    const err = h('div', { class: 'field-error', hidden: true, id: name + '-err' });
    const body = cands.length ? h('div', {},
      h('p', {}, '同じ団体の別の業務アドレスに、この照会を回します。回した後は、回した先の担当者が回答します。'),
      h('fieldset', { 'aria-describedby': name + '-err' }, h('legend', {}, '回す先の業務アドレス'),
        cands.map((a, i) => h('label', { class: 'choice', for: name + i },
          h('input', { type: 'radio', name, id: name + i, value: String(a.id) }),
          h('span', {}, h('strong', {}, a.unit_name), ' ', h('span', { class: 'muted' }, (a.label ? a.label + '・' : '') + (a.field ? '分野：' + a.field + '・' : '') + a.email))))),
      err)
      : notice('info', '回せる業務アドレスがありません', h('p', {}, '同じ団体にほかの業務アドレスが登録されていません。組織の管理者に業務アドレスの追加を依頼してください。'));
    const ok = await openDialog({
      title: '他の業務アドレスに回す', body,
      actions: cands.length ? [{
        label: '回す', kind: 'primary',
        onClick: async ({ body: b }) => {
          const sel = b.querySelector('input[name="' + name + '"]:checked');
          if (!sel) { err.hidden = false; err.textContent = '回す先を選んでください。'; return false; }
          if (saveNow) await saveNow();
          try { await api('POST', '/api/recipients/' + rid + '/forward', { address_id: Number(sel.value) || sel.value }); } catch (e) { return false; }
          const a = cands.find((x) => String(x.id) === sel.value);
          toast((a ? a.unit_name : '指定の業務アドレス') + ' に回しました。', 'success');
          return true;
        },
      }] : [],
      cancelText: cands.length ? 'やめる' : '閉じる',
    }).done;
    if (ok) { state.beforeLeave = null; go('#/home'); }
  }

  async function askFlow(rid) {
    const ta = h('textarea', { id: 'ask-body', 'aria-describedby': 'ask-err' });
    const err = h('div', { class: 'field-error', id: 'ask-err', hidden: true });
    const ok = await openDialog({
      title: '照会元に質問する',
      body: h('div', {},
        h('p', {}, '照会元の担当者に質問が届きます。回答は、この画面の「質問と回答」に表示されます。'),
        h('div', { class: 'field' }, h('label', { for: 'ask-body' }, '質問の内容', h('span', { class: 'req' }, '必須')),
          h('p', { class: 'hint' }, '例：問3の「備蓄水量」には、ペットボトルの在庫も含めますか。'), ta, err)),
      actions: [{
        label: '質問を送る', kind: 'primary',
        onClick: async () => {
          if (!ta.value.trim()) { err.hidden = false; err.textContent = '質問の内容を入力してください。'; ta.setAttribute('aria-invalid', 'true'); ta.focus(); return false; }
          try { await api('POST', '/api/recipients/' + rid + '/messages', { body: ta.value.trim() }); return true; } catch (e) { return false; }
        },
      }],
    }).done;
    if (ok) { toast('質問を送りました。', 'success'); rerender(true); }
  }

  // ======================================================================
  // 照会の作成（ウィザード）
  // ======================================================================
  const COMPOSE_STEPS = ['内容', '回答フォーム', '宛先', '期限とリマインド', '確認して送付'];
  function newCompose() {
    return {
      id: null, step: 1, maxStep: 1, title: '', body: '', deadline: addDays(todayStr(), 14), form: { questions: [] },
      allow_late: 0, allow_amend: 1, share_results: 0, hide_respondents: 0,
      reminder_offsets: [-3, -1, 1], reminder_target: 'unanswered',
      group_ids: [], org_ids: [], address_ids: [], field: '代表', fromAddressId: state.addressId,
    };
  }
  function saveComposeLocal(cs) { lsSet(LS_COMPOSE, JSON.stringify(cs)); }
  function loadComposeLocal() { try { const v = JSON.parse(lsGet(LS_COMPOSE) || 'null'); return v && typeof v === 'object' ? v : null; } catch (e) { return null; } }

  routes.compose = async (args) => {
    if (!currentAddress()) return needAddress();
    let cs, restored = false;
    if (args[0]) {
      if (state.compose && String(state.compose.id) === String(args[0])) cs = state.compose;
      else {
        const inq = await api('GET', '/api/inquiries/' + encodeURIComponent(args[0]));
        if (inq.status && inq.status !== 'draft') { go('#/status/' + inq.id); return h('div'); }
        cs = Object.assign(newCompose(), {
          id: inq.id, title: inq.title || '', body: inq.body || '', deadline: inq.deadline || addDays(todayStr(), 14),
          form: typeof inq.form === 'string' ? JSON.parse(inq.form) : (inq.form || { questions: [] }),
          allow_late: Number(inq.allow_late) || 0, allow_amend: Number(inq.allow_amend) || 0,
          share_results: Number(inq.share_results) || 0, hide_respondents: Number(inq.hide_respondents) || 0,
          reminder_offsets: Array.isArray(inq.reminder_offsets) ? inq.reminder_offsets : (inq.reminder_offsets ? JSON.parse(inq.reminder_offsets) : []),
          reminder_target: inq.reminder_target || 'unanswered', maxStep: 5,
        });
      }
    } else {
      if (state.compose && !state.compose.id) cs = state.compose;
      else {
        const saved = loadComposeLocal();
        if (saved && !saved.id && (saved.title || (saved.form && saved.form.questions && saved.form.questions.length))) { cs = Object.assign(newCompose(), saved); restored = true; }
        else cs = newCompose();
      }
    }
    if (!cs.form || !Array.isArray(cs.form.questions)) cs.form = { questions: [] };
    state.compose = cs;
    const [dir, groups, fields] = await Promise.all([
      cached('directory', '/api/directory'), cached('groups', '/api/groups'),
      cached('fields', '/api/fields').catch(() => ['代表', '防災', '統計', '物流', '環境']),
    ]);
    const root = h('div', {});
    const errors = {};
    const persist = () => { if (!cs.id) saveComposeLocal(cs); };

    function render(focusSel) {
      const content = h('div', {});
      if (cs.step === 1) content.appendChild(stepContent());
      else if (cs.step === 2) content.appendChild(stepForm());
      else if (cs.step === 3) content.appendChild(stepTargets());
      else if (cs.step === 4) content.appendChild(stepDeadline());
      else content.appendChild(stepConfirm());
      const backBtn = cs.step > 1 ? h('button', { type: 'button', class: 'btn', onclick: () => goStep(cs.step - 1) }, '‹ 戻る') : null;
      const nextBtn = cs.step < 5 ? h('button', { type: 'button', class: 'btn primary', onclick: () => next() }, '次へ：' + COMPOSE_STEPS[cs.step] + ' ›')
        : h('button', { type: 'button', class: 'btn primary', onclick: sendFlow }, 'この内容で送付する');
      setKids(root, 
        pageHead(cs.id ? '照会を作成（下書き）' : '照会を作成', '5つの手順で照会を作り、宛先に送ります。入力内容は自動で控えられます。', null, homeCrumb()),
        stepper(COMPOSE_STEPS, cs.step, { canGo: (n) => n <= cs.maxStep, onClick: (n) => goStep(n), label: '照会作成の手順' }),
        restored && cs.step === 1 ? notice('info', '前回の入力を復元しました', h('div', {}, h('p', {}, '送付していない入力内容を表示しています。'), h('button', { type: 'button', class: 'btn small', onclick: () => { restored = false; state.compose = newCompose(); lsSet(LS_COMPOSE, null); rerender(); } }, '最初からやり直す'))) : null,
        content,
        h('div', { class: 'action-bar' }, backBtn,
          h('span', { class: 'status-text' }, '手順 ' + cs.step + ' / 5'),
          h('span', { class: 'spacer' }),
          cs.step === 5 || cs.id ? h('button', { type: 'button', class: 'btn', onclick: () => saveDraft(true) }, '下書きとして保存') : null,
          nextBtn));
      if (focusSel) { const f = root.querySelector(focusSel); if (f) f.focus(); }
    }
    function goStep(n) {
      if (n > cs.step) { for (let i = cs.step; i < n; i++) { if (!validateStep(i)) { cs.step = i; render(); focusErr(); return; } } }
      cs.step = n; cs.maxStep = Math.max(cs.maxStep, n); persist(); render(); window.scrollTo(0, 0);
      const h1 = root.querySelector('h1'); if (h1) { h1.setAttribute('tabindex', '-1'); h1.focus({ preventScroll: true }); }
    }
    function next() {
      if (!validateStep(cs.step)) { render(); focusErr(); toast('入力が必要な項目があります。赤く表示された箇所を確認してください。', 'error'); return; }
      goStep(cs.step + 1);
    }
    function focusErr() { const e = root.querySelector('[aria-invalid="true"], .field-error:not([hidden])'); if (e) { e.scrollIntoView({ block: 'center' }); if (e.focus) e.focus(); } }
    function clearErrors() { Object.keys(errors).forEach((k) => delete errors[k]); }
    function validateStep(n) {
      clearErrors();
      if (n === 1) {
        if (!cs.title.trim()) errors.title = '件名を入力してください。例：「災害時物資輸送体制に関する調査」';
        if (!cs.body.trim()) errors.body = '照会の本文を入力してください。目的と回答のしかたを書くと、回答者が迷いません。';
      } else if (n === 2) {
        const qs = cs.form.questions;
        if (!qs.length) errors.form = '設問を1つ以上追加してください。下の「設問を追加」から種類を選べます。';
        qs.forEach((q) => {
          if (!String(q.label || '').trim()) errors['q.' + q.id + '.label'] = '設問文を入力してください。';
          if ((q.type === 'single' || q.type === 'multi') && (q.options || []).length < 2) errors['q.' + q.id + '.options'] = '選択肢を2つ以上入力してください（1行に1つ）。';
          if (q.type === 'table') {
            if (!(q.rows || []).length) errors['q.' + q.id + '.rows'] = '行の見出しを1つ以上入力してください。';
            if (!(q.columns || []).length) errors['q.' + q.id + '.columns'] = '列の見出しを1つ以上入力してください。';
          }
          if (q.type === 'number' && q.min != null && q.min !== '' && q.max != null && q.max !== '' && Number(q.min) > Number(q.max)) errors['q.' + q.id + '.max'] = '最大値は最小値以上にしてください。';
        });
      } else if (n === 3) {
        if (!resolveTargets().length) errors.targets = '宛先を1つ以上選んでください。グループか団体にチェックを入れます。';
      } else if (n === 4) {
        if (!cs.deadline) errors.deadline = '回答期限を選んでください。';
        else if (cs.deadline < todayStr()) errors.deadline = '回答期限は今日以降の日付にしてください。';
      }
      return Object.keys(errors).length === 0;
    }
    const errEl = (key) => errors[key] ? h('div', { class: 'field-error', id: 'err-' + key.replace(/\./g, '-') }, errors[key]) : null;
    const inv = (key) => errors[key] ? { 'aria-invalid': 'true', 'aria-describedby': 'err-' + key.replace(/\./g, '-') } : {};

    // ① 内容
    function stepContent() {
      return h('section', { class: 'card' },
        h('h2', {}, '① 照会の内容'),
        h('div', { class: 'field' }, h('label', { for: 'c-title' }, '件名', h('span', { class: 'req' }, '必須')),
          h('p', { class: 'hint' }, '回答者のメールの件名にもなります。何の照会か一目で分かる名前にしてください。'),
          h('input', Object.assign({ type: 'text', id: 'c-title', value: cs.title, oninput: (e) => { cs.title = e.target.value; persist(); } }, inv('title'))), errEl('title')),
        h('div', { class: 'field' }, h('label', { for: 'c-body' }, '本文', h('span', { class: 'req' }, '必須')),
          h('p', { class: 'hint' }, '照会の目的、回答のしかた、問い合わせ先などを書いてください。回答画面の左側に表示されます。'),
          h('textarea', Object.assign({ id: 'c-body', rows: 9, value: cs.body, oninput: (e) => { cs.body = e.target.value; persist(); } }, inv('body'))), errEl('body')),
        h('dl', { class: 'kv' }, h('dt', {}, '差出人'), h('dd', {}, addrLabel(currentAddress()))));
    }

    // ② 回答フォーム
    function nextQid() {
      let mx = 0; cs.form.questions.forEach((q) => { const m = /^q(\d+)$/.exec(q.id); if (m) mx = Math.max(mx, +m[1]); });
      return 'q' + (mx + 1);
    }
    function addQuestion(type) {
      const q = { id: nextQid(), type, label: '', required: false };
      if (type === 'single' || type === 'multi') q.options = ['はい', 'いいえ'];
      if (type === 'number') { q.unit = ''; q.min = 0; q.max = null; }
      if (type === 'table') { q.rows = ['項目1', '項目2']; q.columns = ['列1', '列2']; }
      cs.form.questions.push(q); persist();
      render('#bq-' + q.id + '-label');
      const card = root.querySelector('#bq-' + q.id); if (card) card.scrollIntoView({ block: 'center' });
    }
    function moveQ(i, d) {
      const qs = cs.form.questions; const j = i + d; if (j < 0 || j >= qs.length) return;
      const tmp = qs[i]; qs[i] = qs[j]; qs[j] = tmp;
      // 条件の参照先が後ろに来た場合は条件を外す
      qs.forEach((q, k) => { if (q.show_if) { const dep = qs.findIndex((x) => x.id === q.show_if.q); if (dep < 0 || dep >= k) delete q.show_if; } });
      persist(); render('#bq-' + tmp.id + (d < 0 ? '-up' : '-down'));
      const f = root.querySelector('#bq-' + tmp.id + (d < 0 ? '-up' : '-down'));
      if (f && f.disabled) { const t = root.querySelector('#bq-' + tmp.id + '-label'); if (t) t.focus(); }
    }
    function deleteQ(i) {
      const qs = cs.form.questions;
      const removed = qs.splice(i, 1)[0];
      const backup = clone(qs.map((q) => q.show_if || null));
      qs.forEach((q) => { if (q.show_if && q.show_if.q === removed.id) delete q.show_if; });
      persist(); render();
      toast('問' + (i + 1) + 'を削除しました。', 'info', {
        action: { label: '元に戻す', fn: () => { qs.splice(i, 0, removed); qs.forEach((q, k) => { const b = backup[k < i ? k : k - 1]; if (q !== removed && b) q.show_if = b; }); persist(); render('#bq-' + removed.id + '-label'); } },
        timeout: 8000,
      });
    }
    const lines = (t) => String(t || '').split('\n').map((x) => x.trim()).filter(Boolean);

    function builderCard(q, i) {
      const qs = cs.form.questions;
      const p = 'bq-' + q.id;
      const upd = () => persist();
      const fieldText = (key, label, attrs, hint, ekey) => h('div', { class: 'field' },
        h('label', { for: p + '-' + key }, label), hint ? h('p', { class: 'hint' }, hint) : null,
        h('input', Object.assign({ type: 'text', id: p + '-' + key }, attrs, inv(ekey || ''))), ekey ? errEl(ekey) : null);
      const parts = [];
      parts.push(h('div', { class: 'field' },
        h('label', { for: p + '-label' }, '設問文', h('span', { class: 'req' }, '必須')),
        h('input', Object.assign({ type: 'text', id: p + '-label', value: q.label, placeholder: '例：BCPを策定していますか', oninput: (e) => { q.label = e.target.value; upd(); } }, inv('q.' + q.id + '.label'))),
        errEl('q.' + q.id + '.label')));
      parts.push(h('div', { class: 'field' }, h('label', { class: 'check', for: p + '-req' },
        h('input', { type: 'checkbox', id: p + '-req', checked: !!q.required, onchange: (e) => { q.required = e.target.checked; upd(); } }), '回答を必須にする')));
      if (q.type === 'single' || q.type === 'multi') {
        parts.push(h('div', { class: 'field' },
          h('label', { for: p + '-options' }, '選択肢'), h('p', { class: 'hint' }, '1行に1つずつ書いてください。'),
          h('textarea', Object.assign({ id: p + '-options', rows: Math.max(3, (q.options || []).length + 1), value: (q.options || []).join('\n'), oninput: (e) => { q.options = lines(e.target.value); upd(); }, onchange: () => render() }, inv('q.' + q.id + '.options'))),
          errEl('q.' + q.id + '.options')));
      }
      if (q.type === 'number') {
        parts.push(h('div', { class: 'builder-grid' },
          fieldText('unit', '単位', { value: q.unit || '', placeholder: '例：L、人、件', class: 'input-w-s', oninput: (e) => { q.unit = e.target.value; upd(); } }),
          h('div', {}),
          fieldText('min', '最小値（空欄で制限なし）', { value: q.min == null ? '' : String(q.min), inputmode: 'decimal', class: 'input-w-s', oninput: (e) => { const v = e.target.value.trim(); q.min = v === '' ? null : Number(v); upd(); } }),
          fieldText('max', '最大値（空欄で制限なし）', { value: q.max == null ? '' : String(q.max), inputmode: 'decimal', class: 'input-w-s', oninput: (e) => { const v = e.target.value.trim(); q.max = v === '' ? null : Number(v); upd(); } }, null, 'q.' + q.id + '.max')));
      }
      if (q.type === 'table') {
        parts.push(h('div', { class: 'builder-grid' },
          h('div', { class: 'field' }, h('label', { for: p + '-rows' }, '行の見出し'), h('p', { class: 'hint' }, '1行に1つ。例：トラック、バン'),
            h('textarea', Object.assign({ id: p + '-rows', rows: 4, value: (q.rows || []).join('\n'), oninput: (e) => { q.rows = lines(e.target.value); upd(); } }, inv('q.' + q.id + '.rows'))), errEl('q.' + q.id + '.rows')),
          h('div', { class: 'field' }, h('label', { for: p + '-cols' }, '列の見出し'), h('p', { class: 'hint' }, '1行に1つ。例：保有、うち稼働'),
            h('textarea', Object.assign({ id: p + '-cols', rows: 4, value: (q.columns || []).join('\n'), oninput: (e) => { q.columns = lines(e.target.value); upd(); } }, inv('q.' + q.id + '.columns'))), errEl('q.' + q.id + '.columns'))));
      }
      // 表示する条件
      const condCands = qs.slice(0, i).filter((x) => (x.type === 'single' || x.type === 'multi') && (x.options || []).length);
      if (condCands.length) {
        const cur = q.show_if || null;
        const depQ = cur && condCands.find((x) => x.id === cur.q);
        const selQ = h('select', { id: p + '-cond-q', class: 'input-w-m', onchange: (e) => {
          const v = e.target.value;
          if (!v) delete q.show_if; else { const d = condCands.find((x) => x.id === v); q.show_if = { q: v, equals: (d.options || [])[0] }; }
          upd(); render('#' + p + '-cond-q');
        } }, h('option', { value: '' }, 'いつも表示する'), condCands.map((x) => h('option', { value: x.id, selected: cur && cur.q === x.id }, '問' + (qs.indexOf(x) + 1) + '「' + trunc(x.label || '（設問文なし）', 20) + '」の答えによって表示')));
        parts.push(h('div', { class: 'builder-grid' },
          h('div', { class: 'field' }, h('label', { for: p + '-cond-q' }, '表示する条件'), selQ),
          depQ ? h('div', { class: 'field' }, h('label', { for: p + '-cond-v' }, '次の答えのときだけ表示'),
            h('select', { id: p + '-cond-v', class: 'input-w-m', onchange: (e) => { q.show_if.equals = e.target.value; upd(); } }, (depQ.options || []).map((o) => h('option', { value: o, selected: cur.equals === o }, o)))) : h('div', {})));
      }
      return h('section', { class: 'builder-q', id: p, 'aria-label': '問' + (i + 1) },
        h('div', { class: 'builder-q-head' },
          h('strong', {}, '問' + (i + 1)), h('span', { class: 'type-badge' }, QTYPE_LABEL[q.type] || q.type),
          h('div', { class: 'tools' },
            h('button', { type: 'button', class: 'btn small icon-btn', id: p + '-up', 'aria-label': '問' + (i + 1) + 'を上へ移動', disabled: i === 0, onclick: () => moveQ(i, -1) }, '↑ 上へ'),
            h('button', { type: 'button', class: 'btn small icon-btn', id: p + '-down', 'aria-label': '問' + (i + 1) + 'を下へ移動', disabled: i === qs.length - 1, onclick: () => moveQ(i, 1) }, '↓ 下へ'),
            h('button', { type: 'button', class: 'btn small danger', 'aria-label': '問' + (i + 1) + 'を削除', onclick: () => deleteQ(i) }, '削除'))),
        parts);
    }
    function stepForm() {
      const qs = cs.form.questions;
      return h('section', { class: 'card' },
        h('div', { class: 'q-card-head' }, h('h2', {}, '② 回答フォーム'), h('span', { class: 'muted small' }, '設問 ' + qs.length + ' 問')),
        h('p', { class: 'hint' }, '回答してほしい項目を設問として追加します。種類を選ぶと、入力欄の形が決まります。'),
        errors.form ? h('div', { class: 'form-alert', role: 'alert' }, errors.form) : null,
        qs.map(builderCard),
        h('div', { class: 'add-bar' },
          h('div', { class: 'label', style: 'font-weight:700;margin-bottom:8px' }, '設問を追加'),
          h('div', { class: 'row' }, QTYPES.map((t) => h('button', { type: 'button', class: 'btn small', title: t.desc, onclick: () => addQuestion(t.type) }, '＋ ' + t.label)))),
        qs.length ? h('p', { class: 'hint mt' }, '回答者から見た画面は「⑤ 確認して送付」で確認できます。') : null);
    }

    // ③ 宛先
    function resolveTargets() {
      const orgIds = new Set(cs.org_ids.map(String));
      (groups || []).forEach((g) => { if (cs.group_ids.map(String).indexOf(String(g.id)) >= 0) (g.org_ids || []).forEach((id) => orgIds.add(String(id))); });
      const out = [];
      (dir || []).forEach((o) => {
        if (!orgIds.has(String(o.id))) return;
        const as = o.addresses || [];
        const a = as.find((x) => x.field === cs.field) || as.find((x) => x.field === '代表') || as[0];
        if (a && String(a.id) !== String(state.addressId)) out.push({ org: o, addr: a, fallback: a.field !== cs.field });
      });
      return out;
    }
    function stepTargets() {
      const toggle = (arr, id, on) => { const k = arr.map(String).indexOf(String(id)); if (on && k < 0) arr.push(id); if (!on && k >= 0) arr.splice(k, 1); };
      const resolvedBox = h('div', {});
      const paintResolved = () => {
        const res = resolveTargets();
        const lg = res.filter((x) => x.org.network === 'lgwan').length;
        setKids(resolvedBox, 
          h('h3', {}, '送付先 ', h('span', { style: 'color:var(--c-primary-dark)' }, res.length + '件')),
          res.length ? h('p', { class: 'hint' }, 'うち LGWAN 経由 ' + lg + '件・インターネット経由 ' + (res.length - lg) + '件') : null,
          res.length ? h('ul', { class: 'resolve-list' }, res.map((x) => h('li', {}, h('strong', {}, x.org.name), h('span', {}, x.addr.unit_name), h('span', { class: 'muted small' }, x.addr.email), netBadge(x.org.network), x.fallback ? h('span', { class: 'chip st-unopened', title: '指定した業務分野の窓口がないため代表に届きます' }, '代表へ') : null)))
            : h('p', { class: 'muted' }, 'グループか団体を選ぶと、ここに実際の送付先が表示されます。'));
      };
      const onChange = () => { persist(); paintResolved(); if (errors.targets && resolveTargets().length) { delete errors.targets; const e = root.querySelector('#err-targets'); if (e) e.remove(); } };
      const byKind = {};
      (dir || []).forEach((o) => { (byKind[o.kind || 'その他'] = byKind[o.kind || 'その他'] || []).push(o); });
      paintResolved();
      return h('section', { class: 'card' },
        h('h2', {}, '③ 宛先'),
        h('p', { class: 'hint' }, 'まとめて送るときは「グループ」、個別に送るときは「団体」にチェックを入れます。両方を組み合わせても重複して届くことはありません。'),
        errEl('targets'),
        h('div', { class: 'target-cols mt' },
          h('div', {},
            h('fieldset', { class: 'field' }, h('legend', {}, 'グループ'),
              h('div', { class: 'target-list', style: 'max-height:none' }, (groups || []).map((g) => h('label', { class: 'choice', for: 'g-' + g.id },
                h('input', { type: 'checkbox', id: 'g-' + g.id, checked: cs.group_ids.map(String).indexOf(String(g.id)) >= 0, onchange: (e) => { toggle(cs.group_ids, g.id, e.target.checked); onChange(); } }),
                h('span', {}, g.name, h('span', { class: 'muted small' }, '（' + (g.org_ids || []).length + '団体）')))))),
            h('fieldset', { class: 'field' }, h('legend', {}, '団体'),
              h('div', { class: 'target-list' }, ORG_KINDS.concat(Object.keys(byKind).filter((k) => ORG_KINDS.indexOf(k) < 0)).filter((k) => byKind[k]).map((k) => [
                h('div', { class: 'target-group-title' }, k),
                byKind[k].map((o) => h('label', { class: 'choice', for: 'o-' + o.id },
                  h('input', { type: 'checkbox', id: 'o-' + o.id, checked: cs.org_ids.map(String).indexOf(String(o.id)) >= 0, onchange: (e) => { toggle(cs.org_ids, o.id, e.target.checked); onChange(); } }),
                  h('span', { style: 'flex:1' }, o.name, o.region ? h('span', { class: 'muted small' }, '（' + o.region + '）') : null), netBadge(o.network)))])))),
          h('div', {},
            h('div', { class: 'field' }, h('label', { for: 'c-field' }, '業務分野（どの窓口に届けるか）'),
              h('p', { class: 'hint' }, '各団体の、この分野を担当する業務アドレスに届きます。担当窓口がない団体には「代表」に届きます。'),
              h('select', { id: 'c-field', class: 'input-w-s', onchange: (e) => { cs.field = e.target.value; onChange(); } }, (fields || []).map((f) => h('option', { value: f, selected: f === cs.field }, f)))),
            h('div', { class: 'card', style: 'box-shadow:none;background:#fafbfd' }, resolvedBox))));
    }

    // ④ 期限とリマインド
    function stepDeadline() {
      const flag = (key, label, hint) => h('div', { class: 'field' }, h('label', { class: 'check', for: 'c-' + key },
        h('input', { type: 'checkbox', id: 'c-' + key, checked: !!Number(cs[key]), onchange: (e) => { cs[key] = e.target.checked ? 1 : 0; persist(); } }), label),
        hint ? h('p', { class: 'hint', style: 'margin:2px 0 0 28px' }, hint) : null);
      return h('div', { class: 'stack' },
        h('section', { class: 'card' },
          h('h2', {}, '④ 期限とリマインド'),
          h('div', { class: 'field' }, h('label', { for: 'c-deadline' }, '回答期限', h('span', { class: 'req' }, '必須')),
            h('input', Object.assign({ type: 'date', id: 'c-deadline', class: 'input-w-s', min: todayStr(), value: cs.deadline, onchange: (e) => { cs.deadline = e.target.value; persist(); } }, inv('deadline'))), errEl('deadline')),
          h('fieldset', { class: 'field' }, h('legend', {}, 'リマインドメールを送る日'),
            h('p', { class: 'hint' }, '選んだ日に、自動でお知らせメールを送ります。'),
            h('div', { class: 'choice-list inline' }, REMINDER_CHOICES.map((c) => h('label', { class: 'choice', for: 'rm' + c.v },
              h('input', { type: 'checkbox', id: 'rm' + c.v, checked: cs.reminder_offsets.indexOf(c.v) >= 0, onchange: (e) => {
                const k = cs.reminder_offsets.indexOf(c.v);
                if (e.target.checked && k < 0) cs.reminder_offsets.push(c.v); if (!e.target.checked && k >= 0) cs.reminder_offsets.splice(k, 1);
                cs.reminder_offsets.sort((a, b) => a - b); persist();
              } }), h('span', {}, c.label))))),
          h('fieldset', { class: 'field' }, h('legend', {}, 'リマインドを送る相手'),
            h('div', { class: 'choice-list' }, [['unanswered', 'まだ回答していない宛先'], ['unopened', 'まだ照会を開いていない宛先']].map(([v, l]) => h('label', { class: 'choice', for: 'rt-' + v },
              h('input', { type: 'radio', name: 'rtarget', id: 'rt-' + v, checked: cs.reminder_target === v, onchange: () => { cs.reminder_target = v; persist(); } }), h('span', {}, l)))))),
        h('section', { class: 'card' },
          h('h2', {}, '回答のルール'),
          flag('allow_amend', '回答後の訂正を認める', '期限内であれば、回答者が回答を直して出し直せます。'),
          flag('allow_late', '期限を過ぎた回答も受け付ける', null),
          flag('share_results', '集計結果を回答者にも公開する', null),
          flag('hide_respondents', '集計結果で団体名を伏せる', '回答者に公開する集計では「回答者A、B…」と表示します。')));
    }

    // ⑤ 確認して送付
    function stepConfirm() {
      const res = resolveTargets();
      const lg = res.filter((x) => x.org.network === 'lgwan').length;
      const rem = cs.reminder_offsets.map((v) => (REMINDER_CHOICES.find((c) => c.v === v) || { label: v + '日' }).label.replace(/（.*）/, '')).join('・') || 'なし';
      const rules = [Number(cs.allow_amend) ? '訂正を認める' : '訂正は不可', Number(cs.allow_late) ? '期限後も受付' : '期限後は受け付けない', Number(cs.share_results) ? '集計を回答者に公開' : null, Number(cs.hide_respondents) ? '団体名を伏せる' : null].filter(Boolean).join('・');
      const edit = (n) => h('button', { type: 'button', class: 'btn link small', onclick: () => goStep(n) }, '直す');
      const previewData = {};
      return h('div', { class: 'stack' },
        h('section', { class: 'card' },
          h('h2', {}, '⑤ 内容を確認して送付'),
          h('p', { class: 'hint' }, '送付すると取り消せません。内容を確認してから「この内容で送付する」を押してください。'),
          h('table', { class: 'answer-summary' }, h('tbody', {},
            h('tr', {}, h('th', {}, '差出人'), h('td', {}, addrLabel(currentAddress()))),
            h('tr', {}, h('th', {}, '件名'), h('td', {}, cs.title, ' ', edit(1))),
            h('tr', {}, h('th', {}, '本文'), h('td', {}, h('div', { class: 'inq-body' }, cs.body))),
            h('tr', {}, h('th', {}, '設問'), h('td', {}, cs.form.questions.length + '問 ', edit(2))),
            h('tr', {}, h('th', {}, '宛先'), h('td', {}, res.length + '件（LGWAN ' + lg + '件・インターネット ' + (res.length - lg) + '件）・業務分野「' + cs.field + '」 ', edit(3))),
            h('tr', {}, h('th', {}, '回答期限'), h('td', {}, fmtDate(cs.deadline, true), ' ', edit(4))),
            h('tr', {}, h('th', {}, 'リマインド'), h('td', {}, rem + '（' + (cs.reminder_target === 'unopened' ? '未開封の宛先' : '未回答の宛先') + 'へ）')),
            h('tr', {}, h('th', {}, '回答のルール'), h('td', {}, rules)))),
          h('div', { class: 'row mt' },
            h('button', { type: 'button', class: 'btn', onclick: async () => { const id = await saveDraft(false); if (id) window.open(withAddr('/api/inquiries/' + id + '/inquiry.pdf'), '_blank'); } }, '照会文PDF（内部決裁用）を出力'),
            h('span', { class: 'muted small' }, '下書きとして保存してからPDFを開きます。'))),
        h('section', { class: 'card' },
          h('h2', {}, '回答者から見た画面'),
          h('p', { class: 'hint' }, '回答者にはこのように表示されます。試しに入力して、条件つきの設問の出方も確認できます（入力は保存されません）。'),
          h('div', { class: 'preview-frame mt' }, h('span', { class: 'preview-label' }, 'プレビュー'),
            h('div', { class: 'split' },
              h('div', {}, h('h3', {}, cs.title || '（件名なし）'), h('div', { class: 'inq-body small' }, cs.body)),
              renderForm(cs.form, previewData, {}).el))));
    }

    function payload() {
      return {
        title: cs.title.trim(), body: cs.body, deadline: cs.deadline, form: cs.form,
        allow_late: Number(cs.allow_late) ? 1 : 0, allow_amend: Number(cs.allow_amend) ? 1 : 0,
        share_results: Number(cs.share_results) ? 1 : 0, hide_respondents: Number(cs.hide_respondents) ? 1 : 0,
        reminder_offsets: cs.reminder_offsets, reminder_target: cs.reminder_target,
      };
    }
    async function saveDraft(announce) {
      if (!cs.title.trim()) { cs.step = 1; validateStep(1); render(); focusErr(); toast('下書き保存には件名が必要です。', 'error'); return null; }
      try {
        if (cs.id) await api('PUT', '/api/inquiries/' + cs.id, payload());
        else {
          const res = await api('POST', '/api/inquiries', payload());
          cs.id = res.id; lsSet(LS_COMPOSE, null);
          history.replaceState(null, '', '#/compose/' + cs.id);
        }
        if (announce) toast('下書きを保存しました。ホームの「出した照会」から続きを作成できます。', 'success');
        return cs.id;
      } catch (e) { return null; }
    }
    async function sendFlow() {
      for (let i = 1; i <= 4; i++) { if (!validateStep(i)) { cs.step = i; render(); focusErr(); toast('手順' + i + 'に直してほしい項目があります。', 'error'); return; } }
      const res = resolveTargets();
      const a = currentAddress();
      const lg = res.filter((x) => x.org.network === 'lgwan').length;
      const ok = await openDialog({
        title: '照会を送付します',
        body: h('div', {},
          h('div', { class: 'confirm-who' },
            h('div', { class: 'lead' }, '次の名義で送付します'),
            h('dl', { class: 'kv' }, h('dt', {}, '団体'), h('dd', {}, a.org_name), h('dt', {}, '部署'), h('dd', {}, a.unit_name), h('dt', {}, '業務アドレス'), h('dd', {}, a.email))),
          h('dl', { class: 'kv' },
            h('dt', {}, '件名'), h('dd', {}, cs.title),
            h('dt', {}, '宛先'), h('dd', {}, res.length + '件（LGWAN ' + lg + '件・インターネット ' + (res.length - lg) + '件）'),
            h('dt', {}, '回答期限'), h('dd', {}, fmtDate(cs.deadline, true))),
          h('p', { class: 'mt' }, '送付すると、宛先にお知らせメールが届きます。送付後は取り消せません。')),
        actions: [{
          label: '送付する', kind: 'primary',
          onClick: async () => {
            const id = await saveDraft(false);
            if (!id) return false;
            try {
              const r2 = await api('POST', '/api/inquiries/' + id + '/send', { address_ids: cs.address_ids || [], org_ids: cs.org_ids, group_ids: cs.group_ids, field: cs.field });
              toast((r2 && r2.sent != null ? r2.sent : res.length) + '件の宛先に送付しました。', 'success');
              return true;
            } catch (e) { return false; }
          },
        }],
      }).done;
      if (ok) { const id = cs.id; state.compose = null; lsSet(LS_COMPOSE, null); state.cache = {}; go('#/status/' + id); }
    }

    render();
    return root;
  };

  // ======================================================================
  // 照会の状況
  // ======================================================================
  routes.status = async (args) => {
    if (!currentAddress()) return needAddress();
    const id = args[0];
    const [inq, st] = await Promise.all([api('GET', '/api/inquiries/' + id), api('GET', '/api/inquiries/' + id + '/status')]);
    const form = (inq && inq.form) || { questions: [] };
    const recips = st.recipients || [];
    const ui = state.statusUi && state.statusUi.id === id ? state.statusUi : { id, filter: 'all', selected: new Set() };
    state.statusUi = ui;
    const counts = st.counts || {};
    const overdueN = typeof st.overdue === 'number' ? st.overdue : recips.filter((r) => r.overdue).length;

    const tableBox = h('div', {});
    const remindBtn = h('button', { type: 'button', class: 'btn', onclick: () => remindFlow() });
    const chipsBox = h('div', { class: 'chips', role: 'group', 'aria-label': '状況で絞り込む' });
    function filtered() {
      if (ui.filter === 'all') return recips;
      if (ui.filter === 'overdue') return recips.filter((r) => r.overdue);
      return recips.filter((r) => r.status === ui.filter);
    }
    function paint() {
      const chip = (key, label, n) => h('button', { type: 'button', class: 'chip chip-filter', 'aria-pressed': ui.filter === key ? 'true' : 'false', onclick: () => { ui.filter = key; paint(); } }, label, h('span', { class: 'n' }, n));
      setKids(chipsBox, chip('all', 'すべて', recips.length),
        STATUS_ORDER.filter((k) => counts[k] || recips.some((r) => r.status === k)).map((k) => chip(k, STATUS_LABEL[k], counts[k] != null ? counts[k] : recips.filter((r) => r.status === k).length)),
        overdueN ? chip('overdue', '期限超過', overdueN) : null);
      const rows = filtered();
      const sel = ui.selected;
      const allSel = rows.length > 0 && rows.every((r) => sel.has(String(r.recipient_id)));
      remindBtn.textContent = sel.size ? '選んだ ' + sel.size + ' 件にリマインドを送る' : 'リマインドを送る（宛先を選んでください）';
      remindBtn.disabled = !sel.size;
      setKids(tableBox, rows.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'data' },
        h('caption', { class: 'visually-hidden' }, '宛先ごとの状況'),
        h('thead', {}, h('tr', {},
          h('th', { scope: 'col' }, h('input', { type: 'checkbox', 'aria-label': '表示中の宛先をすべて選ぶ', checked: allSel, onchange: (e) => { rows.forEach((r) => { if (e.target.checked) sel.add(String(r.recipient_id)); else sel.delete(String(r.recipient_id)); }); paint(); } })),
          h('th', { scope: 'col' }, '団体・部署'), h('th', { scope: 'col' }, '状況'), h('th', { scope: 'col' }, '開いた日時'), h('th', { scope: 'col' }, '回答日時'), h('th', { scope: 'col', class: 'num' }, 'リマインド'), h('th', { scope: 'col' }, h('span', { class: 'visually-hidden' }, '操作')))),
        h('tbody', {}, rows.map((r) => {
          const rk = String(r.recipient_id);
          const canView = DONE_STATUSES.indexOf(r.status) >= 0;
          return h('tr', {},
            h('td', {}, h('input', { type: 'checkbox', 'aria-label': r.org + ' ' + (r.unit || '') + ' を選ぶ', checked: sel.has(rk), onchange: (e) => { if (e.target.checked) sel.add(rk); else sel.delete(rk); paint(); } })),
            h('td', {}, h('strong', {}, r.org), h('span', { class: 'sub' }, [r.unit, r.email].filter(Boolean).join('・'))),
            h('td', {}, h('div', { class: 'row', style: 'gap:6px' }, statusChip(r.status), r.overdue ? h('span', { class: 'chip badge-overdue' }, '期限超過') : null)),
            h('td', { class: 'nowrap' }, r.opened_at ? fmtDT(r.opened_at) : h('span', { class: 'muted' }, '—')),
            h('td', { class: 'nowrap' }, r.confirmed_at ? fmtDT(r.confirmed_at) : h('span', { class: 'muted' }, '—')),
            h('td', { class: 'num' }, r.reminders_sent ? r.reminders_sent + '回' : h('span', { class: 'muted' }, '0回')),
            h('td', { class: 'right' }, canView ? h('button', { type: 'button', class: 'btn small', onclick: () => viewAnswerDialog(id, r, form) }, '回答を見る') : null));
        })))) : empty('この状況の宛先はありません', '上の絞り込みで「すべて」を選ぶと、全部の宛先が表示されます。'));
    }
    async function remindFlow() {
      const targets = recips.filter((r) => ui.selected.has(String(r.recipient_id)));
      if (!targets.length) return;
      const note = h('textarea', { id: 'remind-note', rows: 3, placeholder: '例：12月8日が期限です。ご協力をお願いします。' });
      const ok = await openDialog({
        title: 'リマインドを送ります',
        body: h('div', {},
          h('p', {}, '次の ' + targets.length + ' 件に、回答をお願いするメールを送ります。'),
          h('ul', { class: 'resolve-list' }, targets.map((r) => h('li', {}, h('strong', {}, r.org), h('span', {}, r.unit || ''), statusChip(r.status)))),
          h('div', { class: 'field mt' }, h('label', { for: 'remind-note' }, 'ひとこと', h('span', { class: 'opt' }, '任意')), note)),
        actions: [{ label: 'リマインドを送る', kind: 'primary', onClick: async () => {
          try { const res = await api('POST', '/api/inquiries/' + id + '/remind', { recipient_ids: targets.map((r) => r.recipient_id), note: note.value.trim() }); toast((res && res.sent != null ? res.sent : targets.length) + '件にリマインドを送りました。', 'success'); return true; } catch (e) { return false; }
        } }],
      }).done;
      if (ok) { ui.selected.clear(); rerender(true); }
    }
    paint();

    const tl = (st.timeline || inq.timeline || []).map((p) => ({ x: p.date, value: p.cumulative }));
    const total = st.total || recips.length;
    return h('div', {},
      pageHead(inq.title || '照会の状況', '期限 ' + fmtDate(inq.deadline, true) + (inq.sent_at ? '　送付 ' + fmtDT(inq.sent_at) : ''),
        [h('a', { class: 'btn', href: withAddr('/api/inquiries/' + id + '/inquiry.pdf'), target: '_blank', rel: 'noopener' }, '照会文PDF'),
          h('a', { class: 'btn primary', href: '#/aggregate/' + id }, '集計を見る')], homeCrumb()),
      h('section', { class: 'card', 'aria-labelledby': 'rate-h' },
        h('h2', { id: 'rate-h', class: 'visually-hidden' }, '回答率'),
        h('div', { class: 'rate-head' },
          h('span', { class: 'rate-big' }, pct(st.rate) + '%'),
          h('span', { class: 'rate-text' }, total + '団体中 ' + (st.answered || 0) + '団体 回答済'),
          overdueN ? h('span', { class: 'chip badge-overdue' }, '期限超過 ' + overdueN + '件') : null),
        progressBar(st.rate, true, '回答率 ' + pct(st.rate) + '%'),
        h('p', { class: 'hint mt', style: 'margin-bottom:0' }, (st.answered || 0) < total ? '回答はまだ集まっている途中です（速報値）。' : 'すべての宛先から回答が集まりました。')),
      h('div', { class: 'section-title' }, h('h2', {}, '宛先ごとの状況'), remindBtn),
      h('div', { style: 'margin-bottom:12px' }, chipsBox),
      tableBox,
      h('section', { class: 'card mt-l', 'aria-labelledby': 'tl-h' },
        h('h2', { id: 'tl-h' }, '回答数の推移'),
        lineChart(tl, { width: 860, yMax: Math.max(1, total), yLabel: '（団体）', target: total, targetLabel: '宛先数 ' + total, ariaLabel: '回答数の推移の折れ線グラフ。' + tl.map((p) => fmtDate(p.x) + ' ' + p.value + '団体').join('、') })),
      senderQaCard(id, inq));
  };

  function senderQaCard(id, inq) {
    const msgs = inq.messages || [];
    const qa = inq.public_qa || [];
    const ta = h('textarea', { id: 'qa-body', rows: 3, placeholder: '例：問3の備蓄水量には、ペットボトルの在庫も含めてください。' });
    const pub = h('input', { type: 'checkbox', id: 'qa-public', checked: true });
    const err = h('div', { class: 'field-error', id: 'qa-err', hidden: true });
    const post = async () => {
      if (!ta.value.trim()) { err.hidden = false; err.textContent = '内容を入力してください。'; ta.focus(); return; }
      try { await api('POST', '/api/inquiries/' + id + '/qa', { body: ta.value.trim(), public: pub.checked }); toast('お知らせを掲載しました。', 'success'); rerender(true); } catch (e) { /* toast 済み */ }
    };
    const reply = async (m) => {
      const rta = h('textarea', { id: 'reply-body', rows: 4 });
      const rpub = h('input', { type: 'checkbox', id: 'reply-public' });
      const ok = await openDialog({
        title: '質問に答える',
        body: h('div', {}, h('p', { class: 'qa-q' }, 'Q. ' + (m.body || '')),
          h('div', { class: 'field' }, h('label', { for: 'reply-body' }, '回答'), rta),
          h('label', { class: 'check', for: 'reply-public' }, rpub, '回答者全員に Q&A として公開する')),
        actions: [{ label: '送る', kind: 'primary', onClick: async () => {
          if (!rta.value.trim()) { rta.focus(); return false; }
          try { await api('POST', '/api/inquiries/' + id + '/qa', { body: rta.value.trim(), recipient_id: m.recipient_id, public: rpub.checked }); return true; } catch (e) { return false; }
        } }],
      }).done;
      if (ok) { toast('回答を送りました。', 'success'); rerender(true); }
    };
    return h('section', { class: 'card mt', 'aria-labelledby': 'sqa-h' },
      h('h2', { id: 'sqa-h' }, '質問と回答'),
      msgs.length ? h('div', {}, msgs.map((m) => h('div', { class: 'qa-item' },
        h('div', { class: 'qa-q' }, m.body), h('div', { class: 'qa-meta' }, [m.from_label || m.from || m.org, fmtDT(m.created_at)].filter(Boolean).join('・')),
        m.recipient_id && !m.from_me && String(m.from_address_id) !== String(state.addressId) ? h('button', { type: 'button', class: 'btn small mt', onclick: () => reply(m) }, '答える') : null))) : null,
      qa.length ? h('div', { class: 'mt' }, h('h3', { class: 'small muted' }, '公開中のQ&A'), qa.map(qaItem)) : null,
      !msgs.length && !qa.length ? h('p', { class: 'muted' }, '回答者からの質問はまだありません。') : null,
      h('details', { class: 'mt' }, h('summary', { class: 'btn link' }, '回答者全員へのお知らせ（Q&A）を掲載する'),
        h('div', { class: 'mt' },
          h('div', { class: 'field' }, h('label', { for: 'qa-body' }, '内容'), ta, err),
          h('div', { class: 'field' }, h('label', { class: 'check', for: 'qa-public' }, pub, '回答画面に公開する')),
          h('button', { type: 'button', class: 'btn', onclick: post }, '掲載する'))));
  }

  async function viewAnswerDialog(iid, r, form) {
    let res;
    try { res = await api('GET', '/api/inquiries/' + iid + '/answers/' + r.recipient_id); } catch (e) { return; }
    const vers = (res && (res.versions || res.answers)) || [];
    const f = (res && res.form) || form;
    const latest = res && (res.latest || res.answer) || vers[vers.length - 1] || res || {};
    const box = h('div', {});
    const show = (v) => {
      const data = v && (v.data != null ? (typeof v.data === 'string' ? JSON.parse(v.data) : v.data) : v.answer) || {};
      setKids(box, 
        h('p', { class: 'muted small' }, (v && v.version ? '第' + v.version + '版・' : '') + (v && v.confirmed_at ? fmtDT(v.confirmed_at) + ' 回答' : '')
          + (v && v.approval_match === 1 || v && v.approval_match === true ? '・決裁した版と同じ内容' : v && (v.approval_match === 0 || v.approval_match === false) ? '・決裁後に変更あり' : '')),
        renderAnswerSummary(f, data));
    };
    const verSel = vers.length > 1 ? h('div', { class: 'field' }, h('label', { for: 'ver-sel' }, '表示する版'),
      h('select', { id: 'ver-sel', class: 'input-w-s', onchange: (e) => show(vers.find((v) => String(v.version) === e.target.value)) },
        vers.slice().reverse().map((v) => h('option', { value: String(v.version) }, '第' + v.version + '版（' + fmtDT(v.confirmed_at) + '）')))) : null;
    show(latest);
    openDialog({ title: r.org + ' ' + (r.unit || '') + ' の回答', wide: true, body: h('div', {}, verSel, box), cancelText: '閉じる' });
  }

  // ======================================================================
  // 集計
  // ======================================================================
  routes.aggregate = async (args) => {
    if (!currentAddress()) return needAddress();
    const id = args[0];
    const ui = state.aggUi && state.aggUi.id === id ? state.aggUi : { id, kind: '', region: '' };
    state.aggUi = ui;
    const qs = () => '?kind=' + encodeURIComponent(ui.kind) + '&region=' + encodeURIComponent(ui.region);
    const [inq, agg, dir] = await Promise.all([
      api('GET', '/api/inquiries/' + id), api('GET', '/api/inquiries/' + id + '/aggregate' + qs()),
      cached('directory', '/api/directory').catch(() => []),
    ]);
    const regions = Array.from(new Set((dir || []).map((o) => o.region).filter(Boolean)));
    const kinds = ORG_KINDS.concat(Array.from(new Set((dir || []).map((o) => o.kind).filter((k) => k && ORG_KINDS.indexOf(k) < 0))));
    const filtered = ui.kind || ui.region;
    const exp = (p) => withAddr('/api/inquiries/' + id + '/' + p + qs());
    const qList = agg.questions || [];
    const formQs = (inq.form && inq.form.questions) || [];
    const qNum = (qid) => { const k = formQs.findIndex((x) => x.id === qid); return k >= 0 ? '問' + (k + 1) : ''; };

    function qCard(q) {
      let bodyEl;
      const lbl = (qNum(q.id) ? qNum(q.id) + ' ' : '') + q.label;
      if (q.type === 'choice') {
        const n = q.n || 0;
        const items = (q.counts || []).map((c) => ({ label: c.option, value: c.count, text: c.count + '件' + (n ? '（' + Math.round(c.count / n * 100) + '%）' : '') }));
        bodyEl = h('div', {}, h('p', { class: 'hint' }, '回答 ' + n + '件' + (q.multi ? '（複数選択のため合計は回答数を超えることがあります）' : '')),
          items.length ? hbarChart(items, { ariaLabel: lbl + ' の集計。' + items.map((i) => i.label + ' ' + i.text).join('、'), max: Math.max(n, Math.max.apply(null, items.map((i) => i.value).concat([1]))), integer: true, width: 860, axisUnit: '件' }) : h('p', { class: 'muted' }, '回答がありません。'));
      } else if (q.type === 'number') {
        const u = q.unit || '';
        const tile = (k, v) => h('div', { class: 'stat-tile' }, h('div', { class: 'k' }, k), h('div', { class: 'v' }, v));
        const by = (q.by_org || []).filter((b) => b.value != null);
        const short = by.every((b) => String(b.org).length <= 8) && by.length <= 8;
        const items = by.map((b) => ({ label: b.org, value: b.value }));
        bodyEl = h('div', {},
          h('div', { class: 'stat-tiles' }, tile('回答数', (q.n || 0) + '件'), tile('合計', fmtNum(q.sum) + u), tile('平均', fmtNum(q.avg) + u), tile('中央値', fmtNum(q.median) + u), tile('最小', fmtNum(q.min) + u), tile('最大', fmtNum(q.max) + u)),
          items.length ? h('div', {}, h('h3', { class: 'small muted' }, '団体別'),
            short ? barChart(items, { unit: u, width: 860, ariaLabel: lbl + ' の団体別の値。' + items.map((i) => i.label + ' ' + fmtNum(i.value) + u).join('、') })
              : hbarChart(items, { unit: u, width: 860, ariaLabel: lbl + ' の団体別の値。' + items.map((i) => i.label + ' ' + fmtNum(i.value) + u).join('、') })) : null);
      } else if (q.type === 'table') {
        const rows = q.rows || [], cols = q.columns || [], tot = q.totals || [];
        bodyEl = h('div', {},
          h('div', { class: 'table-wrap' }, h('table', { class: 'data' },
            h('caption', { class: 'visually-hidden' }, lbl + ' の合計'),
            h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, '合計'), cols.map((c) => h('th', { scope: 'col', class: 'num' }, c)))),
            h('tbody', {}, rows.map((r, ri) => h('tr', {}, h('th', { scope: 'row' }, r), cols.map((c, ci) => h('td', { class: 'num' }, fmtNum(tot[ri] && tot[ri][ci]))))))) ),
          (q.by_org || []).length ? h('details', { class: 'mt' }, h('summary', { class: 'btn link' }, '団体別の内訳を表示（' + q.by_org.length + '団体）'),
            h('div', { class: 'table-wrap mt' }, h('table', { class: 'data' },
              h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, '団体'), rows.map((r) => cols.map((c) => h('th', { scope: 'col', class: 'num' }, r + '・' + c))))),
              h('tbody', {}, q.by_org.map((b) => h('tr', {}, h('th', { scope: 'row' }, b.org), rows.map((r, ri) => cols.map((c, ci) => h('td', { class: 'num' }, fmtNum(b.values && b.values[ri] && b.values[ri][ci])))))))))) : null);
      } else {
        const items = q.items || [];
        bodyEl = items.length ? h('ul', { class: 'text-list' }, items.map((it) => h('li', {}, h('div', { class: 'org' }, it.org), h('div', { class: 'val' }, Array.isArray(it.value) ? it.value.join('、') : (it.value == null ? '' : (/^\d{4}-\d{2}-\d{2}$/.test(String(it.value)) ? fmtDate(it.value, true) : String(it.value)))))))
          : h('p', { class: 'muted' }, '回答がありません。');
      }
      return h('section', { class: 'card', 'aria-label': lbl },
        h('div', { class: 'q-card-head' }, h('h2', {}, lbl), q.type === 'list' ? h('span', { class: 'muted small' }, (q.items || []).length + '件') : null), bodyEl);
    }
    const kindSel = h('select', { id: 'f-kind', onchange: (e) => { ui.kind = e.target.value; rerender(true); } }, h('option', { value: '' }, 'すべて'), kinds.map((k) => h('option', { value: k, selected: ui.kind === k }, k)));
    const regionSel = h('select', { id: 'f-region', onchange: (e) => { ui.region = e.target.value; rerender(true); } }, h('option', { value: '' }, 'すべて'), regions.map((k) => h('option', { value: k, selected: ui.region === k }, k)));
    return h('div', {},
      pageHead(inq.title || '集計', '集計　' + (agg.as_of ? agg.as_of + ' 時点' : ''),
        h('div', { class: 'export-links' },
          h('a', { class: 'btn', href: exp('export.csv'), download: '' }, 'CSV'),
          h('a', { class: 'btn', href: exp('report.pdf'), target: '_blank', rel: 'noopener' }, 'PDFレポート'),
          h('a', { class: 'btn primary', href: exp('export.xlsx'), download: '' }, 'Excelで出力')),
        h('span', {}, h('a', { href: '#/home' }, '‹ ホーム'), '　', h('a', { href: '#/status/' + id }, '‹ 照会の状況'))),
      h('section', { class: 'card' },
        h('div', { class: 'filter-bar' },
          h('div', { class: 'field' }, h('label', { for: 'f-kind' }, '団体の種類'), kindSel),
          h('div', { class: 'field' }, h('label', { for: 'f-region' }, '地域'), regionSel),
          filtered ? h('button', { type: 'button', class: 'btn', onclick: () => { ui.kind = ''; ui.region = ''; rerender(true); } }, '絞り込みを解除') : null,
          h('div', { class: 'spacer' }),
          h('div', { style: 'min-width:260px' },
            h('div', { class: 'rate-head', style: 'margin-bottom:6px' }, h('span', { class: 'rate-text' }, (agg.total || 0) + '団体中 ' + (agg.answered || 0) + '団体 回答済（' + pct(agg.rate) + '%）')),
            progressBar(agg.rate, false))),
        h('p', { class: 'hint mt', style: 'margin-bottom:0' }, (agg.answered || 0) < (agg.total || 0) ? '※ 回答が集まっている途中の速報値です。' : '※ すべての宛先の回答を集計しています。', filtered ? '　絞り込み中：' + [ui.kind, ui.region].filter(Boolean).join('・') : '')),
      (agg.answered || 0) === 0 ? h('div', { class: 'mt' }, empty('まだ集計できる回答がありません', filtered ? '絞り込みの条件を変えるか、解除してください。' : '回答が届くと、ここに設問ごとの集計が表示されます。')) : null,
      h('div', { class: 'stack mt' }, (agg.answered || 0) > 0 ? qList.map(qCard) : null));
  };

  // ======================================================================
  // 管理
  // ======================================================================
  routes.admin = async () => {
    const me = state.me;
    if (!me.user || me.user.role !== 'org_admin') {
      return h('div', {}, pageHead('管理'), notice('info', 'この画面は組織管理者が使います', h('p', {}, '業務アドレスの追加や担当者の変更が必要な場合は、組織の管理者に依頼してください。')));
    }
    const [addrs, users, audit] = await Promise.all([
      api('GET', '/api/admin/addresses'), api('GET', '/api/admin/users'), api('GET', '/api/audit').catch(() => []),
    ]);
    const fields = await cached('fields', '/api/fields').catch(() => ['代表', '防災', '統計', '物流', '環境']);
    const org = me.org || {};
    const domain = org.domain || '';
    const userName = (uidv) => { const u = (users || []).find((x) => String(x.id) === String(uidv)); return u ? u.name : String(uidv); };
    const membersOf = (a) => a.members ? a.members.map((m) => (typeof m === 'object' ? m : { id: m, name: userName(m) })) : (a.member_ids || []).map((m) => ({ id: m, name: userName(m) }));

    async function editMembers(a) {
      const cur = membersOf(a).map((m) => String(m.id));
      const ok = await openDialog({
        title: a.unit_name + ' の担当者',
        body: h('fieldset', {}, h('legend', {}, '担当者（このアドレス宛の照会を見て回答できる人）'),
          (users || []).map((u) => h('label', { class: 'choice', for: 'm-' + u.id }, h('input', { type: 'checkbox', id: 'm-' + u.id, value: String(u.id), checked: cur.indexOf(String(u.id)) >= 0 }), h('span', {}, u.name, ' ', h('span', { class: 'muted small' }, u.email || ''))))),
        actions: [{ label: '保存する', kind: 'primary', onClick: async ({ body }) => {
          const ids = Array.from(body.querySelectorAll('input:checked')).map((x) => Number(x.value) || x.value);
          try { await api('PUT', '/api/admin/addresses/' + a.id, { unit_name: a.unit_name, email: a.email, label: a.label, field: a.field, member_ids: ids }); return true; } catch (e) { return false; }
        } }],
      }).done;
      if (ok) { toast('担当者を更新しました。', 'success'); state.cache = {}; await loadMe(); rerender(true); }
    }
    async function deactivate(a) {
      const ok = await openDialog({
        title: '業務アドレスを無効にします',
        body: h('div', {}, h('div', { class: 'confirm-who' }, h('dl', { class: 'kv' }, h('dt', {}, '部署'), h('dd', {}, a.unit_name), h('dt', {}, '業務アドレス'), h('dd', {}, a.email))),
          h('p', {}, '無効にすると、このアドレスには新しい照会が届かなくなります。届いている照会は、担当者が引き続き閲覧できます。')),
        actions: [{ label: '無効にする', kind: 'danger-solid', onClick: async () => { try { await api('DELETE', '/api/admin/addresses/' + a.id); return true; } catch (e) { return false; } } }],
      }).done;
      if (ok) { toast('無効にしました。', 'success'); state.cache = {}; rerender(true); }
    }

    // 追加フォーム
    const f = { unit_name: '', label: '', email: '', field: fields[1] || fields[0] || '代表', member_ids: [] };
    const formErr = h('div', {});
    const fe = {};
    const mkErr = (k) => { fe[k] = h('div', { class: 'field-error', id: 'ae-' + k, hidden: true }); return fe[k]; };
    const setFe = (k, msg) => {
      const el = fe[k]; if (!el) return;
      el.hidden = !msg; el.textContent = msg || '';
      const inp = $('#a-' + k); if (inp) { if (msg) { inp.setAttribute('aria-invalid', 'true'); inp.setAttribute('aria-describedby', 'ae-' + k + ' a-' + k + '-hint'); } else inp.removeAttribute('aria-invalid'); }
    };
    const addForm = h('form', { class: 'card', novalidate: true, 'aria-labelledby': 'add-h', onsubmit: async (e) => {
      e.preventDefault();
      ['unit_name', 'email'].forEach((k) => setFe(k, null)); setKids(formErr);
      let bad = false;
      if (!f.unit_name.trim()) { setFe('unit_name', '部署名を入力してください。例：防災危機管理課'); bad = true; }
      const em = f.email.trim();
      if (!em) { setFe('email', 'メールアドレスを入力してください。'); bad = true; }
      else if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(em)) { setFe('email', 'メールアドレスの形が正しくありません。例：bousai@' + (domain || 'example.jp')); bad = true; }
      if (bad) { const x = addForm.querySelector('[aria-invalid="true"]'); if (x) x.focus(); return; }
      try {
        await api('POST', '/api/admin/addresses', { unit_name: f.unit_name.trim(), email: em, label: f.label.trim(), field: f.field, member_ids: f.member_ids }, { quiet: true });
        toast('業務アドレスを追加しました。確認メールを送りました。', 'success');
        state.cache = {}; await loadMe(); rerender(true);
      } catch (err) {
        if (err.status === 401) return;
        const msg = err.message || '追加できませんでした。';
        if (/メール|アドレス|ドメイン|mail|domain/i.test(msg)) {
          setFe('email', msg + (domain && msg.indexOf(domain) < 0 ? '「@' + domain + '」で終わる、団体のアドレスを入力してください。' : ''));
          $('#a-email').focus();
        } else setKids(formErr, h('div', { class: 'form-alert', role: 'alert' }, msg));
      }
    } },
      h('h2', { id: 'add-h' }, '業務アドレスを追加'),
      formErr,
      h('div', { class: 'builder-grid' },
        h('div', { class: 'field' }, h('label', { for: 'a-unit_name' }, '部署名', h('span', { class: 'req' }, '必須')), h('p', { class: 'hint', id: 'a-unit_name-hint' }, '例：防災危機管理課'),
          h('input', { type: 'text', id: 'a-unit_name', oninput: (e) => { f.unit_name = e.target.value; } }), mkErr('unit_name')),
        h('div', { class: 'field' }, h('label', { for: 'a-label' }, '表示名', h('span', { class: 'opt' }, '任意')), h('p', { class: 'hint' }, '例：防災担当窓口'),
          h('input', { type: 'text', id: 'a-label', oninput: (e) => { f.label = e.target.value; } })),
        h('div', { class: 'field' }, h('label', { for: 'a-email' }, 'メールアドレス', h('span', { class: 'req' }, '必須')),
          h('p', { class: 'hint', id: 'a-email-hint' }, domain ? '「@' + domain + '」で終わる団体のアドレスのみ登録できます。個人のフリーメールは使えません。' : '団体のドメインのアドレスのみ登録できます。'),
          h('input', { type: 'email', id: 'a-email', 'aria-describedby': 'a-email-hint', placeholder: domain ? 'bousai@' + domain : '', oninput: (e) => { f.email = e.target.value; } }), mkErr('email')),
        h('div', { class: 'field' }, h('label', { for: 'a-field' }, '業務分野'), h('p', { class: 'hint' }, 'この分野の照会がこのアドレスに届きます。'),
          h('select', { id: 'a-field', onchange: (e) => { f.field = e.target.value; } }, fields.map((x) => h('option', { value: x, selected: x === f.field }, x))))),
      h('fieldset', { class: 'field' }, h('legend', {}, '担当者'),
        h('div', { class: 'choice-list inline' }, (users || []).map((u) => h('label', { class: 'choice', for: 'au-' + u.id },
          h('input', { type: 'checkbox', id: 'au-' + u.id, onchange: (e) => { const k = f.member_ids.indexOf(u.id); if (e.target.checked && k < 0) f.member_ids.push(u.id); if (!e.target.checked && k >= 0) f.member_ids.splice(k, 1); } }), h('span', {}, u.name))))),
      h('div', { class: 'row end' }, h('button', { type: 'submit', class: 'btn primary' }, '業務アドレスを追加する')));

    const auditRows = (audit || []).slice(0, 100);
    return h('div', {},
      pageHead('管理', (org.name || '') + (domain ? '（ドメイン：' + domain + '）' : '') + 'の業務アドレスと操作の記録'),
      h('div', { class: 'section-title', style: 'margin-top:0' }, h('h2', {}, '業務アドレス', h('span', { class: 'muted small' }, '　' + (addrs || []).length + '件'))),
      (addrs || []).length ? h('div', { class: 'table-wrap' }, h('table', { class: 'data' },
        h('caption', { class: 'visually-hidden' }, '業務アドレスの一覧'),
        h('thead', {}, h('tr', {}, ['部署・表示名', 'メールアドレス', '業務分野', '担当者', '状態', ''].map((t) => h('th', { scope: 'col' }, t)))),
        h('tbody', {}, (addrs || []).map((a) => {
          const active = a.active == null || Number(a.active) === 1;
          return h('tr', { class: active ? '' : 'inactive' },
            h('td', {}, h('strong', {}, a.unit_name), a.label ? h('span', { class: 'sub' }, a.label) : null),
            h('td', {}, a.email),
            h('td', {}, a.field || '—'),
            h('td', {}, membersOf(a).map((m) => m.name).join('、') || h('span', { class: 'muted' }, '未設定')),
            h('td', {}, active ? (a.verified_at ? h('span', { class: 'chip st-answered' }, '確認済') : h('span', { class: 'chip badge-soon' }, '確認待ち')) : h('span', { class: 'chip st-unopened' }, '無効')),
            h('td', { class: 'right nowrap' }, active ? [h('button', { type: 'button', class: 'btn small', onclick: () => editMembers(a) }, '担当者を変更'), ' ', h('button', { type: 'button', class: 'btn small danger', onclick: () => deactivate(a) }, '無効にする')] : null));
        })))) : empty('業務アドレスがありません', '下のフォームから追加してください。'),
      h('div', { class: 'mt-l' }, addForm),
      h('div', { class: 'section-title' }, h('h2', {}, '操作の記録'), h('span', { class: 'muted small' }, '新しい順・最大100件')),
      auditRows.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'data' },
        h('caption', { class: 'visually-hidden' }, '操作の記録'),
        h('thead', {}, h('tr', {}, ['日時', '操作した人', '業務アドレス', '操作', '対象'].map((t) => h('th', { scope: 'col' }, t)))),
        h('tbody', {}, auditRows.map((x) => h('tr', {},
          h('td', { class: 'nowrap' }, fmtDT(x.at)),
          h('td', {}, x.user_name || x.user || (x.user_id != null ? userName(x.user_id) : '—')),
          h('td', {}, x.address_email || x.address || (x.address_id != null ? String(x.address_id) : '—')),
          h('td', {}, x.action_label || AUDIT_LABEL[x.action] || x.action),
          h('td', {}, fmtTarget(x.target))))))) : empty('記録はまだありません', '照会の送付や回答などの操作がここに記録されます。'));
  };

  function fmtTarget(t) {
    if (!t) return '—';
    const m = /^(inquiry|recipient|address|user):(\d+)$/.exec(String(t));
    if (!m) return String(t);
    return { inquiry: '照会 #', recipient: '宛先 #', address: '業務アドレス #', user: '利用者 #' }[m[1]] + m[2];
  }

  // ======================================================================
  // 送信メール（デモ）
  // ======================================================================
  routes.outbox = async () => {
    const mails = await api('GET', '/api/outbox');
    const ui = state.outboxUi || (state.outboxUi = { net: 'all', date: todayStr() });
    const dateInp = h('input', { type: 'date', id: 'rm-date', class: 'input-w-s', value: ui.date, onchange: (e) => { ui.date = e.target.value; } });
    const result = h('div', { 'aria-live': 'polite' });
    const run = async (btn) => {
      if (!dateInp.value) { toast('日付を選んでください。', 'error'); dateInp.focus(); return; }
      btn.disabled = true;
      try {
        const res = await api('POST', '/api/dev/run-reminders', { date: dateInp.value });
        const n = res && res.sent != null ? res.sent : 0;
        toast(n ? n + '件のリマインドを送りました。' : '送るべきリマインドはありませんでした。', 'success');
        state.outboxResult = { date: dateInp.value, n };
        rerender(true);
      } catch (e) { btn.disabled = false; }
    };
    if (state.outboxResult) {
      const r0 = state.outboxResult; state.outboxResult = null;
      result.appendChild(notice(r0.n ? 'success' : 'info', fmtDate(r0.date, true) + ' を今日とみなして実行しました', h('p', {}, r0.n ? r0.n + '件のリマインドを送りました。下の一覧の先頭に表示されています。' : '条件に当てはまる宛先はありませんでした（すでに送信済みの場合も送りません）。')));
    }
    const list = (mails || []).filter((m) => ui.net === 'all' || m.network === ui.net);
    const chip = (key, label, n) => h('button', { type: 'button', class: 'chip chip-filter', 'aria-pressed': ui.net === key ? 'true' : 'false', onclick: () => { ui.net = key; rerender(true); } }, label, h('span', { class: 'n' }, n));
    const runBtn = h('button', { type: 'button', class: 'btn primary' }, 'リマインドを実行');
    runBtn.addEventListener('click', () => run(runBtn));
    return h('div', {},
      pageHead('送信メール（デモ）', 'このプロトタイプでは実際にはメールを送らず、送ったはずのメールをここに表示します。'),
      h('section', { class: 'card', 'aria-labelledby': 'rm-h' },
        h('h2', { id: 'rm-h' }, 'リマインドを今すぐ実行'),
        h('p', { class: 'hint' }, '指定した日を「今日」とみなして、期限前後のリマインドメールを送ります。日付を進めて、自動リマインドの動きを確かめられます。'),
        h('div', { class: 'row', style: 'align-items:flex-end' },
          h('div', { class: 'field', style: 'margin:0' }, h('label', { for: 'rm-date' }, '今日とみなす日'), dateInp), runBtn),
        h('div', { class: 'mt' }, result)),
      h('div', { class: 'section-title' }, h('h2', {}, '送信したメール', h('span', { class: 'muted small' }, '　新しい順')),
        h('div', { class: 'chips', role: 'group', 'aria-label': '経路で絞り込む' },
          chip('all', 'すべて', (mails || []).length), chip('lgwan', 'LGWAN', (mails || []).filter((m) => m.network === 'lgwan').length), chip('internet', 'インターネット', (mails || []).filter((m) => m.network !== 'lgwan').length))),
      list.length ? h('div', {}, list.map((m) => h('details', { class: 'mail' },
        h('summary', {},
          h('div', { class: 'm-badges' }, netBadge(m.network === 'lgwan' ? 'lgwan' : 'internet'), h('span', { class: 'chip st-unopened' }, MAIL_KIND[m.kind] || m.kind || 'メール')),
          h('div', { class: 'm-subj' }, m.subject),
          h('div', { class: 'm-at' }, fmtDT(m.created_at)),
          h('div', { class: 'm-to' }, '宛先：' + m.to_email)),
        h('pre', { class: 'm-body' }, m.body || '（本文なし）'))))
        : empty('送信メールはありません', '照会を送付したり、リマインドを実行したりすると、ここに表示されます。'));
  };

  // ======================================================================
  // 起動
  // ======================================================================
  window.addEventListener('hashchange', router);
  window.addEventListener('beforeunload', () => { if (state.beforeLeave) { try { state.beforeLeave(); } catch (e) { /* noop */ } } });
  if (!location.hash) history.replaceState(null, '', '#/home');
  router();
})();
