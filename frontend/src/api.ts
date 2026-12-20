import { useCallback, useEffect, useState } from "react";

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

/** Calls the backend under /api; a JSON error's detail becomes the thrown message. */
export async function request<T = unknown>(method: string, path: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method, credentials: "same-origin" };
  if (body instanceof FormData) {
    init.body = body;
  } else if (body !== undefined) {
    init.body = JSON.stringify(body);
    init.headers = { "Content-Type": "application/json" };
  }
  let response: Response;
  try {
    response = await fetch("/api" + path, init);
  } catch {
    throw new ApiError("Không kết nối được máy chủ. Kiểm tra mạng rồi thử lại.", 0);
  }
  const data = response.headers.get("content-type")?.includes("json") ? await response.json() : null;
  if (!response.ok) {
    if (response.status === 401 && path !== "/login") window.dispatchEvent(new Event("session-expired"));
    if (response.status === 402) window.dispatchEvent(new Event("fee-due"));
    throw new ApiError(typeof data?.detail === "string" ? data.detail : "Máy chủ chưa xử lý được yêu cầu.", response.status);
  }
  return data as T;
}

export const get = <T = unknown>(path: string) => request<T>("GET", path);
export const post = <T = unknown>(path: string, body: unknown = {}) => request<T>("POST", path, body);
export const put = <T = unknown>(path: string, body: unknown) => request<T>("PUT", path, body);
export const del = <T = unknown>(path: string) => request<T>("DELETE", path);

/** Loads a GET endpoint and reloads it when the path changes or reload() is called. */
export function useApi<T>(path: string) {
  const [state, setState] = useState<{ data?: T; error?: string; status?: number }>({});
  const [version, setVersion] = useState(0);
  useEffect(() => {
    let live = true;
    get<T>(path).then(
      (data) => live && setState({ data }),
      (error: ApiError) => live && setState((old) => ({ data: old.data, error: error.message, status: error.status })),
    );
    return () => {
      live = false;
    };
  }, [path, version]);
  const reload = useCallback(() => setVersion((value) => value + 1), []);
  return { ...state, reload };
}

/** A query string from the non-empty values. */
export function query(values: Record<string, string | number | undefined | null>) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
  const text = params.toString();
  return text ? "?" + text : "";
}
