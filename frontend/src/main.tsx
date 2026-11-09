import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  BrowserRouter,
  Link,
  NavLink,
  Navigate,
  Route,
  Routes,
  useParams,
  useSearchParams,
} from 'react-router-dom';
import {
  ArrowUpRight,
  ArrowLeft,
  ArrowRight,
  Atom,
  BookOpen,
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  Database,
  Download,
  ExternalLink,
  FileText,
  Files,
  Folder,
  GitBranch,
  HardDrive,
  Info,
  Layers,
  Loader2,
  Menu,
  Network,
  Search,
  SlidersHorizontal,
  Sparkles,
  Terminal,
  X,
} from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  bytes,
  date,
  datasetUrl,
  statusLabels,
  useApi,
  type Dataset,
  type DataFile,
  type Page,
  type Preview,
  type Stats,
  type Version,
} from './api';
import './styles.css';

function App() {
  const [menu, setMenu] = useState(false);
  return (
    <>
      <aside className={`sidebar ${menu ? 'is-open' : ''}`}>
        <Link className="brand" to="/dataset" onClick={() => setMenu(false)}>
          <span className="brand-symbol">
            <Atom size={26} />
          </span>
          <span>
            Polymer Atlas<small>课题组数据平台</small>
          </span>
        </Link>
        <div className="nav-label">RESEARCH WORKSPACE</div>
        <nav>
          <NavLink to="/dataset" onClick={() => setMenu(false)}>
            <Database size={18} />
            科学数据
            <ChevronRight size={14} className="nav-arrow" />
          </NavLink>
          <NavLink to="/storage" onClick={() => setMenu(false)}>
            <HardDrive size={18} />
            数据存储
          </NavLink>
          <NavLink to="/connect" onClick={() => setMenu(false)}>
            <Terminal size={18} />
            MCP 接入
          </NavLink>
        </nav>
        <div className="sidebar-note">
          <Network size={25} />
          <h4>让数据连接发现</h4>
          <p>
            从分子结构到材料性能，
            <br />
            积累可追溯的科研数据。
          </p>
          <Link to="/connect" onClick={() => setMenu(false)}>
            连接你的研究工具 <ArrowUpRight size={14} />
          </Link>
        </div>
        <footer className="sidebar-footer">
          <span className="lab-avatar">
            <Atom size={16} />
          </span>
          <div>
            高分子科学数据空间<small>POLYMER RESEARCH</small>
          </div>
        </footer>
      </aside>
      {menu && (
        <button className="mobile-scrim" aria-label="关闭导航" onClick={() => setMenu(false)} />
      )}
      <div className="workspace">
        <div className="topbar">
          <button
            className="mobile-toggle icon-button"
            aria-label="打开导航"
            onClick={() => setMenu(!menu)}
          >
            <Menu size={20} />
          </button>
          <span>开放数据 · 可追溯研究 · 协同发现</span>
          <Link to="/connect">
            为你的研究接入数据 <ArrowUpRight size={14} />
          </Link>
        </div>
        <main>
          <Routes>
            <Route path="/dataset" element={<Catalog />} />
            <Route path="/dataset/:slug" element={<Detail />} />
            <Route path="/connect" element={<Connect />} />
            <Route path="/storage" element={<Storage />} />
            <Route path="*" element={<Navigate to="/dataset" replace />} />
          </Routes>
        </main>
        <div className="page-footer">
          <span>
            Polymer Atlas <span className="footer-dot">/</span> 高分子研究的数据底座
          </span>
          <span>CURATED FOR SCIENCE</span>
        </div>
      </div>
    </>
  );
}
function State({
  loading,
  error,
  retry,
  empty,
}: {
  loading?: boolean;
  error?: string;
  retry?: () => void;
  empty?: string;
}) {
  return (
    <div className={`state ${error ? 'error' : ''}`} role={error ? 'alert' : 'status'}>
      {loading ? (
        <>
          <Loader2 className="spin" size={23} />
          <span>正在读取科研数据…</span>
        </>
      ) : error ? (
        <>
          <Info size={23} />
          <strong>暂时无法读取数据</strong>
          <p>{error}</p>
          <button className="button" onClick={retry}>
            重新加载
          </button>
        </>
      ) : (
        <>
          <Database size={28} />
          <strong>{empty || '暂无数据'}</strong>
          <p>数据入库后将在这里展示。</p>
        </>
      )}
    </div>
  );
}
function Cover({ dataset, small = false }: { dataset: Dataset; small?: boolean }) {
  const hash = Array.from(dataset.slug || dataset.name).reduce((s, c) => s + c.charCodeAt(0), 0);
  return (
    <div className={`cover cover-${hash % 5} ${small ? 'cover-small' : ''}`}>
      <div className="cover-grid" />
      <svg className="cover-art" viewBox="0 0 400 160" aria-hidden="true">
        <g fill="none" stroke="currentColor" strokeWidth="1">
          {Array.from({ length: 8 }, (_, i) => (
            <ellipse
              key={i}
              cx="200"
              cy="80"
              rx={35 + i * 21}
              ry={65}
              transform={`rotate(${i * 14} 200 80)`}
            />
          ))}
          <path d="M0 120L100 30 190 130 290 20 400 110M0 50L100 130 190 30 290 120 400 40" />
        </g>
        <g fill="currentColor">
          {[
            [100, 30],
            [190, 130],
            [290, 20],
            [100, 130],
            [190, 30],
            [290, 120],
          ].map(([x, y], i) => (
            <circle key={i} cx={x} cy={y} r="4" />
          ))}
        </g>
      </svg>
      <span className="cover-kicker">POLYMER ATLAS / {dataset.category || 'SCIENTIFIC DATA'}</span>
      <strong>{dataset.subtitle || dataset.name}</strong>
      <span className="cover-index">{dataset.version || 'DATA COLLECTION'}</span>
    </div>
  );
}
function Card({ dataset, compact = false }: { dataset: Dataset; compact?: boolean }) {
  return (
    <Link className={`dataset-card ${compact ? 'compact' : ''}`} to={datasetUrl(dataset)}>
      <Cover dataset={dataset} small={compact} />
      <div className="card-body">
        <div className="card-title">
          <h3>{dataset.name}</h3>
          <ArrowUpRight size={16} />
        </div>
        <div className="tags">
          <span>{dataset.category || '未分类'}</span>
          {!compact && dataset.tags?.slice(0, 2).map((tag) => <span key={tag}>{tag}</span>)}
        </div>
        {!compact && (
          <p className="card-description">
            {dataset.description || '查看数据集详情、文件与版本信息。'}
          </p>
        )}
        <div className="card-metrics">
          <span>
            <Files size={13} />
            {dataset.file_count.toLocaleString()} 文件
          </span>
          <span>{bytes(dataset.total_bytes)}</span>
          <span className={`status-text ${dataset.status}`}>{statusLabels[dataset.status]}</span>
        </div>
      </div>
    </Link>
  );
}
function Pagination({
  page,
  total,
  size,
  onChange,
}: {
  page: number;
  total: number;
  size: number;
  onChange: (page: number) => void;
}) {
  const pages = Math.ceil(total / size);
  if (pages <= 1) return null;
  return (
    <div className="pagination">
      <span>
        共 {total.toLocaleString()} 条 · 第 {page} / {pages} 页
      </span>
      <div>
        <button aria-label="上一页" disabled={page <= 1} onClick={() => onChange(page - 1)}>
          <ChevronLeft size={17} />
        </button>
        <button aria-label="下一页" disabled={page >= pages} onClick={() => onChange(page + 1)}>
          <ChevronRight size={17} />
        </button>
      </div>
    </div>
  );
}
function SearchBox({
  value,
  onChange,
  placeholder,
}: {
  value: string;
  onChange: (s: string) => void;
  placeholder: string;
}) {
  return (
    <div className="search-box">
      <Search size={17} />
      <input
        aria-label={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
      />
      {value && (
        <button aria-label="清空搜索" onClick={() => onChange('')}>
          <X size={14} />
        </button>
      )}
    </div>
  );
}
function Catalog() {
  const [params, setParams] = useSearchParams();
  const q = params.get('q') || '';
  const category = params.get('category') || '';
  const tag = params.get('tag') || '';
  const page = Math.max(1, Number(params.get('page')) || 1);
  const [search, setSearch] = useState(q);
  const stats = useApi<Stats>('/api/stats');
  const query = new URLSearchParams(params);
  query.set('page_size', '12');
  const results = useApi<Page<Dataset>>(`/api/datasets?${query}`);
  const discovery = useApi<Page<Dataset>>('/api/datasets?page_size=100&sort=updated');
  const update = (key: string, value: string) => {
    setParams((old) => {
      const next = new URLSearchParams(old);
      if (value) next.set(key, value);
      else next.delete(key);
      if (key !== 'page') next.delete('page');
      return next;
    });
  };
  useEffect(() => setSearch(q), [q]);
  useEffect(() => {
    if (search === q) return;
    const timer = setTimeout(() => update('q', search), 350);
    return () => clearTimeout(timer);
  }, [search, q]);
  const tags = [...new Set(discovery.data?.items.flatMap((d) => d.tags || []) || [])].slice(0, 15);
  const featured = discovery.data?.items.filter((d) => d.featured).slice(0, 3) || [];
  return (
    <>
      <header className="catalog-heading">
        <div>
          <div className="eyebrow">THE POLYMER DATA COMMONS</div>
          <h1>科学数据</h1>
          <p>从分子结构到材料性能，探索课题组的高分子科学数据。</p>
        </div>
        <SearchBox value={search} onChange={setSearch} placeholder="搜索数据集、材料、研究主题…" />
      </header>
      <section className="filter-section" aria-label="筛选数据集">
        <div className="filter-row">
          <span className="filter-label">研究领域</span>
          <div className="chips">
            <button className={!category ? 'active' : ''} onClick={() => update('category', '')}>
              <Layers size={14} />
              全部
            </button>
            {stats.data?.categories.map((c) => (
              <button
                className={category === c.name ? 'active' : ''}
                key={c.name}
                onClick={() => update('category', c.name)}
              >
                {c.name}
                <span className="chip-count">{c.count}</span>
              </button>
            ))}
          </div>
        </div>
        {tags.length > 0 && (
          <div className="filter-row tag-row">
            <span className="filter-label">热门标签</span>
            <div className="chips">
              <button className={!tag ? 'active' : ''} onClick={() => update('tag', '')}>
                全部主题
              </button>
              {tags.map((t) => (
                <button
                  key={t}
                  className={tag === t ? 'active' : ''}
                  onClick={() => update('tag', t)}
                >
                  {t}
                </button>
              ))}
            </div>
          </div>
        )}
      </section>
      {stats.data && (
        <section className="stats-strip">
          <div>
            <span className="stat-label">数据集</span>
            <strong>
              {stats.data.datasets.toLocaleString()}
              <small> collections</small>
            </strong>
          </div>
          <div>
            <span className="stat-label">归档文件</span>
            <strong>
              {stats.data.total_files.toLocaleString()}
              <small> files</small>
            </strong>
          </div>
          <div>
            <span className="stat-label">数据体量</span>
            <strong>{bytes(stats.data.total_bytes)}</strong>
          </div>
          <div className="stats-caption">
            <Network size={23} />
            <span>
              让每一份科研数据
              <br />
              <b>可发现 · 可使用 · 可追溯</b>
            </span>
          </div>
        </section>
      )}
      {!q && !category && !tag && page === 1 && featured.length > 0 && (
        <section className="featured-section">
          <div className="section-heading">
            <h2>精选数据集</h2>
            <span>
              <Sparkles size={14} />
              课题组精选 · 持续积累
            </span>
          </div>
          <div className="card-grid">
            {featured.map((d) => (
              <Card key={d.id} dataset={d} />
            ))}
          </div>
        </section>
      )}
      <section>
        <div className="section-heading all-heading">
          <div className="heading-inline">
            <h2>{q ? '搜索结果' : '全部数据集'}</h2>
            {results.data && <span className="count-badge">{results.data.total}</span>}
          </div>
          <div className="sort-controls">
            <SlidersHorizontal size={14} />
            <select
              aria-label="按可用状态筛选"
              value={params.get('status') || ''}
              onChange={(e) => update('status', e.target.value)}
            >
              <option value="">所有状态</option>
              {Object.entries(statusLabels).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
            <select
              aria-label="排序方式"
              value={params.get('sort') || 'updated'}
              onChange={(e) => update('sort', e.target.value)}
            >
              <option value="updated">最近更新</option>
              <option value="name">名称排序</option>
              <option value="size">数据体量</option>
            </select>
          </div>
        </div>
        {results.loading || results.error ? (
          <State {...results} />
        ) : results.data?.items.length ? (
          <>
            <div className="card-grid">
              {results.data.items.map((d) => (
                <Card key={d.id} dataset={d} />
              ))}
            </div>
            <Pagination
              page={page}
              total={results.data.total}
              size={12}
              onChange={(p) => update('page', String(p))}
            />
          </>
        ) : (
          <>
            <State empty="没有匹配的数据集" />
            {(q || category || tag || params.get('status')) && (
              <button className="button reset-filter" onClick={() => setParams({})}>
                清除筛选条件
              </button>
            )}
          </>
        )}
      </section>
    </>
  );
}
function Detail() {
  const { slug } = useParams();
  const [params, setParams] = useSearchParams();
  const tab = params.get('tab') || 'overview';
  const record = useApi<Dataset>(`/api/datasets/${encodeURIComponent(slug || '')}`);
  const related = useApi<Page<Dataset>>(
    record.data
      ? `/api/datasets?category=${encodeURIComponent(record.data.category)}&page_size=6`
      : null,
  );
  if (record.loading || record.error)
    return (
      <>
        <Link className="back-link" to="/dataset">
          <ArrowLeft size={15} />
          返回科学数据
        </Link>
        <State {...record} />
      </>
    );
  const d = record.data;
  if (!d) return <State empty="数据集不存在" />;
  const tabs = [
    { id: 'overview', name: '概述', icon: Info },
    { id: 'files', name: '文件', icon: Folder },
    { id: 'versions', name: '版本', icon: GitBranch },
    { id: 'mcp', name: 'MCP 使用', icon: Terminal },
  ];
  return (
    <>
      <div className="detail-toolbar">
        <Link className="button" to="/dataset">
          <ArrowLeft size={15} />
          返回
        </Link>
        <div>
          {d.source_url && (
            <a className="button" href={d.source_url} target="_blank" rel="noreferrer">
              数据来源
              <ExternalLink size={14} />
            </a>
          )}
          <button className="button primary" onClick={() => setParams({ tab: 'files' })}>
            <Folder size={15} />
            浏览文件
          </button>
        </div>
      </div>
      <header className="detail-header">
        <Cover dataset={d} />
        <div>
          <div className="eyebrow">{d.owner || 'POLYMER RESEARCH'} / DATASET</div>
          <h1>{d.name}</h1>
          <div className="dataset-slug">
            {d.slug} <span>· {d.version || '未标注版本'}</span>
          </div>
          <div className="tags">
            <span>{d.category || '未分类'}</span>
            {d.license && <span>{d.license}</span>}
            <span className={`status-text ${d.status}`}>{statusLabels[d.status]}</span>
          </div>
          <div className="detail-meta">
            <span>
              <Files size={13} />
              {d.file_count.toLocaleString()} 文件
            </span>
            <span>
              <HardDrive size={13} />
              {bytes(d.total_bytes)}
            </span>
            <span>更新于 {date(d.updated_at)}</span>
          </div>
          <p>{d.description}</p>
        </div>
      </header>
      <div className="detail-layout">
        <div className="detail-main">
          <div className="tabs" role="tablist">
            {tabs.map((t) => (
              <button
                role="tab"
                aria-selected={tab === t.id}
                className={tab === t.id ? 'active' : ''}
                key={t.id}
                onClick={() => setParams({ tab: t.id })}
              >
                <t.icon size={16} />
                {t.name}
                {t.id === 'files' && <small>{d.file_count}</small>}
              </button>
            ))}
          </div>
          <div className="tab-content" role="tabpanel" key={`${d.id}-${tab}`}>
            {tab === 'files' ? (
              <FileBrowser dataset={d} />
            ) : tab === 'versions' ? (
              <Versions dataset={d} />
            ) : tab === 'mcp' ? (
              <McpDocs dataset={d} />
            ) : (
              <div className="overview panel">
                <div className="panel-eyebrow">
                  <BookOpen size={15} />
                  DATASET OVERVIEW
                </div>
                <div className="markdown">
                  <ReactMarkdown remarkPlugins={[remarkGfm]}>
                    {d.overview_markdown || d.description || '该数据集尚未提供详细说明。'}
                  </ReactMarkdown>
                </div>
                {d.tags?.length > 0 && (
                  <div className="overview-tags">
                    <h4>研究标签</h4>
                    <div className="tags">
                      {d.tags.map((t) => (
                        <Link to={`/dataset?tag=${encodeURIComponent(t)}`} key={t}>
                          {t}
                        </Link>
                      ))}
                    </div>
                  </div>
                )}
                <div className="data-notice">
                  <Info size={18} />
                  <p>
                    请在使用前核对数据来源与许可协议，并在研究成果中保留相应引用。文件与版本信息以平台实际归档记录为准。
                  </p>
                </div>
              </div>
            )}
          </div>
        </div>
        <aside className="related">
          <div className="metadata-panel">
            <h3>数据集信息</h3>
            <dl>
              <dt>维护团队</dt>
              <dd>{d.owner || '未标注'}</dd>
              <dt>当前版本</dt>
              <dd>{d.version || '未标注'}</dd>
              <dt>创建时间</dt>
              <dd>{date(d.created_at)}</dd>
              <dt>许可协议</dt>
              <dd>{d.license || '未标注'}</dd>
            </dl>
          </div>
          <h3 className="related-heading">
            <Layers size={15} />
            相关数据集
          </h3>
          {related.data?.items
            .filter((item) => item.id !== d.id)
            .slice(0, 3)
            .map((item) => (
              <Card key={item.id} dataset={item} compact />
            ))}
          {related.loading ? (
            <p className="muted">正在读取…</p>
          ) : related.error ? (
            <p className="muted">相关数据暂不可用</p>
          ) : (
            !related.data?.items.some((item) => item.id !== d.id) && (
              <p className="muted">暂无同领域数据集</p>
            )
          )}
        </aside>
      </div>
    </>
  );
}
function FileBrowser({ dataset }: { dataset: Dataset }) {
  const [search, setSearch] = useState('');
  const [q, setQ] = useState('');
  const [page, setPage] = useState(1);
  const [preview, setPreview] = useState<DataFile | null>(null);
  useEffect(() => {
    const timer = setTimeout(() => {
      setQ(search);
      setPage(1);
    }, 300);
    return () => clearTimeout(timer);
  }, [search]);
  const result = useApi<Page<DataFile>>(
    `/api/datasets/${encodeURIComponent(dataset.id)}/files?q=${encodeURIComponent(q)}&page=${page}&page_size=20`,
  );
  return (
    <div className="panel file-panel">
      <div className="file-heading">
        <div>
          <h3>归档文件</h3>
          <p>浏览原始文件，预览内容并下载使用。</p>
        </div>
        <SearchBox value={search} onChange={setSearch} placeholder="搜索文件名或路径…" />
      </div>
      {result.loading || result.error ? (
        <State {...result} />
      ) : result.data?.items.length ? (
        <>
          <div className="table-scroll">
            <table className="file-table">
              <thead>
                <tr>
                  <th>文件名</th>
                  <th>大小</th>
                  <th>更新时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {result.data.items.map((f) => (
                  <tr key={f.id}>
                    <td>
                      <button className="file-name" onClick={() => setPreview(f)}>
                        <FileText size={17} />
                        <span>{f.path}</span>
                      </button>
                      <small className="file-type">{f.media_type}</small>
                    </td>
                    <td className="nowrap">{bytes(f.size)}</td>
                    <td className="nowrap">{date(f.modified_at)}</td>
                    <td>
                      <div className="file-actions">
                        <button onClick={() => setPreview(f)}>预览</button>
                        <a
                          href={`/api/files/${encodeURIComponent(f.id)}/download`}
                          aria-label={`下载 ${f.path}`}
                          title="下载原始文件"
                        >
                          <Download size={16} />
                        </a>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={page} total={result.data.total} size={20} onChange={setPage} />
        </>
      ) : (
        <State empty={q ? '没有匹配的文件' : '尚未归档文件'} />
      )}
      <div className="file-footnote">
        <Info size={14} />
        预览仅读取有限内容；下载可获取完整原始文件。
      </div>
      {preview && <PreviewModal file={preview} onClose={() => setPreview(null)} />}
    </div>
  );
}
function PreviewModal({ file, onClose }: { file: DataFile; onClose: () => void }) {
  const result = useApi<Preview>(`/api/files/${encodeURIComponent(file.id)}/preview`);
  const modal = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const active = document.activeElement as HTMLElement | null;
    const old = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    modal.current?.focus();
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
      if (e.key === 'Tab') {
        const els = modal.current?.querySelectorAll<HTMLElement>('button,a[href]');
        if (!els?.length) return;
        const first = els[0],
          last = els[els.length - 1];
        if (
          e.shiftKey &&
          (document.activeElement === first || document.activeElement === modal.current)
        ) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener('keydown', handler);
    return () => {
      document.body.style.overflow = old;
      document.removeEventListener('keydown', handler);
      active?.focus();
    };
  }, [onClose]);
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="preview-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="preview-title"
        tabIndex={-1}
        ref={modal}
        onClick={(e) => e.stopPropagation()}
      >
        <header>
          <div>
            <h3 id="preview-title">文件预览</h3>
            <p>{file.path}</p>
          </div>
          <button className="icon-button" onClick={onClose} aria-label="关闭预览">
            <X size={20} />
          </button>
        </header>
        <div className="preview-body">
          {result.loading || result.error ? (
            <State {...result} />
          ) : result.data?.kind === 'text' ? (
            <pre>{result.data.content}</pre>
          ) : result.data?.kind === 'table' ? (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    {result.data.columns?.map((c, i) => (
                      <th key={i}>{c}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {result.data.rows?.map((r, i) => (
                    <tr key={i}>
                      {r.map((v, j) => (
                        <td key={j}>
                          {typeof v === 'object' ? JSON.stringify(v) : String(v ?? '')}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="state">
              <FileText size={30} />
              <h3>此文件格式暂不支持预览</h3>
              <p>请下载后使用对应的科研软件打开。</p>
            </div>
          )}
        </div>
        <footer>
          <span>
            {bytes(file.size)}
            {result.data?.truncated ? ' · 仅展示部分内容' : ''}
          </span>
          <a className="button primary" href={`/api/files/${encodeURIComponent(file.id)}/download`}>
            <Download size={15} />
            下载原始文件
          </a>
        </footer>
        {file.sha256 && <div className="checksum">SHA-256: {file.sha256}</div>}
      </div>
    </div>
  );
}
function Versions({ dataset }: { dataset: Dataset }) {
  const result = useApi<{ items: Version[] }>(
    `/api/datasets/${encodeURIComponent(dataset.id)}/versions`,
  );
  return (
    <div className="panel">
      <h3>版本记录</h3>
      <p className="muted">保留每次发布的文件快照，让研究过程可追溯。</p>
      {result.loading || result.error ? (
        <State {...result} />
      ) : result.data?.items.length ? (
        <div className="version-list">
          {result.data.items.map((v, i) => (
            <article key={`${v.version}-${i}`}>
              <span className="version-node">
                <GitBranch size={16} />
              </span>
              <div>
                <div className="version-title">
                  <h4>{v.version}</h4>
                  <span>{date(v.created_at)}</span>
                </div>
                <p>{v.message || '数据集版本快照'}</p>
                <div className="detail-meta">
                  <span>{v.file_count.toLocaleString()} 个文件</span>
                  <span>{bytes(v.total_bytes)}</span>
                </div>
              </div>
            </article>
          ))}
        </div>
      ) : (
        <State empty="暂无已发布版本" />
      )}
    </div>
  );
}
function Code({ children }: { children: string }) {
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState(false);
  return (
    <div className="code-block">
      <div>
        <span>配置 / 命令</span>
        <button
          aria-label="复制代码"
          onClick={() => {
            if (!navigator.clipboard) {
              setError(true);
              return;
            }
            navigator.clipboard
              .writeText(children)
              .then(() => {
                setCopied(true);
                setTimeout(() => setCopied(false), 1800);
              })
              .catch(() => setError(true));
          }}
        >
          {copied ? <Check size={14} /> : <Copy size={14} />}{' '}
          {copied ? '已复制' : error ? '请手动复制' : '复制'}
        </button>
      </div>
      <pre>{children}</pre>
    </div>
  );
}
function McpDocs({ dataset }: { dataset?: Dataset }) {
  const origin = window.location.origin;
  return (
    <div className="panel mcp-docs">
      <div className="panel-eyebrow">
        <Terminal size={15} />
        RESEARCH TOOL CONNECTION
      </div>
      <h2>让数据进入你的研究工作流</h2>
      <p>
        MCP（Model Context
        Protocol，模型上下文协议）让兼容的研究助手检索数据集、查看文件与管理版本。连接使用
        Streamable HTTP 传输。
      </p>
      <h3>01 / 配置连接</h3>
      <p>
        在支持远程 MCP
        的客户端中配置以下地址，并从环境变量读取管理员提供的访问令牌。变量展开方式以客户端文档为准。
      </p>
      <Code>
        {JSON.stringify(
          {
            mcpServers: {
              'polymer-atlas': {
                type: 'http',
                url: `${origin}/mcp/`,
                headers: { Authorization: 'Bearer ${POLYMER_ATLAS_TOKEN}' },
              },
            },
          },
          null,
          2,
        )}
      </Code>
      <div className="data-notice">
        <Info size={18} />
        <p>
          访问令牌仅保存在你的本地环境或客户端密钥配置中。浏览数据无需令牌；MCP
          调用与写入操作需要授权。
        </p>
      </div>
      <h3>02 / 发现与读取数据</h3>
      <p>
        使用 search_datasets 检索研究主题，再通过 get_dataset、list_files 查看详情，以
        get_download_url 获取真实文件下载地址。
      </p>
      <Code>{`search_datasets({"q": "${dataset?.name || '高分子'}"})\n${dataset ? `get_dataset({"identifier": "${dataset.slug}"})` : 'get_dataset({"identifier": "<数据集标识>"})'}`}</Code>
      <h3>03 / 上传本地研究文件</h3>
      <p>
        通过 begin_upload 创建上传会话，由客户端将本地文件字节通过 HTTP PATCH 分块发送到
        upload_url，每次携带 Upload-Offset 和授权头。用 get_upload_status
        查询偏移量后可继续上传。最后调用 complete_upload 校验文件，再使用 commit_version
        发布版本快照。
      </p>
      <Code>{`begin_upload({"upload": {"dataset_id": "${dataset?.id || '<数据集 ID>'}", "path": "results.csv", "size": 1024}})\nget_upload_status({"identifier": "<上传会话 ID>"})\ncomplete_upload({"identifier": "<上传会话 ID>"})\ncommit_version({"identifier": "${dataset?.slug || '<数据集标识>'}", "message": "新增实验数据"})`}</Code>
      <p className="muted">
        示例 size 为占位值，必须替换为本地文件的真实字节数。大文件通过 HTTP
        传输，不放入工具参数。平台不会读取客户端提供的任意服务器本地路径，也不执行主动采集。
      </p>
      <h3>可用工具</h3>
      <div className="tool-tags">
        {[
          'search_datasets',
          'get_dataset',
          'list_files',
          'create_dataset',
          'begin_upload',
          'get_upload_status',
          'complete_upload',
          'commit_version',
          'get_download_url',
        ].map((t) => (
          <code key={t}>{t}</code>
        ))}
      </div>
    </div>
  );
}
function Connect() {
  return (
    <>
      <header className="page-heading">
        <div className="eyebrow">CONNECT YOUR RESEARCH</div>
        <h1>MCP 接入</h1>
        <p>将课题组数据连接到你熟悉的研究工具。</p>
      </header>
      <McpDocs />
    </>
  );
}
function Storage() {
  const stats = useApi<Stats>('/api/stats');
  const health = useApi<{ status?: string; database?: unknown }>('/api/health');
  return (
    <>
      <header className="page-heading">
        <div className="eyebrow">PERSISTENT RESEARCH ARCHIVE</div>
        <h1>数据存储</h1>
        <p>在一个空间中查看课题组的归档规模与数据可用性。</p>
      </header>
      {stats.loading || stats.error ? (
        <State {...stats} />
      ) : (
        stats.data && (
          <>
            <div className="storage-metrics">
              {[
                {
                  label: '归档数据集',
                  value: stats.data.datasets.toLocaleString(),
                  icon: Database,
                },
                { label: '原始文件', value: stats.data.total_files.toLocaleString(), icon: Files },
                { label: '归档数据体量', value: bytes(stats.data.total_bytes), icon: HardDrive },
              ].map((s) => (
                <div className="panel" key={s.label}>
                  <s.icon size={22} />
                  <p>{s.label}</p>
                  <strong>{s.value}</strong>
                </div>
              ))}
            </div>
            <div className="storage-grid">
              <section className="panel">
                <h2>研究领域分布</h2>
                {stats.data.categories.length ? (
                  stats.data.categories.map((c) => (
                    <div className="category-bar" key={c.name}>
                      <div>
                        <span>{c.name}</span>
                        <strong>{c.count} 个数据集</strong>
                      </div>
                      <div className="bar-track">
                        <span
                          style={{
                            width: `${stats.data!.datasets ? (c.count / stats.data!.datasets) * 100 : 0}%`,
                          }}
                        />
                      </div>
                    </div>
                  ))
                ) : (
                  <p className="muted">暂无已归档数据集</p>
                )}
              </section>
              <section className="panel">
                <h2>数据可用性</h2>
                <dl className="availability">
                  {Object.entries(statusLabels).map(([key, label]) => (
                    <React.Fragment key={key}>
                      <dt>
                        <span className={`status-dot ${key}`} />
                        {label}
                      </dt>
                      <dd>{stats.data?.status_counts[key] || 0}</dd>
                    </React.Fragment>
                  ))}
                </dl>
                <div className="data-notice">
                  <HardDrive size={18} />
                  <p>这里统计已登记文件的逻辑体量，不代表磁盘容量或剩余空间。</p>
                </div>
              </section>
            </div>
          </>
        )
      )}
      <div className="storage-bottom">
        <span>
          <span
            className={`status-dot ${health.error ? 'partial' : health.loading ? 'metadata_only' : 'available'}`}
          />
          服务连接：{health.loading ? '正在检查' : health.error ? '暂不可用' : 'API 已响应'}
        </span>
        <Link to="/dataset">
          浏览归档数据 <ArrowRight size={15} />
        </Link>
      </div>
    </>
  );
}

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </React.StrictMode>,
);
