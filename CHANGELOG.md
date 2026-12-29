# 更新记录

## 1.9.2 — 2026-12-29

- **离线安装包**：`scripts/lib.sh` 的 `fetch()` 现在先看 `/www/qp-offline`（`QP_SRC_CACHE` 可覆盖），命中本地同名包就跳过公网下载；Redis 安装脚本同样支持。
- 新增 `scripts/offline_pack.sh`：按官方源 + 国内镜像下载 Nginx / OpenSSL / PCRE2 / zlib / PHP / Redis / MySQL（**MySQL 用官方完整二进制包，不用 minimal**），生成 `manifest.json`（版本/大小/sha256）并打成一个 tar.gz。
- 面板「更新」页新增「离线安装包」卡：目录、就绪包数/总数、每个组件是否齐全、生成时间。
- 新增 `GET /api/offline`。
- 本次实测离线包：7 个安装包合计 949.6MB，逐个通过 gzip -t / xz -t 完整性校验。

## 1.9.1 — 2026-12-29

- **Redis 改密码升级为面板弹窗**：不再用浏览器原生 prompt，弹窗自带 24 位随机密码、「随机生成」按钮、位数校验（≥ 8 位）。
- 保存即写入 `redis.conf` 的 `requirepass` 并重启 Redis，弹窗明确写清「连接会断约 1–3 秒、客户端需支持重连、应用连接配置要同步改」。
- 改完弹出新口令，可一键复制。
- 新增 `GET /api/redis/password/suggest`。

## 1.9.0 — 2026-12-29

- **配置文件中心**：新增 Nginx（nginx.conf / 全局调优片段 / WAF 全局）、MySQL（quicpanel.cnf）、Redis（redis.conf）、PHP（每个版本独立 php.ini）的在线编辑入口，分别挂在「优化」「数据库」「Redis」「PHP」页底部。
- **每条参数都写了说明**：作用、默认值、影响范围、调优建议；点右侧说明会定位到左侧对应行，说明库覆盖四类组件 40+ 个常用指令。
- **改配置不会把服务改死**：保存前自动备份（`<文件名>.<时间戳>.qpbak`，留最近 5 份），保存后跑组件自己的语法校验（nginx -t / php-fpm -t / mysqld --validate-config / redis 临时实例），不通过自动回滚且不重载。
- 安全：白名单外的路径读不到（防穿越）；空内容直接拒绝；单文件上限 1MB。

## 1.8.0 — 2026-12-29

- **站点 TLS 1.0–1.3 逐版本开关**：站点设置里四个开关（TLS 1.0 / 1.1 / 1.2 / 1.3）可自由取舍，默认 1.1/1.2/1.3 开、1.0 关；保存即重写 vhost 并重载。
- 兼容老设备：勾到 1.1 用 legacy 套件 + `@SECLEVEL=1`，勾到 1.0 用 `@SECLEVEL=0`，否则 OpenSSL 3.x 的默认安全等级会直接把这两档拒掉；TLS1.0 的 nginx 关键字按 `TLSv1` 生成。
- 只留 1.2/1.3 时自动回到现代 AEAD 套件（GCM/CHACHA20），不带任何降级参数。
- HTTP/3 不受影响：QUIC 协议固定 TLS1.3，站点详情里会标注「HTTP/3 强制 TLS 1.3」。
- 老库自动补 `sites.tls_versions` 列，升级无需改库。

版本号规则：`主.次.修订`。面板升级走 manifest（整包替换 + 探活回滚），组件升级走各自安装脚本。
每次发版只需要改三处：`app/__init__.py` 的 `__version__`、`web/index.html` 的初始版本号、`releases/manifest.json`。

## 1.7.1 — 2026-12-29

**面板 H3 改为 HTTPS 之上的可选项**

- 面板没开 HTTPS 时，「面板走 HTTP/3」开关灰掉、按钮禁用，并写明原因，另给「去开面板 HTTPS」引导按钮；
- 面板开 HTTPS 后 H3 才是可选项：勾了就开、不勾就只用 h2/HTTP1.1，随时可关；
- 入口回源协议跟随面板状态（面板 HTTPS → `proxy_pass https://127.0.0.1` + `proxy_ssl_verify off`）；
- 关闭面板 HTTPS 会连带撤掉 H3 入口并 reload，不会留下指向不存在端口的半开配置。

