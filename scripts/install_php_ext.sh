#!/usr/bin/env bash
# 安装 / 升级 PHP 扩展（PECL 官方最新稳定版）
# 用法： bash install_php_ext.sh <php版本> <扩展名> [更多扩展...]
set -euo pipefail
cd "$(dirname "$0")" && . ./lib.sh
need_root

VER="${1:-}"; shift || true
PIN=""
if [ $# -ge 2 ] && [[ "$2" =~ ^[0-9] ]]; then PIN="$2"; shift 2; fi
[ -n "$VER" ] && [ $# -gt 0 ] || die "用法: install_php_ext.sh <php版本> <扩展名...> [版本]"
TARGETS=("$@")
[ -n "$PIN" ] && TARGETS=("${TARGETS[0]}")

PREFIX="/www/server/php/$VER"
PECL="$PREFIX/bin/pecl"
PHP="$PREFIX/bin/php"
INI_DIR="$PREFIX/etc/php.d"
mkdir -p "$INI_DIR"
[ -x "$PECL" ] || die "找不到 $PECL，PHP $VER 是否已安装？"

progress 5 "更新 PECL 渠道"
"$PECL" channel-update pecl.php.net >/dev/null 2>&1 || warn "PECL 渠道更新失败，继续尝试"

TOTAL=${#TARGETS[@]}
INDEX=0
for EXT in "${TARGETS[@]}"; do
    INDEX=$((INDEX + 1))
    PCT=$((5 + INDEX * 80 / TOTAL))
    progress "$PCT" "安装扩展 $EXT（取 PECL 最新版）"
    LATEST="${PIN:-$(curl -fsSL "https://pecl.php.net/rest/r/${EXT}/stable.txt" 2>/dev/null || echo '')}"
    SPEC="$EXT"; [ -n "$LATEST" ] && SPEC="${EXT}-${LATEST}"
    say "pecl install -f $SPEC"
    # PECL 有些扩展会交互提问，统一回车走默认
    if ! yes '' | "$PECL" install -f "$SPEC" 2>&1 | tail -15; then
        warn "扩展 $EXT 安装失败（可能需要额外系统库），面板里可单独重试"
        continue
    fi

    SO="$(find "$PREFIX/lib/php/extensions" -name "${EXT}.so" | head -1 || true)"
    if [ -z "$SO" ]; then
        warn "$EXT 安装后未找到 .so，跳过 ini"
        continue
    fi
    # imagick / apcu 等自带上层 ini，避免重复加载提示
    echo "; QuicPanel: $EXT (PECL latest)" > "$INI_DIR/${EXT}.ini"
    echo "extension=${EXT}.so" >> "$INI_DIR/${EXT}.ini"
    "$PHP" -m 2>/dev/null | grep -qi "^${EXT}$" && say "扩展 $EXT 已加载" || warn "扩展 $EXT 已写入 ini，等待 FPM 重启后生效"
done

progress 95 "重启 FPM"
systemctl restart "qp-php${VER}" 2>/dev/null || true
progress 100 "扩展处理完成"
"$PHP" -m 2>/dev/null | tail -n +2 | tr '\n' ' '
echo
