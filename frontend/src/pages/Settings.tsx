import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post, put } from "../lib/api";
import { dateLong } from "../lib/format";
import { useSetup } from "../lib/session";
import { Shell } from "../components/Shell";
import { ENV_DEFAULTS, EnvForm } from "../components/EnvForm";
import { Card, Checklist, Code, ErrorNote, Field, Loading, useToast } from "../components/ui";

export default function SettingsPage() {
  const envs = useQuery({ queryKey: ["envs"], queryFn: () => get<any[]>("/api/environments") });
  const setup = useSetup();
  const about = useQuery({ queryKey: ["about"], queryFn: () => get("/api/about") });
  const [sel, setSel] = useState<number | null>(null);
  const env = (envs.data || []).find((e) => e.id === sel) || (envs.data || [])[0];
  return (
    <Shell title={<b>Settings</b>} crumbs={<span>Environment, database, console</span>}>
      {envs.isLoading ? <Loading /> : (
        <div className="grid">
          <div className="s8 stack">
            {(envs.data || []).length > 1 && (
              <div className="seg">{envs.data!.map((e) => <button key={e.id} className={env?.id === e.id ? "on" : ""} onClick={() => setSel(e.id)}>{e.name}</button>)}</div>
            )}
            {env && <EnvEditor key={env.id} env={env} />}
          </div>
          <div className="s4 stack">
            <Card title="Database">
              <dl className="kv small">
                <dt>Connection</dt><dd className="mono">{setup.data?.database?.url}</dd>
                <dt>From</dt><dd>{setup.data?.database?.source === "env" ? "CONSOLE_DATABASE_URL" : "the console's data volume"}</dd>
                <dt>Schema</dt><dd className="mono">{setup.data?.database?.schema}{setup.data?.database?.schema_from === "CONSOLE_DB_SCHEMA" ? " (CONSOLE_DB_SCHEMA)" : ""}</dd>
                <dt>Tables</dt><dd>{setup.data?.database?.revision} {setup.data?.database?.migrated ? "(current)" : "(behind)"}</dd>
              </dl>
              <p className="muted small">Short-term: a connection string. Next: IAM sign-in to the database, so no database password exists anywhere.</p>
            </Card>
            <Card title="Console">
              <dl className="kv small">
                <dt>Version</dt><dd>{about.data?.version}</dd>
                <dt>Pipeline checkout</dt><dd className="mono">{about.data?.cv_repo || "not found"}</dd>
                <dt>Data volume</dt><dd className="mono">{about.data?.data_dir}</dd>
                <dt>Re-runs</dt><dd>{about.data?.rerun_supported ? "supported by the pipeline" : "waiting for the pipeline change"}</dd>
              </dl>
            </Card>
            {env && <OperatorPolicy env={env} />}
            {env && <AppLogin env={env} />}
          </div>
        </div>
      )}
    </Shell>
  );
}

function EnvEditor({ env }: { env: any }) {
  const [v, setV] = useState<any>({ ...ENV_DEFAULTS, ...env });
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<any>(null);
  const [checks, setChecks] = useState<any>(env.checks);
  const qc = useQueryClient();
  const say = useToast();
  useEffect(() => setV({ ...ENV_DEFAULTS, ...env }), [env]);
  async function save() {
    setBusy("save"); setErr(null);
    try {
      const body: any = {};
      for (const k of Object.keys(v)) if (!["id", "created_at", "updated_at", "created_by", "checks", "image_name"].includes(k)) body[k] = v[k] === "" ? null : v[k];
      await put(`/api/environments/${env.id}`, body);
      say("Saved", "ok");
      qc.invalidateQueries({ queryKey: ["envs"] });
    } catch (e) { setErr(e); } finally { setBusy(null); }
  }
  async function check() {
    setBusy("check"); setErr(null);
    try { setChecks(await post(`/api/environments/${env.id}/check`)); qc.invalidateQueries({ queryKey: ["envs"] }); }
    catch (e) { setErr(e); } finally { setBusy(null); }
  }
  async function fix(key: string) {
    setBusy(key);
    try { await post(`/api/environments/${env.id}/fix/${key}`); say("Fixed", "ok"); await check(); }
    catch (e) { setErr(e); } finally { setBusy(null); }
  }
  return (
    <>
      <Card title={`Environment: ${env.name}`} hint={env.account_id ? `account ${env.account_id} · ${env.region}` : env.region}
        right={<><button className="btn ghost sm" onClick={check} disabled={!!busy}>{busy === "check" ? "Checking…" : "Check the environment"}</button><button className="btn sm" onClick={save} disabled={!!busy}>{busy === "save" ? "Saving…" : "Save"}</button></>}>
        <ErrorNote error={err} />
        {checks?.items && (
          <div className="stack">
            <div className="eyebrow">Last check · {dateLong(checks.at)}</div>
            <Checklist items={checks.items} onFix={fix} fixing={busy} />
          </div>
        )}
      </Card>
      <Card title="Settings"><EnvForm value={v} onChange={setV} compact /></Card>
    </>
  );
}

function OperatorPolicy({ env }: { env: any }) {
  const q = useQuery({ queryKey: ["operator-policy", env.id, env.updated_at], queryFn: () => get(`/api/environments/${env.id}/operator-policy`), retry: false });
  const text = q.data ? JSON.stringify(q.data, null, 2) : "";
  return (
    <Card title="Operator permission set" hint="Identity Center">
      <p className="muted small">The inline policy for the <b>{env.sso_role_name || "operator"}</b> permission set, written from this environment: everything the console does, no IAM changes, no secret reads, no deletes. Paste it in Identity Center → Permission sets → the set → Inline policy.</p>
      {q.error ? <ErrorNote error={q.error} /> : text && <Code text={text} />}
    </Card>
  );
}

function AppLogin({ env }: { env: any }) {
  const [pw, setPw] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const say = useToast();
  return (
    <Card title="App password for delivery" hint="write-only">
      <p className="muted small">The delivery box signs in to the club's app with this password. The console writes it to {env.app_login_secret || "SSM /gamescope/app-login"} and never reads it back.</p>
      <Field label="New password"><input className="input" type="password" value={pw} onChange={(e) => setPw(e.target.value)} autoComplete="new-password" /></Field>
      <ErrorNote error={err} />
      <div><button className="btn ghost sm" disabled={pw.length < 6 || busy} onClick={async () => {
        setBusy(true); setErr(null);
        try { await put(`/api/environments/${env.id}/app-login`, { password: pw }); setPw(""); say("Stored -- the console cannot read it back", "ok"); }
        catch (e) { setErr(e); } finally { setBusy(false); }
      }}>{busy ? "Storing…" : "Store the password"}</button></div>
    </Card>
  );
}
