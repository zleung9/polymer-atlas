import { useEffect, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  ArrowLeft,
  BookOpen,
  ChartColumn,
  ChevronRight,
  Download,
  ExternalLink,
  FileText,
  Folder,
  GitBranch,
  History,
  LockKeyhole,
  UploadCloud,
} from 'lucide-react';
import {
  bytes,
  datasetUrl,
  date,
  statusLabels,
  useApi,
  type Dataset,
  type DataFile,
  type Page,
  type Preview,
  type Version,
} from './api';
import { esc, Modal, Pagination, SearchField, State, webUrl } from './shared';
import { useSession } from './Account';
import RevisionDiff from './RevisionDiff';
import Studio from './Studio';
import Upload from './Upload';

const tabs = [
  { id: 'overview', title: 'Data Card', icon: BookOpen },
  { id: 'studio', title: 'Data Studio', icon: ChartColumn },
  { id: 'files', title: '文件', icon: Folder },
  { id: 'versions', title: '版本记录', icon: History },
];
export default function Detail() {
  const { slug = '' } = useParams();
  const [params, setParams] = useSearchParams();
  const { user, loading, login } = useSession();
  const [upload, setUpload] = useState(false);
  const revision = params.get('revision') || 'latest';
  const tab = params.get('tab') || 'overview';
  const card = useApi<Dataset>(`/api/v1/datasets/${esc(slug)}/card?revision=${esc(revision)}`);
  const versions = useApi<{ items: Version[] }>(`/api/datasets/${esc(slug)}/versions`);
  const d = card.data;
  const list = versions.data?.items || [];
  if (!d)
    return (
      <>
        <Link className="back" to="/dataset">
          <ArrowLeft size={15} />
          返回数据目录
        </Link>
        <State {...card} />
        {revision !== 'latest' && (
          <button className="btn" onClick={() => setParams({})}>
            返回最新版本
          </button>
        )}
      </>
    );
  const isLatest = revision === 'latest' || d.version === list[0]?.version;
  function select(version: string, nextTab = tab) {
    setParams({ revision: version, tab: nextTab });
  }
  return (
    <div className="stack detail">
      <div className="line">
        <Link className="back" to="/dataset">
          <ArrowLeft size={15} />
          数据目录
        </Link>
        <div className="actions">
          <div className="version-select">
            <GitBranch size={15} />
            <select
              aria-label="选择数据版本"
              value={revision}
              onChange={(e) => select(e.target.value)}
            >
              <option value="latest">最新版 · {list[0]?.version || d.version}</option>
              {list.map((v) => (
                <option key={v.version} value={v.version}>
                  版本 {v.version}
                </option>
              ))}
            </select>
          </div>
          {isLatest && !loading && (!user || user.scopes.includes('write')) && (
            <button className="btn primary" onClick={() => (user ? setUpload(true) : login())}>
              <UploadCloud size={16} />
              上传批次
            </button>
          )}
        </div>
      </div>
      <header className="stack detail-heading">
        <span className="dim">
          {d.owner || 'Polymer Atlas'} / {d.slug}
        </span>
        <h1>{d.name}</h1>
        <p>{d.subtitle || d.description}</p>
        <div className="facts">
          <span className={`status ${d.status}`}>{statusLabels[d.status]}</span>
          <span>{d.file_count.toLocaleString()} 个文件</span>
          <span>{bytes(d.total_bytes)}</span>
          <span>版本 {d.version}</span>
          <span>
            更新于 {date(list.find((v) => v.version === d.version)?.created_at || d.updated_at)}
          </span>
        </div>
      </header>
      <div className="atlas-tabs">
        {tabs.map((t) => (
          <button
            key={t.id}
            className={tab === t.id ? 'current' : ''}
            onClick={() => select(revision, t.id)}
          >
            <t.icon size={16} />
            {t.title}
          </button>
        ))}
      </div>
      <div key={`${d.id}-${d.version}-${tab}`} className="detail-content">
        {tab === 'studio' ? (
          <section className="panel studio-wrap">
            {loading ? (
              <State loading />
            ) : user ? (
              <Studio datasetId={d.id} revision={d.version} key={user.email} />
            ) : (
              <GuestPreview dataset={d} />
            )}
          </section>
        ) : tab === 'files' ? (
          <FileBrowser dataset={d} />
        ) : tab === 'versions' ? (
          <div className="panel stack">
            <h2>版本记录</h2>
            {list.length > 1 && <RevisionDiff slug={slug} versions={list} />}
            {versions.loading || versions.error ? (
              <State {...versions} />
            ) : list.length ? (
              list.map((v) => (
                <article key={v.version} className="version-entry line">
                  <div>
                    <strong>版本 {v.version}</strong> · {date(v.created_at)}
                    <p>{v.message || '版本快照'}</p>
                    <p className="dim">
                      {v.file_count.toLocaleString()} 个文件 · {bytes(v.total_bytes)}
                    </p>
                  </div>
                  <button className="btn" onClick={() => select(v.version, 'overview')}>
                    查看此版本
                  </button>
                </article>
              ))
            ) : (
              <State empty="还没有已发布的版本" />
            )}
          </div>
        ) : tab === 'mcp' ? (
          <a className="btn" href="/guide">
            查看本地客户端接入文档 <ExternalLink size={15} />
          </a>
        ) : (
          <Card dataset={d} />
        )}
      </div>
      {upload && (
        <Upload
          dataset={d}
          close={() => setUpload(false)}
          published={(v) => {
            setUpload(false);
            select(v, 'files');
            versions.retry();
            card.retry();
          }}
        />
      )}
    </div>
  );
}
function GuestPreview({ dataset: d }: { dataset: Dataset }) {
  const { login } = useSession();
  const root = `/api/v1/datasets/${esc(d.id)}/snapshot?revision=${esc(d.version)}&page_size=30&q=.`;
  const csv = useApi<Snapshot>(root + 'csv');
  const first = csv.data?.items.find((f) => /\.csv$/i.test(f.path));
  const tsv = useApi<Snapshot>(csv.data && !first ? root + 'tsv' : null);
  const file = first || tsv.data?.items.find((f) => /\.tsv$/i.test(f.path));
  const preview = useApi<Preview>(file ? `/api/files/${esc(file.id)}/preview` : null);
  const state = [csv, tsv, preview].find((r) => r.loading || r.error);
  const { columns, rows } = preview.data || {};
  return (
    <div className="stack">
      <div className="line">
        <div>
          <h2>样本预览</h2>
          <p className="dim">访客最多可查看 10 行。登录后可选子集、执行查询和导出结果。</p>
        </div>
        <button className="btn primary" onClick={login}>
          <LockKeyhole size={15} />
          登录工作台
        </button>
      </div>
      {state ? (
        <State {...state} />
      ) : file && columns && rows?.length ? (
        <>
          <p className="dim">
            {file.path} · 前 {Math.min(rows.length, 10)} 行
          </p>
          <div className="file-preview" tabIndex={0} role="region" aria-label="公开样本预览">
            <table>
              <thead>
                <tr>
                  {columns.map((c, i) => (
                    <th key={i}>{c}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.slice(0, 10).map((row, i) => (
                  <tr key={i}>
                    {row.map((cell, j) => (
                      <td key={j}>{String(cell ?? '')}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ) : (
        <State empty="当前版本暂无可公开预览的表格。可在文件页查看资料清单。" />
      )}
    </div>
  );
}
function Card({ dataset: d }: { dataset: Dataset }) {
  const related = useApi<Page<Dataset>>(`/api/datasets?category=${esc(d.category)}&page_size=5`);
  return (
    <div className="columns">
      <article className="panel markdown">
        <ReactMarkdown
          remarkPlugins={[remarkGfm]}
          components={{
            img: ({ alt }) => <span>{alt || '附图'}</span>,
            a: ({ children, href }) => (
              <a href={webUrl(href || '')} target="_blank" rel="noreferrer">
                {children}
              </a>
            ),
          }}
        >
          {d.overview_markdown || d.description || '尚未提供详细说明。'}
        </ReactMarkdown>
      </article>
      <aside className="stack">
        <section className="panel stack">
          <h3>数据集信息</h3>
          <dl className="meta">
            <dt>维护方</dt>
            <dd>{d.owner || '待补充'}</dd>
            <dt>创建时间</dt>
            <dd>{date(d.created_at)}</dd>
            <dt>许可证</dt>
            <dd>{d.license || '待补充'}</dd>
          </dl>
          <div className="tags">
            <Link to={`/dataset?category=${esc(d.category)}`}>{d.category}</Link>
            {d.tags.map((t) => (
              <Link to={`/dataset?tag=${esc(t)}`} key={t}>
                {t}
              </Link>
            ))}
          </div>
          {webUrl(d.source_url) && (
            <a className="text-btn" href={d.source_url} target="_blank" rel="noreferrer">
              访问原始来源 <ExternalLink size={14} />
            </a>
          )}
          {d.metadata && Object.keys(d.metadata).length > 0 && (
            <details>
              <summary>结构化元数据</summary>
              <pre className="metadata-json">{JSON.stringify(d.metadata, null, 2)}</pre>
            </details>
          )}
          <span className="dim">
            <LockKeyhole size={13} /> 数据卡只读，通过接口维护。
          </span>
        </section>
        {related.data?.items.some((r) => r.id !== d.id) && (
          <section className="panel stack">
            <h3>同领域数据集</h3>
            {related.data.items
              .filter((r) => r.id !== d.id)
              .slice(0, 3)
              .map((r) => (
                <Link key={r.id} className="side-link" to={datasetUrl(r)}>
                  {r.name} <ChevronRight size={14} />
                </Link>
              ))}
          </section>
        )}
      </aside>
    </div>
  );
}
type Snapshot = Page<DataFile> & { folders: string[]; revision: string };
function FileBrowser({ dataset: d }: { dataset: Dataset }) {
  const [params, setParams] = useSearchParams();
  const target = params.get('file') || '';
  const row = Number(params.get('row')) || 0;
  const [search, setSearch] = useState('');
  const [q, setQ] = useState('');
  const [page, setPage] = useState(1);
  const [dir, setDir] = useState('');
  const [preview, setPreview] = useState<DataFile>();
  const root = `/api/v1/datasets/${esc(d.id)}/snapshot?revision=${esc(d.version)}`;
  const fromLink = useApi<Snapshot>(target ? `${root}&file_id=${esc(target)}` : null);
  useEffect(() => {
    const file = fromLink.data?.items[0];
    if (file) {
      setPreview(file);
      setDir(file.path.slice(0, file.path.lastIndexOf('/') + 1));
    }
  }, [fromLink.data]);
  useEffect(() => {
    const timer = setTimeout(() => {
      setQ(search.trim());
      setPage(1);
    }, 250);
    return () => clearTimeout(timer);
  }, [search]);
  const files = useApi<Snapshot>(
    `${root}&page=${page}&page_size=30&${q ? 'q=' + esc(q) : 'directory=' + esc(dir)}`,
  );
  const dirs = dir.split('/').filter(Boolean);
  const items = files.data;
  function open(path: string) {
    setDir(path);
    setSearch('');
    setQ('');
    setPage(1);
  }
  return (
    <section className="panel stack">
      <div className="line file-top">
        <h2>文件目录</h2>
        <SearchField value={search} set={setSearch} placeholder="在此版本中搜索文件或路径" />
      </div>
      <div className="crumbs">
        <button onClick={() => open('')}>根目录</button>
        {q ? (
          <span>全部搜索结果</span>
        ) : (
          dirs.map((part, i) => (
            <button key={i} onClick={() => open(dirs.slice(0, i + 1).join('/') + '/')}>
              <ChevronRight size={14} />
              {part}
            </button>
          ))
        )}
      </div>
      {target && (fromLink.error || fromLink.data?.total === 0) && (
        <p className="error">{fromLink.error || '此版本未包含指定文件。'}</p>
      )}
      {files.error || files.loading ? (
        <State {...files} />
      ) : items && (items.items.length || items.folders.length) ? (
        <>
          <div className="file-list">
            {page === 1 &&
              items.folders.map((name) => (
                <button key={name} className="file-line dir" onClick={() => open(dir + name + '/')}>
                  <Folder size={18} />
                  <span>{name}</span>
                  <ChevronRight size={16} />
                </button>
              ))}
            {items.items.map((file) => (
              <div className="file-line" key={file.id}>
                <button className="file-select" onClick={() => setPreview(file)}>
                  <FileText size={17} />
                  <span>{q ? file.path : file.path.slice(dir.length)}</span>
                </button>
                <span className="dim file-size">{bytes(file.size)}</span>
                <span className="dim file-date">{date(file.modified_at)}</span>
                <DownloadFile file={file} revision={d.version} />
              </div>
            ))}
          </div>
          <Pagination page={page} total={items.total} size={items.page_size} change={setPage} />
        </>
      ) : (
        <State empty={q ? '未找到匹配文件' : '此目录没有已发布文件'} />
      )}
      <p className="dim">
        点击文件名预览。完整文件需登录下载，每次传输均会记录。
        <a href="/guide" className="text-btn">
          批量下载指南
        </a>
      </p>
      {preview && (
        <FilePreview
          file={preview}
          row={row}
          revision={d.version}
          close={() => {
            setPreview(undefined);
            if (target) setParams({ tab: 'files', revision: d.version }, { replace: true });
          }}
        />
      )}
    </section>
  );
}
function DownloadFile({ file, revision }: { file: DataFile; revision: string }) {
  const { user, login, loading } = useSession();
  return user ? (
    <a
      className="text-btn download-file"
      href={`/api/v1/files/${esc(file.id)}/download?revision=${esc(revision)}`}
      aria-label={`下载 ${file.path}`}
    >
      <Download size={15} />
      下载
    </a>
  ) : (
    <button className="text-btn download-file" onClick={login} disabled={loading}>
      <LockKeyhole size={14} />
      登录下载
    </button>
  );
}
function FilePreview({
  file,
  row,
  revision,
  close,
}: {
  file: DataFile;
  row: number;
  revision: string;
  close: () => void;
}) {
  const preview = useApi<Preview>(`/api/files/${esc(file.id)}/preview`);
  const data = preview.data;
  return (
    <Modal title="文件预览" wide close={close}>
      <div className="stack">
        <div className="line">
          <strong>{file.path}</strong>
          <DownloadFile file={file} revision={revision} />
        </div>
        <span className="dim">
          {bytes(file.size)} · {file.media_type}
          {row > 0 && ` · 来源记录第 ${row} 行`}
          {data?.truncated && ' · 仅展示部分内容'}
        </span>
        {preview.loading || preview.error ? (
          <State {...preview} />
        ) : data?.kind === 'text' ? (
          <pre className="file-preview">{data.content}</pre>
        ) : data?.kind === 'table' ? (
          <div className="file-preview">
            <table>
              <thead>
                <tr>
                  {data.columns?.map((v, i) => (
                    <th key={i}>{v}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.rows?.map((r, i) => (
                  <tr className={row === i + 1 ? 'match-row' : ''} key={i}>
                    {r.map((v, j) => (
                      <td key={j}>{typeof v === 'object' ? JSON.stringify(v) : String(v ?? '')}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <State empty="该格式暂不支持文本预览，可在 Data Studio 中查找对应子集。" />
        )}
        {file.sha256 && <code className="dim">SHA-256 · {file.sha256}</code>}
      </div>
    </Modal>
  );
}
