import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api/client";

interface State<T> {
  data: T | null;
  loading: boolean;
  refreshing: boolean;
  error: string | null;
  fetchedAt: number | null;
}

interface CacheEntry {
  data: unknown | null;
  fetchedAt: number;
  error: string | null;
  promise?: Promise<unknown>;
  listeners: Set<() => void>;
}

export interface UseFetchOptions {
  staleTime?: number;
  persist?: boolean;
}

const requestCache = new Map<string, CacheEntry>();
const STORAGE_PREFIX = "stockinfo:get:";

function localDay() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}

function entryFor(path: string, persist = false): CacheEntry {
  const existing = requestCache.get(path);
  if (existing) return existing;
  let data: unknown | null = null;
  let fetchedAt = 0;
  if (persist && typeof sessionStorage !== "undefined") {
    try {
      const stored = JSON.parse(sessionStorage.getItem(STORAGE_PREFIX + path) || "null") as {
        day?: string;
        data?: unknown;
        fetchedAt?: number;
      } | null;
      if (stored?.day === localDay() && stored.data != null) {
        data = stored.data;
        fetchedAt = Number(stored.fetchedAt) || 0;
      }
    } catch {
      sessionStorage.removeItem(STORAGE_PREFIX + path);
    }
  }
  const created: CacheEntry = { data, fetchedAt, error: null, listeners: new Set() };
  requestCache.set(path, created);
  return created;
}

function notify(entry: CacheEntry) {
  entry.listeners.forEach((listener) => listener());
}

function messageFor(error: unknown) {
  return error instanceof ApiError ? error.message : "加载失败";
}

function request<T>(path: string, persist: boolean): Promise<T> {
  const entry = entryFor(path, persist);
  if (entry.promise) return entry.promise as Promise<T>;
  entry.error = null;
  const promise = api.get<T>(path)
    .then((data) => {
      entry.data = data;
      entry.fetchedAt = Date.now();
      entry.error = null;
      if (persist && typeof sessionStorage !== "undefined") {
        sessionStorage.setItem(
          STORAGE_PREFIX + path,
          JSON.stringify({ day: localDay(), data, fetchedAt: entry.fetchedAt })
        );
      }
      return data;
    })
    .catch((error: unknown) => {
      entry.error = messageFor(error);
      throw error;
    })
    .finally(() => {
      entry.promise = undefined;
      notify(entry);
    });
  entry.promise = promise;
  notify(entry);
  return promise;
}

function snapshot<T>(entry: CacheEntry): State<T> {
  const data = entry.data as T | null;
  return {
    data,
    loading: data == null && Boolean(entry.promise),
    refreshing: data != null && Boolean(entry.promise),
    error: entry.error,
    fetchedAt: entry.fetchedAt || null,
  };
}

export function useFetch<T>(
  path: string | null,
  options: UseFetchOptions = {}
): State<T> & { reload: () => Promise<T | undefined> } {
  const staleTime = options.staleTime ?? 0;
  const persist = options.persist ?? false;
  const initial = path ? snapshot<T>(entryFor(path, persist)) : {
    data: null,
    loading: false,
    refreshing: false,
    error: null,
    fetchedAt: null,
  };
  const [state, setState] = useState<State<T>>(initial);

  useEffect(() => {
    if (!path) {
      setState({ data: null, loading: false, refreshing: false, error: null, fetchedAt: null });
      return;
    }
    const entry = entryFor(path, persist);
    const sync = () => setState(snapshot<T>(entry));
    entry.listeners.add(sync);
    sync();
    const fresh = entry.data != null && Date.now() - entry.fetchedAt < staleTime;
    if (!fresh && !entry.promise) request<T>(path, persist).catch(() => undefined);
    return () => {
      entry.listeners.delete(sync);
    };
  }, [path, persist, staleTime]);

  const reload = useCallback(() => {
    if (!path) return Promise.resolve(undefined);
    return request<T>(path, persist).catch(() => undefined);
  }, [path, persist]);

  return { ...state, reload };
}

export function clearFetchCache(path?: string) {
  if (path) requestCache.delete(path);
  else requestCache.clear();
}
