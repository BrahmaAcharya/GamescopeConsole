import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../../lib/api";
import { Card, CopyButton, Empty, ErrorNote, Loading, Pill, Spinner, useToast } from "../../components/ui";
import { IEye } from "../../components/icons";

// Verify events (events thread 3, 8 Oct 2026): the goals the events layer found, judged one card at a time on the goal
// camera's 720p (the half frame burned in), a 4K close-up you ask for by clicking the goal mouth, and the machine's
// candidates' square-on crops. Verdicts are saved in the app with your name; Apply is a button that shows the diff
// first, then stores the part's next data version (Ship sends the newest).

const LIVE = ["queued", "running", "applying"];
const NAME_KEY = "gs.events.by";
const FPS = 30000 / 1001;

const STATE_WORD: Record<string, string> = {
  open: "Not judged", to_apply: "To apply", carried: "In the data", lost: "Lost by a newer zip",
};
const STATE_DOT: Record<string, string> = { open: "warn", to_apply: "run", carried: "ok", lost: "bad" };
const CONF: Record<string, string> = { high: "ok-soft", medium: "run", low: "warn" };

type Item = any;
type Answer = { scorer: string; assist: string; note: string; notGoal: boolean };

const keyOf = (g: Item) => `${g.half}/${g.id}`;
const score = (s: any) => (s ? `${s.blue}-${s.yellow}` : "—");
const letter = (team: string) => (team === "yellow" ? "y" : "b");
const other = (team: string) => (team === "yellow" ? "b" : "y");

function readName(): string {
  try { return window.localStorage.getItem(NAME_KEY) || ""; } catch { return ""; }
}

function teamColour(display: any, team: string) {
  return (display && display[team]) || (team === "yellow" ? "var(--team-red)" : "var(--team-blue)");
}

export default function Events({ game }: { game: any }) {
  const slug = game.slug;
  const key = ["events", slug];
  const q = useQuery({
    queryKey: key, queryFn: () => get(`/api/games/${slug}/events`), retry: 1,
    refetchInterval: (query) => (LIVE.includes((query.state.data as any)?.job?.state) ? 3000 : 30000),
  });
  const qc = useQueryClient();
  const [by, setBy] = useState(readName);
  const [filter, setFilter] = useState<"eyes" | "all" | "judged">("all");
  const [cur, setCur] = useState<string | null>(null);
  const warmed = useRef(false);
  useEffect(() => { try { window.localStorage.setItem(NAME_KEY, by); } catch { /* private window */ } }, [by]);
  const goals: Item[] = q.data?.goals || [];
  const shown = useMemo(() => goals.filter((g) => {
    if (filter === "all") return true;
    if (filter === "judged") return !!g.verdict;
    return !g.verdict || g.state === "lost" || g.state === "to_apply" || ["low", ""].includes(g.machine?.confidence || "");
  }), [goals, filter]);
  useEffect(() => { if (!cur && shown.length) setCur(keyOf(shown[0])); }, [shown, cur]);
  useEffect(() => {                       // build every goal's media in match order, this card first
    if (!q.data || warmed.current) return;
    warmed.current = true;
    post(`/api/games/${slug}/events/warm`, {}).catch(() => { /* a card asks for its own media anyway */ });
  }, [q.data, slug]);
  const refresh = useCallback(() => qc.invalidateQueries({ queryKey: key }), [qc, slug]); // eslint-disable-line
  if (q.isLoading) return <Loading what="Reading each part's newest data zip from the hub" />;
  if (q.error && !q.data) return <Card title="Verify events"><ErrorNote error={q.error} /></Card>;
  const d = q.data;
  const idx = shown.findIndex((g) => keyOf(g) === cur);
  const next = () => { const n = shown[idx + 1] || shown.find((g) => !g.verdict && keyOf(g) !== cur); if (n) setCur(keyOf(n)); };
  const prev = () => { if (idx > 0) setCur(keyOf(shown[idx - 1])); };
  const judged = goals.filter((g) => g.verdict).length;
  const real = goals.filter((g) => !g.not_goal_gone).length;
  const item = goals.find((g) => keyOf(g) === cur);
  return (
    <div className="stack">
      <Card title="Verify events" hint="the goals the events layer found -- the scorer, the assist, or not a goal"
        right={<>
          {d.score_machine && <span className="small">Score in the data <b className="tnum">{score(d.score_machine)}</b> <span className="muted">(blue-yellow)</span></span>}
          <span className="small muted tnum">{judged} of {real} goals judged</span>
        </>}>
        <div className="bar"><i className="ok" style={{ width: `${(100 * judged) / Math.max(1, real)}%` }} /></div>
        <div className="row">
          <div className="field" style={{ width: 220 }}>
            <label>Answering as</label>
            <input className={`input ${by.trim() ? "" : "bad"}`} value={by} placeholder="your name" maxLength={120} onChange={(e) => setBy(e.target.value)} />
          </div>
          <p className="muted small grow">Every verdict records this name. A verdict is an input, never an edit: Apply re-runs the part's events on its newest data with your verdicts and stores the result as the next version, after showing you every row that changes. Ship then sends the newest version.</p>
        </div>
        <Halves d={d} slug={slug} by={by} onDone={refresh} />
        <Import slug={slug} halves={d.halves} onDone={refresh} />
      </Card>
      <ApplyPanel job={d.job} onChange={refresh} />
      {!goals.length ? (
        <Card title="Goals"><Empty title="No goals to verify" icon={<IEye />}>{d.halves.map((h: any) => h.message).filter(Boolean).join(" · ") || "The events layer found no goal in the newest data."}</Empty></Card>
      ) : (
        <div className="review">
          <section className="card" style={{ padding: 12 }}>
            <div className="seg" style={{ marginBottom: 8 }}>
              {(["eyes", "all", "judged"] as const).map((f) => <button key={f} className={filter === f ? "on" : ""} onClick={() => setFilter(f)}>{{ eyes: "Needs eyes", all: "All", judged: "Judged" }[f]}</button>)}
            </div>
            <div className="qlist">
              {shown.map((g) => (
                <div key={keyOf(g)} className={`qitem ${keyOf(g) === cur ? "sel" : ""}`} onClick={() => setCur(keyOf(g))}>
                  <span className={`dot ${g.not_goal_gone ? "idle" : STATE_DOT[g.state] || "idle"}`} />
                  <span style={{ minWidth: 0 }}>
                    <div className="qt">
                      <span className={g.team === "yellow" ? "team-red" : "team-blue"}>●</span> {g.half} {g.clock} · {g.not_goal_gone ? "not a goal" : `${score(g.score_before)} → ${score(g.score_after)}`}
                    </div>
                    <div className="qs">
                      {g.verdict ? (g.verdict.not_goal ? "verdict: not a goal" : `verdict ${g.verdict.scorer || "—"}${g.verdict.assist ? `, assist ${g.verdict.assist}` : ""}`)
                        : `machine ${g.machine?.scorer || "blank"}`} · {STATE_WORD[g.state] || g.state}
                    </div>
                  </span>
                  <span className={`pill ${CONF[g.machine?.confidence] || "idle"}`}>{g.machine?.confidence || "blank"}</span>
                </div>
              ))}
              {!shown.length && <div className="muted small" style={{ padding: 10 }}>Nothing here.</div>}
            </div>
          </section>
          {item ? <GoalCard key={keyOf(item)} slug={slug} item={item} by={by} onNext={next} onPrev={prev} onSaved={refresh}
            prefetch={shown[idx + 1]} /> : <section className="card"><p className="muted">Pick a goal.</p></section>}
        </div>
      )}
    </div>
  );
}

