#!/usr/bin/env bash
# 安装 / 升级 MySQL（官方通用二进制包，版本由调用方指定，默认最新 LTS）
# 用法： bash install_mysql.sh [版本号]
set -euo pipefail
cd "$(dirname "$0")" && . ./lib.sh && . ./mirrors.sh
need_root

VER="${1:-8.4.13}"
MINOR="$(echo "$VER" | cut -d. -f1-2)"
BASE=/www/server
TARGET="$BASE/mysql-$VER"
DATA=/www/server/mysql/data

progress 3 "安装运行依赖"
pkg_install libaio1 libnuma1 libtinfo5 xz-utils 2>/dev/null || pkg_install libaio libnuma1 ncurses-compat-libs xz

progress 8 "下载 MySQL $VER 官方二进制包"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
# 官方二进制包走国内镜像择优（清华 / 中科大 / 阿里 / cdn.mysql.com）
fetch "$(mysql_mirror_url "$VER")" "$TMP/mysql.tar.xz"

progress 25 "解压安装"
mkdir -p "$BASE"
tar -xf "$TMP/mysql.tar.xz" -C "$TMP"
SRC="$(find "$TMP" -maxdepth 1 -type d -name "mysql-${VER}*" | head -1)"
[ -n "$SRC" ] || die "解压目录异常"
rm -rf "$TARGET"; mv "$SRC" "$TARGET"
ln -sfn "$TARGET" /www/server/mysql

id mysql >/dev/null 2>&1 || useradd -r -s /sbin/nologin mysql
mkdir -p "$DATA" /run/mysqld /var/log/mysql
chown -R mysql:mysql "$DATA" /run/mysqld /var/log/mysql

cat > /etc/my.cnf <<EOF
[mysqld]
basedir=/www/server/mysql
datadir=$DATA
socket=/run/mysqld/mysqld.sock
pid-file=/run/mysqld/mysqld.pid
user=mysql
port=3306
character-set-server=utf8mb4
collation-server=utf8mb4_unicode_ci
default_authentication_plugin=caching_sha2_password
max_connections=300
innodb_buffer_pool_size=256M
innodb_flush_log_at_trx_commit=2
log_error=/var/log/mysql/error.log
slow_query_log=1
long_query_time=2
skip_name_resolve

[client]
socket=/run/mysqld/mysqld.sock
EOF

cat > /etc/systemd/system/mysqld.service <<'EOF'
[Unit]
Description=MySQL Server (QuicPanel)
After=network.target

[Service]
User=mysql
Group=mysql
Type=notify
ExecStart=/www/server/mysql/bin/mysqld --defaults-file=/etc/my.cnf
ExecReload=/bin/kill -HUP $MAINPID
TimeoutSec=300
PrivateTmp=true
LimitNOFILE=65535

[Install]
WantedBy=multi-user.target
EOF

progress 60 "初始化数据目录（已有数据则保留）"
if [ ! -d "$DATA/mysql" ]; then
    /www/server/mysql/bin/mysqld --initialize-insecure --user=mysql \
        --basedir=/www/server/mysql --datadir="$DATA" >/dev/null 2>&1 \
        || die "初始化失败，看 /var/log/mysql/error.log"
    say "已初始化空实例（root 无口令，面板首次连接会写入随机口令）"
else
    say "检测到已有数据目录，按升级处理，保留数据"
fi

systemctl daemon-reload
systemctl enable mysqld >/dev/null 2>&1 || true
systemctl restart mysqld
sleep 3
systemctl is-active mysqld >/dev/null || die "mysqld 启动失败，看 /var/log/mysql/error.log"

if [ ! -e /usr/local/bin/mysql ]; then
    ln -sf /www/server/mysql/bin/mysql /usr/local/bin/mysql
    ln -sf /www/server/mysql/bin/mysqldump /usr/local/bin/mysqldump
fi

progress 100 "MySQL $VER 就绪"
/www/server/mysql/bin/mysql --version