**顺带修掉前端切页竞态**

- 每次路由先 abort 上一页未完成的请求；晚到的响应不再把当前页盖掉（此前出现过「点设置却显示概览」）；
- 被中止的请求也不会继续占浏览器连接，切页更快。

## 1.7.0 — 2026-12-29

**访问时高度适配 HTTP/3（H3 优先，而不是"支持就行"）**

1. **站点侧 H3 优选**（默认开 HTTP/3 就有）
   - `Alt-Svc: h3=":443"; ma=86400; persist=1` —— 带 persist，浏览器关掉重开也还记得用 h3；
   - `ssl_early_data on`（0-RTT）+ 回源 `Early-Data $ssl_early_data`，让后端知道这是可重放的 0-RTT 请求；
   - `quic_retry on` 抗放大攻击、`quic_gso on` 批量发包、`http3_max_concurrent_streams 256`（默认 100 容易排队）；
   - `reuseport` 只在主站出现，避免多个 server 抢同一 UDP 端口；
   - `Alt-Used: h3` 方便回源/日志判断。
2. **面板自身走 HTTP/3**
   - 设置页新增「面板 HTTP/3 加速」：开关 + 端口（默认 8443），一键生成 Nginx 入口，终结 TLS/QUIC 后反代回面板；
   - 443 留给站点（`reuseport` 同端口只能一次），面板入口拒绝占用 443 并给中文提示；
   - 生成失败/语法不过自动回滚配置文件，不会把线上 nginx 弄挂。
3. **看得见 h3 有没有生效**
   - 顶栏新增协议徽标（H3 / H2 / H1），取浏览器 `performance.nextHopProtocol`，就是这次访问真实用的协议；
   - 报表新增「连接协议」卡片：按日志 `$server_protocol` 统计 HTTP/3 / HTTP/2 / HTTP/1.1 占比，KPI 里也给出 `h3_pct`；
   - 协议名归一（`HTTP/2.0` → `HTTP/2`），日志没带 proto 字段时明确提示去应用默认日志格式。
4. **测试**
   - 全链路自测 117 项（新增 H3 优选参数 4 项、面板 H3 入口 7 项、报表协议 2 项）；
   - 浏览器走查 34 项（新增协议徽标 2 项、报表协议卡片 1 项、面板 H3 开关 2 项）。

## 1.6.2 — 2026-12-29

**全链路自测 + 一批"看着成功其实没生效"的问题**

1. **修掉的真 bug**
   - 优化页改 `worker_connections` 以前只写 http 级片段、events 块没变 → 现在真写进 `nginx.conf` 的 events 块（改前备份 `.conf.qpbak`）；
   - 静态站/反代站硬套 WordPress 这类自带 `location /` 的伪静态，会生成两个 `location /`、`nginx -t` 直接报错 → 预设按站点类型过滤 + 后端校验 400 + 渲染兜底；
   - 前端快速切页：上一个页面晚到的请求会把当前页盖掉、或一直停在"加载中" → 每次路由换一个新 `#view` 节点，旧请求写到已脱离文档的旧节点；
   - PHP 扩展目录在异步路由里同步请求 pecl.php.net（20 个扩展 × 2 个请求 × 8 秒），断网时把整个 worker 卡 27 秒 → 改线程池 + 12 小时缓存 + 6 秒总预算；
   - `/api/settings` 以前收什么都存，连没人读的 `session_hours` 也"保存成功" → 白名单，未知项 400；
   - 同名数据库重复创建 500 → 400 并给中文提示。
2. **性能与稳定性**
   - 概览 / PHP / 组件清单里的 psutil、子进程调用统一走 `asyncio.to_thread`，一个慢页面不再拖死其它接口；
   - IP 属地批量查询加 5 秒总预算，第三方挂了或被墙也立刻出报表；
   - 慢请求埋点：>2 秒的 `/api/*` 记 warning，并回 `X-QP-Cost` 响应头。
3. **移动端**
   - 顶栏收起副标题与用户名、报表/表格在各自容器内横向滚，390px 宽不再整页横向溢出。