// ── the parts: zip version, judged, to apply; preview the apply ─────────────────────────────────

function Halves({ d, slug, by, onDone }: { d: any; slug: string; by: string; onDone: () => void }) {
  const say = useToast();
  const [busy, setBusy] = useState<string | null>(null);
  const live = !!d.job && ["queued", "running", "applying"].includes(d.job.state);
  async function preview(halves: string[]) {
    if (!by.trim()) { say("Say who is applying first (Answering as)", "bad"); return; }
    setBusy(halves.join(","));
    try {
      await post(`/api/games/${slug}/events/preview`, { halves, by: by.trim() });
      say("Working out the changes -- nothing is written to the hub yet", "ok");
      onDone();
    } catch (e: any) { say(e.message, "bad"); } finally { setBusy(null); }
  }
  return (
    <div className="table-wrap">
      <table className="t">
        <thead><tr><th>Part</th><th>Newest data</th><th>Score</th><th className="num">Goals</th><th className="num">Judged</th><th className="num">To apply</th><th>State</th><th /></tr></thead>
        <tbody>
          {d.halves.map((h: any) => (
            <tr key={h.phase}>
              <td>{h.label} <span className="muted mono">{h.phase}</span></td>
              <td className="mono small">{h.zip?.name || "—"}</td>
              <td className="tnum">{score(h.score_start)} → {score(h.score_end)}</td>
              <td className="num">{h.goals}</td>
              <td className="num">{h.judged}</td>
              <td className="num">{h.to_apply}{h.lost ? <span className="pill bad" style={{ marginLeft: 6 }}>{h.lost} lost</span> : null}</td>
              <td>{h.status === "ok" ? <span className="pill ok-soft">events in it</span> : <span className="pill warn" title={h.message}>{h.status === "no-events" ? "no events" : h.status}</span>}</td>
              <td><button className="btn sm ghost" disabled={live || !!busy || h.status !== "ok"} onClick={() => preview([h.phase])}>
                {busy === h.phase ? "Starting…" : "Preview apply"}</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      {d.halves.flatMap((h: any) => (h.orphans || []).map((v: any) => ({ ...v, phase: h.phase, zip: h.zip?.name }))).map((v: any) => (
        <div key={v.id} className="note warn small row" style={{ marginTop: 8 }}>
          <span className="grow">{v.phase}: the verdict on {v.event_id} ({v.scorer || (v.not_goal ? "not a goal" : "—")}, by {v.by}) matches no goal in {v.zip || "the newest zip"} -- Ship refuses the part while it is there.</span>
          <button className="btn sm quiet" onClick={async () => {
            try { await post(`/api/games/${slug}/events/${v.phase}/${encodeURIComponent(v.event_id)}/clear`, {}); onDone(); } catch (e: any) { say(e.message, "bad"); }
          }}>Clear it</button>
        </div>
      ))}
      {d.halves.some((h: any) => h.status !== "ok" && h.message) && (
        <div className="note warn small" style={{ marginTop: 8 }}>{d.halves.filter((h: any) => h.message).map((h: any) => `${h.phase}: ${h.message}`).join(" · ")}</div>
      )}
    </div>
  );
}

function Import({ slug, halves, onDone }: { slug: string; halves: any[]; onDone: () => void }) {
  const say = useToast();
  const [half, setHalf] = useState(halves[0]?.phase || "h1");
  const ref = useRef<HTMLInputElement>(null);
  async function pick(f: File) {
    try {
      const doc = JSON.parse(await f.text());
      const m = /_(h\d+)$/.exec(String(doc.world || ""));
      const h = m ? m[1] : half;
      const r = await post(`/api/games/${slug}/events/import`, { half: h, doc, source: f.name });
      say(`${h}: ${r.added.length} verdict(s) imported${r.skipped.length ? `, ${r.skipped.length} skipped (${r.skipped.join("; ")})` : ""}`, "ok");
      onDone();
    } catch (e: any) { say(`Not imported: ${e.message}`, "bad"); }
  }
  return (
    <details className="small">
      <summary className="muted" style={{ cursor: "pointer" }}>Import a verdict file from the laptop (events_hitl.json)</summary>
      <div className="row" style={{ marginTop: 8 }}>
        <select className="select" style={{ width: 120 }} value={half} onChange={(e) => setHalf(e.target.value)}>
          {halves.map((h: any) => <option key={h.phase} value={h.phase}>{h.phase}</option>)}
        </select>
        <input ref={ref} type="file" accept=".json,application/json" onChange={(e) => { const f = e.target.files?.[0]; if (f) pick(f); e.target.value = ""; }} />
        <span className="muted">The file's part comes from its world name (c19_h1); its verdicts keep their author and time.</span>
      </div>
    </details>
  );
}

// ── the apply panel: the diff, then the yes ─────────────────────────────────────────────────────

function ApplyPanel({ job, onChange }: { job: any; onChange: () => void }) {
  const say = useToast();
  const [ok, setOk] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => setOk(false), [job?.id]);
  if (!job || job.state === "cancelled") return null;
  const live = LIVE.includes(job.state);
  async function act(path: string, body: any = {}) {
    setBusy(true);
    try { await post(`/api/events/jobs/${job.id}/${path}`, body); onChange(); } catch (e: any) { say(e.message, "bad"); } finally { setBusy(false); }
  }
  const word: Record<string, string> = {
    queued: "Waiting to start", running: "Re-running the events on the newest data", ready: "Ready -- look at the changes",
    nothing: "Nothing to apply", applying: "Uploading the new versions", done: "Applied", failed: "Failed",
  };
  return (
    <Card title="Apply the verdicts" hint={job.asked?.join(", ")}
      right={<>{live && <Spinner />}<Pill state={job.state === "done" ? "done" : job.state === "failed" ? "failed" : job.state === "ready" ? "ready" : "running"}>{word[job.state] || job.state}</Pill></>}>
      {job.error && <div className="note bad small">{job.error}</div>}
      {(job.parts || []).map((p: any) => (
        <div key={p.phase} className="piece">
          <div className="spread">
            <b>{p.phase}: {p.base} → {p.new}{p.chained ? " (its score start changed)" : ""}</b>
            <span className="small muted">score {score(p.score?.base_start)} → {score(p.score?.base_end)} becomes {score(p.score?.start)} → {score(p.score?.end)} · {p.verdicts} verdict(s), {p.applied?.length || 0} applied{p.possession ? " · possession re-run" : ""}</span>
          </div>
          {p.refresh?.length > 0 && <div className="note small">This version adds {p.refresh.join(", ")} (delivery files built since {p.base}); Ship sends it to the app.</div>}
          {p.unmatched?.length > 0 && <div className="note warn small">No goal matched {p.unmatched.join(", ")} -- these verdicts do nothing in this version.</div>}
          {p.errors?.length > 0 && <div className="note warn small">{p.errors.join(" · ")}</div>}
          {p.rows?.length ? (
            <div className="table-wrap">
              <table className="t diff">
                <thead><tr><th /><th>Row</th><th>Change</th><th>What changed</th></tr></thead>
                <tbody>
                  {p.rows.map((r: any) => (
                    <tr key={r.id + r.change} className={r.verdict ? "green" : "red"}>
                      <td><span className={`dot ${r.verdict ? "ok" : "bad"}`} title={r.verdict ? "inside a judged goal's span: the verdict did it" : "outside every judged goal: code drift?"} /></td>
                      <td className="mono small">{r.id}</td>
                      <td className="small">{r.change}</td>
                      <td className="small">{r.change === "changed"
                        ? Object.entries(r.cols || {}).filter(([c]) => c !== "detail").map(([c, v]: any) => `${c}: ${v[0] || "''"} → ${v[1] || "''"}`).join(" · ") + ((r.cols || {}).detail ? " · detail text" : "")
                        : r.change === "added" ? `${r.type} ${r.player_new || ""}` : `${r.type} ${r.player_old || ""}`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <div className="muted small">No row of events.csv changes (the score or the summary may).</div>}
          {p.n_red > 0 && <div className="note bad small">{p.n_red} row(s) changed outside every judged goal -- the app's code may differ from the code that built this zip. Look before you upload.</div>}
          {p.uploaded && <div className="note ok small">{p.new} is in the hub{p.carried != null ? ` · carries ${p.carried} of ${p.verdicts} verdict(s)` : ""}.</div>}
        </div>
      ))}
      {job.state === "ready" && (
        <div className="row">
          {job.drift > 0 && <label className="check"><input type="checkbox" checked={ok} onChange={(e) => setOk(e.target.checked)} />The red rows are expected -- upload anyway</label>}
          <button className="btn" disabled={busy || (job.drift > 0 && !ok)} onClick={() => act("apply", { confirm_drift: ok })}>
            Upload as {job.parts.map((p: any) => `v${p.version}`).join(" + ")}</button>
          <button className="btn quiet" disabled={busy} onClick={() => act("cancel")}>Discard</button>
          <span className="muted small">Writes the verdict file each part's next fleet build reads, then the new zip(s). Refused while a re-run or a data unit of this game is live.</span>
        </div>
      )}
      {live && <button className="btn quiet sm" style={{ alignSelf: "flex-start" }} onClick={() => act("cancel")}>Cancel</button>}
      {(job.log || []).length > 0 && <details><summary className="muted small" style={{ cursor: "pointer" }}>Log</summary><div className="log">{job.log.join("\n")}</div></details>}
    </Card>
  );
}

// ── one goal ──────────────────────────────────────────────────────────────────────────────────

function GoalCard({ slug, item, by, onNext, onPrev, onSaved, prefetch }: any) {
  const url = `/api/games/${slug}/events/${item.half}/${encodeURIComponent(item.id)}`;
  const qc = useQueryClient();
  const say = useToast();
  const q = useQuery({
    queryKey: ["eventcard", slug, item.half, item.id], queryFn: () => get(url), retry: 1,
    refetchInterval: (query) => {
      const m = (query.state.data as any)?.media;
      const pending = (x: any) => x && ["queued", "running"].includes(x.state);
      const gone = (query.state.data as any)?.card?.gone;
      return m && (Object.values(m.clips || {}).some(pending) || pending(m.k4) || pending(m.crops) || (!m.crops && !gone)) ? 2500 : false;
    },
  });
  useEffect(() => {
    if (prefetch) qc.prefetchQuery({ queryKey: ["eventcard", slug, prefetch.half, prefetch.id], queryFn: () => get(`/api/games/${slug}/events/${prefetch.half}/${encodeURIComponent(prefetch.id)}`) });
  }, [prefetch, slug, qc]);
  const d = q.data;
  const [cam, setCam] = useState<string | null>(null);
  const [field, setField] = useState<"scorer" | "assist">("scorer");
  const [ans, setAns] = useState<Answer>({ scorer: "", assist: "", note: "", notGoal: false });
  const [armX, setArmX] = useState(false);
  const [watched, setWatched] = useState(false);
  const [body, setBody] = useState<{ gid: string; field: string; label: string } | null>(null);
  const [nameIt, setNameIt] = useState(false);
  const [busy, setBusy] = useState(false);
  const [slow, setSlow] = useState(false);
  const [zoom, setZoom] = useState(3);
  const v720 = useRef<HTMLVideoElement>(null);
  const v4k = useRef<HTMLVideoElement>(null);
  const inScorer = useRef<HTMLInputElement>(null);
  const inAssist = useRef<HTMLInputElement>(null);
  const filled = useRef(false);
  useEffect(() => {                       // the answer: the saved verdict, else the machine's pick on high / medium only
    if (!d || filled.current) return;
    filled.current = true;
    setCam(d.goal_cam || d.cams?.[0] || null);
    const v = d.verdict;
    if (v) setAns({ scorer: v.scorer || "", assist: v.assist || "", note: v.note || "", notGoal: !!v.not_goal });
    else {
      const m = d.machine || {};
      const conf = m.machine_confidence ?? d.card?.confidence ?? "";
      const sure = conf === "high" || conf === "medium";
      setAns({ scorer: sure ? (m.machine_scorer ?? d.card?.player ?? "") : "", assist: sure ? (m.machine_assist ?? d.card?.player2 ?? "") : "", note: "", notGoal: false });
    }
  }, [d]);
  const clip = d && cam ? d.media?.clips?.[cam] : null;
  const k4 = d?.media?.k4;
  const crops = d?.media?.crops;
  const cands: any[] = crops?.candidates || [];
  const team = d?.card?.team || item.team;
  const fps = d?.fps || FPS;
  const strikeT = clip && d?.strike != null ? Math.max(0, (d.strike - clip.f0) / fps) : 0;
  useEffect(() => {
    for (const r of [v720, v4k]) if (r.current) r.current.playbackRate = slow ? 0.5 : 1;
  }, [slow, clip?.url, k4?.url]);
  const lastT = useRef(0);
  const onTime = () => {
    const t = v720.current?.currentTime ?? 0;
    if (t + 0.25 < lastT.current) setWatched(true);          // the loop came round: it played once
    lastT.current = t;
  };
  const onSeeked = () => { if ((v720.current?.currentTime ?? 0) >= strikeT) setWatched(true); };
  const frameNow = () => (clip && v720.current ? clip.f0 + Math.round(v720.current.currentTime * fps) : null);
  const set = (x: Partial<Answer>) => setAns((a) => ({ ...a, ...x }));
  const pickCand = (c: any, f: "scorer" | "assist" = field) => {
    if (c.named) { set({ [f]: f === "scorer" && c.team && c.team !== team ? `own:${c.label}` : c.label } as any); setBody(null); setNameIt(false); }
    else {                                 // an unnamed body: its number is typed; the body may be named in the roster
      set({ [f]: f === "scorer" && c.team && c.team !== team ? `own:${letter(c.team)}#` : `${letter(c.team || team)}#` } as any);
      setBody({ gid: c.gid, field: f, label: c.label }); setNameIt(false);
      window.setTimeout(() => (f === "scorer" ? inScorer : inAssist).current?.focus(), 20);
    }
  };
  const save = useCallback(async (force = false) => {
    if (!d) return;
    if (!by.trim()) { say("Say who is answering first (Answering as, at the top)", "bad"); return; }
    if (!watched && !force) { say("Watch the loop once (or scrub past the strike) before Enter saves", "bad"); return; }
    setBusy(true);
    try {
      await post(`${url}/verdict`, {
        by: by.trim(), scorer: ans.notGoal ? "" : ans.scorer, assist: ans.notGoal ? "" : ans.assist, note: ans.note,
        not_goal: ans.notGoal, watched, name_body: nameIt && body ? { gid: body.gid, field: body.field } : null,
      });
      say("Saved", "ok");
      await qc.invalidateQueries({ queryKey: ["eventcard", slug, item.half, item.id] });
      onSaved();
      onNext();
    } catch (e: any) { say(e.message, "bad"); } finally { setBusy(false); }
  }, [d, by, watched, ans, nameIt, body, url, qc, slug, item, onSaved, onNext, say]);
  const clearIt = async () => {
    try { await post(`${url}/clear`, {}); say("Verdict cleared", "ok"); filled.current = false; await qc.invalidateQueries({ queryKey: ["eventcard", slug, item.half, item.id] }); onSaved(); }
    catch (e: any) { say(e.message, "bad"); }
  };
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      const typing = ["INPUT", "SELECT", "TEXTAREA"].includes(el?.tagName);
      if (e.key === "Enter" && !e.shiftKey && el?.tagName !== "TEXTAREA" && el?.tagName !== "BUTTON") { e.preventDefault(); save(); return; }
      if (e.key === "Tab" && (!typing || el === inScorer.current || el === inAssist.current)) {
        e.preventDefault();
        const f = field === "scorer" ? "assist" : "scorer";
        setField(f);
        if (typing) (f === "scorer" ? inScorer : inAssist).current?.focus();
        return;
      }
      if (e.key === "Escape") { setAns({ scorer: "", assist: "", note: "", notGoal: false }); setBody(null); setArmX(false); return; }
      if (typing) return;
      const vid = v720.current;
      if (e.key === " ") {
        e.preventDefault();
        for (const r of [v720, v4k]) if (r.current) (r.current.paused ? r.current.play() : r.current.pause());
      } else if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && vid) {
        e.preventDefault();
        vid.pause();
        vid.currentTime = Math.max(0, vid.currentTime + (e.key === "ArrowRight" ? 1 : -1) * (e.shiftKey ? 10 : 1) / fps);
      } else if (/^[1-5]$/.test(e.key) && cands[+e.key - 1]) {
        pickCand(cands[+e.key - 1]);
      } else if (e.key === "#") {
        e.preventDefault();
        set({ [field]: `${letter(team)}#` } as any);
        setBody(null);
        (field === "scorer" ? inScorer : inAssist).current?.focus();
      } else if (e.key === "o" || e.key === "O") {
        e.preventDefault();
        set({ scorer: `own:${other(team)}#`, notGoal: false });
        setField("scorer");
        setBody(null);
        window.setTimeout(() => inScorer.current?.focus(), 20);
      } else if (e.key === "u" || e.key === "U") {
        set({ [field]: "unknown" } as any);
      } else if (e.key === "x" || e.key === "X") {
        if (armX) { set({ notGoal: true }); setArmX(false); say("Marked not a goal -- Enter saves", "ok"); }
        else { setArmX(true); say("Press X again to mark this NOT a goal (it changes the score and the next half)"); window.setTimeout(() => setArmX(false), 4000); }
      } else if (e.key === "n") onNext();
      else if (e.key === "p") onPrev();
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [save, field, cands, team, armX, fps, onNext, onPrev]); // eslint-disable-line
  async function zoomAt(e: React.MouseEvent<HTMLVideoElement>) {
    const vid = e.currentTarget;
    const r = vid.getBoundingClientRect();
    const vw = vid.videoWidth || 16, vh = vid.videoHeight || 9;
    const s = Math.min(r.width / vw, r.height / vh);           // object-fit: contain -- the picture inside the box
    const w = vw * s, h = vh * s, ox = (r.width - w) / 2, oy = (r.height - h) / 2;
    const u = (e.clientX - r.left - ox) / w, v = (e.clientY - r.top - oy) / h;
    if (u < 0 || u > 1 || v < 0 || v > 1 || !cam) return;
    try {
      await post(`${url}/closeup`, { camera: cam, u, v, zoom, at: frameNow() });
      say("Cutting the 4K close-up around that point", "ok");
      qc.invalidateQueries({ queryKey: ["eventcard", slug, item.half, item.id] });
    } catch (err: any) { say(err.message, "bad"); }
  }
  async function otherCam(c: string) {
    setCam(c);
    if (!d?.media?.clips?.[c]) {
      try { await post(`${url}/clip`, { camera: c }); qc.invalidateQueries({ queryKey: ["eventcard", slug, item.half, item.id] }); }
      catch (err: any) { say(err.message, "bad"); }
    }
  }
  async function slice(kind: "720p" | "4k") {
    const p = kind === "4k" ? { ...d.slice4k, kind: "4k", camera: cam || d.slice4k.camera } : { ...d.slice720, kind: "720p" };
    try { await post(`/api/games/${slug}/slices`, p); say(`Started on the Slice tab (${kind})`, "ok"); }
    catch (err: any) { say(err.message, "bad"); }
  }
  if (q.isLoading) return <section className="card"><div className="row muted"><Spinner /> Opening the goal…</div></section>;
  if (q.error || !d) return <section className="card"><ErrorNote error={q.error} /></section>;
  const c = d.card || {};
  const m = d.machine || {};
  const disp = d.team_display;
  const mScorer = m.machine_scorer ?? c.player ?? "";
  const mAssist = m.machine_assist ?? c.player2 ?? "";
  const conf = m.machine_confidence ?? c.confidence ?? "";
  return (
    <section className="card verify">
      <div className="card-head">
        <h2><span style={{ color: teamColour(disp, team) }}>●</span> {d.id} · {d.half} {d.clock}</h2>
        <span className="hint">{item.not_goal_gone ? "applied as not a goal" : `${team} · ${score(item.score_before)} → ${score(item.score_after)}`}</span>
        <div className="right"><Pill state={d.state === "carried" ? "done" : d.state === "lost" ? "failed" : d.state === "to_apply" ? "running" : "waiting"}>{STATE_WORD[d.state] || d.state}</Pill></div>
      </div>
      <div className="vstage">
        <div className="vpane">
          <div className="vhead">
            <b>{cam || "—"}</b> <span className="muted small">720p{cam === d.goal_cam ? " · the goal camera" : ""}</span>
            <select className="select" style={{ width: 130, marginLeft: "auto" }} value={cam || ""} onChange={(e) => otherCam(e.target.value)}>
              {(d.cams || []).map((x: string) => <option key={x} value={x}>{x}{x === d.goal_cam ? " (goal)" : ""}</option>)}
            </select>
          </div>
          {clip?.url ? (
            <video ref={v720} className="vid" src={clip.url} loop muted autoPlay playsInline onTimeUpdate={onTime} onSeeked={onSeeked} onClick={zoomAt}
              title="Click the goal mouth: a 4K close-up around that point" />
          ) : <MediaWait m={clip} what="Cutting the goal camera's 720p" />}
          <div className="muted small">{d.strike != null ? `strike m${d.strike} (${d.strike_clock}) · ` : "no strike seen · "}arrival m{d.arrival} ({d.clock}) · loop m{d.clip_span[0]}..m{d.clip_span[1] - 1} · click the picture for the 4K</div>
          {cam && d.source?.[cam] && <div className="small" title="this camera's own recording file and the time in it (CV video_sources)"><b>source {cam}:</b> {d.source[cam]}</div>}
        </div>
        <div className="vpane">
          <div className="vhead">
            <b>4K close-up</b> <span className="muted small">{k4?.cam ? `${k4.cam}, m${k4.f0}..m${k4.f1}` : "the numbers the 720p cannot show"}</span>
            <div className="seg" style={{ marginLeft: "auto" }}>{[3, 2].map((z) => <button key={z} className={zoom === z ? "on" : ""} onClick={() => setZoom(z)}>{z}x</button>)}</div>
          </div>
          {k4?.url ? <video ref={v4k} className="vid" src={k4.url} loop muted autoPlay playsInline />
            : k4 && ["queued", "running", "failed"].includes(k4.state) ? <MediaWait m={k4} what="Cutting the 4K close-up" />
              : <div className="vempty muted small">Click the goal mouth on the 720p: that camera's own 4K over strike − 1 s .. arrival + 1 s, cropped around the point, the half frame burned in.</div>}
          {k4?.url && ["queued", "running"].includes(k4.state) && <div className="muted small"><Spinner /> a new close-up is on its way</div>}
          {k4?.url && k4.state === "failed" && <div className="note warn small">The new close-up failed: {k4.error} (the last one plays)</div>}
        </div>
      </div>
      <div className="row small">
        <button className={`btn sm ${slow ? "" : "quiet"}`} onClick={() => setSlow((x) => !x)}>0.5x</button>
        <span className="muted">Space play / pause · ← → a frame (Shift: 10) · 1-5 a candidate · Tab scorer / assist · # a number · O own goal · U unknown · X X not a goal · Enter save + next · n / p</span>
        {watched ? <span className="pill ok-soft">watched</span> : <span className="pill warn">watch the loop once</span>}
      </div>
      <div className="vfacts">
        <div><span className="muted small">Machine scorer</span> <b>{mScorer || "blank"}</b> <span className={`pill ${CONF[conf] || "idle"}`}>{conf || "blank"}</span></div>
        <div><span className="muted small">Machine assist</span> <b>{mAssist || "—"}</b></div>
        {d.row && d.row.confirmed === "user" && <div><span className="muted small">In the data now</span> <b>{d.row.player || "unknown"}</b>{d.row.player2 ? `, assist ${d.row.player2}` : ""} <span className="pill ok-soft">a verdict</span></div>}
        {(c.alternatives || "").split(";").filter((a: string) => a && !a.startsWith("machine:")).map((a: string, i: number) => <div key={i} className="small">alternative: {a}</div>)}
        {(c.hints || []).map((h: string, i: number) => <div key={i} className="small muted">{h}</div>)}
        {c.detail && <details className="small"><summary className="muted" style={{ cursor: "pointer" }}>The machine's notes</summary><div className="muted">{c.detail}</div></details>}
      </div>
      <div className="cands">
        {!crops && <div className="muted small"><Spinner /> Fetching the candidates' square-on crops…</div>}
        {crops && ["queued", "running"].includes(crops.state) && <div className="muted small"><Spinner /> Fetching the candidates' square-on crops… {(crops.log || []).slice(-1)[0] || ""}</div>}
        {crops?.state === "failed" && <div className="note warn small">The crops could not be fetched: {crops.error}</div>}
        {cands.map((x: any, i: number) => (
          <div key={x.gid} className={`cand ${body?.gid === x.gid ? "sel" : ""}`}>
            <div className="spread">
              <span><span className="kbd">{i + 1}</span> <b style={{ color: teamColour(disp, x.team) }}>{x.label}</b> <span className="muted small">{x.role}{x.named ? "" : " · no number in the roster"}</span></span>
              <span className="row" style={{ gap: 6 }}>
                <button className="btn sm quiet" onClick={() => pickCand(x, "scorer")}>Scorer</button>
                <button className="btn sm quiet" onClick={() => pickCand(x, "assist")}>Assist</button>
              </span>
            </div>
            {x.note && <div className="muted small">{x.note}</div>}
            {(x.boxes || []).map((b: any, j: number) => (
              <div key={j} className="col" style={{ gap: 4 }}>
                <div className="muted small"><span className="mono">{b.ref}</span>{b.vote?.length ? ` · square-on reads: ${b.vote.map((t: any) => `${t[0]}×${t[1]}`).join(", ")}` : " · no square-on read here"}{b.note ? ` · ${b.note}` : ""}</div>
                <div className="tiles">
                  {(b.tiles || []).map((t: any, k: number) => (
                    <div key={k} className={`tile ${t.sq ? "sq" : ""}`} title={`${(t.reads || []).map((r: any) => `${r[0]} ${Number(r[1]).toFixed(2)}`).join(", ")} · yaw ${t.yaw == null ? "-" : Number(t.yaw).toFixed(2)}`}>
                      {t.src ? <img loading="lazy" src={`/api/review/crop?p=${encodeURIComponent(t.src)}`} alt={`crop m${t.half}`} /> : <div className="muted small" style={{ padding: 8 }}>no crop</div>}
                      <div className="cap">m{t.half} · {t.h ? Math.round(t.h) : "-"} px{t.sq ? "" : " · off-angle"}</div>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        ))}
        {crops?.state === "done" && !cands.length && <div className="muted small">The machine named no candidate body for this goal: judge it from the video.</div>}
      </div>
      <div className="answer">
        <div className={`field ${field === "scorer" ? "on" : ""}`}><label>Scorer</label>
          <input ref={inScorer} className="input mono" style={{ width: 140 }} value={ans.scorer} disabled={ans.notGoal} placeholder={`${letter(team)}#__ · own:${other(team)}#__ · unknown`}
            onFocus={() => setField("scorer")} onChange={(e) => set({ scorer: e.target.value })} /></div>
        <div className={`field ${field === "assist" ? "on" : ""}`}><label>Assist</label>
          <input ref={inAssist} className="input mono" style={{ width: 140 }} value={ans.assist} disabled={ans.notGoal} placeholder={`${letter(team)}#__ · none · unknown`}
            onFocus={() => setField("assist")} onChange={(e) => set({ assist: e.target.value })} /></div>
        <div className="field grow"><label>Note</label>
          <input className="input" value={ans.note} onChange={(e) => set({ note: e.target.value })} placeholder="what you saw (optional)" /></div>
        <label className="check"><input type="checkbox" checked={ans.notGoal} onChange={(e) => set({ notGoal: e.target.checked })} />Not a goal</label>
      </div>
      {body && !ans.notGoal && /^(own:)?[by]#\d{1,2}$/.test((field === "scorer" ? ans.scorer : ans.assist) || (body.field === "scorer" ? ans.scorer : ans.assist)) && (
        <label className="check small"><input type="checkbox" checked={nameIt} onChange={(e) => setNameIt(e.target.checked)} />
          Also name this body ({body.label}) {(body.field === "scorer" ? ans.scorer : ans.assist).replace("own:", "")} in the roster -- a Review mark that rides the next Review re-run</label>
      )}
      {ans.notGoal && <div className="note warn small">Not a goal: the goal is removed, the score changes, and the next half is re-evented from the new score when you apply.</div>}
      <div className="row">
        <button className="btn" onClick={() => save(!watched)} disabled={busy}>{busy ? "Saving…" : watched ? "Save and next" : "Save without watching"}</button>
        <button className="btn quiet" onClick={onPrev}>Previous</button>
        <button className="btn quiet" onClick={onNext}>Next</button>
        {d.verdict && <button className="btn quiet sm" onClick={clearIt}>Clear the verdict</button>}
        {d.verdict && <span className="muted small">saved by {d.verdict.by}{d.verdict.watched === false ? " (not watched)" : ""}{d.verdict.applied_version ? ` · in v${d.verdict.applied_version}` : ""}</span>}
      </div>
      <details className="small">
        <summary className="muted" style={{ cursor: "pointer" }}>More: a slice of this goal, scrubviz, the history</summary>
        <div className="col" style={{ marginTop: 8 }}>
          <div className="row">
            <button className="btn sm ghost" onClick={() => slice("720p")}>Slice this goal (inspect_rig + scrubviz)</button>
            <button className="btn sm ghost" onClick={() => slice("4k")}>Get the 4K of {cam || d.slice4k?.camera} for the loop (VLC)</button>
          </div>
          <div className="row"><span className="muted">In scrubviz or inspect_rig, the goal opens at</span> <code>#m={d.scrubviz_frame}</code> <CopyButton text={`#m=${d.scrubviz_frame}`} /> <code>--start {d.scrubviz_frame}</code></div>
          {(d.history || []).length > 0 && <div className="muted">Earlier answers: {d.history.map((h: any) => `${h.not_goal ? "not a goal" : `${h.scorer || "—"}/${h.assist || "—"}`} by ${h.by}`).join(" · ")}</div>}
        </div>
      </details>
    </section>
  );
}

function MediaWait({ m, what }: { m: any; what: string }) {
  if (m?.state === "failed") return <div className="vempty"><div className="note warn small">{what} failed: {m.error}</div></div>;
  return <div className="vempty muted small"><Spinner /> {what}… {(m?.log || []).slice(-1)[0] || ""}</div>;
}
