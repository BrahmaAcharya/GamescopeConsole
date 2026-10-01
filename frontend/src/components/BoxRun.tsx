import { useQuery } from "@tanstack/react-query";
import { get } from "../lib/api";
import { clock, mins } from "../lib/format";
import { Pill } from "./ui";

/** A box run (copy, sample, ingest, delivery): stages in words, milestones, the live log tail. */
export function BoxRun({ run, stages }: { run: any; stages: { code: string; name: string; what: string }[] }) {
  const prog = run.progress || {};
  const at = stages.findIndex((s) => s.code === prog.stage);
  return (
    <div className="stack">
      <div className="spread">
        <div className="row"><Pill state={run.state} /><b>{run.label}</b><span className="muted small">box {run.instance_id || "—"}{prog.instance_state ? ` · ${prog.instance_state}` : ""}</span></div>
        <span className="muted small tnum">{run.started_at ? `started ${clock(run.started_at, true)}` : ""}{run.ended_at ? ` · took ${mins((+new Date(run.ended_at) - +new Date(run.started_at || run.created_at)) / 60000)}` : ""}</span>
      </div>
      <div className="flow">
        {stages.map((s, i) => {
          const state = run.state === "done" ? "done" : i < at ? "done" : i === at ? (run.state === "failed" ? "failed" : "running") : "waiting";
          return (
            <div key={s.code} className={`fstep ${state}`}>
              <span className="st">{state === "done" && <svg viewBox="0 0 12 12"><path d="m2.5 6.2 2.3 2.3 4.7-4.9" /></svg>}</span>
              <span className="nm">{s.name}<small>{s.what}</small></span>
              <span className="tm">{state === "running" ? "now" : ""}</span>
            </div>
          );
        })}
      </div>
      {run.error && <div className="note bad small">{run.error}</div>}
      {prog.log_tail ? <details open={run.state === "running"}><summary className="eyebrow" style={{ cursor: "pointer" }}>Box log (the last lines)</summary><div className="log">{prog.log_tail}</div></details>
        : <p className="muted small">The box pushes its log to S3 every half minute; the first lines appear a few minutes after launch.</p>}
    </div>
  );
}

export function useCatalog() {
  return useQuery({ queryKey: ["catalog"], queryFn: () => get("/api/catalog"), staleTime: Infinity });
}
