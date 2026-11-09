# Polymer-Databases 统一数据库方案

## 1. 设计目标

将 19 个异构数据集整合为可查询、可交叉索引的统一数据库，支持：
- 按聚合物结构（SMILES/InChI）跨数据集检索物性
- 按物性类型筛选数据来源和值
- 聚合物标识符归一化（p-SMILES ↔ 通用名 ↔ 化学式）
- 高效范围查询和聚合分析

## 2. 技术选型：PostgreSQL + RDKit Cartridge

| 选项 | 优点 | 缺点 | 推荐 |
|------|------|------|------|
| SQLite + pandas | 轻量、无需服务 | 无分子索引、并发差 | ❌ |
| PostgreSQL + rdkit-postgres | 结构子结构搜索、GIN 索引、并行 | 需部署 | ✅ |
| DuckDB + parquet | 分析快、列存 | 无化学智能 | 辅助 |
| Neo4j | 关系查询强 | 化学结构支持弱 | ❌ |

**推荐方案**：PostgreSQL 16 + `rdkit-postgres` 扩展，DuckDB 作为分析层。

## 3. 核心表设计

### 3.1 聚合物主表 `polymers`

```sql
CREATE TABLE polymers (
    polymer_id     SERIAL PRIMARY KEY,
    canonical_smiles  TEXT UNIQUE,          -- RDKit canonical SMILES (单体/重复单元)
    psmiles        TEXT,                     -- p-SMILES 原始表示 (保留连接点标记)
    inchi          TEXT,                     -- InChI
    inchi_key      VARCHAR(27),              -- InChIKey (跨源匹配用)
    common_name    TEXT,                     -- 通用名 (如 poly(lactic acid))
    abbreviation   TEXT,                     -- 缩写 (如 PS, iPP)
    molecular_formula TEXT,                  -- 分子式 (Hill notation)
    molecular_weight  DOUBLE PRECISION,
    polymer_class  TEXT[],                   -- 分类标签数组 (如 {polyolefin, biodegradable})
    source_dataset VARCHAR(5)[] NOT NULL,    -- 来源数据集编号数组 (如 {01,10})
    created_at     TIMESTAMPTZ DEFAULT NOW()
);

-- 分子结构索引 (子结构搜索)
CREATE INDEX idx_polymers_mol ON polymers USING gist (mol_from_smiles(canonical_smiles::cstring) gist_trgm_ops);
CREATE INDEX idx_polymers_inchi_key ON polymers (inchi_key);
CREATE INDEX idx_polymers_name ON polymers USING gin (to_tsvector('english', coalesce(common_name,'') || ' ' || coalesce(abbreviation,'')));
```

### 3.2 物性值表 `properties`

```sql
CREATE TABLE properties (
    property_id    BIGSERIAL PRIMARY KEY,
    polymer_id     INTEGER REFERENCES polymers(polymer_id),
    dataset_id     VARCHAR(5) NOT NULL,     -- 来源数据集 (如 '07', '10')
    property_type  VARCHAR(50) NOT NULL,    -- 物性类型 (见下方枚举)
    value          DOUBLE PRECISION,        -- 数值
    unit           VARCHAR(20),             -- 单位 (K, MPa, g/cm³, ...)
    value_std      DOUBLE PRECISION,        -- 标准差
    value_min      DOUBLE PRECISION,        -- 最小值
    value_max      DOUBLE PRECISION,        -- 最大值
    temperature_k  DOUBLE PRECISION,        -- 测量/计算温度 (K)
    pressure_atm   DOUBLE PRECISION,        -- 压力 (atm)
    solvent        TEXT,                    -- 溶剂 (溶解性/chi 参数)
    force_field    TEXT,                    -- 力场 (MD 数据集)
    method         TEXT,                    -- 计算方法 (DFT/MD/ML/实验)
    is_experimental BOOLEAN DEFAULT FALSE,  -- 实验值 vs 计算值
    reference_doi  TEXT,                    -- 来源 DOI
    source_record_id TEXT,                  -- 原始数据集中的 ID
    notes          TEXT,
    created_at     TIMESTAMPTZ DEFAULT NOW()
);

-- 高频查询索引
CREATE INDEX idx_properties_polymer ON properties (polymer_id);
CREATE INDEX idx_properties_type ON properties (property_type);
CREATE INDEX idx_properties_dataset ON properties (dataset_id);
CREATE INDEX idx_properties_type_value ON properties (property_type, value) WHERE value IS NOT NULL;
CREATE INDEX idx_properties_compound ON properties (property_type, polymer_id);
```

### 3.3 物性类型枚举 `property_types`

