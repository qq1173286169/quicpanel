# HTTP/3 实现与排错

## 1. 它到底是什么

HTTP/3 = HTTP 语义跑在 QUIC 上。QUIC 走 **UDP**，把 TCP 三次握手 + TLS 握手合成一次，还自带多路复用（没有 TCP 队头阻塞）和连接迁移。

对站长来说，能感知到的三点：

1. 首次连接更快（握手少了 1~2 个 RTT），0-RTT 复用会话时几乎零等待；
2. 弱网、丢包环境下页面加载明显更稳（一个流丢包不拖累其他流）；
3. **必须 HTTPS**，HTTP/3 没有明文版本。

## 2. 需要满足的条件

| 条件 | 说明 |
| --- | --- |
| Nginx 编译带 `--with-http_v3_module` | 发行版自带的 nginx 基本都没开，所以面板默认源码编译 |
| TLS 1.3 | 必须。QUIC 只认 TLS 1.3 |
| UDP 443 放行 | 最常被忘的一步。云厂商**安全组**和系统防火墙都要放 |
| OpenSSL ≥ 1.1.1 | 能跑 HTTP/3；要 **0-RTT** 需要 ≥ 3.5.1（或 QuicTLS / BoringSSL / LibreSSL） |

面板的 installer 已经把 `ufw allow 443/udp` 写进去了，云上还要去控制台安全组开 UDP 443。

## 3. 面板生成的配置

```nginx
server {
    listen 443 ssl;
    listen 443 quic reuseport;        # 第一个开 H3 的站点加 reuseport
    http2 on;
    http3 on;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_early_data on;                # 0-RTT，需 OpenSSL ≥ 3.5.1
    add_header Alt-Svc 'h3=":443"; ma=86400' always;
    ...
}
```

两个容易踩的点，面板已经处理：

- **`reuseport` 只能出现在一个 server 块上。** 多个站点都写 `listen 443 quic reuseport` 会导致 `nginx -t` 报 `duplicate listen options`。面板按站点创建顺序，只给**排序第一个**的 H3 站点加 `reuseport`，其余只写 `listen 443 quic`。
- **`Alt-Svc` 必须 `always`。** 否则 4xx/5xx 响应不带这个头，浏览器就不会升级到 h3。

## 4. 怎么验证真的生效

```bash
# 1) 编译参数里有没有 v3
nginx -V 2>&1 | tr ' ' '\n' | grep http_v3

# 2) UDP 443 有没有在听
ss -lunp | grep ':443'

# 3) 用 curl 直接发 HTTP/3 请求（curl 需带 HTTP/3 支持）
curl -I --http3 https://your.site/ | head -1     # 期望 HTTP/3 200

# 4) 看协商结果
curl -sI https://your.site/ | grep -i alt-svc    # 期望 h3=":443"
```

浏览器侧：DevTools → Network → 右键表头勾上 **Protocol**，刷新两次（第一次是 h2 + Alt-Svc 缓存，第二次才走 h3）。

面板概览页的「HTTP/3 状态」把这四项做成了一次性自检，红/绿直接给结论，不用自己敲上面这些命令。

## 5. 排错对照表

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `unknown directive "http3"` | nginx 没编 v3 模块 | 用面板重装 Nginx（源码编译），或检查 `nginx -V` |
| 浏览器一直 h2，Protocol 列没有 h3 | UDP 443 没通 | 云安全组 + `ufw allow 443/udp`，再 `ss -lunp` 确认 |
| `nginx -t` 报 duplicate listen options | 多个站点都带 `reuseport` | 面板已自动只留一个；手改配置时注意 |
| curl `--http3` 报 not supported | curl 本身没编 HTTP/3 | 用 `curl --version` 看是否有 HTTP3 字样，或改用浏览器验证 |
| 站点在 CDN 后面，h3 不生效 | CDN 终止了 QUIC | 到 CDN 侧开 HTTP/3，回源用 h2 即可 |
| 0-RTT 不生效 | OpenSSL < 3.5.1 | `nginx -V` 看 built with OpenSSL 版本；面板安装脚本会打印 |

## 6. 和 HTTP/2 的关系

不是替代关系，是并存：`listen 443 ssl` 仍然服务 h2/1.1，`Alt-Svc` 告诉浏览器"下次可以试试 h3"。所以老客户端不受影响，新客户端自动加速。回退也是自动的——QUIC 连不上，浏览器立刻退回 TCP。

## 7. 面板侧的实现位置

- 编译：`scripts/install_nginx_http3.sh`（源码走镜像，`.sha256` 取自 nginx.org）
- 渲染：`app/nginx_mgr.py::render_vhost()`（reuseport 分配、Alt-Svc、early_data）
- 自检：`app/sysinfo.py::http3_status()` + `app/nginx_mgr.py::h3_selfcheck()`
- 全局调参：`app/optimize.py`（`http3_early_data`、`quic_retry`、`quic_gso`）
