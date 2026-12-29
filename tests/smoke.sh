#!/usr/bin/env bash
# QuicPanel 接口冒烟测试（跑在演示模式实例上，不会动真实系统）
#
#   QP_DEMO=1 QP_PORT=8899 python3 -m uvicorn app.main:app --port 8899 &
#   bash tests/smoke.sh                       # 默认 http://127.0.0.1:8899
#   BASE=http://127.0.0.1:8899 PASS=xxx bash tests/smoke.sh
set -uo pipefail

BASE="${BASE:-http://127.0.0.1:8899}"
CURL="curl -sk"          # 面板开了 HTTPS 时 curl 需要 -k（自签证书）
JAR="$(mktemp)"
H='X-Requested-With: QuicPanel'
pass=0; fail=0

ok()   { pass=$((pass+1)); printf '  \033[32m✓\033[0m %s\n' "$1"; }
bad()  { fail=$((fail+1)); printf '  \033[31m✗\033[0m %s\n' "$1"; }
check(){ # check <名字> <实际> <期望子串>
    case "$2" in *"$3"*) ok "$1" ;; *) bad "$1（期望包含 $3，实际 ${2:0:160}）" ;; esac
}

if [ -z "${PASS:-}" ]; then
    f="$(dirname "$0")/../demo/server/panel/initial_password.txt"
    [ -f "$f" ] && PASS="$(awk '/初始口令/{print $2}' "$f")"
fi
[ -n "${PASS:-}" ] || { echo "缺少口令：设置 PASS=... 或先跑演示实例"; exit 1; }

echo "== 健康检查"
check "GET /api/health" "$($CURL "$BASE/api/health")" '"ok"'

echo "== 登录"
code=$($CURL -o /tmp/_qp_login -w '%{http_code}' -c "$JAR" -X POST "$BASE/api/login" \
    -H 'Content-Type: application/json' -H "$H" \
    -d "{\"username\":\"admin\",\"password\":\"$PASS\"}")
check "POST /api/login" "$code" "200"
check "未知 /api 路径返回 JSON 404" "$($CURL -b "$JAR" "$BASE/api/nope")" '"detail"'
check "GET /api/me" "$($CURL -b "$JAR" "$BASE/api/me")" '"user"'

echo "== 未授权访问被拒"
check "无 cookie 拿站点列表应 401" \
    "$($CURL -o /dev/null -w '%{http_code}' "$BASE/api/sites")" "401"

echo "== 写操作缺 CSRF 头被拒"
check "无 X-Requested-With 应 403" \
    "$($CURL -o /dev/null -w '%{http_code}' -b "$JAR" -X POST "$BASE/api/nginx/reload")" "403"

echo "== 概览与版本"
check "GET /api/overview" "$($CURL -b "$JAR" "$BASE/api/overview")" '"cpu"'
check "GET /api/nginx 带 http_v3" "$($CURL -b "$JAR" "$BASE/api/nginx")" '"http_v3"'
check "GET /api/php 有版本列表" "$($CURL -b "$JAR" "$BASE/api/php")" '"versions"'
check "GET /api/mysql" "$($CURL -b "$JAR" "$BASE/api/mysql")" '"version"'
check "GET /api/updates 不推降级" "$($CURL -b "$JAR" "$BASE/api/updates")" '"updates"'

echo "== 伪静态"
RW="$($CURL -b "$JAR" "$BASE/api/sites/1/rewrite")"
check "GET /api/sites/1/rewrite" "$RW" '"presets"'
code=$($CURL -o /dev/null -w '%{http_code}' -b "$JAR" -X POST "$BASE/api/sites/1/rewrite/preset" \
    -H 'Content-Type: application/json' -H "$H" -d '{"preset":"laravel"}')
check "POST 切伪静态 laravel" "$code" "200"
check "回读为 laravel" "$($CURL -b "$JAR" "$BASE/api/sites/1/rewrite")" 'laravel'
$CURL -o /dev/null -b "$JAR" -X POST "$BASE/api/sites/1/rewrite/preset" \
    -H 'Content-Type: application/json' -H "$H" -d '{"preset":"wordpress"}'

echo "== 优化参数"
check "GET /api/optimize" "$($CURL -b "$JAR" "$BASE/api/optimize")" '"sections"'
check "POST 应用 high 档" "$($CURL -b "$JAR" -X POST "$BASE/api/optimize/preset" \
    -H 'Content-Type: application/json' -H "$H" -d '{"name":"high"}')" '"ok"'

