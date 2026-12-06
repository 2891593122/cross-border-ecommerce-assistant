// ==UserScript==
// @name         淘宝商品抓取到跨境助手（测试）
// @namespace    ican.taobao.capture
// @version      0.2.0
// @description  在淘宝/天猫商品详情页提取标题、文案、主图、SKU、属性、店铺，弹窗预览并导出/推送结构化 JSON（跨境电商运营助手·链接导入通道测试）
// @author       DuMate
// @match        *://item.taobao.com/item.htm*
// @match        *://*.taobao.com/item.htm*
// @match        *://detail.tmall.com/item.htm*
// @grant        GM_addStyle
// @grant        GM_setClipboard
// @grant        GM_xmlhttpRequest
// @connect      127.0.0.1
// @connect      localhost
// @connect      img.alicdn.com
// @run-at       document-idle
// ==/UserScript==

(function () {
    'use strict';

    // 本地接收服务地址（使用「发送到本地」前，请先启动 receiver_server.py）
    var ENDPOINT = 'http://127.0.0.1:8811/api/import';
    // 单次预览最多展示的主图数量
    var PREVIEW_IMG_LIMIT = 6;

    var STATE = { result: null };

    // ------------------------------------------------------------------
    // 工具函数
    // ------------------------------------------------------------------
    function escapeHtml(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function dedupe(arr) {
        var seen = {}, out = [];
        (arr || []).forEach(function (x) {
            x = String(x || '').trim();
            if (x && !seen[x]) { seen[x] = 1; out.push(x); }
        });
        return out;
    }

    function extractJSONObject(text, marker) {
        var i = text.indexOf(marker);
        if (i < 0) return null;
        var j = text.indexOf('{', i);
        if (j < 0) return null;
        var depth = 0, inStr = false, esc = false, k;
        for (k = j; k < text.length; k++) {
            var ch = text[k];
            if (inStr) {
                if (esc) esc = false;
                else if (ch === '\\') esc = true;
                else if (ch === '"') inStr = false;
                continue;
            }
            if (ch === '"') inStr = true;
            else if (ch === '{') depth++;
            else if (ch === '}') { depth--; if (depth === 0) return text.slice(j, k + 1); }
        }
        return null;
    }

    function getInitData(win) {
        var w = win || (typeof unsafeWindow !== 'undefined' ? unsafeWindow : window);
        if (w.__INIT_DATA__) {
            try { return typeof w.__INIT_DATA__ === 'string' ? JSON.parse(w.__INIT_DATA__) : w.__INIT_DATA__; } catch (e) {}
        }
        if (w.__INITIAL_DATA__) {
            try { return typeof w.__INITIAL_DATA__ === 'string' ? JSON.parse(w.__INITIAL_DATA__) : w.__INITIAL_DATA__; } catch (e) {}
        }
        var doc = (w && w.document) || document;
        var scripts = doc.querySelectorAll('script');
        for (var i = 0; i < scripts.length; i++) {
            var text = scripts[i].textContent || '';
            var marker = text.indexOf('window.__INIT_DATA__') >= 0 ? 'window.__INIT_DATA__' : (text.indexOf('window.__INITIAL_DATA__') >= 0 ? 'window.__INITIAL_DATA__' : '');
            if (!marker) continue;
            var raw = extractJSONObject(text, marker);
            if (raw) {
                try { var obj = JSON.parse(raw); if (obj && obj.itemInfoModel) return obj; } catch (e) {}
            }
        }
        return null;
    }

    function normalizeUrl(u, win) {
        u = String(u || '').trim();
        if (!u) return '';
        if (u.indexOf('//') === 0) return 'https:' + u;
        if (/^https?:\/\//i.test(u)) return u;
        try { return new URL(u, (win || window).location.href).href; } catch (e) { return u; }
    }

    // ------------------------------------------------------------------
    // 数据提取（供页面与测试共用）
    // ------------------------------------------------------------------
    function extractFromPage(doc, win) {
        var warnings = [];
        var init = getInitData(win);
        var title = '', subTitle = '', price = '', images = [], sku = [], attrs = [], seller = '', description = '';

        if (init) {
            var item = init.itemInfoModel || init.item || {};
            title = String(item.title || '').trim();
            subTitle = String(item.subTitle || '').trim();
            var pi = item.priceInfo || {};
            price = String(pi.price || pi.priceText || '').trim();
            var imgs = item.images || item.image || [];
            if (Array.isArray(imgs)) images = imgs.map(String).filter(Boolean);
            var skuBase = item.skuBase || {};
            (skuBase.props || []).forEach(function (prop) {
                var name = String(prop.name || '').trim();
                var values = (prop.values || []).map(function (v) { return String(v.name || '').trim(); }).filter(Boolean);
                if (name && values.length) sku.push({ name: name, values: values });
            });
            // 属性兼容两种布局：itemInfoModel.attrs（新）或 __INIT_DATA__.attrs（旧）
            var attrSource = Array.isArray(item.attrs) ? item.attrs : (Array.isArray(init.attrs) ? init.attrs : []);
            (attrSource || []).forEach(function (a) {
                var n = String(a.name || '').trim(), v = String(a.value || '').trim();
                if (n && v) attrs.push({ name: n, value: v });
            });
            var sellerInfo = init.sellerInfoModel || {};
            seller = String(sellerInfo.title || '').trim();
            if (!description) description = subTitle;
        }

        // DOM 兜底：标题
        if (!title) {
            var h1 = doc.querySelector('h1.tb-main-title');
            if (h1) title = (h1.textContent || '').trim();
        }
        if (!title) {
            var og = doc.querySelector('meta[property="og:title"]');
            if (og && og.content) title = String(og.content).trim();
        }
        if (!title) {
            var t = (doc.title || '').trim().replace(/\s*-\s*淘宝网\s*$/, '').trim();
            if (t) title = t;
        }

        // DOM 兜底：价格
        if (!price) {
            var p = doc.querySelector('.tm-price, span.price');
            if (p) price = (p.textContent || '').trim();
        }

        // DOM 兜底：图片（懒加载 data-src / src）
        if (!images.length) {
            var urls = [];
            doc.querySelectorAll('img').forEach(function (img) {
                ['data-src', 'data-lazyload-src', 'src'].forEach(function (a) {
                    var v = img.getAttribute(a);
                    if (v && urls.indexOf(v) < 0) urls.push(v);
                });
            });
            images = urls;
        }
        var ogImg = doc.querySelector('meta[property="og:image"]');
        if (ogImg && ogImg.content) images.push(String(ogImg.content));
        images = dedupe(images.map(function (u) { return normalizeUrl(u, win); }));

        // 文案兜底：meta description
        if (!description) {
            var md = doc.querySelector('meta[name="description"]');
            if (md && md.content) description = String(md.content).trim();
        }

        if (!images.length) warnings.push('未提取到图片');
        if (init && init.itemInfoModel && ('descUrl' in init.itemInfoModel)) {
            warnings.push('详情大图与长文案经 descUrl 异步加载，静态页无法直接拿到；已提取标题/副标题/属性/摘要文案，详情文案需后续 desc 接口或浏览器渲染');
        }

        return {
            product: {
                title: title,
                sub_title: subTitle,
                price: price,
                images: images,
                sku: sku,
                attrs: attrs,
                seller: seller,
                description: description
            },
            warnings: dedupe(warnings)
        };
    }

    function extractItemId(href) {
        var m = (href || '').match(/[?&]id=(\d+)/);
        if (m) return m[1];
        m = (href || '').match(/(\d{6,})/);
        return m ? m[1] : null;
    }

    function buildResult(win) {
        var w = win || (typeof unsafeWindow !== 'undefined' ? unsafeWindow : window);
        var doc = w.document || document;
        var extracted = extractFromPage(doc, w);
        return {
            meta: {
                fetched_at: new Date().toISOString().slice(0, 19),
                mode: 'userscript',
                source: w.location ? w.location.href : '',
                item_id: extractItemId(w.location ? w.location.href : ''),
                blocked: false
            },
            product: extracted.product,
            warnings: extracted.warnings
        };
    }

    // ------------------------------------------------------------------
    // 弹窗 UI
    // ------------------------------------------------------------------
    function addStyle(css) {
        if (typeof GM_addStyle === 'function') { GM_addStyle(css); return; }
        var style = document.createElement('style');
        style.textContent = css;
        (document.head || document.documentElement).appendChild(style);
    }

    function el(tag, attrs, html) {
        var node = document.createElement(tag);
        if (attrs) Object.keys(attrs).forEach(function (k) { node.setAttribute(k, attrs[k]); });
        if (html !== undefined) node.innerHTML = html;
        return node;
    }

    function status(msg) {
        var box = document.getElementById('tbcap-status');
        if (box) box.textContent = msg || '';
    }

    function renderPanel() {
        var res = STATE.result;
        var json = JSON.stringify(res, null, 2);
        var p = res.product || {};
        var imgHtml = (p.images || []).slice(0, PREVIEW_IMG_LIMIT).map(function (u) {
            return '<img src="' + escapeHtml(u) + '" alt="main image" />';
        }).join('') || '<span class="tbcap-muted">无图片</span>';
        var skuHtml = (p.sku || []).map(function (s) {
            return '<div class="tbcap-row"><b>' + escapeHtml(s.name) + '</b>：' + escapeHtml(s.values.join(' / ')) + '</div>';
        }).join('');
        var attrsHtml = (p.attrs || []).map(function (a) {
            return '<span class="tbcap-tag">' + escapeHtml(a.name) + '=' + escapeHtml(a.value) + '</span>';
        }).join('');
        var warnHtml = (res.warnings || []).map(function (w) { return '<div class="tbcap-warn">!' + escapeHtml(w) + '</div>'; }).join('');

        document.getElementById('tbcap-body').innerHTML =
            '<div class="tbcap-title">' + escapeHtml(p.title || '（未提取到标题）') + '</div>' +
            '<div class="tbcap-row">价格：<b>' + escapeHtml(p.price || '-') + '</b></div>' +
            '<div class="tbcap-row">店铺：' + escapeHtml(p.seller || '-') + '</div>' +
            '<div class="tbcap-row">商品ID：' + escapeHtml(res.meta.item_id || '-') + '</div>' +
            '<div class="tbcap-row">文案：<span class="tbcap-desc">' + escapeHtml(p.description || '-') + '</span></div>' +
            '<div class="tbcap-imgs">' + imgHtml + '</div>' +
            (skuHtml ? '<div class="tbcap-sec">SKU</div>' + skuHtml : '') +
            (attrsHtml ? '<div class="tbcap-sec">属性</div><div class="tbcap-attrs">' + attrsHtml + '</div>' : '') +
            warnHtml;

        document.getElementById('tbcap-status').textContent = '抓取完成，共 ' + (p.images || []).length + ' 张主图';
    }

    function downloadJson() {
        if (!STATE.result) return;
        var blob = new Blob([JSON.stringify(STATE.result, null, 2)], { type: 'application/json' });
        var url = URL.createObjectURL(blob);
        var a = el('a', { href: url, download: 'taobao_' + (STATE.result.meta.item_id || Date.now()) + '.json' });
        document.body.appendChild(a);
        a.click();
        setTimeout(function () { URL.revokeObjectURL(url); a.remove(); }, 1000);
        status('已下载 JSON');
    }

    function copyJson() {
        if (!STATE.result) return;
        var json = JSON.stringify(STATE.result, null, 2);
        if (typeof GM_setClipboard === 'function') {
            GM_setClipboard(json);
            status('已复制 JSON 到剪贴板');
        } else if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(json).then(function () { status('已复制 JSON 到剪贴板'); });
        } else {
            status('当前环境不支持复制，请使用下载');
        }
    }

    function pushToLocal() {
        if (!STATE.result) return;
        status('正在发送到 ' + ENDPOINT + ' ...');
        GM_xmlhttpRequest({
            method: 'POST',
            url: ENDPOINT,
            headers: { 'Content-Type': 'application/json' },
            data: JSON.stringify(STATE.result),
            timeout: 15000,
            onload: function (r) {
                try {
                    var j = JSON.parse(r.responseText);
                    status('发送成功：' + (j.saved ? '已保存 ' + j.file : JSON.stringify(j)));
                } catch (e) {
                    status('发送成功（status ' + r.status + '）');
                }
            },
            onerror: function () {
                status('发送失败：请确认已启动 receiver_server.py');
            },
            ontimeout: function () {
                status('发送超时：请确认已启动 receiver_server.py');
            }
        });
    }

    function openPanel() {
        var panel = document.getElementById('tbcap-panel');
        if (!panel) return;
        if (!STATE.result) {
            STATE.result = buildResult();
        }
        renderPanel();
        panel.style.display = 'block';
    }
    function closePanel() {
        var panel = document.getElementById('tbcap-panel');
        if (panel) panel.style.display = 'none';
    }

    function initUI() {
        addStyle(
            '#tbcap-btn{position:fixed;right:24px;bottom:120px;z-index:2147483647;background:#ff5000;color:#fff;border:0;border-radius:24px;padding:10px 18px;font-size:14px;cursor:pointer;box-shadow:0 2px 10px rgba(0,0,0,.25)}' +
            '#tbcap-btn:hover{background:#e64a00}' +
            '#tbcap-panel{position:fixed;right:24px;bottom:200px;z-index:2147483647;width:380px;max-height:70vh;overflow:auto;background:#fff;color:#333;border:1px solid #e0e0e0;border-radius:12px;box-shadow:0 6px 28px rgba(0,0,0,.22);font-size:13px;line-height:1.6;display:none}' +
            '#tbcap-panel .tbcap-head{position:sticky;top:0;background:#fff;border-bottom:1px solid #eee;padding:10px 14px;font-weight:600}' +
            '#tbcap-panel .tbcap-body{padding:8px 14px 4px}' +
            '#tbcap-panel .tbcap-title{font-size:14px;font-weight:600;color:#111;margin-bottom:6px}' +
            '#tbcap-panel .tbcap-row{margin:3px 0}' +
            '#tbcap-panel .tbcap-desc{color:#666}' +
            '#tbcap-panel .tbcap-imgs{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}' +
            '#tbcap-panel .tbcap-imgs img{width:72px;height:72px;object-fit:cover;border:1px solid #eee;border-radius:6px}' +
            '#tbcap-panel .tbcap-sec{margin:10px 0 4px;font-weight:600;color:#ff5000}' +
            '#tbcap-panel .tbcap-attrs{display:flex;flex-wrap:wrap;gap:4px}' +
            '#tbcap-panel .tbcap-tag{background:#f5f6f7;border-radius:4px;padding:2px 6px;color:#555}' +
            '#tbcap-panel .tbcap-warn{margin-top:6px;color:#b25d00;background:#fff7e6;border-radius:6px;padding:4px 8px}' +
            '#tbcap-panel .tbcap-menus{position:sticky;bottom:0;background:#fff;border-top:1px solid #eee;padding:8px 14px;display:flex;gap:8px;flex-wrap:wrap}' +
            '#tbcap-panel .tbcap-menus button{border:1px solid #ddd;background:#fff;color:#333;border-radius:16px;padding:5px 12px;cursor:pointer;font-size:12px}' +
            '#tbcap-panel .tbcap-menus button.tbcap-primary{background:#ff5000;border-color:#ff5000;color:#fff}' +
            '#tbcap-panel .tbcap-status{padding:2px 14px 8px;color:#888;font-size:12px}' +
            '#tbcap-panel .tbcap-close{float:right;background:#eee;border:0;border-radius:50%;width:22px;height:22px;cursor:pointer;color:#666}'
        );

        var btn = el('button', { id: 'tbcap-btn', type: 'button' }, '抓取到助手');
        btn.addEventListener('click', openPanel);
        document.body.appendChild(btn);

        var panel = el('div', { id: 'tbcap-panel' });
        panel.innerHTML =
            '<div class="tbcap-head">淘宝商品抓取<span class="tbcap-close" title="关闭">x</span></div>' +
            '<div class="tbcap-body" id="tbcap-body">加载中...</div>' +
            '<div class="tbcap-menus">' +
            '  <button id="tbcap-refresh" type="button">重新抓取</button>' +
            '  <button id="tbcap-copy" type="button">复制 JSON</button>' +
            '  <button id="tbcap-download" type="button">下载 JSON</button>' +
            '  <button id="tbcap-push" class="tbcap-primary" type="button">发送到本地</button>' +
            '  <button id="tbcap-close2" type="button">关闭</button>' +
            '</div>' +
            '<div class="tbcap-status" id="tbcap-status"></div>';
        document.body.appendChild(panel);

        panel.querySelector('.tbcap-close').addEventListener('click', closePanel);
        panel.querySelector('#tbcap-close2').addEventListener('click', closePanel);
        panel.querySelector('#tbcap-refresh').addEventListener('click', function () {
            STATE.result = buildResult();
            renderPanel();
        });
        panel.querySelector('#tbcap-copy').addEventListener('click', copyJson);
        panel.querySelector('#tbcap-download').addEventListener('click', downloadJson);
        panel.querySelector('#tbcap-push').addEventListener('click', pushToLocal);

        // 页面加载完成即预抓取一次（不弹窗）
        STATE.result = buildResult();
    }

    initUI();

    // 测试钩子（无页面副作用）
    try {
        window.__taobaoCapture = {
            extractFromPage: extractFromPage,
            buildResult: buildResult,
            getInitData: getInitData,
            pushToLocal: pushToLocal,
            extractItemId: extractItemId,
            escapeHtml: escapeHtml
        };
    } catch (e) {}
})();