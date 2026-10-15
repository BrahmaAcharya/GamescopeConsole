import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { get } from "../../lib/api";
import { BarList } from "../../components/charts";
import { Card, Drawer, Empty, ErrorNote, Loading, Stat } from "../../components/ui";
import { IDown, IEye, IList } from "../../components/icons";

// Players (eve-10, 13 Oct 2026): every identified player of the run with their numbers from each part's newest data
// zip (the zip's own players/ files, or worked out here from an older zip), a player page (heatmap on the pitch, the
// path, passes, events) and the downloads -- the per-player JSON exactly as the zip ships it.

type Row = any;
const MATCH = "match";

const km = (m: number) => (m / 1000).toFixed(2);
const mmss = (s: number) => { const t = Math.round(s || 0); return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`; };
const minutes = (s: number) => Math.round((s || 0) / 60);

function ink(hex: string) {                 // the number's colour on its shirt colour
  const m = /^#?([0-9a-f]{6})$/i.exec(hex || "");
  if (!m) return "#fff";
  const v = parseInt(m[1], 16);
  const l = (0.299 * ((v >> 16) & 255) + 0.587 * ((v >> 8) & 255) + 0.114 * (v & 255)) / 255;
  return l > 0.6 ? "#16212B" : "#fff";
}

function Shirt({ n, colour, size = 26 }: { n: number; colour: string; size?: number }) {
  const c = colour || "var(--team-blue)";
  return (
    <span className="shirt" style={{ width: size, height: size, background: c, color: ink(colour), fontSize: size * 0.46 }}>{n}</span>
  );
}

// the columns of the table: [key, label, value(row) -> number, format]
const COLS: [string, string, (r: Row) => number, (v: number) => string][] = [
  ["minutes", "Minutes", (r) => r.seconds_tracked, (v) => String(minutes(v))],
  ["distance", "Distance", (r) => r.distance_m, (v) => `${km(v)} km`],
  ["top", "Top speed", (r) => r.top_speed_kmh, (v) => `${v.toFixed(1)} km/h`],
  ["sprints", "Sprints", (r) => r.sprints, (v) => String(v)],
  ["hsr", "High-speed", (r) => r.high_speed_running_m, (v) => `${Math.round(v)} m`],
  ["ball", "On the ball", (r) => r.possession_s, (v) => mmss(v)],
  ["passes", "Passes", (r) => r.passes_made, (v) => String(v)],
  ["recv", "Received", (r) => r.passes_received, (v) => String(v)],
  ["shots", "Shots", (r) => r.shots, (v) => String(v)],
  ["goals", "Goals", (r) => r.goals, (v) => String(v)],
  ["assists", "Assists", (r) => r.assists, (v) => String(v)],
];
const BAR_COLS = new Set(["distance", "ball"]);

export default function Players({ game }: { game: any }) {
  const slug = game.slug;
  const q = useQuery({ queryKey: ["players", slug], queryFn: () => get(`/api/games/${slug}/players`), retry: 1 });
  const [scope, setScope] = useState<string>(MATCH);
  const [sort, setSort] = useState<{ key: string; desc: boolean }>({ key: "number", desc: false });
  const [sel, setSel] = useState<{ team: string; number: number } | null>(null);
  const d = q.data;
  const rows = useMemo(() => {
    if (!d) return [];
    const list = d.players.map((p: any) => ({ p, r: scope === MATCH ? p.match : p.parts[scope] })).filter((x: any) => x.r);
    const col = COLS.find((c) => c[0] === sort.key);
    list.sort((a: any, b: any) => {
      const va = col ? col[2](a.r) : a.p.number, vb = col ? col[2](b.r) : b.p.number;
      return (sort.desc ? vb - va : va - vb) || a.p.number - b.p.number;
    });
    return list;
  }, [d, scope, sort]);
  if (q.isLoading) return <Loading what="Reading each part's newest data zip from the hub" />;
  if (q.error && !q.data) return <Card title="Players"><ErrorNote error={q.error} /></Card>;
  const parts = d.parts || [];
  const maxOf = (key: string) => Math.max(1, ...rows.map((x: any) => COLS.find((c) => c[0] === key)![2](x.r)));
  const lead = (key: string) => rows.reduce((best: any, x: any) => {
    const v = COLS.find((c) => c[0] === key)![2](x.r);
    return !best || v > best.v ? { v, p: x.p } : best;
  }, null);
  const fastest = lead("top"), ball = lead("ball"), passer = lead("passes");
  const teamKm = rows.reduce((s: number, x: any) => s + x.r.distance_m, 0);
  const goals = rows.reduce((s: number, x: any) => s + x.r.goals, 0);
  const anyData = parts.some((p: any) => p.count > 0);
  return (
    <div className="stack">
      <Card title="Players" hint="every identified player, from each part's newest data"
        right={anyData && <div className="row" style={{ gap: 8 }}>
          <a className="btn ghost sm" href={`/api/games/${slug}/players-download/dossier.pdf?inline=1`} target="_blank" rel="noreferrer"><IEye />View the dossier</a>
          <a className="btn sm" href={`/api/games/${slug}/players-download/dossier.pdf`}><IDown />Player dossier (PDF)</a>
          <a className="btn ghost sm" href={`/api/games/${slug}/players-download/all.zip`}><IDown />Download all (JSON)</a>
        </div>}>
        <div className="row" style={{ flexWrap: "wrap", gap: 18 }}>
          {parts.map((p: any) => (
            <div key={p.phase} className="small">
              <b>{p.label}</b>{" "}
              {p.zip ? <span className="mono muted">{p.zip.name}</span> : <span className="muted">no data yet</span>}
              {p.status === "ok" && <span className="muted"> · {p.count} players{p.source === "built" ? " · worked out here (an older zip without players/)" : ""}</span>}
              {p.status !== "ok" && p.message && <span className="muted"> · {p.message}</span>}
            </div>
          ))}
        </div>
        {anyData && (
          <>
            <div className="seg">
              <button className={scope === MATCH ? "on" : ""} onClick={() => setScope(MATCH)}>Whole match</button>
              {parts.filter((p: any) => p.count > 0).map((p: any) => (
                <button key={p.phase} className={scope === p.phase ? "on" : ""} onClick={() => setScope(p.phase)}>{p.label}</button>
              ))}
            </div>
            <div className="stats">
              <Stat v={rows.length} k="players identified" />
              <Stat v={km(teamKm)} small="km" k="covered by them" />
              {fastest && <Stat v={fastest.v.toFixed(1)} small="km/h" k={<>fastest · #{fastest.p.number}{fastest.p.name ? ` ${fastest.p.name}` : ""}</>} />}
              {ball && <Stat v={mmss(ball.v)} k={<>most on the ball · #{ball.p.number}</>} />}
              {passer && <Stat v={passer.v} k={<>most passes · #{passer.p.number}</>} />}
              <Stat v={goals} k="goals by them" />
            </div>
          </>
        )}
      </Card>
      <MatchStats parts={parts} sides={d.sides || {}} scope={scope} />
      {!anyData ? (
        <Card title="The players"><Empty title="No identified player yet" icon={<IList />}>
          {parts.map((p: any) => p.message).filter(Boolean).join(" · ") || "Each part's data zip lists its identified players once it is built."}
        </Empty></Card>
      ) : (
        <Card title="The players" hint="click a player for their page; click a column to sort">
          <div className="table-wrap">
            <table className="t players-t">
              <thead>
                <tr>
                  <th className="sortable" onClick={() => setSort({ key: "number", desc: false })}>Player{sort.key === "number" ? " ↑" : ""}</th>
                  {COLS.map(([k, label]) => (
                    <th key={k} className="sortable num" onClick={() => setSort((s) => ({ key: k, desc: s.key === k ? !s.desc : true }))}>
                      {label}{sort.key === k ? (sort.desc ? " ↓" : " ↑") : ""}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map(({ p, r }: any) => (
                  <tr key={`${p.team}${p.number}`} className="click" onClick={() => setSel({ team: p.team, number: p.number })}>
                    <td>
                      <span className="row" style={{ gap: 10 }}>
                        <Shirt n={p.number} colour={p.colour} />
                        {p.name ? <span><b>{p.name}</b><div className="muted small">{p.team_name || p.team}</div></span>
                          : <span><b>{p.team_name || p.team}</b><div className="muted small">no name on the sheet</div></span>}
                      </span>
                    </td>
                    {COLS.map(([k, , val, fmt]) => (
                      <td key={k} className="num">
                        {fmt(val(r))}
                        {BAR_COLS.has(k) && <div className="minibar"><i style={{ width: `${(100 * val(r)) / maxOf(k)}%` }} /></div>}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted small">Numbers count the time each player was tracked; a substitute, or a player far from every camera, reads low. Top speed is the best sustained second.</p>
        </Card>
      )}
      {sel && <PlayerPage slug={slug} team={sel.team} number={sel.number} first={scope} onClose={() => setSel(null)} />}
    </div>
  );
}

// ── the match stats (15 Oct 2026, user: possession, shots, passes, set pieces, saves, tackles, interceptions per
// shirt; shots at the app's tier with the rest in brackets). Every number is CV's player_data.stats over the part's
// own possession + events files (the zip's players/stats.json). Since stats-3 (15 Oct, user) every column goes to the
// app -- possession % and passes attempted were greyed before; the greying stays for any column hidden later. ──────

const STAT_KEYS = ["possession_s", "shots_app", "shots_other", "on_target_app", "on_target_other", "passes_completed",
  "passes_lost", "passes_attempted", "tackles", "interceptions", "corners", "free_kicks", "goal_kicks"];
const plus = (a: number, b: number) => (b ? `${a} (+${b})` : String(a));
const NOT_IN_APP = "Not in the app: the delivery's README keeps it out (on this data it can read the losing side as dominant)";

// [key, label, value(row) -> text, internal (greyed), tooltip]
const SCOLS: [string, string, (r: Row) => string, boolean, string][] = [
  ["ball", "On the ball", (r) => mmss(r.possession_s), false, "time on the ball"],
  ["pct", "Possession %", (r) => r.possession_pct.toFixed(1), false, "share of all possessed time, both teams"],
  ["shots", "Shots", (r) => plus(r.shots_app, r.shots_other), false, "the app's count (+ the lower-confidence shots)"],
  ["target", "On target", (r) => plus(r.on_target_app, r.on_target_other), false, "goal, on target or saved"],
  ["att", "Passes attempted", (r) => String(r.passes_attempted), false,
    "completed + lost: an upper bound (a lost dribble counts as a lost pass)"],
  ["ok", "Passes completed", (r) => String(r.passes_completed), false, "passes that reached a team-mate"],
  ["corners", "Corners", (r) => String(r.corners), false, ""],
  ["fk", "Free kicks", (r) => String(r.free_kicks), false, ""],
  ["saves", "Saves", () => "—", false, "not recorded: the events do not attribute saves to a keeper yet"],
  ["gk", "Goal kicks", (r) => String(r.goal_kicks), false, ""],
  ["tackles", "Tackles", (r) => String(r.tackles), false, "balls won with a tackle"],
  ["int", "Interceptions", (r) => String(r.interceptions), false, "balls won with an interception"],
];

function combineStats(list: any[]) {
  // several parts -> one table; possession % re-taken from the seconds over every part's possessed time
  const possessed = list.reduce((s, st) => s + (st.possessed_s || 0), 0);
  const add = (a: any, b: any) => { for (const k of STAT_KEYS) a[k] = (a[k] || 0) + (b[k] || 0); return a; };
  const players: Record<string, any> = {}, teams: Record<string, any> = {};
  const numberless = new Set<string>();
  for (const st of list) {
    for (const t of st.numberless || []) numberless.add(t);
    for (const p of st.players || []) {
      const k = `${p.team}:${p.number}`;
      players[k] = add(players[k] || { team: p.team, number: p.number, name: p.name || "" }, p);
      players[k].name = players[k].name || p.name || "";
    }
    for (const [t, v] of Object.entries(st.teams || {})) teams[t] = add(teams[t] || { team: t }, v);
  }
  const pct = (x: any) => ({ ...x, possession_pct: possessed > 0 ? (100 * x.possession_s) / possessed : 0 });
  const order = (t: string) => (t === "blue" ? 0 : 1);
  return {
    players: Object.values(players).map(pct).sort((a: any, b: any) => order(a.team) - order(b.team) || a.number - b.number),
    teams: Object.values(teams).map(pct).sort((a: any, b: any) => order(a.team) - order(b.team)),
    numberless: [...numberless],
  };
}

function MatchStats({ parts, sides, scope }: { parts: any[]; sides: any; scope: string }) {
  const have = parts.filter((p: any) => p.stats && (scope === MATCH || p.phase === scope));
  const key = have.map((p: any) => p.zip?.name).join();
  const t = useMemo(() => combineStats(have.map((p: any) => p.stats)), [key]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!have.length) return null;
  const side = (team: string) => sides[team] || {};
  const teamName = (team: string) => side(team).name || (team === "blue" ? "Blue" : "Yellow");
  const cells = (r: any, team = false) => SCOLS.map(([k, , val, internal, tip]) => (
    <td key={k} className={`num${internal ? " muted" : ""}`} title={internal ? NOT_IN_APP : (team && k === "saves" ? tip : "")}>
      {val(r)}
    </td>
  ));
  return (
    <Card title="Match stats" hint={`${scope === MATCH ? "whole match" : have[0].label} · from each part's possession and events data`}>
      <div className="table-wrap">
        <table className="t players-t">
          <thead>
            <tr>
              <th>Player</th>
              {SCOLS.map(([k, label, , internal, tip]) => (
                <th key={k} className={`num${internal ? " muted" : ""}`} title={tip}>{label}{internal ? " *" : ""}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {t.players.map((r: any) => (
              <tr key={`${r.team}${r.number}`}>
                <td>
                  <span className="row" style={{ gap: 10 }}>
                    <Shirt n={r.number} colour={side(r.team).colour} />
                    {r.name ? <b>{r.name}</b> : <span className="muted small">{teamName(r.team)}</span>}
                  </span>
                </td>
                {cells(r)}
              </tr>
            ))}
            {t.teams.map((r: any) => (
              <tr key={`team-${r.team}`} style={{ fontWeight: 700 }}>
                <td>
                  <span className="row" style={{ gap: 10 }}>
                    <span className="shirt" style={{ width: 26, height: 26, background: side(r.team).colour || "var(--team-blue)" }} />
                    {teamName(r.team)}{t.numberless.includes(r.team) ? <span className="muted small" style={{ fontWeight: 400 }}>no shirt numbers</span> : null}
                  </span>
                </td>
                {cells(r, true)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted small">
        * Not shown in the app. Possession % is each one's share of all the time on the ball, both teams together. Passes
        attempted = completed + every time the ball went from them to the other team (lost dribbles too), so it is an upper
        bound. Shots and on target: the app's count, in brackets the lower-confidence shots also in the data. Tackles and
        interceptions are balls won (a soft tag). Corners, free kicks and goal kicks: a player's row counts the ones they
        are named taker of, the team row counts all. Saves are not recorded yet: the events do not attribute a save to a keeper.
      </p>
    </Card>
  );
}

// ── one player ───────────────────────────────────────────────────────────────────────────────

const ROLE_WORD: Record<string, [string, string]> = {
  goal: ["Scored", "Assist"], shot: ["Shot", "Shot (second player)"], "crucial-pass": ["Key pass", "Received a key pass"],
  turnover: ["Won the ball", "Lost the ball"], "throw-in": ["Throw-in", "First touch after a throw-in"],
  corner: ["Corner", "First touch after a corner"], "goal-kick": ["Goal kick", "First touch after a goal kick"],
  "free-kick": ["Free kick", "First touch after a free kick"], kickoff: ["Kick-off", "First touch after the kick-off"],
  out_of_bounds: ["Last touch before the ball went out", "Ball out"],
};
const SUBTYPE: Record<string, string> = { "on-target": "on target", saved: "saved", "off-target": "off target", blocked: "blocked", goal: "goal" };

function PlayerPage({ slug, team, number, first, onClose }: { slug: string; team: string; number: number; first: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ["player", slug, team, number], queryFn: () => get(`/api/games/${slug}/players/${team}/${number}`) });
  const [scope, setScope] = useState<string>(first);
  const [path, setPath] = useState(false);
  const d = q.data;
  const parts: any[] = d ? d.parts.filter((p: any) => scope === MATCH || p.phase === scope) : [];
  const r = d ? (scope === MATCH || !parts.length ? d.match : parts[0].row) : null;
  const passesTo = useMemo(() => merge(parts.map((p) => p.possession.passes_to)), [parts]);
  const passesFrom = useMemo(() => merge(parts.map((p) => p.possession.passes_from)), [parts]);
  const title = d ? <span className="row" style={{ gap: 10 }}><Shirt n={number} colour={d.player.colour} size={30} />{d.player.name || `#${number}`}</span> : `#${number}`;
  return (
    <Drawer title={title} sub={d ? `${d.player.team_name || team} · #${number}` : ""} onClose={onClose}>
      {q.isLoading && <Loading what="Reading the player's data" />}
      <ErrorNote error={q.error} />
      {d && r && (
        <>
          <div className="seg">
            <button className={scope === MATCH ? "on" : ""} onClick={() => setScope(MATCH)}>Whole match</button>
            {d.parts.map((p: any) => <button key={p.phase} className={scope === p.phase ? "on" : ""} onClick={() => setScope(p.phase)}>{p.label}</button>)}
          </div>
          <div className="stats">
            <Stat v={minutes(r.seconds_tracked)} small="min" k="tracked" />
            <Stat v={km(r.distance_m)} small="km" k="distance" />
            <Stat v={r.top_speed_kmh.toFixed(1)} small="km/h" k="top speed" />
            <Stat v={r.sprints} k="sprints" />
            <Stat v={Math.round(r.high_speed_running_m)} small="m" k="high-speed running" />
            <Stat v={mmss(r.possession_s)} k="on the ball" />
            <Stat v={`${r.passes_made} / ${r.passes_received}`} k="passes made / received" />
            <Stat v={`${r.goals} · ${r.assists} · ${r.shots}`} k="goals · assists · shots" />
          </div>
          <section>
            <div className="spread"><h4 className="sub">Where they played</h4>
              <label className="check small"><input type="checkbox" checked={path} onChange={(e) => setPath(e.target.checked)} /> show the path</label></div>
            <PitchHeat parts={parts} colour={d.player.colour} path={path} />
          </section>
          <section>
            <h4 className="sub">Distance by speed</h4>
            <BarList rows={[["Walking (under 7 km/h)", r.bands.walk || 0], ["Jogging (7-20 km/h)", r.bands.jog || 0],
              ["High speed (20-25 km/h)", r.bands.high_speed || 0], ["Sprinting (over 25 km/h)", r.bands.sprint || 0]]}
              fmt={(v) => `${Math.round(v)} m`} />
          </section>
          {(passesTo.length > 0 || passesFrom.length > 0) && (
            <div className="grid">
              <section className="s6"><h4 className="sub">Passed to</h4>{passesTo.length ? <BarList rows={passesTo} /> : <p className="muted small">None.</p>}</section>
              <section className="s6"><h4 className="sub">Received from</h4>{passesFrom.length ? <BarList rows={passesFrom} /> : <p className="muted small">None.</p>}</section>
            </div>
          )}
          <section>
            <h4 className="sub">Events</h4>
            {parts.some((p) => p.events.length) ? (
              <table className="t">
                <thead><tr><th>Part</th><th className="num">Time</th><th>Event</th><th>With</th></tr></thead>
                <tbody>
                  {parts.flatMap((p) => p.events.map((e: any) => (
                    <tr key={`${p.phase}${e.id}`}>
                      <td className="muted small">{p.label}</td>
                      <td className="num">{mmss(e.time_s)}</td>
                      <td>{(ROLE_WORD[e.type] || [e.type, e.type])[e.role === "player" ? 0 : 1]}{e.subtype && SUBTYPE[e.subtype] ? ` (${SUBTYPE[e.subtype]})` : ""}
                        {e.confidence === "low" && <span className="muted small"> · unsure</span>}</td>
                      <td className="mono small">{label(e.role === "player" ? e.player2 : e.player, team)}</td>
                    </tr>
                  )))}
                </tbody>
              </table>
            ) : <p className="muted small">No event names this player.</p>}
          </section>
          <section>
            <h4 className="sub">Download</h4>
            <div className="row" style={{ flexWrap: "wrap" }}>
              {d.parts.map((p: any) => (
                <a key={p.phase} className="btn ghost sm" href={`/api/games/${slug}/players-download/file/${p.phase}/${p.file}`}><IDown />{p.label} (JSON)</a>
              ))}
              <a className="btn ghost sm" href={`/api/games/${slug}/players-download/${team}/${number}.zip`}><IDown />Every part + the guide (zip)</a>
            </div>
            <p className="muted small">The JSON is the file the data zip ships (players/{team}_{String(number).padStart(2, "0")}.json); PLAYER_DATA_GUIDE.md describes every field.</p>
          </section>
        </>
      )}
    </Drawer>
  );
}

function label(v: string, team = "") {
  if (!v) return "—";
  if (v === "y" || v === "b") return v === team.charAt(0) ? "a team-mate" : "an opponent";   // a team without numbers
  return v.replace(/^[by]#/, "#");
}

function merge(maps: any[]): [string, number][] {
  const m: Record<string, number> = {};
  for (const x of maps) for (const [k, v] of Object.entries(x || {})) m[label(k)] = (m[label(k)] || 0) + Number(v);
  return Object.entries(m).sort((a, b) => b[1] - a[1]).slice(0, 8);
}

// the 1 Hz path split where the player was not tracked (a frame gap > 2 s) or jumped (> 8 m): never a line across
function segments(path: any, fps: number): [number, number][][] {
  const xs: number[] = path.x || [], ys: number[] = path.y || [], fs: number[] = path.f || [];
  const out: [number, number][][] = [];
  let cur: [number, number][] = [];
  xs.forEach((x, k) => {
    if (cur.length) {
      const [px, py] = cur[cur.length - 1];
      const gap = fs.length === xs.length && k ? (fs[k] - fs[k - 1]) / fps : 0;
      if (gap > 2 || Math.hypot(x - px, ys[k] - py) > 8) { out.push(cur); cur = []; }
    }
    cur.push([x, ys[k]]);
  });
  if (cur.length) out.push(cur);
  return out.filter((s) => s.length > 1);
}

// ── the pitch: the length runs left to right (y = 0 goal on the left), cells shaded by time spent ─────────────────

function PitchHeat({ parts, colour, path }: { parts: any[]; colour: string; path: boolean }) {
  if (!parts.length) return null;
  const { length: L, width: W } = parts[0].pitch;
  const h0 = parts[0].heatmap;
  const cell = h0.cell_m;
  const grid: number[][] = h0.seconds.map((row: number[]) => row.map(() => 0));
  for (const p of parts) {
    const hm = p.heatmap;
    if (hm.nx !== h0.nx || hm.ny !== h0.ny) continue;
    hm.seconds.forEach((row: number[], j: number) => row.forEach((v: number, i: number) => { grid[j][i] += v; }));
  }
  const max = Math.max(1e-6, ...grid.flat());
  const pad = 3;
  const box = Math.min(40.32, W - 4), ga = Math.min(18.32, W - 8);
  const line = { fill: "none", stroke: "var(--faint)", strokeWidth: 0.35 } as const;
  return (
    <div className="pitch">
      <svg viewBox={`${-pad} ${-pad} ${L + 2 * pad} ${W + 2 * pad}`} role="img" aria-label="heatmap on the pitch">
        <rect x={0} y={0} width={L} height={W} fill="var(--pitch, #EEF6F0)" />
        {grid.map((row, j) => row.map((v, i) => v > 0 && (
          <rect key={`${j}-${i}`} x={j * cell} y={i * cell} width={Math.min(cell, L - j * cell)} height={Math.min(cell, W - i * cell)}
            fill="var(--accent)" fillOpacity={0.08 + 0.8 * Math.pow(v / max, 0.6)} />
        )))}
        <rect x={0} y={0} width={L} height={W} {...line} />
        <line x1={L / 2} y1={0} x2={L / 2} y2={W} {...line} />
        <circle cx={L / 2} cy={W / 2} r={9.15} {...line} />
        <rect x={0} y={(W - box) / 2} width={16.5} height={box} {...line} />
        <rect x={L - 16.5} y={(W - box) / 2} width={16.5} height={box} {...line} />
        <rect x={0} y={(W - ga) / 2} width={5.5} height={ga} {...line} />
        <rect x={L - 5.5} y={(W - ga) / 2} width={5.5} height={ga} {...line} />
        {path && parts.flatMap((p) => segments(p.path, p.fps || 29.97).map((seg, k) => (
          <polyline key={`${p.phase}-${k}`} fill="none" stroke={colour && colour.toUpperCase() !== "#F2F2F2" ? colour : "var(--ink-2)"} strokeWidth={0.35} strokeOpacity={0.55}
            points={seg.map(([x, y]) => `${y},${x + W / 2}`).join(" ")} />
        )))}
      </svg>
      <div className="spread muted small"><span>← goal at y = 0</span><span>more time = darker</span><span>goal at y = {L} →</span></div>
    </div>
  );
}
