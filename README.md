## 离线安装（内网机器 / 安装提速）

面板装组件时默认走公网 + 国内镜像择优。要完全不走公网（或把安装时间从几十分钟压到几分钟），先准备离线包：

```bash
# 方式 1：在任意一台能上网的机器上生成（自动下官方原版包 + 生成清单 + 打整包）
bash scripts/offline_pack.sh            # 产物在 ./qp-offline/

# 方式 2：直接下载现成的离线包（约 950MB，两条线路任选）
#   GitHub：https://github.com/qq1173286169/quicpanel/releases/tag/v1.9.1-offline
#   国内直链（快）：https://pan.qzyun.net/f/jayb6tP/quicpanel-offline-1.9.1.tar.gz
#   sha256：c199cdfeb430890ff7a50fe118e2c08b02925e3ca8d90793ddeee41b5b4b01be

# 到目标机器上
mkdir -p /www/qp-offline
tar xzf qp-offline.tar.gz -C /www/qp-offline --strip-components=1
```

`fetch()` 会先看 `/www/qp-offline/<和官网同名的包>`，命中就直接用（可用 `QP_SRC_CACHE` 改目录），
装 Nginx / OpenSSL / PCRE2 / zlib / PHP / Redis / MySQL 全都不再下载。面板「更新」页的「离线安装包」卡能看到每个包是否就位。

当前离线包内容（官方原版，MySQL 为完整二进制包而非 minimal）：

| 组件 | 文件 | 大小 |
|---|---|---|
| Nginx | nginx-1.29.0.tar.gz | 1.2MB |
| OpenSSL | openssl-3.5.0.tar.gz | 50.7MB |
| PCRE2 | pcre2-10.45.tar.gz | 2.6MB |
| zlib | zlib-1.3.1.tar.gz | 1.4MB |
| PHP | php-8.4.14.tar.xz | 13.0MB |
| Redis | redis-8.2.1.tar.gz | 3.7MB |
| MySQL | mysql-8.4.6-linux-glibc2.28-x86_64.tar.xz | 877.0MB |

# QuicPanel

> 一套比宝塔更轻的 Linux 面板：一条命令装好，面板里点着装 Nginx / PHP / MySQL，**全部取官网最新版**，原生支持 **HTTP/3**，伪静态与默认优化参数开箱可用。

- 版本：v1.4.0（更新记录见 [CHANGELOG.md](CHANGELOG.md)）
- 后端：FastAPI + SQLite（不依赖 MySQL 存自身数据，装面板不需要先有数据库）
- 前端：原生 JS 单页，无构建、无 CDN，全离线可用
- 目标系统：Ubuntu 22.04 / 24.04、Debian 12（root 权限）

---

## 高度适配 HTTP/3

- 站点：`Alt-Svc` 带 `persist=1` + 0-RTT + `quic_retry` / `quic_gso` / `http3_max_concurrent_streams`，H2/H1 自动回退；
- 面板：设置页一键把面板本身也挂到 Nginx 的 QUIC 入口（默认 8443，443 留给站点）；
- 可观测：顶栏协议徽标（H3/H2/H1）+ 报表「连接协议」卡片直接看 h3 占比。

## 1. 一条命令安装

```bash
curl -fsSL https://raw.githubusercontent.com/qq1173286169/quicpanel/main/get.sh | bash
```

> 源码仓库：<https://github.com/qq1173286169/quicpanel>　发布包：<https://github.com/qq1173286169/quicpanel/releases>
> `get.sh` 会读最新 release、下载 `quicpanel-<ver>.tar.gz`、有 `.sha256` 就校验，再调包里的 `install.sh`。
> 带参数要这么写：`curl -fsSL .../get.sh | bash -s -- --with-nginx --with-php 8.6.1`

装完会直接打印面板地址与**初始口令**（同时写入 `/www/server/panel/initial_password.txt`，仅 root 可读）。

常用参数：

```bash
bash install.sh --port 8888                      # 只装面板，组件在面板里点着装
bash install.sh --with-nginx                     # 顺手编译带 HTTP/3 的最新 Nginx
bash install.sh --with-php 8.6.1                 # 顺手装 PHP 8.6.1（源码编译 + 常用扩展）
bash install.sh --with-mysql 8.4.13              # 顺手装 MySQL 8.4 LTS
bash install.sh --no-cn-mirror                   # 不用国内镜像（海外机器）
```