```sql
CREATE TABLE property_types (
    type_code      VARCHAR(50) PRIMARY KEY, -- 内部编码
    display_name   TEXT NOT NULL,           -- 显示名
    category       VARCHAR(30) NOT NULL,    -- 分类
    default_unit   VARCHAR(20),             -- 默认单位
    description    TEXT
);

-- 预填充
INSERT INTO property_types VALUES
-- 热转变
('Tg',          'Glass Transition Temperature', 'thermal_transition', 'K',     '玻璃化转变温度'),
('Tm',          'Melting Temperature',          'thermal_transition', 'K',     '熔融温度'),
('Tc',          'Crystallization Temperature',  'thermal_transition', 'K',     '结晶温度'),
('Td',          'Decomposition Temperature',    'thermal_transition', 'K',     '分解温度'),
('ceiling_T',   'Ceiling Temperature',          'thermal_transition', 'K',     '上限温度'),
-- 力学
('YM',          "Young's Modulus",              'mechanical',         'MPa',   '杨氏模量'),
('tensile_strength', 'Tensile Strength',        'mechanical',         'MPa',   '拉伸强度'),
('elongation_break', 'Elongation at Break',     'mechanical',         '%',     '断裂伸长率'),
('flexural_strength','Flexural Strength',       'mechanical',         'MPa',   '弯曲强度'),
('bulk_modulus', 'Bulk Modulus',                 'mechanical',         'MPa',   '体积模量'),
-- 密度
('density',     'Density',                       'physical',           'g/cm³', '密度'),
-- 介电/光学
('dielectric_const', 'Dielectric Constant',     'dielectric',         '',      '介电常数'),
('refractive_index', 'Refractive Index',        'dielectric',         '',      '折射率'),
('abbe_number',     'Abbe Number',              'dielectric',         '',      '阿贝数'),
-- 热力学
('Cp',          'Heat Capacity (const P)',      'thermodynamic',      'J/mol·K','等压热容'),
('Cv',          'Heat Capacity (const V)',      'thermodynamic',      'J/mol·K','等容热容'),
('delta_H',     'Enthalpy Change',              'thermodynamic',      'kJ/mol','焓变'),
('delta_S',     'Entropy Change',               'thermodynamic',      'J/mol·K','熵变'),
('delta_G',     'Gibbs Free Energy Change',     'thermodynamic',      'kJ/mol','吉布斯自由能变'),
('chi_param',   'Flory-Huggins χ Parameter',    'thermodynamic',      '',      'Flory-Huggins χ 参数'),
('CED',         'Cohesive Energy Density',      'thermodynamic',      'J/cm³', '内聚能密度'),
-- 输运
('self_diffusion', 'Self-Diffusion Coefficient','transport',          'cm²/s', '自扩散系数'),
('thermal_conductivity','Thermal Conductivity', 'transport',          'W/m·K', '热导率'),
('ionic_conductivity', 'Ionic Conductivity',    'transport',          'S/cm',  '离子电导率'),
-- 渗透
('perm_CH4',    'CH₄ Permeability',             'permeability',       'Barrer','甲烷渗透性'),
('perm_CO2',    'CO₂ Permeability',             'permeability',       'Barrer','二氧化碳渗透性'),
('perm_O2',     'O₂ Permeability',              'permeability',       'Barrer','氧气渗透性'),
('perm_H2',     'H₂ Permeability',              'permeability',       'Barrer','氢气渗透性'),
('perm_N2',     'N₂ Permeability',              'permeability',       'Barrer','氮气渗透性'),
('perm_He',     'He Permeability',              'permeability',       'Barrer','氦气渗透性'),
-- 溶解性
('logS',        'Log Solubility',               'solubility',         '',      '对数溶解度'),
('cloud_point', 'Cloud Point Temperature',      'solubility',         'K',     '浊点温度'),
-- 结构
('Rg',          'Radius of Gyration',           'structural',         'Å',     '回转半径'),
('compressibility','Compressibility',           'structural',         '1/MPa', '压缩率'),
-- QM
('HOMO',        'HOMO Energy',                  'quantum',            'eV',    'HOMO 能量'),
('LUMO',        'LUMO Energy',                  'quantum',            'eV',    'LUMO 能量'),
('dipole_moment','Dipole Moment',               'quantum',            'D',     '偶极矩'),
('polarizability','Polarizability',              'quantum',            'Å³',    '极化率'),
-- 可燃性
('LOI',         'Limiting Oxygen Index',        'flammability',       '%',     '极限氧指数'),
-- 合成
('SA_score',    'Synthetic Accessibility Score','synthesis',          '',      '合成可及性评分');
```

