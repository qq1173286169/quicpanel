#!/usr/bin/env bash
# 安装 / 升级 Redis（官方源码编译），默认走国内镜像择优
#   bash install_redis.sh 8.12.2
#   bash install_redis.sh            # 自动取官网最新
set -euo pipefail
. "$(dirname "$0")/lib.sh"

PREFIX="${QP_REDIS_PREFIX:-/www/server/redis}"
PORT="${QP_REDIS_PORT:-6379}"
VER="${1:-}"

[ "$(id -u)" -eq 0 ] || die "需要 root"

progress 3 "准备编译依赖"
pkg_install build-essential pkg-config tcl >/dev/null 2>&1 || pkg_install build-essential tcl >/dev/null 2>&1 || true

if [ -z "$VER" ]; then
    progress 5 "探测 Redis 最新版本"
    VER="$(curl -fsSL --max-time 12 https://download.redis.io/releases/ \
        | grep -o 'redis-[0-9]\+\.[0-9]\+\.[0-9]\+\.tar\.gz' | sed 's/redis-//; s/\.tar\.gz//' \
        | sort -uV | tail -1)"
    [ -n "$VER" ] || die "无法探测最新版本，请显式指定：bash install_redis.sh 8.12.2"
fi
say "目标版本 Redis ${VER}"

# ---------------------------------------------------------------- 选最快镜像
candidates=(
    "https://mirrors.huaweicloud.com/redis"
    "https://download.redis.io/releases"
)
progress 8 "测速选镜像"
best=""; best_t=999
for base in "${candidates[@]}"; do
    url="${base}/redis-${VER}.tar.gz"
    read -r code t < <(curl -s -o /dev/null -r 0-262143 -w '%{http_code} %{time_total}' \
        --max-time 10 -L "$url" 2>/dev/null || echo "000 99")
    [ "$code" = "206" ] || [ "$code" = "200" ] || continue
    say "  $(printf '%-46s' "$base") ${t}s"
    if awk "BEGIN{exit !(${t} < ${best_t})}"; then best="$base"; best_t="$t"; fi
done
[ -n "$best" ] || die "所有镜像都不可用，请检查网络"
say "选用 ${best}（${best_t}s）"

# ---------------------------------------------------------------- 下载编译
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
progress 15 "下载 Redis ${VER}"
if [ -s "${OFFLINE_DIR:-/www/qp-offline}/redis-${VER}.tar.gz" ]; then
    say "命中离线包 redis-${VER}.tar.gz（跳过公网下载）"
    cp -f "${OFFLINE_DIR:-/www/qp-offline}/redis-${VER}.tar.gz" "$WORK/"
else
    ( cd "$WORK" && curl -fL --retry 3 --connect-timeout 10 -o "redis-${VER}.tar.gz" \
        "${best}/redis-${VER}.tar.gz" ) || die "下载失败"
fi
tar -xzf "$WORK/redis-${VER}.tar.gz" -C "$WORK"
[ -d "$WORK/redis-${VER}" ] || die "解压后找不到 redis-${VER} 目录"

progress 30 "编译（make -j$(nproc)）"
( cd "$WORK/redis-${VER}" && make -j"$(nproc)" MALLOC=libc >/tmp/qp-redis-build.log 2>&1 ) \
    || { tail -30 /tmp/qp-redis-build.log; die "编译失败，日志 /tmp/qp-redis-build.log"; }

progress 70 "安装到 ${PREFIX}"
mkdir -p "$PREFIX/bin" "$PREFIX/conf" "$PREFIX/data" "$PREFIX/logs"
install -m 755 "$WORK/redis-${VER}/src/redis-server" "$PREFIX/bin/redis-server"
install -m 755 "$WORK/redis-${VER}/src/redis-cli" "$PREFIX/bin/redis-cli"
install -m 644 "$WORK/redis-${VER}/redis.conf" "$PREFIX/conf/redis.conf.default" || true

CONF="$PREFIX/conf/redis.conf"
if [ ! -f "$CONF" ]; then
    progress 78 "生成默认配置"
    cat > "$CONF" <<EOF
# QuicPanel 托管的 Redis 配置（改动请走面板「Redis」页，便于回滚）
bind 127.0.0.1 -::1
port ${PORT}
protected-mode yes
daemonize no
supervised systemd
pidfile /run/qp-redis.pid
logfile ${PREFIX}/logs/redis.log
dir ${PREFIX}/data
databases 16
save 900 1 300 10 60 10000
appendonly yes
appendfsync everysec
maxmemory 256mb
maxmemory-policy allkeys-lru
timeout 0
tcp-keepalive 300
io-threads 1
EOF
    chmod 600 "$CONF"
fi

progress 85 "注册 systemd 服务 qp-redis"
cat > /etc/systemd/system/qp-redis.service <<EOF
[Unit]
Description=Redis (QuicPanel)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
ExecStart=${PREFIX}/bin/redis-server ${CONF}
ExecStop=${PREFIX}/bin/redis-cli -p ${PORT} shutdown
Restart=always
RestartSec=2
LimitNOFILE=65535

[Install]
WantedBy=multi-user.target
EOF

chown -R root:root "$PREFIX"
systemctl daemon-reload
systemctl enable qp-redis >/dev/null 2>&1 || true
systemctl restart qp-redis

progress 95 "验证"
sleep 1
"$PREFIX/bin/redis-cli" -p "$PORT" ping | grep -q PONG || warn "redis-cli ping 未返回 PONG，看 ${PREFIX}/logs/redis.log"
progress 100 "Redis ${VER} 安装完成"
say "配置：${CONF}"
say "数据：${PREFIX}/data"
