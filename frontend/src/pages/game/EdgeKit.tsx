import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post, put } from "../../lib/api";
import { Card, Code, ErrorNote, Field, Loading, Pill, useToast } from "../../components/ui";

// An edge record's Kit tab (CV-TwoCamera twocam-23): one PREPARE box makes the plan from the whistles and groups the
// tracks of a 5-minute stretch of each half by shirt colour (k-means); here each group gets its role.

export function useEdge(slug: string) {
  return useQuery({ queryKey: ["edge", slug], queryFn: () => get(`/api/games/${slug}/edge`), refetchInterval: 15000 });
}

export function StepList({ steps }: { steps: any[] }) {
  if (!steps?.length) return <span className="muted small">no steps yet</span>;
  return (
    <ol className="small" style={{ margin: 0, paddingLeft: 18, display: "grid", gap: 2 }}>
      {steps.map((s: any, i: number) => (
        <li key={i}><Pill state={s.state === "done" ? "done" : s.state === "failed" ? "failed" : "running"}>{s.state}</Pill>{" "}
          {s.name}{s.gpu ? " (GPU)" : ""} <span className="muted mono">{s.code}{s.minutes != null ? ` · ${s.minutes} min` : ""}</span>
          {s.note && <span className="small"> — {s.note}</span>}</li>
      ))}
    </ol>
  );
}

const ROLE_WORDS: [string, string][] = [["A", "Team A"], ["B", "Team B"], ["keeper", "Keeper"], ["official", "Official"], ["other", "Other"], ["", "Leave out (mixed)"]];

export default function EdgeKit({ game }: { game: any }) {
  const q = useEdge(game.slug);
  const [itype, setItype] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const qc = useQueryClient();
  const say = useToast();
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorNote error={q.error} />;
  const e = q.data;
  const prep = e.prep;
  const unit = (e.prep_units || [])[0];
  async function prepare() {
    setBusy(true); setErr(null);
    try {
      await post(`/api/games/${game.slug}/edge/prepare`, { itype: itype || null });
      say("The prepare box is starting", "ok");
      qc.invalidateQueries({ queryKey: ["edge", game.slug] });
      qc.invalidateQueries({ queryKey: ["game", game.slug] });
    } catch (x) { setErr(x); } finally { setBusy(false); }
  }
  const can = e.copied && e.marks_ok && !(prep && prep.state === "running") && !e.process;   // no new plan once processing has begun
  return (
    <div className="stack">
      <Card title="Prepare" hint="the plan from the whistles, then the kit groups (one GPU box, about 15 minutes)"
        right={prep ? <Pill state={prep.state}>{prep.state}</Pill> : null}>
        {!e.copied && <p className="muted">Copy the record to S3 first (the Copy tab).</p>}
        {e.copied && !e.marks_ok && <p className="muted">Set the four whistles first (the Whistles tab, on proxy.mp4).</p>}
        {prep && <div className="small muted">Box {(prep.instances || []).join(", ") || "—"} · {prep.itype}</div>}
        {prep?.error && <div className={`note ${prep.state === "failed" ? "bad" : "warn"} small`}>{prep.error}</div>}
        {prep?.progress?.boot_log && <Code text={prep.progress.boot_log} />}
        {unit && <StepList steps={unit.steps} />}
        {e.plan && <p className="small">{e.plan.halves.map((h: any) => `${h.name}: frames ${h.window[0]}–${h.window[1]}, ${h.chunks} chunks`).join(" · ")}</p>}
        <div className="row" style={{ gap: 8, alignItems: "end" }}>
          <Field label="Box"><select className="input" value={itype} onChange={(x) => setItype(x.target.value)}>
            {(e.types?.prep || []).map((t: string) => <option key={t} value={t}>{t}</option>)}</select></Field>
          <button className="btn" disabled={!can || busy} onClick={prepare}>{prep?.state === "done" ? "Prepare again" : "Prepare"}</button>
        </div>
        {err && <ErrorNote error={err} />}
      </Card>
      {prep?.state === "done" && <Groups game={game} e={e} />}
    </div>
  );
}