echo "== Redis"
check "GET /api/redis" "$($CURL -b "$JAR" "$BASE/api/redis")" '"conf_keys"'
check "GET /api/redis/config" "$($CURL -b "$JAR" "$BASE/api/redis/config")" '"values"'
check "POST 改 Redis 参数" "$($CURL -b "$JAR" -X POST "$BASE/api/redis/config" \
    -H 'Content-Type: application/json' -H "$H" -d '{"values":{"maxmemory":"256mb"}}')" '"ok"'
check "POST 改 Redis 密码" "$($CURL -b "$JAR" -X POST "$BASE/api/redis/password" \
    -H 'Content-Type: application/json' -H "$H" -d '{"password":"Smoke_Test_2026"}')" '"password"'

echo "== 面板自身设置"
check "GET /api/settings 带 panel 段" "$($CURL -b "$JAR" "$BASE/api/settings")" '"panel"'
check "POST 改安全入口" "$($CURL -b "$JAR" -X POST "$BASE/api/settings/panel" \
    -H 'Content-Type: application/json' -H "$H" -d '{"entry":"qp_smoke01"}')" '"restart_required"'
check "入口非法被拒（422/400）" "$($CURL -o /dev/null -w '%{http_code}' -b "$JAR" \
    -X POST "$BASE/api/settings/panel" -H 'Content-Type: application/json' -H "$H" \
    -d '{"entry":"api"}')" "400"
check "恢复入口为空" "$($CURL -b "$JAR" -X POST "$BASE/api/settings/panel" \
    -H 'Content-Type: application/json' -H "$H" -d '{"entry":""}')" '"ok"'
check "改用户名到 cxsmoke" "$($CURL -b "$JAR" -X POST "$BASE/api/settings/account" \
    -H 'Content-Type: application/json' -H "$H" -d '{"username":"cxsmoke"}')" 'cxsmoke'
check "改回 admin" "$($CURL -b "$JAR" -X POST "$BASE/api/settings/account" \
    -H 'Content-Type: application/json' -H "$H" -d '{"username":"admin"}')" '"admin"'

echo "== MySQL 改密"
check "root 口令" "$($CURL -b "$JAR" -X POST "$BASE/api/mysql/root-password" \
    -H 'Content-Type: application/json' -H "$H" -d '{"password":"Root_Smoke_2026"}')" '"ok"'
check "库用户口令" "$($CURL -b "$JAR" -X POST "$BASE/api/mysql/databases/1/password" \
    -H 'Content-Type: application/json' -H "$H" -d '{"password":"Db_Smoke_2026"}')" '"ok"'
check "错误原口令被拒" "$($CURL -b "$JAR" -X POST "$BASE/api/password" \
    -H 'Content-Type: application/json' -H "$H" -d '{"old":"bad","new":"Whatever123"}')" '原口令不对'

echo "== 打包 App"
check "GET /api/app 环境自检" "$($CURL -b "$JAR" "$BASE/api/app")" '"tools"'
check "包名非法被拒" "$($CURL -b "$JAR" -X POST "$BASE/api/app/build" \
    -H 'Content-Type: application/json' -H "$H" \
    -d '{"name":"T","url":"https://a.com","pkg":"Bad-Pkg","version":"1.0.0","version_code":1}')" '包名'
check "缺站点地址被拒" "$($CURL -b "$JAR" -X POST "$BASE/api/app/build" \
    -H 'Content-Type: application/json' -H "$H" \
    -d '{"name":"T","url":"blog","pkg":"com.a.b","version":"1.0.0","version_code":1}')" '站点地址'
check "乱码图标被拒" "$($CURL -b "$JAR" -X POST "$BASE/api/app/icon" -H "$H" \
    -F 'file=@/etc/hostname;filename=x.png')" 'PNG'
check "启动打包任务" "$($CURL -b "$JAR" -X POST "$BASE/api/app/build" \
    -H 'Content-Type: application/json' -H "$H" \
    -d '{"name":"Smoke App","url":"https://blog.example.com","pkg":"com.example.smoke","version":"1.0.0","version_code":1}')" '"task_id"'
check "GET /api/app 带产物列表" "$($CURL -b "$JAR" "$BASE/api/app")" '"apps"'

echo "== 组件清单与升级"
check "GET /api/components 有 openssl/pcre2" "$($CURL -b "$JAR" "$BASE/api/components")" '"pcre2"'
check "Redis 升级不再报不支持" "$($CURL -b "$JAR" -X POST "$BASE/api/updates/component" \
    -H 'Content-Type: application/json' -H "$H" -d '{"kind":"redis"}')" '"task_id"'
check "工具链升级可启动" "$($CURL -b "$JAR" -X POST "$BASE/api/updates/component" \
    -H 'Content-Type: application/json' -H "$H" -d '{"kind":"toolchain"}')" '"task_id"'
