#!/usr/bin/env bash
# 一条龙升级 nginx 的编译底座：OpenSSL（3.5 线最新）+ PCRE2（最新）+ 重编 nginx。
# 面板「更新」页的「升级工具链」按钮就是调这个；也可以自己登 SSH 跑。
#
# 用法： bash install_toolchain.sh [openssl版本] [pcre2版本] [nginx版本]
#       三个参数都可省，省了就各取官网最新
set -euo pipefail
cd "$(dirname "$0")" && . ./lib.sh
need_root

SSL_VER="${1:-}"
PCRE_VER="${2:-}"
NGX_VER="${3:-}"

progress 3 "步骤 1/3：OpenSSL（3.5 稳定线最新）"
bash "$(dirname "$0")/install_openssl.sh" $SSL_VER

progress 40 "步骤 2/3：PCRE2（最新，带 JIT）"
bash "$(dirname "$0")/install_pcre2.sh" $PCRE_VER

progress 70 "步骤 3/3：用新底座重编 nginx（含 HTTP/3）"
if [ -n "$NGX_VER" ]; then
    bash "$(dirname "$0")/install_nginx_http3.sh" --version "$NGX_VER"
else
    bash "$(dirname "$0")/install_nginx_http3.sh"
fi

progress 100 "工具链升级完成"
nginx -V 2>&1 | grep -E 'nginx version|built with OpenSSL' | sed 's/^/  /'
say "记得回站点页确认 HTTP/3 仍是绿的（证书、UDP 443、Alt-Svc）"
