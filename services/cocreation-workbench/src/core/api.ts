import type { Data } from './types.ts';

declare global {
  interface Window {
    init?: {
      csrfNonce?: string;
      userId?: number;
      userName?: string;
      product?: Data;
    };
    katex?: {
      renderToString: (tex: string, options?: Data) => string;
    };
    AISecEduUI?: {
      applyAppearance: (mode: string, palette: string, persist: boolean) => void;
      persistAccountPreferences: (preferences: Data) => Promise<any>;
    };
  }
}

export class ApiError extends Error {
  status: number;
  code?: string;
  retryAfterSec?: number;

  constructor(
    message: string,
    status: number,
    code?: string,
    retryAfterSec?: number,
  ) {
    super(message);
    this.status = status;
    this.code = code;
    this.retryAfterSec = retryAfterSec;
  }
}

export const key = () =>
  globalThis.crypto?.randomUUID?.() ||
  `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}`;

export const id = encodeURIComponent;

export function safeLink(value: unknown): string | undefined {
  if (typeof value !== 'string' || !value.trim()) return;
  try {
    const url = new URL(value, window.location.origin);
    if (!['http:', 'https:'].includes(url.protocol)) return;
    return url.href;
  } catch {
    return;
  }
}

export function getCsrfNonce(): string | undefined {
  return typeof window !== 'undefined' ? window.init?.csrfNonce : undefined;
}

export async function request<T = Data>(
  path: string,
  options: { method?: string; body?: any; key?: string; signal?: AbortSignal; timeoutMs?: number } = {},
): Promise<T> {
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (options.signal?.aborted) controller.abort();
  options.signal?.addEventListener('abort', abort, { once: true });
  const timeout = setTimeout(abort, options.timeoutMs ?? 35000);
  const form = options.body instanceof FormData;
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (!form) headers['Content-Type'] = 'application/json';
  const csrf = getCsrfNonce();
  if (csrf) {
    headers['CSRF-Token'] = csrf;
    if (form) options.body.set('nonce', csrf);
  }
  if (options.key) headers['Idempotency-Key'] = options.key;
  try {
    const response = await fetch(`/pwncollege_api/v1${path}`, {
      credentials: 'same-origin',
      method: options.method || 'GET',
      headers,
      body:
        options.body === undefined ? undefined : form ? options.body : JSON.stringify(options.body),
      signal: controller.signal,
    });
    const retryAfterHeader = response.headers.get('Retry-After');
    const retryAfterSec = retryAfterHeader ? Number(retryAfterHeader) || undefined : undefined;
    let payload: Data;
    try {
      payload = await response.json();
    } catch {
      throw new ApiError(
        response.status === 413
          ? '文件超过上传限制，请拆分后重试。'
          : '服务返回了无法识别的响应，请稍后重试。',
        response.status,
        undefined,
        retryAfterSec,
      );
    }
    if (!response.ok || payload.success === false) {
      const reason = typeof payload.error === 'object' ? payload.error?.message : payload.error;
      throw new ApiError(
        reason ||
          payload.message ||
          (Array.isArray(payload.errors) && typeof payload.errors[0] === 'string' ? payload.errors[0] : '') ||
          (response.status === 401 ? '登录已失效，请重新登录。' : '操作未完成，请稍后重试。'),
        response.status,
        payload.errorCode || payload.error?.code,
        retryAfterSec,
      );
    }
    return (payload.data ?? payload) as T;
  } finally {
    clearTimeout(timeout);
    options.signal?.removeEventListener('abort', abort);
  }
}

export const api = <T = Data>(path: string, options?: Parameters<typeof request>[1]) =>
  request<T>('/teaching' + path, options);

export function uploadWithProgress<T = Data>(
  path: string,
  formData: FormData,
  onProgress?: (percent: number) => void,
): { promise: Promise<T>; abort: () => void } {
  const xhr = new XMLHttpRequest();
  const csrf = getCsrfNonce();
  if (csrf) {
    formData.set('nonce', csrf);
  }
  const promise = new Promise<T>((resolve, reject) => {
    xhr.open('POST', `/pwncollege_api/v1/teaching${path}`, true);
    xhr.withCredentials = true;
    xhr.setRequestHeader('Accept', 'application/json');
    if (csrf) xhr.setRequestHeader('CSRF-Token', csrf);
    xhr.setRequestHeader('Idempotency-Key', key());
    if (xhr.upload && onProgress) {
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable && event.total > 0) {
          onProgress(Math.min(99, Math.round((event.loaded / event.total) * 100)));
        }
      };
    }
    xhr.onload = () => {
      let payload: Data = {};
      try {
        payload = JSON.parse(xhr.responseText || '{}');
      } catch {
        reject(
          new ApiError(
            xhr.status === 413 ? '文件超过上传限制，请拆分后重试。' : '上传响应解析失败，请稍后重试。',
            xhr.status,
          ),
        );
        return;
      }
      if (xhr.status < 200 || xhr.status >= 300 || payload.success === false) {
        const reason = typeof payload.error === 'object' ? payload.error?.message : payload.error;
        reject(
          new ApiError(
            reason || payload.message || '上传未完成，请稍后重试。',
            xhr.status,
            payload.errorCode || payload.error?.code,
          ),
        );
        return;
      }
      onProgress?.(100);
      resolve((payload.data ?? payload) as T);
    };
    xhr.onerror = () => reject(new ApiError('网络连接中断，文件上传未完成。', 0));
    xhr.onabort = () => reject(new ApiError('已取消文件上传。', 0, 'UPLOAD_ABORTED'));
    xhr.send(formData);
  });
  return {
    promise,
    abort: () => xhr.abort(),
  };
}