function Groups({ game, e }: { game: any; e: any }) {
  const q = useQuery({ queryKey: ["edge-kit", game.slug], queryFn: () => get(`/api/games/${game.slug}/edge/kit`) });
  const [rows, setRows] = useState<Record<string, { role: string; word: string }>>({});
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const qc = useQueryClient();
  const say = useToast();
  useEffect(() => {
    const d = q.data;
    if (!d) return;
    const lab = d.labels;
    const init: Record<string, { role: string; word: string }> = {};
    for (const g of d.groups) {
      const cls = lab?.groups?.[String(g.group)] || "";
      init[String(g.group)] = { role: cls ? (lab.roles[cls] || "") : "", word: cls };
    }
    setRows(init);
  }, [q.data]);
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorNote error={q.error} />;
  const groups = q.data.groups || [];
  const done = (e.units || []).some((u: any) => u.kind === "kit" && u.state === "done");
  function set(g: string, k: "role" | "word", v: string) { setRows((r) => ({ ...r, [g]: { ...r[g], [k]: v } })); }
  async function save() {
    const gm: Record<string, string> = {}, roles: Record<string, string> = {};
    for (const [g, r] of Object.entries(rows)) {
      if (!r.role) { gm[g] = ""; continue; }
      const cls = r.role === "A" || r.role === "B" ? r.word : r.role === "keeper" ? "keeper" : r.role === "official" ? "dark" : "other";
      if (!cls) { setErr(new Error(`group ${g}: pick the team's colour`)); return; }
      if (roles[cls] && roles[cls] !== r.role) { setErr(new Error(`${cls} is given to two roles: pick another colour for one team`)); return; }
      gm[g] = cls; roles[cls] = r.role;
    }
    setBusy(true); setErr(null);
    try {
      await put(`/api/games/${game.slug}/edge/kit`, { groups: gm, roles });
      say("The kit labels are saved", "ok");
      qc.invalidateQueries({ queryKey: ["edge-kit", game.slug] });
      qc.invalidateQueries({ queryKey: ["edge", game.slug] });
      qc.invalidateQueries({ queryKey: ["game", game.slug] });
    } catch (x) { setErr(x); } finally { setBusy(false); }
  }
  return (
    <Card title="Kit groups" hint="the tracks of both stretches grouped by shirt colour: give each group its role (a team in sun and in shade is two groups of one team)">
      <img src={`/api/games/${game.slug}/edge/kit/sheet`} alt="each group's tracks, two pictures each" style={{ maxWidth: "100%", border: "1px solid var(--line)" }} />
      <table className="table">
        <thead><tr><th>Group</th><th>Colour</th><th>Tracks</th><th>Role</th><th>Team colour</th></tr></thead>
        <tbody>{groups.map((g: any) => {
          const k = String(g.group), r = rows[k] || { role: "", word: "" };
          return (
            <tr key={k}>
              <td className="mono">{k}</td>
              <td><span style={{ display: "inline-block", width: 28, height: 16, background: g.rgb, border: "1px solid var(--line)" }} /></td>
              <td>{g.tracks}</td>
              <td><select className="input" value={r.role} disabled={done} onChange={(x) => set(k, "role", x.target.value)}>
                {ROLE_WORDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></td>
              <td>{(r.role === "A" || r.role === "B") ? (
                <select className="input" value={r.word} disabled={done} onChange={(x) => set(k, "word", x.target.value)}>
                  <option value="">pick…</option>
                  {(e.colour_words || []).filter((w: string) => !["keeper", "dark", "other"].includes(w)).map((w: string) => <option key={w} value={w}>{w}</option>)}
                </select>) : <span className="muted small">—</span>}</td>
            </tr>
          );
        })}</tbody>
      </table>
      {done ? <p className="small muted">The kit table is made from these labels; they can no longer change this match.</p>
        : <button className="btn" disabled={busy} onClick={save}>Save the labels</button>}
      {err && <ErrorNote error={err} />}
    </Card>
  );
}
