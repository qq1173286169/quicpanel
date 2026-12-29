#!/usr/bin/env bash
# 把 PCRE2 最新版编译装到 /www/server/pcre2/<版本>，nginx 用它做正则引擎（带 JIT）。
# 系统自带的 libpcre2 往往落后好几个版本（Ubuntu 22.04 是 10.39），这里跟官方 releases 最新。
#
# 用法： bash install_pcre2.sh [版本]     不指定时取 GitHub releases 最新
set -euo pipefail

cd "$(dirname "$0")" && . ./lib.sh

ROOT="${QP_PCRE2_ROOT:-/www/server/pcre2}"
REPO="PCRE2Project/pcre2"

probe_latest() {
    # releases/latest 会 302 到具体 tag：.../releases/tag/pcre2-10.50
    local loc
    loc="$(curl -sI --max-time 20 "https://github.com/${REPO}/releases/latest" 2>/dev/null \
           | awk 'BEGIN{IGNORECASE=1} /^location:/{print $2}' | tr -d '\r' | tail -1)"
    echo "$loc" | grep -oE 'pcre2-[0-9.]+$' | sed 's/pcre2-//'
}

VER="${1:-}"
[ -n "$VER" ] || VER="$(probe_latest || true)"
[ -n "$VER" ] || die "探测不到 PCRE2 最新版，请显式指定：bash install_pcre2.sh 10.50"

PREFIX="$ROOT/$VER"
FILE="pcre2-${VER}.tar.gz"
progress 5 "PCRE2 ${VER}"

if [ -x "$PREFIX/lib/libpcre2-8.so" ] || [ -f "$PREFIX/lib/libpcre2-8.so.0" ]; then
    say "已安装 $PREFIX，跳过编译"
    ln -sfn "$VER" "$ROOT/current"
    exit 0
fi

need_root
pkg_install build-essential

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT

progress 20 "下载源码"
fetch "https://github.com/${REPO}/releases/download/pcre2-${VER}/${FILE}" "$TMP/$FILE"
SHA="$(curl -fsSL --max-time 15 "https://github.com/${REPO}/releases/download/pcre2-${VER}/${FILE}.sha256" 2>/dev/null | awk '{print $1}' || true)"
verify_sha256 "$TMP/$FILE" "$SHA"

progress 40 "编译（带 JIT）"
tar -xzf "$TMP/$FILE" -C "$TMP"
cd "$TMP/pcre2-${VER}"
./configure --prefix="$PREFIX" --enable-jit --enable-pcre2-16 --enable-pcre2-32 \
    >/dev/null 2>&1 || die "configure 失败"
make -j"$(nproc)" >/dev/null 2>&1 || die "编译失败"
make install >/dev/null 2>&1 || die "安装失败"

progress 90 "登记动态库路径"
echo "$PREFIX/lib" > /etc/ld.so.conf.d/quicpanel-pcre2.conf
ldconfig
mkdir -p "$ROOT"
ln -sfn "$VER" "$ROOT/current"

progress 100 "完成"
echo "PCRE2=$VER"
echo "PREFIX=$PREFIX"
echo "CURRENT=$ROOT/current"
