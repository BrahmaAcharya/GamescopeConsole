import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post, put } from "../lib/api";
import { ago, bytes, clock } from "../lib/format";
import { Shell } from "../components/Shell";
import { Card, Confirm, Empty, ErrorNote, Loading, Pill, useToast } from "../components/ui";

// The phones' uploads (capture-2): every session the capture app put in the capture bucket. A session whose cameras
// said `finished` becomes a game by itself; a probable one waits for Confirm; Process now goes on with what is there.
// capture-4: the app team's test uploads (capture-test/) in a section of their own, shown only, never processed; any
// session without a game can be deleted from the Console (its files in the bucket stay) and restored.
// capture-6: Run edge = the edge stage on ONE recording (a match's or a test upload's): an edge game of that camera.
// capture-5: Download = every camera's files of a session into the laptop's phones folder, with its progress here.

const STATE: Record<string, string> = { waiting: "idle", probable: "warn", ready: "done" };
const WORD: Record<string, string> = { waiting: "Waiting", probable: "Probably complete", ready: "Ready" };

export function CameraTable({ cams, onEdge }: { cams: any[]; onEdge?: (c: any, r: any) => void }) {
  if (!cams.length) return <p className="muted small">No camera registered yet.</p>;
  return (
    <div className="table-wrap">
      <table className="t">
        <thead><tr><th>Camera</th><th>Phone</th><th>Recording</th><th>Started</th><th>Length</th><th>Size</th><th>State</th>{onEdge && <th>Edge stage</th>}</tr></thead>
        <tbody>{cams.flatMap((c) => (c.recordings.length ? c.recordings : [null]).map((r: any, i: number) => (
          <tr key={`${c.camera_id}-${r?.run ?? i}`}>
            <td className="mono small">{i === 0 ? <>{c.camera}{c.finished && <span className="muted"> · finished</span>}</> : ""}</td>
            <td className="small">{i === 0 ? (c.phone || c.camera_id) : ""}</td>
            <td className="mono small">{r?.run ?? "—"}</td>
            <td className="small nowrap">{r?.started ? clock(r.started, true) : "—"}</td>
            <td className="small tnum">{r?.duration_s ? `${Math.round(r.duration_s / 60)} min` : "—"}</td>
            <td className="small tnum">{r ? bytes(r.bytes) : "—"}</td>
            <td className="small">{!r ? "no recording" : r.usable ? <Pill state="done">In</Pill>
              : r.manifest ? <span className="note warn small">missing {r.missing.join(", ")}</span>
              : r.state === "failed" ? <Pill state="failed">Failed</Pill>
              : <span className="muted">{r.state || "uploading"}{r.received != null && r.bytes ? ` · ${Math.round(100 * r.received / r.bytes)} %` : ""}</span>}</td>
            {onEdge && <td className="small nowrap">{r?.edge_game ? <Link to={`/games/${r.edge_game}`}>Open {r.edge_game}</Link>
              : r?.usable ? <button className="btn quiet sm" onClick={() => onEdge(c, r)}>Run edge</button> : "—"}</td>}
          </tr>
        )))}</tbody>
      </table>
    </div>
  );
}

