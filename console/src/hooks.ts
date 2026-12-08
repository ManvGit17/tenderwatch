import { useCallback, useEffect, useState } from "react";
import { get, type Params } from "./api/client";
import type { Page } from "./api/types";

export interface Loaded<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
}

export function useGet<T>(path: string | null, params: Params = {}): Loaded<T> {
  const key = path === null ? null : JSON.stringify([path, params]);
  const [state, setState] = useState<Loaded<T>>({ data: null, error: null, loading: true });
  useEffect(() => {
    if (key === null || path === null) return;
    let live = true;
    setState({ data: null, error: null, loading: true });
    get<T>(path, params)
      .then((data) => live && setState({ data, error: null, loading: false }))
      .catch((e: unknown) => live && setState({ data: null, error: String(e), loading: false }));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- key covers path and params
  }, [key]);
  return state;
}

export interface Paged<T> {
  items: T[];
  error: string | null;
  loading: boolean;
  hasMore: boolean;
  loadMore: () => void;
}

/** Keyset pagination: "Load more" appends the next page; a row already shown is never repeated. */
export function usePaged<T>(path: string, params: Params, keyOf: (t: T) => string): Paged<T> {
  const key = JSON.stringify([path, params]);
  const [items, setItems] = useState<T[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const fetchPage = useCallback(
    (after: string | null, reset: boolean) => {
      setLoading(true);
      get<Page<T>>(path, { ...params, cursor: after })
        .then((p) => {
          setItems((old) => {
            const base = reset ? [] : old;
            const seen = new Set(base.map(keyOf));
            return [...base, ...p.items.filter((t) => !seen.has(keyOf(t)))];
          });
          setCursor(p.next_cursor);
          setError(null);
        })
        .catch((e: unknown) => setError(String(e)))
        .finally(() => setLoading(false));
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps -- key covers path and params
    [key],
  );

  useEffect(() => {
    setItems([]);
    setCursor(null);
    fetchPage(null, true);
  }, [fetchPage]);

  return {
    items,
    error,
    loading,
    hasMore: cursor !== null,
    loadMore: () => {
      if (cursor !== null && !loading) fetchPage(cursor, false);
    },
  };
}
