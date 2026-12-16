# 按聚合物检索独立数据集

网页和本地程序共用应用程序编程接口（API）。索引关联到不可变文件，检索默认只返回各数据集最新已发布清单中的对象。数据集仍独立管理。两条同名记录也可能来自条件不同的样品，请逐条核对物性、单位和出处。

## 查询与定位

| 请求 | 权限与结果 |
| --- | --- |
| `GET /api/v1/search?q=聚苯乙烯&scope=entities&page=1&page_size=20` | 公开摘要。查询词必填，每页 1 至 100 个对象。`items` 包含 `id`、`name`、`aliases`、`structure`、`match`、`ambiguous`、`record_count` 和 `dataset_count` |
| `GET /api/v1/entities/{id}` | 公开摘要。`datasets` 列出来源数据集的名称、标识、当前版本和记录数 |
| `GET /api/v1/entities/{id}/records?limit=50&property=Tg` | 需要个人读取权限，记录审计。返回 `items`、`total`、`next_cursor`，每页最多 100 行，按载荷大小可提前分页 |

本地助手先查询对象，再使用选定的 `id` 取证据。取证据时使用个人令牌或登录会话。运行下面命令前设置 `ATLAS_URL` 为可信服务根地址，`ATLAS_TOKEN` 为本人的令牌，`ENTITY_ID` 为确认后的对象编号。

```bash
curl -fsSG "$ATLAS_URL/api/v1/search" --data-urlencode 'q=聚苯乙烯'
curl -fsS "$ATLAS_URL/api/v1/entities/$ENTITY_ID"
curl -fsSG "$ATLAS_URL/api/v1/entities/$ENTITY_ID/records" \
  -H "Authorization: Bearer $ATLAS_TOKEN" --data-urlencode 'property=Tg' --data-urlencode 'limit=20'
```

- 可用 `kind` 精确过滤记录类型。`property` 匹配长表的物性字段值或宽表的列名。`dataset` 接受编号或短名，指定 `revision` 必须同时提供 `dataset`。不加条件可逐页读取当前对象的跨库证据。
- 保持查询条件不变，将 `next_cursor` 作为下次请求的 `cursor`，直至其值为空。索引版本或过滤条件发生变化时返回 409，应重新从首页读取。
- 每条证据含数据集、版本、子集、文件、样本编号、`values` 原始行和 `source_url` 来源链接。`row_number` 从 1 开始计数，表示非空数据记录的序号，排除表头。带引号的多行表格字段仍计一条记录。文本 `locator` 保存字节偏移和长度，Parquet 列式表的 `row_group` 和 `row_in_group` 均从 0 开始。
- `coverage` 显示所选范围内已建索引文件数、清单总文件数、未映射文件数、最近索引时间，以及已索引文件内映射行数和总行数。附件和跳过的文件也计入未映射数。查询无匹配只说明索引覆盖范围内未找到对应对象。

## 身份判定和消歧

优先采用发布者明确声明的全局 `entity_key`，其次采用区分大小写的结构字符串，再使用内置中英文全名字典和规范化名称。名称采用 Unicode 兼容规范化、忽略大小写并折叠空白。名称和别名支持精确查询和前缀查询，前缀最长 96 个 UTF-8 字节。结构执行精确匹配，尚不自动判定不同结构写法的化学等价性。全名、结构和明确标识采用各自的身份空间。要把多个库中不同表示方式的同一对象归并，应为各表提供相同的全局标识列。

例如 `Polystyrene` 和 `聚苯乙烯` 在没有结构列时可由字典关联。只记录了 `PS` 的样本单列为所属数据集内的缩写候选。名称前缀命中同样提示歧义。多个对象可以拥有相同别名，应检查全部候选及来源后选择。`record_id` 是单条记录的标识，不能替代全局对象编号。

## 上传时建立索引

