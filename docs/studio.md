# Data Studio 使用与接口说明

Data Studio 读取已发布数据。网页、Python 和本地智能体共用应用程序编程接口（API）。调用者需要登录或持有个人 `read` 令牌。查询仅访问所选数据集版本的文件清单，无法读取未发布批次。首次请求可省略 `revision` 以选取最新版本，之后应固定服务返回的版本号，避免分页期间切换版本。

## 浏览一组数据

下面的 Python 示例使用环境变量 `ATLAS_URL`、`ATLAS_TOKEN` 和 `ATLAS_DATASET`，分别表示服务根地址、个人令牌和数据集编号或短名称。示例假定该数据集包含可用表格。

```python
import os
import requests

base = os.environ['ATLAS_URL'].rstrip('/') + '/api/v1/datasets/' + os.environ['ATLAS_DATASET']
client = requests.Session()
client.headers['Authorization'] = 'Bearer ' + os.environ['ATLAS_TOKEN']

def read(action, **params):
    r = client.get(f'{base}/{action}', params=params, timeout=20)
    r.raise_for_status()
    return r.json()

catalogue = read('subsets')
table = next(item for item in catalogue['items'] if item['kind'] == 'table')
source = dict(revision=catalogue['revision'], subset=table['id'])
print(read('rows', **source, page=1, page_size=20))
print(read('statistics', **source))
result = client.post(f'{base}/query', json={**source, 'sql': 'SELECT COUNT(*) AS n FROM records'}, timeout=20)
result.raise_for_status()
print(result.json()['rows'])
```

路径前缀统一为 `/api/v1/datasets/{identifier}`。读取接口通过查询参数传值，`POST /query` 通过请求正文传值。

| 方法及后缀 | 参数和结果 |
| --- | --- |
| `GET /subsets` | 可选 `revision`。返回 `revision`、可用子集 `items`、子集计数 `total` 和未支持文件数 `unsupported`。每项有 `id`、`kind`、`name`、`format`、`size`、`file_count`，另有首文件 `path`、`file_id` |
| `GET /rows` | `revision`、`subset`、`page` 从 1 开始，`page_size` 默认 50，可取 1 至 200。`q` 对所有列执行字面子串匹配，英文字母忽略大小写。`sort` 为列名，`order` 为 `asc` 或 `desc`。返回 `columns`、对象数组 `rows`、匹配总数 `total` 及分页信息 |
| `GET /statistics` | `revision`、`subset`。返回总行数和逐列统计，包括空值数、非空不同值数、数值范围、平均值及直方图。数值采用十个等宽区间，常量列显示单值。类别列返回频率最高的十项。`sampled=false` 表示所选子集的全量统计，不继承网页搜索条件 |
| `POST /query` | 请求字段 `revision`、`subset`、`sql`、可选 `format`。默认返回 `columns`、`rows` 和 `truncated`。`format="csv"` 导出逗号分隔文本，响应头 `X-Atlas-Truncated` 标识是否截断。文本中可能触发表格软件公式的开头会加单引号，原始下载不作此转换 |
| `GET /frame` | `revision`、`subset`、零起始 `index`。返回 `index`、`has_next`、`atoms`、`comment`、`metadata`、`time`、`energy`、`lattice`、`stress`。每个原子有 `element`、`x`、`y`、`z` 和可空的三维力向量 `force` |

`subset` 优先采用目录返回的 `id`。同一批次子集名下的多份表格按逻辑路径排序后纵向合并，缺失列补空值。也可用已发布文件编号或相对路径只选一个分片。历史归档、轨迹和构型按文件独立列出。仅有一个符合当前查看器的数据源时允许省略 `subset`。无训练集或测试集参数。

## 文件与构型

- 支持逗号或制表符分隔文本（CSV、TSV）、逐行对象（JSONL）、对象或对象列表（JSON）及 Parquet 列式表格。文本使用 UTF-8 编码，首行表头必须唯一。空白字段中的空字符串按缺失值处理，保留含前导零的编号。嵌套对象按文本展示。
- `trajectory` 与 `configuration` 均用 `/frame`。例如 `read('frame', revision='2', subset='文件编号', index=0)`。帧号仅表示文件位置，不能凭帧号断定真实时间或模拟连续性。缺失的物理量返回空值，单位以对应版本的数据卡和原始元数据为准。
- XYZ 及扩展 XYZ 读取原子数、注释、原子记录。支持 `Properties=species:S:1:pos:R:3:forces:R:3` 指定列偏移，支持 `Lattice`、`energy`、`Time` 和 `stress`。已通过批次校验的密度泛函理论（DFT）构型还可从 JSON、JSONL 和 Parquet 读取 `species` 或 `symbols`、`positions`、`forces`、`energy`、可选 `cell` 和 `stress`。力与坐标按原子顺序对应，晶胞与应力按文件提供的顺序展开，未推断应力符号或单位。

