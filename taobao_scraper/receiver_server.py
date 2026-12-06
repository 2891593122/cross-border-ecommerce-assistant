#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地接收服务：接收油猴脚本推送的淘宝商品 JSON，落盘到 imported/ 并维护 index.jsonl。

仅用于个人测试。启动：
    python receiver_server.py                 # 默认 127.0.0.1:8811，保存到 ./imported
    python receiver_server.py --port 8811 --dir imported --download-images

配合油猴脚本「发送到本地」按钮使用（脚本默认推送 http://127.0.0.1:8811/api/import）。
"""
import argparse
import datetime
import http.server
import json
import os
import re
import sys
import urllib.request

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8811
DEFAULT_DIR = "imported"

FETCH_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
    "Referer": "https://item.taobao.com/",
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
}


def safe_name(s):
    return re.sub(r"[^0-9A-Za-z_\u4e00-\u9fa5-]", "_", str(s or ""))[:64]


def now_str():
    return datetime.datetime.now().strftime("%Y%m%d_%H%M%S")


class ImportHandler(http.server.BaseHTTPRequestHandler):
    server_version = "TaobaoImportReceiver/1.0"
    save_dir = os.path.abspath(DEFAULT_DIR)
    download_images = False

    # ---- 基础响应 ----
    def _send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        sys.stderr.write("[receiver] %s\n" % (format % args))

    # ---- 路由 ----
    def do_OPTIONS(self):
        self._send_json(200, {"ok": True})

    def do_GET(self):
        if self.path.startswith("/health"):
            self._send_json(200, {"ok": True, "service": "taobao-import-receiver", "time": now_str()})
            return
        self._send_json(404, {"ok": False, "error": "not found", "path": self.path})

    def do_POST(self):
        if not self.path.startswith("/api/import"):
            self._send_json(404, {"ok": False, "error": "not found", "path": self.path})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > 5 * 1024 * 1024:
            self._send_json(400, {"saved": False, "error": "body 为空或超过 5MB 限制"})
            return
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json(400, {"saved": False, "error": "JSON 解析失败"})
            return

        # 顶层 schema 校验：meta + product（与 result.json 一致的最小集合）
        if not isinstance(payload, dict) or not isinstance(payload.get("product"), dict):
            self._send_json(400, {"saved": False, "error": "缺少 product 字段，schema 与 result.json 不一致"})
            return
        meta = payload.get("meta") or {}
        product = payload["product"]

        # 落盘
        save_dir = self.save_dir
        os.makedirs(save_dir, exist_ok=True)
        item_id = safe_name(meta.get("item_id") or "")
        ts = now_str()
        fname = "taobao_%s_%s.json" % (item_id or "unknown", ts)
        path = os.path.join(save_dir, fname)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

        # 目录（index.jsonl）
        catalog = os.path.join(save_dir, "index.jsonl")
        with open(catalog, "a", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {
                        "file": fname,
                        "received_at": ts,
                        "item_id": meta.get("item_id"),
                        "mode": meta.get("mode"),
                        "title": (product.get("title") or "")[:80],
                        "source": (meta.get("source") or "")[:200],
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )

        # 可选：尽力下载图片（跨域二进制在油猴侧仅交付 URL，下载放后端）
        downloaded = []
        if self.download_images:
            downloaded = self._download_images(product.get("images") or [], save_dir, fname)

        self._send_json(
            200,
            {
                "saved": True,
                "file": fname,
                "path": path,
                "images": len(product.get("images") or []),
                "images_downloaded": downloaded,
            },
        )

    def _download_images(self, image_urls, save_dir, fname):
        stem = os.path.splitext(fname)[0]
        img_dir = os.path.join(save_dir, stem + "_images")
        os.makedirs(img_dir, exist_ok=True)
        results = []
        for idx, url in enumerate(image_urls):
            if not str(url).startswith(("http://", "https://")):
                results.append({"index": idx, "url": url, "status": "skip-local"})
                continue
            ext = os.path.splitext(str(url).split("?")[0])[1] or ".jpg"
            if len(ext) > 5 or not ext.startswith("."):
                ext = ".jpg"
            target = os.path.join(img_dir, "img_%02d%s" % (idx, ext))
            try:
                req = urllib.request.Request(str(url), headers=FETCH_HEADERS)
                with urllib.request.urlopen(req, timeout=8) as resp:
                    if resp.status != 200:
                        results.append({"index": idx, "url": url, "status": "http-%d" % resp.status})
                        continue
                    data = resp.read()
                with open(target, "wb") as f:
                    f.write(data)
                results.append({"index": idx, "url": url, "file": os.path.basename(target), "status": "ok", "bytes": len(data)})
            except Exception as exc:
                results.append({"index": idx, "url": url, "status": "error", "error": str(exc)[:120]})
        return results


def main():
    ap = argparse.ArgumentParser(description="本地接收服务：接收油猴脚本推送的淘宝商品 JSON")
    ap.add_argument("--host", default=DEFAULT_HOST, help="监听地址（默认 127.0.0.1）")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help="监听端口（默认 8811）")
    ap.add_argument("--dir", default=DEFAULT_DIR, help="保存目录（默认 imported）")
    ap.add_argument("--download-images", action="store_true", help="接收后尽力下载主图到本地")
    args = ap.parse_args()

    save_dir = os.path.abspath(args.dir)
    os.makedirs(save_dir, exist_ok=True)
    ImportHandler.save_dir = save_dir
    ImportHandler.download_images = args.download_images
    server = http.server.ThreadingHTTPServer((args.host, args.port), ImportHandler)
    print("[receiver] 监听  http://%s:%d" % (args.host, args.port))
    print("[receiver] 保存到  %s" % save_dir)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[receiver] 已停止")


if __name__ == "__main__":
    main()