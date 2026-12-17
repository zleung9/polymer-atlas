# Polymer Atlas · DSH 连接插件

此配置插件把 Polymer Atlas 的 MCP（Model Context Protocol，模型上下文协议）工具注册到安装它的 DSH 配置档。该配置档的新对话可直接发现工具，无需逐个对话配置。

正式服务地址为 `http://10.26.15.53:18803/mcp/`，仅限实验室内网。该地址使用明文 HTTP（Hypertext Transfer Protocol，超文本传输协议），传输令牌时请使用可信的加密通道。

## 安装与管理

通过 DSH 插件管理器安装本目录，启用包 `@local/dsh-polymer-atlas`。插件行是 `polymer-atlas-mcp`，工具命名为 `mcp__polymer-atlas__search_datasets` 等。在插件管理界面中可统一启用、停用或卸载。

插件不包含程序入口、第三方依赖或安装脚本，复用 DSH 自带的 `@deepseek-ai/dsh-mcp-client`。

## 凭据

从 `$DSH_HOME/secrets/polymer-atlas.json` 读取 `token` 字段；未设置 DSH_HOME 时使用 `~/.dsh/secrets/polymer-atlas.json`。凭据文件应仅当前用户可读写（0600），父目录为0700。不要把它加入 Git 或打包到插件。

配置中的 JavaScript 表达式在 DSH 加载时读取凭据，要求运行环境提供 Node.js 的 `process.getBuiltinModule`。更换令牌后，重新加载连接插件即可生效。

## 使用

可以直接要求 Agent 检索数据集、列出文件、创建数据集、准备上传和获取下载地址。上传和下载都需要相应权限的令牌。

单文件上传时，先计算文件大小和 SHA-256 摘要，连同数据集标识和逻辑路径传给 `begin_upload`。客户端按返回的地址和偏移量分块发送文件内容。中断后可用 `get_upload_status` 查询进度。`complete_upload` 校验通过后会自动发布一个版本，无需调用旧的 `commit_version`。服务不会直接打开客户端提交的本地路径。

项目的 [传输客户端](../../scripts/mcp_transfer.py) 从环境变量 `ATLAS_TOKEN` 读取令牌，默认连接 `http://10.26.15.53:18803`。如已设置 `ATLAS_URL`，请确认它指向当前服务的根地址。客户端会按上传标识查询批次，核对该版本清单中的文件并输出版本号。插件本身只注册远程工具。

单文件上传请省略 `--commit`。如需自定义版本说明或一次发布多个文件，请使用 [Python 软件开发工具包](../../sdk/) 创建批次，上传并验证通过后调用 `batch.publish(message=...)`。
