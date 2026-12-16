import { useEffect, useRef, useState } from 'react';
import { CheckCircle2, FolderPlus, UploadCloud } from 'lucide-react';
import { apiCall, bytes, type Dataset } from './api';
import { esc, Modal } from './shared';

type Batch = {
  id: string;
  state: 'draft' | 'rejected' | 'ready' | 'published';
  version: string | null;
  passed: boolean;
  errors: { path: string; message: string; code: string; field?: string; row?: number }[];
};
type Part = { id: string; offset: number };
const key = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (n) =>
    n.toString(16).padStart(2, '0'),
  ).join('');
function hashFile(file: File, report: (progress: number) => void, signal: AbortSignal) {
  return new Promise<string>((resolve, reject) => {
    signal.throwIfAborted();
    const worker = new Worker(new URL('./hash.worker.ts', import.meta.url), { type: 'module' });
    function stop() {
      worker.terminate();
      signal.removeEventListener('abort', cancel);
    }
    function cancel() {
      stop();
      reject(signal.reason);
    }
    function fail() {
      stop();
      reject(new Error(`无法校验文件 ${file.name}，请重新选择。`));
    }
    worker.onmessage = ({ data }) => {
      if (data.digest) {
        stop();
        resolve(data.digest);
      } else if (data.error) fail();
      else report(data.progress);
    };
    worker.onerror = fail;
    signal.addEventListener('abort', cancel, { once: true });
    worker.postMessage(file);
  });
}
const sourcePath = (file: File) => file.webkitRelativePath || file.name;
export default function Upload({
  dataset,
  close,
  published,
}: {
  dataset: Dataset;
  close: () => void;
  published: (revision: string) => void;
}) {
  const [files, setFiles] = useState<File[]>([]);
  const [folder, setFolder] = useState('');
  const [subset, setSubset] = useState('default');
  const [kind, setKind] = useState('auto');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(0);
  const [phase, setPhase] = useState('');
  const [error, setError] = useState('');
  const [batch, setBatch] = useState<Batch>();
  const [session, setSession] = useState(key);
  const pending = useRef<AbortController | null>(null);
  const total = files.reduce((n, f) => n + f.size, 0);
  const ready = batch?.state === 'ready' && batch.passed;
  const prefix = folder.trim().replace(/\/+$/, '');
  const pathOf = (file: File) => (prefix ? prefix + '/' : '') + sourcePath(file);
  useEffect(() => () => pending.current?.abort(), []);
  function reset() {
    setSession(key());
    setBatch(undefined);
    setError('');
    setProgress(0);
    setPhase('');
  }
  async function upload() {
    if (busy) return;
    const controller = new AbortController();
    pending.current = controller;
    const signal = controller.signal;
    setBusy(true);
    setError('');
    setProgress(0);
    setPhase('创建上传批次…');
    try {
      if (new Set(files.map(pathOf)).size !== files.length)
        throw new Error('存在重复路径，请重新选择文件。');
      const b = await apiCall<Batch>(
        `/api/v1/datasets/${esc(dataset.id)}/batches`,
        'POST',
        { base_version: dataset.version, idempotency_key: session },
        signal,
      );
      setBatch(b);
      if (b.state === 'published' && b.version) return published(b.version);
      if (b.state === 'ready') return;
      const base = `/api/v1/batches/${esc(b.id)}`;
      let done = 0;
      for (const [i, file] of files.entries()) {
        const label = `${i + 1}/${files.length} · ${file.name}`;
        setPhase(`计算摘要 ${label}`);
        const sha256 = await hashFile(file, (n) => setProgress(done * 2 + n), signal);
        setPhase(`上传 ${label}`);
        let piece = await apiCall<Part>(
          `${base}/files`,
          'POST',
          { path: pathOf(file), size: file.size, sha256, subset: subset.trim(), kind },
          signal,
        );
        setProgress(done * 2 + file.size + piece.offset);
        while (piece.offset < file.size) {
          const data = file.slice(piece.offset, piece.offset + 8 * 1024 * 1024);
          const next = await apiCall<Part>(
            `${base}/files/${esc(piece.id)}`,
            'PATCH',
            data,
            signal,
            { 'Upload-Offset': String(piece.offset) },
          );
          if (next.offset !== piece.offset + data.size) throw new Error('上传进度不一致，请重试。');
          piece = next;
          setProgress(done * 2 + file.size + piece.offset);
        }
        done += file.size;
      }
      setPhase('服务器正在核验文件与记录…');
      setBatch(await apiCall<Batch>(`${base}/validate`, 'POST', undefined, signal));
    } catch (e) {
      setError(signal.aborted ? '已暂停。保留当前选择可从中断处重试。' : (e as Error).message);
    } finally {
      pending.current = null;
      setBusy(false);
      setPhase('');
    }
  }
  async function publish() {
    if (!batch || !ready || busy) return;
    setBusy(true);
    setError('');
    setPhase('正在发布…');
    try {
      const b = await apiCall<Batch>(`/api/v1/batches/${esc(batch.id)}/publish`, 'POST', {
        message: message.trim(),
      });
      if (b.state !== 'published' || !b.version) throw new Error('未收到发布确认，请重试。');
      published(b.version);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
      setPhase('');
    }
  }
  return (
    <Modal title="上传增量批次" close={close} locked={busy} wide>
      <div className="stack">
        <p>
          {dataset.name} · 基于版本 {dataset.version} 追加文件。全部校验通过后，再确认发布。
        </p>
        <fieldset className="stack upload-options" disabled={busy || ready}>
          <div className="chips">
            <label className="btn">
              <UploadCloud size={16} />
              选择多个文件
              <input
                type="file"
                multiple
                onChange={(e) => {
                  setFiles(Array.from(e.target.files || []));
                  e.target.value = '';
                  reset();
                }}
              />
            </label>
            <label className="btn">
              <FolderPlus size={16} />
              选择文件夹
              <input
                type="file"
                multiple
                {...{ webkitdirectory: '' }}
                onChange={(e) => {
                  setFiles(Array.from(e.target.files || []));
                  e.target.value = '';
                  reset();
                }}
              />
            </label>
          </div>
          <div className="upload-grid">
            <label>
              目标目录（可选）
              <input
                className="field"
                placeholder="runs/001"
                value={folder}
                onChange={(e) => {
                  setFolder(e.target.value);
                  reset();
                }}
              />
            </label>
            <label>
              子集
              <input
                className="field"
                maxLength={128}
                value={subset}
                onChange={(e) => {
                  setSubset(e.target.value);
                  reset();
                }}
              />
            </label>
            <label>
              文件类型
              <select
                value={kind}
                onChange={(e) => {
                  setKind(e.target.value);
                  reset();
                }}
              >
                <option value="auto">自动识别</option>
                <option value="table">表格</option>
                <option value="trajectory">轨迹</option>
                <option value="dft">计算构型</option>
                <option value="attachment">附件</option>
              </select>
            </label>
          </div>
        </fieldset>
        {files.length > 0 && (
          <details className="upload-files">
            <summary>
              {files.length} 个文件 · {bytes(total)} · 查看清单
            </summary>
            {files.map((file, i) => (
              <p className="line" key={i}>
                <span>{pathOf(file)}</span>
                <span>{bytes(file.size)}</span>
              </p>
            ))}
          </details>
        )}
        {phase && (
          <div role="status">
            {phase}
            <progress value={progress} max={total * 2 || 1} />
          </div>
        )}
        {batch?.errors?.length ? (
          <div className="error" role="alert">
            <strong>校验失败，请修正后重新选择文件。</strong>
            {batch.errors.map((e, i) => (
              <p key={i}>
                {[e.path, e.row && `第 ${e.row} 行`, e.field, e.code, e.message]
                  .filter(Boolean)
                  .join(' · ')}
              </p>
            ))}
          </div>
        ) : null}
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        {ready ? (
          <>
            <p className="positive">
              <CheckCircle2 size={16} /> 整批校验通过，可发布新版本。
            </p>
            <input
              placeholder="版本说明（可选）"
              className="field"
              aria-label="版本说明"
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              disabled={busy}
            />
            <button className="btn primary" disabled={busy} onClick={publish}>
              确认发布新版本
            </button>
          </>
        ) : busy ? (
          <button className="btn" onClick={() => pending.current?.abort()}>
            暂停上传
          </button>
        ) : (
          <button
            className="btn primary"
            disabled={!files.length || !subset.trim()}
            onClick={upload}
          >
            {error ? '重试上传' : '上传并校验'}
          </button>
        )}
      </div>
    </Modal>
  );
}
