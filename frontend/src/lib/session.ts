import { useQuery } from "@tanstack/react-query";
import { get } from "./api";

export function useSetup() {
  return useQuery({ queryKey: ["setup"], queryFn: () => get("/api/setup"), staleTime: 5000 });
}

export function useMe() {
  return useQuery({ queryKey: ["me"], queryFn: () => get("/api/auth/me"), staleTime: 15000, retry: false });
}
