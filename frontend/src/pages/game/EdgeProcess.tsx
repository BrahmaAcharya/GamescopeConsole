import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../../lib/api";
import { bytes } from "../../lib/format";
import { Card, Code, CopyButton, Drawer, ErrorNote, Field, Loading, Pill, Stat, useToast } from "../../components/ui";
import { StepList, useEdge } from "./EdgeKit";

// An edge record's Process tab (CV-TwoCamera twocam-23): N GPU boxes take the kit table, then the 5-minute chunks,
// then each half's link and viewer clip; one row per unit with its step. The clips are downloaded below, and what the
// occlusion tool is built from (the record with the phone's 4K tiles, edge/, every chunk's out.tar; 28 Nov).

export default function EdgeProcess({ game }: { game: any }) {
  const q = useEdge(game.slug);
  const [n, setN] = useState(4);
  const [floor, setFloor] = useState(1);              // on-demand boxes at least; the rest spot (twocam-32)
  const [slots, setSlots] = useState(2);              // units at once per box (twocam-32)
  const [picked, setPicked] = useState<string[] | null>(null);
  const [rulesOn, setRulesOn] = useState<string[] | null>(null);   // the occlusion rules (twocam-40): all by default
  const [slow, setSlow] = useState(true);                           // the number steps over the whole half
  const [v3, setV3] = useState(true);                               // the V3 shirt colour (CV-TwoCamera twocam-49)
  const [busy, setBusy] = useState(false);
  const [rlHalves, setRlHalves] = useState<string[] | null>(null);  // a re-link (CV-TwoCamera twocam-51): every half
  const [rlRules, setRlRules] = useState<string[] | null>(null);    // ... the number steps' rules, all by default
  const [rlSlow, setRlSlow] = useState(true);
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
  const allTypes: string[] = e.types?.process || [];
  const types = picked ?? allTypes;
  const allRules: { name: string; label: string }[] = e.occ_rules || [];
  const on = rulesOn ?? allRules.map((r) => r.name);
  const ruleLabel = (k: string) => allRules.find((r) => r.name === k)?.label || k;
  async function launch() {
    setBusy(true); setErr(null);
    try {
      const r: any = await post(`/api/games/${game.slug}/edge/process`, { boxes: n, types, on_demand: Math.min(floor, n),
        slots, rules: on, slow_link: slow, colour_v3: v3 });     // (the rules count at the first launch only: more boxes keep the match's)
      const started = r?.launched?.boxes ?? n;   // twocam-43: no more slots than units to run
      say(`${started} box(es) are starting` + (started < n ? ` (of ${n} asked: they take every unit there is to run)` : "")
        + ": on-demand up to the floor, spot where there is room, on-demand for the rest", "ok");
      qc.invalidateQueries({ queryKey: ["edge", game.slug] });
      qc.invalidateQueries({ queryKey: ["game", game.slug] });
    } catch (x) { setErr(x); } finally { setBusy(false); }
  }
  const linkRules: string[] = e.link_rules || [];
  const halfNames: string[] = (e.plan?.halves || []).map((h: any) => h.name);
  const rh = rlHalves ?? halfNames;
  const rr = rlRules ?? linkRules;
  const clipOf = (h: string) => (e.plan?.halves || []).find((x: any) => x.name === h)?.clip || h;
  async function relink() {
    setBusy(true); setErr(null);
    try {
      const r: any = await post(`/api/games/${game.slug}/edge/relink`, { halves: rh, rules: rr, slow_link: rlSlow,
        boxes: rh.length, types, on_demand: Math.min(floor, rh.length), slots });
      say(`Re-link round ${r?.relink?.round}: ${rh.join(", ")} on ${r?.launched?.boxes ?? rh.length} box(es)`, "ok");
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
            <Stat v={pr.boxes_up ?? "—"} k="boxes up" small={`${(p.instances || []).length} launched in all` + (p.markets ? ` · ${p.markets.spot} spot, ${p.markets["on-demand"]} on-demand` : ` · ${p.spot ? "spot" : "on-demand"}`)} />
          </div>
        )}
        <div className="row" style={{ gap: 8, alignItems: "end" }}>
          <Field label="Boxes"><input className="input" type="number" min={1} max={48} value={n} onChange={(x) => setN(Math.max(1, parseInt(x.target.value || "1", 10)))} style={{ width: 80 }} /></Field>
          <Field label="On-demand, at least"><input className="input" type="number" min={0} max={n} value={Math.min(floor, n)} onChange={(x) => setFloor(Math.max(0, parseInt(x.target.value || "0", 10)))} style={{ width: 80 }} /></Field>
          <Field label="Units at once per box"><select className="input" value={slots} onChange={(x) => setSlots(parseInt(x.target.value, 10))}>
            {[1, 2, 3].map((k) => <option key={k} value={k}>{k}</option>)}</select></Field>
          <button className="btn" disabled={!ready || busy || p?.state === "done" || !types.length} onClick={launch}>{p ? "Add boxes" : "Start"}</button>
        </div>
        {e.open_units != null && <div className="muted small">{e.open_units} unit(s) for a new box to take now
          {e.open_units > 0 ? ` -- ${Math.ceil(e.open_units / slots)} box(es) at ${slots} at a time take them all (an xlarge takes one); more are not started` : ""}.</div>}
        <div className="row small" style={{ gap: 10, flexWrap: "wrap" }}>
          <span className="muted">Box types, tried in this order in every zone (spot: the cheapest first):</span>
          {allTypes.map((t) => <label key={t} style={{ display: "flex", gap: 4, alignItems: "center" }}>
            <input type="checkbox" checked={types.includes(t)} onChange={(x) => setPicked(x.target.checked ? allTypes.filter((y) => y === t || types.includes(y)) : types.filter((y) => y !== t))} /> <span className="mono">{t}</span></label>)}
        </div>
        {!p ? (
          <div className="small" style={{ display: "grid", gap: 4 }}>
            <span className="muted">The match's rules, fixed when it starts (CV-TwoCamera occlusion/rules.py):</span>
            <div className="row" style={{ gap: 10, flexWrap: "wrap" }}>
              {allRules.map((r) => <label key={r.name} style={{ display: "flex", gap: 4, alignItems: "center" }}>
                <input type="checkbox" checked={on.includes(r.name)} onChange={(x) => setRulesOn(x.target.checked ? allRules.map((y) => y.name).filter((y) => y === r.name || on.includes(y)) : on.filter((y) => y !== r.name))} /> {r.label}</label>)}
            </div>
            <label style={{ display: "flex", gap: 4, alignItems: "center" }}>
              <input type="checkbox" checked={slow} onChange={(x) => setSlow(x.target.checked)} /> The numbers over the whole half (the slow link: about 2-3 min a half, estimated; off: about 1 min)</label>
            <label style={{ display: "flex", gap: 4, alignItems: "center" }}>
              <input type="checkbox" checked={v3} onChange={(x) => setV3(x.target.checked)} /> The V3 shirt colour (lightness weighted half as much again: a shirt in sunlight keeps its kit)</label>
          </div>
        ) : (
          <div className="muted small">{p.rules
            ? <>Rules: {p.rules.occlusion.length ? p.rules.occlusion.map(ruleLabel).join(" · ") : "no occlusion rule"}; the link {p.rules.slow_link ? "slow (the numbers over the whole half)" : "fast"}; the shirt colour {(p.rules.lightness_weight ?? 1) !== 1 ? "V3" : "as before"}.</>
            : "Rules: none recorded (started before 19 Nov): every occlusion rule off, the fast link."}</div>
        )}
        <p className="muted small">The first boxes up to the on-demand floor are on-demand; the rest are spot, spread one per type and zone (the likeliest to have room first, by AWS's placement score), and on-demand where no spot has room. A reclaimed spot box's unit is taken by another box. An xlarge box runs one unit at a time; a 2xlarge runs the number chosen.</p>
        {p?.notes?.length > 0 && <div className="muted small">Last launch: {p.notes.slice(-4).join(" · ")}</div>}
        {p?.error && <div className={`note ${p.state === "failed" ? "bad" : "warn"} small`}>{p.error}</div>}
        {pr.boot_log && <Code text={pr.boot_log} />}
        {err && <ErrorNote error={err} />}
      </Card>
      {p && (
        <Card title="Re-link" hint="link a processed half again with other rules -- its chunks are not run again">
          <div className="row small" style={{ gap: 10, flexWrap: "wrap" }}>
            <span className="muted">Halves:</span>
            {halfNames.map((h) => <label key={h} style={{ display: "flex", gap: 4, alignItems: "center" }}>
              <input type="checkbox" checked={rh.includes(h)} onChange={(x) => setRlHalves(x.target.checked ? halfNames.filter((y) => y === h || rh.includes(y)) : rh.filter((y) => y !== h))} /> <span className="mono">{h}</span></label>)}
          </div>
          <div className="row small" style={{ gap: 10, flexWrap: "wrap" }}>
            <span className="muted">The rules that act in a link:</span>
            {linkRules.map((k) => <label key={k} style={{ display: "flex", gap: 4, alignItems: "center" }}>
              <input type="checkbox" checked={rr.includes(k)} onChange={(x) => setRlRules(x.target.checked ? linkRules.filter((y) => y === k || rr.includes(y)) : rr.filter((y) => y !== k))} /> {ruleLabel(k)}</label>)}
            <label style={{ display: "flex", gap: 4, alignItems: "center" }}>
              <input type="checkbox" checked={rlSlow} onChange={(x) => setRlSlow(x.target.checked)} /> The numbers over the whole half (the slow link)</label>
          </div>
          <div className="row" style={{ gap: 8, alignItems: "center" }}>
            <button className="btn" disabled={busy || !rh.length || !types.length || units.some((u: any) => u.kind === "link" && u.state === "running")} onClick={relink}>Re-link {rh.length} half(s)</button>
            <span className="muted small">one box per half</span>
          </div>
          <p className="muted small">Each chosen half's link runs again on its chunks as they are: only the rules of the steps a link runs act in it -- the numbers, the last-step fill, the few-frame reads (the others act inside the chunks and need a new run). The new clips are named &lt;clip&gt;_r2, _r3, ...; every earlier clip is kept.</p>
          {(p.relinks || []).length > 0 && <div className="small" style={{ display: "grid", gap: 2 }}>
            {(p.relinks || []).map((d: any) => <span key={d.round} className="muted">Round {d.round}: {d.halves.join(", ")} -- {d.rules.occlusion.length ? d.rules.occlusion.map(ruleLabel).join(" · ") : "no rule"}; the link {d.rules.slow_link ? "slow" : "fast"}; clips {d.halves.map((h: string) => `${clipOf(h)}_r${d.round}`).join(", ")}</span>)}
          </div>}
        </Card>
      )}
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
      {p?.state === "done" && <ToolFiles game={game} />}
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

/** What the occlusion tool (D:\Gamescope\OcclusionHandler) builds a half's recording from, on this laptop: the record
 *  (the phone's 4K tiles in the mosaic, coords.jsonl, proxy.mp4), edge/ (the plan, the kit table, the rules) and every
 *  chunk's out.tar. Asked on a click: it lists the hub and makes a link per file. */
function ToolFiles({ game }: { game: any }) {
  const [rec, setRec] = useState(`D:\\Gamescope\\MobileRecordings\\${game.slug}_record`);
  const [store, setStore] = useState(`D:\\Gamescope\\EdgeClips\\${game.slug}_store`);
  const [asked, setAsked] = useState(false);
  const qs = new URLSearchParams({ record_dest: rec, store_dest: store });
  const q = useQuery({ queryKey: ["edge-tool-files", game.slug, rec, store], enabled: asked,
    queryFn: () => get(`/api/games/${game.slug}/edge/tool-files?${qs}`) });
  const d = q.data;
  const total = d ? d.groups.reduce((a: number, g: any) => a + g.bytes, 0) : 0;
  return (
    <Card title="For the occlusion tool" hint="the record with the phone's 4K tiles, the plan, the kit table, every chunk's out.tar">
      <p className="muted small">The occlusion tool builds each half's recording on this laptop from these files (unpack the chunks, run the link here, write the recording). The viewer also takes the record, for a read's 4K tile and the ball.</p>
      <div className="form">
        <Field label="The record into"><input className="input mono" value={rec} onChange={(x) => setRec(x.target.value)} /></Field>
        <Field label="The plan, kit and chunks into"><input className="input mono" value={store} onChange={(x) => setStore(x.target.value)} /></Field>
      </div>
      {!asked ? <div className="row"><button className="btn sm" onClick={() => setAsked(true)}>Make the download</button></div>
        : q.isLoading ? <Loading what="Listing the hub" /> : q.error ? <ErrorNote error={q.error} /> : (
        <div className="stack">
          <ul className="small">{d.groups.map((g: any) => (
            <li key={g.key}>{g.what}: {g.count} file{g.count === 1 ? "" : "s"}{g.bytes ? ` · ${bytes(g.bytes)}` : ""}
              {g.missing.length > 0 && <span className="muted"> -- not in the hub: {g.missing.join(", ")}</span>}</li>
          ))}</ul>
          {d.script ? <>
            <p className="small">Run this in PowerShell ({bytes(total)} in all; the links last 6 hours; a file already there at its size is skipped, so run it again if it stops):</p>
            <Code text={d.script} /><CopyButton text={d.script} />
            {d.viewer && <><p className="small">The viewer with the record (a read's picture opens the phone's 4K tile):</p><Code text={d.viewer} /></>}
          </> : <p className="muted small">Nothing to download yet.</p>}
        </div>
      )}
    </Card>
  );
}
