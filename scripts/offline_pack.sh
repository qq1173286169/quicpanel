#!/usr/bin/env bash
# ============================================================================
# QuicPanel 离线包生成器
#
#   bash scripts/offline_pack.sh                 # 下到默认目录并生成清单
#   OUT=/path bash scripts/offline_pack.sh       # 指定输出目录
#   ONLY=nginx,php bash scripts/offline_pack.sh  # 只补齐指定组件
#
# 产物：
#   $OUT/pool/            安装包（文件名与官网一致，安装脚本按名命中就直接用）
#   $OUT/manifest.json    每个包的版本 / 大小 / sha256 / 来源
#   $OUT/qp-offline.tar.gz  整包（方便拷到别的机器）
#
# 面板安装时若设置了 QP_SRC_CACHE 指向 pool 目录，fetch() 命中即跳过公网下载。
# ============================================================================
set -Eeuo pipefail
cd "$(dirname "$0")/.."

OUT="${OUT:-$PWD/qp-offline}"
POOL="$OUT/pool"
mkdir -p "$POOL"

NGINX_VER="${NGINX_VER:-1.29.0}"
OPENSSL_VER="${OPENSSL_VER:-3.5.0}"
PCRE2_VER="${PCRE2_VER:-10.45}"
ZLIB_VER="${ZLIB_VER:-1.3.1}"
PHP_VER="${PHP_VER:-8.4.14}"
REDIS_VER="${REDIS_VER:-8.2.1}"
MYSQL_VER="${MYSQL_VER:-8.4.6}"

say() { printf '\033[36m▸ %s\033[0m\n' "$*"; }
warn() { printf '\033[33m! %s\033[0m\n' "$*"; }

# 组件:文件名|官方地址|国内镜像（可空）
items() {
    echo "nginx|nginx-${NGINX_VER}.tar.gz|https://nginx.org/download/nginx-${NGINX_VER}.tar.gz|https://mirrors.huaweicloud.com/nginx/nginx-${NGINX_VER}.tar.gz"
    echo "openssl|openssl-${OPENSSL_VER}.tar.gz|https://www.openssl.org/source/openssl-${OPENSSL_VER}.tar.gz|https://mirrors.huaweicloud.com/openssl/openssl-${OPENSSL_VER}.tar.gz"
    echo "pcre2|pcre2-${PCRE2_VER}.tar.gz|https://github.com/PCRE2Project/pcre2/releases/download/pcre2-${PCRE2_VER}/pcre2-${PCRE2_VER}.tar.gz|"
    echo "zlib|zlib-${ZLIB_VER}.tar.gz|https://zlib.net/fossils/zlib-${ZLIB_VER}.tar.gz|"
    echo "php|php-${PHP_VER}.tar.xz|https://www.php.net/distributions/php-${PHP_VER}.tar.xz|https://mirrors.huaweicloud.com/php/php-${PHP_VER}.tar.xz"
    echo "redis|redis-${REDIS_VER}.tar.gz|https://download.redis.io/releases/redis-${REDIS_VER}.tar.gz|https://mirrors.huaweicloud.com/redis/redis-${REDIS_VER}.tar.gz"
    echo "mysql|mysql-${MYSQL_VER}-linux-glibc2.28-x86_64-minimal.tar.xz|https://dev.mysql.com/get/Downloads/MySQL-${MYSQL_VER%.*}/mysql-${MYSQL_VER}-linux-glibc2.28-x86_64-minimal.tar.xz|"
}

need() {
    local want="$1" comp
    [ -z "${ONLY:-}" ] && return 0
    for comp in ${ONLY//,/ }; do [ "$comp" = "$want" ] && return 0; done
    return 1
}

declare -a ROWS=()
FAILED=0
say "离线包输出目录：$POOL"

while IFS='|' read -r comp file official mirror; do
    need "$comp" || continue
    target="$POOL/$file"
    if [ -s "$target" ]; then
        say "$file 已存在，跳过"
    else
        say "下载 $file"
        ok=0
        for u in $official $mirror; do
            if curl -fL --retry 2 --retry-delay 2 --connect-timeout 15 --max-time 1800 \
                    -o "$target.part" "$u" 2>/dev/null; then
                mv -f "$target.part" "$target"; ok=1; src="$u"; break
            fi
            warn "失败，换下一个源：$u"
        done
        if [ "$ok" -ne 1 ]; then
            rm -f "$target.part"; warn "$file 全部源都失败"; FAILED=$((FAILED+1)); continue
        fi
    fi
    bytes=$(stat -c %s "$target")
    sha=$(sha256sum "$target" | awk '{print $1}')
    ver="${file%.tar.*}"
    ROWS+=("{\"component\":\"$comp\",\"file\":\"$file\",\"version\":\"$ver\",\"bytes\":$bytes,\"sha256\":\"$sha\"}")
done < <(items)

python3 - "$OUT" "${ROWS[@]}" "$FAILED" <<'PY'
import json, sys, time, pathlib
out = pathlib.Path(sys.argv[1])
rows = [json.loads(x) for x in sys.argv[2:-1]]
failed = int(sys.argv[-1])
total = sum(r["bytes"] for r in rows)
man = {
    "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    "files": len(rows), "total_bytes": total,
    "total_human": f"{total/1048576:.1f}MB",
    "failed": failed,
    "usage": "把本目录整体放到 /www/qp-offline（或设置 QP_SRC_CACHE 指向它），面板装组件时自动走本地包",
    "packages": rows,
}
(out / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"清单已写入 {out/'manifest.json'}：{len(rows)} 个包，合计 {total/1048576:.1f}MB，失败 {failed}")
PY

say "打包成单个 tar.gz（方便拷到生产机）"
tar czf "$OUT/qp-offline.tar.gz" -C "$OUT" pool manifest.json
ls -lh "$OUT/qp-offline.tar.gz" | awk '{print "  整包大小："$5}'
say "完成。生产机上解压到 /www/qp-offline 后，安装组件会自动命中本地包。"
