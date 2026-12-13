import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../../lib/api";
import { bytes, clock } from "../../lib/format";
import { Card, ErrorNote, Loading, Pill, Stat, useToast } from "../../components/ui";
import { CameraTable } from "../Phones";

// A phones game's footage (capture-2): the session it was made from and the copy into the hub. Also the Footage and
// Copy tabs of an edge game made from one recording of a session (capture-6).
export default function PhoneFootage({ game }: { game: any }) {
  const qc = useQueryClient();
  const say = useToast();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const q = useQuery({ queryKey: ["capture", game.slug], queryFn: () => get<any>(`/api/games/${game.slug}/capture`),
    refetchInterval: (qq) => (qq.state.data?.copy?.state === "running" || qq.state.data?.copy?.state === "planned" ? 3000 : 30000) });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorNote error={q.error} />;
  const d = q.data, x = d.session, c = d.copy, p = c?.progress || {};
  const edge = game.role === "edge";
  const of: any[] = [...new Set<string>((d.files || []).map((f: any) => f.camera))];
  const cams = edge ? (x?.cameras || []).filter((k: any) => of.includes(k.camera)) : x?.cameras || [];
  async function again() {
    setBusy(true); setErr(null);
    try {
      await post(`/api/games/${game.slug}/capture/copy`, {});
      say("Copying again; files already in the hub are kept", "ok");
      await qc.invalidateQueries({ queryKey: ["capture", game.slug] });
      await qc.invalidateQueries({ queryKey: ["game", game.slug] });
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <>
      <Card title={edge ? "The phone's recording" : "The session"} hint={x ? edge ? <>{x.home && x.away ? `${x.home} v ${x.away}` : x.session_id}{x.test ? " · a test upload" : ""} · one camera of it</> : <>{x.home && x.away ? `${x.home} v ${x.away}` : x.session_id} · ready: {x.ready_how === "finished" ? "the cameras said finished" : x.ready_how === "confirmed" ? "confirmed by the operator" : "processed now"} {x.ready_at ? clock(x.ready_at, true) : ""}</> : null}
        right={<Link className="btn quiet" to="/phones">All sessions</Link>}>
        {x ? <CameraTable cams={cams} /> : <p className="muted">No session.</p>}
        {!edge && x?.processing?.state && <p className="small muted" style={{ marginTop: 8 }}>The phones read: {x.processing.state}, “{x.processing.detail}”.</p>}
      </Card>
      <Card title="Copy into the hub" hint="server-side, sizes checked against each manifest"
        right={c && <Pill state={c.state}>{c.state === "done" ? "Done" : c.state === "failed" ? "Failed" : c.state === "running" ? "Copying" : "Queued"}</Pill>}>
        {!c ? <p className="muted">Not started.</p> : <>
          <div className="stats">
            <Stat v={`${p.files_done ?? 0} / ${p.files ?? "?"}`} k="files" />
            <Stat v={bytes(p.bytes_done ?? 0)} k={`of ${bytes(p.bytes ?? 0)}`} />
          </div>
          {p.current && <p className="small mono">{p.current}</p>}
          {c.error && <div className="note bad small">{c.error}</div>}
          <ErrorNote error={err} />
          {(c.state === "failed" || (c.state === "running" && !d.copying)) &&
            <div className="row"><button className="btn" onClick={again} disabled={busy}>{busy ? "Starting…" : "Copy again"}</button>
              <span className="muted small">a file already in the hub at the right size is not copied again</span></div>}
        </>}
      </Card>
      {edge ? <Card title="What comes next">
        <p className="small muted">Read the four whistles off this camera's proxy.mp4 (Download on the Phones page puts it on the laptop), then the kit groups and the boxes.</p>
        <div className="row"><Link className={`btn ${c?.state === "done" ? "" : "quiet"}`} to={`/games/${game.slug}/marks`}>Next: the whistles</Link></div>
      </Card> : <Card title="What comes next" hint="not built yet">
        <p className="small muted">Calibration from each phone's 4K clip, the whistles, kit colours matched between the cameras, each camera's edge chain and the join.</p>
      </Card>}
    </>
  );
}
