import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../../lib/api";
import { BoxRun, useCatalog } from "../../components/BoxRun";
import { Card, Confirm, ErrorNote, Loading, Pill, useToast } from "../../components/ui";

export default function Plan({ game }: { game: any }) {
  const ing = useQuery({ queryKey: ["ingest", game.slug], queryFn: () => get(`/api/games/${game.slug}/ingest`), refetchInterval: 15000 });
  const plan = useQuery({ queryKey: ["plan", game.slug], queryFn: () => get(`/api/games/${game.slug}/plan`) });
  const cat = useCatalog();
  const qc = useQueryClient();
  const say = useToast();
  const nav = useNavigate();
  const [ask, setAsk] = useState<null | "plan" | "cut">(null);
  const [videos, setVideos] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  if (ing.isLoading || plan.isLoading) return <Loading />;
  const runs = (ing.data?.runs || []).filter((r: any) => r.kind === "ingest" && ["plan", "cut"].includes(r.params?.mode));
  const live = runs.find((r: any) => r.state === "running");
  const preview = runs.find((r: any) => r.params?.mode === "plan" && r.progress?.plan_txt);
  const p = plan.data && plan.data.windows ? plan.data : null;
  async function go(mode: "plan" | "cut") {
    setBusy(true); setErr(null);
    try {
      await post(`/api/games/${game.slug}/ingest`, { mode, videos });
      say(mode === "plan" ? "The plan box is starting" : "The cut box is starting -- the fleet takes over when it finishes", "ok");
      setAsk(null);
      qc.invalidateQueries({ queryKey: ["ingest", game.slug] });
      qc.invalidateQueries({ queryKey: ["game", game.slug] });
    } catch (e) { setErr(e); setAsk(null); } finally { setBusy(false); }
  }
  const stages = (cat.data?.ingest || []);
  return (
    <div className="stack">
      <Card title="Plan and cut" hint="playing time only, cut into windows on the calibrated clock"
        right={p ? <button className="btn sm" onClick={() => nav(`/games/${game.slug}/process`)}>Next: process</button> : null}>
        <p className="muted small">Preview first: a box reads every chapter's index and prints the grid (windows per half, overlaps, the clock offsets) without cutting anything. Then cut: the halves and windows are cut losslessly, each one proved frame-exact, and every camera unit goes on the queue. The 720p videos for the app are made on the same box while the fleet runs.</p>
        <div className="row">
          <button className="btn ghost" disabled={!!live} onClick={() => setAsk("plan")}>Preview the plan</button>
          <button className="btn" disabled={!!live} onClick={() => setAsk("cut")}>Cut and queue the work</button>
          {live && <span className="muted small">A box is running: {live.label}.</span>}
        </div>
        <ErrorNote error={err} />
        {live && <BoxRun run={live} stages={live.params?.mode === "plan" ? stages.slice(0, 1) : stages.filter((s: any) => s.code !== "copy")} />}
      </Card>
      {preview && !p && <Card title="The plan preview" hint={`run #${preview.id}`}><div className="log" style={{ maxHeight: 520 }}>{preview.progress.plan_txt}</div></Card>}
      {p && (
        <Card title="Windows" hint={`${p.windows.length} windows · ${p.units?.length || 0} units · reference ${p.reference}`}>
          <div className="table-wrap">
            <table className="t">
              <thead><tr><th>Window</th><th>Half</th><th>Match time</th><th className="num">Frames</th><th>Cameras</th><th>Clock offsets</th></tr></thead>
              <tbody>{p.windows.map((w: any) => (
                <tr key={w.name}>
                  <td className="mono small">{w.name}</td><td>{w.half}</td><td className="tnum small">{(w.time || []).join(" – ")}</td>
                  <td className="num">{w.frames.toLocaleString()}</td>
                  <td>{Object.entries(w.cams || {}).map(([c, v]: any) => <span key={c} style={{ marginRight: 4 }}><Pill state={v.status === "absent" ? "waiting" : "done"}>{c.replace("camera_", "")}</Pill></span>)}</td>
                  <td className="mono small">{Object.entries(w.sync?.cams || {}).map(([c, v]: any) => `${c.slice(-2)}:${(v.anchors?.[0] || [])[1] ?? "?"}`).join(" ")}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        </Card>
      )}
      {ask && (
        <Confirm title={ask === "plan" ? "Preview the plan" : "Cut and queue the work"} confirm={ask === "plan" ? "Start the plan box" : "Start the cut box"} busy={busy}
          onClose={() => setAsk(null)} onConfirm={() => go(ask)}>
          {ask === "plan" ? <p>One on-demand c6i.8xlarge reads the chapter indexes and writes the plan. Nothing is cut or queued. It takes a few minutes.</p> : (
            <>
              <p>One on-demand c6i.8xlarge (500 GB disk) cuts {game.role === "clip" ? "the clip" : game.role === "sample" ? "both stretches" : "both halves"} and every window, proves each cut, uploads them, and queues every camera unit. Start the fleet on the Process tab when you are ready; units wait on the queue until then.</p>
              <label className="check"><input type="checkbox" checked={videos} onChange={(e) => setVideos(e.target.checked)} /> Make the 720p videos for the app on the same box</label>
            </>
          )}
        </Confirm>
      )}
    </div>
  );
}
