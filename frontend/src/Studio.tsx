import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  Atom,
  ChartColumn,
  ChevronLeft,
  ChevronRight,
  ChevronsUpDown,
  Database,
  Download,
  FileSearch,
  LockKeyhole,
  Minus,
  Pause,
  Play,
  Plus,
  RotateCcw,
  Search,
  Table2,
  Terminal,
  TriangleAlert,
  X,
} from 'lucide-react';
import { bytes } from './api';
import './studio.css';

type Source = { datasetId: string; revision: string };
type Subset = {
  id: string;
  name: string;
  path: string;
  size: number;
  format: string;
  kind: 'table' | 'trajectory' | 'configuration';
};
type Catalogue = { revision: string; items: Subset[]; unsupported: number };
type Context = { base: string; revision: string; subset: string };
type Column = { name: string; type: string };
type Result = { columns: Column[]; rows: Record<string, unknown>[] };
type Page = Result & { total: number; page: number; page_size: number };
type Statistics = {
  total: number;
  sampled: boolean;
  columns: (Column & {
    missing: number;
    distinct: number;
    min: unknown;
    max: unknown;
    mean: number | null;
    histogram: { label: string; count: number }[];
  })[];
};
type Vector = [number, number, number];
type Particle = { element: string; x: number; y: number; z: number; force: Vector | null };
type Frame = {
  index: number;
  has_next: boolean;
  atoms: Particle[];
  comment: string;
  energy: number | null;
  time: number | null;
  lattice: number[] | null;
  stress: number[] | null;
  metadata: Record<string, unknown>;
};
const kinds = { table: '数据表', trajectory: '轨迹或快照', configuration: '计算构型' };
const number = (n: number) => n.toLocaleString('zh-CN', { maximumSignificantDigits: 7 });
const text = (value: unknown) =>
  value == null ? '—' : typeof value === 'object' ? JSON.stringify(value) : String(value);

class StudioError extends Error {
  constructor(
    message: string,
    readonly status = 0,
  ) {
    super(message);
  }
}

async function load(url: string, signal: AbortSignal, body?: string) {
  const response = await fetch(url, {
    credentials: 'same-origin',
    signal,
    cache: 'no-store',
    ...(body && {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Atlas-CSRF': '1' },
      body,
    }),
  });
  if (!response.ok) {
    if (response.status === 401) window.dispatchEvent(new Event('atlas-session-expired'));
    const { detail } = await response.json().catch(() => ({}));
    throw new StudioError(
      typeof detail === 'string' ? detail : `请求失败 (${response.status})`,
      response.status,
    );
  }
  return response;
}

function useData<T>(url: string, body?: string) {
  const [attempt, setAttempt] = useState(0);
  const [state, set] = useState<{ key: string; data?: T; error?: StudioError }>();
  const key = JSON.stringify([url, body, attempt]);
  useEffect(() => {
    const controller = new AbortController();
    load(url, controller.signal, body)
      .then((response) => response.json())
      .then((data) => {
        if (!controller.signal.aborted) set({ key, data });
      })
      .catch((error) => {
        if (!controller.signal.aborted) set({ key, error });
      });
    return () => controller.abort();
  }, [url, body, key]);
  return {
    data: state?.key === key ? state.data : undefined,
    error: state?.key === key ? state.error : undefined,
    retry: () => setAttempt((n) => n + 1),
  };
}

function Notice({ error, retry }: { error?: StudioError; retry?: () => void }) {
  if (!error)
    return (
      <div role="status" className="ps-note">
        <i className="ps-spin" />
        正在读取数据…
      </div>
    );
  const login = error.status === 401;
  return (
    <div className="ps-note" role="alert">
      {login ? <LockKeyhole size={20} /> : <TriangleAlert size={19} />}
      <span>
        {login ? '登录后即可浏览数据工作台，下载和导出会记录到个人账户。' : error.message}
      </span>
      {login ? (
        <button
          type="button"
          className="ps-btn ps-primary"
          onClick={() => window.dispatchEvent(new Event('atlas-login'))}
        >
          登录
        </button>
      ) : (
        retry && (
          <button type="button" className="ps-btn" onClick={retry}>
            重试
          </button>
        )
      )}
    </div>
  );
}

export default function Studio({ datasetId, revision }: Source) {
  return (
    <section aria-label="数据工作台" className="pa-studio">
      <Workspace
        key={JSON.stringify([datasetId, revision])}
        datasetId={datasetId}
        revision={revision}
      />
    </section>
  );
}