### 3.4 数据集元数据表 `datasets`

```sql
CREATE TABLE datasets (
    dataset_id     VARCHAR(5) PRIMARY KEY,  -- '01'–'19'
    name           TEXT NOT NULL,
    description    TEXT,
    source_url     TEXT,
    paper_doi      TEXT,
    record_count   INTEGER,
    format         TEXT,                    -- CSV/Parquet/JSON/...
    polymer_representation TEXT,            -- p-SMILES/SMILES/通用名/...
    local_path     TEXT,                    -- 本地存储路径
    access_status  VARCHAR(20) DEFAULT 'available'  -- available/partial/blocked
);
```

### 3.5 聚合物-溶剂对表 `polymer_solvent_pairs`

```sql
CREATE TABLE polymer_solvent_pairs (
    pair_id        BIGSERIAL PRIMARY KEY,
    polymer_id     INTEGER REFERENCES polymers(polymer_id),
    solvent_id     INTEGER REFERENCES polymers(polymer_id),  -- 溶剂也入 polymers 表
    chi_value      DOUBLE PRECISION,
    chi_temp_k     DOUBLE PRECISION,
    logS           DOUBLE PRECISION,
    cloud_point_k  DOUBLE PRECISION,
    concentration  DOUBLE PRECISION,
    source_dataset VARCHAR(5),
    reference_doi  TEXT
);
```

### 3.6 MD 模拟元数据表 `md_simulations`

```sql
CREATE TABLE md_simulations (
    sim_id         BIGSERIAL PRIMARY KEY,
    polymer_id     INTEGER REFERENCES polymers(polymer_id),
    dataset_id     VARCHAR(5),
    force_field    TEXT,                    -- TraPPE-UA, OPLS-AA, COMPASS, ...
    n_atoms        INTEGER,
    n_molecules    INTEGER,
    dp             INTEGER,                 -- 聚合度
    temperature_k  DOUBLE PRECISION,
    pressure_atm   DOUBLE PRECISION,
    sim_time_ns    DOUBLE PRECISION,
    trajectory_path TEXT,                   -- 本地 tar.gz 路径
    reference_doi  TEXT
);
```

### 3.7 DFT 计算表 `dft_calculations`

```sql
CREATE TABLE dft_calculations (
    calc_id        BIGSERIAL PRIMARY KEY,
    polymer_id     INTEGER REFERENCES polymers(polymer_id),
    dataset_id     VARCHAR(5),
    method         TEXT,                    -- ωB97M-V, B3LYP, ...
    basis_set      TEXT,                    -- def2-SVP, 6-31G*, ...
    software       TEXT,                    -- ORCA, Gaussian, ...
    energy_hartree DOUBLE PRECISION,
    n_sites        INTEGER,
    elements       TEXT[],                  -- {C, H, O, ...}
    has_forces     BOOLEAN,
    has_stress     BOOLEAN,
    parquet_source TEXT                     -- 来源 parquet 文件
);
```

## 4. 数据导入策略

### 4.1 聚合物标识符归一化

**核心挑战**：不同数据集使用不同标识符体系。归一化流程：

```
p-SMILES (*CC*)  ──→  RDKit RemoveMapping  ──→  canonical SMILES  ──→  InChI / InChIKey
通用名 (PS)      ──→  手工映射表 / PubChem API  ──→  SMILES → InChIKey
化学式 + 3D坐标   ──→  从坐标重建 SMILES  ──→  InChIKey
```

**跨源匹配策略**：
1. **InChIKey** 优先匹配（消除 SMILES 表示差异）
2. 无 SMILES 的数据集（16, 17）通过通用名/缩写映射
3. 通用名映射表：`common_name_map.csv`（手工 + PubChem 自动构建）

### 4.2 各数据集导入优先级

| 优先级 | 数据集 | 原因 |
|--------|--------|------|
| P0 | 07 polyOne | 最大规模 (98M), 已是 Parquet, 有 PSMILES |
| P0 | 10 PolyOmics | 最丰富属性 (81+), 有 UUID + p-SMILES |
| P1 | 01 RadonPy | 高质量 MD 属性, p-SMILES |
| P1 | 15 TROPIC | 有 InChI, 热力学数据 |
| P1 | 06 OMG-PP | QM 属性, chi 参数 |
| P2 | 02 PI1M, 03 SMiPoly, 05 OMG | 结构库, 无/少属性 |
| P2 | 09 PolySol, 12 PPPDB | 溶解性数据 |
| P3 | 04 PolyUniverse | 预测值 (非计算/实验) |
| P3 | 08 ToPoRg, 13 PolyID | 小规模 |
| P3 | 19 OPoly26 | 原子级, 需特殊处理 |
| P4 | 16 NanoMine, 17 PolyMD | 无 SMILES, 需映射 |
| — | 11, 14, 18 | 数据不可用 |

