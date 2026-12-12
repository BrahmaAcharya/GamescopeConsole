import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../lib/api";
import { ago, bytes, clock } from "../lib/format";
import { Shell } from "../components/Shell";
import { Card, Confirm, Empty, ErrorNote, Loading, Pill, useToast } from "../components/ui";

// The phones' uploads (capture-2): every session the capture app put in the capture bucket. A session whose cameras
// said `finished` becomes a game by itself; a probable one waits for Confirm; Process now goes on with what is there.
// capture-4: the app team's test uploads (capture-test/) in a section of their own, shown only, never processed; any
// session without a game can be deleted from the Console (its files in the bucket stay) and restored.

const STATE: Record<string, string> = { waiting: "idle", probable: "warn", ready: "done" };
const WORD: Record<string, string> = { waiting: "Waiting", probable: "Probably complete", ready: "Ready" };

export function CameraTable({ cams }: { cams: any[] }) {
  if (!cams.length) return <p className="muted small">No camera registered yet.</p>;
  return (
    <div className="table-wrap">
      <table className="t">
        <thead><tr><th>Camera</th><th>Phone</th><th>Recording</th><th>Started</th><th>Length</th><th>Size</th><th>State</th></tr></thead>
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
          </tr>
        )))}</tbody>
      </table>
    </div>
  );
}

function Session({ x }: { x: any }) {
  const qc = useQueryClient();
  const say = useToast();
  const [ask, setAsk] = useState<"" | "confirmed" | "process_now" | "delete">("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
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
  const title = x.home && x.away ? `${x.home} v ${x.away}` : `Session ${x.session_id}`;
  const gone = !!x.deleted_at;
  return (
    <Card title={<>{title}{x.test && <> <Pill state="warn">Test only · never processed</Pill></>}</>}
      hint={<>{x.kickoff ? clock(x.kickoff, true) : "no kickoff"} · {x.source === "fixture" ? "fixture" : "quick capture"}
        {x.expected ? ` · ${x.expected} cameras expected` : ""} · seen {ago(x.seen_at)}
        {gone && <> · deleted {ago(x.deleted_at)}</>}</>}
      right={gone ? <Pill state="idle">Deleted</Pill> : <Pill state={STATE[x.state] ?? "idle"}>{WORD[x.state] ?? x.state}</Pill>}>
      <p className="small">{x.detail}{x.processing?.state && <span className="muted"> · the phones read: {x.processing.state}, “{x.processing.detail}”</span>}</p>
      <CameraTable cams={x.cameras} />
      {x.error && <div className="note bad small">{x.error}</div>}
      <ErrorNote error={err} />
      <div className="row" style={{ marginTop: 10 }}>
        {x.game ? <Link className="btn" to={`/games/${x.game}/source`}>Open game {x.game}</Link>
          : gone ? <button className="btn quiet" disabled={busy} onClick={() => act("restore", {}, () => "Session back on the list")}>Restore</button>
          : <>
            {!x.test && x.state === "probable" && <button className="btn" onClick={() => setAsk("confirmed")}>Confirm it is complete</button>}
            {!x.test && <button className={`btn ${x.state === "probable" ? "quiet" : ""}`} onClick={() => setAsk("process_now")}>Process now</button>}
            <button className="btn quiet" onClick={() => setAsk("delete")}>Delete</button>
          </>}
        <span className="muted small mono">{x.prefix}</span>
      </div>
      {ask === "delete" ? <Confirm title="Delete this session from the Console" confirm="Delete" busy={busy}
        onClose={() => setAsk("")} onConfirm={() => act("delete", {}, () => "Session deleted from the Console")}>
        <p>The session leaves this page and the Console stops reading it{x.test ? "" : "; it will not be processed"}. Its files in the capture bucket are not touched. “Show deleted” brings it back.</p>
      </Confirm>
      : ask && <Confirm title={ask === "confirmed" ? "Confirm the session is complete" : "Process this session now"}
        confirm={ask === "confirmed" ? "Confirm" : "Process now"} busy={busy} onClose={() => setAsk("")} onConfirm={() => go(ask)}>
        <p>The game is made from the recordings uploaded so far, and they are copied into the hub. A camera that uploads later is not part of it.</p>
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
  const q = useQuery({ queryKey: ["capture"], queryFn: () => get<any>("/api/capture/sessions"), refetchInterval: 20000 });
  async function look() {
    setBusy(true); setErr(null);
    try {
      await post("/api/capture/look", {});
      await qc.invalidateQueries({ queryKey: ["capture"] });
      say("The bucket and its queue read", "ok");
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
      <ErrorNote error={err || q.error} />
      {q.isLoading ? <Loading /> : !d?.configured ?
        <Empty title="No capture bucket yet">Name the phones' bucket and its queue in <Link to="/settings">Settings</Link>.</Empty>
        : <>
          {real.length ? real.map((x: any) => <Session key={x.id} x={x} />)
            : <Empty title="No match uploaded yet">The queue is read every minute while someone is signed in; the whole bucket every hour.</Empty>}
          {tests.length > 0 && <>
            <h3 className="eyebrow" style={{ marginTop: 24 }}>Test uploads (capture-test/)</h3>
            <div className="note warn small" style={{ marginBottom: 12 }}>
              For testing only: these are shown so you can see how the capture app is doing. They are <b>never processed</b> —
              no game is made and nothing is copied. Read every 5 minutes (Look now reads them at once).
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