function Workspace({ datasetId, revision }: Source) {
  const base = `/api/v1/datasets/${encodeURIComponent(datasetId)}`;
  const catalogue = useData<Catalogue>(
    `${base}/subsets?${new URLSearchParams(revision ? { revision } : {})}`,
  );
  const [choice, choose] = useState(() => new URLSearchParams(location.search).get('subset'));
  const [filter, setFilter] = useState('');
  if (!catalogue.data) return <Notice {...catalogue} />;
  const { items, unsupported } = catalogue.data;
  if (!items.length)
    return (
      <div className="ps-note">
        <FileSearch size={22} />
        当前版本没有可解析的表格、构型或轨迹。可在文件页检查原始文件及可用范围。
      </div>
    );
  const selected = items.find((s) => s.id === choice) ?? items[0];
  const options = items.filter((s) =>
    `${s.name} ${s.path} ${s.format}`.toLowerCase().includes(filter.trim().toLowerCase()),
  );
  const context = { base, revision: catalogue.data.revision || revision, subset: selected.id };
  return (
    <>
      <div className="ps-bar">
        <label className="ps-label">
          <Database size={16} /> 子集
          <select
            value={selected.id}
            onChange={(e) => {
              choose(e.target.value);
              setFilter('');
            }}
          >
            {!options.includes(selected) && <option value={selected.id}>{selected.name}</option>}
            {options.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name || s.path} · {kinds[s.kind]}
              </option>
            ))}
          </select>
        </label>
        {items.length > 8 && (
          <label className="ps-field">
            <Search size={15} />
            <input
              type="search"
              aria-label="筛选子集"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="筛选子集或路径"
            />
            <small>
              {options.length}/{items.length}
            </small>
          </label>
        )}
        <span className="ps-tag">{kinds[selected.kind]}</span>
        <span className="ps-hint">
          {selected.format?.toUpperCase()} · {bytes(selected.size)}
          {unsupported > 0 && ` · ${unsupported} 个文件仅供下载`}
        </span>
      </div>
      {selected.path && <div className="ps-path">{selected.path}</div>}
      {selected.kind === 'table' ? (
        <Tabular key={selected.id} {...context} />
      ) : (
        <Structures key={selected.id} {...context} trajectory={selected.kind === 'trajectory'} />
      )}
    </>
  );
}

