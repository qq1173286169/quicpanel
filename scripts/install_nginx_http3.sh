#!/usr/bin/env bash
# 安装 / 升级 Nginx（默认最新 mainline），必须带 HTTP/3。
#
#   默认：源码编译，源码从国内镜像择优下载（清华/中科大/阿里/官方），速度最快，
#         版本永远是最新的 mainline，且确定带 --with-http_v3_module。
#   可选：--repo 走 nginx.org 官方二进制仓库（同样是官方包，但国内拉包较慢）。
#        --system-ssl 不自己编 OpenSSL / PCRE2，直接用系统库（省 3-6 分钟，但没有 0-RTT）。
#
# 默认会用官网最新的 OpenSSL 3.5.x（原生 QUIC 接口，ssl_early_data 才生效）
# 和最新的 PCRE2（带 JIT）来编译，装好后 nginx -V 里能看到 built with OpenSSL 3.5.x。
#
# 用法： bash install_nginx_http3.sh [--version 1.31.11] [--stable] [--repo] [--system-ssl]
set -euo pipefail
cd "$(dirname "$0")" && . ./lib.sh && . ./mirrors.sh
need_root

TARGET_VERSION=""
CHANNEL="mainline"
USE_REPO=0
USE_SYSTEM_SSL=0
while [ $# -gt 0 ]; do
    case "$1" in
        --version) TARGET_VERSION="$2"; shift 2 ;;
        --stable)  CHANNEL="stable"; shift ;;
        --repo)    USE_REPO=1; shift ;;
        --system-ssl) USE_SYSTEM_SSL=1; shift ;;
        *) die "未知参数 $1" ;;
    esac
done

progress 3 "识别系统"
case "$(os_id)" in ubuntu|debian) : ;; *) die "当前只覆盖 Debian/Ubuntu" ;; esac

if [ -z "$TARGET_VERSION" ]; then
    if [ "$CHANNEL" = "stable" ]; then TARGET_VERSION="$(nginx_latest_stable)"; else TARGET_VERSION="$(nginx_latest_mainline)"; fi
fi
[ -n "$TARGET_VERSION" ] || TARGET_VERSION="1.31.11"
say "目标版本：nginx ${TARGET_VERSION}（${CHANNEL}）"

http3_ok() { nginx -V 2>&1 | grep -q -- '--with-http_v3_module'; }

# ---------------------------------------------------------------- 官方二进制包
install_from_repo() {
    progress 10 "配置 nginx.org 官方仓库"
    pkg_install curl gnupg2 ca-certificates lsb-release
    curl -fsSL https://nginx.org/keys/nginx_signing.key \
        | gpg --dearmor -o /usr/share/keyrings/nginx-archive-keyring.gpg
    echo "deb [signed-by=/usr/share/keyrings/nginx-archive-keyring.gpg] http://nginx.org/packages/${CHANNEL}/$(os_id) $(os_codename) nginx" \
        > /etc/apt/sources.list.d/nginx.list
    printf 'Package: nginx*\nPin: origin nginx.org\nPin-Priority: 900\n' > /etc/apt/preferences.d/99nginx
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq || true
    apt-get remove -y -qq nginx nginx-common nginx-core 2>/dev/null || true
    apt-get install -y -qq --no-install-recommends nginx || return 1
    nginx -v 2>&1 | grep -q "${TARGET_VERSION}" || warn "仓库版本 $(nginx -v 2>&1)"
    http3_ok
}

if [ "$USE_REPO" -eq 1 ] && install_from_repo; then
    progress 85 "官方包已带 http_v3，跳过编译"
