import { useEffect, useState } from 'react';
export interface Dataset {
  id: string;
  slug: string;
  name: string;
  subtitle: string;
  description: string;
  overview_markdown: string;
  category: string;
  tags: string[];
  status: 'available' | 'partial' | 'metadata_only';
  source_url: string;
  license: string;
  owner: string;
  version: string;
  created_at: string;
  updated_at: string;
  file_count: number;
  total_bytes: number;
  featured: boolean;
  source_path: string;
  metadata: Record<string, unknown>;
}
export interface DataFile {
  id: string;
  path: string;
  size: number;
  sha256: string | null;
  media_type: string;
  modified_at: string;
}
export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}
export interface Stats {
  datasets: number;
  total_files: number;
  total_bytes: number;
  categories: { name: string; count: number }[];
  status_counts: Record<string, number>;
}
export interface Version {
  version: string;
  created_at: string;
  file_count: number;
  total_bytes: number;
  message: string;
}
export interface Preview {
  kind: 'text' | 'table' | 'unsupported';
  content?: string;
  columns?: string[];
  rows?: unknown[][];
  truncated: boolean;
}
export async function request<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, { signal, headers: { Accept: 'application/json' } });
  if (!response.ok) {
    let message = `请求失败 (${response.status})`;
    try {
      const body = await response.json();
      if (typeof body.detail === 'string') message = body.detail;
    } catch {
      /* non-JSON error */
    }
    throw new Error(message);
  }
  return response.json();
}
export function useApi<T>(path: string | null) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setData(undefined);
    setError('');
    if (!path) {
      setLoading(false);
      return;
    }
    setLoading(true);
    request<T>(path, controller.signal)
      .then(setData)
      .catch((e) => {
        if (e.name !== 'AbortError') setError(e.message);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [path, attempt]);
  return { data, error, loading, retry: () => setAttempt((n) => n + 1) };
}
export function bytes(value: number) {
  if (!value) return '0 B';
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
  const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), 4);
  return `${(value / 1024 ** index).toLocaleString('en-US', { maximumFractionDigits: index ? 1 : 0 })} ${units[index]}`;
}
export function date(value: string) {
  if (!value) return '—';
  const d = new Date(value);
  return Number.isNaN(d.getTime())
    ? '—'
    : d.toLocaleDateString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' });
}
export const statusLabels = {
  available: '文件可用',
  partial: '部分文件',
  metadata_only: '仅元信息',
};
export const datasetUrl = (d: Dataset) => `/dataset/${encodeURIComponent(d.slug || d.id)}`;
