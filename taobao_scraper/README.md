# 淘宝商品详情页抓取（跨境电商运营助手 · 链接导入通道测试）

从淘宝/天猫商品详情页提取标题、文案、主图、SKU、属性、店铺，输出与 `result.json` 一致的结构化 JSON，供「跨境电商运营助手」翻译/标语/修正回流工作流消费。

## 两条通道

| 通道 | 场景 | 工具 |
| --- | --- | --- |
| 通道 1（主） | 已登录浏览器内一键抓取，弹窗预览、复制/下载/推送 | `userscript/taobao_capture.user.js`（Tampermonkey 油猴脚本） |
| 通道 2（兜底） | 无法用油猴时，另存网页后命令行解析 | `python taobao_scraper.py --local 页面.html` |

两条通道输出**同一 JSON schema**（product 字段完全一致），可直接对接同一后端。

---

## 通道 1：油猴脚本（主通道）

### 安装

1. 浏览器安装 Tampermonkey（Chrome/Edge 扩展商店）。
2. 打开 Tampermonkey 管理面板 →「添加新脚本」→ 清空默认内容 → 粘贴 `userscript/taobao_capture.user.js` 全文并保存；
   或把 `taobao_capture.user.js` 文件直接拖入浏览器扩展页安装。

### 使用

1. **先登录淘宝**（油猴在登录会话内抓取，这是唯一可靠通道；服务端直连会被 x5sec 会话墙拦截）。
2. 打开商品详情页：`item.taobao.com/item.htm?id=...`（天猫 `detail.tmall.com/item.htm?id=...` 也支持）。
3. 页面右下角出现橙色「抓取到助手」按钮 → 点击弹出预览面板：
   - 预览标题 / 价格 / 店铺 / 商品ID / 文案 / 主图缩略图 / SKU / 属性；
   - 按钮：**复制 JSON**、**下载 JSON**、**发送到本地**（需先启动接收服务）。
4. 图片在弹窗内以 URL 预览交付；二进制下载由本地接收服务或后端完成（浏览器跨域受限，油猴不直接下载大图）。

### 输出 JSON（与 `result.json` 完全一致）

```json
{
  "meta": {
    "fetched_at": "2026-10-24T16:00:26",
    "mode": "userscript",
    "source": "https://item.taobao.com/item.htm?id=520813250866",
    "item_id": "520813250866",
    "blocked": false
  },
  "product": {
    "title": "2026春季新款法式碎花连衣裙 ...",
    "sub_title": "法式温柔风碎花连衣裙，收腰高腰显瘦 ...",
    "price": "129.00",
    "images": ["https://img.alicdn.com/..."],
    "sku": [{"name": "颜色", "values": ["碎花白", "黑色", "雾霾蓝"]}],
    "attrs": [{"name": "材质", "value": "聚酯纤维"}],
    "seller": "法式轻奢自制旗舰店",
    "description": "法式温柔风碎花连衣裙 ..."
  },
  "warnings": []
}
```

> 提示：`descUrl` 详情长文案为异步加载，静态数据拿不到，脚本会写入 `warnings` 提示；标题/副标题/属性/摘要文案不受影响。

---

## 通道 2：本地解析兜底

无法用油猴脚本时的备选方案（已验证可用）：

1. 用**已登录**浏览器打开商品页 → 右键「另存为」→「网页，全部」→ 得到 `商品页.html` 及同名资源目录。
2. 命令行解析：

```bash
python taobao_scraper.py --local 商品页.html --out output --download-images
```

3. 输出 `output/result.json` + `output/images/`，schema 与通道 1 完全一致（`meta.mode` 为 `local`）。

其他模式：

```bash
# 在线抓取（仅供诊断：无登录会话会被淘宝会话墙拦截并如实报告）
python taobao_scraper.py 520813250866 --out output

# 内置样例页，离线跑通解析与图片管线
python taobao_scraper.py --sample --out output --download-images
```

---

## 本地接收服务（油猴「发送到本地」的目标）

```bash
# 默认监听 127.0.0.1:8811，保存到 ./imported
python receiver_server.py

# 接收后尽力下载主图到本地（alicdn 防盗链可能失败，属预期）
python receiver_server.py --download-images
```

- `POST /api/import`：接收油猴推送的 JSON，校验 `meta + product` 顶层 schema 后落盘为 `imported/taobao_<item_id>_<时间戳>.json`，并追加目录 `imported/index.jsonl`。
- `GET /health`：健康检查。
- 油猴脚本顶部 `ENDPOINT` 修改端口时，接收服务需在相同端口启动。

---

## 测试

```bash
bash tests/run_all.sh
```

覆盖（全部已通过）：

1. Python 语法检查（`py_compile`）。
2. 油猴脚本 JS 语法检查（`node --check`）。
3. **本地兜底一致性**：`--sample` 与 `--local` 解析同一页面，product 的标题/SKU/属性/店铺逐字段一致。
4. **jsdom 逻辑测试**（`tests/userscript_logic.test.js`）：
   - 样例页提取与 Python `result.json` 逐字段一致；
   - 旧布局（`__INIT_DATA__.attrs` 在顶层）属性兜底；
   - 纯 DOM 兜底（无 `__INIT_DATA__`）；
   - 真实推送链路：点击「发送到本地」→ GM_xmlhttpRequest → 接收服务，返回 `saved=true`。
5. **接收服务单元测试**（`tests/test_receiver.py`）：health / 油猴形状导入 / Python 形状导入 / 非法 JSON / 缺 product / 空 body / 目录写入。

依赖：Python 3、Node 18+ 与 npm（仅测试用；首次运行自动 `npm install jsdom`），运行抓取需要 `pip install -r requirements.txt`。

---

## 字段对照

| 抓取字段 | 解析来源 |
| --- | --- |
| 标题 | `h1.tb-main-title` / meta og:title / `__INIT_DATA__.itemInfoModel.title` |
| 副标题/文案 | `itemInfoModel.subTitle` / meta description |
| 价格 | `itemInfoModel.priceInfo` / `.tm-price` |
| 主图 | `itemInfoModel.images` / `img[data-src]`（alicdn） |
| SKU | `itemInfoModel.skuBase.props` |
| 属性 | `itemInfoModel.attrs`（兼容 `__INIT_DATA__.attrs` 旧布局） |
| 店铺 | `sellerInfoModel.title` |

## 测试结论（2026-10-24 实测）

| 通道 | 结果 |
| --- | --- |
| `item.taobao.com/item.htm?id=`（PC 详情页直连） | 被拦截：返回登录跳转壳页，`x-sec-reason: FAIL_SYS_SESSION_EXPIRED` |
| H5 详情页 `h5.m.taobao.com` | 返回 JS 壳，商品数据需执行脚本后经 mtop 接口异步加载 |
| mtop.taobao.detail.getdetail 接口 | 被同一会话墙拦截（x5sec） |
| **油猴脚本（登录态）** | **本仓库主通道，已通过 jsdom 逻辑测试与推送链路测试** |
| **另存页面 + `--local` 解析** | **已验证可用，作为兜底通道** |
| 淘宝开放平台官方 API | 需 AppKey/Secret，合规但需申请权限 |

> 合规提示：仅供个人测试与自有商品使用，遵守平台规则，勿用于大规模爬取或商业竞争用途。