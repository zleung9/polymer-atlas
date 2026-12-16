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
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}
export async function apiCall<T>(
  path: string,
  method = 'GET',
  body?: unknown,
  signal?: AbortSignal,
  extra?: Record<string, string>,
): Promise<T> {
  const raw = body instanceof Blob;
  const response = await fetch(path, {
    signal,
    method,
    credentials: 'same-origin',
    mode: 'same-origin',
    headers: {
      Accept: 'application/json',
      ...(method === 'GET' ? {} : { 'X-Atlas-CSRF': '1' }),
      ...(body === undefined
        ? {}
        : { 'Content-Type': raw ? 'application/octet-stream' : 'application/json' }),
      ...extra,
    },
    body: raw ? body : JSON.stringify(body),
  });
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith('/api/v1/auth/')) {
      window.dispatchEvent(new Event('atlas-session-expired'));
    }
    let message = `请求失败 (${response.status})`;
    try {
      const body = await response.json();
      if (typeof body.detail === 'string') message = body.detail;
      if (Array.isArray(body.detail))
        message = body.detail.map((item: { msg: string }) => item.msg).join(' · ');
    } catch {
      /* non-JSON error */
    }
    throw new ApiError(response.status, message);
  }
  if (response.status === 204) return undefined as T;
  return response.json();
}
export function request<T>(path: string, signal?: AbortSignal) {
  return apiCall<T>(path, 'GET', undefined, signal);
}
export function useApi<T>(path: string | null) {
  const [result, setResult] = useState<{
    path: string;
    data?: T;
    error?: string;
    status?: number;
    attempt: number;
  }>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    if (!path) return;
    request<T>(path, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setResult({ path, attempt, data });
      })
      .catch((e) => {
        if (!controller.signal.aborted)
          setResult({ path, attempt, error: e.message, status: e.status });
      });
    return () => controller.abort();
  }, [path, attempt]);
  const active = result?.path === path && result.attempt === attempt ? result : undefined;
  return {
    data: active?.data,
    error: active?.error || '',
    status: active?.status,
    loading: !!path && !active,
    retry: () => setAttempt((n) => n + 1),
  };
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