脚本会自动：切国内 apt 源 → 建 venv → 部署到 `/www/server/panel` → 注册 `quicpanel.service` → 防火墙放行面板端口与 `443/udp`（HTTP/3 必需）→ 打印地址与口令。

装完之后在 SSH 里敲 **`cx`**（大写 `CX` 一样能用）进入管理菜单：

```
  QuicPanel 管理菜单
  1) 查看面板信息（地址 / 账号 / 口令）      6) 修改安全入口（登录地址）
  2) 重启面板                                7) 修改用户名 / 口令
  3) 停止面板                                8) 开启 / 关闭 HTTPS（加密访问）
  4) 启动面板                                9) 查看面板日志
  5) 修改面板端口                           10) 卸载面板
```

也可以直接带参数，适合脚本和不想进菜单的时候：

```bash
cx info                     # 地址 / 账号 / 初始口令 / 状态
cx port 8899                # 改端口（自动重启，并放行 ufw）
cx entry qp_8f3a2c          # 改登录地址为 http://IP:8899/qp_8f3a2c，cx entry off 关闭
cx account myname           # 改登录用户名
cx password                 # 重置成随机口令
cx https on                 # 面板改走 HTTPS（自签证书）
cx restart / cx stop / cx log
cx uninstall                # 卸载面板（站点与数据库数据保留）
```

端口、安全入口、HTTPS 都写进 `/www/server/panel/config.json`，由 `run.py` 启动时读取，
所以改完只要重启面板，不用动 systemd 单元。同样的功能在面板「设置 → 登录地址与加密」里也能点。

---

## 2. 面板能做什么

| 模块 | 能力 |
| --- | --- |
| 概览 | CPU/内存/磁盘/运行时长、**HTTP/3 自检**、服务状态、最近任务、快捷入口 |
| 网站 | 新建站点（PHP / 静态 / 反代）、SSL、HTTP/3 开关、强制 HTTPS、伪静态、配置预览、访问日志、一键删除 |
| 监控报表 | **前端探针**统计真人流量：PV/UV/会话/跳出率/停留、每小时趋势、流量来路四分类、Top IP（含属地）、设备/浏览器/热门页面/爬虫，入口在顶栏「报表」 |
| WAF 防火墙 | nginx 原生规则引擎（不用 ModSecurity/naxsi）：Cloudflare 式拦截页 / 验证页 / 限速页、规则分拦截与验证两级、一键开盾、自动封禁、三档预设、WordPress 专属、逐条开关、自定义正则、IP/URL 白名单、拦截日志、规则自测 |
| 数据库 | 安装 MySQL、建库建用户、改密、删除、备份/恢复、慢查询开关、SQL 控制台 |
| PHP | 多版本共存、**每站点独立 FPM 池**、php.ini 常用键、PECL 扩展一键装（取最新 stable） |
| Redis | 源码装最新版、运行参数（内存/淘汰/AOF/快照/IO 线程）、设置访问密码、重启、升级 |
| 打包 App | 站点一键生成安卓 APK：先自检 JDK / build-tools / android.jar / zip，缺的按钮补齐，再直接出签名 APK |
| 证书 | acme.sh 申请 Let's Encrypt（webroot）、自签证书、到期天数、批量续期 |
| 文件 | `/www/wwwroot` 内浏览/编辑/上传/压缩/解压（越界直接拒绝），编辑自动留 `.bak` |
| 计划任务 | 写 `/etc/cron.d/quicpanel`，5 段 cron 表达式校验 |
| 系统 | 端口监听、防火墙（ufw/firewalld）、审计日志、面板日志 |
| 优化 | Nginx / PHP / MySQL / 内核 四组参数，三档预设 + 单项微调，一键应用并 reload |
| 更新 | **组件清单**（已装 / 官网最新 / 状态）、面板整包升级、组件升级、一键升级编译底座 |
| 设置 | 改口令、面板端口、更新源、会话策略、API 令牌吊销 |

差别在哪：宝塔是"全家桶 + 一堆插件"，QuicPanel 只保留真正天天用的十件事，代码量小、依赖少，**没有 PHP 面板自身进程池**，面板挂了站点照跑。

---

## 3. 登录地址、加密与密码

面板自己的安全设置都在「设置」页，等价于 SSH 里的 `cx`：

