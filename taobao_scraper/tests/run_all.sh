#!/usr/bin/env bash
# 一键测试：语法检查 + 本地解析兜底通道 + jsdom 逻辑测试 + 接收服务单元测试
# 用法：bash tests/run_all.sh （在 taobao_scraper 目录下执行）
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

fail() { echo "  [FAIL] $1"; exit 1; }
ok() { echo "  [ok] $1"; }

# 1) Python 语法检查
echo "[1/5] Python 语法检查"
python -m py_compile taobao_scraper.py receiver_server.py tests/test_receiver.py && ok "py_compile" || fail "py_compile"

# 2) 油猴脚本语法检查
echo "[2/5] 油猴脚本语法检查"
node --check userscript/taobao_capture.user.js && ok "node --check" || fail "node --check"

# 3) 本地解析兜底通道：--sample 与 --local 产出 product 一致
echo "[3/5] 本地解析兜底通道（--sample vs --local）"
TMP="$ROOT/.tmp_test"
rm -rf "$TMP"
mkdir -p "$TMP"
python taobao_scraper.py --sample --out "$TMP/sample_out" >/dev/null 2>&1 || fail "taobao_scraper --sample"
python taobao_scraper.py --local "$TMP/sample_out/sample_page.html" --out "$TMP/local_out" >/dev/null 2>&1 || fail "taobao_scraper --local"
python -c "
import json, sys
a = json.load(open(sys.argv[1], encoding='utf-8'))
b = json.load(open(sys.argv[2], encoding='utf-8'))
pa, pb = a['product'], b['product']
assert pa['title'] == pb['title'], 'title mismatch'
assert pa['sku'] == pb['sku'], 'sku mismatch'
assert pa['attrs'] == pb['attrs'], 'attrs mismatch'
assert pa['seller'] == pb['seller'], 'seller mismatch'
print('  [ok] --sample 与 --local 的 product 一致（标题/SKU/属性/店铺）')
" "$TMP/sample_out/result.json" "$TMP/local_out/result.json" || fail "本地兜底一致性比对"
# 顺手把最新样例页拷回 output_sample，保持样例与代码同版
cp "$TMP/sample_out/sample_page.html" output_sample/sample_page.html
cp "$TMP/sample_out/result.json" output_sample/result.json
cp "$TMP/sample_out/images/"* output_sample/images/ 2>/dev/null || true
ok "样例输出已同步到 output_sample"

# 4) jsdom 逻辑测试（含推送链路，连本地接收服务）
# 注意：油猴脚本硬编码推送 http://127.0.0.1:8811/api/import，接收服务必须起在 8811 才能跑通真实推送路径
echo "[4/5] jsdom 逻辑测试 + 推送链路"
[ -d tests/node_modules ] || (cd tests && npm install --no-audit --no-fund >/dev/null 2>&1) || fail "npm install jsdom"
python receiver_server.py --port 8811 --dir "$TMP/recv" >/dev/null 2>&1 &
RECV_PID=$!
cleanup() { kill "$RECV_PID" 2>/dev/null || true; }
trap cleanup EXIT
sleep 1
TB_RECEIVER_TEST=1 node tests/userscript_logic.test.js || fail "jsdom 逻辑测试"
kill "$RECV_PID" 2>/dev/null || true
wait "$RECV_PID" 2>/dev/null || true
trap - EXIT
ok "推送链路通过（接收服务已收到 JSON）"

# 5) 接收服务单元测试
echo "[5/5] 接收服务单元测试"
python -m unittest discover -s tests -p "test_*.py" || fail "接收服务单元测试"

rm -rf "$TMP"
echo ""
echo "全部测试通过 ✔"