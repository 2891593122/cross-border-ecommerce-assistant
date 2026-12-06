#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""淘宝商品详情页简易抓取测试脚本（单一商品页，仅供个人测试）

三种模式：
  python taobao_scraper.py <商品ID或URL>            在线抓取（可能被登录墙拦截，会明确报告）
  python taobao_scraper.py --local <已保存的HTML>    解析本地保存的商品页（登录态浏览器另存为/导出）
  python taobao_scraper.py --sample --download-images 用内置样例页跑通解析与图片管线

输出：<out>/result.json；启用 --download-images 时图片存 <out>/images/
"""

import argparse
import base64
import hashlib
import io
import json
import os
import re
import shutil
import struct
import sys
import zlib
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

UA_PC = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

FETCH_HEADERS = {
    "User-Agent": UA_PC,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Referer": "https://www.taobao.com/",
    "Connection": "keep-alive",
}

INIT_DATA_MARKERS = ("window.__INIT_DATA__", "window.__INITIAL_DATA__", "window.g_config")


def log(msg):
    print("[taobao_scraper]", msg, flush=True)


# ---------------------------------------------------------------------------
# 商品ID / URL 解析
# ---------------------------------------------------------------------------
def extract_item_id(source):
    """从 URL 或纯数字串中提取商品ID"""
    m = re.search(r"[?&]id=(\d+)", source)
    if m:
        return m.group(1)
    m = re.search(r"(\d{6,})", source)
    if m:
        return m.group(1)
    return None


def build_url(source):
    """把输入转换成商品页 URL"""
    source = source.strip()
    if source.startswith("http://") or source.startswith("https://"):
        return source
    item_id = extract_item_id(source)
    if item_id:
        return "https://item.taobao.com/item.htm?id=%s" % item_id
    return source


# ---------------------------------------------------------------------------
# 在线抓取与拦截识别
# ---------------------------------------------------------------------------
def fetch_page(url):
    try:
        resp = requests.get(url, headers=FETCH_HEADERS, timeout=20, allow_redirects=True)
        resp.encoding = resp.apparent_encoding or "utf-8"
        return resp.status_code, resp.url, resp.text
    except Exception as exc:
        return None, None, "ERROR: %s: %s" % (type(exc).__name__, exc)


def detect_blocked(html, final_url):
    """判断响应是否被淘宝会话墙/反爬拦截"""
    if html is None:
        return True, "network-error"
    if html.startswith("ERROR:"):
        return True, html[:160]
    if "x5sec" in html or "x5referer" in html:
        return True, "session-wall: x5sec (需要登录会话)"
    if "FAIL_SYS_SESSION_EXPIRED" in html:
        return True, "session-wall: FAIL_SYS_SESSION_EXPIRED"
    if "rgv587_flag" in html:
        return True, "anti-bot: rgv587 challenge"
    if re.search(r"login\.(m\.)?taobao\.com", final_url or ""):
        return True, "redirected-to-login"
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S)
    title = (m.group(1).strip() if m else "").strip()
    if len(html) < 20000 and (not title or "登录" in title or "验证" in title):
        return True, "empty-shell: 页面过小且无商品标题 (len=%d)" % len(html)
    return False, ""


# ---------------------------------------------------------------------------
# 页面解析
# ---------------------------------------------------------------------------
def extract_json_object(text, marker):
    """从 window.xxx = {...}; 中健壮地提取 JSON 对象字符串"""
    i = text.find(marker)
    if i < 0:
        return None
    j = text.find("{", i)
    if j < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for k in range(j, len(text)):
        ch = text[k]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[j : k + 1]
    return None


def find_init_data(html):
    for marker in INIT_DATA_MARKERS:
        raw = extract_json_object(html, marker)
        if raw:
            try:
                return json.loads(raw)
            except Exception:
                continue
    return None


def dedupe(seq):
    seen, out = set(), []
    for x in seq:
        x = (x or "").strip()
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def normalize_url(url, base_url, page_dir):
    """统一图片 URL：// 补协议；相对路径解析成绝对路径"""
    url = (url or "").strip()
    if not url:
        return ""
    if url.startswith("//"):
        return "https:" + url
    if url.startswith(("http://", "https://")):
        return url
    # 本地相对路径：相对于 HTML 文件所在目录
    if page_dir:
        return os.path.normpath(os.path.join(page_dir, url))
    if base_url:
        return urljoin(base_url, url)
    return url