| 改什么 | 面板里 | 命令 | 说明 |
| --- | --- | --- | --- |
| 端口 | 设置 → 面板端口 | `cx port 8899` | 自动放行 ufw，记得云安全组也开 |
| 登录地址 | 设置 → 安全入口 | `cx entry qp_8f3a2c` | 开启后只有 `/qp_8f3a2c` 能打开面板，根路径返回 404 |
| 加密访问 | 设置 → 面板 HTTPS | `cx https on` | 自签证书，uvicorn 直接以 TLS 起 |
| 面板账号 | 设置 → 账号 | `cx account 新用户名` | 3-32 位字母数字 |
| 面板口令 | 设置 → 账号 → 新口令 | `cx password` | 改完所有会话失效，要重新登录 |

其它密码也都能在面板里改，不需要登 MySQL 或改配置文件：

- **MySQL root 口令**：数据库页 →「设置 root 口令」
- **某个库的账号口令**：数据库列表 → 该行「改密」
- **Redis 访问密码**：Redis 页 →「设置访问密码」（留空自动生成 24 位）
- **站点证书**：证书页 → 签发 / 自签 / 续期

## 4. HTTP/3

面板默认用**源码编译**的方式装最新 mainline Nginx，configure 里带 `--with-http_v3_module`（走国内镜像下源码，仍用 nginx.org 的 `.sha256` 校验）。

站点开启 HTTP/3 后，生成的关键配置：

```nginx
listen 443 ssl;
listen 443 quic reuseport;          # 只有第一个 H3 站点带 reuseport
http2 on;
http3 on;
ssl_protocols TLSv1.2 TLSv1.3;
ssl_early_data on;                  # 0-RTT
add_header Alt-Svc 'h3=":443"; ma=86400' always;
```

同时面板会在概览页做**四件事的自检**：Nginx 编译参数里有没有 `http_v3_module`、`nginx -t` 是否通过、`443/udp` 是否在监听、Alt-Svc 是否下发。任何一项不满足都会直接给提示，而不是让你自己猜。

细节与排错见 [`docs/HTTP3.md`](docs/HTTP3.md)。

---

### 组件版本（v1.4.0 实测，全部官网最新）

| 组件 | 版本 | 说明 |
| --- | --- | --- |
| Nginx | **1.31.11** | 官方 mainline，源码编译带 `--with-http_v3_module` |
| OpenSSL | **3.5.10** | 自编（3.5 稳定线最新），原生 QUIC 接口，`ssl_early_data` 才真生效 |
| PCRE2 | **10.50** | 自编，带 JIT；系统自带的 10.39 太旧 |
| PHP | **8.6.1** / 8.5.14 / 8.4.29 | 三条线都可用，站点独立 FPM 池 |
| MySQL | **8.4.13（LTS）** / 26.10.0（创新版） | 官方二进制，保留数据目录升级 |
| Redis | **8.12.2** | 源码编译，镜像自动择优 |
| Android build-tools / platform | **37.0 / 37.2** | 打包 APK 用，取 Google 官方清单最新稳定版 |

Ubuntu 22.04 自带 OpenSSL 3.0.2、24.04 自带 3.0.13，都**没有 QUIC 接口**，HTTP/3 只能跑不完整的兼容层；所以面板默认自己编 3.5.10，并把 `/www/server/openssl/current` 一起挂到 `ld.so.conf.d`。想省时间可以 `bash scripts/install_nginx_http3.sh --system-ssl`。

## 5. 监控报表（流量、IP、属地）

顶栏标题左侧就有「报表」按钮，点一下进报表页，不做宝塔那种「一堆数字看不出真假」的报表。

**为什么准**：宝塔那类报表是直接数 nginx 访问日志，被刷、被扫、爬虫全算进 PV。QuicPanel 默认用**前端探针**：

```
浏览器 → /__qp_stat.js（nginx 自动注入）→ sendBeacon → /__qp_stat/hit
        → nginx 反代 → 面板 /api/stat/hit?site=<站点> → stat_hits 表
```

- 脚本是 nginx `sub_filter` 注入到 `</head>` 前的，不用改站点代码、不用装插件、不用引第三方统计；
- 爬虫不执行 JS，所以先判 UA 再决定发不发，**搜索引擎爬虫天然不计入**；
- 服务端 2 秒内同（访客 ID + 路径）去重，每 IP 300 次/分限流，数据留 90 天；
- 探针覆盖率 ≥ 40% 才用探针口径（PV/UV 按访客 ID 去重），否则自动退回日志口径，并在报表下方把原因写清楚。