else
    # ------------------------------------------------------------ 源码编译
    progress 6 "安装编译依赖"
    pkg_install build-essential libpcre2-dev zlib1g-dev libssl-dev

    # 先把 OpenSSL / PCRE2 拉到最新：系统自带版本太旧，HTTP/3 的 0-RTT 要 3.5.x
    OPENSSL_FLAGS=()
    if [ "$USE_SYSTEM_SSL" -eq 1 ]; then
        progress 7 "按要求使用系统 OpenSSL（无 0-RTT）"
        say "系统 OpenSSL $(openssl version | awk '{print $2}')"
    else
        progress 7 "升级 OpenSSL 到最新 3.5 线"
        bash "$(dirname "$0")/install_openssl.sh" || die "OpenSSL 编译失败（可加 --system-ssl 跳过）"
        progress 9 "升级 PCRE2 到最新版"
        bash "$(dirname "$0")/install_pcre2.sh" || die "PCRE2 编译失败"
        OPENSSL_FLAGS=(
            "--with-cc-opt=-I/www/server/openssl/current/include -I/www/server/pcre2/current/include"
            "--with-ld-opt=-L/www/server/openssl/current/lib -L/www/server/pcre2/current/lib -Wl,-rpath,/www/server/openssl/current/lib -Wl,-rpath,/www/server/pcre2/current/lib"
        )
    fi

    TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
    progress 12 "选择最快镜像并下载源码"
    URL="$(nginx_mirror_url "$TARGET_VERSION")"
    fetch "$URL" "$TMP/nginx.tar.gz"
    # nginx.org 官方公布的 sha256（小文件，走官网拿校验值）
    SHA="$(curl -fsSL "https://nginx.org/download/nginx-${TARGET_VERSION}.tar.gz.sha256" 2>/dev/null | awk '{print $1}' || true)"
    progress 18 "校验完整性"
    verify_sha256 "$TMP/nginx.tar.gz" "$SHA"
    tar -xzf "$TMP/nginx.tar.gz" -C "$TMP"
    cd "$TMP/nginx-${TARGET_VERSION}"

    [ "${#OPENSSL_FLAGS[@]}" -gt 0 ] && say "使用自编 OpenSSL / PCRE2（current 软链指向最新版）"         || say "使用系统 OpenSSL"

    progress 30 "configure（--with-http_v3_module）"
    ./configure \
        --prefix=/www/server/nginx \
        --sbin-path=/www/server/nginx/sbin/nginx \
        --conf-path=/etc/nginx/nginx.conf \
        --pid-path=/run/nginx.pid \
        --lock-path=/run/nginx.lock \
        --http-log-path=/var/log/nginx/access.log \
        --error-log-path=/var/log/nginx/error.log \
        --http-client-body-temp-path=/var/cache/nginx/client \
        --http-proxy-temp-path=/var/cache/nginx/proxy \
        --http-fastcgi-temp-path=/var/cache/nginx/fastcgi \
        --http-uwsgi-temp-path=/var/cache/nginx/uwsgi \
        --http-scgi-temp-path=/var/cache/nginx/scgi \
        --with-http_ssl_module --with-http_v2_module --with-http_v3_module \
        --with-http_realip_module --with-http_stub_status_module \
        --with-http_gzip_static_module --with-http_sub_module \
        --with-http_slice_module --with-http_auth_request_module \
        --with-http_secure_link_module --with-http_random_index_module \
        --with-stream --with-stream_ssl_module --with-stream_realip_module \
        --with-threads --with-file-aio --with-compat \
        "${OPENSSL_FLAGS[@]}" \
        >/dev/null || die "configure 失败"

    progress 55 "编译中（make -j$(nproc)，通常 1-3 分钟）"
    make -j"$(nproc)" >/dev/null 2>&1 || die "编译失败"
    make install >/dev/null
    mkdir -p /var/cache/nginx/{client,proxy,fastcgi,uwsgi,scgi}

    cat > /etc/systemd/system/nginx.service <<'EOF'
[Unit]
Description=nginx (QuicPanel build, HTTP/3)
After=network-online.target remote-fs.target nss-lookup.target
Wants=network-online.target

[Service]
Type=forking
PIDFile=/run/nginx.pid
ExecStartPre=/www/server/nginx/sbin/nginx -t
ExecStart=/www/server/nginx/sbin/nginx
ExecReload=/www/server/nginx/sbin/nginx -s reload
ExecStop=/bin/kill -s QUIT $MAINPID
PrivateTmp=true
LimitNOFILE=65535

[Install]
WantedBy=multi-user.target
EOF
    ln -sf /www/server/nginx/sbin/nginx /usr/local/bin/nginx
    # 卸掉发行版 nginx，避免两套二进制混着跑
    if dpkg -l nginx nginx-common 2>/dev/null | grep -q '^ii'; then
        export DEBIAN_FRONTEND=noninteractive
        apt-get remove -y -qq nginx nginx-common nginx-core 2>/dev/null || true
    fi
fi

# ---------------------------------------------------------------- 编译结果
if nginx -V 2>&1 | grep -q 'built with OpenSSL'; then
    say "编译结果：$(nginx -V 2>&1 | grep -o 'nginx version: [^ ]*')"
    say "OpenSSL   ：$(nginx -V 2>&1 | grep -o 'built with OpenSSL [0-9.]*')"
    say "HTTP/3    ：$(nginx -V 2>&1 | grep -q -- '--with-http_v3_module' && echo 已编入 || echo 缺失)"
fi

# ---------------------------------------------------------------- 基础配置
progress 80 "写入基础配置"
mkdir -p /etc/nginx/conf.d /etc/nginx/snippets /www/wwwlogs
if [ ! -f /etc/nginx/nginx.conf ] || ! grep -q 'quicpanel-built' /etc/nginx/nginx.conf; then
    cat > /etc/nginx/nginx.conf <<'EOF'
# quicpanel-built —— 由 QuicPanel 生成；页面参数可在面板「优化」页调整
user  www;
worker_processes  auto;
worker_rlimit_nofile 65535;
pid /run/nginx.pid;

events {
    worker_connections  8192;
    multi_accept on;
    use epoll;
}

http {
    include       mime.types;
    default_type  application/octet-stream;
    charset utf-8;

    sendfile on;
    tcp_nopush on;
    tcp_nodelay on;
    keepalive_timeout 65;
    types_hash_max_size 2048;
    client_max_body_size 100m;
    server_names_hash_bucket_size 128;

    log_format main '$remote_addr - $remote_user [$time_local] "$request" '
                    '$status $body_bytes_sent "$http_referer" "$http_user_agent" '
                    'proto=$server_protocol h3=$http3 rt=$request_time';
    access_log /var/log/nginx/access.log main;

    gzip on;
    gzip_vary on;
    gzip_min_length 1024;

    include /etc/nginx/conf.d/*.conf;
}
EOF
fi

progress 90 "启动并自检"
systemctl daemon-reload
systemctl enable nginx >/dev/null 2>&1 || true
nginx -t || die "nginx -t 未通过，检查 /etc/nginx/conf.d"
systemctl restart nginx
sleep 1
http3_ok || die "已安装但没有 http_v3 模块，请检查编译参数"
progress 100 "完成"
nginx -v 2>&1
