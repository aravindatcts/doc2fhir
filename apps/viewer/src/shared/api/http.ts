/** Consolidated typed HTTP transport with runtime boundary validation and AbortSignal support. */

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

export function apiAuthorization(url: string, token?: string | null): Record<string, string> {
  if (!token || !url.startsWith("/api/")) return {};
  const origin = window.location.origin;
  const target = new URL(url, origin);
  return target.origin === origin && target.pathname.startsWith("/api/")
    ? { Authorization: `Bearer ${token}` }
    : {};
}

function send(url: string, init?: RequestInit, token?: string | null) {
  const authorization = apiAuthorization(url, token).Authorization;
  if (!authorization) return fetch(url, init);
  const headers = new Headers(init?.headers);
  headers.set("Authorization", authorization);
  return fetch(url, { ...init, headers, redirect: "error" });
}

export async function extractErrorDetail(res: Response, fallback: string): Promise<string> {
  try {
    const body: unknown = await res.json();
    if (typeof body === "object" && body !== null && "detail" in body) {
      const detail = (body as { detail?: unknown }).detail;
      if (typeof detail === "string" && detail.trim()) {
        return detail;
      }
    }
  } catch {
    // Ignore non-JSON error bodies and fall back to status text.
  }
  return res.statusText || fallback;
}

export async function requestJson<T>(
  url: string,
  init: RequestInit | undefined,
  parse: (data: unknown) => T,
  what: string,
  token?: string | null,
): Promise<T> {
  const res = await send(url, init, token);
  if (!res.ok) {
    const detail = await extractErrorDetail(res, `${what} failed (${res.status})`);
    throw new ApiError(detail, res.status);
  }
  const raw: unknown = await res.json();
  return parse(raw);
}

export async function requestJsonOrNull<T>(
  url: string,
  init: RequestInit | undefined,
  parse: (data: unknown) => T,
  what: string,
  token?: string | null,
): Promise<T | null> {
  const res = await send(url, init, token);
  if (res.status === 404) {
    return null;
  }
  if (!res.ok) {
    const detail = await extractErrorDetail(res, `${what} failed (${res.status})`);
    throw new ApiError(detail, res.status);
  }
  const raw: unknown = await res.json();
  return parse(raw);
}
