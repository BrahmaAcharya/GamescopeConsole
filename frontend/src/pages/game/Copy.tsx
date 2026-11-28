import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../../lib/api";
import { bytes } from "../../lib/format";
import { BoxRun, useCatalog } from "../../components/BoxRun";
import { BoxesUp } from "../../components/BoxesUp";
import { DriveRefresh, DriveStop, driveStops, useDriveCheck } from "../../components/DriveCheck";
import { Card, Confirm, ErrorNote, Loading, Pill, useToast } from "../../components/ui";

export default function Copy({ game }: { game: any }) {
  const q = useQuery({ queryKey: ["ingest", game.slug], queryFn: () => get(`/api/games/${game.slug}/ingest`), refetchInterval: 15000 });
  const cat = useCatalog();
  const check = useDriveCheck(game.slug);
  const [ask, setAsk] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const qc = useQueryClient();
  const say = useToast();
  const nav = useNavigate();
  if (q.isLoading) return <Loading />;
  const d = q.data;
  const src = d.source;
  const copies = (d.runs || []).filter((r: any) => r.kind === "ingest" && r.params?.mode === "copy");
  const live = copies.find((r: any) => r.state === "running");
  const files = d.files || [];
  const total = files.reduce((a: number, f: any) => a + (f.size_bytes || 0), 0);
  const stopped = !live && driveStops(check.data);
  async function start() {
    setBusy(true); setErr(null);
    try {
      await post(`/api/games/${game.slug}/ingest`, { mode: "copy", drive_anyway: stopped });
      say("The copy box is starting", "ok");
      setAsk(false);
      qc.invalidateQueries({ queryKey: ["ingest", game.slug] });
      qc.invalidateQueries({ queryKey: ["game", game.slug] });
      qc.invalidateQueries({ queryKey: ["drive-check", game.slug] });
    } catch (e) { setErr(e); setAsk(false); } finally { setBusy(false); }
  }
  if (!src) return <Card title="Copy the footage"><p className="muted">Connect the footage source first.</p></Card>;
  if (src.kind === "s3") return (
    <Card title="Copy the footage" right={<button className="btn sm" onClick={() => nav(`/games/${game.slug}/calibration`)}>Next: calibration</button>}>
      <p>The footage is already in S3 (<span className="mono small">s3://{src.s3_bucket}/{src.s3_prefix}</span>). Nothing to copy: every step reads it in place.</p>
    </Card>
  );
  return (
    <div className="grid">
      <Card className="s7" title="Copy the footage to S3" hint={`${files.length} files${total ? ` · ${bytes(total)}` : ""}`}
        right={copies.some((r: any) => r.state === "done") ? <button className="btn sm" onClick={() => nav(`/games/${game.slug}/calibration`)}>Next: calibration</button> : null}>
        <p className="muted small">An ingest box copies every chapter from Drive to <span className="mono">s3://{src.destination_bucket}/{src.destination_prefix}</span> and checks each copy. One ingest box runs at a time, so cut the calibration clip before or after the copy, not during it.</p>
        <BoxesUp game={game} kind="ingest" skip={[live?.id]} />
        {stopped && (
          <DriveStop check={check.data} busy={check.isFetching} onRecheck={() => check.refetch()}>
            <button className="btn quiet sm" disabled={!src.copy_originals} onClick={() => setAsk(true)}>Copy anyway</button>
          </DriveStop>
        )}
        {!stopped && !live && <DriveRefresh check={check.data} busy={check.isFetching} onRecheck={() => check.refetch()} />}
        {live ?<BoxRun run={live} stages={(cat.data?.ingest || []).filter((s: any) => s.code === "census" || s.code === "copy")} /> : !stopped && (
          <div className="row">
            <button className="btn" disabled={!src.copy_originals} onClick={() => setAsk(true)}>Copy the footage</button>
            {!src.copy_originals && <span className="muted small">Copying is switched off on the Source tab: the windows will be cut straight from Drive.</span>}
          </div>
        )}
        <ErrorNote error={err} />
        {copies.filter((r: any) => r !== live).map((r: any) => <details key={r.id}><summary className="small" style={{ cursor: "pointer" }}><Pill state={r.state} /> {r.label} #{r.id}</summary><BoxRun run={r} stages={(cat.data?.ingest || []).slice(0, 2)} /></details>)}
      </Card>
      <Card className="s5" title="Files" hint="source → copy">
        <div className="table-wrap" style={{ maxHeight: 460, overflowY: "auto" }}>
          <table className="t">
            <thead><tr><th>Camera</th><th>File</th><th className="num">Size</th><th>Copy</th></tr></thead>
            <tbody>{files.map((f: any) => (
              <tr key={f.id}><td className="mono small">{f.camera}</td><td className="mono small">{f.name}</td><td className="num small">{bytes(f.size_bytes)}</td>
                <td>{f.copied_at ? <Pill state="done">Copied</Pill> : <span className="muted small">—</span>}</td></tr>
            ))}</tbody>
          </table>
        </div>
      </Card>
      {ask && <Confirm title="Copy the footage" confirm="Start the copy box" busy={busy} onClose={() => setAsk(false)} onConfirm={start}>
        <p>Launches one on-demand c6i.4xlarge ingest box. It reads the Drive secret, copies {files.length} files{total ? ` (${bytes(total)})` : ""}, verifies each one, then terminates itself.</p>
        <p className="muted small">The current pipeline code is pushed first, so the box runs exactly this checkout.</p>
      </Confirm>}
    </div>
  );
}
