import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../../lib/api";
import { Checklist, ErrorNote, Field, Pill, useToast } from "../../components/ui";

// GamescopeCalib's auto run, inside the Console (autocal-1): the tool runs in the container on the laptop's
// calibration folder; its page (the names door) is published at 127.0.0.1:8766 on this machine only.
const LIVE = ["opening", "running", "stopping"];
const VERDICT_STATE: Record<string, string> = { PASS: "pass", REVIEW: "look", FAIL: "fail" };

function num(v: any, d = 2) {
  return typeof v === "number" ? (Math.abs(v) < 10 ? v.toFixed(d) : v.toFixed(1)) : v ?? "–";
}

export function AutoCalibrate({ game, folder, onReady }: { game: any; folder: string; onReady: () => void }) {
  const qc = useQueryClient();
  const say = useToast();
  const key = ["calibration-auto", game.slug];
  const q = useQuery({
    queryKey: key,
    queryFn: () => get(`/api/games/${game.slug}/calibration/auto?folder=${encodeURIComponent(folder)}`),
    refetchInterval: (query) => {
      const st = (query.state.data as any)?.run?.state;
      return LIVE.includes(st) ? 3000 : st === "needs clicks" ? 5000 : 15000;     // the door: Continue is in the tool
    },
  });
  const a: any = q.data || {};
  const [len, setLen] = useState("");
  const [wid, setWid] = useState("");
  const [near, setNear] = useState("");
  const [reason, setReason] = useState("");
  const [restart, setRestart] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<any>(null);
  const [exp, setExp] = useState<any>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: key });

  const size = a.size || {};
  const L = len || (size.length != null ? String(size.length) : a.params?.length != null ? String(a.params.length) : "");
  const W = wid || (size.width != null ? String(size.width) : a.params?.width != null ? String(a.params.width) : "");
  const nearCam = near || a.params?.near_camera || "";
  const run: any = a.run || null;
  const state: string = run?.state || "idle";
  const live = LIVE.includes(state);
  const res: any = run?.result || null;
  const verdict: string | undefined = res?.verdict;
  const tool: any = a.tool || {};
  const toolMine = tool.running && tool.mine;
  const lastExport: any = exp || a.params?.export || null;
  const missing = (a.checks || []).filter((c: any) => c.state === "missing");

  async function act(what: string, fn: () => Promise<any>, ok?: string) {
    setBusy(what); setErr(null);
    try { const r = await fn(); if (ok) say(ok, "ok"); refresh(); return r; }
    catch (e) { setErr(e); } finally { setBusy(null); }
  }
  const start = () => act("start", () => post(`/api/games/${game.slug}/calibration/auto`, {
    folder, length: L ? Number(L) : null, width: W ? Number(W) : null, near_camera: nearCam || null, restart,
  }), "The auto calibration is starting");
  const tool_ = (op: string) => act(op, () => post(`/api/games/${game.slug}/calibration/auto/tool`, { op, folder }));
  async function exportIt(withReason: boolean) {
    const r = await act("export", () => post(`/api/games/${game.slug}/calibration/auto/export`, {
      folder, near_camera: nearCam || null, accept_flat: withReason ? reason : null,
    }));
    if (!r) return;
    setExp(r.export);
    if (r.calibration?.state === "ready") { say("Calibration ready", "ok"); onReady(); }
    else if (r.export?.ok) { say("Exported -- some doors are not done yet", "bad"); onReady(); }
    else say("The export refused -- see below", "bad");
  }

  if (q.isLoading) return <p className="muted">…</p>;
  if (q.error) return <ErrorNote error={q.error} />;

  return (
    <div className="stack">
      <div className="note small">
        GamescopeCalib solves every camera, the lenses, the pitch size, the ground and the frame-lock over the whole clip
        ({"<"} 10 min on this machine), then gives a verdict. It asks for clicks only for a camera it cannot place on
        its own: 2 named landmarks with the GoPro's gravity, 4 without. A PASS is exported into the folder and bundled
        like an upload. The folder: <code>{a.laptop}</code>.
      </div>
      {a.why && <div className="note warn small">{a.why}</div>}
      {a.layout && <div className="note bad small">{a.layout}</div>}
      {a.checks && (a.checks.every((c: any) => c.state === "ok")
        ? <details><summary className="small" style={{ cursor: "pointer" }}>The folder is ready: {(a.cams || []).length} clips and outlines, the box's work, {size.length} x {size.width} m</summary><Checklist items={a.checks} /></details>
        : <Checklist items={a.checks} />)}

      {!a.why && (
        <div className="form">
          <Field label="Pitch length (m)" help="Measured, goal line to goal line -- the run, the export and the pipeline read this one size">
            <input className="input" type="number" min={40} max={130} step={0.1} value={L} disabled={live} onChange={(e) => setLen(e.target.value)} /></Field>
          <Field label="Pitch width (m)" help="Touchline to touchline">
            <input className="input" type="number" min={25} max={100} step={0.1} value={W} disabled={live} onChange={(e) => setWid(e.target.value)} /></Field>
          <Field label="Near camera" help="A camera at one end (behind a goal or at a corner): the pipeline's near goal is the end it stands at. Never guessed from rig.json's order -- on ein16 that flips the pitch.">
            <select className="select" value={nearCam} onChange={(e) => setNear(e.target.value)}>
              <option value="">Choose…</option>
              {(a.cams || []).map((c: string) => <option key={c} value={c}>{c}</option>)}
            </select></Field>
        </div>
      )}

      {!a.why && (
        <div className="row">
          <button className="btn" disabled={live || state === "needs clicks" && toolMine || !!missing.length || !L || !W || busy === "start"} onClick={start}>
            {busy === "start" ? "Starting…" : state === "needs clicks" && !toolMine && !restart ? "Go on from the names door" : run ? "Auto calibrate again" : "Auto calibrate"}</button>
          {run && <label className="small row" style={{ gap: 6 }}><input type="checkbox" checked={restart} disabled={live} onChange={(e) => setRestart(e.target.checked)} />start from the beginning</label>}
          {toolMine && <a className="btn ghost" href={tool.url} target="_blank" rel="noreferrer">Open the calibration tool</a>}
          {toolMine && live && <button className="btn ghost" disabled={busy === "stop"} onClick={() => tool_("stop")}>Stop the run</button>}
          {toolMine && !live && <button className="btn quiet" disabled={busy === "close"} onClick={() => tool_("close")}>Close the tool</button>}
          {!tool.running && run && !live && <button className="btn quiet" disabled={busy === "open"} onClick={() => tool_("open")}>Open the tool to look</button>}
          {tool.running && !tool.mine && <span className="small muted">The tool is open for {tool.slug}: close it there first.</span>}
        </div>
      )}
      {a.exported_sync && !live && <div className="small muted">This folder's frame-lock came from an export: a run again on this clip trusts it and does not search.</div>}
      <ErrorNote error={err} />

      {run && <RunView run={run} toolUrl={tool.url} toolMine={toolMine} />}
      {toolMine === false && tool.exit != null && <div className="note bad small">The tool stopped (exit {tool.exit}).</div>}
      {a.tool_log && (state === "failed" || state === "unreachable" || tool.exit != null) &&
        <details open><summary className="eyebrow" style={{ cursor: "pointer" }}>The tool's log (the last lines)</summary><div className="log">{a.tool_log}</div></details>}

      {state === "done" && verdict === "PASS" && (
        <div className="stack">
          <div className="row">
            <button className="btn" disabled={!nearCam || busy === "export"} onClick={() => exportIt(false)}>
              {busy === "export" ? "Exporting and bundling…" : "Export and use this calibration"}</button>
            {!nearCam && <span className="small muted">Choose the near camera first.</span>}
          </div>
          {lastExport && <ExportView ex={lastExport} />}
          {lastExport?.flat_only && (
            <div className="stack">
              <Field full label="Accept the flat maps for this match -- your reason" help="The pipeline's maps are flat (z = 0); a crowned pitch puts the far paint off by the amount above, worst for low masts. Every map records the reason. The ein16 check: in the custody overlap band the cameras agree median 0.62 m, p90 1.13 m, 4.3 % beyond 1.5 m.">
                <input className="input" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. overlap band checked: median 0.6 m, 4 % beyond 1.5 m" /></Field>
              <div className="row"><button className="btn" disabled={!reason.trim() || !nearCam || busy === "export"} onClick={() => exportIt(true)}>
                {busy === "export" ? "Exporting and bundling…" : "Export with this reason and use it"}</button></div>
            </div>
          )}
        </div>
      )}
      {state === "done" && verdict && verdict !== "PASS" && (
        <div className="note warn small">Not exported: only a PASS is. Look at it in the tool (add clicks in Mark mode where it is weak, then run again), or use the hand route below.</div>
      )}
    </div>
  );
}

function RunView({ run, toolUrl, toolMine }: { run: any; toolUrl: string; toolMine: boolean }) {
  const res = run.result || null;
  const steps: any[] = run.steps || [];
  // the tool's messages: {t, step, level, text}
  const msgs: string[] = (run.messages || []).slice(-6).map((m: any) =>
    typeof m === "string" ? m : `${m.level === "warn" ? "! " : ""}${m.text ?? ""}`);
  const doorCams: [string, any][] = Object.entries(run.door?.cams || {});
  return (
    <div className="stack">
      <div className="row">
        <Pill state={{ opening: "running", running: "running", stopping: "running", "needs clicks": "look", done: "done", failed: "failed", stopped: "interrupted", unreachable: "failed" }[run.state as string] || "new"}>
          {{ opening: "Opening the clips", running: run.step_title || "Running", stopping: "Stopping", "needs clicks": "Waiting for your clicks", done: "Finished", failed: "Failed", stopped: "Stopped", unreachable: "Not answering" }[run.state as string] || run.state}
        </Pill>
        {run.elapsed_s != null && <span className="small muted">{Math.round(run.elapsed_s)} s</span>}
        {run.total_s != null && <span className="small muted">{Math.round(run.total_s)} s</span>}
        {run.source === "report" && <span className="small muted">from the last report (the tool is closed)</span>}
        {res?.verdict && <Pill state={VERDICT_STATE[res.verdict] || "new"}>Verdict {res.verdict}</Pill>}
      </div>
      {run.boxes_words && <div className="small">{run.boxes_words}</div>}
      {run.state === "needs clicks" && (
        <div className="note warn small">
          <b>The names door.</b> {run.door?.words || "Some cameras need named clicks."}
          {doorCams.length > 0 && <ul style={{ margin: "4px 0", paddingLeft: 18 }}>{doorCams.map(([c, v]) => (
            <li key={c}><b>{c}</b>: {v.words || `${v.clicks} named clicks`}{v.why ? <span className="muted"> ({v.why})</span> : null}</li>))}</ul>}
          {toolMine
            ? <>Open the calibration tool; in Mark mode pick each named landmark (on the pitch plan or in the Target list), then click it in the picture at the door's frame{run.door?.frame != null ? ` (master frame ${run.door.frame})` : ""}. Press <b>Continue</b> in the tool's page; this card follows. <a href={toolUrl} target="_blank" rel="noreferrer">Open the tool</a></>
            : <>The tool is closed: press "Go on from the names door" to open it there.</>}
        </div>
      )}
      {run.error && <div className="note bad small">{run.error}</div>}
      {steps.length > 0 && (
        <div className="small" style={{ display: "grid", gap: 2 }}>
          {steps.filter((s) => s.status && s.status !== "pending").map((s) => (
            <div key={s.title}><b>{s.title}</b> · {s.status}{s.seconds != null ? ` · ${num(s.seconds, 1)} s` : ""}{s.words ? ` -- ${s.words}` : ""}</div>
          ))}
        </div>
      )}
      {LIVE.includes(run.state) && msgs.length > 0 && <div className="log">{msgs.join("\n")}</div>}
      {res && (
        <div className="stack">
          <div className="small">Solved pitch {res.pitch?.length?.toFixed?.(2) ?? "–"} x {res.pitch?.width?.toFixed?.(2) ?? "–"} m · rig {res.rig?.version} ({res.rig?.message})</div>
          {(res.reasons || []).map((r: string, i: number) => <div key={i} className="small">{r}</div>)}
          {res.per_camera && (
            <table className="t"><thead><tr><th>camera</th><th>mark RMS (px)</th><th>snap marks</th><th>left out</th></tr></thead>
              <tbody>{Object.entries(res.per_camera).map(([c, v]: [string, any]) => (
                <tr key={c}><td>{c}</td><td>{num(v.rms_fit_px)}</td><td>{v.n_snap}</td><td>{v.n_left_out}</td></tr>))}</tbody></table>
          )}
          {(res.warnings || []).map((w: string, i: number) => <div key={i} className="note warn small">{w}</div>)}
        </div>
      )}
    </div>
  );
}

function ExportView({ ex }: { ex: any }) {
  return (
    <div className="stack">
      {ex.ok
        ? <div className="note ok small">Exported into the folder's calib\: {ex.written?.length || 0} files (near end: {ex.report?.near_end || ex.near_camera}{ex.accept_flat ? `; flat maps accepted: ${ex.accept_flat}` : ""}).</div>
        : <div className="note bad small"><b>The export refused</b> (nothing was written into the folder):
            <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>{(ex.refused || []).map((r: string, i: number) => <li key={i}>{r}</li>)}</ul></div>}
      {ex.ok && (ex.accepted || []).length > 0 && (
        <details><summary className="small" style={{ cursor: "pointer" }}>Accepted over the limits ({ex.accepted.length})</summary>
          <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>{ex.accepted.map((r: string, i: number) => <li key={i}>{r}</li>)}</ul></details>
      )}
      {ex.report?.sync && <div className="small muted">Frame-lock: {Object.entries(ex.report.sync).map(([c, v]: [string, any]) => `${c} ${v.offset >= 0 ? "+" : ""}${v.offset}`).join(" · ")} (one constant per camera, on {ex.report.reference})</div>}
    </div>
  );
}