**报表里有什么**：PV / UV / 会话 / 平均停留 / 跳出率 / 探针覆盖率，每小时趋势（PV 面积 + UV 虚线，24h / 7d / 30d 三档），
流量来路（直接 / 搜索引擎 / 社交 / 外链 + host 明细），IP 统计 Top 12（次数、占比、属地、运营商、设备、最近时间），
设备、浏览器、热门页面、爬虫、状态码，以及 **URL 热度榜 Top 20**（路径 + 页面标题 + 浏览 + 访客 + 占比，前三名高亮）。

**IP 属地**走第三方开放接口，按 IP 缓存 12 小时（可调 1–168）：

| 接口 | 说明 |
| --- | --- |
| `ip-api.com`（默认） | 免费批量 100 个/请求、45 次/分，返回中文地名 |
| `api.ip.sb` | HTTPS、一次一个，英文地名 |
| 自定义 URL 模板 | 任何返回 JSON 的接口，`{ip}` 占位，字段名自动识别 |

内网 / 局域网 IP 直接标「内网」不外发；接口挂了只是不补新 IP，报表照常出。面板里能「自测」「清空缓存」，
也能按站点单独关探针（关掉后 nginx 立刻重载，vhost 里的注入片段一起撤掉）。

> 探针开到站点上是默认行为，因为它只统计真人、且对 SEO 无影响（`defer` 异步、600 秒缓存、走本地反代）。

---

## 6. 扫码登录与 App（API 模式）

登录页两个 tab：**口令登录** / **扫码登录**。选扫码会出一张二维码（60 秒有效），手机扫开后是确认页：

- 手机页可以直接用面板账号口令确认身份；
- 也可以勾「我是 App，发一个 API 令牌」——确认后面板签发 `qp_xxx` 令牌，App 拿它走 `Authorization: Bearer` 调 API，
  **完全不依赖 cookie**（宝塔 App 那套还是 cookie，跨端容易掉）， Token 在「设置 → API 令牌」里能单独吊销；
- 二维码 `secret` 一次性、60 秒过期，扫完即失效，不存在被重放的风险。

```bash
# App 侧只需要这么调
curl -H "Authorization: Bearer qp_xxx" https://面板:端口/api/sites
```

App 混装打包（一个壳里放多个站点的 App）还没做，等你要的时候再动。

---

## 7. WAF 防火墙

面板里的 **WAF** 是独立模块 + 独立页面，纯 nginx 能力实现：`map` 正则 + `limit_req` 限速 +
条件日志 + `error_page` 品牌页，不编译任何第三方 C 模块，所以 nginx / PHP 随便升级都不影响它。
交互与效果对标 Cloudflare：**有像样的拦截页、规则分「拦截 / 验证」两级、能一键开「盾」、会自己封 IP**。

**三层结构**

| 层 | 文件 | 内容 |
| --- | --- | --- |
| http 层 | `conf.d/00-waf.conf` | 规则 map（URI / 参数 / UA / 方法）、黑名单 map、限速区、`log_format waf`、`error_page` + SSI 变量、限速区 |
| server 层 | `conf.d/waf/site-<站点>.conf` | 内部页面 `location ^~ /__qp_waf/`、站点限速、WordPress 专属 location |
| location 层 | `conf.d/waf/chain-<站点>.conf` | 判定链四行：黑名单→403、规则拦截→403、规则验证→511、盾→511 |
| 页面 | `conf.d/waf/pages/{403,429,challenge}.html` | 三张 SSI 品牌页，Ray ID / 时间 / IP / 域名 / 请求行实时注入 |
| 日志 | `/www/wwwlogs/waf-<站点>.log` | 只落被拦/被挑战/被限速的请求，格式带 `block= ban= chal= uam= class=` |

> **判定链为什么在 location 层**：实测 nginx 1.18/1.27 —— server 层的 `if ($map变量) { return 403; }`
> 不会触发 `error_page`，客户端只拿到 162 字节的默认页；同样的 `if` 放进 `location` 才正常渲染自定义页。
> 所以 vhost 的每个 `location` 都 `include` 一份 `chain-<站点>.conf`（静态资源、PHP、反代、静态首页四处）。
> 规则 map 也只吃 `$uri` / `$args`，不能用 `$request_uri`，否则内部跳转到拦截页时会二次命中、页面出不来。

**三张页面（Cloudflare 风格）**