type Order = { sort: string; order: 'asc' | 'desc' };
function Grid({
  result,
  sort,
  setSort,
  offset = 0,
}: {
  result: Result;
  sort?: Order;
  setSort?: (s: Order) => void;
  offset?: number;
}) {
  const [expanded, expand] = useState<number>();
  if (!result.rows.length) return <div className="ps-note">没有匹配的记录</div>;
  return (
    <div className="ps-scroll" tabIndex={0} aria-label="查询结果，可水平滚动">
      <table>
        <thead>
          <tr>
            <th scope="col">行</th>
            {result.columns.map(({ name, type }) => {
              const selected = sort?.sort === name;
              const Icon = !selected ? ChevronsUpDown : sort?.order === 'asc' ? ArrowUp : ArrowDown;
              return (
                <th
                  scope="col"
                  key={name}
                  aria-sort={
                    selected ? (sort?.order === 'asc' ? 'ascending' : 'descending') : undefined
                  }
                >
                  {setSort ? (
                    <button
                      type="button"
                      onClick={() =>
                        setSort({
                          sort: name,
                          order: selected && sort?.order === 'asc' ? 'desc' : 'asc',
                        })
                      }
                    >
                      {name}
                      <Icon size={13} />
                    </button>
                  ) : (
                    name
                  )}
                  <small>{type}</small>
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {result.rows.map((row, i) => (
            <Fragment key={i}>
              <tr
                className={expanded === i ? 'ps-open' : ''}
                onClick={() => expand(expanded === i ? undefined : i)}
              >
                <td>
                  <button
                    type="button"
                    aria-expanded={expanded === i}
                    aria-label={`查看第 ${offset + i + 1} 行`}
                  >
                    <ChevronRight size={13} />
                    {offset + i + 1}
                  </button>
                </td>
                {result.columns.map(({ name }) => {
                  const value = text(row[name]);
                  return (
                    <td key={name}>{value.length > 300 ? `${value.slice(0, 300)}…` : value}</td>
                  );
                })}
              </tr>
              {expanded === i && (
                <tr>
                  <td colSpan={result.columns.length + 1} className="ps-full">
                    <pre>{JSON.stringify(row, null, 2)}</pre>
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Tabular(props: Context) {
  const [view, show] = useState('数据');
  return (
    <>
      <div className="ps-tabs" role="group" aria-label="工作台视图">
        {[
          { name: '数据', Icon: Table2 },
          { name: '统计', Icon: ChartColumn },
          { name: 'SQL 查询', Icon: Terminal },
        ].map(({ name, Icon }) => (
          <button type="button" key={name} aria-pressed={view === name} onClick={() => show(name)}>
            <Icon size={15} />
            {name}
          </button>
        ))}
      </div>
      {view === '数据' ? (
        <Rows {...props} />
      ) : view === '统计' ? (
        <Profile {...props} />
      ) : (
        <Console {...props} />
      )}
    </>
  );
}

function Rows({ base, subset, revision }: Context) {
  const [q, setQ] = useState('');
  const [term, setTerm] = useState('');
  const [page, setPage] = useState(1);
  const [sort, setSort] = useState<Order>();
  const params = new URLSearchParams({
    subset,
    revision,
    page: String(page),
    page_size: '50',
    ...(q && { q }),
    ...sort,
  });
  const request = useData<Page>(`${base}/rows?${params}`);
  const data = request.data;
  const offset = data ? (data.page - 1) * data.page_size : 0;
  const search = (value: string) => {
    setQ(value.trim());
    setPage(1);
  };
  return (
    <>
      <form
        className="ps-bar"
        onSubmit={(e) => {
          e.preventDefault();
          search(term);
        }}
      >
        <label className="ps-field">
          <Search size={15} />
          <input
            placeholder="搜索记录"
            aria-label="搜索记录"
            value={term}
            onChange={(e) => setTerm(e.target.value)}
          />
          {(term || q) && (
            <button
              type="button"
              aria-label="清除搜索"
              onClick={() => {
                setTerm('');
                search('');
              }}
            >
              <X size={15} />
            </button>
          )}
        </label>
        <button className="ps-btn" type="submit">
          筛选
        </button>
        {data && (
          <span className="ps-hint ps-edge">
            {number(data.total)} 行 · {data.columns.length} 列
          </span>
        )}
      </form>
      {data ? (
        <>
          <Grid
            key={params.toString()}
            result={data}
            sort={sort}
            setSort={(s) => {
              setSort(s);
              setPage(1);
            }}
            offset={offset}
          />
          <div className="ps-bar ps-pager">
            <span className="ps-hint">
              {data.total
                ? `${offset + 1}–${offset + data.rows.length} / ${number(data.total)} · 点击行查看详情`
                : '0 行'}
            </span>
            <button
              type="button"
              className="ps-btn ps-edge"
              aria-label="上一页"
              disabled={page <= 1}
              onClick={() => setPage(page - 1)}
            >
              <ChevronLeft size={16} />
            </button>
            <span>
              {page} / {Math.max(1, Math.ceil(data.total / data.page_size))}
            </span>
            <button
              type="button"
              className="ps-btn"
              aria-label="下一页"
              disabled={offset + data.page_size >= data.total}
              onClick={() => setPage(page + 1)}
            >
              <ChevronRight size={16} />
            </button>
          </div>
        </>
      ) : (
        <Notice {...request} />
      )}
    </>
  );
}

function Profile({ base, revision, subset }: Context) {
  const request = useData<Statistics>(
    `${base}/statistics?${new URLSearchParams({ revision, subset })}`,
  );
  if (!request.data) return <Notice {...request} />;
  const { total, columns, sampled } = request.data;
  return (
    <>
      <div className="ps-hint">
        {sampled ? '抽样统计' : '全量统计'} · {number(total)} 行 · {columns.length} 个字段
      </div>
      <div className="ps-profiles">
        {columns.map((c) => {
          const bins = c.histogram || [];
          const peak = Math.max(1, ...bins.map((bin) => bin.count));
          return (
            <article key={c.name}>
              <div className="ps-bar">
                <strong>{c.name}</strong>
                <small className="ps-tag">{c.type}</small>
              </div>
              <div className="ps-hint">
                缺失 {number(c.missing)}
                {total > 0 && ` (${((c.missing / total) * 100).toFixed(1)}%)`} · 不同值{' '}
                {number(c.distinct)}
              </div>
              {bins.length > 0 && (
                <div className="ps-chart" aria-label="字段频次">
                  {bins.map(({ label, count }, i) => (
                    <div key={i} tabIndex={0} aria-label={`${label}，${count} 条`}>
                      <i style={{ height: `${(count / peak) * 100}%` }} />
                      <small>
                        {label} · {number(count)}
                      </small>
                    </div>
                  ))}
                </div>
              )}
              <dl>
                {[
                  ['最小值', c.min],
                  ['均值', c.mean],
                  ['最大值', c.max],
                ].map(
                  ([label, value]) =>
                    value != null && (
                      <Fragment key={String(label)}>
                        <dt>{String(label)}</dt>
                        <dd>{typeof value === 'number' ? number(value) : text(value)}</dd>
                      </Fragment>
                    ),
                )}
              </dl>
            </article>
          );
        })}
      </div>
    </>
  );
}

function Console({ base, revision, subset }: Context) {
  const [sql, setSQL] = useState('SELECT * FROM records LIMIT 100');
  const [result, setResult] = useState<Result & { truncated: boolean }>();
  const [error, setError] = useState<StudioError>();
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState('');
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  async function run(csv = false) {
    if (pending || !sql.trim()) return;
    const job = new AbortController();
    controller.current = job;
    setError(undefined);
    setPending(true);
    setNotice('');
    if (!csv) setResult(undefined);
    try {
      const response = await load(
        `${base}/query`,
        job.signal,
        JSON.stringify({ revision, subset, sql, ...(csv && { format: 'csv' }) }),
      );
      if (csv) {
        const url = URL.createObjectURL(await response.blob());
        const anchor = document.createElement('a');
        anchor.href = url;
        anchor.download = 'studio.csv';
        anchor.click();
        setTimeout(() => URL.revokeObjectURL(url), 10000);
        setNotice(
          response.headers.get('X-Atlas-Truncated') === 'true'
            ? '仅导出前 500 行，请缩小查询范围。'
            : '已生成 CSV 文件。',
        );
      } else setResult(await response.json());
    } catch (err) {
      if (!job.signal.aborted) setError(err as StudioError);
    } finally {
      if (!job.signal.aborted) setPending(false);
    }
  }
  return (
    <>
      <div className="ps-hint">
        当前子集视图 <code>records</code> · 仅支持只读查询 · 单次最多 500 行
      </div>
      <textarea
        aria-label="SQL 查询语句"
        rows={4}
        spellCheck={false}
        disabled={pending}
        value={sql}
        onChange={(e) => {
          setSQL(e.target.value);
          setResult(undefined);
          setError(undefined);
          setNotice('');
        }}
        onKeyDown={(e) => {
          if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
            e.preventDefault();
            void run();
          }
        }}
      />
      <div className="ps-bar">
        <button
          type="button"
          className="ps-btn ps-primary"
          disabled={pending || !sql.trim()}
          onClick={() => run()}
        >
          <Play size={14} />
          运行查询
        </button>
        <button
          type="button"
          className="ps-btn"
          disabled={pending || !result?.rows.length}
          onClick={() => run(true)}
        >
          <Download size={15} />
          导出 CSV
        </button>
        {result && (
          <span className="ps-hint">
            {result.truncated ? '已截断 · ' : ''}
            {result.rows.length} 行
          </span>
        )}
      </div>
      {notice && (
        <div role="status" className="ps-hint">
          {notice}
        </div>
      )}
      {(pending || error) && <Notice error={error} />}
      {result && <Grid result={result} />}
    </>
  );
}

type Point = { x: number; y: number; z: number };
type Camera = { yaw: number; pitch: number; zoom: number };
const defaultCamera: Camera = { yaw: -0.55, pitch: 0.36, zoom: 1 };
const elementColors = new Map(
  Object.entries({
    H: '#e4eaf2',
    C: '#45586d',
    O: '#ec554f',
    N: '#427cec',
    S: '#e9b32f',
    P: '#f38b39',
    F: '#6aba95',
    Cl: '#49b864',
    Br: '#a14d37',
    I: '#9065cb',
    Si: '#cf9f73',
    Li: '#ac78df',
    Na: '#8464ed',
    Fe: '#d17147',
    B: '#da8298',
  }),
);
function atomColor(element: string) {
  return elementColors.get(element) ?? '#379fae';
}

// Each bit selects one of the three cell vectors. Adjacent corners differ by one bit.
function cellCorners(lattice: number[] | null): Point[] {
  if (!lattice) return [];
  return Array.from({ length: 8 }, (_, i) => {
    const component = (k: number) =>
      (i & 1 ? lattice[k] : 0) + (i & 2 ? lattice[k + 3] : 0) + (i & 4 ? lattice[k + 6] : 0);
    return { x: component(0), y: component(1), z: component(2) };
  });
}

function fit(points: Point[]) {
  const low = { ...points[0] },
    high = { ...points[0] };
  for (const p of points) {
    for (const k of ['x', 'y', 'z'] as const) {
      low[k] = Math.min(low[k], p[k]);
      high[k] = Math.max(high[k], p[k]);
    }
  }
  const x = (low.x + high.x) / 2,
    y = (low.y + high.y) / 2,
    z = (low.z + high.z) / 2;
  let radius = 0;
  for (const p of points) radius = Math.max(radius, Math.hypot(p.x - x, p.y - y, p.z - z));
  return { x, y, z, radius: radius || 1 };
}

type Projection = { x: number; y: number; z: number; radius: number; index: number };
type Model = {
  atoms: Particle[];
  corners: Point[];
  bounds: ReturnType<typeof fit>;
  maxForce: number;
  selected: number;
  forces: boolean;
};

function drawScene(canvas: HTMLCanvasElement, model: Model, camera: Camera) {
  const ctx = canvas.getContext('2d');
  const w = canvas.clientWidth,
    h = canvas.clientHeight;
  if (!ctx || !w || !h) return [];
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(h * ratio)) {
    canvas.width = Math.round(w * ratio);
    canvas.height = Math.round(h * ratio);
  }
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const { atoms, corners, bounds, maxForce, selected, forces } = model;
  const { yaw, pitch, zoom } = camera;
  const cy = Math.cos(yaw),
    sy = Math.sin(yaw),
    cx = Math.cos(pitch),
    sx = Math.sin(pitch);
  const side = Math.min(w, h);
  const scale = (side * 0.34 * zoom) / bounds.radius;
  // Orthographic camera. Apply the same right-handed rotations to positions and vectors.
  function rotate(x: number, y: number, z: number) {
    const depth = z * cy - x * sy;
    return { x: x * cy + z * sy, y: y * cx - depth * sx, z: y * sx + depth * cx };
  }
  function project(p: Point) {
    const v = rotate(p.x - bounds.x, p.y - bounds.y, p.z - bounds.z);
    return { x: w / 2 + v.x * scale, y: h / 2 - v.y * scale, z: v.z };
  }
  ctx.lineCap = 'round';
  const cell = corners.map(project);
  ctx.beginPath();
  cell.forEach((p, i) => {
    for (const bit of [1, 2, 4])
      if (!(i & bit)) {
        const q = cell[i | bit];
        ctx.moveTo(p.x, p.y);
        ctx.lineTo(q.x, q.y);
      }
  });
  ctx.strokeStyle = '#639786';
  ctx.lineWidth = 1.25;
  ctx.setLineDash([5, 4]);
  ctx.stroke();
  ctx.setLineDash([]);

  const size = Math.max(
    1.6,
    Math.min(22, (side * 0.13) / Math.cbrt(atoms.length)) * Math.sqrt(zoom),
  );
  const points = atoms.map((p, index) => ({
    ...project(p),
    index,
    radius: size * (p.element === 'H' ? 0.72 : 1),
  }));
  const target = points[selected];
  points.sort((a, b) => a.z - b.z);
  for (const { x, y, radius: r, index } of points) {
    if (x < -r || y < -r || x > w + r || y > h + r) continue;
    const color = atomColor(atoms[index].element);
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    if (r > 4 && atoms.length < 3000) {
      const light = ctx.createRadialGradient(x - r * 0.36, y - r * 0.42, 0, x, y, r);
      light.addColorStop(0, '#fff');
      light.addColorStop(0.53, color);
      light.addColorStop(1, color);
      ctx.fillStyle = light;
    } else ctx.fillStyle = color;
    ctx.fill();
    ctx.strokeStyle = '#223f5366';
    ctx.lineWidth = 0.8;
    ctx.stroke();
  }
  if (forces && maxForce > 0) {
    const arrowScale = (side * 0.096) / maxForce;
    ctx.strokeStyle = '#bd470d';
    ctx.lineWidth = 1.8;
    ctx.beginPath();
    for (const { x, y, index } of points) {
      const f = atoms[index].force;
      if (!f) continue;
      const v = rotate(...f);
      const dx = v.x * arrowScale,
        dy = -v.y * arrowScale;
      const length = Math.hypot(dx, dy);
      if (length < 1) continue;
      const head = Math.min(0.4, 6 / length);
      const ex = x + dx,
        ey = y + dy;
      ctx.moveTo(x, y);
      ctx.lineTo(ex, ey);
      ctx.lineTo(ex - (dx - dy * 0.55) * head, ey - (dy + dx * 0.55) * head);
      ctx.moveTo(ex, ey);
      ctx.lineTo(ex - (dx + dy * 0.55) * head, ey - (dy - dx * 0.55) * head);
    }
    ctx.stroke();
  }
  ctx.beginPath();
  ctx.arc(target.x, target.y, target.radius + 4, 0, 2 * Math.PI);
  ctx.strokeStyle = '#097456';
  ctx.lineWidth = 2;
  ctx.stroke();
  const axes = [rotate(1, 0, 0), rotate(0, 1, 0), rotate(0, 0, 1)];
  ctx.font = 'bold 11px system-ui';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  axes.forEach(({ x, y }, i) => {
    ctx.fillStyle = ctx.strokeStyle = ['#b04538', '#14745a', '#3769b4'][i];
    ctx.beginPath();
    ctx.moveTo(42, h - 42);
    ctx.lineTo(42 + 22 * x, h - 42 - 22 * y);
    ctx.stroke();
    ctx.fillText('XYZ'[i], 42 + 31 * x, h - 42 - 31 * y);
  });
  return points;
}

function Scene({
  model,
  select,
  refit,
}: {
  model: Model;
  select: (index: number) => void;
  refit: () => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const hits = useRef<Projection[]>([]);
  const drag = useRef<{ id: number; x: number; y: number; start: Camera; moved: boolean } | null>(
    null,
  );
  const [camera, setCamera] = useState(defaultCamera);
  function zoomBy(factor: number) {
    setCamera((view) => ({ ...view, zoom: Math.max(0.25, Math.min(12, view.zoom * factor)) }));
  }
  function reset() {
    setCamera(defaultCamera);
    refit();
  }
  useLayoutEffect(() => {
    const node = canvas.current!;
    let width = node.clientWidth,
      height = node.clientHeight;
    hits.current = drawScene(node, model, camera);
    const observer = new ResizeObserver(() => {
      if (width === node.clientWidth && height === node.clientHeight) return;
      width = node.clientWidth;
      height = node.clientHeight;
      hits.current = drawScene(node, model, camera);
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, [model, camera]);
  useEffect(() => {
    const node = canvas.current!;
    function wheel(event: WheelEvent) {
      if (document.activeElement !== node) return;
      event.preventDefault();
      zoomBy(Math.exp(-event.deltaY * 0.002));
    }
    node.addEventListener('wheel', wheel, { passive: false });
    return () => node.removeEventListener('wheel', wheel);
  }, []);
  return (
    <div className="ps-scene">
      <canvas
        ref={canvas}
        tabIndex={0}
        aria-label="三维构型。拖动或方向键旋转，点击后滚轮或加减键缩放，点击原子查看数值。"
        onKeyDown={(e) => {
          const dx = Number(e.key === 'ArrowRight') - Number(e.key === 'ArrowLeft');
          const dy = Number(e.key === 'ArrowDown') - Number(e.key === 'ArrowUp');
          if (dx || dy)
            setCamera({ ...camera, yaw: camera.yaw + dx * 0.15, pitch: camera.pitch + dy * 0.15 });
          else if (e.key === '+' || e.key === '=') zoomBy(1.2);
          else if (e.key === '-') zoomBy(1 / 1.2);
          else if (e.key === 'Home') reset();
          else return;
          e.preventDefault();
        }}
        onPointerDown={(e) => {
          if (!e.isPrimary || e.button !== 0) return;
          e.currentTarget.focus({ preventScroll: true });
          e.currentTarget.setPointerCapture(e.pointerId);
          drag.current = {
            id: e.pointerId,
            x: e.clientX,
            y: e.clientY,
            start: camera,
            moved: false,
          };
        }}
        onPointerMove={(e) => {
          const d = drag.current;
          if (d?.id !== e.pointerId) return;
          const dx = e.clientX - d.x,
            dy = e.clientY - d.y;
          if (!d.moved && Math.hypot(dx, dy) < 3) return;
          d.moved = true;
          setCamera({
            ...d.start,
            yaw: d.start.yaw + dx * 0.012,
            pitch: d.start.pitch + dy * 0.012,
          });
        }}
        onLostPointerCapture={(e) => {
          if (drag.current?.id === e.pointerId) drag.current = null;
        }}
        onPointerUp={(e) => {
          const d = drag.current;
          if (d?.id !== e.pointerId || d.moved) return;
          const rect = e.currentTarget.getBoundingClientRect();
          const points = hits.current;
          for (let i = points.length - 1; i >= 0; i--) {
            const p = points[i];
            if (
              Math.hypot(e.clientX - rect.left - p.x, e.clientY - rect.top - p.y) <=
              Math.max(5, p.radius)
            ) {
              select(p.index);
              break;
            }
          }
        }}
      />
      <div className="ps-tools">
        <button
          type="button"
          aria-label="缩小"
          disabled={camera.zoom <= 0.25}
          onClick={() => zoomBy(1 / 1.2)}
        >
          <Minus size={16} />
        </button>
        <span>{Math.round(camera.zoom * 100)}%</span>
        <button
          type="button"
          aria-label="放大"
          disabled={camera.zoom >= 12}
          onClick={() => zoomBy(1.2)}
        >
          <Plus size={16} />
        </button>
        <button type="button" aria-label="重置视角并居中" title="重置视角并居中" onClick={reset}>
          <RotateCcw size={15} />
        </button>
      </div>
      <span className="ps-help">拖动旋转 · 点击原子查看详情</span>
    </div>
  );
}

function discontinuity(prev: Frame, next: Frame) {
  if (next.time == null || prev.time == null || next.time <= prev.time) return '时间缺失或未递增';
  if (
    prev.atoms.length !== next.atoms.length ||
    prev.atoms.some((a, i) => a.element !== next.atoms[i].element)
  )
    return '原子数量或元素顺序改变';
  return '';
}

function Structures({ base, revision, subset, trajectory }: Context & { trajectory: boolean }) {
  const [frame, setFrame] = useState<Frame>();
  const [target, seek] = useState<{ index: number; auto?: boolean } | null>({ index: 0 });
  const [error, setError] = useState<StudioError>();
  const [warning, warn] = useState('');
  const [playing, play] = useState(false);
  const [delay, setDelay] = useState(400);
  const [origin, anchor] = useState<Frame>();
  const [atom, select] = useState(0);
  const [forces, showForces] = useState(true);
  const [cell, showCell] = useState(true);
  const [jump, setJump] = useState('');
  const busy = !!target && !error;

  function request(index: number) {
    play(false);
    warn('');
    setError(undefined);
    seek({ index });
  }
  function pause() {
    play(false);
    if (target?.auto) seek(null);
  }
  useEffect(() => {
    if (!target) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ revision, subset, index: String(target.index) });
    load(`${base}/frame?${params}`, controller.signal)
      .then((r) => r.json())
      .then((next: Frame) => {
        if (controller.signal.aborted) return;
        seek(null);
        // Stop before replacing the last consistent frame. A manual step may cross this boundary.
        if (target.auto && frame) {
          const reason = discontinuity(frame, next);
          if (reason) {
            play(false);
            warn(`第 ${next.index} 帧${reason}，已暂停。可手动查看下一帧。`);
            return;
          }
        } else {
          anchor(next);
          select(0);
        }
        setFrame(next);
        setJump('');
        if (!next.has_next) play(false);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        play(false);
        setError(err);
      });
    return () => controller.abort();
  }, [base, revision, subset, target, frame]);

  useEffect(() => {
    if (!playing || target || !frame?.has_next) return;
    const timer = window.setTimeout(() => seek({ index: frame.index + 1, auto: true }), delay);
    return () => window.clearTimeout(timer);
  }, [playing, target, frame, delay]);

  const bounds = useMemo(
    () =>
      origin &&
      fit(
        cell && origin.lattice ? [...origin.atoms, ...cellCorners(origin.lattice)] : origin.atoms,
      ),
    [origin, cell],
  );
  const summary = useMemo(() => {
    if (!frame) return;
    const counts = new Map<string, number>();
    let maxForce = 0,
      forceCount = 0;
    for (const p of frame.atoms) {
      counts.set(p.element, (counts.get(p.element) || 0) + 1);
      if (p.force) {
        forceCount++;
        maxForce = Math.max(maxForce, Math.hypot(...p.force));
      }
    }
    return { counts, maxForce, forceCount, corners: cellCorners(frame.lattice) };
  }, [frame]);
  const model = useMemo(
    () =>
      frame &&
      bounds &&
      summary && {
        atoms: frame.atoms,
        corners: cell ? summary.corners : [],
        bounds,
        selected: atom,
        forces,
        maxForce: summary.maxForce,
      },
    [frame, bounds, summary, cell, atom, forces],
  );
  if (!frame || !model || !summary) return <Notice error={error} retry={() => request(0)} />;
  const timed = trajectory && frame.time != null;
  const label = timed ? '帧' : '构型';
  const p = frame.atoms[atom];
  return (
    <>
      <div className="ps-bar ps-transport">
        <strong>
          <Atom size={17} />
          {timed ? '轨迹' : trajectory ? '结构快照' : '密度泛函理论（DFT）构型'} · {frame.index}
        </strong>
        <div className="ps-bar">
          <button
            className="ps-btn"
            type="button"
            aria-label={`上一${label}`}
            disabled={busy || playing || frame.index === 0}
            onClick={() => request(frame.index - 1)}
          >
            <ChevronLeft size={16} />
          </button>
          {timed && (
            <button
              type="button"
              className="ps-btn ps-primary"
              disabled={!playing && (busy || !frame.has_next)}
              onClick={() => {
                if (playing) pause();
                else {
                  setError(undefined);
                  seek(null);
                  warn('');
                  play(true);
                }
              }}
            >
              {playing ? (
                <>
                  <Pause size={14} />
                  暂停
                </>
              ) : (
                <>
                  <Play size={14} />
                  播放
                </>
              )}
            </button>
          )}
          <button
            className="ps-btn"
            type="button"
            aria-label={`下一${label}`}
            disabled={busy || playing || !frame.has_next}
            onClick={() => request(frame.index + 1)}
          >
            <ChevronRight size={16} />
          </button>
          {timed && (
            <select
              value={delay}
              onChange={(e) => setDelay(Number(e.target.value))}
              aria-label="帧间等待时间"
            >
              {[1000, 400, 150].map((ms) => (
                <option key={ms} value={ms}>
                  间隔 {ms} ms
                </option>
              ))}
            </select>
          )}
          {busy ? (
            <i role="status" aria-label="正在读取" className="ps-spin" />
          ) : (
            !frame.has_next && <span className="ps-hint">已到末尾</span>
          )}
        </div>
        <form
          className="ps-bar ps-edge"
          onSubmit={(e) => {
            e.preventDefault();
            request(Number(jump));
          }}
        >
          <input
            type="number"
            min={0}
            max={1e9}
            value={jump}
            required
            disabled={busy || playing}
            placeholder={`${label}号`}
            aria-label={`${label}号，从 0 开始`}
            onChange={(e) => setJump(e.target.value)}
          />
          <button className="ps-btn" disabled={busy || playing || !jump}>
            跳转
          </button>
        </form>
      </div>
      {error && <Notice error={error} retry={() => request(target?.index ?? 0)} />}
      {warning && (
        <div role="status" className="ps-warning">
          {warning}
        </div>
      )}
      <div className="ps-viewer">
        <div className="ps-visual">
          <Scene model={model} select={select} refit={() => anchor(frame)} />
          <div className="ps-bar ps-legend">
            {[...summary.counts].map(([element, count]) => (
              <span key={element}>
                <i style={{ backgroundColor: atomColor(element) }} />
                {element} <small>{count}</small>
              </span>
            ))}
            <div className="ps-bar ps-edge">
              {frame.lattice && (
                <label>
                  <input
                    type="checkbox"
                    checked={cell}
                    onChange={(e) => showCell(e.target.checked)}
                  />
                  晶胞
                </label>
              )}
              {!!summary.forceCount && (
                <label>
                  <input
                    type="checkbox"
                    checked={forces}
                    onChange={(e) => showForces(e.target.checked)}
                  />
                  受力箭头
                </label>
              )}
            </div>
          </div>
        </div>
        <aside className="ps-inspector" aria-label="构型与原子信息">
          <dl className="ps-metrics">
            <div>
              <dt>原子数</dt>
              <dd>{number(frame.atoms.length)}</dd>
            </div>
            <div>
              <dt>能量</dt>
              <dd>{text(frame.energy)}</dd>
            </div>
            <div>
              <dt>时间</dt>
              <dd>{text(frame.time)}</dd>
            </div>
            <div>
              <dt>最大受力</dt>
              <dd>{summary.forceCount ? number(summary.maxForce) : '—'}</dd>
            </div>
          </dl>
          <div className="ps-atom">
            <div className="ps-bar">
              <strong>
                <i style={{ backgroundColor: atomColor(p.element) }} />
                {p.element} · 原子 {atom + 1}
              </strong>
              <input
                className="ps-edge"
                type="number"
                aria-label="选择原子序号"
                min="1"
                max={frame.atoms.length}
                key={atom}
                defaultValue={atom + 1}
                onBlur={(e) => {
                  if (e.target.value && e.target.validity.valid) select(e.target.valueAsNumber - 1);
                  else e.target.value = String(atom + 1);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') e.currentTarget.blur();
                }}
              />
            </div>
            <table>
              <thead>
                <tr>
                  <th>轴</th>
                  <th>坐标</th>
                  <th>受力</th>
                </tr>
              </thead>
              <tbody>
                {(['x', 'y', 'z'] as const).map((k, i) => (
                  <tr key={k}>
                    <th scope="row">{k.toUpperCase()}</th>
                    <td>{p[k]}</td>
                    <td>{text(p.force?.[i])}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {forces && !!summary.forceCount && (
              <p className="ps-hint">箭头按当前构型的最大受力缩放，显示力在视平面上的投影。</p>
            )}
          </div>
          {frame.lattice && (
            <details>
              <summary>晶胞向量</summary>
              <pre>
                {[0, 3, 6].map((i) => frame.lattice!.slice(i, i + 3).join('  ')).join('\n')}
              </pre>
            </details>
          )}
          {frame.stress && (
            <details>
              <summary>应力（原始顺序）</summary>
              <pre>{frame.stress.join('  ')}</pre>
            </details>
          )}
          {(frame.comment || Object.keys(frame.metadata).length > 0) && (
            <details>
              <summary>注释与元数据</summary>
              <pre>
                {frame.comment && frame.comment + '\n'}
                {JSON.stringify(frame.metadata, null, 2)}
              </pre>
            </details>
          )}
        </aside>
      </div>
      <p className="ps-hint">
        {timed
          ? '按文件顺序逐帧读取，播放间隔与模拟时间无关。'
          : trajectory
            ? '当前快照缺少时间信息，仅支持逐个查看。'
            : '各计算构型独立展示。'}
        {label}号从 0 开始，物理量单位以数据卡或原始元数据为准。
      </p>
    </>
  );
}
