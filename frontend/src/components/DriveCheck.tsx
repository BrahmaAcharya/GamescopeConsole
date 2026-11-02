import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { get } from "../lib/api";
import { Code } from "./ui";

/** Will the next box reach Google Drive? The console reads no secret: the token's age and what the last box answered. */
export function useDriveCheck(slug: string, opts?: { auth?: string; folder?: string; enabled?: boolean }) {
  const qs = new URLSearchParams();
  if (opts?.auth) qs.set("auth", opts.auth);
  if (opts?.folder) qs.set("folder", opts.folder);
  return useQuery({
    queryKey: ["drive-check", slug, opts?.auth || "", opts?.folder || ""],
    queryFn: () => get(`/api/games/${slug}/source/drive/check${qs.size ? `?${qs}` : ""}`),
    enabled: opts?.enabled ?? true,
    refetchInterval: 60000,
  });
}

export const driveStops = (c: any) => c?.state === "stale" || c?.state === "refused";

/** The stop: what is wrong, the steps to run with this game's values, Check again. `children` = the way past it. */
export function DriveStop({ check, onRecheck, busy, children }: { check: any; onRecheck: () => void; busy?: boolean; children?: ReactNode }) {
  if (!driveStops(check)) return null;
  return (
    <div className={`note ${check.state === "refused" ? "bad" : "warn"}`} role="alert">
      <div className="stack">
        <div><b>{check.title}</b><p className="small" style={{ margin: "4px 0 0" }}>{check.why}</p></div>
        <ol className="small drive-steps" style={{ margin: 0, paddingLeft: 18, display: "grid", gap: 8 }}>
          {(check.steps || []).map((st: any, i: number) => (
            <li key={i}>{st.text}{st.code && <div style={{ marginTop: 4 }}><Code text={st.code} wrap /></div>}</li>
          ))}
        </ol>
        <div className="row">
          <button className="btn sm" disabled={busy} onClick={onRecheck}>{busy ? "Checking…" : "Check again"}</button>
          {children}
        </div>
      </div>
    </div>
  );
}
