import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post, send } from "../../lib/api";
import { bytes, clock, dateLong, mins } from "../../lib/format";
import { Card, Code, Confirm, CopyButton, ErrorNote, Field, Loading, Pill, Spinner, useToast } from "../../components/ui";

// The Slice (5 Oct design): up to 10 minutes of a processed run, pulled by the app with no reprocessing -- the camera
// videos cut from the delivered 720p proxies, the data sliced from the delivered zip, the window worlds inspect_rig
// needs. What the app downloads stays on its own disk; only the finished slice lands in the slices folder. The app
// never opens the viewers: it shows the two lines and the operator runs them.

const LIVE = ["queued", "running"];
const FPS = 30000 / 1001;

// The part's clock as the pipeline names a clip folder: a start rounds DOWN to the second, an end to the nearest
// second. A start second s is frame ceil(s * fps) and an end second round(s * fps), so what the inputs show is what
// the folder is called. The one exception is the part's own last second (its length as shown, the frames rounded):
// that end is the part's last frame, so the whole part can be sliced, and the folder name rounds it back to the same
// second.
// The backend (Python) rounds a second half-to-EVEN (round()); JS's Math.round rounds half up. Every second the page
// rebuilds from frames uses this, so a folder name, a time and a toast match what the backend writes.
const roundEven = (x: number) => { const r = Math.round(x); return r - x === 0.5 && r % 2 !== 0 ? r - 1 : r; };
const mmss = (sec: number) => {
  const s = Math.max(0, roundEven(sec));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};
const lastEndS = (frames: number, fps: number) => Math.max(0, roundEven(frames / fps));
const startFrame = (s: number, fps: number) => Math.ceil(s * fps - 1e-9);
const endFrame = (s: number, fps: number, frames: number) => (s === lastEndS(frames, fps) ? frames : Math.round(s * fps));
const startTxt = (f: number, fps: number) => mmss(Math.floor(f / fps));
const endTxt = (f: number, fps: number) => mmss(roundEven(f / fps));
const folderPart = (s: number) => `${String(Math.floor(s / 60)).padStart(2, "0")}m${String(s % 60).padStart(2, "0")}`;
function parseMmss(t: string): number | null {
  const m = /^\s*(\d{1,3}):([0-5]\d)\s*$/.exec(t || "");
  return m ? +m[1] * 60 + +m[2] : null;
}

// Ruler labels: the smallest step that keeps about ten labels on the bar.
function rulerStep(totalS: number) {
  for (const st of [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1200, 1800]) if (totalS / st <= 10) return st;
  return 3600;
}

// The tick words. A game the backend cannot place (a legacy game with no role) gets neutral words: its parts may be
// stretches of a sample or smoke windows, not halves, so no "kick-off" or "half-time" on them.
function markWords(role: string | null, phase: string): [string, string] {
  if (role === "sample") return ["stretch start", "stretch end"];
  if (role === "clip") return ["clip start", "clip end"];
  if (role === "full") return phase === "h2" ? ["kick-off", "full time"] : ["kick-off", "half-time"];
  return ["start", "end"];
}

// Which handle a press on the handles grabs: the one nearer the pointer, so a start handle a few pixels from the end
// is never lost under the end's grab area. A tie (both on one pixel) goes by side: left of the midpoint is the start.
function nearerHandle(x: number, xa: number, xb: number): "a" | "b" {
  const da = Math.abs(x - xa), db = Math.abs(x - xb);
  if (da !== db) return da < db ? "a" : "b";
  return x < (xa + xb) / 2 ? "a" : "b";
}

// The job's step in the operator's words. The backend sends them as stage_label; this is the same wording for a
// view that lacks it.
const STAGE_TEXT: Record<string, string> = {
  queued: "Waiting to start", checking: "Checking the delivered videos and data",
  windows: "Getting the window worlds inspect_rig needs", fetching: "Cutting the videos and slicing the data",
  labelling: "Labelling the slice", done: "Done",
};
const STAGE_TEXT_4K: Record<string, string> = {
  queued: "Waiting to start", checking: "Checking the 4K videos in the hub",
  windows: "Reading the frame-lock of the windows", fetching: "Downloading the 4K",
  cutting: "Cutting and joining the 4K", labelling: "Labelling the video", done: "Done",
};
const stageText = (job: any): string =>
  job.stage_label || (job.kind === "4k" ? STAGE_TEXT_4K : STAGE_TEXT)[job.stage] || (job.state === "queued" ? "Waiting to start" : "Working");

