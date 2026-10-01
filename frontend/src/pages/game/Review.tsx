import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../../lib/api";
import { Card, Empty, ErrorNote, Loading, Pill, Spinner, useToast } from "../../components/ui";
import { IEye } from "../../components/icons";

type Answer = { verdict: string; team: string; number: string };

export default function Review({ game }: { game: any }) {
  const q = useQuery({ queryKey: ["review", game.slug], queryFn: () => get(`/api/games/${game.slug}/review/queue`), retry: false });
  const [filter, setFilter] = useState<"open" | "all" | "done">("open");
  const [kind, setKind] = useState<"all" | "conflict" | "class">("all");
  const [cur, setCur] = useState<string | null>(null);
  const nav = useNavigate();
  const cards = q.data?.cards || [];
  const status = q.data?.status || {};
  const shown = useMemo(() => cards.filter((c: any) =>
    (filter === "all" || (filter === "open" ? !status[c.id] : !!status[c.id])) && (kind === "all" || (kind === "conflict" ? c.kind === "conflict" : c.kind !== "conflict"))), [cards, status, filter, kind]);
  useEffect(() => { if (!cur && shown.length) setCur(shown[0].id); }, [shown, cur]);
  if (q.isLoading) return <Loading what="Building the review queue from the pulled windows" />;
  if (q.error) return <Card title="Review names"><div className="note warn">{String((q.error as any).message)}</div>
    <p className="muted small">The review reads each window's final world from the pulled windows (Settings → environment → pulled windows folder).</p></Card>;
  if (!cards.length) return <Card title="Review names"><Empty title="Nothing to review" icon={<IEye />}>Every body in this game was named, or the windows are not pulled yet.</Empty></Card>;
  const idx = shown.findIndex((c: any) => c.id === cur);
  const next = () => { const n = shown[idx + 1] || shown.find((c: any) => !status[c.id] && c.id !== cur); if (n) setCur(n.id); };
  const prev = () => { if (idx > 0) setCur(shown[idx - 1].id); };
  const answered = q.data.answered;
  return (
    <div className="stack">
      <Card title="Review names" hint={`${cards.length} cards · ${q.data.conflicts} name conflicts first, then the longest unnamed bodies`}
        right={<><span className="small muted tnum">{answered} answered</span><button className="btn sm" onClick={() => nav(`/games/${game.slug}/rerun?from=9h&marks=1`)}>Apply the marks</button></>}>
        <div className="bar"><i className="ok" style={{ width: `${(100 * answered) / Math.max(1, cards.length)}%` }} /></div>
        <p className="muted small">Marks are inputs, never edits: they are applied by re-running "Name every player" on the windows they touch, and the half's dataset is rebuilt as the next version.</p>
      </Card>
      <div className="review">
        <section className="card" style={{ padding: 12 }}>
          <div className="seg" style={{ marginBottom: 6 }}>{(["open", "all", "done"] as const).map((f) => <button key={f} className={filter === f ? "on" : ""} onClick={() => setFilter(f)}>{{ open: "Not answered", all: "All", done: "Answered" }[f]}</button>)}</div>
          <div className="seg" style={{ marginBottom: 8 }}>{(["all", "conflict", "class"] as const).map((f) => <button key={f} className={kind === f ? "on" : ""} onClick={() => setKind(f)}>{{ all: "All kinds", conflict: "Conflicts", class: "Unnamed" }[f]}</button>)}</div>
          <div className="qlist">
            {shown.map((c: any) => (
              <div key={c.id} className={`qitem ${c.id === cur ? "sel" : ""}`} onClick={() => setCur(c.id)}>
                <span className={`dot ${status[c.id] ? "ok" : c.kind === "conflict" ? "warn" : "idle"}`} />
                <span style={{ minWidth: 0 }}><div className="qt">{c.title}</div><div className="qs">{c.kind === "conflict" ? "conflict" : "unnamed"} · {c.half} · {c.team} · {c.frames?.toLocaleString?.() ?? c.frames} f</div></span>
                <span className="qs">{c.n_pieces > 1 ? `${c.n_pieces} pieces` : ""}</span>
              </div>
            ))}
            {!shown.length && <div className="muted small" style={{ padding: 10 }}>Nothing here.</div>}
          </div>
        </section>
        {cur ? <CardView key={cur} game={game} id={cur} card={cards.find((c: any) => c.id === cur)} done={status[cur]} onNext={next} onPrev={prev}
          prefetch={shown[idx + 1]?.id} /> : <section className="card"><p className="muted">Pick a card.</p></section>}
      </div>
    </div>
  );
}