4. **测试**
   - `tests/e2e_test.py`：104 项，接口返回 + 生成文件双重校验（含 `nginx -t` 语法校验、改口令全流程、扫码/Bearer、WAF 盾、伪静态、报表热度榜与属地缓存）；
   - `tests/ui_walk.py`：29 项，真浏览器把 15 个页面逐个打开、抓 console 报错，并抽验站点类型联动、报表时间档、优化档位、WAF 盾、设置保存刷新后仍在、移动端溢出；
   - `tests/run_all.sh` 一条命令跑完三套。

## 1.6.1 — 2026-12-29

**URL 热度榜 Top 20**

- 报表页新增「URL 热度榜 Top 20」：排名、路径、页面标题、浏览、访客（探针口径按访客 ID 去重）、占比，前三名绿色高亮；
- 探针上报时连带记录页面标题，所以即使当前是日志口径，榜上也能显示标题（探针见过的路径）；
- 没开探针时自动隐藏「访客」列，并在标题栏写清原因（只数被请求的路径），不给看不懂的空列；
- 修复探针统计 SQL 没取 `title` 列导致的 `No item with that key`。

## 1.6.0 — 2026-12-29

**网站监控报表 + 前端统计探针 + IP 属地 + 扫码登录（App 走 API 模式）**

1. **监控报表（入口在顶栏标题左侧「报表」按钮）**
   - KPI：PV / UV / 会话 / 平均停留 / 跳出率 / 探针覆盖率；日志口径时改为 独立 IP / 流量 / 4xx+5xx / 爬虫占比；
   - 访问趋势：每小时 PV（实线面积）+ UV（虚线），24 小时 / 7 天 / 30 天三档；
   - 流量来路：直接 / 搜索引擎 / 社交平台 / 外部链接四分类 + 外链 host 明细；
   - IP 统计：Top 12 表（次数、占比、属地、运营商、设备、最近时间），属地读 12 小时缓存；
   - 设备、浏览器、热门页面、爬虫、状态码分块展示，一屏能看完，不做宝塔那种堆砌。

2. **前端统计探针（默认全站开）**
   - nginx 用 `sub_filter` 往 HTML 的 `</head>` 前注入 `<script src="/__qp_stat.js" defer>`；
   - 静态资源、PHP、反代、静态站 HTML 四个 location 都覆盖；注入片段里 `gzip off`，否则压缩后 `sub_filter` 不生效；
   - 探针上报 `/__qp_stat/hit` 由 nginx 反代回面板 `/api/stat/hit?site=<站点>`，不暴露面板端口；
   - 浏览器端用 `sendBeacon` 上报 PV / 停留时长，UA 判 bot 直接不发 —— 爬虫天然不计入，数据是真人流量；
   - 服务端 2 秒内同 (访客, 路径) 去重、每 IP 300 次/分限流，`stat_hits` 保留 90 天。

3. **口径自动判定（不装、不骗人）**
   - 探针覆盖率 ≥ 40% 时用探针口径（PV/UV 按访客 ID 去重），否则退回日志口径；
   - 报表下方直接写原因（探针没注入成功 / 站点不是 HTML / 覆盖率多少），不给一堆看不懂的数字。

4. **IP 属地（第三方开放接口 + 12 小时缓存）**
   - 默认 `ip-api.com` 批量接口（100 个/请求、中文地名），可切 `api.ip.sb` 或自定义 URL 模板；
   - `ip_geo` 表按 IP 缓存，默认 12 小时可调 1–168，过期才重查；第三方挂了只是不补新 IP，报表照常出；
   - 内网 / 局域网 IP 直接标「内网」，不外发查询；面板里有「自测」「清空缓存」按钮。

5. **扫码登录 + API 令牌**
   - 登录页两个 tab：口令登录 / 扫码登录；二维码 60 秒有效，手机扫码后在手机页确认；
   - 扫码确认可选「我是 App，发一个 API 令牌」→ 面板签发 `qp_xxx`，App 用 `Authorization: Bearer` 调 API，
     不碰 cookie，Token 可单独吊销；
   - 手机确认页可用面板账号口令验证身份，也可在已登录状态下直接确认。

6. **修复**
   - `/api/stats` 读取探针配置时多余的 await 导致 500；
   - PHP 站的 `.html` 页面之前不注入探针，现在补了 html location。

## 1.5.0 — 2026-12-29

**WAF 全面 Cloudflare 化：品牌拦截页 + 智能分级 + 一键开盾 + 自动封禁**

