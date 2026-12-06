#!/usr/bin/env node
/**
 * 油猴脚本逻辑测试（jsdom）
 *
 * 覆盖：
 *  A. 样例页（含 __INIT_DATA__）→ buildResult() 提取完整性 + 与 taobao_scraper.py 的 result.json 逐字段一致
 *  B. 旧布局（__INIT_DATA__.attrs 在顶层）→ 属性提取兜底
 *  C. 纯 DOM 兜底（无 __INIT_DATA__）→ 标题/价格/图片/文案回退
 *  D. 推送链路（可选）：点击「发送到本地」→ GM_xmlhttpRequest → 本地接收服务（需已启动 receiver_server.py）
 *
 * 运行：
 *   node userscript_logic.test.js                                   # 仅 A/B/C
 *   TB_RECEIVER_TEST=http://127.0.0.1:8811 node userscript_logic.test.js   # 附带 D
 */
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..');
const USERSCRIPT = fs.readFileSync(path.join(ROOT, 'userscript', 'taobao_capture.user.js'), 'utf8');
const SAMPLE_HTML = fs.readFileSync(path.join(ROOT, 'output_sample', 'sample_page.html'), 'utf8');
const PY_RESULT = JSON.parse(fs.readFileSync(path.join(ROOT, 'output_sample', 'result.json'), 'utf8'));

const PUSH_URL = process.env.TB_RECEIVER_TEST || '';
const PAGE_URL = 'https://item.taobao.com/item.htm?id=520813250866';

let passed = 0;
let failed = 0;

function check(name, cond, detail) {
  if (cond) {
    passed++;
    console.log('  ok  ' + name);
  } else {
    failed++;
    console.log('  FAIL ' + name + (detail ? '  ->  ' + detail : ''));
  }
}

function assertEqual(name, actual, expected) {
  check(name, JSON.stringify(actual) === JSON.stringify(expected),
    'actual=' + JSON.stringify(actual) + ' expected=' + JSON.stringify(expected));
}

/**
 * 创建装载了油猴脚本的 jsdom 页面
 */
function bootPage(html, stubs) {
  stubs = stubs || {};
  const dom = new JSDOM(html, {
    url: PAGE_URL,
    runScripts: 'outside-only',
    pretendToBeVisual: true,
  });
  const win = dom.window;
  // Tampermonkey API 桩
  win.GM_addStyle = stubs.GM_addStyle || function () {};
  win.GM_setClipboard = stubs.GM_setClipboard || function () {};
  win.GM_xmlhttpRequest = stubs.GM_xmlhttpRequest || function (opts) {
    if (opts.onerror) opts.onerror(new Error('GM_xmlhttpRequest 未在测试中提供'));
  };
  win.eval(USERSCRIPT);
  const cap = win.__taobaoCapture;
  if (!cap) throw new Error('油猴脚本未暴露测试钩子 window.__taobaoCapture');
  return { dom, win, cap };
}

console.log('\n[A] 样例页：提取完整性 + 与 Python result.json 一致');
{
  const { cap } = bootPage(SAMPLE_HTML);
  const res = cap.buildResult();
  const p = res.product;
  const py = PY_RESULT.product;

  check('meta.blocked=false', res.meta && res.meta.blocked === false, JSON.stringify(res.meta));
  check('meta.mode=userscript', res.meta.mode === 'userscript', JSON.stringify(res.meta));
  check('meta.item_id 取自 URL', res.meta.item_id === '520813250866', JSON.stringify(res.meta));
  assertEqual('标题', p.title, py.title);
  assertEqual('副标题', p.sub_title, py.sub_title);
  assertEqual('价格', p.price, py.price);
  check('店铺', p.seller === py.seller, 'actual=' + p.seller + ' expected=' + py.seller);
  check('图片数量一致', p.images.length === py.images.length,
    'actual=' + p.images.length + ' expected=' + py.images.length);
  assertEqual('SKU', p.sku, py.sku);
  assertEqual('属性', p.attrs, py.attrs);
  check('无警告（样例页完整）', Array.isArray(res.warnings) && res.warnings.length === 0, JSON.stringify(res.warnings));
}

