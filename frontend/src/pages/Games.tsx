import { useState } from "react";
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

export default function GamesPage() {
  const [archived, setArchived] = useState(false);
  const q = useQuery({ queryKey: ["games", archived], queryFn: () => get<any[]>(`/api/games?include_archived=${archived}`), refetchInterval: 30000 });
  const nav = useNavigate();
  const games = q.data || [];
  const active = games.filter((g) => ["now", "warn"].includes(g.overview.stages.find((s: any) => s.key === "process")?.state));
  return (
    <Shell title={<><b>Games</b></>} crumbs={<span>Gamescope Console</span>}
      tools={<Link className="btn" to="/games/new" style={{ margin: "auto 0" }}><IPlus />New game</Link>}>
      <div className="page-title"><h2>Every game, from footage to the club's app</h2><p>{games.length} games{active.length ? ` · ${active.length} processing now` : ""}</p></div>
      <ErrorNote error={q.error} />
      {q.isLoading ? <Loading what="Loading games" /> : games.length === 0 ? (
        <section className="card"><Empty title="No games yet" icon={<IGames />}>
          <span>Create a game, connect its footage, and the console walks you through the rest.</span>
          <Link className="btn" to="/games/new"><IPlus />New game</Link>
        </Empty></section>
      ) : (
        <section className="card" style={{ padding: 0 }}>
          <div className="table-wrap">
            <table className="t">
              <thead><tr><th style={{ paddingLeft: 22 }}>Game</th><th>Played</th><th>Journey</th><th>Now</th><th className="num" style={{ paddingRight: 22 }}>Windows</th></tr></thead>
              <tbody>
                {games.map((g) => {
                  const cur = g.overview.stages.find((s: any) => s.key === g.overview.current);
                  return (
                    <tr key={g.id} className="click" onClick={() => nav(`/games/${g.slug}`)}>
                      <td style={{ paddingLeft: 22 }}>
                        <div style={{ fontWeight: 600 }}>{g.name}</div>
                        <div className="muted small"><span className="mono">{g.slug}</span>{g.venue ? ` · ${g.venue}` : ""}{g.imported ? " · imported" : ""}{g.archived ? " · archived" : ""}</div>
                      </td>
                      <td className="nowrap">{g.played_on ? dateLong(g.played_on) : "—"}</td>
                      <td><StageDots stages={g.overview.stages} /></td>
                      <td><div className="row" style={{ gap: 8 }}><Pill state={cur?.state === "done" ? "done" : cur?.state === "warn" ? "interrupted" : cur?.state === "now" ? "running" : "waiting"}>{cur?.name}</Pill><span className="muted small">{cur?.what}</span></div></td>
                      <td className="num" style={{ paddingRight: 22 }}>{g.windows || "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}
      <label className="check muted small"><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> Show archived games</label>
    </Shell>
  );
}