1. **品牌拦截页（真页，不是默认 nginx 页）**
   - 403「访问被拦截」/ 511「正在进行安全验证」/ 429「请求有点太频繁了」三张 SSI 页面，
     深绿渐变底 + Q 徽标 + 命中原因 + 信息表（Ray ID / 时间 / 你的 IP / 访问域名 / 请求行）+ 怎么办；
   - 信息表由 nginx `ssi on` 实时注入，不是静态文案；面板里三个「预览」按钮可直接看真页面（SSI 用示例值填充）。

2. **判定链搬到 location 层（关键修复）**
   - 实测 nginx 1.18 / 1.27：server 层的 `if ($map变量) { return 403; }` 不触发 `error_page`，
     客户端只能拿到 162 字节默认页；改用 `location` 层 `include chain-<站点>.conf` 后正常渲染自定义页；
   - vhost 的静态资源 / PHP / 反代 / 静态首页四个 location 各 include 一次；
   - 规则 map 只吃 `$uri` / `$args`（不用 `$request_uri`），并靠 `$waf_int` 让 `/__qp_waf/` 自身页面豁免，
     否则内部跳转会被规则二次命中、页面出不来。

3. **规则分两级：拦截（403）与验证（511）**
   - 确定性攻击直接 403；扫描型 UA、可疑参数组合等改送验证页；
   - 验证页 JS 写 `qp_clear=qp1-<随机>`（30 分钟）后自动刷新放行；
   - 通行 cookie **只放行验证级**，硬拦截规则有 cookie 也照样 403。

4. **盾（对应 Cloudflare I'm Under Attack）**
   - 1 / 6 / 24 小时或一直开，页面有倒计时，到期后台任务自动关；
   - 开盾时全局限速收紧到 5r/s（burst 10），首次访问的非静态资源先过一次验证；
   - 静态资源与白名单不受挑战，老访客拿 cookie 几乎无感。

5. **自动封禁 + 黑名单**
   - 每 2 分钟扫日志：同一 IP 窗口内被拦超阈值即封（默认 10 分钟 20 次 → 30 分钟），可「保存并立即扫描」；
   - 封禁名单倒序显示剩余时间，支持手动封 / 单条解封 / 全部解封；到期自动解除，白名单永不封。

6. **前端 WAF 页重做**：防护状态卡（含三个页面预览 iframe）、盾卡、自动封禁卡、封禁名单卡、
   预设独立卡、站点防护表、规则清单（自定义规则可选拦截/验证）、白名单、日志（状态列区分 403/511、命中列细分类型）。

7. **接口新增**：`POST /api/waf/shield`、`POST /api/waf/autoban`、`POST /api/waf/autoban/run`、
   `POST /api/waf/blacklist`、`GET /api/waf/preview?kind=403|429|challenge`；`GET /api/waf` 增返 shield / autoban / blacklist / stats。

8. **真机验证（nginx 真实 vhost，非 mock）**：`/.env`→403(3034B)、`?id=1 union select`→403、
   `?a=<script>`→511 且显示验证文案、`/wp-config.php`→403、`/wp-content/uploads/x.php`→403、`/.git/config`→403、`/`→200；
   SSI 正确注入 Ray ID / 时间 / IP / 域名 / 请求行；`wp-login.php` 连打 12 次 → 502×5 + 429×7 且显示限速页；
   cookie 语义（无 cookie 挑战 511 / 有 cookie 挑战 200 / 有 cookie 硬拦仍 403）；黑名单 IP 首页即 403；
   盾模式首访 511、带 cookie 200、静态资源不挑战。冒烟 64 项全过。

## 1.4.0 — 2026-12-28

**新增 WAF 防火墙（独立模块 + 独立页面），带 WordPress 专属规则**

引擎选择：全部用 nginx 自带能力实现，**不引入 ModSecurity / naxsi 这类 C 模块**。

- 规则层：`map` 正则匹配 URI / 查询参数 / User-Agent / 请求方法，四维任一命中即拦；
- 频率层：`limit_req_zone` 分四档（普通 / 登录 / xmlrpc / cron），超限回 429；
- 证据层：条件 `access_log`，每个站点一个 `waf-<站点>.log`，记录 IP、请求、状态、命中维度；
- 为什么不用第三方引擎：ModSecurity 要 libmodsecurity + 连接器、naxsi 要额外 `--add-module`，
  nginx 每次跟新版本都得重编一次，最容易出现「面板升级了、WAF 编不过」。
  本方案纯配置生成，任何 nginx 1.19+ 直接可用。

