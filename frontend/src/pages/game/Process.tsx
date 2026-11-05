import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../../lib/api";
import { clock, hm, mins, money, untilMin } from "../../lib/format";
import { BarList, BoxesCurve, UnitsChart } from "../../components/charts";
import { Card, Confirm, Drawer, ErrorNote, Field, Loading, Pill, Stat, useToast } from "../../components/ui";
import { IRefresh } from "../../components/icons";
import { DeadLetters } from "../../components/DeadLetters";

export const phaseName = (game: any, h: string) => game?.role === "clip" ? "Clip" : game?.role === "sample"
  ? (h === "h1" ? "Early stretch" : "Late stretch") : (h === "h1" ? "First half" : "Second half");

export default function Process({ game }: { game: any }) {
  const mon = useQuery({ queryKey: ["monitor", game.slug], queryFn: () => get(`/api/games/${game.slug}/monitor`), refetchInterval: 15000 });
  const qc = useQueryClient();
  const say = useToast();
  const [sel, setSel] = useState<any>(null);
  const [syncing, setSyncing] = useState(false);
  if (mon.isLoading) return <Loading what="Reading the fleet" />;
  const p = mon.data?.process;
  const running = p && p.state !== "done";
  async function syncNow() {
    setSyncing(true);
    try { await post(`/api/games/${game.slug}/sync`); await qc.invalidateQueries({ queryKey: ["monitor", game.slug] }); say("Up to date", "ok"); }
    catch (e: any) { say(e.message, "bad"); } finally { setSyncing(false); }
  }
  return (
    <div className="stack">
      {p && <Summary p={p} onSync={syncNow} syncing={syncing} />}
      {p && <DeadLetters match={game.slug} />}
      <Provision game={game} p={p} collapsed={!!p && p.state === "done"} />
      {p ? (
        <>
          <Card title="Windows" hint="each window: four camera units, then one fusion unit -- click for every step"
            right={<span className="legend"><span style={{ ["--c" as any]: "var(--good)" }}>done</span><span style={{ ["--c" as any]: "var(--accent)" }}>running</span><span style={{ ["--c" as any]: "var(--line-soft)", ["--b" as any]: "var(--line)" }}>waiting</span><span style={{ ["--c" as any]: "var(--bad)" }}>failed</span></span>}>
            <WindowGrid game={game} p={p} onPick={setSel} />
            {p.data.length > 0 && (
              <div className="stack" style={{ gap: 6 }}>
                <div className="eyebrow">Per half</div>
                {p.data.map((u: any) => (
                  <div key={u.uid} className="spread small" style={{ padding: "4px 6px" }}>
                    <span className="row"><Pill state={u.state} /> Build the {phaseName(game, u.window).toLowerCase()}'s dataset{RETRY_STATES.includes(u.state) && <RetryButton u={u} />}</span>
                    <span className="muted tnum">{u.state === "done" ? (u.zip_key || "").split("/").pop() : u.eta_end ? `ready ${clock(u.eta_end)}` : "after the half's last window"}</span>
                  </div>
                ))}
              </div>
            )}
          </Card>
          <div className="grid">
            <Card className="s8" title="Units running" hint="over the run"><UnitsChart units={p.windows.flatMap((w: any) => [...w.cams, w.fusion].filter(Boolean))} /></Card>
            <Card className="s4" title="Where the time goes" hint="median minutes per step, this run">
              <StepTimes p={p} />
            </Card>
          </div>
        </>
      ) : <Card title="Processing"><p className="muted">Cut the game on the Plan tab first: the cut queues every camera unit, then start the fleet here.</p></Card>}
      {sel && <UnitDrawer w={sel} onClose={() => setSel(null)} />}
    </div>
  );
}

