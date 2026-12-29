#!/usr/bin/env bash
# 从 php.net 官网源码编译安装指定版本 PHP（带 FPM + 常用扩展全家桶）
# 用法： bash install_php.sh 8.6.1 [--no-pecl]
set -euo pipefail
cd "$(dirname "$0")" && . ./lib.sh && . ./mirrors.sh
need_root

VER="${1:-}"; shift || true
WITH_PECL=1
for arg in "$@"; do [ "$arg" = "--no-pecl" ] && WITH_PECL=0; done
[ -n "$VER" ] || VER="$(curl -fsSL 'https://www.php.net/releases/index.php?json=1&version=8' \
    | python3 -c "import json,sys;print(sorted(json.load(sys.stdin), key=lambda v:[int(x) for x in v.split('.')])[-1])")"
say "目标版本：PHP $VER"

PREFIX="/www/server/php/$VER"
progress 3 "安装编译依赖"
pkg_install build-essential autoconf bison re2c pkg-config \
    libxml2-dev libsqlite3-dev libssl-dev libcurl4-openssl-dev \
    libpng-dev libjpeg-dev libwebp-dev libfreetype6-dev \
    libzip-dev libonig-dev libsodium-dev libicu-dev libreadline-dev \
    libtidy-dev libxslt1-dev libpq-dev libargon2-dev libgmp-dev \
    libbz2-dev libmagickwand-dev libmemcached-dev zlib1g-dev libpcre2-dev \
    libldap2-dev libsasl2-dev libkrb5-dev

progress 10 "下载官网源码"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
# 源码走国内镜像择优（清华 / 中科大 / 阿里 / 官方），sha256 仍按 php.net 官方值校验
fetch "$(php_mirror_url "$VER")" "$TMP/php.tar.xz"
SHA="$(sha_from_php_net "$VER" || true)"
progress 15 "校验 sha256"
verify_sha256 "$TMP/php.tar.xz" "$SHA"
tar -xf "$TMP/php.tar.xz" -C "$TMP"

ensure_www_user
mkdir -p "$PREFIX"

cd "$TMP/php-$VER"
progress 25 "configure（--enable-fpm + 全套内置扩展）"
./configure \
    --prefix="$PREFIX" \
    --with-config-file-path="$PREFIX/lib" \
    --with-config-file-scan-dir="$PREFIX/etc/php.d" \
    --enable-fpm --with-fpm-user=www --with-fpm-group=www \
    --enable-mysqlnd --with-mysqli --with-pdo-mysql \
    --with-sqlite3 --with-pdo-sqlite \
    --with-curl --with-openssl --with-zlib --with-bz2 --with-zip \
    --enable-mbstring --enable-bcmath --enable-calendar --enable-exif \
    --enable-ftp --enable-gd --with-freetype --with-jpeg --with-webp \
    --enable-intl --enable-sockets --enable-soap --enable-pcntl \
    --enable-shmop --enable-sysvmsg --enable-sysvsem --enable-sysvshm \
    --with-gettext --with-gmp --with-iconv --with-ldap --with-sodium \
    --with-password-argon2 --with-tidy --with-xsl --with-readline \
    --with-pear --enable-opcache --enable-opcache-jit \
    --with-ffi --with-pdo-odbc=unixODBC,/usr 2>/dev/null \
    || ./configure \
        --prefix="$PREFIX" \
        --with-config-file-path="$PREFIX/lib" \
        --with-config-file-scan-dir="$PREFIX/etc/php.d" \
        --enable-fpm --with-fpm-user=www --with-fpm-group=www \
        --enable-mysqlnd --with-mysqli --with-pdo-mysql \
        --with-sqlite3 --with-pdo-sqlite --with-curl --with-openssl \
        --with-zlib --with-bz2 --with-zip --enable-mbstring --enable-bcmath \
        --enable-calendar --enable-exif --enable-ftp --enable-gd \
        --with-freetype --with-jpeg --with-webp --enable-intl --enable-sockets \
        --enable-soap --enable-pcntl --with-gettext --with-gmp --with-iconv \
        --with-sodium --with-password-argon2 --with-tidy --with-xsl \
        --with-readline --with-pear --enable-opcache --enable-opcache-jit

progress 45 "编译中（make -j$(nproc)，通常 8-20 分钟）"
make -j"$(nproc)" >/dev/null 2>&1 || die "PHP 编译失败"
progress 80 "安装到 $PREFIX"
make install >/dev/null

progress 84 "写 php.ini / php-fpm 配置"
mkdir -p "$PREFIX/etc/php.d" "$PREFIX/etc/php-fpm.d" /run/php
[ -f "$PREFIX/lib/php.ini" ] || cp php.ini-production "$PREFIX/lib/php.ini"
cp "$PREFIX/etc/php-fpm.conf.default" "$PREFIX/etc/php-fpm.conf" 2>/dev/null || true
# 默认 www 进程池删掉：面板按站点生成独立池
rm -f "$PREFIX/etc/php-fpm.d/www.conf"

cat > "$PREFIX/etc/php.ini.quicpanel" <<'EOF'
; QuicPanel 默认值
memory_limit = 256M
upload_max_filesize = 50M
post_max_size = 50M
max_execution_time = 300
date.timezone = Asia/Shanghai
expose_php = Off
opcache.enable = 1
opcache.memory_consumption = 128
opcache.validate_timestamps = 1
EOF

cat > /etc/systemd/system/qp-php${VER}.service <<EOF
[Unit]
Description=PHP ${VER} FastCGI Process Manager (QuicPanel)
After=network.target

[Service]
Type=notify
PIDFile=/run/php/qp-php${VER}.pid
ExecStart=${PREFIX}/sbin/php-fpm --nodaemonize --fpm-config ${PREFIX}/etc/php-fpm.conf --pid /run/php/qp-php${VER}.pid
ExecReload=/bin/kill -USR2 \$MAINPID
Restart=always
LimitNOFILE=65535

[Install]
WantedBy=multi-user.target
EOF

ln -sf "$PREFIX/bin/php" "/usr/local/bin/php${VER}"
[ -e /usr/local/bin/php ] || ln -sf "$PREFIX/bin/php" /usr/local/bin/php

systemctl daemon-reload
systemctl enable "qp-php${VER}" >/dev/null 2>&1 || true
systemctl restart "qp-php${VER}"

progress 90 "安装常用扩展（PECL 最新版）"
if [ "$WITH_PECL" -eq 1 ]; then
    bash "$(dirname "$0")/install_php_ext.sh" "$VER" redis imagick igbinary apcu msgpack || \
        warn "部分扩展安装失败，可在面板里单独重试"
fi

progress 100 "PHP $VER 就绪"
"$PREFIX/bin/php" -v | head -1
