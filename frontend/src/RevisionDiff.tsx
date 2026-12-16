import { Link, useSearchParams } from 'react-router-dom';
import { ArrowRightLeft, ChevronDown, ChevronUp } from 'lucide-react';
import { bytes, useApi, type Page, type Version } from './api';
import { esc, pageNumber, Pagination, State } from './shared';
import './revision-diff.css';

type Comparison = Page<{
  change: 'added' | 'removed';
  id: string;
  path: string;
  size: number;
}> & {
  base: string;
  target: string;
  added: number;
  removed: number;
  bytes_delta: number;
  fields: { field: string; before: unknown; after: unknown }[];
};

const fieldNames: Record<string, string> = {
  slug: '数据集标识',
  name: '名称',
  subtitle: '副标题',
  description: '简介',
  overview_markdown: '详细说明',
  category: '分类',
  tags: '标签',
  source_url: '来源链接',
  source_path: '来源路径',
  license: '许可证',
  metadata: '结构化元数据',
  owner: '维护方',
  status: '状态',
  featured: '是否推荐',
};

function valueText(value: unknown) {
  if (typeof value === 'string' && value.trim()) return value;
  return JSON.stringify(value, null, 2);
}

export default function RevisionDiff({ slug, versions }: { slug: string; versions: Version[] }) {
  const [params, setParams] = useSearchParams();
  const numbers = versions.map((v) => v.version);
  const target = numbers.find((n) => n === params.get('target')) ?? numbers[0];
  const base =
    numbers.find((n) => n !== target && n === params.get('base')) ??
    (target === numbers[0] ? numbers[1] : numbers[0]);
  const expanded = params.has('diff_page');
  const page = pageNumber(params.get('diff_page'));
  const result = useApi<Comparison>(
    `/api/v1/datasets/${esc(slug)}/compare?base=${esc(base)}&target=${esc(target)}&page=${page}&page_size=25`,
  );
  const diff = result.data;

  function compare(from: string, to: string, nextPage = 1) {
    const next = new URLSearchParams(params);
    next.set('base', from);
    next.set('target', to);
    if (nextPage) next.set('diff_page', String(nextPage));
    else next.delete('diff_page');
    setParams(next, { replace: true });
  }

  function selector(isBase: boolean) {
    return (
      <select
        className="field"
        aria-label={isBase ? '基准版本' : '目标版本'}
        value={isBase ? base : target}
        onChange={(e) => (isBase ? compare(e.target.value, target) : compare(base, e.target.value))}
      >
        {numbers.map((n) => (
          <option key={n} value={n} disabled={n === (isBase ? target : base)}>
            {isBase ? '从' : '到'}版本 {n}
          </option>
        ))}
      </select>
    );
  }

  return (
    <section className="revision-diff stack" aria-label="版本对比">
      <div className="diff-bar">
        <h3>版本对比</h3>
        <div className="diff-selectors">
          {selector(true)}
          <button
            className="icon"
            aria-label="交换版本"
            title="交换版本"
            onClick={() => compare(target, base)}
          >
            <ArrowRightLeft size={16} />
          </button>
          {selector(false)}
        </div>
        {!diff ? (
          <State {...result} />
        ) : diff.total || diff.fields.length ? (
          <>
            <div className="facts" role="status">
              <span className="positive">新增 {diff.added.toLocaleString()} 个文件</span>
              <span className="danger">移除 {diff.removed.toLocaleString()} 个文件</span>
              <span>
                容量 {diff.bytes_delta > 0 ? '+' : diff.bytes_delta < 0 ? '−' : ''}
                {bytes(Math.abs(diff.bytes_delta))}
              </span>
              <span>修改 {diff.fields.length} 个字段</span>
            </div>
            <button
              className="text-btn"
              aria-expanded={expanded}
              onClick={() => compare(base, target, expanded ? 0 : 1)}
            >
              {expanded ? '收起差异' : '查看差异'}
              {expanded ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
            </button>
          </>
        ) : (
          <span className="dim" role="status">
            两个版本的数据卡和文件相同
          </span>
        )}
      </div>
      {expanded && diff && <Changes diff={diff} change={(p) => compare(base, target, p)} />}
    </section>
  );
}

function Changes({ diff, change }: { diff: Comparison; change: (page: number) => void }) {
  return (
    <>
      {diff.fields.map(({ field, before, after }) => (
        <section key={field}>
          <strong>{fieldNames[field] || field}</strong>
          <div className="diff-values">
            <div>
              <span className="dim">版本 {diff.base} · 变更前</span>
              <pre>{valueText(before)}</pre>
            </div>
            <div>
              <span className="dim">版本 {diff.target} · 变更后</span>
              <pre>{valueText(after)}</pre>
            </div>
          </div>
        </section>
      ))}
      {diff.total > 0 && (
        <section className="diff-files">
          <div className="line">
            <strong>文件变更</strong>
            <Pagination page={diff.page} total={diff.total} size={diff.page_size} change={change} />
          </div>
          {diff.items.map((item) => {
            const added = item.change === 'added';
            const revision = added ? diff.target : diff.base;
            return (
              <Link
                key={`${item.change}-${item.id}`}
                to={`?tab=files&revision=${esc(revision)}&file=${esc(item.id)}`}
                title={`在版本 ${revision} 中查看`}
              >
                <span className={added ? 'positive' : 'danger'}>{added ? '新增' : '移除'}</span>
                <span>{item.path}</span>
                <span className="dim">{bytes(item.size)}</span>
              </Link>
            );
          })}
        </section>
      )}
    </>
  );
}