def extract_product(html, base_url, page_dir):
    """提取 标题/价格/图片/SKU/属性/卖家/文案，返回 (product, warnings)"""
    warnings = []
    data = find_init_data(html)
    soup = BeautifulSoup(html, "lxml")

    title = ""
    sub_title = ""
    price = ""
    images = []
    sku = []
    attrs = []
    seller = ""
    description = ""

    if data:
        item = data.get("itemInfoModel") or data.get("item") or {}
        title = (item.get("title") or "").strip()
        sub_title = (item.get("subTitle") or "").strip()
        price_info = item.get("priceInfo") or {}
        price = str(price_info.get("price") or price_info.get("priceText") or "").strip()
        for key in ("images", "image"):
            imgs = item.get(key)
            if isinstance(imgs, list):
                images.extend(imgs)
            elif isinstance(imgs, str) and imgs:
                images.append(imgs)

        sku_base = item.get("skuBase") or {}
        for prop in sku_base.get("props", []) or []:
            name = prop.get("name") or ""
            values = [v.get("name", "") for v in (prop.get("values") or []) if v.get("name")]
            if name and values:
                sku.append({"name": name, "values": values})

        for attr in item.get("attrs", []) or []:
            name, value = attr.get("name"), attr.get("value")
            if name and value:
                attrs.append({"name": name, "value": str(value)})

        seller_info = data.get("sellerInfoModel") or {}
        seller = (seller_info.get("title") or "").strip()

        if not description:
            description = sub_title

    # DOM 兜底：标题
    if not title:
        h1 = soup.select_one("h1.tb-main-title")
        if h1:
            title = h1.get_text(strip=True)
    if not title:
        og = soup.find("meta", attrs={"property": "og:title"})
        if og and og.get("content"):
            title = str(og["content"]).strip()
    if not title:
        m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S)
        if m:
            t = m.group(1).strip().replace("- 淘宝网", "").replace("-淘宝网", "").strip()
            title = t

    # DOM 兜底：价格
    if not price:
        p = soup.select_one(".tm-price, span.price")
        if p:
            price = p.get_text(strip=True)

    # DOM 兜底：图片（懒加载 data-src / src，仅保留 alicdn 或相对路径）
    img_srcs = []
    for img in soup.find_all("img"):
        for attr in ("data-src", "data-lazyload-src", "src"):
            if img.get(attr):
                img_srcs.append(img[attr])
    og_img = soup.find("meta", attrs={"property": "og:image"})
    if og_img and og_img.get("content"):
        img_srcs.append(og_img["content"])
    if not images:
        images = img_srcs

    # 描述性文案：meta description
    if not description:
        meta_desc = soup.find("meta", attrs={"name": "description"})
        if meta_desc and meta_desc.get("content"):
            description = str(meta_desc["content"]).strip()

    images = dedupe([normalize_url(u, base_url, page_dir) for u in images])
    if not images:
        warnings.append("未提取到图片")

    if data and "descUrl" in (data.get("itemInfoModel") or {}) and not warnings:
        warnings.append(
            "详情大图与长文案经 descUrl 异步加载，静态页无法直接拿到；"
            "已提取标题/副标题/属性/摘要文案，详情文案需后续 desc 接口或浏览器渲染"
        )

    product = {
        "title": title,
        "sub_title": sub_title,
        "price": price,
        "images": images,
        "sku": sku,
        "attrs": attrs,
        "seller": seller,
        "description": description,
    }
    return product, dedupe(warnings)


