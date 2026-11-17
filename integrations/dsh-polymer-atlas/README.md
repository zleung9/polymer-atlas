# Polymer Atlas · DSH 连接插件

此配置插件把 Polymer Atlas 的 MCP（Model Context Protocol，模型上下文协议）工具注册到安装它的 DSH 配置档。该配置档的新对话可直接发现工具，无需逐个对话配置。

服务地址：`http://10.26.15.53:18802/mcp/`。需要访问实验室内网。

## 安装与管理

通过 DSH 插件管理器安装本目录，启用包 `@local/dsh-polymer-atlas`。插件行是 `polymer-atlas-mcp`，工具命名为 `mcp__polymer-atlas__search_datasets` 等。在插件管理界面中可统一启用、停用或卸载。

插件不包含程序入口、第三方依赖或安装脚本，复用 DSH 自带的 `@deepseek-ai/dsh-mcp-client`。

## 凭据

从 `$DSH_HOME/secrets/polymer-atlas.json` 读取 `token` 字段；未设置 DSH_HOME 时使用 `~/.dsh/secrets/polymer-atlas.json`。凭据文件应仅当前用户可读写（0600），父目录为0700。不要把它加入 Git 或打包到插件。

配置中的 JavaScript 表达式在 DSH 加载时读取凭据，要求运行环境提供 Node.js 的 `process.getBuiltinModule`。更换令牌后，重新加载连接插件即可生效。

## 使用

可以直接要求 Agent 检索数据集、列出文件、创建数据集、准备上传和提交版本。

上传流程：`begin_upload` 获取上传标识与地址，Agent 使用已授权客户端通过 HTTP（Hypertext Transfer Protocol，超文本传输协议）分块传输文件内容，再调用 `complete_upload`，最后按用户要求调用 `commit_version`。服务不会直接打开客户端提交的本地路径。

项目的 `scripts/mcp_transfer.py` 提供完整的传输客户端；配置插件本身只注册远程工具，不额外增加文件传输工具。上传需要 Agent 能访问源文件以及有效的传输凭据。
