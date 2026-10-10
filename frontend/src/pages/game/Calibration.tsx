import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../../lib/api";
import { bytes, dateLong } from "../../lib/format";
import { BoxRun } from "../../components/BoxRun";
import { BoxesUp } from "../../components/BoxesUp";
import { Card, Checklist, Code, ErrorNote, Field, Loading, Pill, useToast } from "../../components/ui";
import { IFolder } from "../../components/icons";
import { Moments } from "./Marks";

const KEEP = (rel: string) => {
  const p = rel.replace(/\\/g, "/").split("/").filter(Boolean);
  const q = p.length > 1 && (p[1] === "rig.json" || p[1] === "calib") ? p.slice(1) : p;
  const last = q[q.length - 1] || "";
  return (q.length === 1 && q[0] === "rig.json") || (q[0] === "calib" && q.length > 1 && !/\.bak\d*$|\.tmp$/.test(last) && !last.includes(".bak"));
};

export default function Calibration({ game }: { game: any }) {
  const q = useQuery({ queryKey: ["calibration", game.slug], queryFn: () => get(`/api/games/${game.slug}/calibration`), refetchInterval: 15000 });
  const runs = useQuery({ queryKey: ["ingest", game.slug], queryFn: () => get(`/api/games/${game.slug}/ingest`), refetchInterval: 15000 });
  const qc = useQueryClient();
  const say = useToast();
  const nav = useNavigate();
  const [after, setAfter] = useState("2:00");
  const [secs, setSecs] = useState(120);
  const [reuse, setReuse] = useState("");
  const [folder, setFolder] = useState("D:\\Gamescope\\calibration\\" + game.slug);
  const [dl, setDl] = useState<any>(null);
  const [dims, setDims] = useState<{ length: string; width: string }>({ length: "", width: "" });
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<any>(null);
  const [res, setRes] = useState<any>(null);
  if (q.isLoading) return <Loading />;
  const cal = q.data?.calibration;
  const clip = q.data?.clip;
  const sampleRun = (runs.data?.runs || []).find((r: any) => r.kind === "sample");
  const state = cal?.state || "new";
  const refresh = () => { qc.invalidateQueries({ queryKey: ["calibration", game.slug] }); qc.invalidateQueries({ queryKey: ["ingest", game.slug] }); qc.invalidateQueries({ queryKey: ["game", game.slug] }); };

  async function cut() {
    setBusy("cut"); setErr(null);
    try { await post(`/api/games/${game.slug}/calibration/sample`, { after_kickoff: after, seconds: secs, reuse_from: reuse || null }); say("The sample box is starting", "ok"); refresh(); }
    catch (e) { setErr(e); } finally { setBusy(null); }
  }
  async function keepCalibration() {
    setBusy("keep"); setErr(null);
    try { await post(`/api/games/${game.slug}/calibration/keep`); say("Kept: later games can use this calibration", "ok"); refresh(); }
    catch (e) { say((e as any)?.message || "Could not keep it", "bad"); } finally { setBusy(null); }
  }
  async function links() {
    setBusy("dl"); setErr(null);
    try { setDl(await get(`/api/games/${game.slug}/calibration/download`)); } catch (e) { setErr(e); } finally { setBusy(null); }
  }
  async function upload() {
    setBusy("up"); setErr(null); setRes(null);
    try {
      const fd = new FormData();
      const keep = files.filter((f) => KEEP((f as any).webkitRelativePath || f.name));
      fd.append("paths", JSON.stringify(keep.map((f) => (f as any).webkitRelativePath || f.name)));
      keep.forEach((f) => fd.append("files", f, f.name));
      const r = await post(`/api/games/${game.slug}/calibration/upload`, fd);
      setRes(r);
      say(r.missing?.length ? "Uploaded -- some doors are not done yet" : "Calibration ready", r.missing?.length ? "bad" : "ok");
      refresh();
    } catch (e) { setErr(e); } finally { setBusy(null); }
  }
  const keep = files.filter((f) => KEEP((f as any).webkitRelativePath || f.name));

  return (
    <div className="stack">
      {game.role === "game" && <Moments game={game} />}
      <Card title="Calibration" hint="a short clip from every camera, calibrated on your machine"
        right={state === "ready" ? <><Pill state="ready">Ready</Pill><button className="btn sm" onClick={() => nav(`/games/${game.slug}/plan`)}>Next: plan and cut</button></> : <Pill state={state} />}>
        <div className="note small">Calibration sets the cameras' maps and their shared clock (the W anchors). The windows are cut on that clock, so it comes before planning.</div>
        {cal?.sample?.imported && <div className="note ok small">Imported: this game ran on the rig calibrated for {cal.sample.clip} (lock <code>{cal.lock?.sync}</code>, bundle <code>{cal.bundle_hash}</code>).</div>}
        {state === "ready" && cal?.bundle_key && (cal.library_key
          ? <div className="note ok small">Kept permanently at <code>{cal.library_key}</code>, so later games can use it.</div>
          : <div className="note warn small row" style={{ justifyContent: "space-between" }}>
              <span>The only copy of this calibration sits with the match data, which the hub deletes 30 days after the run.</span>
              <button className="btn sm" disabled={busy === "keep"} onClick={keepCalibration}>{busy === "keep" ? "Keeping…" : "Keep it permanently"}</button>
            </div>)}
      </Card>

      <div className="grid">
        <Card className="s6" title="1 · Cut the calibration clip">
          <div className="form">
            <Field label="Starts after kick-off" help="Into the first half, when play is open"><input className="input mono" value={after} onChange={(e) => setAfter(e.target.value)} /></Field>
            <Field label="Length (seconds)"><input className="input" type="number" min={30} max={600} value={secs} onChange={(e) => setSecs(Number(e.target.value))} /></Field>
            {(q.data?.reuse_candidates || []).length > 0 && (
              <Field label="Start from another game's calibration" help="Outlines, maps and their sway reference are copied in. Kit colours and the frame-lock are redone for this game, and its first check proves the cameras have not moved" full>
                <select className="select" value={reuse} onChange={(e) => setReuse(e.target.value)}><option value="">No, calibrate from scratch</option>
                  {q.data.reuse_candidates.map((g: any) => <option key={g.slug} value={g.slug}>{g.name} ({g.slug}{g.venue ? `, ${g.venue}` : ""}{g.played_on ? `, ${g.played_on}` : ""}{g.kept ? "" : ", expires with its match"})</option>)}</select>
              </Field>
            )}
          </div>
          <div className="row"><button className="btn" disabled={busy === "cut" || state === "sample_running"} onClick={cut}>{state === "sample_running" ? "Cutting…" : cal?.sample?.start && Object.keys(cal.sample.start).length ? "Cut a new calibration clip" : "Cut the calibration clip"}</button>
            <span className="muted small">Uses each camera's shared moment (the first kick-off) for the coarse clock.</span></div>
          <BoxesUp game={game} kind="ingest" skip={[sampleRun?.id]} />
          {sampleRun &&<BoxRun run={sampleRun} stages={[{ code: "census", name: "Read the file indexes", what: "The chapters the sample needs" }, { code: "cut", name: "Cut the calibration clip", what: "Every camera on the same moment, proved" }]} />}
        </Card>

        <Card className="s6" title="2 · Download it">
          {["sample_ready", "uploaded", "ready"].includes(state) && !cal?.sample?.imported ? (
            <>
              <Field label="Folder on your machine" help="Where the calibration clip goes; rig.json is written for this path"><input className="input mono" value={folder} onChange={(e) => setFolder(e.target.value)} /></Field>
              <div className="form">
                <Field label="Pitch length (m)" help="Measured, goal line to goal line"><input className="input" type="number" min={40} max={130} step={0.1} value={dims.length} onChange={(e) => setDims({ ...dims, length: e.target.value })} /></Field>
                <Field label="Pitch width (m)" help="Touchline to touchline"><input className="input" type="number" min={25} max={100} step={0.1} value={dims.width} onChange={(e) => setDims({ ...dims, width: e.target.value })} /></Field>
              </div>
              <div className="row">
                <a className="btn ghost" href={`/api/games/${game.slug}/calibration/setup.zip?folder=${encodeURIComponent(folder)}${dims.length && dims.width ? `&length=${dims.length}&width=${dims.width}` : ""}`}>Download setup.zip</a>
                <button className="btn ghost" onClick={links} disabled={busy === "dl"}>{busy === "dl" ? "…" : "Get the video links"}</button>
              </div>
              {dl && (
                <div className="stack">
                  <p className="small">Run this in PowerShell: it creates the folder and downloads every camera (links valid {dl.expires_hours} h). Then unzip setup.zip into the same folder.</p>
                  <Code text={dl.script} />
                </div>
              )}
            </>
          ) : <p className="muted">The links appear once the calibration clip is cut.</p>}
        </Card>
      </div>

      <Card title="3 · Calibrate on your machine" hint="the usual doors, in the CV checkout">
        <ol className="small" style={{ margin: 0, paddingLeft: 18, display: "grid", gap: 6 }}>
          <li>See what is owed: <code>python preflight.py --config {folder}\rig.json --clip {clip}</code></li>
          <li>Run the machine steps; it stops at each human door: <code>python run_clip.py --config {folder}\rig.json --clips {clip}</code></li>
          <li>The doors: the pitch outline (<code>define_roi.py</code>), the frame-lock in <code>run_calib.py</code> (dial, then <b>W</b>), and the identity links and painted lines in <code>autocalib_mark.py</code> (<b>F</b> fits the maps).</li>
          <li>When preflight shows the calibration doors done, upload the folder below.</li>
        </ol>
      </Card>

      <Card title="4 · Upload the calibrated folder" hint="only rig.json and calib/ are sent">
        <div className="row">
          <label className="btn ghost"><IFolder />Choose the calibration folder
            <input type="file" hidden multiple {...({ webkitdirectory: "", directory: "" } as any)} onChange={(e) => setFiles(Array.from(e.target.files || []))} /></label>
          {files.length > 0 && <span className="small">{keep.length} of {files.length} files kept ({bytes(keep.reduce((a, f) => a + f.size, 0))}); videos and outputs stay on your machine.</span>}
        </div>
        <ErrorNote error={err} />
        <div className="row"><button className="btn" disabled={!keep.length || busy === "up"} onClick={upload}>{busy === "up" ? "Checking and bundling…" : "Upload and check"}</button></div>
        {(res?.calibration?.checks || cal?.checks) && (
          <div className="stack">
            <div className="eyebrow">What the doors left behind {cal?.created_at && `· ${dateLong(cal.created_at)}`}</div>
            <Checklist items={res?.calibration?.checks || cal.checks} />
            {(res?.calibration || cal)?.state === "ready" && <div className="note ok small">Bundled as <code>{(res?.calibration || cal).bundle_key}</code>. The frame-lock for the windows: <code>{JSON.stringify((res?.calibration || cal).lock)}</code></div>}
          </div>
        )}
      </Card>
    </div>
  );
}

