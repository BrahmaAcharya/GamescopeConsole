import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { post } from "../lib/api";
import { useSetup } from "../lib/session";
import { Mark } from "../components/icons";
import { ENV_DEFAULTS, EnvForm } from "../components/EnvForm";
import { ErrorNote, Field, Loading } from "../components/ui";

export default function SetupPage() {
  const setup = useSetup();
  const qc = useQueryClient();
  const nav = useNavigate();
  const [url, setUrl] = useState("");
  const [schema, setSchema] = useState("");
  const [env, setEnv] = useState<any>(ENV_DEFAULTS);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  if (setup.isLoading) return <Loading />;
  const s = setup.data;
  const dbReady = s?.database?.ok && s?.database?.migrated;
  const step = !dbReady ? 1 : s.database.environments === 0 ? 2 : 3;

  async function saveDb() {
    setBusy(true); setErr(null);
    try { await post("/api/setup/database", { url, schema_name: schema.trim() || null }); await qc.invalidateQueries({ queryKey: ["setup"] }); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  }
  async function saveEnv() {
    setBusy(true); setErr(null);
    try {
      const body = { ...env, account_id: env.account_id || null, sso_account_id: env.sso_account_id || null, key_name: env.key_name || null,
        bucket: env.bucket || null, pulls_root: env.pulls_root || null };
      await post("/api/environments", body);
      await qc.invalidateQueries({ queryKey: ["setup"] });
      nav("/signin");
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }

  return (
    <div style={{ minHeight: "100%", display: "flex", justifyContent: "center", padding: "6vh 16px" }}>
      <div style={{ width: "min(760px, 100%)" }} className="stack">
        <div className="row" style={{ gap: 14 }}>
          <svg style={{ width: 40, height: 40 }} viewBox="0 0 34 34"><circle cx="17" cy="17" r="15" fill="none" stroke="var(--accent)" strokeWidth="1.5" /><path d="M17 2 V32" stroke="var(--accent)" strokeWidth="1.5" /><circle cx="17" cy="17" r="5.5" fill="none" stroke="var(--accent)" strokeWidth="1.5" /></svg>
          <div><div className="eyebrow">First launch</div><h2 style={{ fontSize: 26, fontWeight: 300 }}>Set up the Gamescope Console</h2></div>
        </div>
        <ol className="stages" style={{ gridTemplateColumns: "repeat(3, 1fr)", minWidth: 0, background: "var(--surface)", boxShadow: "var(--shadow)", borderRadius: 4 }}>
          {["Database", "AWS environment", "Sign in"].map((n, i) => (
            <li key={n} className={`stage ${i + 1 < step ? "done" : i + 1 === step ? "now" : ""}`}>
              <span className="sdot">{i + 1 < step && <svg viewBox="0 0 12 12"><path d="m2.5 6.2 2.3 2.3 4.7-4.9" /></svg>}</span>
              <span className="name">{n}</span>
              <span className="what">{["Where the console keeps its records", "Where the fleet runs", "Prove who you are"][i]}</span>
            </li>
          ))}
        </ol>
        {step === 1 && (
          <section className="card">
            <div className="card-head"><h2>Connect the database</h2><span className="hint">PostgreSQL on RDS</span></div>
            {s?.database?.source === "env" ? (
              <div className="note warn">The connection string comes from <code>CONSOLE_DATABASE_URL</code>, but it does not work: {s.database.error}. Fix it there and restart the container.</div>
            ) : (
              <>
                <p className="muted">Everything the console records lives here: games, sources, runs, steps, review marks, deliveries and every action. Footage and results stay in S3.</p>
                <Field label="Connection string" help="postgresql://user:password@host:5432/database -- kept on the console's data volume, readable by its owner only. Short-term: IAM sign-in to the database replaces it.">
                  <input className="input mono" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="postgresql://gamescope:…@….rds.amazonaws.com:5432/gamescope" autoFocus />
                </Field>
                {s?.database?.schema_from === "CONSOLE_DB_SCHEMA" ? (
                  <div className="note small">Schema <code>{s.database.schema}</code> comes from <code>CONSOLE_DB_SCHEMA</code>.</div>
                ) : (
                  <Field label="Schema (optional)" help="Leave empty for public. Created on connect if missing and this user may; else the database owner runs CREATE SCHEMA <name> AUTHORIZATION <console user> once.">
                    <input className="input mono" value={schema} onChange={(e) => setSchema(e.target.value)} placeholder="public" />
                  </Field>
                )}
                {s?.database?.configured && s?.database?.error && <div className="note warn small">The saved connection fails: {s.database.error}</div>}
                <ErrorNote error={err} />
                <div className="row"><button className="btn" disabled={!url || busy} onClick={saveDb}>{busy ? "Connecting…" : "Connect and create the tables"}</button></div>
              </>
            )}
          </section>
        )}
        {step === 2 && (
          <section className="card">
            <div className="card-head"><h2>Describe the AWS environment</h2><span className="hint">nothing secret is stored</span></div>
            <EnvForm value={env} onChange={setEnv} />
            <ErrorNote error={err} />
            <div className="row"><button className="btn" disabled={busy || !env.name} onClick={saveEnv}>{busy ? "Saving…" : "Save and sign in"}</button></div>
          </section>
        )}
        {step === 3 && (
          <section className="card">
            <div className="card-head"><h2>Ready</h2></div>
            <p>The database and the environment are set. Sign in to continue.</p>
            <div className="row"><button className="btn" onClick={() => nav("/signin")}>Sign in</button></div>
          </section>
        )}
        <p className="muted small">Console {s?.version} · pipeline checkout {s?.cv_ok ? <code>{s.cv_repo}</code> : <b style={{ color: "var(--bad-ink)" }}>not found -- set CONSOLE_CV_REPO</b>}</p>
      </div>
    </div>
  );
}

export { Mark };
