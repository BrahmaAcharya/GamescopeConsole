import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../lib/api";
import { CopyButton, ErrorNote, Loading, Spinner } from "../components/ui";
import { useSetup } from "../lib/session";
import { IShield } from "../components/icons";

export default function SignInPage() {
  const envs = useQuery({ queryKey: ["envs-boot"], queryFn: () => get<any[]>("/api/environments/bootstrap") });
  const setup = useSetup();
  const qc = useQueryClient();
  const nav = useNavigate();
  const [envId, setEnvId] = useState<number | null>(null);
  const [flow, setFlow] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [code, setCode] = useState("");
  const timer = useRef<number | null>(null);
  const env = (envs.data || []).find((e) => e.id === envId) || (envs.data || [])[0];

  useEffect(() => () => { if (timer.current) window.clearTimeout(timer.current); }, []);

  async function done() {
    await qc.invalidateQueries({ queryKey: ["me"] });
    nav("/");
  }
  async function poll(f: any) {
    try {
      const r = await post("/api/auth/sso/poll", { flow_id: f.flow_id, environment_id: env.id });
      if (r.state === "done") return done();
      if (r.state === "pending") { timer.current = window.setTimeout(() => poll(f), (f.interval || 5) * 1000); return; }
      setFlow(null);
      setErr(r.state === "expired" ? "The code expired. Start again." : `Sign-in refused: ${r.error || r.state}`);
    } catch (e) { setFlow(null); setErr(e); }
  }
  async function start() {
    setErr(null); setBusy(true);
    try {
      if (env.auth_mode === "profile") { await post("/api/auth/profile", { environment_id: env.id }); return done(); }
      if (env.auth_mode === "mfa_role") { await post("/api/auth/mfa", { environment_id: env.id, code }); setCode(""); return done(); }
      const f = await post("/api/auth/sso/start", { environment_id: env.id });
      setFlow(f);
      window.open(f.verification_uri_complete, "_blank", "noopener");
      timer.current = window.setTimeout(() => poll(f), (f.interval || 5) * 1000);
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }

  if (envs.isLoading) return <Loading />;
  return (
    <div style={{ minHeight: "100%", display: "grid", placeItems: "center", padding: "16px" }}>
      <section className="card" style={{ width: "min(460px, 100%)", gap: 18 }}>
        <div className="row" style={{ gap: 12 }}>
          <svg style={{ width: 38, height: 38 }} viewBox="0 0 34 34"><circle cx="17" cy="17" r="15" fill="none" stroke="var(--accent)" strokeWidth="1.5" /><path d="M17 2 V32" stroke="var(--accent)" strokeWidth="1.5" /><circle cx="17" cy="17" r="5.5" fill="none" stroke="var(--accent)" strokeWidth="1.5" /><circle cx="17" cy="17" r="1.6" fill="var(--accent)" /></svg>
          <div><div className="eyebrow">Gamescope Console</div><h2 style={{ fontSize: 22, fontWeight: 300 }}>Sign in</h2></div>
        </div>
        {(envs.data || []).length > 1 && (
          <div className="field"><label>Environment</label>
            <select className="select" value={env?.id} onChange={(e) => setEnvId(Number(e.target.value))}>
              {envs.data!.map((e) => <option key={e.id} value={e.id}>{e.name} ({e.region})</option>)}
            </select></div>
        )}
        {env && env.auth_mode === "sso" && !env.sso_ready && (
          <div className="note warn small">This environment has no Identity Center details yet. Add them in Settings, or sign in with a profile for now.</div>
        )}
        {env && env.auth_mode === "mfa_role" && !env.mfa_ready && (
          <div className="note warn small">This environment has no IAM user + MFA details yet: the profile, the role and the MFA device (Settings).</div>
        )}
        {env?.auth_mode === "mfa_role" && !flow ? (
          <form className="col" style={{ gap: 12 }} onSubmit={(e) => { e.preventDefault(); if (/^\d{6}$/.test(code) && !busy) start(); }}>
            <p className="muted small">Signs in as the console's IAM user (profile "{env.aws_profile}"), which can only assume the operator role, and only with your MFA code.</p>
            <input className="input mono" style={{ fontSize: 24, letterSpacing: ".3em", textAlign: "center" }} inputMode="numeric" autoComplete="one-time-code"
              maxLength={6} placeholder="000000" value={code} autoFocus onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))} />
            <button className="btn" style={{ justifyContent: "center" }} disabled={busy || !env.mfa_ready || code.length !== 6} type="submit">
              <IShield />{busy ? "Signing in…" : "Sign in with the MFA code"}
            </button>
          </form>
        ) : !flow ? (
          <>
            <p className="muted small">{env?.auth_mode === "profile"
              ? `Uses the AWS profile "${env.aws_profile || "default"}" on this machine. Long-lived keys: move to Identity Center when you can.`
              : "Your browser opens the IAM Identity Center page. Sign in with your password and MFA, then approve the code shown here."}</p>
            <button className="btn" style={{ justifyContent: "center" }} disabled={busy || !env || (env.auth_mode === "sso" && !env.sso_ready)} onClick={start}>
              <IShield />{busy ? "Starting…" : env?.auth_mode === "profile" ? "Sign in with the profile" : "Sign in with AWS"}
            </button>
          </>
        ) : (
          <div className="col" style={{ alignItems: "center", textAlign: "center", gap: 14 }}>
            <div className="muted small">Approve this code on the Identity Center page</div>
            <div className="mono" style={{ fontSize: 30, letterSpacing: ".12em", fontWeight: 500 }}>{flow.user_code}</div>
            <div className="row" style={{ justifyContent: "center" }}>
              <a className="btn ghost sm" href={flow.verification_uri_complete} target="_blank" rel="noreferrer">Open the sign-in page</a>
              <CopyButton text={flow.verification_uri_complete} label="Copy link" />
            </div>
            <div className="row muted small"><Spinner /> Waiting for your approval…</div>
          </div>
        )}
        <ErrorNote error={err} />
        {setup.data?.dev_signin && !flow && (
          <div className="note warn small">
            Development mode: look at the screens without AWS (every AWS action fails in this session).{" "}
            <button className="btn quiet sm" onClick={async () => { try { await post("/api/auth/dev"); await done(); } catch (e) { setErr(e); } }}>Preview without AWS</button>
          </div>
        )}
        <p className="muted small">Every session signs in. The credentials stay in the console's memory and end with the session.</p>
      </section>
    </div>
  );
}
