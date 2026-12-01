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
import { AutoCalibrate } from "./AutoCalibrate";

const KEEP = (rel: string) => {
  const p = rel.replace(/\\/g, "/").split("/").filter(Boolean);
  const q = p.length > 1 && (p[1] === "rig.json" || p[1] === "calib") ? p.slice(1) : p;
  const last = q[q.length - 1] || "";
  return (q.length === 1 && q[0] === "rig.json") || (q[0] === "calib" && q.length > 1 && !/\.bak\d*$|\.tmp$/.test(last) && !last.includes(".bak"));
};

// the prep box's stages (backend catalog.PREP_STAGES; its log lines "prep: ...")
const PREP_STAGES = [
  { code: "fetch", name: "Fetch the clip and your outlines", what: "Every camera's calibration clip + the outlines you uploaded" },
  { code: "kits", name: "Kit colours", what: "Measured only when you uploaded none" },
  { code: "sway", name: "Anti-wobble", what: "Each camera's sway, and its reference frame (the clip's first frame)" },
  { code: "boxes", name: "Find every player and the ball", what: "Every camera, two at once" },
  { code: "pack", name: "Pack the results", what: "Sway, boxes, tracks and ball -- the crops stay on the box" },
];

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
  const [ofiles, setOfiles] = useState<File[]>([]);
  const [itype, setItype] = useState("g5.2xlarge");
  const [prepDl, setPrepDl] = useState<any>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<any>(null);
  const [perr, setPerr] = useState<any>(null);
  const [derr, setDerr] = useState<any>(null);
  const [res, setRes] = useState<any>(null);
  if (q.isLoading) return <Loading />;
  const cal = q.data?.calibration;
  const clip = q.data?.clip;
  const sampleRun = (runs.data?.runs || []).find((r: any) => r.kind === "sample");
  const prepRun = (runs.data?.runs || []).find((r: any) => r.kind === "prep");
  const state = cal?.state || "new";
  const prep = cal?.prep || null;
  const cams: string[] = Object.keys(cal?.sample?.start || {}).sort();
  const cut = ["sample_ready", "uploaded", "ready"].includes(state) && !cal?.sample?.imported;
  const reused = !!cal?.sample?.reuse_from;
  const refresh = () => { qc.invalidateQueries({ queryKey: ["calibration", game.slug] }); qc.invalidateQueries({ queryKey: ["ingest", game.slug] }); qc.invalidateQueries({ queryKey: ["game", game.slug] }); };

  async function cutClip() {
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
    try { setDl(await get(`/api/games/${game.slug}/calibration/download?folder=${encodeURIComponent(folder)}`)); } catch (e) { setErr(e); } finally { setBusy(null); }
  }
  async function uploadOutlines() {
    setBusy("outl"); setPerr(null);
    try {
      const fd = new FormData();
      const kept = ofiles.filter((f) => KEEP((f as any).webkitRelativePath || f.name));
      fd.append("paths", JSON.stringify(kept.map((f) => (f as any).webkitRelativePath || f.name)));
      kept.forEach((f) => fd.append("files", f, f.name));
      await post(`/api/games/${game.slug}/calibration/outlines`, fd);
      say("Outlines uploaded -- the box can run", "ok");
      refresh();
    } catch (e) { setPerr(e); } finally { setBusy(null); }
  }
  async function startPrep() {
    setBusy("prep"); setPerr(null); setPrepDl(null);
    try { await post(`/api/games/${game.slug}/calibration/prep`, { itype }); say("The prep box is starting", "ok"); refresh(); }
    catch (e) { setPerr(e); } finally { setBusy(null); }
  }
  async function prepLinks() {
    setBusy("pdl"); setDerr(null);
    try { setPrepDl(await get(`/api/games/${game.slug}/calibration/prep/download?folder=${encodeURIComponent(folder)}`)); }
    catch (e) { setDerr(e); } finally { setBusy(null); }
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
        <div className="note small">Calibration sets the cameras' maps and their shared clock (the frame-lock). The windows are cut on that clock, so it comes before planning.</div>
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
          <div className="row"><button className="btn" disabled={busy === "cut" || state === "sample_running"} onClick={cutClip}>{state === "sample_running" ? "Cutting…" : cal?.sample?.start && Object.keys(cal.sample.start).length ? "Cut a new calibration clip" : "Cut the calibration clip"}</button>
            <span className="muted small">Uses each camera's shared moment (the first kick-off) for the coarse clock.</span></div>
          <BoxesUp game={game} kind="ingest" skip={[sampleRun?.id, prepRun?.id]} />
          {sampleRun &&<BoxRun run={sampleRun} stages={[{ code: "census", name: "Read the file indexes", what: "The chapters the sample needs" }, { code: "cut", name: "Cut the calibration clip", what: "Every camera on the same moment, proved" }]} />}
        </Card>

        <Card className="s6" title="2 · Download it">
          {cut ? (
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
                  <p className="small">Run this in PowerShell: it creates <code>{folder}</code> and downloads every camera (links valid {dl.expires_hours} h). Then unzip setup.zip into the same folder.</p>
                  <Code text={dl.script} />
                </div>
              )}
            </>
          ) : <p className="muted">The links appear once the calibration clip is cut.</p>}
        </Card>
      </div>

      <Card title="3 · Outlines, then the box" hint="you click the outlines; a GPU box finds the players and measures the wobble"
        right={prep?.state ? <Pill state={{ outlines: "waiting", running: "running", ready: "done", failed: "failed" }[prep.state as string] || prep.state}>{{ outlines: "Outlines uploaded", running: "Box running", ready: "Box done", failed: "Box failed" }[prep.state as string] || prep.state}</Pill> : undefined}>
        {!cut ? <p className="muted">Cut and download the calibration clip first.</p> : reused ? (
          <div className="note small">Not needed: the outlines, maps and sway reference came from <b>{cal.sample.reuse_from}</b>. Do the frame-lock below (dial, then <b>W</b>) and upload the folder: <code>python run_calib.py --config "{folder}\rig.json" --clip {clip}</code></div>
        ) : (
          <div className="stack">
            <ol className="small" style={{ margin: 0, paddingLeft: 18, display: "grid", gap: 8 }}>
              <li>Click each camera's pitch outline, from the CV checkout (wheel zooms, Enter saves). The clips arrive with card 2's script -- run it and unzip setup.zip into the folder first:
                <Code text={cams.map((c) => `python define_roi.py --video "${folder}\\${c}\\${clip}.mp4" --out "${folder}\\calib\\${c}\\roi.json"`).join("\r\n")} />
                <span className="muted">Kit colours: put a <code>kits.json</code> in <code>calib\</code> if you have one; without it the box measures a proposal (the Kit colours tab decides the game either way).</span></li>
              <li>Upload the outlines (pick the calibration folder; only rig.json and calib/ are sent):
                <div className="row" style={{ marginTop: 6 }}>
                  <label className="btn ghost"><IFolder />Choose the calibration folder
                    <input type="file" hidden multiple {...({ webkitdirectory: "", directory: "" } as any)} onChange={(e) => setOfiles(Array.from(e.target.files || []))} /></label>
                  <button className="btn" disabled={!ofiles.length || busy === "outl" || prep?.state === "running"} onClick={uploadOutlines}>{busy === "outl" ? "Uploading…" : "Upload outlines"}</button>
                  {ofiles.length > 0 && <span className="small">{ofiles.filter((f) => KEEP((f as any).webkitRelativePath || f.name)).length} of {ofiles.length} files kept</span>}
                </div>
                {prep?.checks && <Checklist items={prep.checks} />}</li>
              <li>Prepare on a box: anti-wobble (each camera's sway and its reference frame) and every player and the ball on all {cams.length} cameras -- the GPU work that took hours on a laptop.
                <div className="row" style={{ marginTop: 6 }}>
                  <select className="select" style={{ width: "auto" }} value={itype} onChange={(e) => setItype(e.target.value)}>
                    <option value="g5.2xlarge">g5.2xlarge (A10G, 32 GB -- two cameras at once)</option>
                    <option value="g5.xlarge">g5.xlarge (A10G, 16 GB)</option>
                  </select>
                  <button className="btn" disabled={!prep || prep.state === "running" || busy === "prep"} onClick={startPrep}>{busy === "prep" ? "Starting…" : prep?.state === "ready" || prep?.state === "failed" ? "Prepare again" : "Prepare on a box"}</button>
                </div></li>
            </ol>
            <ErrorNote error={perr} />
            {prep?.state === "failed" && <div className="note bad small">The prep box failed: {prep.error}. Its log is below; fix what it names (often an outline) and prepare again.</div>}
            <BoxesUp game={game} kind="ingest" skip={[sampleRun?.id, prepRun?.id]} />
            {prepRun && prep?.run_id === prepRun.id && <BoxRun run={prepRun} stages={PREP_STAGES} />}
          </div>
        )}
      </Card>

      <Card title="4 · The maps: auto calibration" hint="GamescopeCalib runs here, on your calibration folder; it asks for clicks only where it must">
        {reused ? <p className="muted">Not needed for a reused calibration.</p>
          : prep?.state !== "ready" ? <p className="muted">Appears when the box has finished.</p> : (
          <div className="stack">
            {prep.summary?.cams && <div className="small">{Object.entries(prep.summary.cams).map(([c, v]: [string, any]) => `${c}: ${v.tracks} tracks over ${v.frames} frames`).join(" · ")}</div>}
            {prep.summary?.kits === "measured" && <div className="note small">The box measured the kit colours: check its contact sheet <code>{folder}\out\kits_preview_{clip}.jpg</code> once its work is in the folder (one row of crops per colour band). A white or black kit needs the shirt model by hand; the Kit colours tab decides the game.</div>}
            <AutoCalibrate game={game} folder={folder} onReady={refresh} />
            <details>
              <summary className="small" style={{ cursor: "pointer" }}><b>The hand route</b> -- the fallback for a FAIL, or a camera the auto run cannot solve</summary>
              <div className="stack" style={{ marginTop: 8 }}>
                <div className="row"><button className="btn ghost" onClick={prepLinks} disabled={busy === "pdl"}>{busy === "pdl" ? "…" : "Get the download script"}</button>
                  <span className="small muted">Only when the box's work is not in the folder yet (the auto run fetches it itself).</span></div>
                <ErrorNote error={derr} />
                {prepDl && <><p className="small">Run this in PowerShell from the CV checkout (link valid {prepDl.expires_hours} h): it downloads the box's work into <code>{folder}</code> and unpacks it.</p><Code text={prepDl.script} /></>}
                <ol className="small" style={{ margin: 0, paddingLeft: 18, display: "grid", gap: 6 }}>
                  <li>The frame-lock -- <b>autocalib_mark refuses without it</b>: <code>python run_calib.py --config "{folder}\rig.json" --clip {clip}</code> (Tab to each camera, a sharp event, dial, then <b>W</b>).</li>
                  <li>The identity links and painted lines (<b>F</b> fits the maps): <code>python autocalib_mark.py --config "{folder}\rig.json" --clip {clip}</code>. Never F on a folder the auto run exported into: run the auto calibration again instead.</li>
                  <li>Upload the folder (card 5).</li>
                </ol>
              </div>
            </details>
          </div>
        )}
      </Card>

      <Card title="5 · Upload the calibrated folder" hint="the hand route -- the auto calibration bundles the folder itself; only rig.json and calib/ are sent">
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