function Summary({ p, onSync, syncing }: { p: any; onSync: () => void; syncing: boolean }) {
  const total = Object.values(p.totals as Record<string, number>).reduce((a, b) => a + b, 0);
  const done = p.totals.done || 0, run = p.totals.running || 0, lost = p.totals.lost || 0, bad = (p.totals.failed || 0) + (p.totals.interrupted || 0) + lost;
  const left = p.eta?.finish_at ? untilMin(p.eta.finish_at) : null;
  return (
    <Card title={<>Processing <Pill state={p.state} /></>} hint={p.started_at ? `started ${clock(p.started_at, true)}` : "waiting for boxes"}
      right={<button className="btn quiet sm" onClick={onSync} disabled={syncing}><IRefresh />{syncing ? "Reading S3…" : "Refresh now"}</button>}>
      <div className="stats">
        <Stat v={mins(p.elapsed)} k={p.state === "done" ? "start to finish" : "elapsed"} />
        <Stat v={p.state === "done" ? "—" : left != null ? mins(left) : p.eta.boxes ? "—" : "no boxes"} k={p.state === "done" ? "time left" : p.eta.finish_at ? `finishes about ${clock(p.eta.finish_at)}` : "time left"} />
        <Stat v={`${done}/${total}`} k="units done" />
        <Stat v={run} k={`running on ${p.boxes.length} boxes`} />
        <Stat v={p.unit_hours.toFixed(1)} small="h" k="unit-hours so far" />
        {bad > 0 && <Stat v={<span style={{ color: "var(--bad-ink)" }}>{bad}</span>} k="failed, interrupted or lost" />}
      </div>
      <div className="bar" aria-label="progress">
        <i className="ok" style={{ width: `${(100 * done) / Math.max(1, total)}%` }} />
        <i className="run" style={{ width: `${(100 * run) / Math.max(1, total)}%` }} />
        <i className="bad" style={{ width: `${(100 * bad) / Math.max(1, total)}%` }} />
      </div>
      {lost > 0 && <div className="note warn small">{lost === 1 ? "One unit has" : `${lost} units have`} stopped answering: the box is gone or stuck. A running box picks each one up within 10 minutes; if none is running, start one below. Retry sends it back at once.</div>}
      {p.state !== "done" && p.eta.boxes === 0 && <div className="note warn small">No unit is running. Start the fleet below; the queued units wait for it.</div>}
    </Card>
  );
}

function lane(u: any) {
  if (!u) return null;
  return (
    <div className="lane" title={`${u.uid}: ${u.state}${u.current_name ? ` -- ${u.current_name}` : ""}`}>
      {u.steps.map((s: any) => {
        const cls = s.state === "done" ? "done" : s.state === "running" ? "running" : s.state === "failed" ? "failed" : "";
        const pct = s.state === "running" && s.expected ? Math.min(100, (100 * (s.minutes || 0)) / s.expected) : 0;
        return <i key={s.code} className={`${cls} ${u.late && s.state === "running" ? "late" : ""}`} style={{ ["--p" as any]: `${pct}%` }} />;
      })}
    </div>
  );
}

function WindowGrid({ p, onPick, game }: { p: any; onPick: (w: any) => void; game?: any }) {
  const cams = useMemo(() => Array.from(new Set(p.windows.flatMap((w: any) => w.cams.map((c: any) => c.camera)))).sort() as string[], [p]);
  let lastHalf = "";
  return (
    <div className="wins">
      <div className="wrow head"><span>Window</span>{cams.slice(0, 4).map((c) => <span key={c}>{c.replace("camera_", "Camera ")}</span>)}<span>Fusion</span><span style={{ textAlign: "right" }}>Ready</span></div>
      {p.windows.map((w: any) => {
        const head = w.half.slice(0, 2) !== lastHalf;
        lastHalf = w.half.slice(0, 2);
        return (
          <div key={w.name}>
            {head && <div className="eyebrow" style={{ padding: "10px 6px 4px" }}>{phaseName(game, lastHalf)}</div>}
            <div className="wrow" onClick={() => onPick(w)} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Enter" && onPick(w)}>
              <span className="wn">{w.name.replace(/^[a-z0-9]+_/, "")}</span>
              {cams.slice(0, 4).map((c) => <span key={c}>{lane(w.cams.find((x: any) => x.camera === c))}</span>)}
              <span>{lane(w.fusion)}</span>
              <span className="eta">{w.state === "done" ? <span style={{ color: "var(--good-ink)" }}>done</span> : w.state === "lost" ? <span style={{ color: "var(--bad-ink)" }}>lost</span> : w.ready_eta ? clock(w.ready_eta) : "—"}</span>
            </div>
          </div>
        );
      })}
    </div>
  );
}

