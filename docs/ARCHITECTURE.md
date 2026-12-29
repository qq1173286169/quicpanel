# 架构说明

## 1. 总体分层

```
┌──────────────────────────────────────────────────────────┐
│ web/  单页前端（原生 JS，无构建）                          │
│   侧栏 11 个视图 + 模态 + Toast + 任务进度轮询              │
└───────────────────────────┬──────────────────────────────┘
                            │ fetch /api/*  (cookie 会话 + CSRF 头)
┌───────────────────────────▼──────────────────────────────┐
│ app/api.py  REST 层（唯一 HTTP 入口）                       │
│   鉴权依赖 auth → 业务模块 → 统一返回                      │
├───────────────────────────────────────────────────────────┤
│ 领域模块                                                     │
│   nginx_mgr  php_mgr  mysql_mgr  redis_mgr                  │
│   cert_mgr   files_mgr                                    │
│   cron_mgr   optimize  sysinfo   updater   tasks           │
├───────────────────────────────────────────────────────────┤
│ app/core.py   路径约定 + sh()（系统命令唯一出口）            │
│ app/store.py  SQLite（aiosqlite）                          │
│ app/security.py  scrypt / 会话 / 限速 / CSRF               │
└───────────────────────────┬──────────────────────────────┘
                            │ subprocess / 文件 / systemd
┌───────────────────────────▼──────────────────────────────┐
│ 系统：nginx(HTTP/3) · php-fpm 池 · mysqld · sysctl · ufw   │
└──────────────────────────────────────────────────────────┘
```

面板自身**不依赖** Nginx/PHP/MySQL/Redis 运行（uvicorn 直起），所以组件升级、崩了都不影响你登录面板。

面板自己的启动参数（端口 / 安全入口 / HTTPS 证书）不写在 systemd 单元里，而是 `config.json`：
`run.py` 启动前读它，`cx` 命令和面板「设置」页都只改这个文件，改完重启进程即可生效。
安全入口由 `main.py` 的一个中间件实现：设了入口后，除 `/<entry>` 与 `/api`、`/static` 以外的路径一律 404。

## 2. 命令执行：单一出口

所有系统操作只走 `core.sh()`：

```python
async def sh(args, timeout=60, check=False, cwd=None) -> dict
```

- `args` 是**列表**，不拼 shell 字符串 → 天然免疫注入；
- 统一超时，避免某个命令卡死面板；
- 每次调用写一条审计（谁、什么时间、跑了什么、返回码）；
- **DEMO 拦截**：`QP_DEMO=1` 时不真的执行，返回合理假数据（`nginx -V`、`systemctl`、`mysql --version`、`php -v`、`ss -lntup` 都有对应 mock），文件与配置写入 `demo/` 沙箱。

这一层是"能安全地把 root 权限交给一个 Web 面板"的前提。

## 3. 数据模型（SQLite）

| 表 | 用途 |
| --- | --- |
| `users` | 管理员（scrypt 口令） |
| `sessions` | 会话（token、IP、UA、过期） |
| `sites` | 站点：域名、根目录、类型、PHP 版本、SSL、HTTP3、强制 HTTPS、伪静态 key |
| `databases` | 库名、用户、字符集、备注 |
| `tasks` | 后台任务：类型、状态、进度、日志路径 |
| `audit` | 审计日志 |
| `settings` | 键值配置（更新源、缓存、上次应用时间等） |
| `cron_jobs` | 计划任务镜像（真源在 `/etc/cron.d/quicpanel`） |

面板自身的端口 / 安全入口 / HTTPS 不在数据库里，而在 `config.json`：它是"进程怎么起来"的配置，
和"面板管什么"的业务数据分开，重启进程前就要能读到。

选 SQLite 的理由：装面板时机器上可能还没有 MySQL，面板不该被自己要管的东西拖住；单管理员场景下 SQLite 完全够，还少一个常驻进程。

## 4. 站点配置的生成链路

```
POST /api/sites
  → 校验（站点名 slug、域名格式、端口、PHP 版本是否存在）
  → DB 写入
  → nginx_mgr.render_vhost(site)      # 生成 conf.d/<slug>.conf
  → nginx_mgr.save_rewrite(slug, key) # 生成 conf.d/rewrite/<slug>.conf
  → nginx -t
       ├─ 通过 → reload
       └─ 失败 → 还原 .bak，返回 nginx 错误原文给前端弹窗
```

`apply_all()` 负责对账：DB 里有但磁盘上失效的配置改名 `.conf.disabled`，避免 reload 时因为一条坏配置整个 Nginx 起不来。

