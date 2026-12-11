import { useState } from "react";
import { Field } from "./ui";

export const ENV_DEFAULTS = {
  name: "gamescope", region: "us-east-1", auth_mode: "sso", aws_profile: "gamescope", sso_start_url: "", sso_region: "us-east-1",
  sso_account_id: "", sso_role_name: "GamescopeOperator", role_arn: "", mfa_serial: "", role_hours: 1, account_id: "", bucket: "", store_prefix: "matches",
  queue_camera: "", queue_fuse: "", queue_dlq: "", asg_name: "gamescope-fleet", launch_template: "gamescope-worker",
  worker_role: "gamescope-worker", ingest_role: "gamescope-ingest", security_group: "gamescope-ssh", key_name: "",
  image_id: "", worker_types: ["g6.xlarge", "g5.xlarge", "g6.2xlarge", "g5.2xlarge"], max_boxes: 48, auto_topup: true,
  app_api_base: "", app_ui_base: "", app_club_id: "", app_login_email: "", pulls_root: "",
  capture_bucket: "", capture_queue: "", capture_test: false,
};

export function parseFleetFiles(workerAws: string, image: string, cur: any) {
  const out: any = {};
  if (workerAws.trim()) {
    const w = JSON.parse(workerAws.replace(/^﻿/, ""));
    if (w.store?.startsWith("s3://")) {
      const [b, ...rest] = w.store.slice(5).split("/");
      out.bucket = b;
      out.store_prefix = rest.join("/") || "matches";
    }
    if (w.region) out.region = w.region;
    if (w.queues?.camera) out.queue_camera = w.queues.camera;
    if (w.queues?.fuse) out.queue_fuse = w.queues.fuse;
    if (w.queues?.dlq) out.queue_dlq = w.queues.dlq;
    const m = /amazonaws\.com\/(\d{12})\//.exec(w.queues?.camera || "");
    if (m) { out.account_id = m[1]; if (!cur.sso_account_id) out.sso_account_id = m[1]; }
  }
  if (image.trim()) {
    const i = JSON.parse(image.replace(/^﻿/, ""));
    if (i.image_id) out.image_id = i.image_id;
  }
  return out;
}

