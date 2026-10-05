import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, put } from "../../lib/api";
import { Card, ErrorNote, Loading, Pill, useToast } from "../../components/ui";

const ORDER = [["ko1", "Kick-off", "The whistle that starts the first half"], ["ht", "Half time", "The whistle that ends the first half"],
  ["ko2", "Second-half kick-off", "The whistle that starts the second half"], ["ft", "Full time", "The final whistle"]];
const timeOk = (t: string) => /^(\d+:)?\d{1,2}:\d{2}(\.\d+)?$/.test((t || "").trim());
type Pt = { chapter: string; time: string };

function useMarks(slug: string) {
  return useQuery({ queryKey: ["marks", slug], queryFn: () => get(`/api/games/${slug}/marks`) });
}

function PointRow({ label, help, chapters, v, onChange, placeholder }: { label: string; help?: string; chapters: string[]; v: Pt; onChange: (p: Pt) => void; placeholder?: string }) {
  return (
    <tr>
      <td><div style={{ fontWeight: 600 }}>{label}</div>{help && <div className="muted small">{help}</div>}</td>
      <td><select className="select" value={v?.chapter || ""} onChange={(e) => onChange({ ...v, chapter: e.target.value })}>
        <option value="">Choose…</option>{chapters.map((c) => <option key={c}>{c}</option>)}</select></td>
      <td style={{ width: 130 }}><input className={`input mono ${v?.time && !timeOk(v.time) ? "bad" : ""}`} value={v?.time || ""} placeholder={placeholder || "10:25"}
        onChange={(e) => onChange({ ...v, time: e.target.value })} /></td>
    </tr>
  );
}

export default function Marks({ game }: { game: any }) {
  if (game.role === "sample" || game.role === "clip") return <Stretches game={game} />;
  return <Whistles game={game} />;
}