| 状态码 | 场景 | 页面内容 |
| --- | --- | --- |
| 403 | 命中硬拦截规则、IP 在封禁名单 | 深绿渐变 + Q 徽标 + 「访问被拦截」+ 命中原因 + Ray ID / 时间 / 你的 IP / 访问域名 / 请求 + 怎么办 |
| 511 | 命中验证类规则、或盾开启时首次访问 | 「正在进行安全验证」+ 同样的信息表；JS 写入 `qp_clear=qp1-<随机>`（30 分钟）后自动刷新放行 |
| 429 | 触发限速（登录、xmlrpc、cron、盾期全局限速） | 「请求有点太频繁了」+ 重试建议 |

用 511 而不是 503，是为了不和上游 PHP-FPM / 后端服务的 503 撞车。

**规则分两级：拦截 vs 验证（这就是「智能」的那一半）**

- 确定性的攻击 → 直接 403：SQL 注入、XSS、路径穿越、命令执行、PHP 代码注入、敏感文件、
  扫描器 UA、危险方法、上传目录 PHP、`wp-config.php`、`?author=N`、REST 枚举；
- 可疑但不一定是人的行为 → 送验证页 511：扫描型 UA、可疑参数组合等；
- 通行 cookie 只放行「验证级」：写过 cookie 的浏览器再撞 `.env` 这类硬规则**照样 403**，
  不会因为过了挑战就变成白名单。

**盾（对应 Cloudflare 的 I'm Under Attack）**

- 一键开：1 小时 / 6 小时 / 24 小时，或点了长按钮就一直开到手动关；页面有倒计时，到期后台任务自动关，不会漏着不开；
- 开盾时：全局限速收紧到 5 请求/秒（burst 10），所有首次访问的非静态资源先过一次验证页；
- 静态资源（css/js/图片/字体）和白名单来源不受挑战，老访客拿着 cookie 几乎无感；
- 站点被刷、被打时就开它，撑过去再关。

**自动封禁 + 封禁名单**

- 后台每 2 分钟扫一遍各站 WAF 日志：同一 IP 在 10 分钟内被拦 20 次以上 → 封 30 分钟；
  阈值、窗口、封禁时长都能在页面上改，「保存并立即扫描」可以不等着；
- 封禁名单按剩余时间倒序显示，单条解封 / 全部解封 / 手动封某个 IP 1 小时；
- 到期自动解除；白名单里的 IP 永远不封。

**三档预设**

- **通用**：注入 / XSS / 穿越 / 命令执行 / 敏感文件 / 扫描器 UA / 危险方法；
- **WordPress**：通用 + WP 专属，并给 `wp-login.php`、`wp-cron.php`、`xmlrpc.php` 独立限速；
- **严格**：全规则 + 限速收紧（普通 30r/s、登录 6r/m、xmlrpc 2r/m），适合被刷过的站。

**WordPress 专属都做了什么**

| 规则 | 处理 |
| --- | --- |
| `wp-login.php` | 独立限速区（默认 12 次/分钟，burst 4），撞库直接 429 |
| `xmlrpc.php` | 默认限速；打开对应规则后直接 403（绝大多数站用不到） |
| `wp-cron.php` | 独立限速，防被人高频触发耗资源 |
| `/wp-content/uploads/**.php` | 403，挂马最常见的落点 |
| `wp-config.php` | 禁止直接访问（PHP 内部 include 不受影响） |
| `?author=N`、`/wp/v2/users`、`rest_route=/wp/v2/users` | 用户枚举 / REST 枚举，送验证或直接拦 |
| `debug.log`、`readme.html`、`license.txt`、`install.php`、`wp-content/*.zip|sql` | 信息泄露 / 重装 / 备份包探测，默认关，按需打开 |

**操作方式**

1. 顶部「防护状态」：规则条数 / 生效站点 / 近期拦截 / 封禁 IP，加总开关、「拦截 / 只记录」、
   「重新生成并生效」、「规则自测」、三个「预览拦截页 / 验证页 / 限速页」（弹层里直接看真页面，SSI 用示例值填充）；
2. 「盾 · 临时强化防护」：开 1/6/24 小时或一直开，随时关；
3. 「自动封禁」：开关 + 阈值 / 窗口 / 时长 + 保存并立即扫描；
4. 「封禁名单」：手动封 IP / 逐条解封 / 全部解封；
5. 「预设」：通用 / WordPress / 严格；
6. 「站点防护」表格逐站开关 + 标 WordPress + 看该站日志；
7. 「规则清单」逐条开关，自定义规则可选命中后「拦截」还是「送验证」；
8. 「白名单」IP / 网段前缀 + URL 前缀正则，不被拦也不被封，但仍受限速；
9. 「拦截日志」：时间 / IP / 请求 / 状态（403 或 511）/ 命中类型（黑名单 / 规则拦截 / 安全验证 / 限速）。

