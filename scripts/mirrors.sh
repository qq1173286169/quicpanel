#!/usr/bin/env bash
# 国内镜像择优：同一份官网文件，走最快的节点下载，sha256 仍按官网校验。
# 用法： . mirrors.sh;  URL="$(php_mirror_url 8.6.1)"
#
# 做法：对每个候选镜像发 256KB 的 Range 请求，按 time_total 排序取最快；
# 任何镜像都失败时，回落到官方源（www.php.net / nginx.org / dev.mysql.com）。

QP_MIRROR_PROBE_BYTES=262144
QP_MIRROR_TIMEOUT=8

_probe() {
    local url="$1" t
    t="$(curl -o /dev/null -sL -r 0-$((QP_MIRROR_PROBE_BYTES - 1)) \
            --max-time "$QP_MIRROR_TIMEOUT" -w '%{time_total}' "$url" 2>/dev/null || echo 99)"
    awk -v t="${t:-99}" 'BEGIN{ if (t+0 <= 0 || t+0 >= 90) print 99; else print t }'
}

# pick_mirror <url1> <url2> ... -> 最快的那个
pick_mirror() {
    local best_t=100 best_u="" t
    for u in "$@"; do
        t="$(_probe "$u")"
        printf '  探测 %-8s %s\n' "${t}s" "$u" >&2
        if awk -v a="$t" -v b="$best_t" 'BEGIN{exit !(a+0 < b+0)}'; then
            best_t="$t"; best_u="$u"
        fi
    done
    [ -n "$best_u" ] || best_u="$1"
    echo "$best_u"
}

# ---------------------------------------------------------------- PHP
php_mirror_url() {
    local ver="$1" base
    local file="php-${ver}.tar.xz"
    base="$(pick_mirror \
        "https://mirrors.tuna.tsinghua.edu.cn/php/distributions/${file}" \
        "https://mirrors.ustc.edu.cn/php/distributions/${file}" \
        "https://mirrors.aliyun.com/php/distributions/${file}" \
        "https://www.php.net/distributions/${file}")"
    echo "$base"
}

# ---------------------------------------------------------------- Nginx
nginx_mirror_url() {
    local ver="$1" base
    local file="nginx-${ver}.tar.gz"
    base="$(pick_mirror \
        "https://mirrors.tuna.tsinghua.edu.cn/nginx/${file}" \
        "https://mirrors.ustc.edu.cn/nginx/${file}" \
        "https://nginx.org/download/${file}")"
    echo "$base"
}

# ---------------------------------------------------------------- MySQL
mysql_mirror_url() {
    local ver="$1" minor file base
    minor="$(echo "$ver" | cut -d. -f1-2)"
    file="mysql-${ver}-linux-glibc2.28-x86_64.tar.xz"
    # 实测（2026-12）：新 LTS 小版本常常只有官方 CDN 有，镜像站滞后或干脆没有 8.4 目录，
    # 所以 cdn.mysql.com 放在候选里但靠 pick_mirror 的测速择优，不写死顺序。
    base="$(pick_mirror \
        "https://cdn.mysql.com/Downloads/MySQL-${minor}/${file}" \
        "https://mirrors.tuna.tsinghua.edu.cn/mysql/downloads/MySQL-${minor}/${file}" \
        "https://mirrors.aliyun.com/mysql/MySQL-${minor}/${file}" \
        "https://mirrors.ustc.edu.cn/mysql-ftp/Downloads/MySQL-${minor}/${file}")"
    echo "$base"
}

# ---------------------------------------------------------------- apt / pip
switch_apt_mirror() {
    local distro; distro="$(os_id)"
    say "切换 apt 源到国内镜像（阿里云，失败自动回退清华）"
    local base="https://mirrors.aliyun.com"
    local ok=0
    if [ -f /etc/apt/sources.list.d/ubuntu.sources ]; then          # 24.04+ deb822
        cp -n /etc/apt/sources.list.d/ubuntu.sources \
              /etc/apt/sources.list.d/ubuntu.sources.qp-bak 2>/dev/null || true
        sed -i "s|https\?://[a-z.]*archive.ubuntu.com|${base}/ubuntu|g; \
                s|https\?://security.ubuntu.com|${base}/ubuntu|g; \
                s|https\?://[a-z.]*ports.ubuntu.com|${base}/ubuntu-ports|g" \
            /etc/apt/sources.list.d/ubuntu.sources && ok=1
    elif [ -f /etc/apt/sources.list ]; then
        cp -n /etc/apt/sources.list /etc/apt/sources.list.qp-bak 2>/dev/null || true
        sed -i "s|https\?://[a-z.]*archive.ubuntu.com|${base}/ubuntu|g; \
                s|https\?://security.ubuntu.com|${base}/ubuntu|g; \
                s|https\?://[a-z.]*debian.org|${base}/debian|g; \
                s|https\?://[a-z.]*ports.ubuntu.com|${base}/ubuntu-ports|g" \
            /etc/apt/sources.list && ok=1
    fi
    if [ "$ok" -eq 1 ] && apt-get update -qq 2>/dev/null; then
        say "apt 源已切换"
        return 0
    fi
    warn "镜像源不可用，回退原始 apt 源"
    [ -f /etc/apt/sources.list.qp-bak ] && mv -f /etc/apt/sources.list.qp-bak /etc/apt/sources.list
    [ -f /etc/apt/sources.list.d/ubuntu.sources.qp-bak ] && \
        mv -f /etc/apt/sources.list.d/ubuntu.sources.qp-bak /etc/apt/sources.list.d/ubuntu.sources
    apt-get update -qq 2>/dev/null || true
}

PIP_INDEX_DEFAULT="https://pypi.tuna.tsinghua.edu.cn/simple"
pip_install() {
    local pip="$1"; shift
    "$pip" install -q -i "$PIP_INDEX_DEFAULT" --timeout 30 "$@" \
        || "$pip" install -q --timeout 60 "$@"
}
