#!/usr/bin/env bash
# QuicPanel 引导安装（公网可用的那一条命令）
#
#   curl -fsSL https://raw.githubusercontent.com/qq1173286169/quicpanel/main/get.sh | bash
#   curl -fsSL .../get.sh | bash -s -- --with-nginx --with-php 8.6.1 --with-mysql 8.4.13
#
# 做的事：下载官方 release 里的 quicpanel-<ver>.tar.gz -> 校验 -> 解包 -> 调用包内 install.sh。
# 想装指定版本：QP_VER=1.4.0 curl ... | bash
set -euo pipefail
REPO="qq1173286169/quicpanel"
VER="${QP_VER:-}"

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[!]\033[0m %s\n' "$*" >&2; exit 1; }

need_root() { [ "$(id -u)" = "0" ] || die "请用 root 执行（sudo -i 后再跑）"; }

# 读取最新 tag 当版本号（拿不到就用参数/默认）
latest_tag() {
    curl -fsSL --max-time 8 "https://api.github.com/repos/${REPO}/releases/latest" 2>/dev/null \
        | sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"v\{0,1\}\([^"]*\)".*/\1/p' | head -1
}

main() {
    need_root
    [ -n "$VER" ] || VER="$(latest_tag || true)"
    [ -n "$VER" ] || die "取不到最新版本号，请用 QP_VER=1.5.0 显式指定"

    local url="https://github.com/${REPO}/releases/download/v${VER}/quicpanel-${VER}.tar.gz"
    local tmp; tmp="$(mktemp -d /tmp/qp-get-XXXXXX)"
    trap 'rm -rf "$tmp"' EXIT

    say "下载 QuicPanel ${VER}"
    curl -fL --retry 3 --connect-timeout 10 "$url" -o "$tmp/quicpanel-${VER}.tar.gz" \
        || die "下载失败：$url"

    # 有校验文件就核对 sha256
    if curl -fsSL --max-time 10 "https://github.com/${REPO}/releases/download/v${VER}/quicpanel-${VER}.tar.gz.sha256" \
        -o "$tmp/quicpanel-${VER}.tar.gz.sha256" 2>/dev/null; then
        ( cd "$tmp" && sha256sum -c "quicpanel-${VER}.tar.gz.sha256" >/dev/null 2>&1 ) \
            || die "sha256 校验不通过，已中止"
        say "sha256 校验通过"
    fi

    say "解包"
    tar xzf "$tmp/quicpanel-${VER}.tar.gz" -C "$tmp"
    [ -f "$tmp/quicpanel/install.sh" ] || die "包里没有 install.sh，包可能坏了"

    say "开始安装（参数原样传给 install.sh）"
    exec bash "$tmp/quicpanel/install.sh" "$@"
}

main "$@"
