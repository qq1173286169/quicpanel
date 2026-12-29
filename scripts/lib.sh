#!/usr/bin/env bash
# 公共函数：进度输出、依赖安装、官网下载 + sha256 校验、发行版识别
set -euo pipefail

QP_TAG="${QP_TAG:-qp}"
SERVER_DIR=/www/server

progress() { printf '[QP] %s %s\n' "$1" "$2"; }
say()      { printf '==> %s\n' "$*"; }
warn()     { printf '!!  %s\n' "$*" >&2; }
die()      { printf 'ERR %s\n' "$*" >&2; exit 1; }

need_root() { [ "$(id -u)" -eq 0 ] || die "请用 root 运行"; }

os_id() {
    . /etc/os-release 2>/dev/null || true
    echo "${ID:-unknown}"
}

os_codename() {
    . /etc/os-release 2>/dev/null || true
    echo "${VERSION_CODENAME:-}"
}

pkg_install() {
    local pkgs=("$@")
    case "$(os_id)" in
        ubuntu|debian)
            export DEBIAN_FRONTEND=noninteractive
            apt-get update -qq
            apt-get install -y -qq --no-install-recommends "${pkgs[@]}"
            ;;
        centos|rhel|rocky|almalinux|openeuler|anolis)
            yum install -y -q "${pkgs[@]}"
            ;;
        *)
            die "不支持的发行版：$(os_id)"
            ;;
    esac
}

# 离线包目录：放的是「和官网同名的安装包」，命中就直接用，不再走公网。
# 默认 /www/qp-offline（面板「更新」页能看到状态），可用 QP_SRC_CACHE 覆盖。
OFFLINE_DIR="${QP_SRC_CACHE:-/www/qp-offline}"

# fetch <url> <dest>
fetch() {
    local url="$1" dest="$2" name
    name="$(basename "$url")"
    if [ -n "$OFFLINE_DIR" ] && [ -f "$OFFLINE_DIR/$name" ] && [ -s "$OFFLINE_DIR/$name" ]; then
        say "命中离线包 $name（跳过公网下载）"
        cp -f "$OFFLINE_DIR/$name" "$dest"
        return 0
    fi
    say "下载 $url"
    curl -fL --retry 3 --retry-delay 2 --connect-timeout 15 -o "$dest" "$url" \
        || die "下载失败：$url（可以预先执行 scripts/offline_pack.sh 生成离线包，安装时自动走本地）"
}

# verify_sha256 <file> <expected>
verify_sha256() {
    local file="$1" expect="$2"
    [ -z "$expect" ] && { warn "没有官方 sha256，跳过校验"; return 0; }
    local actual
    actual="$(sha256sum "$file" | awk '{print $1}')"
    [ "$actual" = "$expect" ] || die "sha256 校验失败：$file"
    say "sha256 校验通过"
}

ensure_www_user() {
    id www >/dev/null 2>&1 || useradd -r -s /sbin/nologin -d /www/wwwroot www
    mkdir -p /www/wwwroot /www/wwwlogs /www/wwwacme /run/php
    chown -R www:www /www/wwwroot /www/wwwlogs

# 从官网 JSON 里取 sha256：php / nginx 都用得着
sha_from_php_net() {
    local version="$1"
    curl -fsSL "https://www.php.net/releases/index.php?json=1&version=8" 2>/dev/null \
        | python3 -c "
import json,sys
data=json.load(sys.stdin)
v='$version'
for f in data.get(v,{}).get('source',[]):
    if f['filename'].endswith('.tar.xz'):
        print(f['sha256']); break
" 2>/dev/null || true
}

nginx_latest_mainline() {
    curl -fsSL https://nginx.org/en/download.html \
        | grep -oE 'nginx-1\.[0-9]+\.[0-9]+\.tar\.gz' | sed 's/nginx-//;s/\.tar\.gz//' \
        | awk -F. '{if ($2 % 2 == 1) print}' | sort -t. -k2,2n -k3,3n | tail -1
}

nginx_latest_stable() {
    curl -fsSL https://nginx.org/en/download.html \
        | grep -oE 'nginx-1\.[0-9]+\.[0-9]+\.tar\.gz' | sed 's/nginx-//;s/\.tar\.gz//' \
        | awk -F. '{if ($2 % 2 == 0) print}' | sort -t. -k2,2n -k3,3n | tail -1
}
}
