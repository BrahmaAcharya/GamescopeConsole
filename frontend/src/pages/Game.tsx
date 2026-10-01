import { Link, NavLink, Navigate, Route, Routes, useLocation, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { get } from "../lib/api";
import { dateLong } from "../lib/format";
import { Shell } from "../components/Shell";
import { ErrorNote, Loading } from "../components/ui";
import Overview from "./game/Overview";
import Source from "./game/Source";
import Marks from "./game/Marks";
import Copy from "./game/Copy";
import Calibration from "./game/Calibration";
import Plan from "./game/Plan";
import Process from "./game/Process";
import Review from "./game/Review";
import Ship from "./game/Ship";
import Rerun from "./game/Rerun";
import GameActivity from "./game/GameActivity";

const STAGE_ROUTE: Record<string, string> = { source: "source", marks: "marks", copy: "copy", calibration: "calibration", plan: "plan",
  process: "process", review: "review", ship: "ship" };

export function useGame(slug: string) {
  return useQuery({ queryKey: ["game", slug], queryFn: () => get(`/api/games/${slug}`), refetchInterval: 20000 });
}

export function Journey({ game }: { game: any }) {
  const loc = useLocation();
  return (
    <div className="stages-wrap">
      <ol className="stages" aria-label="Journey">
        {game.overview.stages.map((s: any) => {
          const to = `/games/${game.slug}/${STAGE_ROUTE[s.key]}`;
          const sel = loc.pathname.startsWith(to);
          return (
            <li key={s.key} style={{ listStyle: "none" }}>
              <Link to={to} className={`stage ${s.state} ${sel ? "sel" : ""}`} style={{ paddingBlock: 6 }}>
                <span className="sdot">{s.state === "done" ? <svg viewBox="0 0 12 12"><path d="m2.5 6.2 2.3 2.3 4.7-4.9" /></svg> : s.state === "warn" ? <svg viewBox="0 0 12 12"><path d="M6 3v3.6M6 8.8v.01" /></svg> : null}</span>
                <span className="name">{s.name}</span>
                <span className="what">{s.what}</span>
              </Link>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

export default function GamePage() {
  const { slug = "" } = useParams();
  const q = useGame(slug);
  if (q.isLoading) return <Shell title="…"><Loading what="Loading the game" /></Shell>;
  if (q.error) return <Shell title="Game"><ErrorNote error={q.error} /></Shell>;
  const g = q.data;
  const tabs = [["", "Overview"], ["source", "Source"], ["marks", "Marks"], ["copy", "Copy"], ["calibration", "Calibration"],
    ["plan", "Plan"], ["process", "Process"], ["review", "Review"], ["ship", "Ship"], ["rerun", "Re-run"], ["activity", "Activity"]];
  return (
    <Shell title={<><b>{g.name}</b>{g.played_on ? ` · ${dateLong(g.played_on)}` : ""}</>}
      crumbs={<><Link to="/">Games</Link><span>/</span><span className="mono">{g.slug}</span>{g.venue && <><span>·</span><span>{g.venue}</span></>}{g.imported && <><span>·</span><span>imported</span></>}</>}>
      <Journey game={g} />
      <nav className="tabs" aria-label="Game sections">
        {tabs.map(([to, label]) => (
          <NavLink key={to} to={`/games/${g.slug}${to ? "/" + to : ""}`} end={!to} className={({ isActive }) => (isActive ? "active" : "")}>{label}</NavLink>
        ))}
      </nav>
      <Routes>
        <Route index element={<Overview game={g} />} />
        <Route path="source" element={<Source game={g} />} />
        <Route path="marks" element={<Marks game={g} />} />
        <Route path="copy" element={<Copy game={g} />} />
        <Route path="calibration" element={<Calibration game={g} />} />
        <Route path="plan" element={<Plan game={g} />} />
        <Route path="process" element={<Process game={g} />} />
        <Route path="review" element={<Review game={g} />} />
        <Route path="ship" element={<Ship game={g} />} />
        <Route path="rerun" element={<Rerun game={g} />} />
        <Route path="activity" element={<GameActivity game={g} />} />
        <Route path="*" element={<Navigate to={`/games/${g.slug}`} replace />} />
      </Routes>
    </Shell>
  );
}