# ---------------------------------------------------------------------------
# 图片下载
# ---------------------------------------------------------------------------
def download_images(image_urls, out_dir, page_dir):
    os.makedirs(out_dir, exist_ok=True)
    results = []
    for idx, url in enumerate(image_urls):
        ext = os.path.splitext(url.split("?")[0])[1] or ".jpg"
        if len(ext) > 5 or not ext.startswith("."):
            ext = ".jpg"
        target = os.path.join(out_dir, "img_%02d%s" % (idx, ext))
        if url.startswith(("http://", "https://")):
            try:
                resp = requests.get(url, headers=FETCH_HEADERS, timeout=8)
                if resp.status_code == 200 and len(resp.content) > 100:
                    with open(target, "wb") as f:
                        f.write(resp.content)
                    results.append(
                        {"index": idx, "url": url, "file": os.path.basename(target), "status": "ok", "bytes": len(resp.content)}
                    )
                else:
                    results.append({"index": idx, "url": url, "status": "http-%d" % resp.status_code})
            except Exception as exc:
                results.append({"index": idx, "url": url, "status": "error", "error": str(exc)[:120]})
        else:
            src = url if os.path.isabs(url) else os.path.normpath(os.path.join(page_dir or "", url))
            if os.path.exists(src):
                shutil.copyfile(src, target)
                results.append(
                    {"index": idx, "url": url, "file": os.path.basename(target), "status": "ok-local", "bytes": os.path.getsize(target)}
                )
            else:
                results.append({"index": idx, "url": url, "status": "missing", "src": src})
    return results


# ---------------------------------------------------------------------------
# 内置样例页（模拟淘宝 PC 详情页结构，便于离线跑通管线）
# ---------------------------------------------------------------------------
def make_png(width, height, rgb):
    def chunk(tag, payload):
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    row = b"\x00" + bytes(rgb) * width
    idat = zlib.compress(row * height)
    return sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def make_sample(out_dir):
    """生成样例商品页 HTML 与本地小图，返回 (html_path, html_text)"""
    img_dir = os.path.join(out_dir, "sample_imgs")
    os.makedirs(img_dir, exist_ok=True)
    colors = [(238, 130, 130), (144, 205, 220), (173, 216, 150), (245, 222, 170)]
    img_names = []
    for i, c in enumerate(colors):
        name = "img_%d.png" % i
        with open(os.path.join(img_dir, name), "wb") as f:
            f.write(make_png(96, 96, c))
        img_names.append("sample_imgs/" + name)

    init_data = {
        "itemInfoModel": {
            "title": "2026春季新款法式碎花连衣裙 收腰显瘦气质长裙 通勤约会度假",
            "subTitle": "法式温柔风碎花连衣裙，收腰高腰显瘦，遮肉气质优雅，适合通勤约会度假穿搭。",
            "priceInfo": {"price": "129.00", "priceText": "¥129.00"},
            "images": list(img_names),
            "skuBase": {
                "props": [
                    {"name": "颜色", "values": [{"name": "碎花白"}, {"name": "黑色"}, {"name": "雾霾蓝"}]},
                    {"name": "尺码", "values": [{"name": "S"}, {"name": "M"}, {"name": "L"}, {"name": "XL"}]},
                ]
            },
            "attrs": [
                {"name": "材质", "value": "聚酯纤维"},
                {"name": "风格", "value": "法式"},
                {"name": "领型", "value": "方领"},
                {"name": "袖长", "value": "短袖"},
                {"name": "流行元素", "value": "碎花"},
            ],
        },
        "sellerInfoModel": {"title": "法式轻奢自制旗舰店"},
    }

    thumbs = "\n".join('  <a><img data-src="%s" /></a>' % n for n in img_names)
    html = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<title>%(title)s-淘宝网</title>