**已知边界（明说）**

- 只看 URI / 参数 / UA / 方法，**不解析 POST 请求体**（那需要 Lua 或第三方模块），表单注入要靠程序自身校验；
- 验证页是「写 cookie 再刷新」的轻量挑战，**能被脚本读页面后伪造 cookie**，不等于完整的 Bot 管理
  （Cloudflare 靠的是行为指纹 + TLS 指纹 + 机器学习）；本模块的「智能」= 规则分级 + 限速 + 服务端自动封禁，
  足够挡掉扫描器和低水平刷站，不承诺挡住有针对性的人肉逆向；
- 后台是每 2 分钟一轮的巡检，不是秒级实时；要立刻见效用「保存并立即扫描」。

---

## 8. 伪静态


伪静态不是塞在 vhost 里的一段文本，而是**每个站点一个独立文件**：

```
/www/server/nginx/conf.d/rewrite/<站点>.conf     ← 伪静态规则（可手改、可切预设）
/www/server/nginx/conf.d/<站点>.conf             ← 站点配置，用 include 引入上面那个
```

好处：切预设不会动站点配置，改站点配置不会覆盖你手写的规则，两者互不干扰。内置预设：

`不使用` / `WordPress` / `Laravel` / `ThinkPHP` / `Discuz!` / `DedeCMS` / `Typecho` / `Nextcloud` / `单页应用 SPA`

保存流程是「先写临时文件 → `nginx -t` → 通过才 reload，失败自动回滚 + 备份」，不会把线上站点改挂。

> 强制 HTTPS 时，80 端口的 server 块只做 301，不 include 伪静态，避免 `location` 重复导致 `nginx -t` 失败。

---

## 9. 默认优化参数

「优化」页把四类常调参数集中到一处，提供三档预设：

- **均衡（默认）**——4~8G 内存的常规站点
- **高并发**——8G+ 内存、流量型站点 / API
- **省内存**——1~2G 小机器 / 跑静态站

单项也可以直接改数值，点「保存并应用」后：

| 目标 | 落盘位置 | 生效方式 |
| --- | --- | --- |
| Nginx（10 项：连接数、body 上限、keepalive、gzip、静态缓存、TLS 会话、HTTP/3 0-RTT、QUIC retry/gso、FastCGI 缓冲） | `conf.d/00-quicpanel-global.conf` | `nginx -t` 后 reload |
| PHP（9 项：内存、上传、POST、执行时间、时区、OPcache、JIT、realpath 缓存…） | 每个版本 `lib/php.ini` | 重启对应 FPM 池 |
| MySQL（5 项：缓冲池、连接数、慢查询…） | `/etc/my.cnf.d/quicpanel.cnf` | 重启 mysqld |
| 内核（5 项：somaxconn、tw_reuse、文件句柄、swappiness…） | `/etc/sysctl.d/99-quicpanel.conf` | `sysctl --system` |

---

## 10. 打包 App（站点转安卓 APK）

「打包 App」页把任意站点封成原生 WebView 外壳的安卓应用，产物是**已签名、可直接安装**的 APK，不用本地装 Android Studio。

**它自己会检查环境**，四样东西逐个探测，缺哪个页面上就点亮哪个：

| 检查项 | 作用 | 缺了怎么办 |
| --- | --- | --- |
| JDK（javac / keytool） | 编译 Java、生成签名证书 | 点「一键补齐」，apt 装 openjdk-17-jdk-headless |
| Android build-tools | aapt2 打包资源、d8 生成 dex、zipalign、apksigner | 从 Google 官方清单取最新稳定版，镜像下载（约 65MB） |
| SDK Platform（android.jar） | 编译时的 API 桩 | 同上（约 65MB） |
| zip / unzip | 合并 dex | apt 装 zip unzip |

「一键补齐」跑在后台任务里，能实时看进度；装完页面自动变成「环境就绪」。全部来自官方：版本号读 `dl.google.com/android/repository/repository2-3.xml`，包体走国内镜像测速择优（腾讯云 AndroidSDK 镜像实测 15–20MB/s，Google 源兜底）。

**生成步骤**：