function CardView({ game, id, card, done, onNext, onPrev, prefetch }: any) {
  const q = useQuery({ queryKey: ["card", game.slug, id], queryFn: () => get(`/api/games/${game.slug}/review/card?id=${encodeURIComponent(id)}`), staleTime: Infinity });
  const qc = useQueryClient();
  const say = useToast();
  const [ans, setAns] = useState<Record<number, Answer>>({});
  const [busy, setBusy] = useState(false);
  const first = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (prefetch) qc.prefetchQuery({ queryKey: ["card", game.slug, prefetch], queryFn: () => get(`/api/games/${game.slug}/review/card?id=${encodeURIComponent(prefetch)}`), staleTime: Infinity });
  }, [prefetch, game.slug, qc]);
  useEffect(() => {
    const pieces = q.data?.pieces || [];
    const a: Record<number, Answer> = {};
    pieces.forEach((_: any, i: number) => {
      const d = done?.[String(i)];
      a[i] = d ? { verdict: d.verdict, team: d.team || card.team, number: d.number || "" } : { verdict: "number", team: card.team, number: "" };
    });
    setAns(a);
    window.setTimeout(() => first.current?.focus(), 30);
  }, [q.data, done, card.team]);
  const save = useCallback(async () => {
    setBusy(true);
    try {
      const answers = Object.entries(ans).map(([k, v]) => ({ piece: Number(k), verdict: v.verdict === "number" && !v.number ? "skip" : v.verdict, team: v.team, number: v.number }));
      await post(`/api/games/${game.slug}/review/mark`, { id, answers });
      say("Saved", "ok");
      await qc.invalidateQueries({ queryKey: ["review", game.slug] });
      onNext();
    } catch (e: any) { say(e.message, "bad"); } finally { setBusy(false); }
  }, [ans, game.slug, id, onNext, qc, say]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      const typing = (e.target as HTMLElement)?.tagName === "INPUT" || (e.target as HTMLElement)?.tagName === "SELECT";
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); save(); }
      else if (!typing && e.key === "n") onNext();
      else if (!typing && e.key === "p") onPrev();
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [save, onNext, onPrev]);
  if (q.isLoading) return <section className="card"><div className="row muted"><Spinner /> Fetching the square-on crops from the hub…</div></section>;
  const d = q.data;
  return (
    <section className="card">
      <div className="card-head"><h2>{card.title}</h2><span className="hint">{card.kind === "conflict" ? "two windows named this body differently" : "the chain could not name this body"}</span>
        <div className="right">{done ? <Pill state="done">Answered</Pill> : <Pill state="waiting">Open</Pill>}</div></div>
      {d?.error && <div className="note warn small">{d.error}</div>}
      {(d?.pieces || []).map((p: any, i: number) => {
        const a = ans[i] || { verdict: "number", team: card.team, number: "" };
        const set = (x: Partial<Answer>) => setAns((s) => ({ ...s, [i]: { ...a, ...x } }));
        return (
          <div key={i} className="piece">
            <div className="spread"><b>{p.label}</b>{p.named && <span className="muted small">named so far: {p.named}</span>}</div>
            {p.boxes.map((b: any, j: number) => (
              <div key={j} className="col" style={{ gap: 6 }}>
                <div className="muted small"><span className="mono">{b.ref}</span>{b.vote ? ` · its square-on vote: ${b.vote}` : ""}{b.note ? ` · ${b.note}` : ""}</div>
                <div className="tiles">
                  {b.tiles.map((t: any, k: number) => (
                    <div key={k} className={`tile ${t.sq ? "sq" : ""}`} title={`${t.reads.map((r: any) => `${r[0]} ${Number(r[1]).toFixed(2)}`).join(", ")} · yaw ${t.yaw == null ? "-" : Number(t.yaw).toFixed(2)}`}>
                      {t.src ? <img loading="lazy" src={`/api/review/crop?p=${encodeURIComponent(t.src)}`} alt={`crop m${t.half}`} /> : <div className="muted small" style={{ padding: 8 }}>no crop</div>}
                      <div className="cap">m{t.half} · {t.h ? Math.round(t.h) : "-"} px{t.sq ? "" : " · off-angle"}</div>
                    </div>
                  ))}
                </div>
              </div>
            ))}
            <div className="piece-answer">
              <div className="field"><label>Team</label>
                <select className="select" value={a.team} onChange={(e) => set({ team: e.target.value })}><option value="blue">Blue</option><option value="yellow">Red (slot yellow)</option></select></div>
              <div className="field"><label>Number</label>
                <input ref={i === 0 ? first : undefined} className="input mono" style={{ width: 100 }} value={a.verdict === "number" ? a.number : ""} placeholder="#"
                  onChange={(e) => set({ verdict: "number", number: e.target.value.replace(/\D/g, "").slice(0, 3) })} /></div>
              <div className="seg">
                <button className={a.verdict === "unreadable" ? "on" : ""} onClick={() => set({ verdict: "unreadable", number: "" })}>Can't read</button>
                <button className={a.verdict === "official" ? "on" : ""} onClick={() => set({ verdict: "official", number: "" })}>Official</button>
                <button className={a.verdict === "skip" ? "on" : ""} onClick={() => set({ verdict: "skip", number: "" })}>Skip</button>
              </div>
            </div>
          </div>
        );
      })}
      <div className="row">
        <button className="btn" onClick={save} disabled={busy}>{busy ? "Saving…" : "Save and next"}</button>
        <button className="btn quiet" onClick={onPrev}>Previous</button>
        <button className="btn quiet" onClick={onNext}>Next</button>
        <span className="muted small">Enter saves and moves on · n / p move without saving</span>
      </div>
      <ErrorNote error={null} />
    </section>
  );
}