在发布事务中仅解析新增的单个表格。支持逗号或分号分隔表格（CSV）、制表符分隔表格（TSV）、逐行 JSON 对象（JSONL 或 NDJSON）及 Parquet。文本采用 UTF-8 编码。默认识别 `polymer`、`polymer_name`、`聚合物名称`、`psmiles`、`smiles_polymer` 等字段，非标准列名应显式映射。嵌套数据请提供顶层身份列。轨迹和其他非表格附件可另配一张包含聚合物、文件名、运行编号和帧位置的关联表。此时来源链接指向关联表，原文件信息在行内保留。

通过批次数据卡的 `metadata.entity_mappings` 逐文件声明映射。也可使用 `metadata.entity_mapping` 为所有受支持表格设置默认值。按文件的设置优先。映射中的 `kind` 与 `subset` 为常量，其余值为原表字段名。至少提供 `name`、`structure`、`entity_key` 中的一项。只将可公开检索的名称、结构、全局标识与别名填入对应字段。

```json
{
  "metadata": {
    "entity_mappings": {
      "runs/measurements.parquet": {
        "name": "material",
        "entity_key": "registry_key",
        "structure": "repeat_unit",
        "aliases": "other_names",
        "record_id": "sample",
        "property": "quantity",
        "subset": "thermal",
        "kind": "experiment"
      }
    }
  }
}
```

别名列可以是数组，也可用分号或竖线分隔。每行最多 64 个别名。没有身份值的记录不计为映射行。显式映射找不到列或没有任何可索引记录，发布返回 422。自动检测遇到缺少身份列或不兼容的格式时会跳过该文件，保留原有发布校验要求。

Parquet 自动索引上限为 250,000 行及 128 MiB 文件大小。超过任一限制须用显式映射选择需要索引的文件。索引只投影指定列，按行组分批读，数据表原文仍留在共享存储。查询时只访问包含命中行的行组，同页内按顺序复用已解码的批次。文本单条记录和 Parquet 单行预览按 2 MiB 预算处理，超大型构型应改用专用查看器或授权下载。支持分号的识别针对索引层，新增上传还需通过批次格式校验。

## 旧库按清单回填

管理员在已部署索引表的环境中明确设置 `DATA_ROOT` 与 `DATABASE_URL`。每个条目指定数据集短名、已发布版本和精确逻辑路径，可选 `mapping`。不接受通配目录，不扫描共享盘。先用小清单试算。

```json
[
  {
    "dataset": "lab-thermal",
    "revision": "2",
    "path": "measurements.parquet",
    "mapping": {"name": "material", "record_id": "sample", "kind": "experiment"}
  }
]
```

```bash
python -m scripts.index_entities --manifest selected.json
python -m scripts.index_entities --manifest selected.json --apply
```

默认只读，检查版本归属、重复条目、文件存在及大小，不验证实际列。`--apply` 才执行解析，在一个事务中重建指定文件的索引。任一条目失败时整份清单回滚。重复执行不会叠加证据。一个文件被多个版本共享时，重建会影响所有引用该文件的版本的检索结果，原始文件和版本清单不变。

### 大清单断点续建

`--resume` 要求显式映射。程序先核实整份清单，再逐文件提交。已完成且映射相同的文件直接跳过，已完成但映射冲突的文件需单独审查。预算只计算本次尚未索引的文件。输入字节超限时整批不启动；读取行数超限时回滚当前文件，已完成文件保留。预算限制输入规模，数据库索引和事务日志另占空间。中断后可原样重新运行，单个未提交文件从头读取。

```bash
python scripts/index_entities.py --resume --manifest deploy/structures-index.json --max-input-mib 512 --max-rows 4000000
python scripts/index_entities.py --resume --manifest deploy/structures-index.json --max-input-mib 512 --max-rows 4000000 --apply
python scripts/index_entities.py --resume --manifest deploy/polybench-index.json --max-input-mib 55 --max-rows 750000 --apply
```

结构清单覆盖 PI1M 两张原表、其标准化对象表、OpenPoly 预测表以及 PolyOne 首个分片。PolyBench26 清单纳入 43 张已确认有记录且提供单一结构列的表格。共聚物组分列表需要同时核对比例和构型，暂不按单一结构匹配。记录数包含不同来源和版本，不能用作独立样品数。