**规则集**

- 通用 16 条：SQL 注入（union select / sleep / outfile / information_schema）、
  XSS（script / onerror / javascript: / iframe）、路径穿越、命令注入、PHP 代码注入、
  敏感文件（.git / .env / .svn）、备份文件探测、扫描器 UA（sqlmap / nikto / nuclei / wpscan）、
  危险方法（TRACE / TRACK）；
- WordPress 10 条：上传目录禁执行 PHP、wp-config.php 禁直连、debug.log 泄露、
  `?author=N` 用户枚举、`/wp/v2/users` REST 枚举、xmlrpc 拒绝、readme/license 版本泄露、
  install.php 重装探测、wp-content 备份包探测、后台主题/插件编辑器。

**面板能力**

- 三档预设：通用 / WordPress / 严格（严格档把限速收紧到 30r/s、登录 6r/m）；
- 「拦截 / 只记录」一键切换，先观察误判再上强度；
- 站点表格单独开关，可单独把某站标成 WordPress；
- 每条规则可开关，支持自定义正则（自动拦掉 `$` `"` `{}` `;` `#` 这些 nginx 雷字符）；
- IP / URL 前缀白名单；
- 拦截日志表格（时间 / IP / 请求 / 状态 / 命中维度）+ 一键清空；
- 规则自测：8 个攻击样本跑一遍正则，告诉你哪条会拦、哪条没开；
  真机模式下还会按 Host 头对 127.0.0.1 发真实请求验证 403。

**工程细节**

- `app/waf.py`（新）：规则库、两层配置生成、日志解析、自测；
- 站点 vhost 模板增加 `include .../waf/site-<站点>.conf`（80 与 443 都挂），
  未启用时文件里只有注释，等于零开销；
- WAF 生成失败会**整体回退**（http 层与站点层一起清空），不会把站点拖死；
- 建站 / 改站时先铺 WAF 片段再渲染 vhost，保证 include 一定存在。

## 1.3.0 — 2026-12-28

**组件全部升到官网最新，并把 nginx 的编译底座换成新版本**

| 组件 | 旧 | 新 |
| --- | --- | --- |
| Nginx | 1.31.11 | 1.31.11（编译底座换新） |
| OpenSSL | 系统 3.0.2 / 3.0.13 | **3.5.10**（自编，原生 QUIC） |
| PCRE2 | 系统 10.39 | **10.50**（自编，带 JIT） |
| MySQL LTS | 8.4.7 | **8.4.13** |
| PHP | 8.6.1 / 8.5.14 / 8.4.18 | 8.6.1 / 8.5.14 / **8.4.29** |
| Redis | 8.12.2 | 8.12.2（已是最新） |
| Android build-tools / platform | 37.0 / 37.2 | 不变（已是最新） |

**新增**

- `install_openssl.sh`：编译官网 3.5 稳定线最新版到 `/www/server/openssl/<ver>`，写 `ld.so.conf.d` 并维护 `current` 软链。
- `install_pcre2.sh`：编译 PCRE2 最新版（带 JIT）到 `/www/server/pcre2/<ver>`，同样维护 `current`。
- `install_toolchain.sh`：OpenSSL + PCRE2 + 重编 nginx 一条龙，面板「更新」页一个按钮即可。
- `install_nginx_http3.sh` 默认用自编的 OpenSSL 3.5 + PCRE2 编译（`--system-ssl` 可退回系统库）；编译结束直接打印 `built with OpenSSL x.y.z` 与 HTTP/3 模块检查结果。
- 更新页新增「组件清单」表：每个组件显示已装、官网最新、状态（最新 / 可升级 / 未安装），数据来自新接口 `GET /api/components`。
- 更新检查把 OpenSSL、PCRE2 也纳入比对（读 `current` 软链指向的版本）。
- MySQL 版本探测补读 8.4 专属页，能拿到 LTS 线真实最新小版本（之前只看主页，永远停在 8.4.7）。

**修复**

- Redis 的「升级」按钮点了报「不支持的组件」：组件升级接口里根本没有 redis 分支，现在补上并按 manifest 推荐版本安装。

## 1.2.0 — 2026-12-26

