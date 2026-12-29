#!/usr/bin/env bash
# 把 OpenSSL 3.5 线的最新版编译装到 /www/server/openssl/<版本>，并给 nginx 用。
# 为什么要自己编：Ubuntu 22.04 自带 3.0.2、24.04 自带 3.0.13，都没有 HTTP/3 原生 QUIC 接口，
# nginx 的 ssl_early_data（0-RTT）也就用不上。3.5.x 才有完整 QUIC API。
#
# 用法： bash install_openssl.sh [版本]
#       不指定版本时从 openssl.org 官方列表取 3.5 线最新
set -euo pipefail

cd "$(dirname "$0")" && . ./lib.sh

ROOT="${QP_OPENSSL_ROOT:-/www/server/openssl}"
SERIES="${QP_OPENSSL_SERIES:-3.5}"       # 只跟 3.5 稳定线，4.x 目前 nginx 还没适配

probe_latest() {
    curl -fsSL --max-time 20 https://www.openssl.org/source/ 2>/dev/null \
        | grep -oE "openssl-${SERIES//./\\.}\.[0-9]+\.tar\.gz" \
        | sed 's/openssl-//; s/\.tar\.gz//' \
        | sort -uV | tail -1
}

VER="${1:-}"
[ -n "$VER" ] || VER="$(probe_latest || true)"
[ -n "$VER" ] || die "探测不到 OpenSSL 最新版，请显式指定：bash install_openssl.sh 3.5.10"

PREFIX="$ROOT/$VER"
FILE="openssl-${VER}.tar.gz"
progress 5 "OpenSSL ${VER}（3.5 稳定线最新）"

if [ -x "$PREFIX/bin/openssl" ]; then
    say "已安装 $PREFIX，跳过编译"
    ln -sfn "$VER" "$ROOT/current"
    exit 0
fi

need_root
pkg_install build-essential perl

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT

progress 15 "下载源码（官方源，sha256 校验）"
fetch "https://www.openssl.org/source/${FILE}" "$TMP/$FILE"
SHA="$(curl -fsSL --max-time 15 "https://www.openssl.org/source/${FILE}.sha256" 2>/dev/null | awk '{print $1}' || true)"
verify_sha256 "$TMP/$FILE" "$SHA"

progress 30 "Configure（shared，不编译测试用例）"
tar -xzf "$TMP/$FILE" -C "$TMP"
cd "$TMP/openssl-${VER}"
./Configure --prefix="$PREFIX" --libdir=lib shared zlib no-tests \
    >/dev/null 2>&1 || die "Configure 失败"

progress 45 "编译（make -j$(nproc)，通常 3-6 分钟）"
make -j"$(nproc)" >/dev/null 2>&1 || die "编译失败"
make install_sw >/dev/null 2>&1 || die "安装失败"

progress 90 "登记动态库路径"
echo "$PREFIX/lib" > /etc/ld.so.conf.d/quicpanel-openssl.conf
ldconfig
mkdir -p "$ROOT"
ln -sfn "$VER" "$ROOT/current"

progress 100 "完成"
LD_LIBRARY_PATH="$PREFIX/lib" "$PREFIX/bin/openssl" version
echo "OPENSSL=$VER"
echo "PREFIX=$PREFIX"
echo "CURRENT=$ROOT/current"