// One shared sharp moment on every camera: the calibration clip is cut on it (a game's coarse clock).
export function Moments({ game }: { game: any }) {
  const q = useMarks(game.slug);
  const [ko, setKo] = useState<Record<string, Pt>>({});
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const qc = useQueryClient();
  const say = useToast();
  useEffect(() => {
    const d = q.data;
    if (!d) return;
    const kk: any = {};
    for (const c of Object.keys(d.cams || {})) kk[c] = d.kickoffs?.[c] ? { chapter: d.kickoffs[c].chapter, time: d.kickoffs[c].time } : { chapter: "", time: "" };
    setKo(kk);
  }, [q.data]);
  if (q.isLoading) return <Loading />;
  const d = q.data;
  const cams = Object.keys(d.cams || {});
  if (!cams.length) return <Card title="One moment on every camera"><p className="muted">Connect the footage first: the moment is a chapter time.</p></Card>;
  const complete = cams.every((c) => ko[c]?.chapter && timeOk(ko[c]?.time));
  async function save() {
    setBusy(true); setErr(null);
    try {
      await put(`/api/games/${game.slug}/moments`, { moments: ko });
      say("Moments saved", "ok");
      qc.invalidateQueries({ queryKey: ["marks", game.slug] });
      qc.invalidateQueries({ queryKey: ["calibration", game.slug] });
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <Card title="One moment on every camera" hint="the calibration clip's coarse clock"
      right={d.complete ? <Pill state="done">Set</Pill> : <Pill state="waiting">Not set</Pill>}>
      <p className="muted small">The same sharp moment in each camera's own chapter time: the first kick-off is the natural one. It lines the cameras up to within a second; the frame-lock (W) then sets them exactly.</p>
      <table className="t">
        <tbody>{cams.map((c) => <PointRow key={c} label={c} chapters={d.cams[c] || []} v={ko[c]} placeholder="0:41" onChange={(p) => setKo({ ...ko, [c]: p })} />)}</tbody>
      </table>
      <ErrorNote error={err} />
      <div className="row"><button className="btn" disabled={busy || !complete} onClick={save}>{busy ? "Saving…" : "Save the moments"}</button></div>
    </Card>
  );
}

function Stretches({ game }: { game: any }) {
  const q = useMarks(game.slug);
  const most = game.role === "sample" ? 2 : 1;
  const [cam, setCam] = useState("");
  const [st, setSt] = useState<{ start: Pt; end: Pt }[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const qc = useQueryClient();
  const say = useToast();
  const nav = useNavigate();
  useEffect(() => {
    const d = q.data;
    if (!d) return;
    setCam(d.camera || Object.keys(d.cams || {})[0] || "");
    const have = (d.stretches || []).map((x: any) => ({ start: { chapter: x.start.chapter, time: x.start.time }, end: { chapter: x.end.chapter, time: x.end.time } }));
    while (have.length < most) have.push({ start: { chapter: "", time: "" }, end: { chapter: "", time: "" } });
    setSt(have);
  }, [q.data, most]);
  if (q.isLoading) return <Loading />;
  const d = q.data;
  const cams = Object.keys(d.cams || {});
  if (!cams.length) return <Card title="Stretch"><p className="muted">The game's footage is not connected yet.</p></Card>;
  const chapters = d.cams[cam] || [];
  const filled = st.filter((x) => x.start.chapter && timeOk(x.start.time) && x.end.chapter && timeOk(x.end.time));
  const blank = (x: any) => !x.start.chapter && !x.start.time && !x.end.chapter && !x.end.time;
  const ok = filled.length >= 1 && st.every((x) => blank(x) || filled.includes(x));
  async function save() {
    setBusy(true); setErr(null);
    try {
      await put(`/api/games/${game.slug}/stretches`, { camera: cam, stretches: filled });
      say("Saved", "ok");
      qc.invalidateQueries({ queryKey: ["marks", game.slug] });
      qc.invalidateQueries({ queryKey: ["game", game.slug] });
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  const sample = game.role === "sample";
  return (
    <Card title={sample ? "The sample's two stretches" : "The clip's stretch"} hint="in one camera's chapter time"
      right={d.complete ? <Pill state="done">Set</Pill> : <Pill state="waiting">Not set</Pill>}>
      <p className="muted small">{sample
        ? "Early: 5 minutes starting where the calibration clip starts, an A/B against the calibration. Late: 5 minutes well into the second half, the out-of-sample test Sep-19 needed."
        : "1 to 2 minutes, whatever you want assessed. Its data and four 720p videos go to the app on their own fixture, shown as a full game."}</p>
      <div className="field" style={{ maxWidth: 260 }}><label>Camera you timed</label>
        <select className="select" value={cam} onChange={(e) => setCam(e.target.value)}>{cams.map((c) => <option key={c}>{c}</option>)}</select></div>
      <table className="t">
        <thead><tr><th>Mark</th><th>Chapter file</th><th style={{ width: 130 }}>Time (mm:ss)</th></tr></thead>
        <tbody>{st.map((x, i) => [
          <PointRow key={`s${i}`} label={sample ? (i === 0 ? "Early: start" : "Late: start") : "Start"} chapters={chapters} v={x.start}
            onChange={(p) => setSt(st.map((y, j) => (j === i ? { ...y, start: p } : y)))} />,
          <PointRow key={`e${i}`} label={sample ? (i === 0 ? "Early: end" : "Late: end") : "End"} chapters={chapters} v={x.end}
            onChange={(p) => setSt(st.map((y, j) => (j === i ? { ...y, end: p } : y)))} />,
        ])}</tbody>
      </table>
      <ErrorNote error={err} />
      <div className="row">
        <button className="btn" disabled={busy || !ok} onClick={save}>{busy ? "Saving…" : "Save"}</button>
        {d.complete && <button className="btn ghost" onClick={() => nav(`/games/${game.slug}/plan`)}>Next: cut</button>}
      </div>
    </Card>
  );
}

function Whistles({ game }: { game: any }) {
  const q = useMarks(game.slug);
  const run = game.role === "full";
  const [cam, setCam] = useState("");
  const [m, setM] = useState<Record<string, Pt>>({});
  const [ko, setKo] = useState<Record<string, Pt>>({});
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const qc = useQueryClient();
  const say = useToast();
  const nav = useNavigate();
  useEffect(() => {
    const d = q.data;
    if (!d) return;
    const cams = Object.keys(d.cams || {});
    setCam(d.camera || cams[0] || "");
    const mm: any = {};
    for (const [k] of ORDER) mm[k] = d.marks?.[k] ? { chapter: d.marks[k].chapter, time: d.marks[k].time } : { chapter: "", time: "" };
    setM(mm);
    const kk: any = {};
    for (const c of cams) kk[c] = d.kickoffs?.[c] ? { chapter: d.kickoffs[c].chapter, time: d.kickoffs[c].time } : { chapter: "", time: "" };
    setKo(kk);
  }, [q.data]);
  if (q.isLoading) return <Loading />;
  const d = q.data;
  const cams = Object.keys(d.cams || {});
  if (!cams.length) return <Card title="Phase marks"><p className="muted">Connect the footage source first: the marks are chapter times.</p></Card>;
  const chapters = d.cams[cam] || [];
  const complete = ORDER.every(([k]) => m[k]?.chapter && timeOk(m[k]?.time || ""));
  async function save() {
    setBusy(true); setErr(null);
    try {
      const kickoffs: any = {};
      if (!run) for (const c of cams) if (c !== cam && ko[c]?.chapter && timeOk(ko[c].time)) kickoffs[c] = ko[c];
      await put(`/api/games/${game.slug}/marks`, { camera: cam, marks: m, kickoffs });
      say("Marks saved", "ok");
      qc.invalidateQueries({ queryKey: ["marks", game.slug] });
      qc.invalidateQueries({ queryKey: ["game", game.slug] });
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <div className="grid">
      <Card className={run ? "s12" : "s7"} title={run ? "The whistles" : "Phase marks"} hint="in one camera's chapter time, as the console utility asks"
        right={d.complete ? <Pill state="done">Set</Pill> : <Pill state="waiting">Not set</Pill>}>
        <p className="muted small">Watch one camera's chapters and note the whistle times. Only playing time is processed (plus 5 s either side){run ? ", and the sample's stretches are not processed twice" : ""}.</p>
        <div className="field" style={{ maxWidth: 260 }}><label>Camera you timed</label>
          <select className="select" value={cam} onChange={(e) => setCam(e.target.value)}>{cams.map((c) => <option key={c}>{c}</option>)}</select></div>
        <table className="t">
          <thead><tr><th>Mark</th><th>Chapter file</th><th style={{ width: 130 }}>Time (mm:ss)</th></tr></thead>
          <tbody>{ORDER.map(([k, label, help]) => <PointRow key={k} label={label} help={help} chapters={chapters} v={m[k]} onChange={(p) => setM({ ...m, [k]: p })} />)}</tbody>
        </table>
        <ErrorNote error={err} />
        <div className="row">
          <button className="btn" disabled={busy || !complete} onClick={save}>{busy ? "Saving…" : "Save the marks"}</button>
          {d.complete && <button className="btn ghost" onClick={() => nav(`/games/${game.slug}/${run ? "plan" : "copy"}`)}>{run ? "Next: cut" : "Next: copy the footage"}</button>}
        </div>
      </Card>
      {!run && (
        <Card className="s5" title="Kick-off on the other cameras" hint="for the calibration sample">
          <p className="muted small">The first kick-off in each other camera's chapter time. It lines the cameras up to within a second, so the calibration sample shows the same moment everywhere. Calibration then sets the exact lock.</p>
          <table className="t">
            <tbody>{cams.filter((c) => c !== cam).map((c) => (
              <PointRow key={c} label={c} chapters={d.cams[c] || []} v={ko[c]} placeholder="4:12" onChange={(p) => setKo({ ...ko, [c]: p })} />
            ))}</tbody>
          </table>
        </Card>
      )}
    </div>
  );
}