### OPoly26 存量数据

在 `19-opoly26` 中，`co/co_*.parquet` 归档分片同时提供数据表和构型视图。表格保留原文件编号，构型入口使用 `configuration:<文件编号>`。`ds.parquet` 等说明表只提供表格。按 `kind` 筛选入口，统计文件数量时按 `file_id` 去重。

```python
view = next(item for item in catalogue['items']
            if item['kind'] == 'configuration' and item['path'] == 'OPoly26-train/co/co_12.parquet')
frame = read('frame', revision=catalogue['revision'], subset=view['id'], index=0)
print(frame['metadata']['configuration_id'], frame['atoms'][0])
```

构型按 `atomic_numbers` 原子序数顺序还原元素，与 `positions` 和 `atomic_forces` 逐原子对应。`elements` 仅为去重的元素种类。能量来自 `energy`，应力来自 `cauchy_stress`，全零 `cell` 在 `metadata` 中保留，绘图用 `lattice` 返回空值。若有提供，元数据同时包含计算方法、软件和 `chemical_formula_hill` 化学式。分片按行组定位，仅读取构型相关列，每批解码 32 行。单一大行组的深处仍需从该组开头顺序跳过前面的批次，可能触发超时。

## 只读查询与资源范围

结构化查询语言（SQL）采用 SQLite 方言，开放一条 `SELECT` 语句和当前表 `records`。可以使用 `WHERE`、`GROUP BY`、`ORDER BY`、`LIMIT`、常用聚合与字符串函数，重复结果列请用 `AS` 取不同别名。轨迹及构型不提供 SQL 表。示例假定有 `material`、`Tg` 两列。

```sql
SELECT material, COUNT(*) AS n, AVG(Tg) AS mean_Tg
FROM records
WHERE Tg IS NOT NULL
GROUP BY material
ORDER BY n DESC
LIMIT 20
```

每次读取数据文件都使用独立 Python 进程，清空应用环境及凭据，不继承服务端数据库连接。授权清单决定输入文件，解析后仅在进程内存建立 SQLite 表。数据库启用只读模式和指令授权白名单，仅准许读取 `records` 及指定函数，禁止附加库、扩展、系统表、写入和多语句。隔离依赖进程、引擎权限与资源限制，不提供操作系统级虚拟机隔离。审计动作使用 `studio.*`，SQL 记录摘要，不保留语句原文。

| 操作 | 当前上限 |
| --- | --- |
| 常规查询、筛选和统计 | 每次 512 个文件、64 MiB 输入、25 万行、128 列。单个 Parquet 的无筛选、无排序分页按行组读取，可浏览更大的文件 |
| 交互查询和导出 | 8,192 字符，执行预算约 2 秒，最多返回 500 行，工作进程输出最多 4 MiB。需要完整原件时使用文件下载接口 |
| 轨迹读取 | 每帧最多 25,000 个原子。XYZ、JSONL 从最近缓存位置顺序读取，单次扫描至多 64 MiB。稀疏索引仅在服务进程内缓存，首次远距离跳转可能需分段访问。JSON 文档限 64 MiB，Parquet 使用行组定位 |
| 并发和内存 | 每个应用进程最多两个并发工作进程，单次墙钟超时 12 秒，SQLite 堆上限 256 MiB，Linux 工作进程虚拟地址空间上限 1.5 GiB |

这里 MiB、GiB 分别为 2²⁰ 和 2³⁰ 字节。遇到 `401` 或 `403` 请核对登录和读取权限，`404` 检查版本、数据子集和帧号，`409` 表示底层文件缺失或尺寸异常。`408` 或 `413` 请缩小输入分片或输出范围，`422` 检查格式、参数和 SQL 权限，`429` 稍后重试。错误不会静默变成部分统计。
