import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { get, post } from "../lib/api";
import { Shell } from "../components/Shell";
import { ErrorNote, Field } from "../components/ui";

export default function NewGamePage() {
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
      get(`/api/games/suggest-slug?name=${encodeURIComponent(f.name)}`).then((r) => setF((x) => ({ ...x, slug: r.slug }))).catch(() => {});
    }, 300);
    return () => window.clearTimeout(t);
  }, [f.name, slugTouched]);

  const slugOk = /^[a-z][a-z0-9]{1,11}$/.test(f.slug);
  async function create() {
    setBusy(true); setErr(null);
    try {
      const body: any = { ...f, played_on: f.played_on || null };
      const g = await post("/api/games", body);
      await qc.invalidateQueries({ queryKey: ["games"] });
      nav(`/games/${g.slug}/source`);
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <Shell title={<><b>New game</b></>} crumbs={<><a href="/">Games</a><span>/</span><span>New</span></>}>
      <section className="card" style={{ maxWidth: 760 }}>
        <div className="card-head"><h2>Name the game</h2><span className="hint">then connect its footage</span></div>
        <div className="form">
          <Field label="Game name" full><input className="input" value={f.name} onChange={set("name")} placeholder="Cobham v Oxshott, U14" autoFocus /></Field>
          <Field label="Short id" help="Names the game's S3 keys and windows (c19_h1aw01). 2-12 lowercase letters and digits." error={f.slug && !slugOk ? "lowercase letters and digits, starting with a letter" : null}>
            <input className="input mono" value={f.slug} onChange={(e) => { setSlugTouched(true); setF((x) => ({ ...x, slug: e.target.value.toLowerCase() })); }} />
          </Field>
          <Field label="Played on"><input className="input" type="date" value={f.played_on} onChange={set("played_on")} /></Field>
          <Field label="Venue"><input className="input" value={f.venue} onChange={set("venue")} placeholder="Cobham" /></Field>
          <span />
          <Field label="Home team"><input className="input" value={f.home_team} onChange={set("home_team")} /></Field>
          <Field label="Away team"><input className="input" value={f.away_team} onChange={set("away_team")} /></Field>
          <Field label="Notes" full><textarea className="textarea" value={f.notes} onChange={set("notes")} placeholder="Anything worth knowing about this game" /></Field>
        </div>
        <ErrorNote error={err} />
        <div className="row"><button className="btn" disabled={busy || f.name.trim().length < 2 || !slugOk} onClick={create}>{busy ? "Creating…" : "Create the game"}</button>
          <span className="muted small">Next: where the footage is.</span></div>
      </section>
    </Shell>
  );
}
