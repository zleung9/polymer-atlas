# Polymer Atlas · 课题组数据平台

## 2.0 内网试运行

[数据目录](http://10.26.15.53:18803/dataset) · [聚苯乙烯跨库搜索](http://10.26.15.53:18803/dataset?scope=entities&q=聚苯乙烯) · [数据工作台示例](http://10.26.15.53:18803/dataset/12-pppdb?tab=studio) · [使用文档](http://10.26.15.53:18803/guide)

当前使用内网地址，暂不配置域名或发送登录邮件。通过[首页注册](http://10.26.15.53:18803/register)创建临时账号，厦大邮箱仅作为用户名，注册后请保存平台生成的登录码。内网连接未加密，切勿输入学校邮箱密码。访客可以搜索、阅读数据卡、浏览版本和预览部分样本。临时用户默认只读，上传和发布需要单独授权。试运行库与原服务独立。

本分支提供只读数据卡、版本比较、数据工作台、受限查询、三维构型与轨迹、增量上传和下载审计。数据集保留子集，训练和测试划分由下载者决定。

| 使用目的 | 文档 |
| --- | --- |
| 在服务器部署并验收 | [部署和试运行记录](deploy/V2.md) · [邮箱认证](docs/identity.md) · [加密入口](docs/tls.md) |
| 使用 Python 或本地智能助手 | [Python 客户端](docs/sdk.md) · [跨库对象索引](docs/entities.md) |
| 上传和发布 | [批次协议、错误报告和重试](docs/batches.md) |
| 探索样本 | [工作台格式和限制](docs/studio.md) |
| 对照原始需求 | [设计方案](docs/atlas-2.0.md) |

## 1.0 原版部署和历史验收资料

下文描述旧环境。2.0 请使用上面的新版部署文档和客户端。旧版单文件上传在 2.0 中要求提供 SHA-256 文件摘要，成功完成后自动校验发布。旧的直接改卡和另行提交版本操作已关闭，请使用批次提交。

参考书生端砚“科学数据”页面的信息布局与视觉风格，整理聚合物科研数据。网页用于浏览、检索和预览；**上传和下载统一通过带令牌的固定 HTTP API 完成**，MCP（Model Context Protocol，模型上下文协议）作为 AI 客户端的可选入口。**没有主动扫描、监听目录或定时采集功能**。

- 网站：<http://10.26.15.53:18802/dataset>
- MCP 端点：<http://10.26.15.53:18802/mcp/>
- 固定 API：<http://10.26.15.53:18802/api/v1>
- API 指南：<http://10.26.15.53:18802/api-guide>
- 服务健康：<http://10.26.15.53:18802/api/health>
- 接口文档：<http://10.26.15.53:18802/docs>

## 首次部署验收

已在 CPU75 导入 **26 个条目、25,107 个文件、451,520,772,625 字节（420.51 GiB）**，全部发布初始版本 1。源与副本逐文件大小/修改时间核对无差异，19,951 个不超过 8 MiB 的文件另行通过 SHA-256 摘要比对。25 个非空条目均通过真实下载抽检；QMe14S 的空目录仍明确标为仅元信息。

完整数值见 [导入摘要](deploy/import-summary.json)。校验清单保留在服务器，程序、文件和数据库的持久化目录相互独立。

## 当前功能

- 米白背景、固定左导航、筛选标签、精选数据集、科学图案封面、数据集卡片。
- 搜索、研究领域和标签筛选、可用状态筛选、排序、分页。
- 数据集概述、表格与来源说明，分页文件清单、搜索、文本与 CSV/TSV 预览。
- CLI（Command-Line Interface，命令行界面）/MCP 接入说明和可运行的本地文件传输客户端。
- 固定 `/api/v1` 上传下载接口：上传下载都必须携带令牌，分块续传、大小和 SHA-256（256 位安全散列算法）校验、不可变文件、版本文件清单。
- 令牌分级（只读 `read` / 写入 `write` / 管理 `admin`）和上传下载审计日志。
- PostgreSQL 元信息持久化；独立归档目录与新上传对象目录。

权限模型是**浏览公开 + 令牌授权传输**。内网用户可以浏览元信息和有限预览，但网页不提供匿名下载；上传和下载都必须携带 `Authorization: Bearer <token>`，每次上传与下载写入审计日志。管理员可以签发带 `read` 或 `write` 权限的成员令牌。尚未实现个人账号、项目级访问隔离或公开互联网访问。当前 HTTP 地址应在受信内网使用；跨不可信网络应通过学校 VPN（Virtual Private Network，虚拟专用网络）、SSH（Secure Shell，安全外壳协议）隧道或配置 HTTPS（加密的超文本传输协议）入口访问。

## 首批数据

来源为 `hpc:/polymer-multi-modal/open-databases/`。参考说明书：<http://10.26.15.53:18800/polymer-databases-report.html>。

原说明书为 2026-07-29 的 20 项记录，本次实际目录扩展为 26 个条目：

- 01–20：原报告中的开放数据库。
- 21 QMe14S：实际空目录，仅登记为“仅元信息”。
- 22 PolyBench26：后续新增的聚合物物性预测基准。
- Processed Data、Repaired Data、Standardized Data：与原始数据分开的三组衍生归档。
- Archive Documentation：源目录顶层说明与数据源清单。

Crystal16、Polymer-Scholar、HTP-MD 只有入口或说明，不能把它们当作已下载完整原始数据。OMG-Physical-Properties 按报告标记为“部分可用”。原始文件保持格式，不自动解压压缩包、执行代码或加载 pickle 模型。页面上样本规模来自历史报告，文件数量和字节量来自本次实际清单，两者含义不同。

初次大批量归档使用服务器间的一次性复制和登记，以避免 427 GB 数据绕经客户端。此流程没有持续采集；后续成员通过 MCP/HTTP 上传。

复制保留全部源目录内容；网站文件索引排除隐藏文件、Git/环境/缓存元数据和符号链接，不跟随链接访问归档外路径。统计口径为可索引的普通文件。复制工具使用 rsync 的传输校验；登记前逐文件比对源与目标大小和修改时间，并对不超过 8 MiB 的文件额外比较 SHA-256。大文件校验摘要为空，不宣称完成全量 SHA-256 复核。

## 技术结构

- 前端：React、TypeScript、Vite，静态资源由后端提供。
- 后端：FastAPI、SQLAlchemy、PostgreSQL。
- MCP：官方 Python SDK 的 Streamable HTTP 传输；工具调用与网页共用数据服务。
- 存储：普通文件系统，上传对象与归档文件分离；无额外对象存储集群。
- 部署：Docker Compose，应用使用非 root 用户、只读根文件系统和持久化挂载。

### CPU75 目录

| 位置 | 用途 |
| --- | --- |
| `/opt/polymer-datahub/app` | 已部署的程序代码及 Compose 配置 |
| `/opt/polymer-datahub/app/.env` | 仅管理员可读的服务令牌与数据库密码，不纳入 Git |
| `/opt/polymer-datahub/postgres` | PostgreSQL 数据目录，位于 CPU75 本地磁盘 |
| `/share/polymer-datahub/data/archive` | 首批原始归档副本 |
| `/share/polymer-datahub/data/objects` | MCP/HTTP 上传完成的不可变文件 |
| `/share/polymer-datahub/data/uploads` | 上传中的分块文件与锁文件 |
| `/opt/polymer-datahub/import-logs` | 一次性复制日志 |
| `/opt/polymer-datahub/backups` | 手动生成的数据库备份 |

`/share` 是服务器已有的网络文件系统挂载，独立目录不会占用 Docker 容器可写层。CPU75 重建应用容器不会删除数据。网络存储不可用时文件读写会受影响；不要在共享存储失联时将空目录当作正常归档。

## 固定上传下载 API

版本化前缀为 `/api/v1`，完整说明见站内 [API 指南](frontend/public/api-guide.html) 或 <http://10.26.15.53:18802/api-guide>。所有上传和下载都要求 `Authorization: Bearer <token>`。

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/v1/datasets` | read | 数据集目录 |
| GET | `/api/v1/datasets/{id}` | read | 数据集元信息 |
| GET | `/api/v1/datasets/{id}/files` | read | 文件清单 |
| POST | `/api/v1/uploads` | write | 创建上传会话 |
| PATCH | `/api/v1/uploads/{id}` | write | 按 `Upload-Offset` 分块写入 |
| POST | `/api/v1/uploads/{id}/complete` | write | 校验大小与 SHA-256 |
| GET | `/api/v1/files/{id}/download` | read | 下载文件，支持 Range |
| POST | `/api/v1/tokens` | admin | 签发成员令牌 |
| GET | `/api/v1/audit-logs` | admin | 查询上传下载审计 |

管理员使用部署时的 `API_TOKEN` 签发成员令牌；明文只在创建响应中出现一次：

```bash
curl -s -X POST http://10.26.15.53:18802/api/v1/tokens \
  -H "Authorization: Bearer $ATLAS_ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"name":"zhangsan-laptop","owner":"张三","scopes":["read","write"]}'
```

上传示例：

```bash
BASE=http://10.26.15.53:18802
TOKEN=<成员令牌>
curl -s -X POST "$BASE/api/v1/uploads" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"dataset_id":"01-radonpy","path":"run-001/result.csv","size":1048576}'
# 返回 id 后，按 Upload-Offset 顺序 PATCH 分块到 /api/v1/uploads/<id>
curl -s -X POST "$BASE/api/v1/uploads/<id>/complete" -H "Authorization: Bearer $TOKEN"
```

下载示例：

```bash
curl -fL "$BASE/api/v1/files/<file_id>/download" -H "Authorization: Bearer $TOKEN" -o result.csv
```

审计日志可按动作、令牌、数据集、文件或上传会话过滤：

```bash
curl -s "$BASE/api/v1/audit-logs?action=download&limit=20" -H "Authorization: Bearer $ATLAS_ADMIN_TOKEN"
```

## MCP 配置

支持 Streamable HTTP 且能配置请求头的客户端，可以使用下面的结构。不同客户端配置文件字段可能略有差异；令牌通过管理员分发，不要提交到版本库。

```json
{
  "mcpServers": {
    "polymer-atlas": {
      "type": "http",
      "url": "http://10.26.15.53:18802/mcp/",
      "headers": {"Authorization": "Bearer <管理员提供的令牌>"}
    }
  }
}
```

工具包括 `search_datasets`、`get_dataset`、`list_files`、`create_dataset`、`begin_upload`、`get_upload_status`、`complete_upload`、`commit_version`、`get_download_url`。实际工具名称和参数可通过 MCP 的 `tools/list` 获取。`get_download_url` 返回的地址仍需携带令牌才能下载。

示例参数：

```json
{"identifier":"01-radonpy"}
```

```json
{"upload":{"dataset_id":"数据集 ID","path":"run-001/result.csv","size":1234,"sha256":"64位十六进制摘要"}}
```

文件数据通过 HTTP 传输，不进入模型对话。远程 MCP 服务不会读取成员机器上的本地文件路径；客户端必须读取本地文件并上传字节。当前下载地址是内网稳定地址，不是限时签名地址。

## 可运行的本地客户端

从本仓库根目录执行：

```bash
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
export ATLAS_URL=http://10.26.15.53:18802
# ATLAS_TOKEN 由管理员通过私有渠道提供，并在当前环境中设置。
.venv/bin/python scripts/mcp_transfer.py search RadonPy
```

创建数据集：准备一份元信息 JSON，例如：

```json
{
  "slug": "polymer-run-2026-001",
  "name": "聚合物计算结果 001",
  "description": "计算软件、体系、参数与结果说明。",
  "category": "分子动力学",
  "tags": ["密度", "热导率"],
  "owner": "课题组成员名",
  "status": "metadata_only"
}
```

```bash
.venv/bin/python scripts/mcp_transfer.py create dataset.json
.venv/bin/python scripts/mcp_transfer.py upload \
  --dataset polymer-run-2026-001 \
  --file ./result.csv \
  --remote-path run-001/result.csv \
  --commit '第一批计算结果'
```

上传开始会输出 `upload_id`。中断后使用同一文件、同一路径和 `--resume-id <upload_id>` 续传；客户端会核对文件大小和摘要。单个请求块为 8 MiB，服务端上限为 16 MiB。

```bash
.venv/bin/python scripts/mcp_transfer.py download \
  --file-id <文件ID> \
  --output ./result-downloaded.csv
```

客户端拒绝覆盖现有本地下载文件。服务器也拒绝覆盖数据集内已有路径；新计算请使用新的批次目录，再提交一个版本。版本记录固定当时的文件清单，但当前第一版不提供按同一路径替换内容的版本功能。

## 本地开发和测试

```bash
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.txt
DATA_ROOT=./.local/data API_TOKEN=local-development-only \
  backend/.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

前端在另一个终端运行：

```bash
npm --prefix frontend ci
npm --prefix frontend run dev
```

```bash
backend/.venv/bin/python -m pytest -q tests
npm --prefix frontend run build
```

后端测试覆盖上传续传和崩溃恢复、摘要、并发偏移、路径与符号链接限制、下载范围、预览、版本、幂等导入及官方 MCP 客户端调用。部署依赖使用 [Python 锁定清单](deploy/python-lock.txt)，前端使用 [npm 锁定清单](frontend/package-lock.json)。

## 部署和升级

在 CPU75 上：

```bash
docker compose --project-directory /opt/polymer-datahub/app up -d --build --wait
docker compose --project-directory /opt/polymer-datahub/app ps
docker compose --project-directory /opt/polymer-datahub/app logs --tail=100 app
```

初次部署复制 [.env.example](.env.example) 的结构，生成随机令牌和数据库密码，确保环境文件权限为 600。部署前建立 `/share/polymer-datahub/data/{objects,uploads}` 并让 UID/GID 10001 可写。归档只需给应用组读取与目录遍历权限，应用不能覆盖归档文件。不要将 PostgreSQL 的数据目录放到普通 NFS（Network File System，网络文件系统）共享上。

只更新程序代码后重新构建即可。不要把密钥、数据库、归档、上传对象或大型清单放进 Git 或镜像。重建容器保留绑定目录；删除绑定目录会丢失数据。

## 手动备份与恢复

数据库备份脚本见 [backup.sh](scripts/backup.sh)。它不会自动建立定时任务。归档文件和新上传对象仍需要独立存储备份；数据库备份不包含文件内容。

```bash
bash /opt/polymer-datahub/app/scripts/backup.sh
```

恢复时先准备独立的测试数据库，将备份导入测试库并核对数据集和文件记录；确认后再安排切换。不要直接向正在使用的生产库执行未经验证的覆盖恢复。

## 初次导入工具

- [build_catalog.cjs](scripts/build_catalog.cjs)：把原说明书和实际目录说明转换为可追溯的数据集元信息。
- [copy_archive.py](scripts/copy_archive.py)：按互不重叠的顶层目录一次性并行复制，可续传，不删除源文件。
- [archive_manifest.py](scripts/archive_manifest.py)：验证目标副本，生成导入清单和校验报告。
- [import_catalog.py](backend/import_catalog.py)：分批登记已有文件，可重复执行；不搬动文件，不替换已有内容。

额外的数据性质归一化、跨库分子结构查询、三维结构预览、个人账号和项目权限均未包含在本次首版，避免将归档服务与科学数据清洗混为一体。
