#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地接收服务（receiver_server.py）单元测试。

在进程内启动一个临时接收服务，验证：
  - GET /health 健康检查
  - POST /api/import 油猴形状的 JSON（userscript 模式）→ 落盘 + 目录写入
  - POST /api/import Python 形状的 JSON（含 images_downloaded）→ 照样兼容
  - POST 非法 JSON / 缺 product → 400
  - POST 空 body → 400

运行：python -m unittest discover -s tests -p "test_*.py"
"""
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import receiver_server  # noqa: E402


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class ReceiverServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="receiver_test_")
        cls.port = free_port()
        receiver_server.ImportHandler.save_dir = cls.tmp
        receiver_server.ImportHandler.download_images = False
        cls.server = receiver_server.http.server.ThreadingHTTPServer(
            ("127.0.0.1", cls.port), receiver_server.ImportHandler
        )
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        import shutil

        shutil.rmtree(cls.tmp, ignore_errors=True)

    def post(self, payload):
        req = urllib.request.Request(
            self.base + "/api/import",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def post_raw(self, raw):
        req = urllib.request.Request(
            self.base + "/api/import",
            data=raw,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8")

    def test_health(self):
        with urllib.request.urlopen(self.base + "/health", timeout=5) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(body["ok"])

    def test_import_userscript_shape(self):
        payload = {
            "meta": {
                "fetched_at": "2026-10-24T16:10:00",
                "mode": "userscript",
                "source": "https://item.taobao.com/item.htm?id=520813250866",
                "item_id": "520813250866",
                "blocked": False,
            },
            "product": {
                "title": "测试商品标题",
                "sub_title": "测试副标题",
                "price": "99.00",
                "images": ["https://img.alicdn.com/imgs/a.jpg"],
                "sku": [{"name": "颜色", "values": ["红", "蓝"]}],
                "attrs": [{"name": "材质", "value": "棉"}],
                "seller": "测试店铺",
                "description": "测试描述",
            },
            "warnings": [],
        }
        status, body = self.post(payload)
        self.assertEqual(status, 200)
        self.assertTrue(body["saved"])
        saved_path = os.path.join(self.tmp, body["file"])
        self.assertTrue(os.path.exists(saved_path), saved_path)
        with open(saved_path, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["product"]["title"], "测试商品标题")
        self.assertEqual(saved["meta"]["mode"], "userscript")

    def test_import_python_shape(self):
        # Python taobao_scraper.py 的 result.json 形状（含 images_downloaded），接收服务应兼容
        payload = {
            "meta": {"fetched_at": "2026-10-24T16:11:00", "mode": "local", "source": "/tmp/x.html", "item_id": None, "blocked": False},
            "product": {
                "title": "Python 通道商品",
                "sub_title": "",
                "price": "",
                "images": [],
                "sku": [],
                "attrs": [],
                "seller": "",
                "description": "",
            },
            "images_downloaded": [],
            "warnings": [],
        }
        status, body = self.post(payload)
        self.assertEqual(status, 200)
        self.assertTrue(body["saved"])

    def test_import_invalid_json(self):
        status, text = self.post_raw(b"{not-json")
        self.assertEqual(status, 400)
        self.assertIn("JSON 解析失败", text)

    def test_import_missing_product(self):
        status, text = self.post_raw(json.dumps({"meta": {}}).encode("utf-8"))
        self.assertEqual(status, 400)
        self.assertIn("product", text)

    def test_import_empty_body(self):
        status, text = self.post_raw(b"")
        self.assertEqual(status, 400)

    def test_catalog_written(self):
        # 与顺序无关：本测试自行导入一条，再断言目录被写入
        payload = {
            "meta": {"fetched_at": "2026-10-24T16:12:00", "mode": "userscript", "source": "https://example.com/x", "item_id": "9", "blocked": False},
            "product": {"title": "目录测试", "sub_title": "", "price": "", "images": [], "sku": [], "attrs": [], "seller": "", "description": ""},
            "warnings": [],
        }
        status, body = self.post(payload)
        self.assertEqual(status, 200)
        self.assertTrue(body["saved"])
        catalog = os.path.join(self.tmp, "index.jsonl")
        self.assertTrue(os.path.exists(catalog))
        with open(catalog, encoding="utf-8") as f:
            lines = [l for l in f if l.strip()]
        self.assertGreaterEqual(len(lines), 1)
        self.assertIn("目录测试", lines[-1])


if __name__ == "__main__":
    unittest.main(verbosity=2)