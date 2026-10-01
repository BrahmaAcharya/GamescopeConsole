import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { get } from "../../lib/api";
import { ago, bytes, clock, dateLong, mins, shortArn } from "../../lib/format";
import { Card, Pill, Stat } from "../../components/ui";
import { UnitsChart } from "../../components/charts";

export default function Overview({ game }: { game: any }) {
  const mon = useQuery({ queryKey: ["monitor", game.slug], queryFn: () => get(`/api/games/${game.slug}/monitor`), refetchInterval: 20000 });
  const src = useQuery({ queryKey: ["source", game.slug], queryFn: () => get(`/api/games/${game.slug}/source`) });
  const act = useQuery({ queryKey: ["activity", game.slug], queryFn: () => get<any[]>(`/api/games/${game.slug}/activity?limit=8`) });
  const p = mon.data?.process;
  const s = src.data?.source;
  const join = game.stats?.join || {};
  const datasets = game.stats?.datasets || {};
  const units = p ? Object.values(p.totals as Record<string, number>).reduce((a: number, b: number) => a + b, 0) : 0;
  const allUnits = p ? p.windows.flatMap((w: any) => [...w.cams, w.fusion].filter(Boolean)) : [];
  return (
    <div className="grid">
      <Card className="s8" title="Processing" hint={p ? (p.state === "done" ? `finished ${dateLong(p.ended_at)}` : p.state) : "not started"}
        right={<Link className="btn ghost sm" to="process">Open the monitor</Link>}>
        {p ? (
          <>
            <UnitsChart units={allUnits} />
            <div className="stats">
              <Stat v={units} k="units" />
              <Stat v={p.windows.length} k="windows" />
              <Stat v={mins(p.elapsed)} k={p.state === "done" ? "first start to last done" : "elapsed"} />
              <Stat v={p.unit_hours.toFixed(1)} small="h" k="unit-hours" />
              <Stat v={p.state === "done" ? "Done" : p.eta.finish_in != null ? mins(p.eta.finish_in) : "—"} k={p.state === "done" ? "state" : "time left"} />
            </div>
          </>
        ) : <p className="muted">The fleet has not run for this game yet.</p>}
      </Card>

      <Card className="s4" title="Footage" hint="where it came from and where it went" right={<Link className="btn ghost sm" to="source">Source</Link>}>
        {s ? (
          <dl className="kv">
            <dt>Source</dt><dd>{s.kind === "drive" ? "Google Drive" : "Amazon S3"} · {({ service_account: "service account", oauth: "Drive owner's consent", legacy_ssm: "the existing Drive token", same_account: "our account", role: "client's role", keys: "access keys" } as any)[s.auth] || s.auth}</dd>
            <dt>{s.kind === "drive" ? "Folder" : "Bucket"}</dt><dd className="mono small">{s.kind === "drive" ? s.drive_root_folder_id : `s3://${s.s3_bucket}/${s.s3_prefix || ""}`}</dd>
            <dt>Cameras</dt><dd>{Object.entries(s.cams || {}).map(([c, v]: any) => `${c.replace("camera_", "cam ")}: ${v.dir}, ${v.chapters?.length} files`).join(" · ")}</dd>
            <dt>Size</dt><dd>{s.total_bytes ? bytes(s.total_bytes) : "—"}</dd>
            <dt>Destination</dt><dd className="mono small">{s.destination_bucket ? `s3://${s.destination_bucket}/${s.destination_prefix || ""}` : "—"}</dd>
            <dt>Copied</dt><dd>{s.files?.filter((f: any) => f.copied_at).length || 0} of {s.files?.length || 0} files</dd>
          </dl>
        ) : <p className="muted">No source yet. <Link to="source">Connect one</Link>.</p>}
      </Card>

      <Card className="s4" title="Identification" hint="what the datasets name">
        {Object.keys(datasets).length || Object.keys(join).length ? (
          <div className="col">
            {Object.entries(join).map(([half, j]: any) => (
              <div key={half} className="meter">
                <div className="mrow"><span>{half.replace(`${game.slug}_`, "").replace("h1", "First half").replace("h2", "Second half")}</span><b>{j.named} named of {j.players}</b></div>
                <div className="bar"><i style={{ width: `${Math.min(100, (100 * j.named) / Math.max(1, j.players))}%` }} /></div>
                <div className="muted small">{j.conflicts} name conflict{j.conflicts === 1 ? "" : "s"}{j.unclaimed_rows ? ` · ${j.unclaimed_rows.toLocaleString()} unclaimed rows` : ""}</div>
              </div>
            ))}
          </div>
        ) : <p className="muted">Numbers appear once a half's dataset is built.</p>}
      </Card>

      <Card className="s4" title="Runs" hint={`${mon.data?.runs?.length || 0} so far`}>
        <div className="col" style={{ gap: 6 }}>
          {(mon.data?.runs || []).slice().reverse().slice(0, 8).map((r: any) => (
            <div key={r.id} className="spread small">
              <span className="row" style={{ gap: 8 }}><Pill state={r.state} /><span>{r.label || r.kind}</span></span>
              <span className="muted tnum">{r.ended_at ? mins(r.elapsed) : r.started_at ? `since ${clock(r.started_at)}` : ""}</span>
            </div>
          ))}
          {!(mon.data?.runs || []).length && <span className="muted">Nothing has run yet.</span>}
        </div>
      </Card>

      <Card className="s4" title="Latest actions" right={<Link className="btn ghost sm" to="activity">All</Link>}>
        <div className="col" style={{ gap: 6 }}>
          {(act.data || []).map((a: any) => (
            <div key={a.id} className="spread small">
              <span><span className={a.outcome === "ok" ? "" : "team-red"}>{a.action}</span> <span className="muted">· {shortArn(a.actor)}</span></span>
              <span className="muted">{ago(a.at)}</span>
            </div>
          ))}
          {!(act.data || []).length && <span className="muted">No actions recorded.</span>}
        </div>
      </Card>
    </div>
  );
}
