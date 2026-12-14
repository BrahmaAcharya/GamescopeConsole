import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post, put } from "../../lib/api";
import { bytes } from "../../lib/format";
import { Card, Code, CopyButton, Drawer, ErrorNote, Field, Loading, Pill, Stat, useToast } from "../../components/ui";
import { StepList } from "./EdgeKit";

// A phones match's Process tab (capture-8): one click starts the boxes, and they do everything: each phone's halves, kits and
// pieces, then the phones joined, the ball, the videos, the app's files and the checks. One table of units for all phones.

const WHAT: Record<string, string> = { prep: "Halves and kits found", look: "How the phone moved", kit: "Kit table", edge: "Piece", link: "Half linked", match: "The phones joined" };

export default function PhoneMatch({ game }: { game: any }) {
  const qc = useQueryClient();
  const say = useToast();
  const [n, setN] = useState<number | null>(null);
  const [floor, setFloor] = useState(2);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const [open, setOpen] = useState<any>(null);
  const file = useRef<HTMLInputElement>(null);
  const q = useQuery({ queryKey: ["phones", game.slug], queryFn: () => get<any>(`/api/games/${game.slug}/phones`),
    refetchInterval: (x) => (x.state.data?.process?.state === "running" ? 15000 : 60000) });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorNote error={q.error} />;
  const d = q.data, p = d.process, pr = p?.progress || {}, res = pr.result;
  const boxes = n ?? Math.max(1, Math.min(d.max_boxes, Math.ceil(d.open_units / 2)));
  const refresh = () => { qc.invalidateQueries({ queryKey: ["phones", game.slug] }); qc.invalidateQueries({ queryKey: ["game", game.slug] }); };
  async function act(f: () => Promise<any>) {
    setBusy(true); setErr(null);
    try { await f(); refresh(); } catch (x) { setErr(x); } finally { setBusy(false); }
  }
  const start = () => act(async () => {
    const r: any = await post(`/api/games/${game.slug}/phones/process`, { boxes, on_demand: Math.min(floor, boxes), slots: 2 });
    say(`${r?.launched?.boxes ?? boxes} boxes are starting`, "ok");
  });
  const add = (f: File) => act(async () => {
    const r: any = await put(`/api/games/${game.slug}/phones/extras`, JSON.parse(await f.text()));
    say(r.missing.length ? `Added; still missing: ${r.missing.length}` : "Added; nothing is missing now", "ok");
  });
  return (
    <div className="stack">
      {!p && <Card title="What the app sent" hint="the match starts when nothing is missing" right={<Pill state={d.missing.length ? "warn" : "done"}>{d.missing.length ? "Not complete" : "Complete"}</Pill>}>
        <p className="small">{d.title}, filmed by {d.cameras} {d.cameras === 1 ? "phone" : "phones"}.</p>
        {d.missing.length > 0 && <ul className="small">{d.missing.map((x: string) => <li key={x}>{x.replace(/^camera_0/, "Camera ")}</li>)}</ul>}
        <div className="row"><button className="btn quiet" disabled={busy} onClick={() => file.current?.click()}>Add what is missing (a JSON file)</button>
          <input ref={file} type="file" accept=".json" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) add(f); }} /></div>
      </Card>}
      {res && <Card title="Result" right={<Pill state={res.ok ? "done" : "warn"}>{res.ok ? "May go to the app" : "Held"}</Pill>}>
        {res.held?.length > 0 && <><p className="small">Held back because:</p><ul className="small">{res.held.map((x: string) => <li key={x}>{x}</li>)}</ul></>}
        {res.look_at?.length > 0 && <><p className="small muted">Worth a look:</p><ul className="small muted">{res.look_at.map((x: string) => <li key={x}>{x}</li>)}</ul></>}
        <Files game={game} />
      </Card>}
      <Card title="Process" hint="every phone, then the match" right={p ? <Pill state={p.state}>{p.state}</Pill> : null}>
        {p && <div className="row" style={{ gap: 24 }}>
          <Stat v={`${pr.done ?? 0} / ${pr.units ?? "?"}`} k="units done" />
          <Stat v={pr.running ?? 0} k="at work" small={pr.lost ? `${pr.lost} lost, waiting for a box` : undefined} />
          <Stat v={pr.boxes_up ?? "—"} k="boxes up" />
          <Stat v={minutes(p.started_at, p.ended_at)} k={p.ended_at ? "from the click to the end" : "since the click"} />
        </div>}
        {p?.state !== "done" && <div className="row" style={{ gap: 8, alignItems: "end" }}>
          <Field label="Boxes"><input className="input" type="number" min={1} max={d.max_boxes} value={boxes} style={{ width: 80 }} onChange={(x) => setN(Math.max(1, parseInt(x.target.value || "1", 10)))} /></Field>
          <Field label="On-demand, at least"><input className="input" type="number" min={0} max={boxes} value={Math.min(floor, boxes)} style={{ width: 80 }} onChange={(x) => setFloor(Math.max(0, parseInt(x.target.value || "0", 10)))} /></Field>
          <button className="btn" disabled={busy || !d.copied || (!p && d.missing.length > 0)} onClick={start}>{busy ? "Starting…" : p ? "Add boxes" : "Start"}</button>
        </div>}
        {!d.copied && <p className="muted small">The recordings are still being copied (Footage).</p>}
        {p?.error && <div className={`note ${p.state === "failed" ? "bad" : "warn"} small`}>{p.error}</div>}
        {pr.boot_log && <Code text={pr.boot_log} />}
        <ErrorNote error={err} />
      </Card>
      {d.units.length > 0 && <Card title="Units" hint="click one for its steps">
        <table className="table">
          <thead><tr><th>Phone</th><th>What</th><th>State</th><th>Step</th><th>Minutes</th><th>Box</th></tr></thead>
          <tbody>{d.units.map((u: any) => {
            const one = u.uid === "match", [cam, ...rest] = u.uid.split("/");
            return <tr key={u.uid} onClick={() => setOpen(u)} style={{ cursor: "pointer" }}>
              <td>{one ? "all" : cam.replace("camera_0", "Camera ")}</td>
              <td>{WHAT[u.kind] || u.kind}{["edge", "link"].includes(u.kind) && <span className="mono small muted"> {rest.slice(1).join(" ")}</span>}</td>
              <td><Pill state={u.state === "lost" ? "warn" : u.state}>{u.state === "lost" ? "lost · waiting for a box" : u.state}{u.attempt > 1 ? ` · try ${u.attempt}` : ""}</Pill></td>
              <td>{u.state === "running" ? <>{u.step_name}{u.step_note && <span className="muted small"> — {u.step_note}</span>}</> : <span className="muted">—</span>}</td>
              <td>{u.minutes ?? "—"}</td>
              <td className="mono small">{u.instance || "—"}</td>
            </tr>;
          })}</tbody>
        </table>
      </Card>}
      {open && <Drawer title={<span className="mono">{open.uid}</span>} sub={open.state} onClose={() => setOpen(null)}>
        <StepList steps={open.steps} />
        {open.error && <div className="note warn small">{open.error}</div>}
      </Drawer>}
    </div>
  );
}

function minutes(a?: string, b?: string) {
  return a ? `${Math.round(((b ? Date.parse(b) : Date.now()) - Date.parse(a)) / 60000)} min` : "—";
}

function Files({ game }: { game: any }) {
  const q = useQuery({ queryKey: ["phones-files", game.slug], queryFn: () => get<any>(`/api/games/${game.slug}/phones/files`), staleTime: 3600_000 });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorNote error={q.error} />;
  const fs: any[] = q.data.files;
  const into = `D:\\Gamescope\\EdgeClips\\${game.slug}_app`;
  const script = ["$ProgressPreference = 'SilentlyContinue'", `New-Item -ItemType Directory -Force "${into}" | Out-Null`,
    ...fs.map((f) => `Invoke-WebRequest -Uri "${f.url}" -OutFile "${into}\\${f.name}"`)].join("\n");
  return <>
    <p className="small">The app's files (links last 6 hours):</p>
    <ul className="small">{fs.map((f) => <li key={f.name}><a href={f.url}>{f.name}</a> <span className="muted">{bytes(f.bytes)}</span></li>)}</ul>
    {fs.length > 0 && <div className="row"><CopyButton text={script} /><span className="muted small">PowerShell lines that fetch them all into {into}</span></div>}
  </>;
}
