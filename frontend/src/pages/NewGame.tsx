import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { get, post } from "../lib/api";
import { Shell } from "../components/Shell";
import { ErrorNote, Field } from "../components/ui";

const KINDS = [
  { kind: "full", title: "Full game", what: "The whistles split it into halves. Starts with a 5 + 5 minute sample; the rest runs after your OK." },
  { kind: "clip", title: "Small clip", what: "A stretch of 1 to 2 minutes, no whistles. Ships to the app as one fixture, shown as a full game." },
  { kind: "phones", title: "Full game, phones", what: "2 to 4 phones uploaded by the capture app. Not made here: the game appears by itself on the Phones page once the cameras are in." },
  { kind: "edge", title: "Edge record", what: "One camera's record from the phone or an NVR (its boxes, track ids and crops). The whistles split it into halves; each half becomes a viewer clip." },
];

export default function NewGamePage() {
  const [params] = useSearchParams();
  const [kind, setKind] = useState(["clip", "edge", "phones"].includes(params.get("kind") || "") ? params.get("kind") as string : "full");
  const [f, setF] = useState({ name: "", slug: "", played_on: "", venue: "", home_team: "", away_team: "", notes: "" });
  const [slugTouched, setSlugTouched] = useState(false);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const nav = useNavigate();
  const qc = useQueryClient();
  const set = (k: string) => (e: any) => setF((x) => ({ ...x, [k]: e.target.value }));

  useEffect(() => {
    if (slugTouched || f.name.trim().length < 2) return;
    const t = window.setTimeout(() => {
      get(`/api/games/suggest-slug?name=${encodeURIComponent(f.name)}&kind=${kind}`).then((r) => setF((x) => ({ ...x, slug: r.slug }))).catch(() => {});
    }, 300);
    return () => window.clearTimeout(t);
  }, [f.name, slugTouched, kind]);

  const slugOk = /^[a-z][a-z0-9]{1,8}$/.test(f.slug);
  async function create() {
    setBusy(true); setErr(null);
    try {
      const g = await post("/api/games", { ...f, kind, played_on: f.played_on || null });
      await qc.invalidateQueries({ queryKey: ["games"] });
      nav(`/games/${g.slug}/source`);
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <Shell title={<><b>New game</b></>} crumbs={<><a href="/">Games</a><span>/</span><span>New</span></>}>
      <section className="card" style={{ maxWidth: 760 }}>
        <div className="card-head"><h2>What are you analysing?</h2><span className="hint">the rest of the journey is the same</span></div>
        <div className="choice">
          {KINDS.map((k) => (
            <button key={k.kind} type="button" className={kind === k.kind ? "on" : ""} onClick={() => setKind(k.kind)} aria-pressed={kind === k.kind}>
              <b>{k.title}</b><span>{k.what}</span>
            </button>
          ))}
        </div>
      </section>
      {kind === "phones" ? <section className="card" style={{ maxWidth: 760 }}>
        <div className="card-head"><h2>Made from the phones' uploads</h2></div>
        <p>The capture app uploads each phone's recordings straight to S3. When every camera has said it is finished, the game is made and copied into the hub by itself; a session that only looks complete waits for your Confirm.</p>
        <div className="row"><button className="btn" onClick={() => nav("/phones")}>Open Phones</button></div>
      </section> : <section className="card" style={{ maxWidth: 760 }}>
        <div className="card-head"><h2>Name it</h2><span className="hint">then connect its footage</span></div>
        <div className="form">
          <Field label="Name" full><input className="input" value={f.name} onChange={set("name")} placeholder={kind === "clip" ? "Cobham v Oxshott, corner routines" : "Cobham v Oxshott, U14"} autoFocus /></Field>
          <Field label="Short id" help="Names the S3 keys. 2-9 lowercase letters and digits; its runs add a suffix (s1, f, c1)."
            error={f.slug && !slugOk ? "2-9 lowercase letters and digits, starting with a letter" : null}>
            <input className="input mono" value={f.slug} onChange={(e) => { setSlugTouched(true); setF((x) => ({ ...x, slug: e.target.value.toLowerCase() })); }} />
          </Field>
          <Field label="Played on"><input className="input" type="date" value={f.played_on} onChange={set("played_on")} /></Field>
          <Field label="Venue"><input className="input" value={f.venue} onChange={set("venue")} placeholder="Cobham" /></Field>
          <span />
          <Field label="Home team"><input className="input" value={f.home_team} onChange={set("home_team")} /></Field>
          <Field label="Away team"><input className="input" value={f.away_team} onChange={set("away_team")} /></Field>
          <Field label="Notes" full><textarea className="textarea" value={f.notes} onChange={set("notes")} placeholder="Anything worth knowing" /></Field>
        </div>
        <ErrorNote error={err} />
        <div className="row"><button className="btn" disabled={busy || f.name.trim().length < 2 || !slugOk} onClick={create}>{busy ? "Creating…" : kind === "clip" ? "Create the clip game" : "Create the game"}</button>
          <span className="muted small">Next: where the footage is.</span></div>
      </section>}
    </Shell>
  );
}