**新增「打包 App」：站点一键出安卓 APK**

- 页面先自检四样东西：JDK（javac/keytool）、Android build-tools（aapt2/d8/zipalign/apksigner）、SDK Platform（android.jar）、zip；缺哪项点亮哪项，支持「一键补齐」后台安装。
- 工具链不写死版本：从 Google 官方 `repository2-3.xml` 取最新稳定 build-tools 与 platform；包体走国内镜像测速择优（腾讯云 AndroidSDK 镜像实测 15–20MB/s，官方 dl.google.com 兜底）。
- 构建不依赖 gradle：aapt2 编译资源 → javac（--release 8）→ d8 生成 dex → zip 合并 → zipalign → apksigner 签名，产物是可直接安装的签名 APK。
- WebView 外壳功能：站内链接留在 App、返回键回退、站外链接交系统浏览器、文件下载走 DownloadManager、允许明文站点、Cookie/本地存储保留登录态。
- 首次打包自动生成签名证书（RSA 2048 / 30 年）并固定复用；包名与版本号在页面校验，版本序号自动 +1 方便连发。
- 产物列表可下载、可删除，元信息（包名/版本/sha256/大小）落在 APK 旁边的 json 里。
- 命令行入口 `scripts/build_apk.sh` 与 `scripts/install_android_sdk.sh`，方便接 CI。

**修复**

- **PHP / MySQL / Redis / Nginx 安装、PHP 扩展安装、面板整包升级任务启动报 500**：这些入口调用的任务是协程，之前没 await，直接返回了 coroutine 对象。现全部改为异步并 await，实测点「安装」能正常起后台任务。

## 1.1.0 — 2026-12-26

**新增**

- **Redis**：源码编译装最新版（当前 8.12.2，版本实时取自 download.redis.io），默认只监听 `127.0.0.1` + protected-mode；面板可调 9 项参数（`maxmemory` / `maxmemory-policy` / `appendonly` / `appendfsync` / `save` / `timeout` / `tcp-keepalive` / `databases` / `io-threads`）、可设访问密码、可一键升级；页面带内存占用、命中率与 PHP/WordPress 接入片段。
- **SSH 管理命令 `cx`**（大写 `CX` 同样可用）：交互菜单 + 子命令 `info / restart / start / stop / log / port / entry / account / password / https / uninstall`。
- **安全入口**：可把登录地址改成 `http://IP:端口/自定义后缀`，开启后根路径与其它路径一律 404，扫描器扫不到登录页；`/api`、`/static` 不受影响。
- **面板 HTTPS**：自签证书一键开启，uvicorn 直接以 TLS 启动；关闭同样一条命令。
- **`run.py` + `config.json`**：端口、入口、证书从配置文件读取，改配置只需重启进程，不再改 systemd 单元。
- **面板内改密**：面板口令、面板用户名、MySQL root 口令、库用户密码、Redis 密码都能在界面里改。

**优化**

- 更新检查缓存按面板版本分键，升级后旧缓存自动失效。
- 更新清单不可达时快速回退内置清单（5 分钟内不再等超时），界面显示「内置清单」而不是英文报错。
- 更新结果加兜底过滤，绝不把「降级」当更新推给用户。
- 未知 `/api/*` 路径返回 JSON 404，不再掉回前端首页。
- 表格行内按钮、长路径、侧栏底栏信息等排版问题修正。

## 1.0.0 — 2026-12-26

首个版本：

- 一条命令安装，面板里装 Nginx / PHP / MySQL，全部官网最新版。
- Nginx 源码编译带 `--with-http_v3_module`，站点级 HTTP/3（QUIC、Alt-Svc、0-RTT），概览页四项自检。
- 伪静态独立文件 + 9 种预设，保存前 `nginx -t`，失败回滚。
- 优化页四组参数（Nginx / PHP / MySQL / 内核）三档预设，一键应用并 reload。
- PHP 多版本 + 每站点独立 FPM 池 + PECL stable 扩展。
- MySQL 官方二进制、库用户管理、备份恢复、慢查询。
- 证书（acme.sh / 自签）、文件管理、计划任务、防火墙与端口、审计日志。
- 国内镜像自动测速择优（apt / pip / PHP / Nginx / MySQL）。
- manifest 更新通道：面板整包升级带备份、探活、失败回滚。
