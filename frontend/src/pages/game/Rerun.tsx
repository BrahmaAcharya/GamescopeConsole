import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../../lib/api";
import { mins } from "../../lib/format";
import { useCatalog } from "../../components/BoxRun";
import { Card, Confirm, ErrorNote, Field, Loading, Pill, useToast } from "../../components/ui";

export default function Rerun({ game }: { game: any }) {
  const cat = useCatalog();
  const plan = useQuery({ queryKey: ["plan", game.slug], queryFn: () => get(`/api/games/${game.slug}/plan`) });
  const [params] = useSearchParams();
  const [from, setFrom] = useState(params.get("from") || "9h");
  const [all, setAll] = useState(true);
  const [wins, setWins] = useState<string[]>([]);
  const [marks, setMarks] = useState(params.get("marks") !== "0");
  const [push, setPush] = useState(true);
  const [note, setNote] = useState("");
  const [pre, setPre] = useState<any>(null);
  const [ask, setAsk] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const qc = useQueryClient();
  const say = useToast();
  const windows: string[] = useMemo(() => (plan.data?.windows || []).map((w: any) => w.name), [plan.data]);
  useEffect(() => {
    if (!windows.length) return;
    const h = window.setTimeout(async () => {
      try { setErr(null); setPre(await post(`/api/games/${game.slug}/rerun/preview`, { from_step: from, windows: all ? null : wins, apply_marks: marks })); }
      catch (e) { setErr(e); setPre(null); }
    }, 200);
    return () => window.clearTimeout(h);
  }, [from, all, wins, marks, windows.length, game.slug]);
  if (cat.isLoading || plan.isLoading) return <Loading />;
  if (!windows.length) return <Card title="Re-run from a step"><p className="muted">The game has no plan yet: there is nothing to re-run.</p></Card>;
  const steps = (cat.data?.steps || []).filter((s: any) => s.side !== "data");
  async function start() {
    setBusy(true);
    try {
      const r = await post(`/api/games/${game.slug}/rerun`, { from_step: from, windows: all ? null : wins, apply_marks: marks, push_code: push, note: note || null });
      say(`Re-run started: ${r.messages} units queued`, "ok");
      setAsk(false);
      qc.invalidateQueries({ queryKey: ["monitor", game.slug] });
    } catch (e) { setErr(e); setAsk(false); } finally { setBusy(false); }
  }
  return (
    <div className="grid">
      <Card className="s7" title="Re-run from a step" hint="change the code, pick the step, ship the next version">
        <p className="muted small">The chosen step and everything after it run again on the current code. Each unit restores its own checkpoints from before that step; the original results stay as they were, and each affected half's dataset is rebuilt as the next version.</p>
        <div className="col">
          {["camera", "fusion"].map((side) => (
            <div key={side} className="col" style={{ gap: 4 }}>
              <div className="eyebrow">{side === "camera" ? "Camera units (per camera)" : "Fusion (per window)"}</div>
              <div className="flow">{steps.filter((s: any) => s.side === side).map((s: any) => (
                <label key={s.code} className={`fstep ${from === s.code ? "running" : "waiting"}`} style={{ cursor: "pointer" }}>
                  <input type="radio" name="from" checked={from === s.code} onChange={() => setFrom(s.code)} style={{ accentColor: "var(--accent)" }} />
                  <span className="nm" style={{ color: "var(--ink)" }}>{s.name}<span className="code-tag">{s.code}</span><small>{s.what}</small></span>
                  <span className="tm">~{mins(s.minutes)}</span>
                </label>
              ))}</div>
            </div>
          ))}
        </div>
      </Card>
      <Card className="s5" title="Which windows">
        <label className="check"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> Every window ({windows.length})</label>
        {!all && (
          <div className="col" style={{ gap: 2, maxHeight: 260, overflowY: "auto" }}>
            {windows.map((w) => <label key={w} className="check mono small"><input type="checkbox" checked={wins.includes(w)} onChange={(e) => setWins((x) => e.target.checked ? [...x, w] : x.filter((y) => y !== w))} />{w}</label>)}
          </div>
        )}
        <label className="check"><input type="checkbox" checked={marks} onChange={(e) => setMarks(e.target.checked)} /> Apply the review marks</label>
        <label className="check"><input type="checkbox" checked={push} onChange={(e) => setPush(e.target.checked)} /> Push the current pipeline code first</label>
        <Field label="Why (kept with the run)"><input className="input" value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. the 1-7 verdict fix (scrub case 1)" /></Field>
        <ErrorNote error={err} />
        {pre && (
          <div className="stack">
            <div className="note small">
              <b>{pre.units.length} units</b> across {pre.windows.length} windows, about {pre.unit_hours} unit-hours; then {pre.then}.
              {pre.marks && Object.keys(pre.marks).length ? <div>Marks go to {Object.keys(pre.marks).length} windows ({Object.values(pre.marks as Record<string, number>).reduce((a, b) => a + b, 0)} detections).</div> : null}
            </div>
            <div className="small muted">Steps that run: {pre.steps.map((s: any) => s.name).join(" → ")}</div>
            {!pre.supported && <div className="note warn small">This pipeline checkout cannot run re-runs yet (match_worker.RERUN_SUPPORTED). The plan above is what would run.</div>}
            <div className="row"><button className="btn" disabled={!pre.supported || (!all && !wins.length)} onClick={() => setAsk(true)}>Start the re-run</button>{!pre.supported && <Pill state="waiting">Needs the pipeline change</Pill>}</div>
          </div>
        )}
      </Card>
      {ask && pre && (
        <Confirm title="Start the re-run" confirm="Queue the units" busy={busy} onClose={() => setAsk(false)} onConfirm={start}>
          <p>{pre.units.length} units go on the queues, from "{pre.from_name}". Start or scale the fleet on the Process tab if no boxes are running.</p>
        </Confirm>
      )}
    </div>
  );
}