function Download({ x, busy, onStop, onAgain }: { x: any; busy: boolean; onStop: () => void; onAgain: () => void }) {
  const d = x.download;
  if (!d) return null;
  const live = d.state === "running" && x.downloading;
  const pct = d.bytes ? Math.round((100 * (d.bytes_done || 0)) / d.bytes) : 0;
  return (
    <div className={`note small ${d.state === "failed" ? "bad" : d.state === "done" ? "ok" : ""}`} style={{ marginTop: 10 }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <span><b>{live ? "Downloading to the laptop" : d.state === "done" ? "Downloaded" : d.state === "cancelled" ? "Download stopped"
          : d.state === "failed" ? "Download failed" : "Download interrupted (the Console restarted)"}</b> · {d.files_done ?? 0} / {d.files} files
          · {bytes(d.bytes_done || 0)} of {bytes(d.bytes || 0)}</span>
        {live ? <button className="btn quiet" disabled={busy} onClick={onStop}>Stop</button>
          : d.state !== "done" && <button className="btn quiet" disabled={busy} onClick={onAgain}>Download again</button>}
      </div>
      {live && <div className="bar" style={{ margin: "6px 0" }}><i className="run" style={{ width: `${pct}%` }} /></div>}
      {live && d.current && <div className="mono muted">{d.current}</div>}
      <div className="mono">{d.folder}</div>
      {d.error && <div>{d.error}</div>}
      {d.state !== "done" && !live && <div className="muted">Files already whole in the folder are not fetched again.</div>}
    </div>
  );
}

function Session({ x }: { x: any }) {
  const qc = useQueryClient();
  const say = useToast();
  const [ask, setAsk] = useState<"" | "confirmed" | "process_now" | "try_out" | "delete" | "download">("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const [edge, setEdge] = useState<{ c: any; r: any } | null>(null);
  const nav = useNavigate();
  async function runEdge() {
    if (!edge) return;
    setBusy(true); setErr(null);
    try {
      const r = await post<any>(`/api/capture/sessions/${x.id}/edge`, { camera_id: edge.c.camera_id, run: edge.r.run });
      await qc.invalidateQueries({ queryKey: ["capture"] });
      say(`Edge game ${r.edge_game} made; copying ${edge.c.camera}'s record`, "ok");
      nav(`/games/${r.edge_game}/copy`);
    } catch (e) { setErr(e); setEdge(null); } finally { setBusy(false); }
  }
  async function act(path: string, body: any, said: (r: any) => string) {
    setBusy(true); setErr(null);
    try {
      const r = await post(`/api/capture/sessions/${x.id}/${path}`, body);
      say(said(r), "ok");
      setAsk("");
      await qc.invalidateQueries({ queryKey: ["capture"] });
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  const go = (how: string) => act("ready", { how }, (r) => `Game ${r.game} made; copying into the hub`);
  const fetchAll = () => act("download", {}, (r) => `Downloading ${r.download.files} files to ${r.download.folder}`);
  const stop = () => act("download/cancel", {}, () => "Stopping the download");
  const size = (x.cameras || []).reduce((n: number, c: any) => n + c.recordings.reduce((m: number, r: any) => m + (r.bytes || 0), 0), 0);
  const title = x.home && x.away ? `${x.home} v ${x.away}` : `Session ${x.session_id}`;
  const gone = !!x.deleted_at;
  return (
    <Card title={<>{title}{x.test && <> <Pill state="warn">Test only · not processed</Pill></>}</>}
      hint={<>{x.kickoff ? clock(x.kickoff, true) : "no kickoff"} · {x.source === "fixture" ? "fixture" : "quick capture"}
        {x.expected ? ` · ${x.expected} cameras expected` : ""} · seen {ago(x.seen_at)}
        {gone && <> · deleted {ago(x.deleted_at)}</>}</>}
      right={gone ? <Pill state="idle">Deleted</Pill> : <Pill state={STATE[x.state] ?? "idle"}>{WORD[x.state] ?? x.state}</Pill>}>
      <p className="small">{x.detail}{x.processing?.state && <span className="muted"> · the phones read: {x.processing.state}, “{x.processing.detail}”</span>}</p>
      <CameraTable cams={x.cameras} onEdge={gone ? undefined : (c, r) => setEdge({ c, r })} />
      <Download x={x} busy={busy} onStop={stop} onAgain={fetchAll} />
      {x.error && <div className="note bad small">{x.error}</div>}
      <ErrorNote error={err} />
      <div className="row" style={{ marginTop: 10 }}>
        {x.game ? <Link className="btn" to={`/games/${x.game}/source`}>Open game {x.game}</Link>
          : gone ? <button className="btn quiet" disabled={busy} onClick={() => act("restore", {}, () => "Session back on the list")}>Restore</button>
          : <>
            {!x.test && x.state === "probable" && <button className="btn" onClick={() => setAsk("confirmed")}>Confirm it is complete</button>}
            {!x.test && <button className={`btn ${x.state === "probable" ? "quiet" : ""}`} onClick={() => setAsk("process_now")}>Process now</button>}
            {x.test && <button className="btn" onClick={() => setAsk("try_out")}>Try it as a match</button>}
            <button className="btn quiet" onClick={() => setAsk("delete")}>Delete</button>
          </>}
        {!gone && !(x.download?.state === "running" && x.downloading) &&
          <button className="btn quiet" onClick={() => setAsk("download")}>Download</button>}
        <span className="muted small mono">{x.prefix}</span>
      </div>
      {edge && <Confirm title={`Run the edge stage on ${edge.c.camera}`} confirm="Make the edge game" busy={busy}
        onClose={() => setEdge(null)} onConfirm={runEdge}>
        <p>An edge game is made from this one recording ({edge.r.run}{edge.r.duration_s ? `, ${Math.round(edge.r.duration_s / 60)} min` : ""}) and
          its record is copied into the hub. Then, as for every edge record: the four whistles, the kit groups, the boxes. No box starts until you start it there.</p>
        <p className="muted small">The recording must hold the whole match: kick-off to full time. {x.test
          ? "The test upload itself stays as it is, and the match is still not processed; this is only its one camera."
          : "The session itself is not changed."}</p>
      </Confirm>}
      {ask === "download" ? <Confirm title="Download every camera's files to the laptop" confirm="Download" busy={busy}
        onClose={() => setAsk("")} onConfirm={fetchAll}>
        <p>Every file uploaded for this session — each camera's recordings and session.json — goes into a folder of
          D:\Gamescope\MobileRecordings, one folder per camera (camera_01, camera_02, …){size ? <>, about <b>{bytes(size)}</b></> : ""}.</p>
        <p className="muted small">It runs on your sign-in: if the sign-in ends, Download again carries on where it stopped. Nothing in the bucket is changed.</p>
      </Confirm>
      : ask === "delete" ? <Confirm title="Delete this session from the Console" confirm="Delete" busy={busy}
        onClose={() => setAsk("")} onConfirm={() => act("delete", {}, () => "Session deleted from the Console")}>
        <p>The session leaves this page and the Console stops reading it{x.test ? "" : "; it will not be processed"}. Its files in the capture bucket are not touched. “Show deleted” brings it back.</p>
      </Confirm>
      : ask && <Confirm title={ask === "confirmed" ? "Confirm the session is complete" : ask === "try_out" ? "Try this test upload as a match" : "Process this session now"}
        confirm={ask === "confirmed" ? "Confirm" : ask === "try_out" ? "Make the game" : "Process now"} busy={busy} onClose={() => setAsk("")} onConfirm={() => go(ask)}>
        <p>The game is made from the recordings uploaded so far, and they are copied into the hub. A camera that uploads later is not part of it.</p>
        {ask === "try_out" && <p className="muted small">No box starts until you start it on the game's Process tab. Nothing goes to the club app, and the phones are told nothing.</p>}
      </Confirm>}
    </Card>
  );
}

export default function PhonesPage() {
  const qc = useQueryClient();
  const say = useToast();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const [showGone, setShowGone] = useState(false);
  const q = useQuery({ queryKey: ["capture"], queryFn: () => get<any>("/api/capture/sessions"),
    refetchInterval: (qq) => (qq.state.data?.sessions?.some((x: any) => x.downloading) ? 3000 : 20000) });
  async function look() {
    setBusy(true); setErr(null);
    try {
      await post("/api/capture/look", {});
      await qc.invalidateQueries({ queryKey: ["capture"] });
      say("The bucket and its queue read", "ok");
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  async function auto(on: boolean) {
    setBusy(true); setErr(null);
    try {
      await put("/api/capture/auto", { on });
      await qc.invalidateQueries({ queryKey: ["capture"] });
      say(on ? "Complete matches now start by themselves" : "Matches wait for your click again", "ok");
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  const d = q.data;
  const all: any[] = d?.sessions ?? [];
  const gone = all.filter((x) => x.deleted_at).length;
  const shown = all.filter((x) => showGone || !x.deleted_at);
  const real = shown.filter((x) => !x.test), tests = shown.filter((x) => x.test);
  return (
    <Shell title={<b>Phones</b>} crumbs={<span>Full games uploaded by the capture app</span>}
      tools={d?.configured ? <button className="btn quiet" onClick={look} disabled={busy}>{busy ? "Looking…" : "Look now"}</button> : null}>
      {d?.configured && <label className="check small" style={{ marginBottom: 12 }}>
        <input type="checkbox" checked={d.environments.some((e: any) => e.auto)} disabled={busy} onChange={(e) => auto(e.target.checked)} /> Process
        and deliver complete matches by themselves. A match without a team sheet waits, and a match our checks hold is never sent.
      </label>}
      <ErrorNote error={err || q.error} />
      {q.isLoading ? <Loading /> : !d?.configured ?
        <Empty title="No capture bucket yet">Name the phones' bucket and its queue in <Link to="/settings">Settings</Link>.</Empty>
        : <>
          {real.length ? real.map((x: any) => <Session key={x.id} x={x} />)
            : <Empty title="No match uploaded yet">The queue is read every minute while someone is signed in; the whole bucket every hour.</Empty>}
          {tests.length > 0 && <>
            <h3 className="eyebrow" style={{ marginTop: 24 }}>Test uploads (capture-test/)</h3>
            <div className="note warn small" style={{ marginBottom: 12 }}>
              For testing only: these are shown so you can see how the capture app is doing. They are <b>never
              processed or delivered by themselves</b>. Try it as a match runs one through the whole pipeline by hand; Run edge
              copies one camera's record. Read every 5 minutes (Look now reads them at once).
            </div>
            {tests.map((x: any) => <Session key={x.id} x={x} />)}
          </>}
          {gone > 0 && <label className="check small" style={{ marginTop: 16 }}>
            <input type="checkbox" checked={showGone} onChange={(e) => setShowGone(e.target.checked)} /> Show deleted ({gone})
          </label>}
        </>}
    </Shell>
  );
}
