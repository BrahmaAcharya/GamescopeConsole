import { useQuery } from "@tanstack/react-query";
import { get } from "./api";
import { useCachedQuery } from "./cache";

/** The first-launch state (database reachable, migrated, an environment). It changes only on the Setup screen, so
 *  this browser's last answer opens the console at once and the server confirms it in the background. */
export function useSetup() {
  return useCachedQuery(["setup"], "/api/setup", { refetchInterval: false });
}

export function useMe() {
  return useQuery({ queryKey: ["me"], queryFn: () => get("/api/auth/me"), staleTime: 15000, retry: false });
}
