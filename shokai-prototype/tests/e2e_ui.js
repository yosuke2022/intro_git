// 画面の E2E 確認（Playwright / Chromium）
//
// 前提: サーバがシード直後の状態で起動していること（python3 server.py --reset）。
//   BASE  … サーバの URL（既定 http://localhost:8000）
//   SHOTS … 指定するとスクリーンショットをこのディレクトリに保存
// 実行: BASE=http://localhost:8000 node tests/e2e_ui.js
//
// 筋書き:
//  1. 山本 大輔（やまびこ村 代表）でログイン → 決裁中の照会を開く
//     → ステッパーが「③ 組織として回答」・主ボタンが「組織として回答する」1つ
//     → 確認ダイアログで「回答する」→「回答済み」表示
//  2. 佐藤 花子（みどり県 防災危機管理課）でログイン → 状況画面で回答数が 3→4 に増えている
//  ブラウザのコンソールエラー・ページ例外が1件でもあれば失敗。
'use strict';
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const BASE = (process.env.BASE || 'http://localhost:8000').replace(/\/$/, '');
const SHOTS = process.env.SHOTS || '';
const INQUIRY_TITLE = '災害時物資輸送体制に関する調査';
const YAMABIKO_ADDR = '9';

const consoleErrors = [];
let step = 0;

function assert(cond, msg) {
  if (!cond) throw new Error('検証失敗: ' + msg);
  console.log('  ok - ' + msg);
}

async function shot(page, name) {
  if (!SHOTS) return;
  fs.mkdirSync(SHOTS, { recursive: true });
  const file = path.join(SHOTS, String(++step).padStart(2, '0') + '-' + name + '.png');
  await page.screenshot({ path: file, fullPage: true });
  console.log('  screenshot: ' + file);
}

