import { lazy, StrictMode, Suspense, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  BrowserRouter,
  Link,
  NavLink,
  Navigate,
  Routes,
  Route,
  useLocation,
  useSearchParams,
} from 'react-router-dom';
import {
  ArrowUpRight,
  BookOpen,
  Boxes,
  Database,
  Files,
  FlaskConical,
  Hexagon,
  Layers,
  Network,
  Search,
  SlidersHorizontal,
  Star,
  X,
} from 'lucide-react';
import {
  bytes,
  datasetUrl,
  date,
  statusLabels,
  useApi,
  type Dataset,
  type Page,
  type Stats,
} from './api';
import { Account, AccountButton, SessionProvider } from './Account';
import { EntityPage, EntityResults, type SearchResults } from './Entities';
import { Pagination, State, pageNumber } from './shared';
import './styles.css';

const Detail = lazy(() => import('./Detail'));

function Mark() {
  return (
    <svg width="34" height="34" viewBox="0 0 38 38" aria-hidden="true" fill="none">
      <path
        stroke="currentColor"
        strokeWidth="2.8"
        d="M4 19 12 5h15l7 14-7 14H12ZM4 19h15l8-14M19 19l8 14"
      />
      <circle cx="19" cy="19" r="4" fill="currentColor" />
      <circle cx="12" cy="5" r="3.8" fill="#de8c44" />
    </svg>
  );
}
function Guide() {
  useEffect(() => {
    window.location.replace('/guide');
  }, []);
  return <a href="/guide">打开使用文档</a>;
}
function App() {
  const location = useLocation();
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [location.pathname]);
  return (
    <SessionProvider>
      <header className="top">
        <div className="shell top-inner">
          <Link className="brand" to="/dataset">
            <Mark />
            Polymer Atlas
          </Link>
          <nav>
            <NavLink
              to="/dataset"
              className={location.pathname.startsWith('/entity/') ? 'active' : undefined}
            >
              <Database size={16} />
              数据目录
            </NavLink>
            <NavLink to="/storage">
              <Boxes size={16} />
              归档概览
            </NavLink>
            <a href="/guide">
              <BookOpen size={16} />
              Docs 文档
            </a>
          </nav>
          <AccountButton />
        </div>
      </header>
      <main className="shell">
        <Routes>
          <Route path="/dataset" element={<Catalog />} />
          <Route
            path="/dataset/:slug"
            element={
              <Suspense fallback={<State loading />}>
                <Detail />
              </Suspense>
            }
          />
          <Route path="/entity/:id" element={<EntityPage />} />
          <Route path="/storage" element={<Storage />} />
          <Route path="/account" element={<Account />} />
          <Route path="/login" element={<Catalog />} />
          <Route path="/register" element={<Catalog />} />
          <Route path="/connect" element={<Guide />} />
          <Route path="*" element={<Navigate to="/dataset" replace />} />
        </Routes>
      </main>
      <footer className="shell bottom line">
        <span>Polymer Atlas · 高分子科学数据平台</span>
        <a href="/guide">
          API 与 Python 使用指南 <ArrowUpRight size={14} />
        </a>
      </footer>
    </SessionProvider>
  );
}
// Decorative projection of a coiled polymer backbone. Keep it separate from scientific data.
function Backbone() {
  const point = (i: number) => {
    const t = i / 12;
    return [
      i * 2.55 - 20,
      115 + 44 * Math.sin(t * 0.57) + 18 * Math.cos(t * 2.3),
      Math.cos(t * 0.57),
    ];
  };
  return (
    <svg className="backbone" viewBox="0 0 500 245" aria-hidden="true" fill="none">
      <defs>
        <pattern id="grid" width="17" height="17" patternUnits="userSpaceOnUse">
          <circle cx="2" cy="2" r=".8" fill="#407662" opacity=".24" />
        </pattern>
      </defs>
      <rect width="100%" height="100%" fill="url(#grid)" />
      {Array.from({ length: 25 }, (_, k) => (
        <polyline
          key={k}
          points={Array.from({ length: 218 }, (_, i) => {
            const [x, y, z] = point(i);
            return [x + (k - 12) * 2 * z, y + (k - 12) * 3.1 * Math.sin(i / 16 + 1)];
          }).join(' ')}
          stroke="currentColor"
          strokeWidth=".9"
          opacity={0.15 + 0.41 * Math.sin((Math.PI * k) / 25)}
        />
      ))}
      {Array.from({ length: 15 }, (_, k) => {
        const [x, y, z] = point(k * 14 + 8);
        return (
          <circle
            key={k}
            cx={x}
            cy={y}
            r={3.7 + z * 1.3}
            stroke="#ecf4ee"
            strokeWidth="1.5"
            fill={k % 4 === 0 ? '#cb773d' : '#267761'}
          />
        );
      })}
    </svg>
  );
}
function DatasetCard({ d }: { d: Dataset }) {
  const icons = [Boxes, FlaskConical, Hexagon, Layers, Network];
  const n = Array.from(d.name).reduce((v, c) => v + c.charCodeAt(0), 0) % icons.length;
  const Icon = icons[n];
  return (
    <Link className="catalog-card panel" to={datasetUrl(d)}>
      <div className="card-title">
        <span className={`tile tile-${n}`}>
          <Icon size={19} />
        </span>
        <h3>{d.name}</h3>
        {d.featured ? (
          <Star size={16} fill="currentColor" className="star" aria-label="精选" />
        ) : (
          <ArrowUpRight size={16} />
        )}
      </div>
      <p>{d.description || d.subtitle || '查看数据卡与版本记录。'}</p>
      <div className="tags">
        <span>{d.category}</span>
        {d.tags.slice(0, 2).map((t) => (
          <span key={t}>{t}</span>
        ))}
      </div>
      <div className="facts">
        <span>
          <Files size={13} />
          {d.file_count.toLocaleString()} 文件
        </span>
        <span>{bytes(d.total_bytes)}</span>
        <span className={`status ${d.status}`}>{statusLabels[d.status]}</span>
      </div>
    </Link>
  );
}
function Catalog() {
  const [params, setParams] = useSearchParams();
  const q = params.get('q') || '';
  const [search, setSearch] = useState(q);
  const entityMode = params.get('scope') === 'entities';
  const page = pageNumber(params.get('page'));
  const category = params.get('category') || '';
  const tag = params.get('tag') || '';
  const status = params.get('status') || '';
  const stats = useApi<Stats>('/api/stats');
  const discovery = useApi<Page<Dataset>>('/api/datasets?page_size=100&sort=updated');
  const tags = [...new Set([tag, ...(discovery.data?.items.flatMap((d) => d.tags) || [])])]
    .filter(Boolean)
    .sort();
  const url = new URLSearchParams({
    page_size: '12',
    page: String(page),
    q,
    sort: params.get('sort') || 'updated',
  });
  if (status) url.set('status', status);
  if (category) url.set('category', category);
  if (tag) url.set('tag', tag);
  const datasets = useApi<Page<Dataset>>(entityMode ? null : `/api/datasets?${url}`);
  const entities = useApi<SearchResults>(
    q
      ? `/api/v1/search?${new URLSearchParams({ q, page: String(entityMode ? page : 1), page_size: entityMode ? '12' : '3' })}`
      : null,
  );
  function update(changes: Record<string, string>, replace = false) {
    setParams(
      (old) => {
        const next = new URLSearchParams(old);
        if (!('page' in changes)) next.delete('page');
        for (const [key, value] of Object.entries(changes))
          value ? next.set(key, value) : next.delete(key);
        return next;
      },
      { replace },
    );
  }
  useEffect(() => setSearch(q), [q]);
  const [composing, setComposing] = useState(false);
  useEffect(() => {
    if (composing || search.trim() === q) return;
    const timer = setTimeout(() => update({ q: search.trim() }, true), 380);
    return () => clearTimeout(timer);
  }, [search, q, composing]);
  function changePage(p: number) {
    update({ page: String(p) });
    document.getElementById('catalog-results')?.scrollIntoView();
  }
  const count = entityMode ? entities.data?.total : datasets.data?.total;
  return (
    <>
      <header className="hero">
        <Backbone />
        <div className="hero-inner">
          <h1>高分子科学数据</h1>
          <div className="facts">
            {stats.data ? (
              <>
                <span>
                  <b>{stats.data.datasets.toLocaleString()}</b> 个数据集
                </span>
                <span>
                  <b>{stats.data.total_files.toLocaleString()}</b> 份文件
                </span>
                <span>
                  <b>{bytes(stats.data.total_bytes)}</b> 归档数据
                </span>
              </>
            ) : (
              <span>按研究主题与聚合物名称检索</span>
            )}
          </div>
          <form
            className="global-search"
            onSubmit={(e) => {
              e.preventDefault();
              update({ q: search.trim() });
            }}
          >
            <Search size={20} />
            <input
              aria-label="全局搜索"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              onCompositionStart={() => setComposing(true)}
              onCompositionEnd={() => setComposing(false)}
              placeholder={
                entityMode
                  ? '输入聚合物名称、别名或结构字符串'
                  : '搜索数据集、聚合物名称、别名或结构…'
              }
            />
            {search && (
              <button
                className="icon"
                type="button"
                aria-label="清空搜索"
                onClick={() => {
                  setSearch('');
                  update({ q: '' });
                }}
              >
                <X size={17} />
              </button>
            )}
            <button className="btn primary">搜索</button>
          </form>
        </div>
      </header>
      <section id="catalog-results">
        <div className="toolbar line">
          <div className="atlas-tabs">
            <button className={!entityMode ? 'current' : ''} onClick={() => update({ scope: '' })}>
              <Database size={16} />
              数据集 {datasets.data && <small>{datasets.data.total}</small>}
            </button>
            <button
              className={entityMode ? 'current' : ''}
              onClick={() => update({ scope: 'entities' })}
            >
              <Network size={16} />
              聚合物检索 {entities.data && <small>{entities.data.total}</small>}
            </button>
          </div>
          {!entityMode && (
            <div className="sort">
              <SlidersHorizontal size={15} />
              <select
                aria-label="数据状态"
                value={status}
                onChange={(e) => update({ status: e.target.value })}
              >
                <option value="">所有状态</option>
                {Object.entries(statusLabels).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
              <select
                value={params.get('sort') || 'updated'}
                aria-label="排序"
                onChange={(e) => update({ sort: e.target.value })}
              >
                <option value="updated">最近更新</option>
                <option value="size">数据体量</option>
                <option value="name">名称排序</option>
              </select>
            </div>
          )}
        </div>
        {q && (entityMode || (!category && !tag && !status && page === 1)) && (
          <section className="cross-results stack">
            {!entityMode && (
              <div className="line">
                <h2>跨库聚合物</h2>
                <button className="text-btn" onClick={() => update({ scope: 'entities' })}>
                  查看所有对象 <ArrowUpRight size={15} />
                </button>
              </div>
            )}
            <EntityResults
              result={entities}
              page={page}
              change={changePage}
              compact={!entityMode}
            />
          </section>
        )}
        {entityMode && !q && (
          <section className="panel stack">
            <h2>跨数据集查找同一材料</h2>
            <p>
              输入名称、缩写或结构字符串，查看关联的实验物性和模拟记录。名称存在歧义时，请根据结构核对候选对象。
            </p>
            <div className="chips">
              {['聚苯乙烯', 'PMMA', 'polyethylene'].map((v) => (
                <button key={v} onClick={() => update({ q: v })}>
                  <Search size={13} />
                  {v}
                </button>
              ))}
            </div>
          </section>
        )}
        {!entityMode && (
          <>
            <div className="filters">
              <div className="chips">
                <button
                  className={!category ? 'chosen' : ''}
                  onClick={() => update({ category: '' })}
                >
                  全部领域
                </button>
                {stats.data?.categories.map((c) => (
                  <button
                    className={category === c.name ? 'chosen' : ''}
                    key={c.name}
                    onClick={() => update({ category: c.name })}
                  >
                    {c.name} <small>{c.count}</small>
                  </button>
                ))}
              </div>
              <select
                aria-label="研究标签"
                value={tag}
                onChange={(e) => update({ tag: e.target.value })}
              >
                <option value="">全部标签</option>
                {tags.map((t) => (
                  <option key={t}>{t}</option>
                ))}
              </select>
            </div>
            {(category || tag || status || q) && (
              <div className="line results-line">
                <span>
                  {count === undefined ? '正在检索' : `${count.toLocaleString()} 个匹配的数据集`}
                </span>
                <button
                  className="text-btn"
                  onClick={() => {
                    setSearch('');
                    setParams({});
                  }}
                >
                  清除筛选
                </button>
              </div>
            )}
            {datasets.error || datasets.loading ? (
              <State {...datasets} />
            ) : datasets.data?.items.length ? (
              <div className="dataset-grid">
                {datasets.data.items.map((d) => (
                  <DatasetCard d={d} key={d.id} />
                ))}
              </div>
            ) : (
              <State empty="没有匹配的数据集" />
            )}
            {datasets.data && (
              <Pagination page={page} total={datasets.data.total} size={12} change={changePage} />
            )}
          </>
        )}
      </section>
    </>
  );
}
function Storage() {
  const result = useApi<Stats>('/api/stats');
  const d = result.data;
  const health = useApi<{ status: string }>('/api/health');
  if (!d) return <State {...result} />;
  return (
    <section className="stack">
      <h1>归档概览</h1>
      <p>
        已登记 {d.datasets.toLocaleString()} 个数据集、{d.total_files.toLocaleString()} 份文件，共{' '}
        {bytes(d.total_bytes)}。容量按照文件清单统计。
      </p>
      <div className="columns">
        <section className="panel stack">
          <h2>研究领域</h2>
          {d.categories.map((c) => (
            <Link key={c.name} to={`/dataset?category=${encodeURIComponent(c.name)}`}>
              <div className="line">
                <span>{c.name}</span>
                {c.count}
              </div>
              <progress value={c.count} max={d.datasets || 1} />
            </Link>
          ))}
        </section>
        <aside className="panel stack">
          <h3>文件可用性</h3>
          {Object.entries(statusLabels).map(([k, v]) => (
            <Link key={k} className="line" to={`/dataset?status=${k}`}>
              <span className={`status ${k}`}>{v}</span>
              {d.status_counts[k] || 0}
            </Link>
          ))}
          <p className="dim">
            {health.loading
              ? '检查服务中'
              : health.error
                ? '服务暂不可用'
                : `服务已响应 · ${date(new Date().toISOString())}`}
          </p>
        </aside>
      </div>
    </section>
  );
}
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </StrictMode>,
);