console.log('\n[B] 旧布局：__INIT_DATA__.attrs 在顶层时属性仍有兜底');
{
  // 从 itemInfoModel 中移除 attrs（make_sample 生成的 attrs 是其最后一个键），再插到顶层 sellerInfoModel 前
  const OLD_ATTRS = '"attrs": [{"name": "材质", "value": "聚酯纤维"}, {"name": "风格", "value": "法式"}, {"name": "领型", "value": "方领"}, {"name": "袖长", "value": "短袖"}, {"name": "流行元素", "value": "碎花"}]';
  if (SAMPLE_HTML.indexOf(', ' + OLD_ATTRS) < 0) {
    throw new Error('样例页结构与预期不符（找不到 itemInfoModel 内的 attrs）');
  }
  const htmlB = SAMPLE_HTML
    .replace(', ' + OLD_ATTRS, '')
    .replace('"sellerInfoModel"', OLD_ATTRS + ', "sellerInfoModel"');
  const { cap } = bootPage(htmlB);
  const res = cap.buildResult();
  check('顶层 attrs 被提取', Array.isArray(res.product.attrs) && res.product.attrs.length === 5,
    JSON.stringify(res.product.attrs));
  assertEqual('顶层 attrs 内容', res.product.attrs, PY_RESULT.product.attrs);
}

console.log('\n[C] 纯 DOM 兜底：页面无 __INIT_DATA__');
{
  const domOnly = `<!DOCTYPE html><html><head>
    <title>测试连衣裙 2026新款-淘宝网</title>
    <meta name="description" content="这是 meta 描述文案。" />
    <meta property="og:title" content="测试连衣裙 2026新款" />
    </head><body>
    <h1 class="tb-main-title">测试连衣裙 2026新款</h1>
    <div class="tb-detail-price"><span class="tm-price">88.00</span></div>
    <div id="J_UlThumb"><a><img data-src="//img.alicdn.com/imgs/a.jpg" /></a><a><img data-src="//img.alicdn.com/imgs/b.jpg" /></a></div>
    </body></html>`;
  const { cap } = bootPage(domOnly);
  const res = cap.buildResult();
  check('DOM 标题', res.product.title === '测试连衣裙 2026新款', res.product.title);
  check('DOM 价格', res.product.price === '88.00', res.product.price);
  check('DOM 图片 2 张且转 https', res.product.images.length === 2 &&
    res.product.images[0] === 'https://img.alicdn.com/imgs/a.jpg', JSON.stringify(res.product.images));
  check('DOM 文案来自 meta description', res.product.description === '这是 meta 描述文案。', res.product.description);
  check('DOM 兜底时店铺为空（页面无数据源，属预期）', res.product.seller === '', res.product.seller);
}

console.log('\n[D] 推送链路：点击「发送到本地」-> GM_xmlhttpRequest -> 接收服务');
if (PUSH_URL) {
  // 用真实 HTTP 请求桩替代 GM_xmlhttpRequest，指向本地接收服务
  const dom = bootPage(SAMPLE_HTML, {
    GM_xmlhttpRequest(opts) {
      const u = new URL(opts.url);
      const body = Buffer.from(opts.data || '');
      const req = http.request({
        hostname: u.hostname,
        port: u.port || 80,
        path: u.pathname + u.search,
        method: opts.method || 'POST',
        headers: Object.assign({ 'Content-Type': 'application/json', 'Content-Length': body.length }, opts.headers || {}),
      }, (res) => {
        let text = '';
        res.on('data', (c) => { text += c; });
        res.on('end', () => {
          respText = text;
          if (opts.onload) opts.onload({ status: res.statusCode, responseText: text });
        });
      });
      req.on('error', (e) => { if (opts.onerror) opts.onerror(e); });
      req.setTimeout(opts.timeout || 3000, () => { req.destroy(); if (opts.ontimeout) opts.ontimeout(); });
      req.write(body);
      req.end();
    },
  });
  const win = dom.win;
  const btn = win.document.getElementById('tbcap-push');
  let respText = '';
  let statusText = '';
  check('存在「发送到本地」按钮', !!btn);
  btn.click();
  setTimeout(() => {
    statusText = win.document.getElementById('tbcap-status').textContent;
    let j = null;
    try { j = JSON.parse(respText); } catch (e) { /* ignore */ }
    check('接收服务返回 saved=true', !!(j && j.saved === true), respText || '无响应');
    check('面板状态回显成功', statusText.indexOf('发送成功') >= 0, statusText);
    finish();
  }, 1500);
} else {
  console.log('  跳过（未设置 TB_RECEIVER_TEST，仅 A/B/C 生效）');
  finish();
}

function finish() {
  console.log('\n结果: ' + passed + ' 通过, ' + failed + ' 失败');
  process.exit(failed ? 1 : 0);
}