check "未知组件被拒" "$($CURL -s -o /dev/null -w '%{http_code}' -b "$JAR" -X POST "$BASE/api/updates/component" \
    -H 'Content-Type: application/json' -H "$H" -d '{"kind":"foo"}')" '400'

echo "== WAF"
check "GET /api/waf" "$($CURL -b "$JAR" "$BASE/api/waf")" '"presets"'
check "开启站点防护" "$($CURL -b "$JAR" -X POST "$BASE/api/waf/site" \
    -H 'Content-Type: application/json' -H "$H" -d '{"name":"blog","on":true,"wp":true}')" '"ok"'
check "切到严格预设" "$($CURL -b "$JAR" -X POST "$BASE/api/waf/settings" \
    -H 'Content-Type: application/json' -H "$H" -d '{"preset":"strict"}')" '"ok"'
check "防护模式可切 log" "$($CURL -b "$JAR" -X POST "$BASE/api/waf/settings" \
    -H 'Content-Type: application/json' -H "$H" -d '{"mode":"log"}')" '"ok"'
check "恢复 wp + block" "$($CURL -b "$JAR" -X POST "$BASE/api/waf/settings" \
    -H 'Content-Type: application/json' -H "$H" -d '{"preset":"wp","mode":"block","enabled":true}')" '"ok"'
check "关掉一条规则" "$($CURL -b "$JAR" -X POST "$BASE/api/waf/rule" \
    -H 'Content-Type: application/json' -H "$H" -d '{"id":"sqli_sleep","on":false}')" '"ok"'
check "再打开" "$($CURL -b "$JAR" -X POST "$BASE/api/waf/rule" \
    -H 'Content-Type: application/json' -H "$H" -d '{"id":"sqli_sleep","on":true}')" '"ok"'
check "自定义规则拒绝 \$ 号" "$($CURL -s -o /dev/null -w '%{http_code}' -b "$JAR" -X POST "$BASE/api/waf/rule/add" \
    -H 'Content-Type: application/json' -H "$H" -d '{"name":"bad","target":"uri","pattern":"^/x$"}')" '400'
check "加自定义规则" "$($CURL -b "$JAR" -X POST "$BASE/api/waf/rule/add" \
    -H 'Content-Type: application/json' -H "$H" \
    -d '{"name":"Smoke 路径","target":"uri","pattern":"^/smoke-blocked"}')" '"id"'
check "白名单保存" "$($CURL -b "$JAR" -X POST "$BASE/api/waf/whitelist" \
    -H 'Content-Type: application/json' -H "$H" -d '{"ips":["10.0.0.1"],"urls":["/pay/notify"]}')" '"ok"'
check "日志接口" "$($CURL -b "$JAR" "$BASE/api/waf/logs?site=blog&lines=10")" '"items"'
check "规则自测命中" "$($CURL -b "$JAR" -X POST "$BASE/api/waf/test" \
    -H 'Content-Type: application/json' -H "$H" -d '{"name":"blog"}')" '"blocked":true'

echo "== WAF · Cloudflare 化"
check "开盾 1 小时" "$($CURL -b "$JAR" -X POST "$BASE/api/waf/shield" \
    -H 'Content-Type: application/json' -H "$H" -d '{"on":true,"hours":1}')" '"on":true'
check "盾已生效（GET 回显）" "$($CURL -b "$JAR" "$BASE/api/waf")" '"left_min":60'
check "关盾" "$($CURL -b "$JAR" -X POST "$BASE/api/waf/shield" \
    -H 'Content-Type: application/json' -H "$H" -d '{"on":false}')" '"ok"'
check "自动封禁参数保存" "$($CURL -b "$JAR" -X POST "$BASE/api/waf/autoban" \
    -H 'Content-Type: application/json' -H "$H" \
    -d '{"on":true,"threshold":20,"window_min":10,"ban_min":30}')" '"ok"'
check "自动封禁立即扫描" "$($CURL -b "$JAR" -X POST "$BASE/api/waf/autoban/run" \
    -H 'Content-Type: application/json' -H "$H" -d '{}')" '"ok"'
check "手动封禁 IP" "$($CURL -b "$JAR" -X POST "$BASE/api/waf/blacklist" \
    -H 'Content-Type: application/json' -H "$H" -d '{"action":"add","ip":"198.51.100.99"}')" '"ok"'
check "封禁名单里有它" "$($CURL -b "$JAR" "$BASE/api/waf")" '198.51.100.99'
check "解封" "$($CURL -b "$JAR" -X POST "$BASE/api/waf/blacklist" \
    -H 'Content-Type: application/json' -H "$H" -d '{"action":"unban","ip":"198.51.100.99"}')" '"ok"'
