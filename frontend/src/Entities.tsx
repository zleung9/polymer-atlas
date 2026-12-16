import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { ArrowLeft, ArrowUpRight, FileText, Hexagon, LockKeyhole, Network } from 'lucide-react';
import { useSession } from './Account';
import { date, useApi, type Page } from './api';
import { esc, Pagination, State } from './shared';

interface Coverage {
  indexed_files: number;
  total_files: number;
  unmapped_files: number;
  indexed_at?: string;
}
interface Entity {
  id: string;
  name: string;
  aliases: string[];
  structure: string;
  match: string;
  ambiguous: boolean;
  record_count: number;
  dataset_count: number;
}
interface EntityDetails extends Entity {
  datasets: { id: string; slug: string; name: string; revision: string; record_count: number }[];
  coverage: Coverage;
}
interface Evidence {
  dataset_id: string;
  dataset_name: string;
  slug: string;
  file_id: string;
  path: string;
  revision: string;
  row_number: number;
  record_id: string;
  subset: string;
  kind: string;
  evidence: string;
  values: Record<string, unknown>;
}
export type SearchResults = Page<Entity> & { coverage: Coverage };
function CoverageInfo({ coverage: c }: { coverage?: Coverage }) {
  if (!c) return null;
  return (
    <p className="dim coverage">
      全库已索引 {c.indexed_files.toLocaleString()} / {c.total_files.toLocaleString()} 个文件，
      {c.unmapped_files.toLocaleString()} 个尚未映射。
      {c.indexed_at && ` 更新于 ${date(c.indexed_at)}。`}
    </p>
  );
}
const matchLabels: Record<string, string> = {
  name: '名称',
  alias: '别名',
  structure: '结构',
  prefix: '前缀',
  candidate: '相近名称',
};
export function EntityResults({
  result,
  page,
  change,
  compact,
}: {
  result: ReturnType<typeof useApi<SearchResults>>;
  page: number;
  change: (n: number) => void;
  compact: boolean;
}) {
  if (result.error || result.loading) return <State {...result} />;
  return (
    <div className="stack">
      <CoverageInfo coverage={result.data?.coverage} />
      {result.data?.items.length ? (
        <div className="entity-grid">
          {result.data.items.map((item) => (
            <Link key={item.id} className="entity-result panel" to={`/entity/${esc(item.id)}`}>
              <div className="line">
                <strong>
                  <Hexagon size={17} />
                  {item.name}
                </strong>
                <ArrowUpRight size={16} />
              </div>
              <p className="dim">
                {item.aliases.slice(0, 4).join(' · ') || item.structure || item.id}
              </p>
              <div className="facts">
                <span
                  className={item.ambiguous || item.match === 'candidate' ? 'warn' : 'positive'}
                >
                  {item.ambiguous ? '歧义候选' : matchLabels[item.match] || item.match}
                </span>
                <span>{item.dataset_count} 个数据集</span>
                <span>{item.record_count} 条记录</span>
              </div>
            </Link>
          ))}
        </div>
      ) : (
        <p className="dim">已建立索引的记录中暂无匹配。可尝试英文名称、别名或结构字符串。</p>
      )}
      {!compact && result.data && (
        <Pagination
          page={page}
          total={result.data.total}
          size={result.data.page_size}
          change={change}
        />
      )}
    </div>
  );
}
function Records({ id }: { id: string }) {
  const [filters, setFilters] = useState('');
  const [cursors, setCursors] = useState<string[]>(['']);
  const result = useApi<{ items: Evidence[]; next_cursor?: string; total: number }>(
    `/api/v1/entities/${esc(id)}/records?limit=20${filters}${cursors.at(-1) ? '&cursor=' + esc(cursors.at(-1)!) : ''}`,
  );
  return (
    <>
      <form
        className="filter-records"
        onSubmit={(e) => {
          e.preventDefault();
          const form = new FormData(e.currentTarget);
          setFilters(
            ['kind', 'property']
              .map((key) => {
                const v = String(form.get(key)).trim();
                return v ? `&${key}=${esc(v)}` : '';
              })
              .join(''),
          );
          setCursors(['']);
        }}
        onReset={() => {
          setFilters('');
          setCursors(['']);
        }}
      >
        <input className="field" placeholder="记录类型" name="kind" aria-label="记录类型" />
        <input className="field" placeholder="属性名，如 Tg" name="property" aria-label="属性名" />
        <button className="btn primary">筛选</button>
        <button className="btn" type="reset">
          清除
        </button>
      </form>
      {result.loading || result.error ? (
        <State {...result} />
      ) : result.data?.items.length ? (
        <>
          <p className="dim">
            共 {result.data.total.toLocaleString()} 条记录 · 不同样品的测量条件与单位请分别核对。
          </p>
          {result.data.items.map((r, i) => (
            <article className="record" key={`${r.dataset_id}-${r.record_id}-${i}`}>
              <div className="line">
                <h3>{r.dataset_name}</h3>
                <span className="dim">版本 {r.revision}</span>
              </div>
              <p className="dim">{[r.subset, r.kind, r.evidence].filter(Boolean).join(' · ')}</p>
              <dl className="values">
                {Object.entries(r.values || {}).map(([key, value]) => (
                  <div key={key}>
                    <dt>{key}</dt>
                    <dd>
                      {value == null
                        ? '—'
                        : typeof value === 'object'
                          ? JSON.stringify(value)
                          : String(value)}
                    </dd>
                  </div>
                ))}
              </dl>
              <Link
                className="text-btn source-file"
                to={`/dataset/${esc(r.slug || r.dataset_id)}?tab=files&revision=${esc(r.revision)}&file=${esc(r.file_id)}&row=${r.row_number}`}
              >
                <FileText size={15} />
                {r.path}
                {r.row_number > 0 && ` · 第 ${r.row_number} 行`} <ArrowUpRight size={14} />
              </Link>
            </article>
          ))}
          <div className="pager">
            <button
              className="btn"
              disabled={cursors.length === 1}
              onClick={() => setCursors(cursors.slice(0, -1))}
            >
              上一页
            </button>
            {cursors.length}
            <button
              className="btn"
              disabled={!result.data.next_cursor}
              onClick={() => setCursors([...cursors, result.data!.next_cursor!])}
            >
              下一页
            </button>
          </div>
        </>
      ) : (
        <State empty="没有符合筛选条件的记录" />
      )}
    </>
  );
}
export function EntityPage() {
  const { id = '' } = useParams();
  const result = useApi<EntityDetails>(`/api/v1/entities/${esc(id)}`);
  const item = result.data;
  const { user, login, loading } = useSession();
  if (!item) return <State {...result} />;
  return (
    <div className="stack">
      <Link className="back" to={`/dataset?scope=entities&q=${esc(item.name)}`}>
        <ArrowLeft size={15} />
        对象检索
      </Link>
      <header className="stack">
        <div className="facts">
          <Network size={17} />
          聚合物对象 · {item.dataset_count} 个数据集 · {item.record_count} 条记录
        </div>
        <h1>{item.name}</h1>
        {item.aliases.length > 0 && (
          <div className="tags">
            {item.aliases.map((a) => (
              <span key={a}>{a}</span>
            ))}
          </div>
        )}
        {item.structure && <code className="structure">{item.structure}</code>}
        <CoverageInfo coverage={item.coverage} />
      </header>
      <div className="columns">
        <section className="panel stack">
          <h2>跨库记录</h2>
          {user ? (
            <Records key={id} id={id} />
          ) : loading ? (
            <State loading />
          ) : (
            <State
              empty={
                <>
                  <LockKeyhole size={21} />
                  登录后查看原始记录、属性及样品来源。
                  <button className="btn primary" onClick={login}>
                    邮箱登录
                  </button>
                </>
              }
            />
          )}
        </section>
        <aside className="panel stack">
          <h3>来源数据集</h3>
          {item.datasets.map((d) => (
            <Link
              className="side-link"
              to={`/dataset/${esc(d.slug || d.id)}?revision=${esc(d.revision)}`}
              key={`${d.id}-${d.revision}`}
            >
              <strong>
                {d.name} <ArrowUpRight size={14} />
              </strong>
              <p className="dim">
                版本 {d.revision} · {d.record_count} 条记录
              </p>
            </Link>
          ))}
        </aside>
      </div>
    </div>
  );
}
