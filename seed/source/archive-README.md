# Polymer-Databases — 聚合物计算数据统一仓库

> 20 个聚合物相关数据库的本地归档，涵盖结构生成、量子化学计算、分子动力学模拟、物性预测、溶解性、热力学、纳米复合等方向。

## 数据集总览

| # | 名称 | 规模 | 聚合物表示 | 核心物性 | 数据格式 |
|---|------|------|-----------|---------|---------|
| 01 | RadonPy | ~1 K | p-SMILES | 密度, Rg, 自扩散, Cp, Tg, 介电, 热导等 15 种 MD 属性 | CSV |
| 02 | PI1M | ~1 M | p-SMILES | 纯结构库 + SA Score | CSV |
| 03 | SMiPoly | ~1 M | p-SMILES | 可合成聚合物虚拟库（17 种反应类型） | CSV |
| 04 | PolyUniverse | ~1 亿 | SMILES | 预训练 DNN 预测 Tg / Gas / YM | CSV + pickle |
| 05 | OMG | ~12 M | SMILES → p-SMILES | 17 种反应路线，商业单体目录 | CSV (zip) |
| 06 | OMG-PP | ~12 M | SMILES | QM 属性 (HOMO/LUMO/偶极/极化率), chi 参数 | CSV (zip) |
| 07 | polyOne | ~98 M | PSMILES `[*]` | **29 种预测属性** (Tg, Tm, Td, 密度, 介电, 渗透性等) | Parquet |
| 08 | ToPoRg | ~1.3 K | SMILES (图) | Rg², 拓扑描述符 | CSV + pickle |
| 09 | PolySol | 数 K | SMILES | **溶解性** (均聚物/共聚物-溶剂对) | CSV (zip) |
| 10 | PolyOmics | ~130 K | p-SMILES | **81+ 种属性**, chi 参数, MD 快照 | CSV + tar.gz |
| 11 | Crystal16 | ~6.5 K | 通用名 | 浊点温度（Figshare 受阻，未下载） | — |
| 12 | PPPDB | ~475 | 通用名 | Flory-Huggins χ 参数, Tg | CSV |
| 13 | PolyID | 数百(测试) | SMILES | Tg, Tm, 力学性能, 立构规整度 | CSV + TF 模型 |
| 14 | Polymer-Scholar | ~300 K | 文本提取 | NLP 提取的多类物性（Web-only） | — |
| 15 | TROPIC | ~383 | SMILES + InChI | 热力学 ΔH/ΔS/ΔG, ceiling T | CSV + JSON |
| 16 | NanoMine | ~7.3 K | 通用名 + 缩写 | 纳米复合材料力学/热/电性能 | JSON (XML) |
| 17 | Polymer-MD-Database | ~1.1 K | 通用名 + 缩写 | MD 模拟性质, 力场标注 | CSV + JSON |
| 18 | HTP-MD | ~5.9 K | 未知 | 离子电导率, Tg, 扩散系数（需注册） | — |
| 19 | OPoly26 | ~6.3 M | 化学式 + 3D 坐标 | DFT 能量/力 (ωB97M-V) | Parquet |
| 20 | OpenPoly | 13.1 K 实验 / 10.5 K 单体 / 213.6 K 预测 | PSMILES + SMILES | 50 种实验属性, QM/溶剂化属性, 5 种 ML 预测属性 | XLSX + CSV |

## 聚合物表示格式

| 标记方式 | 示例 | 使用数据集 |
|---------|------|-----------|
| p-SMILES `*` | `*CC(*)C(=O)O` | 01, 02, 03, 10, 20 |
| PSMILES `[*]` | `[*]CCCc1cccc(...)c1` | 07, 20 |
| 编号连接点 | `[1*]CCCC...[2*]` | 10 (梯形聚合物) |
| 单体 SMILES | `C=C=C` | 05, 06, 09, 13, 15 |
| 化学式 + 3D | `C4H8O2` + positions | 19 |
| 通用名称 | `poly(lactic acid)` | 11, 12, 16, 17 |

## 物性覆盖矩阵

| 物性类别 | 具体属性 | 数据集 |
|---------|---------|--------|
| **热转变** | Tg, Tm, Tc, Td | 01, 04, 07, 10, 12, 13, 17, 20 |
| **力学** | 杨氏模量, 拉伸强度, 断裂伸长 | 04, 07, 13, 16, 20 |
| **密度** | ρ | 01, 07, 10, 17, 20 |
| **介电** | ε, 介电常数, 折射率, Abbe 数 | 01, 07, 10, 20 |
| **热力学** | Cp, Cv, ΔH, ΔS, ΔG, chi | 01, 06, 10, 12, 15, 20 |
| **输运** | 自扩散, 热导, 离子电导率 | 01, 10, 18 |
| **渗透** | CH₄/CO₂/H₂/O₂/N₂/He 渗透性 | 04, 07, 20 |
| **溶解性** | logS, χ 参数, 浊点 | 06, 09, 11, 12 |
| **结构** | Rg, 拓扑描述符, 链构型 | 01, 08, 10, 17 |
| **QM** | HOMO, LUMO, 偶极矩, 极化率 | 01, 06, 10, 19, 20 |
| **MD 快照** | 轨迹, 力, 应力 | 10, 19 |
| **可燃性** | LOI | 07 |

## 数据可访问性

| 状态 | 数据集 | 说明 |
|------|--------|------|
| ✅ 完整可用 | 01–10, 12, 13, 15, 17, 19, 20 | 数据已本地保存 |
| ⚠️ 部分可用 | 16 (NanoMine) | GitHub 仓库 + XML schema，全量需管理员权限 |
| ⛔ 需手动获取 | 11 (Figshare 403), 14 (Web), 18 (注册) | 见各目录 README |

## 目录结构

```
Polymer-Databases/
├── README.md                    ← 本文件
├── polymer_databases_direct_access.xlsx   ← 原始数据源清单
├── 01_RadonPy/
│   ├── README_dataset.md
│   └── PI1070.csv
├── 02_PI1M/
│   ├── README_dataset.md
│   └── PI1M.csv / PI1M_v2.csv
├── ...
├── 10_PolyOmics/
│   ├── README_dataset.md
│   ├── *.csv                    ← 属性表
│   ├── chi_parameters/          ← chi 参数 CSV
│   └── MD_snapshot_JSON/        ← 22 个 tar.gz (共 ~90 GB)
├── ...
├── 19_OPoly26/
│   ├── README_dataset.md
│   ├── OPoly26-train/           ← 16 co parquet + ds.parquet (37 GB)
│   └── OPoly26-val/             ← 1 co parquet + ds.parquet (1.2 GB)
├── 20_OpenPoly/
│   ├── README_dataset.md
│   ├── experiment_polymer_data.xlsx
│   ├── calculated_monomer_data.xlsx
│   ├── calculated_polymer_data.xlsx
│   ├── ml_polymer_data.csv
│   └── Paper/
```

## 引用

各数据集的详细引用信息见对应 `README_dataset.md`。
