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

function Steps({ steps }: { steps: any[] }) {
  return (
    <ol className="small drive-steps" style={{ margin: 0, paddingLeft: 18, display: "grid", gap: 8 }}>
      {steps.map((st: any, i: number) => (
        <li key={i}>{st.text}{st.code && <div style={{ marginTop: 4 }}><Code text={st.code} wrap /></div>}</li>
      ))}
    </ol>
  );
}

/** The token's age when the console can see it, and the steps to refresh it one click away, before anything stops
 *  (28 Nov: "If the GDrive token has expired ... give the steps right there to refresh it again"). */
export function DriveRefresh({ check, onRecheck, busy }: { check: any; onRecheck: () => void; busy?: boolean }) {
  const steps = check?.refresh || [];
  if (!steps.length || driveStops(check)) return null;
  const days = check.token_days, life = check.token_life_days;
  const age = check.auth !== "legacy_ssm" ? null
    : days == null ? "The console cannot see when the Drive token was stored."
    : `The Drive token was stored ${days} day${days === 1 ? "" : "s"} ago; Google expires it ${life} days after that while our Google app is in Testing.`;
  return (
    <div className="note small">
      <div className="stack">
        {age && <span>{age}</span>}
        <details>
          <summary style={{ cursor: "pointer" }}><b>If the Drive token has expired: the steps to refresh it</b></summary>
          <div className="stack" style={{ marginTop: 8 }}>
            <Steps steps={steps} />
            <div className="row"><button className="btn sm" disabled={busy} onClick={onRecheck}>{busy ? "Checking…" : "Check again"}</button></div>
          </div>
        </details>
      </div>
    </div>
  );
}

/** The stop: what is wrong, the steps to run with this game's values, Check again. `children` = the way past it. */
export function DriveStop({ check, onRecheck, busy, children }: { check: any; onRecheck: () => void; busy?: boolean; children?: ReactNode }) {
  if (!driveStops(check)) return null;
  return (
    <div className={`note ${check.state === "refused" ? "bad" : "warn"}`} role="alert">
      <div className="stack">
        <div><b>{check.title}</b><p className="small" style={{ margin: "4px 0 0" }}>{check.why}</p></div>
        <Steps steps={check.steps || []} />
        <div className="row">
          <button className="btn sm" disabled={busy} onClick={onRecheck}>{busy ? "Checking…" : "Check again"}</button>
          {children}
        </div>
      </div>
    </div>
  );
}
