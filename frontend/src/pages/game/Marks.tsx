import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, put } from "../../lib/api";
import { Card, ErrorNote, Loading, Pill, useToast } from "../../components/ui";

const ORDER = [["ko1", "Kick-off", "The whistle that starts the first half"], ["ht", "Half time", "The whistle that ends the first half"],
  ["ko2", "Second-half kick-off", "The whistle that starts the second half"], ["ft", "Full time", "The final whistle"]];

export default function Marks({ game }: { game: any }) {
  const q = useQuery({ queryKey: ["marks", game.slug], queryFn: () => get(`/api/games/${game.slug}/marks`) });
  const [cam, setCam] = useState("");
  const [m, setM] = useState<Record<string, { chapter: string; time: string }>>({});
  const [ko, setKo] = useState<Record<string, { chapter: string; time: string }>>({});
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
  const timeOk = (t: string) => /^(\d+:)?\d{1,2}:\d{2}(\.\d+)?$/.test(t.trim());
  const complete = ORDER.every(([k]) => m[k]?.chapter && timeOk(m[k]?.time || ""));
  async function save() {
    setBusy(true); setErr(null);
    try {
      const kickoffs: any = {};
      for (const c of cams) if (c !== cam && ko[c]?.chapter && timeOk(ko[c].time)) kickoffs[c] = ko[c];
      await put(`/api/games/${game.slug}/marks`, { camera: cam, marks: m, kickoffs });
      say("Marks saved", "ok");
      qc.invalidateQueries({ queryKey: ["marks", game.slug] });
      qc.invalidateQueries({ queryKey: ["game", game.slug] });
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <div className="grid">
      <Card className="s7" title="Phase marks" hint="in one camera's chapter time, as the console utility asks"
        right={d.complete ? <Pill state="done">Set</Pill> : <Pill state="waiting">Not set</Pill>}>
        <p className="muted small">Watch one camera's chapters and note the whistle times. Only playing time is processed (plus 5 s either side).</p>
        <div className="field" style={{ maxWidth: 260 }}><label>Camera you timed</label>
          <select className="select" value={cam} onChange={(e) => setCam(e.target.value)}>{cams.map((c) => <option key={c}>{c}</option>)}</select></div>
        <table className="t">
          <thead><tr><th>Mark</th><th>Chapter file</th><th style={{ width: 130 }}>Time (mm:ss)</th></tr></thead>
          <tbody>
            {ORDER.map(([k, label, help]) => (
              <tr key={k}>
                <td><div style={{ fontWeight: 600 }}>{label}</div><div className="muted small">{help}</div></td>
                <td><select className="select" value={m[k]?.chapter || ""} onChange={(e) => setM({ ...m, [k]: { ...m[k], chapter: e.target.value } })}>
                  <option value="">Choose…</option>{chapters.map((c: string) => <option key={c}>{c}</option>)}</select></td>
                <td><input className={`input mono ${m[k]?.time && !timeOk(m[k].time) ? "bad" : ""}`} value={m[k]?.time || ""} placeholder="10:25"
                  onChange={(e) => setM({ ...m, [k]: { ...m[k], time: e.target.value } })} /></td>
              </tr>
            ))}
          </tbody>
        </table>
        <ErrorNote error={err} />
        <div className="row">
          <button className="btn" disabled={busy || !complete} onClick={save}>{busy ? "Saving…" : "Save the marks"}</button>
          {d.complete && <button className="btn ghost" onClick={() => nav(`/games/${game.slug}/copy`)}>Next: copy the footage</button>}
        </div>
      </Card>
      <Card className="s5" title="Kick-off on the other cameras" hint="for the calibration sample">
        <p className="muted small">The first kick-off in each other camera's chapter time. It lines the cameras up to within a second, so the calibration sample shows the same moment everywhere. Calibration then sets the exact lock.</p>
        <table className="t">
          <tbody>{cams.filter((c) => c !== cam).map((c) => (
            <tr key={c}>
              <td className="mono">{c}</td>
              <td><select className="select" value={ko[c]?.chapter || ""} onChange={(e) => setKo({ ...ko, [c]: { ...ko[c], chapter: e.target.value } })}>
                <option value="">Chapter…</option>{(d.cams[c] || []).map((x: string) => <option key={x}>{x}</option>)}</select></td>
              <td style={{ width: 110 }}><input className={`input mono ${ko[c]?.time && !timeOk(ko[c].time) ? "bad" : ""}`} placeholder="4:12" value={ko[c]?.time || ""}
                onChange={(e) => setKo({ ...ko, [c]: { ...ko[c], time: e.target.value } })} /></td>
            </tr>
          ))}</tbody>
        </table>
      </Card>
    </div>
  );
}
