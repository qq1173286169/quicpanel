#!/usr/bin/env bash
# 一条命令跑完 QuicPanel 的三套自测（演示模式，端口 8899）
#   bash tests/run_all.sh
set -u
cd "$(dirname "$0")/.." || exit 1

PORT=${QP_PORT:-8899}
BASE="https://127.0.0.1:$PORT"
fail=0

echo "== 启动演示实例（QP_DEMO=1，端口 $PORT）"
fuser -k "$PORT/tcp" 2>/dev/null
sleep 1
QP_DEMO=1 QP_CONSOLE_LOG=0 QP_PORT="$PORT" setsid python3 run.py > /tmp/qptest.log 2>&1 &
for i in $(seq 1 30); do
  curl -sk -m 2 "$BASE/api/health" >/dev/null 2>&1 && break
  sleep 1
done
curl -sk -m 2 "$BASE/api/health" >/dev/null 2>&1 || { echo "面板没起来，看 /tmp/qptest.log"; exit 1; }
echo "   ok"

echo
echo "== 1/3 接口冒烟（tests/smoke.sh）"
BASE="$BASE" bash tests/smoke.sh || fail=1

echo
echo "== 2/3 全链路自测（tests/e2e_test.py）"
BASE="$BASE" python3 tests/e2e_test.py || fail=1

echo
echo "== 3/3 浏览器走查（tests/ui_walk.py）"
BASE="$BASE" python3 tests/ui_walk.py || fail=1

echo
if [ "$fail" = "0" ]; then echo "三套全过 🎉"; else echo "有失败项，明细见 tests/*_last.log"; fi
exit "$fail"