async function loginAs(page, name) {
  // #/login はログイン前に /api/me を呼ばない（401 のコンソールエラーを出さない）
  await page.goto(BASE + '/#/login');
  const btn = page.locator('button.user-btn', { has: page.locator('.u-name', { hasText: name }) });
  await btn.waitFor();
  await btn.click();
  await page.waitForURL(/#\/home$/);
  await page.locator('.hero h1').waitFor();
  assert((await page.locator('.who-name').innerText()).includes(name), name + ' としてログインした');
}

async function logout(page) {
  await page.getByRole('button', { name: 'ログアウト' }).click();
  await page.locator('button.user-btn').first().waitFor();
}

(async () => {
  const browser = await chromium.launch();
  const context = await browser.newContext({ locale: 'ja-JP', viewport: { width: 1280, height: 900 } });
  const page = await context.newPage();
  page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push('console: ' + m.text()); });
  page.on('pageerror', (e) => consoleErrors.push('pageerror: ' + e.message));

  try {
    // ---------- 1. 回答側：山本 大輔 ----------
    console.log('1. 回答側（山本 大輔 / やまびこ村）');
    await loginAs(page, '山本 大輔');
    const sw = page.locator('#addr-switch');
    if ((await sw.inputValue()) !== YAMABIKO_ADDR) {
      await sw.selectOption(YAMABIKO_ADDR);
      await page.waitForURL(/#\/home$/);
    }
    assert((await sw.inputValue()) === YAMABIKO_ADDR, '業務アドレスが やまびこ村 代表（' + YAMABIKO_ADDR + '）');
    await shot(page, 'yamamoto-home');

    const item = page.locator('a.item', { hasText: INQUIRY_TITLE });
    await item.waitFor();
    assert((await item.locator('.chip').allInnerTexts()).includes('決裁中'), 'ホームの照会カードが「決裁中」');
    await item.click();
    await page.waitForURL(/#\/answer\/\d+$/);
    await page.locator('ol.stepper').waitFor();
    assert((await page.locator('main h1').innerText()).includes(INQUIRY_TITLE), '回答画面の見出しが照会件名');

    const steps = page.locator('ol.stepper > li');
    assert((await steps.count()) === 3, 'ステッパーが3段');
    assert((await steps.allInnerTexts()).map((t) => t.replace(/\s+/g, '')).join('|').includes('組織として回答'), 'ステッパーに「組織として回答」');
    assert(/\bcurrent\b/.test(await steps.nth(2).getAttribute('class') || ''), 'ステッパーの現在位置が ③ 組織として回答');
    assert((await steps.nth(2).getAttribute('aria-current')) === 'step', '③ に aria-current=step');
    assert(/\bdone\b/.test(await steps.nth(0).getAttribute('class') || '') && /\bdone\b/.test(await steps.nth(1).getAttribute('class') || ''), '① ② は済');

    const primaries = page.locator('main .btn.primary');
    assert((await primaries.count()) === 1, '主ボタンは1つだけ');
    assert((await primaries.first().innerText()).trim() === '組織として回答する', '主ボタンが「組織として回答する」');
    await shot(page, 'answer-approving');

    await primaries.first().click();
    const dlg = page.getByRole('dialog');
    await dlg.waitFor();
    assert((await dlg.locator('h2').innerText()).includes('組織として回答します'), '確認ダイアログの見出し');
    const dlgText = await dlg.innerText();
    assert(dlgText.includes('やまびこ村') && dlgText.includes('daihyo@vill.yamabiko.example'), 'ダイアログに回答名義（団体・業務アドレス）');
    await shot(page, 'confirm-dialog');
    await dlg.getByRole('button', { name: '回答する', exact: true }).click();
    await dlg.waitFor({ state: 'detached' });

    const banner = page.locator('main .notice.success .n-title', { hasText: /^回答済み/ });
    await banner.waitFor();
    assert(/回答済み（第1版/.test(await banner.innerText()), '「回答済み（第1版…）」の表示');
    assert((await page.locator('.result-box h2').innerText()).includes('回答しました'), '「回答しました」の結果表示');
    assert(await page.locator('.result-box', { hasText: '決裁した版と同じ内容です' }).isVisible(), '決裁した版と一致の表示');
    assert((await page.locator('ol.stepper > li.done').count()) === 3, 'ステッパーが全て済');
    await shot(page, 'answered');

    // ---------- 2. 照会側：佐藤 花子 ----------
    console.log('2. 照会側（佐藤 花子 / みどり県 防災危機管理課）');
    await logout(page);
    await loginAs(page, '佐藤 花子');
    const sentCard = page.locator('.item', { has: page.locator('a.item-title', { hasText: INQUIRY_TITLE }) });
    await sentCard.waitFor();
    assert((await sentCard.innerText()).includes('5団体中4団体 80%'), 'ホームの「出した照会」が 5団体中4団体 80%');
    await sentCard.getByRole('link', { name: '状況を見る' }).click();
    await page.waitForURL(/#\/status\/\d+$/);
    const rateText = page.locator('.rate-text');
    await rateText.waitFor();
    assert((await rateText.innerText()).includes('5団体中 4団体 回答済'), '状況画面が「5団体中 4団体 回答済」');
    assert((await page.locator('.rate-big').innerText()).trim() === '80%', '回答率 80%');
    assert(await page.locator('main tr', { hasText: 'やまびこ村' }).filter({ hasText: '回答済' }).count() >= 1, '宛先一覧でやまびこ村が回答済');
    await shot(page, 'status');

    assert(consoleErrors.length === 0, 'コンソールエラーなし' + (consoleErrors.length ? '\n' + consoleErrors.join('\n') : ''));
    console.log('\nE2E: すべて成功');
  } catch (e) {
    console.error('\nE2E: 失敗\n' + (e && e.stack || e));
    if (consoleErrors.length) console.error('コンソールエラー:\n' + consoleErrors.join('\n'));
    try { await shot(page, 'failure'); } catch (_) { /* noop */ }
    process.exitCode = 1;
  } finally {
    await browser.close();
  }
})();
