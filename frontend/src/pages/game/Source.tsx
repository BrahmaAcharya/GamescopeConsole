import { useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post, put } from "../../lib/api";
import { bytes, dateLong } from "../../lib/format";
import { Card, Code, CopyButton, ErrorNote, Field, Loading, Pill, useToast } from "../../components/ui";
import { IBucket, IDrive } from "../../components/icons";
import { DriveStop, driveStops, useDriveCheck } from "../../components/DriveCheck";

const AUTH_WORD: Record<string, string> = { service_account: "Service account", oauth: "Drive owner's consent", legacy_ssm: "The existing Drive token",
  same_account: "Our own account", role: "The client's read-only role", keys: "Access keys" };

export default function Source({ game }: { game: any }) {
  const q = useQuery({ queryKey: ["source", game.slug], queryFn: () => get(`/api/games/${game.slug}/source`) });
  const [params, setParams] = useSearchParams();
  const say = useToast();
  const [changing, setChanging] = useState(false);
  useEffect(() => {
    if (params.get("connected")) { say("Google Drive connected", "ok"); setParams({}); }
    if (params.get("oauth_error")) { say(`Google sign-in failed: ${params.get("oauth_error")}`, "bad"); setParams({}); }
  }, [params, say, setParams]);
  if (q.isLoading) return <Loading />;
  const s = q.data?.source;
  return (
    <div className="stack">
      {s && !changing ? <Connected game={game} s={s} onChange={() => setChanging(true)} /> : <Connect game={game} onDone={() => setChanging(false)} canCancel={!!s} />}
      {(q.data?.history || []).length > 1 && (
        <Card title="Earlier sources" hint="kept as history">
          <table className="t"><tbody>{q.data.history.map((h: any) => (
            <tr key={h.id}><td>{h.kind === "drive" ? "Google Drive" : "S3"}</td><td>{AUTH_WORD[h.auth] || h.auth}</td><td className="mono small">{h.drive_root_folder_id || `${h.s3_bucket}/${h.s3_prefix || ""}`}</td>
              <td>{h.active ? <Pill state="done">Active</Pill> : <Pill state="cancelled">Replaced</Pill>}</td><td className="muted small">{dateLong(h.created_at)}</td></tr>
          ))}</tbody></table>
        </Card>
      )}
    </div>
  );
}

