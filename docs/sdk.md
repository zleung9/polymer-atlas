# Polymer Atlas 2.0 Python 客户端

客户端在研究人员的电脑或计算节点上运行。网页和本地智能助手调用同一套应用程序编程接口（API）。正式版服务地址为 `http://10.26.15.53:18803`，客户端自动添加 `/api/v1` 前缀。旧版已下架，请更新脚本、计算任务和本地助手中的 `ATLAS_URL`。数据集标识可以使用编号或短名（slug），例如 `22-polybench26`。客户端不划分训练集或测试集。

## 安装与登录

使用 Python 3.10 或更高版本，在项目根目录执行。只需要流式读取和文件传输时，安装 `./sdk` 即可。

```bash
python -m pip install './sdk[pandas]'
export ATLAS_URL='http://10.26.15.53:18803'
```

1. 仅在可信内网操作，当前连接未加密。[注册临时账号](http://10.26.15.53:18803/register)时用厦大邮箱作为用户名，保存仅显示一次的平台登录码。平台不发送验证邮件，请勿输入学校密码。已有账号可用邮箱和登录码[登录网页](http://10.26.15.53:18803/login)。
2. 在[个人账号页](http://10.26.15.53:18803/account)创建个人访问令牌，明文仅显示一次。下载只需 `read`，创建和更新数据集还需 `write`。请先联系管理员授权，再创建含写权限的令牌。已有只读令牌不会自动扩权。
3. 运行下例检查账号和目录访问权限。提示输入凭据时使用个人访问令牌。平台登录码仅供网页登录。

```python
from polymer_atlas import AtlasClient

with AtlasClient.login() as c:
    print(c.me())
    print(c.list_datasets("PolyBench26")["total"])
```

`login()` 读取环境变量 `ATLAS_TOKEN`，未设置时提示输入个人令牌，不回显、不写入本地文件。计算任务和本地助手可由密钥管理工具注入这两个环境变量，使用 `AtlasClient()` 创建非交互客户端。不要把令牌写进脚本、笔记本、命令行或版本库。令牌泄露或停用时在网页撤销。管理员引导密钥不代表个人身份，不用于此登录流程。

## 跨库查找同一聚合物

```python
from polymer_atlas import AtlasClient

with AtlasClient.login() as c:
    result = c.search_entities("聚苯乙烯", page=1, page_size=20)
    print(result["coverage"])
    for hit in result["items"]:
        print(hit["id"], hit["name"], hit["match"], hit["ambiguous"])
    if result["total"] == 1 and not result["items"][0]["ambiguous"]:
        object_id = result["items"][0]["id"]
        print(c.get_entity(object_id)["datasets"])
        for record in c.iter_records(object_id):
            print(record["dataset_id"], record["revision"], record["path"], record["values"])
```

先检查索引覆盖范围和候选对象。歧义缩写需结合结构、样品信息和来源确认。`iter_records` 自动翻页，可传 `property="Tg"` 或 `kind="experiment"`。指定历史版本时同时传 `dataset` 和 `revision`。同名聚合物在不同条件下的测量值应保留各自出处。

## 从零开始，连续提交两个版本

下例会创建合成数据，仅在[隔离测试环境](../deploy/V2.md)执行。请通过密钥管理工具分别向 `ATLAS_TEST_URL` 和 `ATLAS_TEST_TOKEN` 注入测试站点根地址和测试账号的读写令牌。以下三个示例在同一 Python 会话中运行，共用 `test_url`、`test_token` 和 `slug`。每次完整运行生成新的短名。实际计算任务应保存自己的固定短名、每次运行的幂等键和批次编号。若网络中断，只重试原批次。

```python
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from polymer_atlas import AtlasClient

test_url = os.environ["ATLAS_TEST_URL"].strip().rstrip("/")
test_token = os.environ["ATLAS_TEST_TOKEN"].strip()
if not test_url or not test_token or test_url.startswith("http://10.26.15.53:18803"):
    raise ValueError("请指定隔离测试站点和测试令牌")
slug = "demo-tg-" + uuid4().hex[:12]
print(slug)
with AtlasClient.login(test_url, test_token) as c, TemporaryDirectory() as tmp:
    c.create_dataset(slug, "Tg 客户端示例", tags=["synthetic"])
    for run in (1, 2):
        key = f"run-{run}"
        folder = Path(tmp) / key
        folder.mkdir()
        (folder / "tg.csv").write_text(
            f"id,polymer_name,Tg,Tg_unit\n{run},Polystyrene,{370 + run},K\n",
            encoding="utf-8",
        )
        batch = c.begin_batch(slug, idempotency_key=key)
        print(batch.id)
        if run == 1:
            batch.update_card(
                overview_markdown="# 合成示例\nTg 为玻璃化转变温度，单位为开尔文。",
                metadata={"validation": {"Tg": {
                    "primary_key": "id", "required": ["polymer_name", "Tg"],
                    "types": {"Tg": "number"}, "units": {"Tg": "K"},
                }}},
            )
        batch.upload_folder(folder, prefix=key, subset="Tg", kind="table")
        report = batch.validate()
        if not report.passed:
            raise ValueError(report.errors)
        print(batch.publish(f"新增合成样品 {run}")["version"])
    print(c.get_card(slug, revision="1")["overview_markdown"])
```

网页数据卡只读。通过 `batch.update_card(...)` 提交字段变更，同一批次请一次传齐拟修改的字段。只改卡片时省略上传步骤，仍需校验和发布。既有子集的校验规则不可随意修改，结构变化请使用新子集。目录上传跳过隐藏路径和符号链接，上传前检查目录中没有无关文件。

### 上传单文件、断点续传与错误处理

- 对封存后不再变化的文件调用 `batch.upload_file("output.csv", "run-03/output.csv", subset="Tg", kind="table")`。默认按 8 MiB 分块，服务端上限可能更低，可传 `chunk_size`，单位为字节。持续计算按运行或时间窗口保留独立分片和新的远端路径。
- 同一用户可用 `c.get_batch(batch_id)` 恢复批次，或在同一数据集再次使用相同 `idempotency_key`。用 `batch.status()` 查看 `state` 和 `files`。重传同一路径、内容、子集和类型会从已确认位置继续，重新调用 `upload_folder` 也适用。
- `draft` 继续上传，`ready` 可发布，`published` 直接读取 `version`。`rejected` 查看 `report.errors` 的 `code`、`path`、`row` 和 `field`。修改文件内容后换用新批次，已发布文件不可覆盖。校验失败不会改变已发布版本。
- 想限定父版本时，传 `base_version="2"`。`AtlasError.status_code` 为 409 时检查版本、远端路径或幂等键冲突，核对最新版本再重提。401 重新登录，403 检查账号与令牌权限，422 核对参数。超时或连接中断由 `httpx` 抛出传输异常，先查批次状态再重试。

## 比较两个已发布版本

沿用上例的 `slug`，查看从版本 1 到版本 2 的变化。比较接口可公开读取，`AtlasClient` 仍沿用登录时的令牌。比较只读取文件清单和数据卡，无需下载文件。

```python
from polymer_atlas import AtlasClient

with AtlasClient.login(test_url, test_token) as c:
    diff = c.compare_revisions(slug, base="1", target="2")
    print(diff["added"], diff["removed"], diff["bytes_delta"])
    for field in diff["fields"]:
        print(field["field"], field["before"], field["after"])
    for item in diff["items"]:
        print(item["change"], item["id"], item["path"], item["size"])
```

`added` 和 `removed` 分别是新增和移除的文件总数。`bytes_delta` 是目标版本总字节数减去基准版本总字节数。交换 `base` 和 `target` 可反向比较。`fields` 只列出有变化的数据卡字段，忽略版本号、文件数、总字节数和更新时间。只改数据卡时，`total` 为 0，`fields` 仍会列出变化。

只有文件变更列表 `items` 分页，`change` 为 `added` 或 `removed`。`page` 从 1 开始，`page_size` 默认为 25，可设为 1 到 100。若 `diff["page"] * diff["page_size"] < diff["total"]`，可保持版本和页长不变，传入 `page=diff["page"] + 1` 读取下一页。任一版本在该数据集中不存在时，客户端抛出 `AtlasError`，状态码为 404。

## 读取子集、统计与下载

客户端每次新下载会生成一个随机的 `X-Atlas-Download-ID`。断点重试时，从新版临时文件名复用该编号，审计记录在 `detail.download_id` 中。该值只用于关联传输，不能替代身份认证。每次请求仍有独立的 `request_id`。旧版临时文件可继续恢复，但没有可跨请求复用的编号。

下例读取测试站点中的 `Tg` 子集，并将合成数据下载到当前工作目录。读取正式数据时，使用本页开头的 `AtlasClient.login()`，选择实际数据集的短名和已发布版本，再按 `list_subsets` 返回的子集编号、表格字段和文件路径调整示例。

```python
from pathlib import Path
from polymer_atlas import AtlasClient

with AtlasClient.login(test_url, test_token) as c:
    print(c.list_subsets(slug, revision="2")["items"])
    rows = c.load_dataset(slug, subset="Tg", revision="2", streaming=True, page_size=100)
    for row in rows:
        print(row["polymer_name"], row["Tg"])
    table = c.load_dataset(slug, subset="Tg", revision="2")
    print(table.to_pandas().head())
    print(c.statistics(slug, subset="Tg", revision="2"))
    result = c.query(slug, "SELECT * FROM records LIMIT 10", subset="Tg", revision="2")
    print(result["rows"], result["truncated"])
    output = Path(slug) / "v1"
    print(c.snapshot_download(slug, output, revision="1", allow_patterns=["*.csv"], require_hash=True))
    print(c.download_file(slug, "run-1/tg.csv", output, revision="1"))
```

`streaming=True` 按页读取，迭代须在客户端关闭前完成。省略 `revision` 时以首个响应的版本固定后续分页。`to_pandas()` 会在内存中载入全部返回行。结构化查询语言（SQL）只读查询可能受返回行数限制，应检查 `truncated`。轨迹或构型用 `c.get_frame(slug, subset=subset_id, index=0, revision="1")`，其中 `subset_id` 取自子集清单。

下载省略 `allow_patterns` 即取整个版本。每个版本建议使用不同目录。客户端按文件校验大小和 SHA-256（256 位安全散列算法）摘要，校验通过才创建最终文件。已有相同摘要的文件会复用，其他同名文件不会被覆盖。中断后使用相同目录与固定版本重试，保留的临时文件可按摘要续传。个别历史文件没有服务端摘要，默认警告并仅核对大小，不复用本地文件或中断片段。需要完整校验时设置 `require_hash=True`，遇到此类文件会抛出 `IntegrityError`。服务端按用户记录实际下载请求。