// A 4K time box: mm:ss (or mm:ss.s) on the part's clock, or m<frame> -- the half frame inspect_rig shows. A start
// second s is frame ceil(s * fps); an end second round(s * fps) (the part's last second = its last frame, as on the
// bars); an m-frame end is INCLUDED (to_f = frame + 1). -> the frame, or null when the text is not a time.
function parseAt(t: string, fps: number, end: boolean, frames: number): number | null {
  const mf = /^\s*m(\d+)\s*$/i.exec(t || "");
  if (mf) return end ? +mf[1] + 1 : +mf[1];
  const m = /^\s*(\d{1,3}):([0-5]\d(?:\.\d+)?)\s*$/.exec(t || "");
  if (!m) return null;
  const s = +m[1] * 60 + +m[2];
  if (!end) return Math.ceil(s * fps - 1e-9);
  return Number.isInteger(s) && s === lastEndS(frames, fps) ? frames : Math.round(s * fps);
}

// The rows of "Your slices": never the folder the live job is still writing (the backend lists finished slices
// only; this is the belt).
function shownSlices(slices: any[], job: any, run: string): any[] {
  // a 4K job builds in a hidden folder: the earlier slice of the same stretch stays listed until the swap
  if (!job || job.kind === "4k" || !LIVE.includes(job.state) || (job.run && job.run !== run)) return slices;
  return slices.filter((s) => s.name !== job.name);
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

export default function Slice({ game }: { game: any }) {
  const key = ["slices", game.slug];
  const q = useQuery({
    queryKey: key, queryFn: () => get(`/api/games/${game.slug}/slices`), retry: 1,
    refetchInterval: (query) => (LIVE.includes((query.state.data as any)?.job?.state) ? 3000 : 30000),
  });
  const [posted, setPosted] = useState<any>(null);
  const qc = useQueryClient();
  useEffect(() => {
    if (posted && q.data?.job?.id === posted.id) setPosted(null);
  }, [q.data, posted]);
  if (q.isLoading) return <Loading what="Reading the run's parts" />;
  // A failed poll keeps the last answer on screen (the picks and the job panel stay): the error card only when there
  // is nothing to show.
  if (q.error && !q.data) return <Card title="Slice"><ErrorNote error={q.error} /></Card>;
  const d = q.data;
  const fps = d.fps || FPS;
  const job = posted ?? d.job ?? null;
  const busy = !!job && LIVE.includes(job.state);
  const maxMin = Math.round((d.max_frames || Math.round(600 * FPS)) / fps / 60);
  function started(j: any) {
    setPosted(j);
    qc.invalidateQueries({ queryKey: key });
    window.setTimeout(() => document.getElementById("slice-job")?.scrollIntoView({ behavior: "smooth", block: "start" }), 60);
  }
  return (
    <div className="stack">
      {q.error && (
        <div className="note warn small">Could not refresh just now ({String((q.error as any)?.message ?? q.error)}) -- showing the last answer; it tries again on its own.</div>
      )}
      <Card title="Slice a stretch" hint={`up to ${maxMin} minutes of this run, nothing processed again`}>
        <p className="muted small">Pick a start and an end on a part below: click the bar twice (or drag along it), drag the handles to adjust, or type the times. Slice pulls that stretch out of what this run already made -- the camera videos at 720p, the data, and the window worlds inspect_rig needs. What the app downloads stays on its own disk and is reused for the next slice; only the finished slice lands in the slices folder on this machine. The app never opens the viewers: when a slice is done it shows the two lines to run in PowerShell.</p>
        <p className="muted small">A number the 720p cannot show: <b>4K of one camera</b> (below the parts) pulls that camera's own 4K recording for any stretch.</p>
      </Card>

      {job && <JobPanel job={job} fps={fps} slug={game.slug} />}

      {(d.parts || []).length === 0
        ? <Card title="Parts"><p className="muted">This run has nothing to slice yet: it needs its plan and its delivered data.</p></Card>
        : d.parts.map((p: any) => <PartCard key={p.phase} part={p} d={d} fps={fps} slug={game.slug} busy={busy} onStarted={started} />)}

      {(d.parts || []).length > 0 && <K4Card d={d} fps={fps} slug={game.slug} busy={busy} onStarted={started} />}

      <YourSlices d={d} fps={fps} slug={game.slug} busy={busy} job={job} />
    </div>
  );
}

function PartCard({ part, d, fps, slug, busy, onStarted }: { part: any; d: any; fps: number; slug: string; busy: boolean; onStarted: (job: any) => void }) {
  const frames: number = part.frames || 0;
  const maxS = Math.max(0, Math.floor(frames / fps));       // the latest start second
  const maxEndS = lastEndS(frames, fps);                     // the latest end second: the part's last frame
  const maxFrames: number = d.max_frames || Math.round(600 * FPS);
  const [sa, setSa] = useState<number | null>(null);
  const [sb, setSb] = useState<number | null>(null);
  const [ta, setTa] = useState("");
  const [tb, setTb] = useState("");
  const [hover, setHover] = useState<number | null>(null);
  const [posting, setPosting] = useState(false);
  const [err, setErr] = useState<any>(null);
  const bar = useRef<HTMLDivElement>(null);
  const hdlA = useRef<HTMLDivElement>(null);
  const hdlB = useRef<HTMLDivElement>(null);
  const drag = useRef<"a" | "b" | null>(null);
  const say = useToast();
  useEffect(() => setTa(sa == null ? "" : mmss(sa)), [sa]);
  useEffect(() => setTb(sb == null ? "" : mmss(sb)), [sb]);

  const usable = !!part.available && frames > 0;
  const fa = sa == null ? null : startFrame(sa, fps);
  const fb = sb == null ? null : endFrame(sb, fps, frames);
  const both = fa != null && fb != null && fb > fa;
  const pct = (f: number) => `${frames ? Math.min(100, Math.max(0, (100 * f) / frames)) : 0}%`;
  const width = (lo: number, hi: number) => `${frames ? (100 * Math.max(0, Math.min(hi, frames) - Math.max(lo, 0))) / frames : 0}%`;
  // The second under the pointer, 0 .. the part's last end second. A start placed from it is held to maxS where it is
  // set (the sorted pick, a handle's move).
  const secAt = (x: number) => {
    const r = bar.current!.getBoundingClientRect();
    const p = Math.min(1, Math.max(0, (x - r.left) / Math.max(1, r.width)));
    return Math.min(maxEndS, Math.round((p * frames) / fps));
  };

  // Click once = start, again = end (either order), a third click starts over. A press dragged along the bar (not on
  // a handle) selects from the press to the release instead -- the click that follows it is swallowed, else it would
  // start over at the release point.
  const press = useRef<{ x: number; s: number; moved: boolean } | null>(null);
  const swallow = useRef(false);
  function pressDown(e: React.PointerEvent<HTMLDivElement>) {
    if (!usable || e.button !== 0) return;
    press.current = { x: e.clientX, s: secAt(e.clientX), moved: false };
    e.currentTarget.setPointerCapture(e.pointerId);
  }
  function pressMove(e: React.PointerEvent<HTMLDivElement>) {
    const p = press.current;
    if (!p || (!p.moved && Math.abs(e.clientX - p.x) < 5)) return;
    p.moved = true;
    const s = secAt(e.clientX);
    setErr(null);
    if (s === p.s) { setSa(Math.min(s, maxS)); setSb(null); return; }
    setSa(Math.min(s, p.s, maxS)); setSb(Math.max(s, p.s));
  }
  function pressUp() {
    const p = press.current;
    press.current = null;
    if (p?.moved) swallow.current = true;
  }
  function click(e: React.MouseEvent) {
    if (swallow.current) { swallow.current = false; return; }
    if (!usable) return;
    const s = secAt(e.clientX);
    setErr(null);
    if (sa != null && sb != null) { setSa(Math.min(s, maxS)); setSb(null); return; }
    const other = sa ?? sb;
    if (other == null) { setSa(Math.min(s, maxS)); return; }
    if (s === other) return;
    setSa(Math.min(s, other, maxS)); setSb(Math.max(s, other));
  }
  function move(which: "a" | "b", s: number) {
    if (sa == null || sb == null) return;
    if (which === "a") setSa(Math.max(0, Math.min(s, sb - 1, maxS)));
    else setSb(Math.min(maxEndS, Math.max(s, sa + 1)));
  }
  const handle = (which: "a" | "b"): React.HTMLAttributes<HTMLDivElement> => {
    const v = which === "a" ? sa : sb;
    return {
      className: "sb-hdl", role: "slider", tabIndex: 0,
      "aria-label": which === "a" ? "Slice start" : "Slice end",
      "aria-valuemin": 0, "aria-valuemax": which === "a" ? maxS : maxEndS, "aria-valuenow": v ?? undefined, "aria-valuetext": v == null ? undefined : mmss(v),
      title: which === "a" ? "Drag the start (arrow keys: 1 s, with Shift: 10 s)" : "Drag the end (arrow keys: 1 s, with Shift: 10 s)",
      // The press grabs the handle NEARER the pointer, whichever element it landed on: each handle's grab area
      // reaches 7 px past its sides, so two handles a few pixels apart overlap and the end (drawn on top) would
      // take every press meant for the start.
      onPointerDown: (e) => {
        e.stopPropagation(); e.preventDefault();
        const r = bar.current!.getBoundingClientRect();
        const at = (f: number) => r.left + (r.width * Math.min(frames, Math.max(0, f))) / Math.max(1, frames);
        const pick = fa != null && fb != null ? nearerHandle(e.clientX, at(fa), at(fb)) : which;
        drag.current = pick;
        e.currentTarget.setPointerCapture(e.pointerId);
        (pick === "a" ? hdlA : hdlB).current?.focus();      // the arrow keys then move the handle that was grabbed
      },
      onPointerMove: (e) => { if (drag.current) move(drag.current, secAt(e.clientX)); },
      onPointerUp: () => { drag.current = null; },
      onPointerCancel: () => { drag.current = null; },
      onClick: (e) => e.stopPropagation(),
      onKeyDown: (e) => {
        const k = e.key === "ArrowLeft" ? -1 : e.key === "ArrowRight" ? 1 : 0;
        if (!k || v == null) return;
        e.preventDefault();
        move(which, v + k * (e.shiftKey ? 10 : 1));
      },
    };
  };

  const len = mmss(frames / fps);
  let why = "";
  if (!part.available) why = "This part cannot be sliced now: see why above.";
  else if (frames <= 0) why = "This part has no frames on record.";
  else if (busy) why = "A slice is being made. One at a time: this one can start when it is done.";
  else if (sa == null && sb == null) why = "Click the bar where the slice should start, then where it should end -- or type the times.";
  else if (sa == null) why = "Choose the start too.";
  else if (sb == null) why = "Now click (or type) where the slice should end.";
  else if (fb! <= fa!) why = "The end must come after the start.";
  else if (fb! > frames) why = `The part is only ${len} long: ${len} is the latest end.`;
  else if (fb! - fa! > maxFrames) why = `That is ${mmss((fb! - fa!) / fps)}: a slice is ${Math.round(maxFrames / fps / 60)} minutes at most.`;
  const ok = !why;

  async function slice() {
    if (!ok || fa == null || fb == null) return;
    setPosting(true); setErr(null);
    try {
      const r = await post(`/api/games/${slug}/slices`, { phase: part.phase, from_f: fa, to_f: fb });
      say(`Slicing ${part.label.toLowerCase()} ${mmss(sa!)}-${mmss(sb!)}`, "ok");
      onStarted(r.job);
    } catch (e) { setErr(e); } finally { setPosting(false); }
  }

  const step = rulerStep(frames / fps);
  const ruler: number[] = [];
  for (let t = 0; t <= frames / fps + 1e-6; t += step) ruler.push(t);
  const [kickWord, endWord] = markWords(d.role, part.phase);
  const others = Array.from(new Set((part.windows || []).filter((w: any) => !w.own).map((w: any) => w.match)));
  const problems: string[] = part.problems || [];
  return (
    <Card title={part.label}
      hint={`${len} long · ${plural((part.windows || []).length, "window")}${part.zip_version != null ? ` · data v${part.zip_version}` : ""}`}
      right={part.available ? <span className="pill ok-soft">Ready to slice</span> : <span className="pill warn">Not available</span>}>
      {!part.available && (
        <div className="note warn small">
          <b>This part cannot be sliced now.</b>
          {problems.length > 0 && <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>{problems.map((p, i) => <li key={i}>{p}</li>)}</ul>}
          {part.available_until && <div>Kept in the hub until {dateLong(part.available_until)}, {clock(part.available_until)}.</div>}
        </div>
      )}
      {part.available && (problems.length > 0 || part.available_until) && (
        <div className="muted small">
          {problems.map((p, i) => <div key={i}>{p}</div>)}
          {part.available_until && <div>Kept in the hub until {dateLong(part.available_until)}, {clock(part.available_until)}.</div>}
        </div>
      )}

      <div className="sb-wrap">
        <div className="sb-marks">
          {part.kickoff != null && <span style={{ left: pct(part.kickoff) }}>{kickWord}</span>}
          {part.end_mark != null && <span className="end" style={{ left: pct(part.end_mark) }}>{endWord}</span>}
          {hover != null && usable && <span className="cur" style={{ left: pct(hover * fps) }}>{mmss(hover)}</span>}
        </div>
        <div ref={bar} className={`sb-bar ${usable ? "" : "off"}`} onClick={click}
          onPointerDown={pressDown} onPointerMove={pressMove} onPointerUp={pressUp} onPointerCancel={() => { press.current = null; }}
          onMouseMove={(e) => usable && setHover(secAt(e.clientX))} onMouseLeave={() => setHover(null)}>
          {(part.windows || []).map((w: any) => (
            <div key={`${w.match}/${w.name}`} className={`sb-win ${w.own ? "" : "other"}`} style={{ left: pct(w.lo), width: width(w.lo, w.hi) }}
              title={`${w.name}${w.own ? "" : ` (from ${w.match})`}: ${startTxt(Math.max(0, w.lo), fps)}-${endTxt(Math.min(frames, w.hi), fps)}`} />
          ))}
          {part.kickoff != null && <div className="sb-tick" style={{ left: pct(part.kickoff) }} />}
          {part.end_mark != null && <div className="sb-tick" style={{ left: pct(part.end_mark) }} />}
          {hover != null && usable && <div className="sb-cur" style={{ left: pct(hover * fps) }} />}
          {both ? (
            <>
              <div className="sb-pick" style={{ left: pct(fa!), width: width(fa!, fb!) }} />
              <div ref={hdlA} {...handle("a")} style={{ left: pct(fa!) }} />
              <div ref={hdlB} {...handle("b")} style={{ left: pct(fb!) }} />
            </>
          ) : (
            <>
              {fa != null && <div className="sb-pin" style={{ left: pct(fa) }} />}
              {fb != null && <div className="sb-pin" style={{ left: pct(fb) }} />}
            </>
          )}
        </div>
        <div className="sb-ruler">
          {ruler.map((t) => {
            const x = frames ? (100 * t * fps) / frames : 0;
            return (
              <span key={t} style={{ left: `${Math.min(100, x)}%`, transform: t === 0 ? "none" : x > 97 ? "translateX(-100%)" : "translateX(-50%)" }}>
                <i />{mmss(t)}
              </span>
            );
          })}
        </div>
        <div className="legend">
          <span style={{ ["--c" as any]: "var(--accent-wash)", ["--b" as any]: "var(--accent-soft)" }}>this run's windows</span>
          {others.length > 0 && <span style={{ ["--c" as any]: "repeating-linear-gradient(135deg, var(--surface-2) 0 2px, var(--line) 2px 4px)", ["--b" as any]: "var(--line)" }}>windows of {others.join(", ")} (cut before this run, used as they are)</span>}
        </div>
      </div>

      <div className="row" style={{ alignItems: "flex-end" }}>
        <div style={{ width: 120 }}>
          <Field label="Start (mm:ss)">
            <input className={`input mono ${ta && parseMmss(ta) == null ? "bad" : ""}`} value={ta} placeholder="12:00" disabled={!usable}
              onChange={(e) => { setTa(e.target.value); setErr(null); const s = parseMmss(e.target.value); if (s != null) setSa(Math.min(s, maxS)); }}
              onBlur={() => { if (!ta.trim()) setSa(null); else if (parseMmss(ta) == null || (parseMmss(ta) as number) > maxS) setTa(sa == null ? "" : mmss(sa)); }} />
          </Field>
        </div>
        <div style={{ width: 120 }}>
          <Field label="End (mm:ss)">
            <input className={`input mono ${tb && parseMmss(tb) == null ? "bad" : ""}`} value={tb} placeholder="19:30" disabled={!usable}
              onChange={(e) => { setTb(e.target.value); setErr(null); const s = parseMmss(e.target.value); if (s != null) setSb(s); }}
              onBlur={() => { if (!tb.trim()) setSb(null); else if (parseMmss(tb) == null) setTb(sb == null ? "" : mmss(sb)); }} />
          </Field>
        </div>
        <div className="field" style={{ minWidth: 70 }}>
          <span className="lbl">Length</span>
          <span className="tnum" style={{ padding: "8px 0" }}>{both ? mmss((fb! - fa!) / fps) : "—"}</span>
        </div>
        <button className="btn" disabled={!ok || posting} onClick={slice}>{posting ? "Starting…" : "Slice"}</button>
        {(sa != null || sb != null) && <button className="btn quiet sm" onClick={() => { setSa(null); setSb(null); setErr(null); }}>Clear</button>}
      </div>
      {why ? <p className="muted small">{why}</p>
        : <p className="muted small">It lands as <span className="mono">{d.run}_{part.word}_{folderPart(sa!)}-{folderPart(sb!)}</span> in the slices folder.</p>}
      <ErrorNote error={err} />
    </Card>
  );
}

// 4K of one camera (8 Oct design): the one place to pull a camera's own 4K recording for a stretch -- any length, any
// part, the frame-lock the window worlds were built on. Greyed out once the hub no longer holds the 4K (its 30 days).
function K4Card({ d, fps, slug, busy, onStarted }: { d: any; fps: number; slug: string; busy: boolean; onStarted: (job: any) => void }) {
  const parts: any[] = d.parts || [];
  const cams: string[] = d.cameras || [];
  const [phase, setPhase] = useState<string>(parts[0]?.phase ?? "");
  const [cam, setCam] = useState<string>("");
  const [ta, setTa] = useState("");
  const [tb, setTb] = useState("");
  const [posting, setPosting] = useState(false);
  const [err, setErr] = useState<any>(null);
  const say = useToast();
  const part = parts.find((p) => p.phase === phase) || parts[0];
  const k4 = part?.k4 || { available: false, problems: ["the hub's 4K could not be checked"], cams: {} };
  const camOk = (c: string) => !!k4.cams?.[c]?.available;
  useEffect(() => {                     // the first camera the hub holds, once the answer is in
    if (!cam || !camOk(cam)) {
      const first = cams.find(camOk);
      if (first && first !== cam) setCam(first);
    }
  }, [phase, d]);                       // eslint-disable-line react-hooks/exhaustive-deps
  const frames: number = part?.frames || 0;
  const fa = parseAt(ta, fps, false, frames);
  const fb = parseAt(tb, fps, true, frames);
  const usable = !!k4.available;
  const bpf = k4.cams?.[cam]?.bytes_per_frame as number | undefined;
  const len = fa != null && fb != null && fb > fa ? fb - fa : null;
  // the camera's windows the typed stretch touches (padded as the job pads it: the locks sit a few frames off)
  const camWins: any[] = k4.cams?.[cam]?.windows || [];
  const touched = len != null ? camWins.filter((w) => w.lo != null && w.hi != null && w.lo < fb! + 90 && w.hi > fa! - 90) : [];
  const goneWins = touched.filter((w) => !w.ok);
  const untils = (len != null ? touched : camWins).filter((w) => w.ok && w.until).map((w) => w.until as string).sort();
  // "kept until" for the typed stretch only when it can be taken; the part's earliest date before a stretch is typed
  const keptUntil = len != null ? (goneWins.length || !touched.length ? null : untils[0]) : (untils[0] || k4.available_until);
  let why = "";
  if (!part) why = "This run has no part to take the 4K from.";
  else if (!usable) why = "The 4K of this part cannot be taken now: see why above.";
  else if (busy) why = "A slice is being made. One at a time: this one can start when it is done.";
  else if (!cam) why = "Choose the camera.";
  else if (!camOk(cam)) why = k4.cams?.[cam]?.problem || `The hub holds no 4K of ${cam} for this part.`;
  else if (!ta.trim() || !tb.trim()) why = "Type the start and the end: mm:ss on the part's clock, or m<frame> (the frame inspect_rig shows).";
  else if (fa == null) why = "The start is not a time: mm:ss (12:04 or 12:04.5) or m<frame> (m21640).";
  else if (fb == null) why = "The end is not a time: mm:ss (12:09 or 12:09.5) or m<frame> (m21790).";
  else if (fb <= fa) why = "The end must come after the start.";
  else if (fa < 0 || fb > frames) why = `The part is ${mmss(frames / fps)} long (frames 0 - ${frames - 1}).`;
  else if (!touched.length) why = `No 4K of ${cam} covers this stretch.`;
  else if (goneWins.length) why = `The 4K of ${cam} is no longer in the hub for ${goneWins.map((w) => w.window).join(", ")}: this stretch cannot be taken.`;
  const ok = !why;
  const folder = ok ? `${d.run}_${part.word}_${folderPart(Math.floor(fa! / fps))}-${folderPart(roundEven(fb! / fps))}_m${fa}-m${fb! - 1}_${cam}_4k` : "";

  async function go() {
    if (!ok) return;
    setPosting(true); setErr(null);
    try {
      const r = await post(`/api/games/${slug}/slices`, { phase: part.phase, from_f: fa, to_f: fb, kind: "4k", camera: cam });
      say(`Getting the 4K of ${cam}, ${part.label.toLowerCase()} ${startTxt(fa!, fps)}-${endTxt(fb!, fps)}`, "ok");
      onStarted(r.job);
    } catch (e) { setErr(e); } finally { setPosting(false); }
  }

  return (
    <Card title="4K of one camera" hint="the camera's own 4K recording, nothing re-encoded -- for the numbers the 720p cannot show"
      right={usable ? <span className="pill ok-soft">4K in the hub</span> : <span className="pill warn">Not available</span>}>
      {!usable && (
        <div className="note warn small">
          <b>The 4K of {part?.label?.toLowerCase() || "this part"} cannot be taken now.</b>
          {(k4.problems || []).length > 0 && <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>{k4.problems.map((p: string, i: number) => <li key={i}>{p}</li>)}</ul>}
        </div>
      )}
      {usable && keptUntil && (
        <div className="muted small">{len != null ? "This stretch's 4K is" : "The 4K is"} kept in the hub until {dateLong(keptUntil)}, {clock(keptUntil)}; after that it greys out.</div>
      )}
      <div className="row" style={{ alignItems: "flex-end", flexWrap: "wrap", opacity: usable ? 1 : 0.55 }}>
        <div style={{ width: 170 }}>
          <Field label="Part">
            <select className="select" value={phase} disabled={!usable && parts.length < 2} onChange={(e) => { setPhase(e.target.value); setErr(null); }}>
              {parts.map((p) => <option key={p.phase} value={p.phase}>{p.label}</option>)}
            </select>
          </Field>
        </div>
        <div style={{ width: 150 }}>
          <Field label="Camera">
            <select className="select" value={cam} disabled={!usable} onChange={(e) => { setCam(e.target.value); setErr(null); }}>
              {!cam && <option value="">Choose…</option>}
              {cams.map((c) => <option key={c} value={c} disabled={!camOk(c)}>{c}{k4.cams?.[c] && !camOk(c) ? " (not in the hub)" : ""}</option>)}
            </select>
          </Field>
        </div>
        <div style={{ width: 130 }}>
          <Field label="Start">
            <input className={`input mono ${ta && fa == null ? "bad" : ""}`} value={ta} placeholder="12:04 or m21640" disabled={!usable}
              onChange={(e) => { setTa(e.target.value); setErr(null); }} />
          </Field>
        </div>
        <div style={{ width: 130 }}>
          <Field label="End">
            <input className={`input mono ${tb && fb == null ? "bad" : ""}`} value={tb} placeholder="12:09 or m21790" disabled={!usable}
              onChange={(e) => { setTb(e.target.value); setErr(null); }} />
          </Field>
        </div>
        <div className="field" style={{ minWidth: 70 }}>
          <span className="lbl">Length</span>
          <span className="tnum" style={{ padding: "8px 0" }}>{len != null ? `${(len / fps).toFixed(1)} s` : "—"}</span>
        </div>
        <div className="field" style={{ minWidth: 80 }}>
          <span className="lbl">Download</span>
          <span className="tnum" style={{ padding: "8px 0" }}>{len != null && bpf ? `about ${bytes(bpf * (len + 30))}` : "—"}</span>
        </div>
        <button className="btn" disabled={!ok || posting} onClick={go}>{posting ? "Starting…" : "Get the 4K"}</button>
      </div>
      {why ? <p className="muted small">{why}</p>
        : <p className="muted small">It lands as <span className="mono">{folder}</span> in the slices folder: <span className="mono">{cam}_4k.mp4</span> (HEVC -- VLC plays it), each frame's m&lt;frame&gt; on its subtitle line and in frames.csv.</p>}
      <ErrorNote error={err} />
    </Card>
  );
}

function JobPanel({ job, fps, slug }: { job: any; fps: number; slug: string }) {
  const live = LIVE.includes(job.state);
  const [cancelling, setCancelling] = useState(false);
  const qc = useQueryClient();
  const say = useToast();
  const logRef = useRef<HTMLDivElement>(null);
  const lines: string[] = job.log || [];
  const last = lines[lines.length - 1] || "";
  useEffect(() => {
    const el = logRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lines.length, last]);
  async function cancel() {
    setCancelling(true);
    try {
      await post(`/api/slices/jobs/${job.id}/cancel`);
      say("Cancelling: the slice stops at its next step");
      qc.invalidateQueries({ queryKey: ["slices", slug] });
    } catch (e: any) { say(e.message, "bad"); } finally { setCancelling(false); }
  }
  const res = job.result;
  const k4 = job.kind === "4k";
  const what = k4 ? "4K video" : "slice";
  const title = live ? `Making the ${what}` : job.state === "done" ? `The ${what} is ready` : job.state === "failed" ? `The ${what} failed` : `The ${what} was cancelled`;
  return (
    <Card id="slice-job" className="sb-job" title={title}
      hint={`${k4 ? `${job.camera} 4K · ` : ""}${job.label} · ${startTxt(job.from_f, fps)}-${endTxt(job.to_f, fps)}`}
      right={<>{live && <button className="btn quiet sm" disabled={cancelling} onClick={cancel}>{cancelling ? "Cancelling…" : "Cancel"}</button>}<Pill state={job.state} /></>}>
      {live && (
        <div className="col" style={{ gap: 4 }}>
          <div className="row"><Spinner /><b>{stageText(job)}</b></div>
          {last && <div className="muted small mono" style={{ overflowWrap: "anywhere" }}>{last}</div>}
        </div>
      )}
      {job.state === "done" && res && k4 && (
        <div className="col">
          <div className="field"><span className="lbl">The video</span><div className="sb-cmd"><Code text={res.video_host_path || ""} wrap /></div></div>
          <div className="field"><span className="lbl">The folder</span><div className="sb-cmd"><Code text={res.host_path} wrap /></div></div>
          <p className="muted small">
            {res.frames != null && <>{res.frames.toLocaleString()} frames of 4K{res.size_bytes != null ? `, ${bytes(res.size_bytes)}` : ""}. </>}
            HEVC, the camera's own recording: play it in VLC. {res.subtitles === false
              ? "Each frame's m<frame> is in the .srt beside it and in frames.csv."
              : "Each frame's m<frame> -- the frame inspect_rig shows for this camera -- is on its subtitle line (VLC: V toggles it) and in frames.csv."}
          </p>
        </div>
      )}
      {job.state === "done" && res && !k4 && (
        <div className="col">
          <div className="field"><span className="lbl">The folder</span><div className="sb-cmd"><Code text={res.host_path} wrap /></div></div>
          {res.inspect
            ? <div className="field"><span className="lbl">Open it in inspect_rig</span><div className="sb-cmd"><Code text={res.commands?.inspect_rig || ""} wrap /></div></div>
            : <div className="note warn small">inspect_rig has nothing to open in this slice: its inspect world was not built (the log says why). scrubviz still opens the data.</div>}
          <div className="field"><span className="lbl">Or scrub it in scrubviz</span><div className="sb-cmd"><Code text={res.commands?.scrubviz || ""} wrap /></div></div>
          <p className="muted small">Paste a line into PowerShell on this machine. The app does not open the viewers itself.</p>
        </div>
      )}
      {job.state === "failed" && <ErrorNote error={job.error || "The slice failed: the log below says where."} />}
      {job.state === "cancelled" && (
        <p className="muted small">{!job.stage || job.stage === "queued" ? "Cancelled before it started." : `Cancelled at the step "${stageText(job)}".`}</p>
      )}
      {lines.length > 0 && (
        <details open={live}>
          <summary className="eyebrow" style={{ cursor: "pointer" }}>The log (the last {lines.length} lines)</summary>
          <div className="log" ref={logRef}>{lines.join("\n")}</div>
        </details>
      )}
      <span className="muted small tnum">
        {job.started ? `started ${clock(job.started, true)}` : "waiting to start"}
        {job.started && job.ended ? ` · took ${mins((+new Date(job.ended) - +new Date(job.started)) / 60000)}` : ""}
      </span>
    </Card>
  );
}

function YourSlices({ d, fps, slug, busy, job }: { d: any; fps: number; slug: string; busy: boolean; job: any }) {
  const [del, setDel] = useState<any>(null);
  const [askClear, setAskClear] = useState(false);
  const [working, setWorking] = useState(false);
  const qc = useQueryClient();
  const say = useToast();
  const slices = shownSlices(d.slices || [], job, d.run);
  async function remove() {
    setWorking(true);
    try {
      await send("DELETE", `/api/games/${slug}/slices/${encodeURIComponent(del.name)}`);
      say(`Deleted ${del.name}`, "ok");
      setDel(null);
      qc.invalidateQueries({ queryKey: ["slices", slug] });
    } catch (e: any) { say(e.message, "bad"); setDel(null); } finally { setWorking(false); }
  }
  async function clear() {
    setWorking(true);
    try {
      const r = await post("/api/slices/cache/clear");
      say(`Slice cache cleared: ${bytes(r?.freed_bytes ?? 0)} freed`, "ok");
      setAskClear(false);
    } catch (e: any) { say(e.message, "bad"); setAskClear(false); } finally { setWorking(false); }
  }
  return (
    <Card title="Your slices" hint="in the slices folder on this machine"
      right={<button className="btn quiet sm" disabled={busy} title={busy ? "Not while a slice is being made" : undefined} onClick={() => setAskClear(true)}>Clear the slice cache</button>}>
      {slices.length === 0 ? <p className="muted small">No slices of this run yet.</p> : (
        <div className="table-wrap">
          <table className="t">
            <thead><tr><th>Slice</th><th>Part</th><th>From - to</th><th>Length</th><th>Size</th><th>Made</th><th>inspect_rig</th><th>Copy</th><th /></tr></thead>
            <tbody>{slices.map((s) => s.incomplete ? (
              // A folder the backend found half-made (a restart, a failed slice): nothing to open, only to delete.
              <tr key={s.name}>
                <td className="mono small">{s.name}</td>
                <td colSpan={7} className="muted small">incomplete (left by a restart or a failed slice) -- delete it</td>
                <td><button className="btn quiet sm" onClick={() => setDel(s)}>Delete</button></td>
              </tr>
            ) : (
              <tr key={s.name}>
                <td className="mono small">{s.name}</td>
                <td>{s.label}{s.kind === "4k" && <> · <b>4K</b> {s.camera}</>}</td>
                <td className="tnum nowrap">{startTxt(s.from_f, fps)}-{endTxt(s.to_f, fps)}</td>
                <td className="tnum">{mmss(s.seconds ?? (s.to_f - s.from_f) / fps)}</td>
                <td className="num nowrap">{bytes(s.size_bytes)}</td>
                <td className="muted small nowrap">{clock(s.made, true)}</td>
                <td>{s.kind === "4k" ? <span className="muted">4K video</span> : s.inspect ? "yes" : <span className="muted">no</span>}</td>
                <td>
                  <div className="row" style={{ gap: 4, flexWrap: "nowrap" }}>
                    <CopyButton text={s.host_path} label="Folder" />
                    {s.kind === "4k" && s.video_host_path && <CopyButton text={s.video_host_path} label="Video" />}
                    {s.kind !== "4k" && s.inspect && <CopyButton text={s.commands?.inspect_rig || ""} label="inspect_rig" />}
                    {s.kind !== "4k" && <CopyButton text={s.commands?.scrubviz || ""} label="scrubviz" />}
                  </div>
                </td>
                <td><button className="btn quiet sm" onClick={() => setDel(s)}>Delete</button></td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
      <p className="muted small">The copy buttons put the folder, or a viewer's line, on the clipboard: run the line in PowerShell to open the slice.</p>
      {del && (
        <Confirm title="Delete the slice" confirm="Delete" danger busy={working} onClose={() => setDel(null)} onConfirm={remove}>
          <p>The {del.incomplete ? "half-made folder" : "folder"} <span className="mono">{del.host_path || del.name}</span> is deleted from the slices folder. The app's downloads stay in its cache.</p>
        </Confirm>
      )}
      {askClear && (
        <Confirm title="Clear the slice cache" confirm="Clear the cache" danger busy={working} onClose={() => setAskClear(false)} onConfirm={clear}>
          <p>The app keeps what it downloaded for slices -- pieces of the camera videos, the data zips and the window worlds -- on its own disk, so the next slice of a run is quick. Clearing frees that space for every run; the next slice downloads again.</p>
          <p className="muted small">Your slices in the slices folder stay as they are.</p>
        </Confirm>
      )}
    </Card>
  );
}
