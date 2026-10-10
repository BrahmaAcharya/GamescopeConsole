import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../../lib/api";
import { bytes, dateLong } from "../../lib/format";
import { BoxRun, useCatalog } from "../../components/BoxRun";
import { BoxesUp } from "../../components/BoxesUp";
import { Card, Confirm, ErrorNote, Field, Loading, Modal, Pill, useToast } from "../../components/ui";

const HALF = { h1: "First half", h2: "Second half" } as Record<string, string>;
const label = (game: any, h: string) => (game.role === "clip" ? "The clip" : HALF[h] || h);

export default function Ship({ game }: { game: any }) {
  const q = useQuery({ queryKey: ["delivery", game.slug], queryFn: () => get(`/api/games/${game.slug}/delivery`), refetchInterval: 20000, retry: false });
  const cat = useCatalog();
  if (q.isLoading) return <Loading what="Reading the hub's delivery folder" />;
  if (q.error) return <Card title="Ship"><ErrorNote error={q.error} /></Card>;
  const d = q.data;
  const live = (d.runs || []).find((r: any) => r.state === "running");
  return (
    <div className="stack">
      <Card title="Ship to the club's app" hint={game.role === "clip" ? "one fixture: the app shows the clip as a full game" : "one fixture per half: the app keeps one dataset per fixture"}>
        <p className="muted small">{game.role === "clip" ? "The clip goes up as its four 720p camera videos plus its dataset zip, on the fixture you created for it." : "Each half goes up as its four 720p camera videos plus its dataset zip."} Frame n of the dataset is frame n of every video. The upload runs on a small box in AWS; the app password is read there and never passes through the console.</p>
        <BoxesUp game={game} kind="deliver" skip={[live?.id]} />
        {live && <BoxRun run={live} stages={cat.data?.deliver?.filter((s: any) => s.code === "plan" || s.code === "upload") || []} />}
      </Card>
      <div className="grid">
        {d.halves.map((h: string) => <HalfCard key={h} game={game} half={h} d={d} />)}
      </div>
      {(d.deliveries || []).length > 0 && (
        <Card title="Deliveries" hint="every upload, with the app's receipts">
          <div className="table-wrap">
            <table className="t">
              <thead><tr><th>Half</th><th>Fixture</th><th>Dataset</th><th>State</th><th>Items</th><th>When</th></tr></thead>
              <tbody>{d.deliveries.map((x: any) => (
                <tr key={x.id}>
                  <td>{label(game, x.half)}</td><td className="mono small">{x.fixture_id}{x.fixture_title ? <div className="muted">{x.fixture_title}</div> : null}</td>
                  <td className="small">{x.dataset_key?.split("/").pop() || "—"}</td>
                  <td><Pill state={x.state} /></td>
                  <td className="small">{x.items.map((i: any) => <div key={i.id}><Pill state={i.state} /> {i.name}</div>)}</td>
                  <td className="muted small">{dateLong(x.created_at)}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          {d.deliveries.some((x: any) => x.items.some((i: any) => i.state === "unconfirmed")) && (
            <div className="note warn small"><b>Unconfirmed</b> means the app answered with an error after the file was sent, so there is no receipt. Check the fixture in the app before sending it again: the app may already hold it.</div>
          )}
        </Card>
      )}
    </div>
  );
}

function HalfCard({ game, half, d }: { game: any; half: string; d: any }) {
  const zips = d.hub.zips?.[half] || [];
  const zip = zips[zips.length - 1];
  const videos = Object.entries(d.hub.proxies || {}).filter(([n]) => n.endsWith(`_${half}.mp4`));
  const proved = videos.filter(([, v]: any) => v.proved).length;
  const shipped = (d.deliveries || []).filter((x: any) => x.half === half);
  const [fixture, setFixture] = useState(shipped[0]?.fixture_id || "");
  const [title, setTitle] = useState("");
  const [pick, setPick] = useState(false);
  const [ask, setAsk] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const qc = useQueryClient();
  const say = useToast();
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(fixture.trim());
  async function upload() {
    setBusy(true); setErr(null);
    try {
      await post(`/api/games/${game.slug}/delivery/upload`, { half, fixture_id: fixture.trim(), fixture_title: title || null });
      say("The upload box is starting", "ok");
      setAsk(false);
      qc.invalidateQueries({ queryKey: ["delivery", game.slug] });
    } catch (e) { setErr(e); setAsk(false); } finally { setBusy(false); }
  }
  return (
    <Card className="s6" title={label(game, half)} right={shipped.some((x: any) => x.state === "done") ? <Pill state="done">In the app</Pill> : shipped.length ? <Pill state={shipped[0].state} /> : <Pill state="waiting">Not shipped</Pill>}>
      <dl className="kv">
        <dt>Dataset</dt><dd>{zip ? <>{zip.name} · {bytes(zip.size)}{zips.length > 1 ? <span className="muted"> ({zips.length} versions)</span> : null}</> : <span className="muted">not built yet -- the fleet builds it when the half's last window is fused</span>}</dd>
        <dt>Videos</dt><dd>{videos.length ? `${proved} of ${videos.length} proved frame-exact · ${bytes(videos.reduce((a, [, v]: any) => a + (v.size || 0), 0))}` : <span className="muted">not made yet</span>}</dd>
      </dl>
      <Field label="Fixture" help="The match id from the app's fixture page (Copy ID)">
        <div className="row" style={{ flexWrap: "nowrap" }}>
          <input className={`input mono ${fixture && !uuid ? "bad" : ""}`} value={fixture} onChange={(e) => setFixture(e.target.value)} placeholder="e31cd761-ba8f-4bff-a750-f5ea8cb36ba2" />
          <button className="btn quiet sm" onClick={() => setPick(true)}>Pick…</button>
        </div>
      </Field>
      <ErrorNote error={err} />
      <div className="row"><button className="btn" disabled={!zip || !uuid} onClick={() => setAsk(true)}>Upload {label(game, half).toLowerCase()}</button></div>
      {pick && <PickFixture game={game} onClose={() => setPick(false)} onPick={(f: any) => { setFixture(f.fixture_id); setTitle(f.title || ""); setPick(false); }} />}
      {ask && (
        <Confirm title={`Upload ${label(game, half).toLowerCase()}`} confirm="Upload" busy={busy} onClose={() => setAsk(false)} onConfirm={upload}>
          <p>{videos.length} videos and <b>{zip?.name}</b> go to fixture <span className="mono">{fixture}</span>{title ? ` (${title})` : ""}. A small on-demand box does the upload and keeps a receipt for every accepted call; anything already received is skipped.</p>
          <p className="muted small">The app keeps one dataset per fixture: a later zip replaces this one.</p>
        </Confirm>
      )}
    </Card>
  );
}

function PickFixture({ game, onClose, onPick }: any) {
  const [pw, setPw] = useState("");
  const [list, setList] = useState<any[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  async function load() {
    setBusy(true); setErr(null);
    try { setList((await post(`/api/games/${game.slug}/delivery/fixtures`, { password: pw })).fixtures); setPw(""); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <Modal title="The club's fixtures waiting for videos" onClose={onClose} wide>
      {!list ? (
        <>
          <Field label="App password" help="Used for this one call and not kept"><input className="input" type="password" value={pw} onChange={(e) => setPw(e.target.value)} autoFocus autoComplete="off"
            onKeyDown={(e) => e.key === "Enter" && pw && load()} /></Field>
          <ErrorNote error={err} />
          <div className="row"><button className="btn" disabled={!pw || busy} onClick={load}>{busy ? "Asking the app…" : "List the fixtures"}</button></div>
        </>
      ) : list.length === 0 ? <p className="muted">No fixture is waiting for videos.</p> : (
        <table className="t"><thead><tr><th>Fixture</th><th>Teams</th><th>Date</th><th /></tr></thead>
          <tbody>{list.map((f) => (
            <tr key={f.fixture_id} className="click" onClick={() => onPick(f)}>
              <td>{f.title}<div className="mono small muted">{f.fixture_id}</div></td><td>{f.home_team_name} v {f.away_team_name}</td><td>{dateLong(f.start_date)}</td><td><button className="btn ghost sm">Use</button></td>
            </tr>
          ))}</tbody></table>
      )}
    </Modal>
  );
}