function StepTimes({ p }: { p: any }) {
  const rows = useMemo(() => {
    const by: Record<string, number[]> = {};
    const names: Record<string, string> = {};
    for (const w of p.windows) for (const u of [...w.cams, w.fusion].filter(Boolean)) for (const s of u.steps) {
      if (s.state === "done" && s.minutes) { (by[s.code] ||= []).push(s.minutes); names[s.code] = s.name; }
    }
    return Object.entries(by).map(([c, v]) => { const x = [...v].sort((a, b) => a - b); return [names[c], x[Math.floor(x.length / 2)]] as [string, number]; })
      .sort((a, b) => b[1] - a[1]).slice(0, 9);
  }, [p]);
  if (!rows.length) return <p className="muted small">Times appear as steps finish.</p>;
  return <BarList rows={rows} fmt={(v) => mins(v)} />;
}

function UnitDrawer({ w, onClose }: { w: any; onClose: () => void }) {
  const units = [...w.cams, w.fusion].filter(Boolean);
  const [pick, setPick] = useState(units.find((u: any) => u.state === "running")?.uid || units[0]?.uid);
  const u = units.find((x: any) => x.uid === pick);
  return (
    <Drawer title={<>Window <span className="mono">{w.name}</span></>} sub={`${w.half} · ${(w.time || []).join(" – ")} · ${w.frames.toLocaleString()} frames`} onClose={onClose}>
      <div className="seg">{units.map((x: any) => <button key={x.uid} className={x.uid === pick ? "on" : ""} onClick={() => setPick(x.uid)}>
        {x.kind === "camera" ? x.camera.replace("camera_", "Camera ") : "Fusion"} {x.state === "done" ? "✓" : x.state === "running" ? "•" : ["failed", "lost"].includes(x.state) ? "!" : ""}</button>)}</div>
      {u && <UnitDetail u={u} />}
    </Drawer>
  );
}

const RETRY_STATES = ["failed", "interrupted", "lost"];

function RetryButton({ u }: { u: any }) {
  const [busy, setBusy] = useState(false);
  const say = useToast();
  const qc = useQueryClient();
  return <button className="btn sm" disabled={busy} onClick={async () => {
    setBusy(true);
    try { await post(`/api/units/${u.id}/retry`); say("Back on the queue", "ok"); qc.invalidateQueries({ queryKey: ["monitor"] }); } catch (e: any) { say(e.message, "bad"); } finally { setBusy(false); }
  }}>Retry this unit</button>;
}

