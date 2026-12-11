// SPDX-License-Identifier: AGPL-3.0-or-later
// Thin fetch client for the Studio API. Same origin (/api is proxied by Next), so the HttpOnly
// session cookie rides along; unsafe methods carry the CSRF token from GET /api/auth/me.

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public body?: unknown,
  ) {
    super(message);
  }
}

const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);
let csrfToken: string | null = null;

export function setCsrfToken(token: string | null) {
  csrfToken = token;
}

/** Pull a readable message out of FastAPI error bodies ({detail: "..."} or validation lists). */
export function errorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d) && d[0] && typeof d[0] === "object" && "msg" in d[0]) return String(d[0].msg);
    if (d && typeof d === "object" && "message" in d) return String((d as { message: unknown }).message);
  }
  if (body && typeof body === "object" && "error" in body) return String((body as { error: unknown }).error);
  return fallback;
}

async function refreshCsrf(): Promise<void> {
  const r = await fetch("/api/auth/me", { credentials: "same-origin" });
  if (r.ok) {
    const me = await r.json();
    csrfToken = me.csrf_token ?? null;
  }
}

export interface RequestOptions {
  body?: unknown;
  /** multipart uploads: pass FormData, no JSON encoding */
  form?: FormData;
  signal?: AbortSignal;
}

export async function request<T>(method: string, path: string, opts: RequestOptions = {}, retried = false): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  if (UNSAFE.has(method) && csrfToken) headers["X-CSRF-Token"] = csrfToken;

  const res = await fetch(`/api${path}`, { method, headers, body, credentials: "same-origin", signal: opts.signal });
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  let data: unknown = undefined;
  try {
    data = text ? JSON.parse(text) : undefined;
  } catch {
    data = text;
  }
  if (!res.ok) {
    // A stale or missing CSRF token: fetch a fresh one and try once more.
    if (res.status === 403 && UNSAFE.has(method) && !retried && /csrf/i.test(errorMessage(data, ""))) {
      await refreshCsrf();
      return request<T>(method, path, opts, true);
    }
    throw new ApiError(res.status, errorMessage(data, res.statusText || `HTTP ${res.status}`), data);
  }
  return data as T;
}

export const api = {
  get: <T>(path: string, signal?: AbortSignal) => request<T>("GET", path, { signal }),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, { body }),
  patch: <T>(path: string, body?: unknown) => request<T>("PATCH", path, { body }),
  put: <T>(path: string, body?: unknown) => request<T>("PUT", path, { body }),
  del: <T>(path: string) => request<T>("DELETE", path),
  upload: <T>(path: string, form: FormData) => request<T>("POST", path, { form }),
};
