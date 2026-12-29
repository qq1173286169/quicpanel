#!/usr/bin/env bash
# QuicPanel 一键安装脚本
#
#   curl -fsSL https://raw.githubusercontent.com/qq1173286169/quicpanel/main/get.sh | bash
#   或   bash install.sh --port 8888 --with-nginx --with-php 8.6.1 --with-mysql 8.4.13
#   （get.sh 会下载 release 包再调它；本脚本自身要求整包在本地）
#
#   装完之后在 SSH 里敲 cx（或 CX）进入管理菜单：改端口 / 改登录地址 / 改账号口令 / 开关 HTTPS
#
# 参数：
#   --port N            面板端口（默认 8888）
#   --with-nginx [ver]  顺便装 Nginx（带 HTTP/3）
#   --with-php ver      顺便装 PHP（源码编译 + PECL 最新扩展）
#   --with-mysql ver    顺便装 MySQL
#   --dir PATH          指定面板安装目录（默认 /www/server/panel）
#   --no-service        不注册 systemd
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/scripts/lib.sh"
. "$here/scripts/mirrors.sh"
need_root

PORT=8888
PANEL_DIR=/www/server/panel
WITH_NGINX=0; NGINX_VER=""
WITH_PHP=""; WITH_MYSQL=""
NO_SERVICE=0
CN_MIRROR=1

while [ $# -gt 0 ]; do
    case "$1" in
        --port) PORT="$2"; shift 2 ;;
        --with-nginx) WITH_NGINX=1; shift
            case "${1:-}" in --*) ;; "") ;; *) NGINX_VER="$1"; shift ;; esac ;;
        --with-php) WITH_PHP="$2"; shift 2 ;;
        --with-mysql) WITH_MYSQL="$2"; shift 2 ;;
        --dir) PANEL_DIR="$2"; shift 2 ;;
        --no-service) NO_SERVICE=1; shift ;;
        --no-cn-mirror) CN_MIRROR=0; shift ;;
        -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
        *) die "未知参数 $1" ;;
    esac
done

progress 2 "检查系统"
[ -f /etc/os-release ] || die "只支持 Linux"
say "$(os_id) $(os_codename) · $(uname -m)"

if [ "$CN_MIRROR" -eq 1 ]; then progress 5 "切换国内 apt 源"; switch_apt_mirror; fi

progress 6 "安装基础依赖"
pkg_install curl ca-certificates gnupg git python3 python3-venv python3-pip \
    openssl zip unzip cron logrotate iproute2 procps

ensure_www_user

progress 14 "部署面板到 $PANEL_DIR"
mkdir -p "$PANEL_DIR"
cp -r "$here/app" "$here/web" "$here/scripts" "$here/templates" "$PANEL_DIR/"
cp -f "$here/run.py" "$PANEL_DIR/"
[ -f "$here/README.md" ] && cp "$here/README.md" "$PANEL_DIR/" || true
[ -f "$here/CHANGELOG.md" ] && cp "$here/CHANGELOG.md" "$PANEL_DIR/" || true
mkdir -p "$PANEL_DIR/bin" "$PANEL_DIR/logs" "$PANEL_DIR/ssl" /www/server /www/wwwlogs /www/wwwacme

progress 20 "创建 Python 虚拟环境"
if [ ! -x "$PANEL_DIR/venv/bin/python" ]; then
    python3 -m venv "$PANEL_DIR/venv"
fi
progress 22 "安装 Python 依赖（清华 PyPI 镜像）"
pip_install "$PANEL_DIR/venv/bin/pip" --upgrade pip
REQ="$here/requirements.txt"; [ -f "$REQ" ] || REQ="$PANEL_DIR/requirements.txt"
cp -f "$REQ" "$PANEL_DIR/requirements.txt" 2>/dev/null || true
pip_install "$PANEL_DIR/venv/bin/pip" -r "$PANEL_DIR/requirements.txt"

progress 30 "写入面板配置与 cx 命令"
mkdir -p "$PANEL_DIR/bin"
printf '{\n  "port": %s,\n  "host": "0.0.0.0",\n  "entry": "",\n  "https": false,\n  "cert": "",\n  "key": ""\n}\n' \
    "$PORT" > "$PANEL_DIR/config.json"
chmod 600 "$PANEL_DIR/config.json"

cp "$PANEL_DIR/scripts/cx" "$PANEL_DIR/bin/cx"
chmod +x "$PANEL_DIR/bin/cx"
# cx 与 CX 都能用（大小写不敏感的使用习惯）
ln -sf "$PANEL_DIR/bin/cx" /usr/local/bin/cx
ln -sf "$PANEL_DIR/bin/cx" /usr/local/bin/CX
ln -sf "$PANEL_DIR/bin/cx" /usr/local/bin/qp

if [ "$NO_SERVICE" -eq 0 ]; then
    sed "s|__PANEL_DIR__|$PANEL_DIR|g" \
        "$PANEL_DIR/templates/quicpanel.service" > /etc/systemd/system/quicpanel.service
    systemctl daemon-reload
    systemctl enable quicpanel >/dev/null 2>&1 || true
fi

[ "$WITH_NGINX" -eq 1 ] && { progress 40 "安装 Nginx（HTTP/3）"
    bash "$PANEL_DIR/scripts/install_nginx_http3.sh" ${NGINX_VER:+--version "$NGINX_VER"} || warn "Nginx 安装失败，可稍后在面板重试"; }

[ -n "$WITH_PHP" ] && { progress 55 "安装 PHP $WITH_PHP"
    bash "$PANEL_DIR/scripts/install_php.sh" "$WITH_PHP" || warn "PHP 安装失败，可稍后在面板重试"; }

[ -n "$WITH_MYSQL" ] && { progress 70 "安装 MySQL $WITH_MYSQL"
    bash "$PANEL_DIR/scripts/install_mysql.sh" "$WITH_MYSQL" || warn "MySQL 安装失败，可稍后在面板重试"; }

progress 85 "启动面板"
if [ "$NO_SERVICE" -eq 0 ]; then
    systemctl restart quicpanel
    sleep 2
else
    (cd "$PANEL_DIR" && nohup "$PANEL_DIR/venv/bin/python" "$PANEL_DIR/run.py" \
        >> "$PANEL_DIR/logs/stdout.log" 2>&1 &)
    sleep 2
fi

# 放行面板端口（如果启用了 ufw）
if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
    ufw allow "${PORT}/tcp" >/dev/null 2>&1 || true
    ufw allow 443/udp >/dev/null 2>&1 || true
fi

IP="$(curl -fsS --max-time 5 https://api.ipify.org 2>/dev/null || hostname -I | awk '{print $1}')"
PASS_FILE="$PANEL_DIR/initial_password.txt"
progress 100 "安装完成"

cat <<EOF

  QuicPanel 已启动
  ----------------------------------------------------------
  面板地址   http://${IP}:${PORT}
  用户名     admin
  初始口令   $( [ -f "$PASS_FILE" ] && grep '初始口令' "$PASS_FILE" | awk '{print $2}' || echo '见安装日志' )
  数据目录   ${PANEL_DIR}
  站点目录   /www/wwwroot
  日志目录   /www/wwwlogs
  ----------------------------------------------------------
  命令行： SSH 里敲 cx（CX 也行）进入菜单：
           cx info     看地址/账号/口令
           cx entry qp_8f3a   改登录地址（安全入口）
           cx port 8899       改端口
           cx https on        开启面板 HTTPS
           cx account 新用户名 / cx password
  下一步： 登录后到「网站」建站点，SSL + HTTP/3 一键开
EOF