function UnitDetail({ u }: { u: any }) {
  const [log, setLog] = useState<string | null>(null);
  const say = useToast();
  useEffect(() => setLog(null), [u.uid]);
  return (
    <div className="stack">
      <div className="spread">
        <div className="row"><Pill state={u.state} /><span className="muted small">{u.itype || "box type —"}{u.market ? ` · ${u.market}` : ""}{u.instance_id ? ` · ${u.instance_id}` : ""}{u.attempt > 1 ? ` · attempt ${u.attempt}` : ""}</span></div>
        <span className="muted small tnum">{u.elapsed != null ? `${mins(u.elapsed)} of about ${mins(u.expected)}` : `about ${mins(u.expected)}`}</span>
      </div>
      <div className="flow">
        {u.steps.map((s: any) => (
          <div key={s.code} className={`fstep ${s.state}`}>
            <span className="st">{s.state === "done" && <svg viewBox="0 0 12 12"><path d="m2.5 6.2 2.3 2.3 4.7-4.9" /></svg>}{s.state === "failed" && <svg viewBox="0 0 12 12"><path d="M6 3v3.6M6 8.8v.01" /></svg>}</span>
            <span className="nm">{s.name}<span className="code-tag">{s.code}</span>{s.runs > 1 ? <span className="code-tag">ran {s.runs}×</span> : null}<small>{s.what}</small>
              {s.state === "running" && <span className="prog"><i style={{ width: `${Math.min(100, (100 * (s.minutes || 0)) / (s.expected || 1))}%` }} /></span>}</span>
            <span className="tm">{s.state === "running" ? `${mins(s.minutes)} of ~${mins(s.expected)}` : s.minutes != null ? mins(s.minutes) : `~${mins(s.expected)}`}</span>
          </div>
        ))}
      </div>
      {u.state === "running" && u.remaining != null && <div className="note small">About {mins(u.remaining)} left on this unit{u.eta_end ? `, done near ${clock(u.eta_end)}` : ""}.</div>}
      {u.error && <div className="note bad small"><b>Error:</b> {u.error}</div>}
      <dl className="kv small">
        <dt>Unit</dt><dd className="mono">{u.uid}</dd>
        <dt>Started</dt><dd>{clock(u.started_at, true)}</dd>
        <dt>Finished</dt><dd>{u.ended_at ? clock(u.ended_at, true) : "—"}</dd>
        <dt>Memory peak</dt><dd>{u.peak_mem_gb ? `${u.peak_mem_gb} of ${u.total_mem_gb} GB` : "—"}</dd>
        <dt>Last heartbeat</dt><dd>{u.heartbeat_at ? clock(u.heartbeat_at, true) : "—"}</dd>
      </dl>
      {u.state === "lost" && <div className="note warn small">No heartbeat since {u.heartbeat_at ? clock(u.heartbeat_at, true) : "the start"}: the box is gone or stuck. The unit's work is saved up to its last checkpoint.</div>}
      <div className="row">
        <button className="btn quiet sm" onClick={async () => { try { setLog((await get(`/api/units/${u.id}/log`)).text); } catch (e: any) { say(e.message, "bad"); } }}>Show the log</button>
        {RETRY_STATES.includes(u.state) && <RetryButton u={u} />}
      </div>
      {log != null && <div className="log" style={{ maxHeight: 420 }}>{log || "(empty)"}</div>}
    </div>
  );
}

// ── provisioning ─────────────────────────────────────────────────────────────────
function Provision({ game, p, collapsed }: { game: any; p: any; collapsed: boolean }) {
  const [open, setOpen] = useState(!collapsed);
  const cap = useQuery({ queryKey: ["capacity"], queryFn: () => get("/api/fleet/capacity"), enabled: open, staleTime: 120000 });
  const fleet = useQuery({ queryKey: ["fleet"], queryFn: () => get("/api/fleet"), enabled: open, refetchInterval: open ? 30000 : false });
  const [type, setType] = useState("g6.2xlarge");
  const [target, setTarget] = useState(150);
  const [sug, setSug] = useState<any>(null);
  const [boxes, setBoxes] = useState<number | null>(null);
  const [types, setTypes] = useState<string[] | null>(null);
  const [odBase, setOdBase] = useState(0);
  const [pushCode, setPushCode] = useState(true);
  const [ask, setAsk] = useState<null | "up" | "down">(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const qc = useQueryClient();
  const say = useToast();
  const t = (cap.data?.types || []).find((x: any) => x.type === type);
  const quotas = cap.data?.quotas || {};
  useEffect(() => {
    if (!open || !cap.data) return;
    const h = window.setTimeout(async () => {
      try {
        const r = await post(`/api/games/${game.slug}/provision/suggest`, {
          type, target_minutes: target, spot_price: t?.spot?.median ?? null, on_demand_price: t?.on_demand ?? null,
          spot_quota_vcpus: quotas.spot_vcpus ?? null, on_demand_quota_vcpus: quotas.ondemand_vcpus ?? null,
        });
        setSug(r);
        setBoxes((b) => (b == null ? r.recommendation.boxes : b));
      } catch (e) { setErr(e); }
    }, 250);
    return () => window.clearTimeout(h);
  }, [open, cap.data, type, target, game.slug]);
  useEffect(() => { if (cap.data && types == null) setTypes((cap.data.types || []).map((x: any) => x.type)); }, [cap.data, types]);
  const asg = fleet.data?.asg;
  async function up() {
    setBusy(true); setErr(null);
    try {
      await post("/api/fleet/up", { boxes, types, on_demand_base: odBase, push_code: pushCode, game: game.slug, estimate: sug?.recommendation });
      say(`Fleet asked for ${boxes} boxes -- they boot in 3-5 minutes`, "ok");
      setAsk(null);
      qc.invalidateQueries({ queryKey: ["fleet"] });
      qc.invalidateQueries({ queryKey: ["monitor", game.slug] });
    } catch (e) { setErr(e); setAsk(null); } finally { setBusy(false); }
  }
  async function down() {
    setBusy(true);
    try { await post("/api/fleet/down"); say("Fleet stopping: boxes terminate, S3 keeps every result", "ok"); setAsk(null); qc.invalidateQueries({ queryKey: ["fleet"] }); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  }
  const rec = sug?.recommendation;
  const pickRow = sug?.curve?.reduce((a: any, c: any) => (Math.abs(c.boxes - (boxes ?? 0)) < Math.abs(a.boxes - (boxes ?? 0)) ? c : a), sug?.curve?.[0]);
  return (
    <Card title="Boxes" hint={asg?.exists ? `${asg.instances.length} running · ${asg.desired} asked for · ${asg.on_demand_base} on-demand floor` : "the fleet is stopped"}
      right={<>
        {asg?.exists && asg.desired > 0 && <button className="btn quiet sm" onClick={() => setAsk("down")}>Stop the fleet</button>}
        <button className="btn ghost sm" onClick={() => setOpen((x) => !x)}>{open ? "Hide" : "Plan the boxes"}</button>
      </>}>
      {open && (cap.isLoading ? <Loading what="Reading quotas, prices and spot capacity" /> : (
        <div className="stack">
          <ErrorNote error={cap.error || err} />
          <div className="table-wrap">
            <table className="t">
              <thead><tr><th>Box type</th><th className="num">vCPUs</th><th className="num">Spot now</th><th className="num">On-demand</th><th>Spot capacity (1-10, per zone)</th><th>Use</th></tr></thead>
              <tbody>{(cap.data?.types || []).map((x: any) => (
                <tr key={x.type} className="click" onClick={() => setType(x.type)} style={x.type === type ? { background: "var(--accent-wash)" } : undefined}>
                  <td className="mono">{x.type}{x.type === type ? " ◂" : ""}</td><td className="num">{x.vcpus}</td>
                  <td className="num">{x.spot ? `$${x.spot.median?.toFixed(3)}/h` : "—"}</td><td className="num">{x.on_demand ? `$${x.on_demand.toFixed(3)}/h` : "—"}</td>
                  <td className="small">{x.score?.zones ? Object.entries(x.score.zones).map(([z, s]: any) => <span key={z} style={{ marginRight: 8 }} className={s >= 7 ? "" : s >= 4 ? "" : "team-red"}>{z.replace(/^[a-z]+\d-?/, "")}: <b>{s}</b></span>) : <span className="muted">{x.score?.error ? "not available" : "—"}</span>}</td>
                  <td onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={!!types?.includes(x.type)} onChange={(e) => setTypes((ts) => e.target.checked ? [...(ts || []), x.type] : (ts || []).filter((y) => y !== x.type))} /></td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          <div className="muted small">Quotas: spot G/VT {quotas.spot_vcpus ?? "?"} vCPUs ({quotas.spot_vcpus && t ? Math.floor(quotas.spot_vcpus / t.vcpus) : "?"} × {type}), on-demand G/VT {quotas.ondemand_vcpus ?? "?"} vCPUs.</div>
          {sug && (
            <div className="grid">
              <div className="s7 stack">
                <Field label={<>Finish within <b className="tnum">{hm(target)}</b> (the shortest possible is about {hm(rec.shortest_min)})</>}>
                  <input type="range" min={Math.max(60, Math.ceil(rec.shortest_min / 10) * 10)} max={480} step={10} value={target} onChange={(e) => setTarget(Number(e.target.value))} />
                </Field>
                <BoxesCurve curve={sug.curve} pick={boxes ?? undefined} target={target} />
              </div>
              <div className="s5 stack">
                <div className="note">
                  <b>Suggestion:</b> {rec.boxes} × {rec.type}, all spot, done in about {mins(rec.finish_min)}.
                  <div className="small muted" style={{ marginTop: 4 }}>{sug.units} units ({sug.camera_units} camera, {sug.fusion_units} fusion{sug.planned ? "" : ", estimated -- no plan yet"}) · {sug.unit_hours} unit-hours · a camera unit ~{mins(sug.per_unit.camera)}, a fusion unit ~{mins(sug.per_unit.fusion)}.</div>
                </div>
                <div className="stats">
                  <Stat v={money(rec.cost_spot)} k="all spot" />
                  <Stat v={money(rec.cost_on_demand)} k="all on-demand" />
                  <Stat v={money(rec.cost_ingest)} k="ingest box" />
                </div>
                <p className="muted small">More boxes finish sooner for about the same money: the work is a fixed {sug.unit_hours} unit-hours. Spot first; with top-up on, on-demand boxes fill in when spot gives less than half after 10 minutes.</p>
                <div className="form">
                  <Field label="Boxes"><input className="input" type="number" min={1} max={sug.quota_cap} value={boxes ?? ""} onChange={(e) => setBoxes(Number(e.target.value))} /></Field>
                  <Field label="On-demand floor" help={rec.on_demand_cap != null ? `quota allows ${rec.on_demand_cap}` : undefined}><input className="input" type="number" min={0} max={boxes ?? 0} value={odBase} onChange={(e) => setOdBase(Number(e.target.value))} /></Field>
                </div>
                {pickRow && <div className="small">With {boxes} boxes: done in about <b>{mins(pickRow.finish_min)}</b>.</div>}
                <label className="check"><input type="checkbox" checked={pushCode} onChange={(e) => setPushCode(e.target.checked)} /> Push the current pipeline code first</label>
                <div className="row"><button className="btn" disabled={!boxes || !types?.length} onClick={() => setAsk("up")}>{asg?.exists && asg.desired > 0 ? `Set the fleet to ${boxes} boxes` : `Start ${boxes} boxes`}</button></div>
              </div>
            </div>
          )}
        </div>
      ))}
      {ask === "up" && (
        <Confirm title={`Start ${boxes} boxes`} confirm="Start the fleet" busy={busy} onClose={() => setAsk(null)} onConfirm={up}>
          <p>The fleet goes to <b>{boxes}</b> boxes ({types?.join(", ")}), {odBase ? `${odBase} on-demand and the rest spot` : "all spot"}. Each box boots in 3-5 minutes, runs its selftest, then takes units from the queues. Boxes stop themselves when the queues are empty.</p>
          {rec && <p className="small">Estimate: about {mins(pickRow?.finish_min ?? rec.finish_min)} and {money(rec.cost_spot)}–{money(rec.cost_on_demand)}.</p>}
        </Confirm>
      )}
      {ask === "down" && (
        <Confirm title="Stop the fleet" confirm="Stop every box" danger busy={busy} onClose={() => setAsk(null)} onConfirm={down}>
          <p>Every fleet box terminates. Running units go back on the queue and resume from their last checkpoint when boxes return; S3 keeps every result.</p>
        </Confirm>
      )}
    </Card>
  );
}