function Connected({ game, s, onChange }: { game: any; s: any; onChange: () => void }) {
  const qc = useQueryClient();
  const say = useToast();
  const nav = useNavigate();
  const [dest, setDest] = useState({ bucket: s.destination_bucket || "", prefix: s.destination_prefix || "", copy_originals: s.copy_originals });
  const [err, setErr] = useState<any>(null);
  const check = useDriveCheck(game.slug, { enabled: s.kind === "drive" });
  const byCam = useMemo(() => {
    const m: Record<string, any[]> = {};
    for (const f of s.files || []) (m[f.camera] ||= []).push(f);
    return m;
  }, [s]);
  async function saveDest() {
    try { await put(`/api/games/${game.slug}/source/destination`, dest); say("Destination saved", "ok"); qc.invalidateQueries({ queryKey: ["source", game.slug] }); }
    catch (e) { setErr(e); }
  }
  return (
    <div className="grid">
      {driveStops(check.data) && <div className="s12"><DriveStop check={check.data} busy={check.isFetching} onRecheck={() => check.refetch()} /></div>}
      <Card className="s8" title={<>{s.kind === "drive" ? "Google Drive" : "Amazon S3"} <span className="muted" style={{ fontSize: 13 }}>· {AUTH_WORD[s.auth] || s.auth}</span></>}
        hint={s.tested_at ? `tested ${dateLong(s.tested_at)}` : "not tested by the console"}
        right={<><button className="btn quiet sm" onClick={onChange}>Change the source</button>{game.role === "game"
          ? <button className="btn sm" onClick={() => nav(`/games/${game.slug}/copy`)}>Next: copy the footage</button>
          : <button className="btn sm" onClick={() => nav(`/games/${game.slug}/marks`)}>Next: phase marks</button>}</>}>
        <dl className="kv">
          {s.kind === "drive" ? <><dt>Folder</dt><dd className="mono small">{s.drive_root_folder_id}</dd></> : <><dt>Bucket</dt><dd className="mono small">s3://{s.s3_bucket}/{s.s3_prefix}</dd></>}
          {s.identity && <><dt>Identity</dt><dd className="mono small">{s.identity}</dd></>}
          <dt>Credential</dt><dd className="mono small">{s.secret_ref || "none (read through a role)"}</dd>
          <dt>Total</dt><dd>{(s.files || []).length} files{s.total_bytes ? ` · ${bytes(s.total_bytes)}` : ""}</dd>
        </dl>
        <div className="table-wrap">
          <table className="t">
            <thead><tr><th>Camera</th><th>Folder</th><th>Chapters</th><th className="num">Size</th><th>Copied</th></tr></thead>
            <tbody>{Object.entries(s.cams || {}).map(([cam, v]: any) => {
              const fs = byCam[cam] || [];
              return (
                <tr key={cam}><td className="mono">{cam}</td><td>{v.dir}</td><td className="small">{(v.chapters || []).join(", ")}</td>
                  <td className="num">{bytes(fs.reduce((a, f) => a + (f.size_bytes || 0), 0)) }</td>
                  <td>{fs.length && fs.every((f) => f.copied_at) ? <Pill state="done">All</Pill> : fs.some((f) => f.copied_at) ? <Pill state="running">{fs.filter((f) => f.copied_at).length} of {fs.length}</Pill> : <span className="muted small">not yet</span>}</td></tr>
              );
            })}</tbody>
          </table>
        </div>
      </Card>
      <Card className="s4" title="Destination" hint={s.kind === "s3" ? "the footage stays where it is" : "where the copy goes"}>
        {s.kind === "s3" ? (
          <p className="muted">An S3 source is read in place: nothing is copied. The cuts and results go to the hub bucket.</p>
        ) : (
          <>
            <Field label="Bucket"><input className="input mono" value={dest.bucket} onChange={(e) => setDest({ ...dest, bucket: e.target.value })} /></Field>
            <Field label="Prefix"><input className="input mono" value={dest.prefix} onChange={(e) => setDest({ ...dest, prefix: e.target.value })} /></Field>
            <label className="check"><input type="checkbox" checked={dest.copy_originals} onChange={(e) => setDest({ ...dest, copy_originals: e.target.checked })} /> Copy the original chapters first (recommended)</label>
            <p className="muted small">Copying first lets you calibrate while the copy runs; every later step then reads from S3 in-region.</p>
            <ErrorNote error={err} />
            <div><button className="btn ghost sm" onClick={saveDest}>Save the destination</button></div>
          </>
        )}
      </Card>
    </div>
  );
}

function Connect({ game, onDone, canCancel }: { game: any; onDone: () => void; canCancel: boolean }) {
  const [kind, setKind] = useState<"drive" | "s3">("drive");
  return (
    <Card title="Where is the footage?" hint={game.role === "edge" ? "the Drive folder that HOLDS the phone's record folder (the one with mosaic…, proxy.mp4, coords.jsonl)" : "one folder per camera inside it (CAM1, CAM2, ...)"} right={canCancel ? <button className="btn quiet sm" onClick={onDone}>Cancel</button> : null}>
      <div className="choice">
        <button className={kind === "drive" ? "on" : ""} onClick={() => setKind("drive")}><IDrive className="" /><b>Google Drive</b><span>A shared match folder in Drive</span></button>
        {game.role !== "edge" && <button className={kind === "s3" ? "on" : ""} onClick={() => setKind("s3")}><IBucket className="" /><b>Amazon S3</b><span>A bucket in our account or a client's</span></button>}
      </div>
      {kind === "drive" ? <DriveForm game={game} onDone={onDone} /> : <S3Form game={game} onDone={onDone} />}
    </Card>
  );
}

function DriveForm({ game, onDone }: { game: any; onDone: () => void }) {
  const [mode, setMode] = useState<"sa" | "oauth" | "legacy">("sa");
  const [folder, setFolder] = useState("");
  const [key, setKey] = useState("");
  const [cid, setCid] = useState("");
  const [csec, setCsec] = useState("");
  const [cams, setCams] = useState(game.role === "edge" ? `{
  "camera_01": {"dir": "<the record folder>", "chapters": ["mosaic-002.mp4", "proxy.mp4", "coords.jsonl"]}
}` : `{
  "camera_01": {"dir": "CAM1", "chapters": ["GX010010.MP4", "GX020010.MP4"]},
  "camera_02": {"dir": "CAM2", "chapters": ["GX010017.MP4", "GX020017.MP4"]}
}`);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const qc = useQueryClient();
  const say = useToast();
  const email = useMemo(() => { try { return JSON.parse(key).client_email as string; } catch { return null; } }, [key]);
  const redirect = `${window.location.origin}/api/oauth/google/callback`;
  const check = useDriveCheck(game.slug, { auth: "legacy_ssm", folder, enabled: mode === "legacy" });
  const stopped = mode === "legacy" && driveStops(check.data);
  async function go() {
    setBusy(true); setErr(null);
    try {
      if (mode === "sa") await post(`/api/games/${game.slug}/source/drive/service-account`, { folder, key_json: key });
      else if (mode === "legacy") await post(`/api/games/${game.slug}/source/drive/legacy`, { folder, cams: JSON.parse(cams) });
      else { const r = await post(`/api/games/${game.slug}/source/drive/oauth/start`, { folder, client_id: cid, client_secret: csec }); window.location.href = r.url; return; }
      say("Connected -- the files are listed below", "ok");
      setKey("");
      qc.invalidateQueries({ queryKey: ["source", game.slug] });
      qc.invalidateQueries({ queryKey: ["game", game.slug] });
      onDone();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <div className="stack">
      <div className="seg" role="group">
        <button className={mode === "sa" ? "on" : ""} onClick={() => setMode("sa")}>Service account (recommended)</button>
        <button className={mode === "oauth" ? "on" : ""} onClick={() => setMode("oauth")}>As the Drive owner</button>
        <button className={mode === "legacy" ? "on" : ""} onClick={() => setMode("legacy")}>The existing token</button>
      </div>
      <Field label="Match folder" help="The Drive link or the folder id"><input className="input mono" value={folder} onChange={(e) => setFolder(e.target.value)} placeholder="https://drive.google.com/drive/folders/…" /></Field>
      {mode === "sa" && (
        <>
          <ol className="small" style={{ margin: 0, paddingLeft: 18, display: "grid", gap: 4 }}>
            <li>In Google Cloud: create a service account, then a JSON key for it (IAM &amp; Admin → Service accounts → Keys).</li>
            <li>Enable the Google Drive API on that project.</li>
            <li>In Drive: share the match folder with the service account's email, as Viewer.</li>
            <li>Paste the key below. The console tests it, stores it in AWS Secrets Manager, and forgets it.</li>
          </ol>
          <Field label="Service-account key (JSON)" help={email ? <>Share the folder with <b className="mono">{email}</b> <CopyButton text={email} /></> : "The whole file"}>
            <textarea className="textarea mono" value={key} onChange={(e) => setKey(e.target.value)} placeholder='{"type": "service_account", ...}' />
          </Field>
          <label className="btn quiet sm" style={{ alignSelf: "flex-start" }}>Choose the key file<input type="file" accept=".json,application/json" hidden onChange={async (e) => { const f = e.target.files?.[0]; if (f) setKey(await f.text()); }} /></label>
        </>
      )}
      {mode === "oauth" && (
        <>
          <ol className="small" style={{ margin: 0, paddingLeft: 18, display: "grid", gap: 4 }}>
            <li>In Google Cloud: create an OAuth client of type Web application, with this redirect address:</li>
          </ol>
          <Code text={redirect} />
          <ol start={2} className="small" style={{ margin: 0, paddingLeft: 18, display: "grid", gap: 4 }}>
            <li>Publish the OAuth consent screen. In Testing, Google expires the token after 7 days.</li>
            <li>Enter the client below. Google asks the Drive owner to approve read-only access, and the token goes straight to Secrets Manager.</li>
          </ol>
          <div className="form">
            <Field label="Client id"><input className="input mono" value={cid} onChange={(e) => setCid(e.target.value)} /></Field>
            <Field label="Client secret"><input className="input mono" type="password" value={csec} onChange={(e) => setCsec(e.target.value)} autoComplete="off" /></Field>
          </div>
        </>
      )}
      {mode === "legacy" && (
        <>
          <div className="note warn small">Uses the Drive token already in SSM (<code>/gamescope/rclone-conf</code>). The console never reads a secret, so it can check only the token's age and cannot list the files: give the camera folders and chapters below.</div>
          <DriveStop check={check.data} busy={check.isFetching} onRecheck={() => check.refetch()} />
          <Field label="Cameras" help="camera → folder → chapter files, in order"><textarea className="textarea mono" style={{ minHeight: 140 }} value={cams} onChange={(e) => setCams(e.target.value)} /></Field>
        </>
      )}
      <ErrorNote error={err} />
      <div className="row"><button className={stopped ? "btn quiet" : "btn"} disabled={busy || !folder || (mode === "sa" && !key) || (mode === "oauth" && (!cid || !csec))} onClick={go}>
        {busy ? "Testing…" : mode === "oauth" ? "Continue to Google" : stopped ? "Connect anyway" : "Connect and list the files"}</button></div>
    </div>
  );
}

function S3Form({ game, onDone }: { game: any; onDone: () => void }) {
  const [mode, setMode] = useState<"same_account" | "role" | "keys">("role");
  const [f, setF] = useState({ bucket: "", prefix: "", region: "", role_arn: "", external_id: "", access_key_id: "", secret_access_key: "" });
  const [tpl, setTpl] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const qc = useQueryClient();
  const say = useToast();
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  async function template() {
    try { const t = await get(`/api/games/${game.slug}/source/s3/role-template?bucket=${encodeURIComponent(f.bucket)}&prefix=${encodeURIComponent(f.prefix)}`); setTpl(t); setF((x) => ({ ...x, external_id: t.external_id })); }
    catch (e) { setErr(e); }
  }
  async function go() {
    setBusy(true); setErr(null);
    try {
      await post(`/api/games/${game.slug}/source/s3`, { ...f, mode, region: f.region || null });
      say("Connected -- the files are listed below", "ok");
      qc.invalidateQueries({ queryKey: ["source", game.slug] });
      qc.invalidateQueries({ queryKey: ["game", game.slug] });
      onDone();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <div className="stack">
      <div className="seg" role="group">
        <button className={mode === "role" ? "on" : ""} onClick={() => setMode("role")}>A client's bucket (recommended)</button>
        <button className={mode === "same_account" ? "on" : ""} onClick={() => setMode("same_account")}>Our own account</button>
        <button className={mode === "keys" ? "on" : ""} onClick={() => setMode("keys")}>Access keys</button>
      </div>
      <div className="form">
        <Field label="Bucket"><input className="input mono" value={f.bucket} onChange={set("bucket")} /></Field>
        <Field label="Prefix" help="The folder holding CAM1, CAM2, ..."><input className="input mono" value={f.prefix} onChange={set("prefix")} /></Field>
        <Field label="Region" help="Blank = the environment's"><input className="input mono" value={f.region} onChange={set("region")} /></Field>
      </div>
      {mode === "role" && (
        <div className="stack">
          <p className="small">The client creates a read-only role in their account that trusts ours. No keys change hands.</p>
          <div><button className="btn ghost sm" disabled={!f.bucket} onClick={template}>Make the client's role policies</button></div>
          {tpl && (
            <div className="grid">
              <div className="s6 col"><div className="eyebrow">Trust policy</div><Code text={JSON.stringify(tpl.trust_policy, null, 2)} /></div>
              <div className="s6 col"><div className="eyebrow">Permissions policy</div><Code text={JSON.stringify(tpl.permissions_policy, null, 2)} /></div>
              <div className="s12 small">External id: <b className="mono">{tpl.external_id}</b> <CopyButton text={tpl.external_id} /></div>
            </div>
          )}
          <div className="form">
            <Field label="The role's ARN" help="arn:aws:iam::<their account>:role/<name>"><input className="input mono" value={f.role_arn} onChange={set("role_arn")} /></Field>
            <Field label="External id"><input className="input mono" value={f.external_id} onChange={set("external_id")} /></Field>
          </div>
        </div>
      )}
      {mode === "same_account" && <p className="small muted">The ingest role reads the bucket directly; give it read access to this prefix if it lives outside the hub.</p>}
      {mode === "keys" && (
        <div className="form">
          <Field label="Access key id"><input className="input mono" value={f.access_key_id} onChange={set("access_key_id")} autoComplete="off" /></Field>
          <Field label="Secret access key" help="Tested, stored in Secrets Manager, never shown again"><input className="input mono" type="password" value={f.secret_access_key} onChange={set("secret_access_key")} autoComplete="off" /></Field>
        </div>
      )}
      <ErrorNote error={err} />
      <div className="row"><button className="btn" disabled={busy || !f.bucket || (mode === "role" && !f.role_arn) || (mode === "keys" && (!f.access_key_id || !f.secret_access_key))} onClick={go}>{busy ? "Testing…" : "Connect and list the files"}</button></div>
    </div>
  );
}
