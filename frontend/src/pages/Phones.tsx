import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../lib/api";
import { ago, bytes, clock } from "../lib/format";
import { Shell } from "../components/Shell";
import { Card, Confirm, Empty, ErrorNote, Loading, Pill, useToast } from "../components/ui";

// The phones' uploads (capture-2): every session the capture app put in the capture bucket. A session whose cameras
// said `finished` becomes a game by itself; a probable one waits for Confirm; Process now goes on with what is there.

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
  const [ask, setAsk] = useState<"" | "confirmed" | "process_now">("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  async function go(how: string) {
    setBusy(true); setErr(null);
    try {
      const r = await post(`/api/capture/sessions/${x.id}/ready`, { how });
      say(`Game ${r.game} made; copying into the hub`, "ok");
      setAsk("");
      await qc.invalidateQueries({ queryKey: ["capture"] });
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  const title = x.home && x.away ? `${x.home} v ${x.away}` : `Session ${x.session_id}`;
  return (
    <Card title={<>{title}{x.test && <span className="muted small"> · test</span>}</>}
      hint={<>{x.kickoff ? clock(x.kickoff, true) : "no kickoff"} · {x.source === "fixture" ? "fixture" : "quick capture"}
        {x.expected ? ` · ${x.expected} cameras expected` : ""} · seen {ago(x.seen_at)}</>}
      right={<Pill state={STATE[x.state] ?? "idle"}>{WORD[x.state] ?? x.state}</Pill>}>
      <p className="small">{x.detail}{x.processing?.state && <span className="muted"> · the phones read: {x.processing.state}, “{x.processing.detail}”</span>}</p>
      <CameraTable cams={x.cameras} />
      {x.error && <div className="note bad small">{x.error}</div>}
      <ErrorNote error={err} />
      <div className="row" style={{ marginTop: 10 }}>
        {x.game ? <Link className="btn" to={`/games/${x.game}/source`}>Open game {x.game}</Link> : <>
          {x.state === "probable" && <button className="btn" onClick={() => setAsk("confirmed")}>Confirm it is complete</button>}
          <button className={`btn ${x.state === "probable" ? "quiet" : ""}`} onClick={() => setAsk("process_now")}>Process now</button>
        </>}
        <span className="muted small mono">{x.prefix}</span>
      </div>
      {ask && <Confirm title={ask === "confirmed" ? "Confirm the session is complete" : "Process this session now"}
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
  return (
    <Shell title={<b>Phones</b>} crumbs={<span>Full games uploaded by the capture app</span>}
      tools={d?.configured ? <button className="btn quiet" onClick={look} disabled={busy}>{busy ? "Looking…" : "Look now"}</button> : null}>
      <ErrorNote error={err || q.error} />
      {q.isLoading ? <Loading /> : !d?.configured ?
        <Empty title="No capture bucket yet">Name the phones' bucket and its queue in <Link to="/settings">Settings</Link>.</Empty>
        : !d.sessions.length ? <Empty title="No session yet">The queue is read every minute while someone is signed in; the whole bucket every hour.</Empty>
        : d.sessions.map((x: any) => <Session key={x.id} x={x} />)}
    </Shell>
  );
}
