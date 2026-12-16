import { useEffect, useRef, type ReactNode } from 'react';
import { ChevronLeft, ChevronRight, Info, Loader2, Search, X } from 'lucide-react';
export function State({
  loading,
  error,
  retry,
  empty,
}: {
  loading?: boolean;
  error?: string;
  retry?: () => void;
  empty?: ReactNode;
}) {
  return (
    <div className={`atlas-state ${error ? 'error' : ''}`} role={error ? 'alert' : 'status'}>
      {loading ? (
        <>
          <Loader2 className="spin" size={21} />
          正在读取…
        </>
      ) : error ? (
        <>
          <Info size={21} />
          <p>{error}</p>
          {retry && (
            <button className="btn" onClick={retry}>
              重新加载
            </button>
          )}
        </>
      ) : (
        empty || '暂无数据'
      )}
    </div>
  );
}
export function Pagination({
  page,
  total,
  size,
  change,
}: {
  page: number;
  total: number;
  size: number;
  change: (page: number) => void;
}) {
  const last = Math.ceil(total / size);
  if (last <= 1 && page === 1) return null;
  return (
    <div className="pager">
      <span>共 {total.toLocaleString()} 条</span>
      <button
        className="btn"
        disabled={page <= 1}
        aria-label="上一页"
        onClick={() => change(page - 1)}
      >
        <ChevronLeft size={16} />
      </button>
      {page} / {last}
      <button
        className="btn"
        disabled={page >= last}
        aria-label="下一页"
        onClick={() => change(page + 1)}
      >
        <ChevronRight size={16} />
      </button>
    </div>
  );
}
export function Modal({
  title,
  children,
  close,
  wide = false,
  locked = false,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
  wide?: boolean;
  locked?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      className={`atlas-dialog ${wide ? 'wide' : ''}`}
      onCancel={(e) => {
        e.preventDefault();
        if (!locked) close();
      }}
    >
      <header className="line">
        <h2>{title}</h2>
        <button className="icon" disabled={locked} onClick={close} aria-label="关闭">
          <X size={20} />
        </button>
      </header>
      <div className="dialog-body">{children}</div>
    </dialog>
  );
}
export function SearchField({
  value,
  set,
  placeholder,
}: {
  value: string;
  set: (text: string) => void;
  placeholder: string;
}) {
  return (
    <div className="search-field">
      <Search size={17} />
      <input
        aria-label={placeholder}
        value={value}
        placeholder={placeholder}
        onChange={(e) => set(e.target.value)}
      />
      {value && (
        <button className="icon" aria-label="清空搜索" type="button" onClick={() => set('')}>
          <X size={15} />
        </button>
      )}
    </div>
  );
}
export const esc = encodeURIComponent;
export function pageNumber(param: string | null) {
  const n = Number(param);
  return Number.isSafeInteger(n) && n > 0 ? n : 1;
}
export function webUrl(value: string) {
  return /^https?:\/\//i.test(value) ? value : undefined;
}