1. 选站点自动带出域名，或手填 App 名称 / 站点地址 / 包名 / 版本；
2. 想换图标就传个 512×512 PNG，不传用默认图标；
3. 点「生成 APK」，10–30 秒出成品，列表里直接下载。

**打包出来的 App 行为**：站内链接留在 App 内、返回键可回退页面、站外链接交系统浏览器、文件下载走系统下载器、明文 HTTP 站点也能用、Cookie 与本地存储正常（登录态不会每次都要重登）。

**签名**：首次打包时自动生成 `/www/server/panel/ssl/app/quicpanel.jks`（RSA 2048、30 年），口令存同目录 0600 文件。**同一个包名升级必须用同一张证书**，面板不会覆盖已有证书。

命令行也能打包，便于 CI：

```bash
bash scripts/build_apk.sh "APP_NAME=陈雄博客" "APP_URL=https://blog.example.com" \
  "PKG=com.chenxiong.blog" "OUT=/tmp/blog.apk" "VER_NAME=1.2.0" "VER_CODE=3"
# 需要先：bash scripts/install_android_sdk.sh /www/server/android-sdk
```

---

## 11. 版本与更新

组件版本不用等面板发版：

- Nginx：读 nginx.org 下载页 → mainline / stable
- PHP：读 php.net releases JSON
- MySQL：读 dev.mysql.com（创新版 + LTS）
- Redis：读 download.redis.io/releases 目录（当前 8.12.2 一线）
- OpenSSL / PCRE2：OpenSSL 只跟 3.5 稳定线（4.x nginx 还没适配），PCRE2 取 GitHub releases 最新
- PECL 扩展：读 pecl.php.net，**优先 stable 通道**，不会给你装 RC

面板本体和"推荐版本"由发布方通过 `releases/manifest.json` 推送：

```json
{
  "channel": "stable",
  "panel": { "version": "1.0.1", "url": ".../quicpanel-1.0.1.tar.gz", "sha256": "...", "notes": ["..."] },
  "components": {
    "nginx": { "recommended": "1.31.11" },
    "openssl": { "recommended": "3.5.10" },
    "pcre2": { "recommended": "10.50" },
    "php": { "recommended": "8.6.1" },
    "mysql": { "recommended": "8.4.13" },
    "redis": { "recommended": "8.12.2" }
  }
}
```

「更新」页有一张**组件清单**表，每个组件都显示 已装 / 官网最新 / 状态；下面是待升级列表，点哪行升哪行。改 OpenSSL 或 PCRE2 必须重编 nginx，所以清单底下单独给了个 **「升级 OpenSSL + PCRE2（重编 nginx）」** 按钮（等价于 SSH 跑 `bash scripts/install_toolchain.sh`，约 6-10 分钟，装完站点的 HTTP/3 0-RTT 才是真生效）。

用户点「检查更新」→ 面板整包：下载 → sha256 校验 → 备份 → 替换 → 重启 → `/api/health` 探活，失败自动回滚；组件：调用对应安装脚本原地升级。

更新源不可达时**不会白屏**：自动回落到安装包内置清单，组件照样能从官网升到最新，页面显示"内置清单"而不是一串英文报错。

---

## 12. 目录结构

