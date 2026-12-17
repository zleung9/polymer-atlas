# Polymer Atlas 2.0 · 课题组数据平台

[内网数据目录](http://10.26.15.53:18803/dataset) · [跨库搜索聚苯乙烯](http://10.26.15.53:18803/dataset?scope=entities&q=聚苯乙烯) · [数据工作台示例](http://10.26.15.53:18803/dataset/12-pppdb?tab=studio) · [使用指南](http://10.26.15.53:18803/guide)

**2.0 是正式版。** 内网服务地址为 `http://10.26.15.53:18803`。旧版已下架，请同步更新书签、计算任务和本地助手中的地址。

## 开始使用

1. **查找数据。** 访客可以搜索数据集和聚合物、阅读数据卡、比较版本并预览部分样本。跨库索引只覆盖已建立映射的文件，未命中时可继续查阅数据集的文件清单。
2. **注册或登录。** 在[注册页](http://10.26.15.53:18803/register)填写 `@xmu.edu.cn` 或 `@stu.xmu.edu.cn` 邮箱，保存仅显示一次的平台登录码。以后在[登录页](http://10.26.15.53:18803/login)输入相同邮箱和登录码。当前使用临时账号，邮箱仅作用户名，平台不发邮件，也不验证邮箱归属。内网连接未加密，请仅在可信网络中操作，切勿输入学校密码。
3. **分析和下载。** 新账号默认有读取权限，可按版本查看表格、查询数据、浏览三维构型和轨迹或下载文件。平台保留子集，训练集和测试集由下载者自行划分。下载请求会记录在审计日志中。
4. **上传和发布。** 请先联系管理员授予写权限。每次运行用新路径追加文件，确认 `batch.validate().passed` 后调用 `batch.publish()` 发布新版本。网页上的数据卡只读，卡片变更也通过批次提交。已发布文件不可覆盖。

## Python 与本地助手

在[个人账号页](http://10.26.15.53:18803/account)创建个人访问令牌。读取用 `read`，更新还需 `write`。平台登录码仅供网页登录。程序使用个人令牌，请勿将其放进源码或对话。

用 Python 3.10 或更高版本在仓库根目录安装客户端。下例只查询目录，未设置 `ATLAS_TOKEN` 时会提示输入个人令牌。

```bash
python -m pip install ./sdk
export ATLAS_URL='http://10.26.15.53:18803'
```

```python
from polymer_atlas import AtlasClient

with AtlasClient.login() as client:
    print(client.list_datasets("PolyBench26")["total"])
```

- 2.0 的应用程序编程接口（API）继续使用 [`/api/v1`](http://10.26.15.53:18803/api/v1) 前缀。程序通过 `Authorization: Bearer <个人令牌>` 鉴权，具体参数见[接口文档](http://10.26.15.53:18803/docs)。
- 支持模型上下文协议（MCP）的本地助手可通过流式超文本传输协议（Streamable HTTP）连接 `http://10.26.15.53:18803/mcp/`，使用同一鉴权头。获取下载地址后，实际下载也需要令牌。
- [单文件传输客户端](scripts/mcp_transfer.py)负责读取本地文件并发送分块。MCP 单文件上传需提供大小和 SHA-256（256 位安全散列算法）摘要，`complete_upload` 校验通过后自动发布。多文件和数据卡更新请使用 [Python 批次接口](docs/sdk.md)。

## 文档导航

| 任务 | 文档 |
| --- | --- |
| 确认聚合物匹配依据、来源和索引覆盖范围 | [跨库检索](docs/entities.md) |
| 查看表格、查询限制与三维构型 | [数据工作台](docs/studio.md) |
| 下载指定版本、断点续传、比较版本 | [Python 客户端](docs/sdk.md) |
| 提交批次、更新数据卡、处理校验错误 | [增量提交](docs/batches.md) |
| 管理临时账号、授权和撤销令牌 | [账号与权限](docs/identity.md) |
| 运维正式站点和隔离测试环境 | [部署与验收](deploy/V2.md) · [健康检查](http://10.26.15.53:18803/api/health) · [可选加密入口](docs/tls.md) |
| 查阅设计与历史数据来源 | [设计方案](docs/atlas-2.0.md) · [首次导入摘要](deploy/import-summary.json) |

## 本地开发与测试

以下命令从仓库根目录运行。使用独立的本地数据目录和 SQLite 数据库，请在未加载服务器环境变量的终端执行。构建前端后，由后端在 `http://127.0.0.1:8000/dataset` 提供网页。示例密钥仅供本机开发。

```bash
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.txt
npm --prefix frontend ci
npm --prefix frontend run format:check
npm --prefix frontend run build
backend/.venv/bin/python -m pytest -q tests
DATA_ROOT=./.local/data API_TOKEN=local-development-only \
  PUBLIC_BASE_URL=http://127.0.0.1:8000 ATLAS_AUTH_MODE=temporary \
  backend/.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

## 正式部署

仓库根目录的 [Compose 配置](compose.yaml) 引入 [2.0 服务定义](deploy/compose.v2.yml)。现有正式服务沿用内部项目名 `atlas-candidate`、部署目录 `~/polymer-atlas-v2/candidate`、原镜像和数据卷。正式库与旧库独立，禁止用旧库或备份覆盖正式库。新主机部署与现有服务维护的步骤见[部署说明](deploy/V2.md)。
