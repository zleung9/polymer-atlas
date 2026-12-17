# Polymer Atlas 2.0 可选加密入口部署与验收

当前[正式服务](http://10.26.15.53:18803/dataset)仅供可信内网使用，采用 `ATLAS_AUTH_MODE=temporary`，尚未启用传输层安全协议（TLS）或邮件投递。本文的 `18804` 仅用于将来部署加密入口的示例。日常维护请使用[正式部署说明](../deploy/V2.md)。

启用加密与切换登录模式是两项独立变更。启用邮箱验证前，主机名、证书信任链、成员网络访问和邮件投递均需通过验收。[身份配置](identity.md)列出了邮件服务参数。

## 入口边界

[加密覆盖配置](../deploy/compose.tls.yml)和[代理配置](../deploy/nginx-atlas.conf)配合[基础配置](../deploy/compose.v2.yml)使用，需 Docker Compose 2.24.4 或更高版本。应用与 Nginx 共用网络命名空间，应用只监听容器回环地址 8000，代理监听 8443。覆盖配置替换原有端口发布规则，宿主机只发布加密入口。数据库和科学数据卷沿用现有配置。代理无法读取应用环境中的邮件、数据库和管理凭据。证书只挂载至代理。

代理保留原始 Host、Origin、分块偏移、范围请求及跨站请求伪造防护头。它用实际连接来源重建转发地址，应用只信任回环代理。若前方还有其他代理，须先明确可信节点，验证来源地址及登录限流。代理禁用请求和响应缓存，单个上传分块最多 16 MiB。代理访问日志只记录方法、状态、发送大小及耗时，应用关闭通用请求日志，业务审计保留。

## 隔离自测

从仓库根目录运行。仅需 Python 3.9 及以上版本和 OpenSSL 1.1.1 及以上版本即可进行第一步。第二步还需要可用的本地 Docker 守护进程、已有的 `python:3.12-slim` 和 `nginx:alpine` 镜像，由有 Docker 权限的非 root 用户执行。

```bash
python3 scripts/verify_tls.py self-test
python3 scripts/verify_tls.py isolated
```

脚本生成仅供回环地址使用的一日临时证书，在内存中校验证书、密钥配对和主机名，并检查错误主机名是否被拒绝。隔离模式使用两个临时容器和随机回环端口，依次检查合成健康响应、转发头、16 MiB 上传、206 范围下载及访问日志。测试不接触生产数据库、数据目录、邮箱和真实证书。结束时只停止本次创建的临时容器。临时证书仅在测试进程内受信，不安装到系统。

## 上线前准备

1. 申请由浏览器及 Python 客户端均信任的服务器证书。校园网地址 `10.26.15.53` 需要证书的使用者备用名称（SAN）包含该 IP 地址，或使用已获批准且证书匹配的校园域名。内部证书颁发机构（CA）签发的证书需要客户端预先信任签发方。
2. 在仓库和科研共享卷以外准备独立目录，只存放 `fullchain.pem` 和 `privkey.pem` 两个普通文件。前者先放服务器证书，再按顺序附中间证书。私钥文件只允许属主读取，目录权限建议为 0700，密钥权限为 0400 或 0600。代理以该非 root 属主运行，不能交互式解密私钥。应用和数据库无需访问此目录。不要把密钥、个人令牌和邮件密码写进仓库或聊天记录。
3. 在服务器私有环境文件中补充下表参数。宿主机配置的对外端口须在校园网络侧可达。若外部端口经地址映射，`ATLAS_TLS_AUTHORITY` 使用浏览器实际访问的主机与端口。

| 参数 | 设置 |
| --- | --- |
| `ATLAS_TLS_AUTHORITY` | 完整主机名和非默认外部端口，例如 `10.26.15.53:18804`。不包含协议、路径和末尾斜杠。默认端口 443 省略端口号 |
| `PUBLIC_BASE_URL` | 与浏览器一致的 `https://` 根地址，例如 `https://10.26.15.53:18804`。覆盖配置会按 `ATLAS_TLS_AUTHORITY` 生成同一地址 |
| `ATLAS_TLS_BIND` | 默认 `127.0.0.1`，上线时选用受信内网接口。先核实宿主机实际拥有的地址及防火墙策略 |
| `ATLAS_TLS_PORT` | 默认 `18804`，可指定其他未占用端口 |
| `ATLAS_TLS_DIR` | 宿主机证书目录的绝对路径 |
| `ATLAS_TLS_UID` 和 `ATLAS_TLS_GID` | 密钥属主的用户编号和组编号。不能使用 0 |
| `ATLAS_NGINX_IMAGE` | 默认 `nginx:alpine`。可替换为已验证并固定摘要的官方 Nginx 镜像 |

以下命令使用正式服务的内部项目名 `atlas-candidate`，示例路径相对仓库根目录。实际在 `~/polymer-atlas-v2/candidate` 操作时，沿用现有私有环境文件、镜像名和卷，按该目录中的实际文件名调整路径。代理配置须与基础配置位于同一目录。显式传入 `-f` 后不会自动加载 `compose.override.yaml`，请在私有环境文件中明确保留 `ATLAS_AUTH_MODE=temporary`。预检仅使用 `config --quiet`，避免把展开后的密码输出到终端。

```bash
python3 scripts/verify_tls.py preflight --origin https://10.26.15.53:18804 --cert-dir /etc/polymer-atlas/tls
docker compose -p atlas-candidate --env-file .env -f deploy/compose.v2.yml -f deploy/compose.tls.yml config --quiet
```

预检在内存中完成握手，不向外发请求。使用专用校内证书链时，附加 `--ca-file` 指定经核实的签发方根证书。该选项仅改变本次验证的信任范围。预检通过不代表所有客户端均已信任证书。

## 切换和验收

仅在决定启用加密入口并完成证书预检后执行。维护窗口开始前，记录当前镜像、映射端口及私有环境配置，先备份数据库。下面的操作会重建应用容器并停止现有明文入口。切换后同步更新网页、Python 和本地助手的地址。

```bash
docker compose -p atlas-candidate --env-file .env -f deploy/compose.v2.yml -f deploy/compose.tls.yml up -d --wait --force-recreate --no-deps app tls
python3 scripts/verify_tls.py probe --origin https://10.26.15.53:18804
```

在成员所用网络执行 `probe`。首次需要等待代理开始监听。若使用校内证书链，可按预检附加 `--ca-file`。另用浏览器检查无证书警告，确认原明文端口不再开放、会话只经加密连接发送。复核临时账号登录、令牌和下载审计。若另行切换到邮箱验证模式，再按[登录流程](identity.md)验收真实投递、链接同源、账号归属与撤销。

更新证书后，先重新执行 `preflight`，再重启同一项目的 `tls` 服务，最后重新执行 `probe`。如需回退本次加密变更，停止 `tls`，恢复切换前的私有配置，在原项目中用原配置重建 `app`。核实端口 `18803` 仅对可信内网开放，认证状态为 `mode=temporary`、`ready=true`。禁止在明文站点启用邮箱验证。保留独立数据库和网络卷，不要覆盖恢复正式库。
