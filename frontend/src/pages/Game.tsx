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
import Runs from "./game/Runs";
import Kits from "./game/Kits";
import Check from "./game/Check";
import Slice from "./game/Slice";
import Events from "./game/Events";
import Players from "./game/Players";
import EdgeKit from "./game/EdgeKit";
import EdgeProcess from "./game/EdgeProcess";
import PhoneMatch from "./game/PhoneMatch";
import PhoneFootage from "./game/PhoneFootage";

// Three shapes (the 5 Oct design): a GAME holds footage, calibration, kit colours and its runs; a RUN (sample, full
// game, clip) is processed; a game made before runs existed keeps the original eight stages.
const STAGE_ROUTE: Record<string, string> = { source: "source", marks: "marks", copy: "copy", calibration: "calibration",
  plan: "plan", process: "process", review: "review", ship: "ship", kits: "kits", runs: "", check: "check",
  verify: "events" };
const ROLE = { sample: "Sample", full: "Full game", clip: "Clip" } as Record<string, string>;

export function useGame(slug: string) {
  return useQuery({ queryKey: ["game", slug], queryFn: () => get(`/api/games/${slug}`), refetchInterval: 20000 });
}

export function Journey({ game }: { game: any }) {
  const loc = useLocation();
  return (
    <div className="stages-wrap">
      <ol className="stages" aria-label="Journey"
        style={{ gridTemplateColumns: `repeat(${game.overview.stages.length}, minmax(118px, 1fr))`, minWidth: game.overview.stages.length * 118 }}>
        {game.overview.stages.map((s: any) => {
          const r = STAGE_ROUTE[s.key] ?? s.key;
          const to = `/games/${game.slug}${r ? "/" + r : ""}`;
          const sel = r ? loc.pathname.startsWith(to) : loc.pathname === to;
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

function Tabs({ g, tabs }: { g: any; tabs: string[][] }) {
  return (
    <nav className="tabs" aria-label="Sections">
      {tabs.map(([to, label]) => (
        <NavLink key={to} to={`/games/${g.slug}${to ? "/" + to : ""}`} end={!to} className={({ isActive }) => (isActive ? "active" : "")}>{label}</NavLink>
      ))}
    </nav>
  );
}

export default function GamePage() {
  const { slug = "" } = useParams();
  const q = useGame(slug);
  if (q.isLoading) return <Shell title="…"><Loading what="Loading the game" /></Shell>;
  if (q.error) return <Shell title="Game"><ErrorNote error={q.error} /></Shell>;
  const g = q.data;
  const title = <><b>{g.name}</b>{g.played_on ? ` · ${dateLong(g.played_on)}` : ""}</>;

  if (g.role === "edge") {          // an edge record (CV-TwoCamera): one camera's phone / NVR record
    const phone = g.source?.kind === "capture";       // one recording of a phones session (capture-6)
    const tabs = [["source", "Footage"], ["copy", "Copy"], ["marks", "Whistles"], ["kit", "Kit"], ["process", "Process"], ["activity", "Activity"]];
    const route: Record<string, string> = { source: "source", copy: "copy", marks: "marks", kit: "kit", process: "process", clips: "process" };
    return (
      <Shell title={title} crumbs={<><Link to="/">Games</Link><span>/</span><span className="mono">{g.slug}</span>
        <span>·</span><span>edge record</span>{g.venue && <><span>·</span><span>{g.venue}</span></>}</>}>
        <Journey game={g} />
        <Tabs g={g} tabs={tabs} />
        <Routes>
          <Route index element={<Navigate to={`/games/${g.slug}/${route[g.overview.current] || "source"}`} replace />} />
          <Route path="source" element={phone ? <PhoneFootage game={g} /> : <Source game={g} />} />
          <Route path="copy" element={phone ? <PhoneFootage game={g} /> : <Copy game={g} />} />
          <Route path="marks" element={<Marks game={g} />} />
          <Route path="kit" element={<EdgeKit game={g} />} />
          <Route path="process" element={<EdgeProcess game={g} />} />
          <Route path="activity" element={<GameActivity game={g} />} />
          <Route path="*" element={<Navigate to={`/games/${g.slug}`} replace />} />
        </Routes>
      </Shell>
    );
  }

  if (g.role === "phones") {        // a full game from 2 to 4 phones (capture-2): made by itself from a session
    return (
      <Shell title={title} crumbs={<><Link to="/">Games</Link><span>/</span><span className="mono">{g.slug}</span>
        <span>·</span><span>full game, phones</span>{g.venue && <><span>·</span><span>{g.venue}</span></>}</>}>
        <Journey game={g} />
        <Tabs g={g} tabs={[["source", "Footage"], ["process", "Process"], ["ship", "Ship"], ["activity", "Activity"]]} />
        <Routes>
          <Route index element={<Navigate to={`/games/${g.slug}/source`} replace />} />
          <Route path="source" element={<PhoneFootage game={g} />} />
          <Route path="copy" element={<PhoneFootage game={g} />} />
          <Route path="process" element={<PhoneMatch game={g} />} />
          <Route path="ship" element={<Ship game={g} />} />
          <Route path="activity" element={<GameActivity game={g} />} />
          <Route path="*" element={<Navigate to={`/games/${g.slug}/source`} replace />} />
        </Routes>
      </Shell>
    );
  }

  if (g.role === "game") {
    const tabs = [["", "Runs"], ["source", "Footage"], ["copy", "Copy"], ["calibration", "Calibration"], ["kits", "Kit colours"], ["activity", "Activity"]];
    return (
      <Shell title={title} crumbs={<><Link to="/">Games</Link><span>/</span><span className="mono">{g.slug}</span>
        <span>·</span><span>{g.kind === "clip" ? "small clips" : "full game"}</span>{g.venue && <><span>·</span><span>{g.venue}</span></>}</>}>
        <Journey game={g} />
        <Tabs g={g} tabs={tabs} />
        <Routes>
          <Route index element={<Runs game={g} />} />
          <Route path="source" element={<Source game={g} />} />
          <Route path="copy" element={<Copy game={g} />} />
          <Route path="calibration" element={<Calibration game={g} />} />
          <Route path="kits" element={<Kits game={g} />} />
          <Route path="activity" element={<GameActivity game={g} />} />
          <Route path="*" element={<Navigate to={`/games/${g.slug}`} replace />} />
        </Routes>
      </Shell>
    );
  }

  if (["sample", "full", "clip"].includes(g.role)) {
    const tabs = [["marks", g.role === "full" ? "Whistles" : "Stretch"], ["plan", "Cut"], ["process", "Process"], ["check", "Check"],
      ["slice", "Slice"], ["review", "Review"], ...(g.role === "sample" ? [] : [["events", "Verify"], ["players", "Players"], ["ship", "Ship"]]), ["rerun", "Re-run"], ["activity", "Activity"]];
    return (
      <Shell title={title} crumbs={<><Link to="/">Games</Link><span>/</span>
        {g.parent ? <Link to={`/games/${g.parent.slug}`}>{g.parent.name}</Link> : <span>—</span>}<span>/</span>
        <span>{ROLE[g.role]}</span><span className="mono">{g.slug}</span>
        {g.verdict?.state && <><span>·</span><span>{g.verdict.state === "ok" ? "OK given" : "no-go"}</span></>}</>}>
        <Journey game={g} />
        <Tabs g={g} tabs={tabs} />
        <Routes>
          <Route index element={<Navigate to={`/games/${g.slug}/${STAGE_ROUTE[g.overview.current] || "marks"}`} replace />} />
          <Route path="marks" element={<Marks game={g} />} />
          <Route path="plan" element={<Plan game={g} />} />
          <Route path="process" element={<Process game={g} />} />
          <Route path="check" element={<Check game={g} />} />
          <Route path="slice" element={<Slice game={g} />} />
          <Route path="review" element={<Review game={g} />} />
          {g.role !== "sample" && <Route path="events" element={<Events game={g} />} />}
          {g.role !== "sample" && <Route path="players" element={<Players game={g} />} />}
          {g.role !== "sample" && <Route path="ship" element={<Ship game={g} />} />}
          <Route path="rerun" element={<Rerun game={g} />} />
          <Route path="activity" element={<GameActivity game={g} />} />
          <Route path="*" element={<Navigate to={`/games/${g.slug}`} replace />} />
        </Routes>
      </Shell>
    );
  }

  const tabs = [["", "Overview"], ["source", "Source"], ["marks", "Marks"], ["copy", "Copy"], ["calibration", "Calibration"],
    ["plan", "Plan"], ["process", "Process"], ["review", "Review"], ...(g.has_plan ? [["slice", "Slice"], ["events", "Verify"], ["players", "Players"]] : []), ["ship", "Ship"],
    ["rerun", "Re-run"], ["activity", "Activity"]];
  return (
    <Shell title={title}
      crumbs={<><Link to="/">Games</Link><span>/</span><span className="mono">{g.slug}</span>{g.venue && <><span>·</span><span>{g.venue}</span></>}{g.imported && <><span>·</span><span>imported</span></>}</>}>
      <Journey game={g} />
      <Tabs g={g} tabs={tabs} />
      <Routes>
        <Route index element={<Overview game={g} />} />
        <Route path="source" element={<Source game={g} />} />
        <Route path="marks" element={<Marks game={g} />} />
        <Route path="copy" element={<Copy game={g} />} />
        <Route path="calibration" element={<Calibration game={g} />} />
        <Route path="plan" element={<Plan game={g} />} />
        <Route path="process" element={<Process game={g} />} />
        <Route path="review" element={<Review game={g} />} />
        {g.has_plan && <Route path="slice" element={<Slice game={g} />} />}
        {g.has_plan && <Route path="events" element={<Events game={g} />} />}
        {g.has_plan && <Route path="players" element={<Players game={g} />} />}
        <Route path="ship" element={<Ship game={g} />} />
        <Route path="rerun" element={<Rerun game={g} />} />
        <Route path="activity" element={<GameActivity game={g} />} />
        <Route path="*" element={<Navigate to={`/games/${g.slug}`} replace />} />
      </Routes>
    </Shell>
  );
}