export function EnvForm({ value, onChange, compact }: { value: any; onChange: (v: any) => void; compact?: boolean }) {
  const v = value;
  const set = (k: string) => (e: any) => onChange({ ...v, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  const [wa, setWa] = useState("");
  const [img, setImg] = useState("");
  const [err, setErr] = useState<string | null>(null);
  return (
    <div className="stack">
      <div className="form">
        <Field label="Name" help="What you call this AWS environment"><input className="input" value={v.name} onChange={set("name")} /></Field>
        <Field label="Region"><input className="input" value={v.region} onChange={set("region")} /></Field>
      </div>

      <div className="col">
        <div className="eyebrow">How you sign in</div>
        <div className="choice">
          <button type="button" className={v.auth_mode === "sso" ? "on" : ""} onClick={() => onChange({ ...v, auth_mode: "sso" })}>
            <span className="rec">Recommended</span><b>IAM Identity Center</b><span>Password + MFA every session; short-lived credentials kept in memory only.</span>
          </button>
          <button type="button" className={v.auth_mode === "mfa_role" ? "on" : ""} onClick={() => onChange({ ...v, auth_mode: "mfa_role" })}>
            <b>IAM user + MFA</b><span>A user that can only assume the operator role, and only with your phone's code. Short-lived credentials.</span>
          </button>
          <button type="button" className={v.auth_mode === "profile" ? "on" : ""} onClick={() => onChange({ ...v, auth_mode: "profile" })}>
            <b>AWS profile</b><span>The long-lived keys in your user folder. A bridge until Identity Center is on.</span>
          </button>
        </div>
        {v.auth_mode === "sso" ? (
          <div className="form">
            <Field label="Start URL" help="From Identity Center: Settings → AWS access portal URL" full><input className="input" placeholder="https://d-xxxxxxxxxx.awsapps.com/start" value={v.sso_start_url} onChange={set("sso_start_url")} /></Field>
            <Field label="Identity Center region"><input className="input" value={v.sso_region} onChange={set("sso_region")} /></Field>
            <Field label="Account id"><input className="input mono" value={v.sso_account_id} onChange={set("sso_account_id")} /></Field>
            <Field label="Permission set (role)" help="The Operator permission set"><input className="input" value={v.sso_role_name} onChange={set("sso_role_name")} /></Field>
          </div>
        ) : v.auth_mode === "mfa_role" ? (
          <div className="form">
            <Field label="Profile with the user's access key" help="In your .aws folder (mounted read-only into the container); its only right is to assume the role"><input className="input mono" value={v.aws_profile ?? ""} onChange={set("aws_profile")} /></Field>
            <Field label="Session hours" help="At most the role's maximum session duration (AWS default 1)"><input className="input" type="number" min={1} max={12} value={v.role_hours ?? 1} onChange={(e) => onChange({ ...v, role_hours: Number(e.target.value) })} /></Field>
            <Field label="Operator role ARN" help="IAM → Roles → the role → ARN" full><input className="input mono" placeholder="arn:aws:iam::<account>:role/<name>" value={v.role_arn ?? ""} onChange={set("role_arn")} /></Field>
            <Field label="MFA device ARN" help="IAM → Users → the user → Security credentials → Multi-factor authentication → Identifier" full><input className="input mono" placeholder="arn:aws:iam::<account>:mfa/<name>" value={v.mfa_serial ?? ""} onChange={set("mfa_serial")} /></Field>
          </div>
        ) : (
          <div className="form">
            <Field label="Profile name" help="The profile in ~/.aws (mounted read-only into the container)"><input className="input" value={v.aws_profile} onChange={set("aws_profile")} /></Field>
          </div>
        )}
      </div>

      <details open={!compact}>
        <summary className="eyebrow" style={{ cursor: "pointer" }}>The fleet (adopt the existing one)</summary>
        <div className="stack" style={{ marginTop: 12 }}>
          <div className="note small">Paste <code>worker_aws.json</code> and <code>image.json</code> from the match folder to fill these in. They hold no secrets.</div>
          <div className="form">
            <Field label="worker_aws.json"><textarea className="textarea mono" value={wa} onChange={(e) => setWa(e.target.value)} placeholder='{"region": "us-east-1", "store": "s3://...", "queues": {...}}' /></Field>
            <Field label="image.json"><textarea className="textarea mono" value={img} onChange={(e) => setImg(e.target.value)} placeholder='{"image_id": "ami-..."}' /></Field>
          </div>
          <div className="row">
            <button type="button" className="btn ghost sm" onClick={() => {
              try { onChange({ ...v, ...parseFleetFiles(wa, img, v) }); setErr(null); } catch (e: any) { setErr(`Not valid JSON: ${e.message}`); }
            }}>Fill from these files</button>
            {err && <span className="small" style={{ color: "var(--bad-ink)" }}>{err}</span>}
          </div>
          <div className="form">
            <Field label="Account id"><input className="input mono" value={v.account_id} onChange={set("account_id")} /></Field>
            <Field label="Hub bucket"><input className="input mono" value={v.bucket} onChange={set("bucket")} /></Field>
            <Field label="Camera queue URL" full><input className="input mono" value={v.queue_camera} onChange={set("queue_camera")} /></Field>
            <Field label="Fusion queue URL" full><input className="input mono" value={v.queue_fuse} onChange={set("queue_fuse")} /></Field>
            <Field label="Dead-letter queue URL" full><input className="input mono" value={v.queue_dlq} onChange={set("queue_dlq")} /></Field>
            <Field label="Machine image"><input className="input mono" value={v.image_id} onChange={set("image_id")} placeholder="ami-..." /></Field>
            <Field label="Security group"><input className="input mono" value={v.security_group} onChange={set("security_group")} /></Field>
            <Field label="Box types" help="Comma list, cheapest first"><input className="input mono" value={(v.worker_types || []).join(", ")} onChange={(e) => onChange({ ...v, worker_types: e.target.value.split(",").map((x) => x.trim()).filter(Boolean) })} /></Field>
            <Field label="Most boxes at once"><input className="input" type="number" min={1} max={500} value={v.max_boxes} onChange={(e) => onChange({ ...v, max_boxes: Number(e.target.value) })} /></Field>
            <Field label="SSH key pair (legacy)" help="Leave blank: boxes are reached through Session Manager"><input className="input mono" value={v.key_name ?? ""} onChange={set("key_name")} /></Field>
            <Field label="Pulled windows folder" help="Inside the console, e.g. /pulls (review reads it)"><input className="input mono" value={v.pulls_root ?? ""} onChange={set("pulls_root")} /></Field>
          </div>
          <label className="check"><input type="checkbox" checked={!!v.auto_topup} onChange={set("auto_topup")} /> Top up with on-demand boxes when spot gives less than half after 10 minutes</label>
        </div>
      </details>

      <details>
        <summary className="eyebrow" style={{ cursor: "pointer" }}>The phones' uploads (capture app)</summary>
        <div className="form" style={{ marginTop: 12 }}>
          <Field label="Capture bucket" help="Where the capture app uploads, e.g. gamescope-capture-(account id)"><input className="input mono" value={v.capture_bucket ?? ""} onChange={set("capture_bucket")} /></Field>
          <Field label="Its events queue URL" help="Blank = the bucket is only listed, every hour" full><input className="input mono" value={v.capture_queue ?? ""} onChange={set("capture_queue")} /></Field>
        </div>
        <label className="check"><input type="checkbox" checked={!!v.capture_test} onChange={set("capture_test")} /> Also list capture-test/ (the app team's test uploads)</label>
      </details>

      <details>
        <summary className="eyebrow" style={{ cursor: "pointer" }}>The club's app (delivery)</summary>
        <div className="form" style={{ marginTop: 12 }}>
          <Field label="API base" help="Blank = the pipeline's default"><input className="input mono" value={v.app_api_base ?? ""} onChange={set("app_api_base")} /></Field>
          <Field label="App address" help="Where fixtures are viewed"><input className="input mono" value={v.app_ui_base ?? ""} onChange={set("app_ui_base")} /></Field>
          <Field label="Club id"><input className="input mono" value={v.app_club_id ?? ""} onChange={set("app_club_id")} /></Field>
          <Field label="Login (username)"><input className="input" value={v.app_login_email ?? ""} onChange={set("app_login_email")} /></Field>
        </div>
      </details>
    </div>
  );
}