<meta name="description" content="%(desc)s" />
<meta property="og:title" content="%(title)s" />
<meta property="og:image" content="%(img0)s" />
</head>
<body>
<h1 class="tb-main-title" data-title="%(title)s">%(title)s</h1>
<div class="tb-detail-price"><span class="tm-price">129.00</span></div>
<div id="J_UlThumb" class="tb-thumb">
%(thumbs)s
</div>
<script>
window.__INIT_DATA__ = %(init)s;
</script>
</body>
</html>""" % {
        "title": init_data["itemInfoModel"]["title"],
        "desc": init_data["itemInfoModel"]["subTitle"],
        "img0": img_names[0],
        "thumbs": thumbs,
        "init": json.dumps(init_data, ensure_ascii=False),
    }
    html_path = os.path.join(out_dir, "sample_page.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)
    return html_path, html


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def run(args):
    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)
    result = {
        "meta": {"fetched_at": __import__("datetime").datetime.now().isoformat(timespec="seconds")},
        "product": None,
        "images_downloaded": [],
        "warnings": [],
    }

    # 页面目录：用于把本地相对路径图片解析成可访问文件
    page_dir = None

    # 模式一：样例
    if args.sample:
        html_path, html = make_sample(out_dir)
        page_dir = os.path.dirname(html_path)
        log("样例模式：生成 %s 并本地解析" % html_path)
        result["meta"].update({"mode": "sample", "source": html_path, "item_id": None, "blocked": False})
        product, warnings = extract_product(html, None, page_dir)
        result["product"], result["warnings"] = product, warnings

    # 模式二：本地保存页
    elif args.local:
        if not os.path.exists(args.local):
            log("本地文件不存在: %s" % args.local)
            sys.exit(2)
        page_dir = os.path.dirname(os.path.abspath(args.local))
        with open(args.local, "r", encoding="utf-8", errors="replace") as f:
            html = f.read()
        result["meta"].update({"mode": "local", "source": os.path.abspath(args.local), "item_id": None, "blocked": False})
        product, warnings = extract_product(html, None, page_dir)
        result["product"], result["warnings"] = product, warnings

    # 模式三：在线抓取
    else:
        source = args.source
        if not source:
            log("缺少参数：请提供商品ID/URL，或用 --local / --sample")
            sys.exit(2)
        url = build_url(source)
        item_id = extract_item_id(source) or extract_item_id(url)
        log("在线抓取: %s" % url)
        status, final_url, html = fetch_page(url)
        blocked, reason = detect_blocked(html, final_url)
        result["meta"].update(
            {
                "mode": "fetch",
                "source": source,
                "item_id": item_id,
                "url": url,
                "status": status,
                "final_url": (final_url or "")[:160],
                "blocked": blocked,
                "block_reason": reason,
            }
        )
        if blocked:
            log("被拦截: %s" % reason)
            result["warnings"].append("在线直连被淘宝会话墙拦截: %s" % reason)
            result["warnings"].append("临时方案：在已登录的浏览器中另存商品页 HTML，再使用 --local 解析")
        else:
            log("抓取成功 (status=%s, len=%d)" % (status, len(html)))
            product, warnings = extract_product(html, final_url, None)
            result["product"], result["warnings"] = product, warnings

    # 图片下载
    if args.download_images and result.get("product") and result["product"].get("images"):
        img_out = os.path.join(out_dir, "images")
        downloaded = download_images(result["product"]["images"], img_out, page_dir)
        result["images_downloaded"] = downloaded

    # 写 JSON
    result_path = os.path.join(out_dir, "result.json")
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    log("结果已写入: %s" % result_path)

    # 控制台摘要
    p = result.get("product") or {}
    print("\n==== 抓取摘要 ====")
    print("模式       :", result["meta"].get("mode"))
    print("商品ID     :", result["meta"].get("item_id"))
    print("是否被拦截 :", result["meta"].get("blocked"), result["meta"].get("block_reason", ""))
    print("标题       :", (p.get("title") or "")[:80])
    print("副标题/文案:", (p.get("description") or "")[:80])
    print("价格       :", p.get("price"))
    print("图片数量   :", len(p.get("images") or []))
    print("SKU        :", "; ".join("%s: %s" % (s["name"], "/".join(s["values"][:4])) for s in (p.get("sku") or [])))
    print("属性       :", "; ".join("%s=%s" % (a["name"], a["value"]) for a in (p.get("attrs") or []))[:100])
    print("店铺       :", p.get("seller"))
    print("下载图片   :", len(result.get("images_downloaded") or []), "张")
    if result.get("warnings"):
        print("警告       :")
        for w in result["warnings"]:
            print("  -", w)
    return result_path


def main():
    ap = argparse.ArgumentParser(description="淘宝商品详情页简易抓取测试（仅供个人测试）")
    ap.add_argument("source", nargs="?", help="淘宝商品ID或商品详情页URL")
    ap.add_argument("--local", help="解析本地保存的淘宝商品页HTML")
    ap.add_argument("--sample", action="store_true", help="用内置样例页离线跑通解析管线")
    ap.add_argument("--out", default="output", help="输出目录（默认 output）")
    ap.add_argument("--download-images", action="store_true", help="下载/复制提取到的图片")
    args = ap.parse_args()
    run(args)


if __name__ == "__main__":
    main()