import { Fragment, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { get } from "../lib/api";
import { dateLong } from "../lib/format";
import { Shell } from "../components/Shell";
import { Empty, ErrorNote, Loading, Pill } from "../components/ui";
import { IGames, IPlus } from "../components/icons";

export function StageDots({ stages }: { stages: any[] }) {
  return (
    <div className="row" style={{ gap: 3, flexWrap: "nowrap" }} aria-label="Journey">
      {stages.map((s) => (
        <span key={s.key} title={`${s.name}: ${s.what}`} style={{
          width: 22, height: 6, borderRadius: 3,
          background: s.state === "done" ? "var(--good)" : s.state === "now" ? "var(--accent)" : s.state === "warn" ? "var(--warn)" : "var(--line)",
          opacity: s.state === "done" ? 0.8 : 1,
        }} />
      ))}
    </div>
  );
}

const ROLE = { sample: "Sample", full: "Full game", clip: "Clip" } as Record<string, string>;
const SECTIONS = [["all", "All"], ["full", "Full games"], ["clip", "Small clips"]];

function Now({ g }: { g: any }) {
  const cur = g.overview.stages.find((s: any) => s.key === g.overview.current);
  return (
    <div className="row" style={{ gap: 8 }}>
      <Pill state={cur?.state === "done" ? "done" : cur?.state === "warn" ? "interrupted" : cur?.state === "now" ? "running" : "waiting"}>{cur?.name}</Pill>
      <span className="muted small">{cur?.what}</span>
    </div>
  );
}

export default function GamesPage() {
  const [archived, setArchived] = useState(false);
  const [section, setSection] = useState("all");
  const q = useQuery({ queryKey: ["games", archived], queryFn: () => get<any[]>(`/api/games?include_archived=${archived}`), refetchInterval: 30000 });
  const nav = useNavigate();
  const all = q.data || [];
  const games = all.filter((g) => section === "all" || g.kind === section || (section === "full" && !g.kind));
  const busy = all.flatMap((g) => [g, ...(g.runs || [])]).filter((g) =>
    ["now", "warn"].includes(g.overview.stages.find((s: any) => s.key === "process")?.state)).length;
  return (
    <Shell title={<><b>Games</b></>} crumbs={<span>Gamescope Console</span>}
      tools={<div className="row" style={{ margin: "auto 0" }}>
        <Link className="btn ghost" to="/games/new?kind=clip"><IPlus />Analyze small clip</Link>
        <Link className="btn" to="/games/new?kind=full"><IPlus />Full game</Link>
      </div>}>
      <div className="page-title"><h2>Every game, from footage to the club's app</h2><p>{all.length} games{busy ? ` · ${busy} processing now` : ""}</p></div>
      <div className="seg" role="tablist" aria-label="Sections">
        {SECTIONS.map(([k, label]) => <button key={k} className={section === k ? "on" : ""} onClick={() => setSection(k)}>{label}</button>)}
      </div>
      <ErrorNote error={q.error} />
      {q.isLoading ? <Loading what="Loading games" /> : games.length === 0 ? (
        <section className="card"><Empty title={section === "clip" ? "No small clips yet" : "No games yet"} icon={<IGames />}>
          <span>Create one, connect its footage, and the console walks you through the rest.</span>
          <Link className="btn" to={`/games/new?kind=${section === "clip" ? "clip" : "full"}`}><IPlus />{section === "clip" ? "Analyze small clip" : "New game"}</Link>
        </Empty></section>
      ) : (
        <section className="card" style={{ padding: 0 }}>
          <div className="table-wrap">
            <table className="t">
              <thead><tr><th style={{ paddingLeft: 22 }}>Game</th><th>Played</th><th>Journey</th><th>Now</th><th className="num" style={{ paddingRight: 22 }}>Windows</th></tr></thead>
              <tbody>
                {games.map((g) => (
                  <Fragment key={g.id}>
                    <tr className="click" onClick={() => nav(`/games/${g.slug}`)}>
                      <td style={{ paddingLeft: 22 }}>
                        <div style={{ fontWeight: 600 }}>{g.name}</div>
                        <div className="muted small"><span className="mono">{g.slug}</span>{g.kind ? ` · ${g.kind === "clip" ? "small clips" : "full game"}` : ""}{g.venue ? ` · ${g.venue}` : ""}{g.imported ? " · imported" : ""}{g.archived ? " · archived" : ""}</div>
                      </td>
                      <td className="nowrap">{g.played_on ? dateLong(g.played_on) : "—"}</td>
                      <td><StageDots stages={g.overview.stages} /></td>
                      <td><Now g={g} /></td>
                      <td className="num" style={{ paddingRight: 22 }}>{g.kind ? (g.runs || []).reduce((n: number, r: any) => n + (r.windows || 0), 0) || "—" : g.windows || "—"}</td>
                    </tr>
                    {(g.runs || []).map((r: any) => (
                      <tr key={r.id} className="click" onClick={() => nav(`/games/${r.slug}`)}>
                        <td style={{ paddingLeft: 44 }}>
                          <div><span className="muted" aria-hidden="true">↳</span> {r.name}</div>
                          <div className="muted small"><span className="mono">{r.slug}</span> · {ROLE[r.role] || r.role}{r.verdict?.state ? ` · ${r.verdict.state === "ok" ? "OK given" : "no-go"}` : ""}</div>
                        </td>
                        <td />
                        <td><StageDots stages={r.overview.stages} /></td>
                        <td><Now g={r} /></td>
                        <td className="num" style={{ paddingRight: 22 }}>{r.windows || "—"}</td>
                      </tr>
                    ))}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      <label className="check muted small"><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> Show archived games</label>
    </Shell>
  );
}