```
/www/server/panel/            面板本体
├── app/                      FastAPI 后端
│   ├── core.py               路径约定 + sh() 统一命令出口（超时 / 审计 / 演示拦截）
│   ├── security.py           scrypt 口令、DB 会话、登录限速、CSRF 头校验
│   ├── versions.py           官网版本探测（6h 缓存 + 离线兜底）
│   ├── nginx_mgr.py          vhost 渲染 / 伪静态 / nginx -t / HTTP/3 自检
│   ├── stats.py              统计探针：注入脚本 / 上报清洗去重 / 按访客聚合
│   ├── report.py             监控报表：访问日志聚合 + 流量来路 + IP 属地（12h 缓存）
│   ├── qrlogin.py             扫码登录 / API 令牌（Bearer）/ 手机确认页
│   ├── waf.py                WAF：规则库（拦截/验证两级）/ 三层配置生成 / 品牌页 / 盾 / 自动封禁 / 日志解析 / 自测
│   ├── php_mgr.py            多版本 + 每站点 FPM 池 + PECL 扩展
│   ├── mysql_mgr.py          官方二进制安装 / 库用户 / 备份
│   ├── appbuild.py           打包 App：环境自检 / 构建任务 / 产物与签名证书
│   ├── optimize.py           四组优化参数与三档预设
│   ├── updater.py            manifest 更新通道
│   └── ...
├── web/                      单页前端（index.html / style.css / app.js）
├── scripts/                  install_nginx_http3.sh / install_php.sh / install_php_ext.sh
│                             install_mysql.sh / install_redis.sh / install_android_sdk.sh
│                             build_apk.sh（aapt2→d8→zipalign→apksigner）
│                             mirrors.sh（镜像测速择最快）/ cx（SSH 管理命令）
├── templates/android/        安卓外壳工程模板（清单 / MainActivity / 图标）
├── run.py                    启动入口（读 config.json 决定端口 / 入口 / HTTPS）
├── config.json               面板自身配置：端口、安全入口、证书路径
├── releases/manifest.json    内置更新清单
├── data/panel.db             SQLite（用户、会话、站点、库、任务、审计）
└── logs/                     面板日志与任务日志

/www/server/nginx/            Nginx 前缀（conf.d / rewrite / logs）
  └── conf.d/waf/            WAF 片段（site-<站点>.conf / chain-<站点>.conf / fpm-<站点>.conf / pages/403|429|challenge.html）
/www/server/php/<ver>/        PHP 各版本（lib/php.ini、bin/php）
/www/server/redis/            Redis（bin / conf / data / logs）
/www/server/android-sdk/      打包 APK 的工具链（build-tools / platforms）
/www/server/panel/apps/       生成的 APK 产物
/www/wwwroot/<站点>/          站点根目录
/www/wwwlogs/                 站点访问日志 + WAF 日志（waf-<站点>.log）
/etc/systemd/system/quicpanel.service
```

架构说明见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)。

---

## 13. 下载加速（国内）

安装脚本对每个候选镜像做 256KB Range 探测，按 `time_total` 择优，再下载整包：

| 组件 | 首选（实测最快） | 备选 |
| --- | --- | --- |
| PHP | 清华 TUNA | USTC / 阿里云 / 官网 |
| Nginx | 清华 TUNA | USTC / 阿里云 / nginx.org |
| MySQL | 清华 TUNA | USTC / 阿里云 / 官网 |
| Redis | 华为云 | 官方 download.redis.io |
| apt | 阿里云（24.04 deb822 与 22.04 sources.list 两种写法） | 失败自动回退 |
| pip | 清华 PyPI | 官方 |

实测（本机 2026-12）：TUNA 上 PHP 0.33s、Nginx 0.64s、MySQL 0.31s；Redis 华为云 0.46s（TUNA/USTC/腾讯云都没有 redis 目录，403/404）；官网直连 2~5s；`dev.mysql.com/get/...` 在国内基本拉不动，已从候选里去掉。

---

## 14. 安全说明

- 口令用 **scrypt** 加盐存储；首次启动生成随机口令，不写默认密码。
- 会话存 DB（cookie `qp_session`，`HttpOnly` + `SameSite=Strict`），可一键踢下线。
- 登录限速：同一 IP 10 分钟内 6 次失败即锁。
- 所有写操作强制带 `X-Requested-With: QuicPanel` 头（CSRF 防护），跨站表单打不进来。
- 所有系统命令走 `core.sh()` 单一出口：参数列表化（不经 shell 拼接）、带超时、全量写审计日志。
- 文件管理限定在 `/www/wwwroot`，路径穿越直接拒绝。
- MySQL root 口令落 `0600` 的 `mysql_root.cnf`，命令行用 `--defaults-extra-file` 传，不出现在 `ps` 里。
- 面板默认可选 HTTPS（`QP_TLS_CERT` / `QP_TLS_KEY`）。

---

## 15. 演示模式

没有干净机器也能先看界面：

```bash
QP_DEMO=1 QP_PORT=8899 python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8899
```

演示模式下所有系统命令都被拦截并返回合理假数据，文件操作落在 `demo/` 沙箱里，**不会碰真实系统**。仓库里的 `screenshots/` 就是这样跑出来的。

---

## 16. 已知边界

- 只支持 Debian 系（apt）。RHEL 系需要另写包管理和 service 适配。
- Nginx 默认源码编译（为了拿到 `http_v3_module`），首次约 2~4 分钟；急用可 `--repo` 走 nginx.org 官方二进制仓库。
- PHP 编译全家桶约 5~10 分钟，取决于机器。
- 面板不做容器隔离，权限模型就是 root + 单管理员（够用且简单）；多用户/RBAC 不在当前范围。

---

MIT License.
