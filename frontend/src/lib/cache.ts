// This browser's copy of a screen's answer (the user's ruling, 27 Oct 2026: a screen shows its data at once).
// A screen paints from the copy the moment it opens -- after a sign-in too, since the session ends every hour and
// the copy does not -- and asks the server in the background; Refresh asks again; an explicit sign-out clears it.
// localStorage only ever holds what the signed-in operator was already shown: no secret, no credential.
import { useEffect, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { get } from "./api";

const PREFIX = "gs.cache.";

export function readCache<T = any>(key: string): { data: T; at: number } | null {
  try {
    const raw = localStorage.getItem(PREFIX + key);
    if (!raw) return null;
    const v = JSON.parse(raw);
    if (!v || typeof v.at !== "number" || !("data" in v)) return null;
    return v;
  } catch {
    return null;                        // blocked storage or a broken entry: the screen simply loads from the server
  }
}

export function writeCache(key: string, data: unknown, at = Date.now()) {
  try {
    localStorage.setItem(PREFIX + key, JSON.stringify({ at, data }));
  } catch {
    // full or blocked storage: the screen still works, it just will not paint instantly next time
  }
}

export function clearCaches() {
  try {
    const keys: string[] = [];
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k && k.startsWith(PREFIX)) keys.push(k);
    }
    keys.forEach((k) => localStorage.removeItem(k));
  } catch {
    // nothing to clear
  }
}

/** A GET whose last answer is kept in this browser: `data` is there at once (fromCache = not yet confirmed by the
 *  server this time), the server is asked in the background, and `refetch` is the Refresh button. `queryKey` is the
 *  page's usual react-query key, so every `invalidateQueries` elsewhere (New game -> ["games"], Setup -> ["setup"])
 *  keeps refreshing it; the browser copy is filed under the same key. */
export function useCachedQuery<T = any>(queryKey: readonly unknown[], path: string,
                                        opts: { refetchInterval?: number | false | ((q: any) => number | false); retry?: any } = {}) {
  const key = queryKey.map(String).join(".");
  const cached = useMemo(() => readCache<T>(key), [key]);
  const q = useQuery<T>({
    queryKey,
    queryFn: () => get<T>(path),
    initialData: cached ? cached.data : undefined,
    initialDataUpdatedAt: cached ? cached.at : undefined,
    staleTime: 0,                       // a cached answer is shown, then checked
    ...opts,
  });
  useEffect(() => {
    if (q.data !== undefined && q.dataUpdatedAt && (!cached || q.dataUpdatedAt > cached.at)) writeCache(key, q.data, q.dataUpdatedAt);
  }, [key, q.data, q.dataUpdatedAt]);           // eslint-disable-line react-hooks/exhaustive-deps
  const fromCache = !!cached && q.dataUpdatedAt === cached.at;
  return { ...q, fromCache, updatedAt: q.dataUpdatedAt || cached?.at || 0 };
}