伪静态独立成文件的设计见 README 第 4 节。

## 5. PHP 多版本与进程池

- 版本目录：`/www/server/php/<ver>/`，互不干扰，可共存。
- 每个站点一个 FPM 池：socket `/run/php/qp-<slug>-<ver>.sock`，systemd 单元 `qp-php<ver>`。
- 好处：单站点跑飞不会拖垮同机其他站点；改某站点 PHP 版本只重启一个池。
- 扩展：`install_php_ext.sh` 走 PECL **stable 通道**，可钉版本，装完自动写 ini 并重启对应池。

## 6. 后台任务与进度

安装/升级动辄几分钟，不能占着 HTTP 请求：

1. `POST` 触发生成 `tasks` 记录，返回 `task_id`；
2. 子进程跑 shell 脚本，脚本按约定往 stdout 打 `[QP] <0-99> <msg>`；
3. `tasks.py` 逐行解析，更新 DB 进度；
4. 前端弹窗轮询 `/api/tasks/<id>` 显示进度条；完成后刷新当前视图。

断线重进也能看到任务状态，因为进度落在 DB 而不是内存。

## 7. 版本探测与更新通道

- `versions.py`：抓官网页面/JSON 抽版本号，6h 缓存，抓不到用内置兜底值。**永远不猜**，抓不到就明确报错。
- `updater.py`：manifest 驱动。
  - 面板整包：下载 → sha256 → 备份 → 替换 → 重启 → `/api/health` 探活 → 失败回滚；
  - 组件：调对应安装脚本原地升级；
  - 远端不可达 → 回落安装包内置 `releases/manifest.json`，并在 5 分钟内记住失败，避免每次点检查都等超时；
  - 结果缓存按**面板版本号**分键，升级后旧缓存自动失效；返回值再做一次"只保留真升级"的兜底过滤，绝不把降级当更新推给用户。

## 8. 安全模型

| 面 | 措施 |
| --- | --- |
| 认证 | scrypt 加盐；首启随机口令写 `initial_password.txt`(0600) |
| 会话 | DB 存 token，cookie `HttpOnly` + `SameSite=Strict`，可在设置页踢下线 |
| 暴力破解 | 同 IP 10 分钟 6 次失败锁定 |
| CSRF | 所有写操作校验 `X-Requested-With: QuicPanel` |
| 命令注入 | `sh()` 只收列表参数 |
| 路径穿越 | `files_mgr` 强制 `realpath` 落在 `/www/wwwroot` 内 |
| 密钥泄露 | MySQL root 口令 0600 文件 + `--defaults-extra-file`，不进 `ps` |
| 越权升级 | 面板进程以 root 跑（管 Nginx 必须），因此面板端口不应暴露公网；建议只开内网/跳板 + 可选 HTTPS |

## 9. 扩展点

想加东西基本只动两处：

1. 新功能模块 → `app/xxx_mgr.py`，命令走 `core.sh()`；
2. 挂路由 → `app/api.py` 加一组，前端 `web/app.js` 加一个 `VIEWS.xxx` 与 `NAV` 项。

新增伪静态预设：`nginx_mgr.REWRITE_PRESETS` 加一项即可，前端 chips 自动出现。
新增优化参数：`optimize.py` 的组定义里加键，页面自动渲染。
新增组件（如 Redis）：照 `redis_mgr.py` 写一个 `xxx_mgr.py`（info / install / save_config / restart），
配一个 `scripts/install_xxx.sh`（镜像测速 → 下载 → 编译 → systemd），再在 `updater.check()` 里加一段版本比对。

## 10. 目录约定

`BASE=/www`（DEMO 时为 `demo/`），单一变量控制所有路径，所以演示模式才能整目录搬到沙箱而不用改任何业务代码。

## 打包 App（app/appbuild.py）

- 依赖只有官方工具：JDK + Android build-tools + platform + zip，全部由 `scripts/install_android_sdk.sh` 装到 `<SERVER>/android-sdk`。
- `tools()` 是唯一的环境真相来源：页面、构建入口、API 都读它，缺项直接给 `fix` 文案，不让用户猜。
- `build()` 先校验 `tools()` 再起任务；任务参数以 `KEY=VALUE` 传，不拼 shell 字符串。
- 构建脚本产出 `<pkg>-<ver>.apk` 与同名 `.json` 元信息，列表页只读元信息，不解析日志。
- 签名证书固定为 `PANEL_DIR/ssl/app/quicpanel.jks`，口令 0600 落盘；**不要自动轮换**，否则老用户装不上新版。