### 4.3 polyOne (07) 快速导入脚本示例

```python
import pandas as pd
import psycopg2
from rdkit import Chem

conn = psycopg2.connect(...)
cur = conn.cursor()

for i in range(196):
    df = pd.read_parquet(f'/Volumes/SSD 2TB/Polymer-Databases/07_polyOne/part_{i}.parquet')
    for _, row in df.iterrows():
        # 归一化 SMILES
        mol = Chem.MolFromSmiles(row['smiles'].replace('[*]', '*'))
        if mol is None: continue
        canon = Chem.MolToSmiles(mol)
        inchi = Chem.MolToInchi(mol)
        inchikey = Chem.InchiToInchiKey(inchi)
        
        # UPSERT polymer
        cur.execute("""
            INSERT INTO polymers (canonical_smiles, psmiles, inchi, inchi_key, source_dataset)
            VALUES (%s, %s, %s, %s, ARRAY['07'])
            ON CONFLICT (canonical_smiles) DO UPDATE
            SET source_dataset = array_append(polymers.source_dataset, '07')
            RETURNING polymer_id
        """, (canon, row['smiles'], inchi, inchikey))
        polymer_id = cur.fetchone()[0]
        
        # INSERT properties
        for prop_col in ['Tg','Tm','Td','density','YM','LOI',...]:
            if pd.notna(row.get(prop_col)):
                cur.execute("""
                    INSERT INTO properties (polymer_id, dataset_id, property_type, value)
                    VALUES (%s, '07', %s, %s)
                """, (polymer_id, prop_col, float(row[prop_col])))
    conn.commit()
```

## 5. 预估规模

| 表 | 行数 (估) | 大小 (估) |
|----|----------|----------|
| polymers | ~1.2 亿 (去重后估计 500 万–1000 万) | ~5 GB |
| properties | ~5 亿–10 亿 | ~50 GB |
| polymer_solvent_pairs | ~20 万 | ~20 MB |
| md_simulations | ~15 万 | ~15 MB |
| dft_calculations | ~630 万 | ~600 MB |

**总计**：约 50–60 GB（不含原始文件）

## 6. 实施步骤

1. **部署 PostgreSQL 16 + rdkit-postgres**
   ```bash
   brew install postgresql@16
   pip install rdkit-postgres  # 或从源码编译 rdkit cartridge
   ```

2. **创建 schema**（上述 DDL）

3. **构建通用名映射表**
   - 从各数据集提取所有通用名/缩写
   - 批量查询 PubChem API 获取 SMILES
   - 人工校验高频名称

4. **P0 数据导入**：polyOne + PolyOmics（占总数据 90%+）

5. **P1–P3 数据导入**：逐步追加

6. **数据质量检查**
   - 跨数据集 InChIKey 去重
   - 同聚合物同属性值的冲突检测
   - 单位统一性校验

7. **分析层**：DuckDB 直读 Parquet + PostgreSQL FDW 联邦查询

## 7. 查询示例

```sql
-- 查询聚苯乙烯(PS)在所有数据集中的 Tg 值
SELECT p.psmiles, p.common_name, pr.dataset_id, pr.value AS tg_k, pr.method, pr.reference_doi
FROM polymers p
JOIN properties pr ON p.polymer_id = pr.polymer_id
WHERE pr.property_type = 'Tg'
  AND (p.common_name ILIKE '%styrene%' OR p.abbreviation = 'PS')
ORDER BY pr.value;

-- 子结构搜索：含苯环的聚合物的密度分布
SELECT pr.value AS density, p.psmiles, pr.dataset_id
FROM polymers p
JOIN properties pr ON p.polymer_id = pr.polymer_id
WHERE mol_from_smiles(p.canonical_smiles::cstring) @> mol_from_smiles('c1ccccc1'::cstring)
  AND pr.property_type = 'density'
ORDER BY pr.value;

-- Tg > 400K 且 CO2 渗透性 > 100 Barrer 的聚合物
SELECT p.psmiles, tg.value AS tg_k, co2.value AS perm_co2
FROM polymers p
JOIN properties tg ON p.polymer_id = tg.polymer_id AND tg.property_type = 'Tg'
JOIN properties co2 ON p.polymer_id = co2.polymer_id AND co2.property_type = 'perm_CO2'
WHERE tg.value > 400 AND co2.value > 100;
```
