import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../../lib/api";
import { Card, Code, CopyButton, Drawer, ErrorNote, Field, Loading, Pill, Stat, useToast } from "../../components/ui";
import { StepList, useEdge } from "./EdgeKit";

// An edge record's Process tab (CV-TwoCamera twocam-23): N GPU boxes take the kit table, then the 5-minute chunks,
// then each half's link and viewer clip; one row per unit with its step. The clips are downloaded below.

export default function EdgeProcess({ game }: { game: any }) {
  const q = useEdge(game.slug);
  const [n, setN] = useState(4);
  const [itype, setItype] = useState("");
  const [spot, setSpot] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const [open, setOpen] = useState<any>(null);
  const qc = useQueryClient();
  const say = useToast();
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorNote error={q.error} />;
  const e = q.data;
  const p = e.process;
  const units = e.units || [];
  const ready = e.prep?.state === "done" && !!e.labels;
  async function launch() {
    setBusy(true); setErr(null);
    try {
      await post(`/api/games/${game.slug}/edge/process`, { boxes: n, itype: itype || null, spot });
      say(p && p.state === "running" ? `${n} more box(es) are starting` : `${n} box(es) are starting`, "ok");
      qc.invalidateQueries({ queryKey: ["edge", game.slug] });
      qc.invalidateQueries({ queryKey: ["game", game.slug] });
    } catch (x) { setErr(x); } finally { setBusy(false); }
  }
  const pr = p?.progress || {};
  return (
    <div className="stack">
      <Card title="Process" hint="the kit table, the chunks, then each half's link and viewer clip" right={p ? <Pill state={p.state}>{p.state}</Pill> : null}>
        {!ready && <p className="muted">Prepare and label the kit groups first (the Kit tab).</p>}
        {p && (
          <div className="row" style={{ gap: 24 }}>
            <Stat v={`${pr.done ?? 0} / ${pr.units ?? "?"}`} k="units done" />
            <Stat v={pr.running ?? 0} k="at work" small={pr.lost ? `${pr.lost} lost, waiting for a box` : undefined} />
            <Stat v={e.time_left_min != null ? `${Math.round(e.time_left_min)} min` : "—"} k="time left" small="estimated from the chunks done" />
            <Stat v={pr.boxes_up ?? "—"} k="boxes up" small={`${(p.instances || []).length} launched in all · ${p.spot ? "spot" : "on-demand"}`} />
          </div>
        )}
        <div className="row" style={{ gap: 8, alignItems: "end" }}>
          <Field label="Boxes"><input className="input" type="number" min={1} max={48} value={n} onChange={(x) => setN(Math.max(1, parseInt(x.target.value || "1", 10)))} style={{ width: 80 }} /></Field>
          <Field label="Box type"><select className="input" value={itype} onChange={(x) => setItype(x.target.value)}>
            {(e.types?.process || []).map((t: string) => <option key={t} value={t}>{t}</option>)}</select></Field>
          <label className="small" style={{ display: "flex", gap: 6, alignItems: "center" }}><input type="checkbox" checked={spot} onChange={(x) => setSpot(x.target.checked)} /> spot (cheaper; a reclaimed box's chunk is taken by another)</label>
          <button className="btn" disabled={!ready || busy || p?.state === "done"} onClick={launch}>{p ? "Add boxes" : "Start"}</button>
        </div>
        {p?.error && <div className={`note ${p.state === "failed" ? "bad" : "warn"} small`}>{p.error}</div>}
        {pr.boot_log && <Code text={pr.boot_log} />}
        {err && <ErrorNote error={err} />}
      </Card>
      {units.length > 0 && (
        <Card title="Units" hint="one row per unit; click one for its steps">
          <table className="table">
            <thead><tr><th>Unit</th><th>State</th><th>Step</th><th>Minutes</th><th>Box</th></tr></thead>
            <tbody>{units.map((u: any) => (
              <tr key={u.uid} onClick={() => setOpen(u)} style={{ cursor: "pointer" }}>
                <td className="mono">{u.uid}</td>
                <td><Pill state={u.state === "lost" ? "warn" : u.state}>{u.state === "lost" ? "lost · waiting for a box" : u.state}{u.attempt > 1 ? ` · try ${u.attempt}` : ""}</Pill></td>
                <td>{u.state === "running" ? <>{u.step_name}{u.step_note && <span className="muted small"> — {u.step_note}</span>}</> : <span className="muted">—</span>}</td>
                <td>{u.minutes ?? "—"}</td>
                <td className="mono small">{u.instance || "—"}</td>
              </tr>))}</tbody>
          </table>
        </Card>
      )}
      {open && <Drawer title={<span className="mono">{open.uid}</span>} sub={open.state} onClose={() => setOpen(null)}>
        <StepList steps={open.steps} />
        {open.error && <div className="note warn small">{open.error}</div>}
      </Drawer>}
      {p?.state === "done" && <Clips game={game} />}
    </div>
  );
}

function Clips({ game }: { game: any }) {
  const [dest, setDest] = useState("D:\\Gamescope\\EdgeClips");
  const q = useQuery({ queryKey: ["edge-clips", game.slug, dest], queryFn: () => get(`/api/games/${game.slug}/edge/clips?dest=${encodeURIComponent(dest)}`) });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorNote error={q.error} />;
  const d = q.data;
  return (
    <Card title="Clips" hint="one viewer clip per half: download, then open them in the viewer">
      <ul className="small">{d.clips.map((c: any) => <li key={c.clip}><b className="mono">{c.clip}</b> ({c.half}): {c.ready ? `${c.files.length} files` : "not there yet"}</li>)}</ul>
      <Field label="Download into" full><input className="input mono" value={dest} onChange={(x) => setDest(x.target.value)} /></Field>
      {d.script ? <>
        <p className="small">Run this in PowerShell (the links last 6 hours):</p>
        <Code text={d.script} /><CopyButton text={d.script} />
        <p className="small">Then:</p><Code text={d.open} />
      </> : <p className="muted small">No clip is ready yet.</p>}
    </Card>
  );
}