check "清空名单" "$($CURL -b "$JAR" -X POST "$BASE/api/waf/blacklist" \
    -H 'Content-Type: application/json' -H "$H" -d '{"action":"clear"}')" '"ok"'
check "拦截页预览 403" "$($CURL -b "$JAR" "$BASE/api/waf/preview?kind=403")" '访问被拦截'
check "验证页预览 511" "$($CURL -b "$JAR" "$BASE/api/waf/preview?kind=challenge")" '正在进行安全验证'
check "限速页预览 429" "$($CURL -b "$JAR" "$BASE/api/waf/preview?kind=429")" '请求有点太频繁了'

echo "== 任务"
check "GET /api/tasks" "$($CURL -b "$JAR" "$BASE/api/tasks")" '"tasks"'


echo
echo "== 监控报表"
check "GET /api/report" "$($CURL -b "$JAR" "$BASE/api/report?site=blog&hours=24")" '"accuracy"'
check "报表有 KPI" "$($CURL -b "$JAR" "$BASE/api/report?site=blog&hours=24")" '"kpi"'
check "报表有 URL 热度榜" "$($CURL -b "$JAR" "$BASE/api/report?site=blog&hours=24")" '"hot_urls"'
check "热度榜带排名" "$($CURL -b "$JAR" "$BASE/api/report?site=blog&hours=24")" '"rank"'
check "报表有来源分类" "$($CURL -b "$JAR" "$BASE/api/report?site=blog&hours=24")" '"搜索引擎"'
check "报表有不存在的站点 404" "$($CURL -b "$JAR" -o /dev/null -w '%{http_code}' "$BASE/api/report?site=nope&hours=24")" '404'
check "GET /api/report/geo" "$($CURL -b "$JAR" "$BASE/api/report/geo")" '"provider"'
check "POST /api/report/geo 存 12h 缓存" "$($CURL -b "$JAR" -X POST "$BASE/api/report/geo" \
    -H 'Content-Type: application/json' -H "$H" -d '{"provider":"ip-api","ttl_hours":12}')" '"ok"'
check "GET /api/stats 探针状态" "$($CURL -b "$JAR" "$BASE/api/stats")" '"sites"'
check "POST /api/stats 关探针" "$($CURL -b "$JAR" -X POST "$BASE/api/stats" \
    -H 'Content-Type: application/json' -H "$H" -d '{"site":"blog","on":false}')" '"ok"'
check "POST /api/stats 开探针" "$($CURL -b "$JAR" -X POST "$BASE/api/stats" \
    -H 'Content-Type: application/json' -H "$H" -d '{"site":"blog","on":true}')" '"ok"'
check "探针脚本可以公开取" "$($CURL "$BASE/__qp_stat.js")" '__qp_stat'
check "探针上报接口免登录" "$($CURL -X POST "$BASE/api/stat/hit?site=blog" \
    -H 'Content-Type: application/json' -d '{"e":"pv","vid":"smoke","sid":"s","path":"/smoke"}')" '"ok"'
check "清空探针数据" "$($CURL -b "$JAR" -X POST "$BASE/api/stats/purge" \
    -H 'Content-Type: application/json' -H "$H" -d '{"site":"blog"}')" '"ok"'

echo "== 扫码登录 / API 令牌"
QR="$($CURL "$BASE/api/qr/new")"
check "GET /api/qr/new 出码" "$QR" '"svg"'
QID="$(printf '%s' "$QR" | sed -n 's/.*"id":"\([^"]*\)".*/\1/p')"
QK="$(printf '%s' "$QR" | sed -n 's/.*"secret":"\([^"]*\)".*/\1/p')"
check "手机确认页可打开" "$($CURL -o /dev/null -w '%{http_code}' "$BASE/qr/$QID?k=$QK")" '200'
check "扫码确认（App 模式）" "$($CURL -X POST "$BASE/api/qr/confirm" \
    -H 'Content-Type: application/json' -H "$H" \
    -d "{\"id\":\"$QID\",\"k\":\"$QK\",\"api\":true,\"username\":\"admin\",\"password\":\"$PASS\"}")" '"token"'
check "轮询已确认" "$($CURL "$BASE/api/qr/poll?id=$QID&k=$QK")" '"approved"'
check "列表里有令牌" "$($CURL -b "$JAR" "$BASE/api/tokens")" '"items"'
check "错误令牌被拒" "$($CURL -o /dev/null -w '%{http_code}' -H 'Authorization: Bearer qp_bogus' "$BASE/api/sites")" '401'

rm -f "$JAR" /tmp/_qp_login
echo
printf '通过 %d / %d\n' "$pass" "$((pass+fail))"
[ "$fail" -eq 0 ] || exit 1
