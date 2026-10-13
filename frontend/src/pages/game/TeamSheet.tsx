import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, put } from "../../lib/api";
import { Card, ErrorNote, Field, Loading, Modal, Pill, useToast } from "../../components/ui";

// The game's team sheet: each team's shirt numbers, typed by the operator in a pop-up (every club writes its sheet
// differently), by kit slot -- Home to one slot, Visiting to the other. The pipeline then turns a number read off a
// team's sheet (21 read for a 2) into the sheet's number. A team left blank is not used. Both this and the number
// reader choice go into each run's bundle when it is cut.

type Team = { role: "home" | "visiting"; name: string | null; numbers: number[]; subs: number[]; names?: Record<string, string> };

const parseNumbers = (text: string): number[] =>
  Array.from(new Set((text.match(/\d+/g) || []).map(Number).filter((n) => n >= 0 && n <= 99))).sort((a, b) => a - b);

// "7 Tyrees Todd" / "#7 - Tyrees Todd" per line -> {"7": "Tyrees Todd"} (the player dossier and the Players tab)
const parseNames = (text: string): Record<string, string> => {
  const out: Record<string, string> = {};
  for (const line of text.split(/\r?\n/)) {
    const m = /^\s*#?\s*(\d{1,2})\s*[-.:)\u2013]?\s*(.+?)\s*$/.exec(line);
    if (m && m[2]) out[String(Number(m[1]))] = m[2];
  }
  return out;
};
const namesText = (names?: Record<string, string>) =>
  Object.entries(names || {}).sort((a, b) => Number(a[0]) - Number(b[0])).map(([n, v]) => `${n} ${v}`).join("\n");

function Swatch({ hex }: { hex: string }) {
  return <span style={{ display: "inline-block", width: 14, height: 14, borderRadius: 3, background: hex, border: "1px solid var(--line)", verticalAlign: "-2px" }} />;
}

export default function TeamSheet({ game }: { game: any }) {
  const q = useQuery({ queryKey: ["team-sheet", game.slug], queryFn: () => get(`/api/games/${game.slug}/team-sheet`) });
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const qc = useQueryClient();
  const say = useToast();
  if (q.isLoading) return <Loading />;
  const d = q.data;
  const teams: Record<string, Team> = d.team_sheet?.teams || {};
  const slotOf = (role: string) => Object.keys(teams).find((s) => teams[s].role === role);

  async function save(body: any, msg: string) {
    setBusy(true); setErr(null);
    try {
      await put(`/api/games/${game.slug}/team-sheet`, body);
      say(msg, "ok");
      qc.invalidateQueries({ queryKey: ["team-sheet", game.slug] });
      qc.invalidateQueries({ queryKey: ["game", game.slug] });
      setOpen(false);
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  const current = () => ({ teams: Object.fromEntries(Object.entries(teams).map(([s, t]) => [s, t])), pose_crop: d.pose_crop });
  const state = d.used ? <Pill state="done">Used by every run</Pill> : <Pill state="waiting">No numbers entered</Pill>;
  return (
    <Card className="s7" title="Team sheet" hint="this game, every run cut from now on" right={state}>
      <p className="muted small">The number reader sometimes adds a digit that is not there (a 2 read as 21 or 25). A number read that is not on the
        team's sheet becomes the sheet's number. A team left blank is not used -- a team that plays without numbers needs nothing here.</p>
      {Object.keys(teams).length > 0 ? (
        <table className="t">
          <thead><tr><th>Team</th><th></th><th>Kit</th><th>Numbers</th><th>Subs</th><th>Names</th></tr></thead>
          <tbody>{(["home", "visiting"] as const).map((role) => {
            const s = slotOf(role);
            if (!s) return null;
            const t = teams[s];
            const hint = d.slots[s];
            return (
              <tr key={role}><td>{t.name || (role === "home" ? d.home_team : d.away_team) || "—"}</td>
                <td className="muted small">{role === "home" ? "Home" : "Visiting"}</td>
                <td><Swatch hex={hint.hex} /> <span className="mono small">{hint.letter}</span> <span className="muted small">{hint.kit}</span></td>
                <td className="mono small">{t.numbers.length ? t.numbers.join(", ") : <span className="muted">blank -- not used</span>}</td>
                <td className="mono small">{t.subs.length ? t.subs.join(", ") : "—"}</td>
                <td className="small">{Object.keys(t.names || {}).length ? `${Object.keys(t.names || {}).length} names` : <span className="muted">—</span>}</td></tr>
            );
          })}</tbody>
        </table>
      ) : <p className="small">No team sheet yet.</p>}
      <div className="row" style={{ marginTop: 10 }}>
        <button className="btn" onClick={() => setOpen(true)}>{Object.keys(teams).length ? "Edit the team sheet" : "Enter the team sheet"}</button>
        {d.team_sheet && <button className="btn quiet" disabled={busy} onClick={() => save({ teams: {}, pose_crop: d.pose_crop }, "Team sheet removed")}>Remove it</button>}
      </div>
      <div style={{ borderTop: "1px solid var(--line-soft)", margin: "14px 0 10px" }} />
      <label className="check">
        <input type="checkbox" checked={!!d.pose_crop} disabled={busy}
          onChange={(e) => save({ ...current(), pose_crop: e.target.checked }, e.target.checked ? "Numbers will be read from the player's torso" : "Numbers will be read from the fixed strips")} />
        Read numbers from the player's torso (shoulders to hips)
      </label>
      <p className="muted small">The crop the number reader was trained on. It finds an off-centre number the fixed strips cut in half; with the team sheet it
        is what turned Everton's #2 from 11 into 2. The boxes need the pose model in the hub (<span className="mono">code/models/vitpose-h.pth</span>).</p>
      <ErrorNote error={err} />
      {open && <SheetModal d={d} teams={teams} onClose={() => setOpen(false)} busy={busy} err={err}
        onSave={(t) => save({ teams: t, pose_crop: d.pose_crop }, "Team sheet saved for this game")} />}
    </Card>
  );
}

function SheetModal({ d, teams, onClose, onSave, busy, err }: { d: any; teams: Record<string, Team>; onClose: () => void; onSave: (t: Record<string, Team>) => void; busy: boolean; err: any }) {
  const homeSlot0 = Object.keys(teams).find((s) => teams[s].role === "home") || "blue";
  const [homeSlot, setHomeSlot] = useState<string>(homeSlot0);
  const awaySlot = homeSlot === "blue" ? "yellow" : "blue";
  const init = (slot: string, role: "home" | "visiting") => {
    const t = teams[slot]?.role === role ? teams[slot] : Object.values(teams).find((x) => x.role === role);
    return { name: t?.name || (role === "home" ? d.home_team : d.away_team) || "", numbers: (t?.numbers || []).join(", "), subs: (t?.subs || []).join(", "),
      names: namesText(t?.names) };
  };
  const [home, setHome] = useState(init(homeSlot0, "home"));
  const [away, setAway] = useState(init(homeSlot0 === "blue" ? "yellow" : "blue", "visiting"));
  const hn = parseNumbers(home.numbers), hs = parseNumbers(home.subs), an = parseNumbers(away.numbers), as_ = parseNumbers(away.subs);
  const keepNames = (text: string, nums: number[], subs: number[]) =>
    Object.fromEntries(Object.entries(parseNames(text)).filter(([n]) => nums.includes(Number(n)) || subs.includes(Number(n))));
  const hNames = keepNames(home.names, hn, hs), aNames = keepNames(away.names, an, as_);
  const strays = (text: string, nums: number[], subs: number[]) =>
    Object.keys(parseNames(text)).filter((n) => !nums.includes(Number(n)) && !subs.includes(Number(n)));
  const clash = (a: number[], b: number[]) => a.filter((n) => b.includes(n));
  const hc = clash(hn, hs), ac = clash(an, as_);
  function submit() {
    onSave({
      [homeSlot]: { role: "home", name: home.name.trim() || null, numbers: hn, subs: hs, names: hNames },
      [awaySlot]: { role: "visiting", name: away.name.trim() || null, numbers: an, subs: as_, names: aNames },
    });
  }
  const block = (title: string, v: any, set: (x: any) => void, slot: string, nums: number[], subs: number[], dup: number[]) => (
    <div style={{ flex: "1 1 260px" }}>
      <h4 style={{ margin: "4px 0 8px" }}>{title} <span className="muted small"><Swatch hex={d.slots[slot].hex} /> kit {d.slots[slot].letter}{d.slots[slot].kit ? ` -- ${d.slots[slot].kit}` : ""}</span></h4>
      <Field label="Team"><input className="input" value={v.name} onChange={(e) => set({ ...v, name: e.target.value })} /></Field>
      <Field label="Shirt numbers" help="Type them as the club's sheet lists them -- any order, any separator. Leave blank if the team has no numbers.">
        <textarea className="textarea mono" style={{ minHeight: 70 }} value={v.numbers} onChange={(e) => set({ ...v, numbers: e.target.value })} placeholder="e.g. #1, #2, #3 ..." />
      </Field>
      <Field label="Subs" help="Optional: the numbers of the substitutes.">
        <input className="input mono" value={v.subs} onChange={(e) => set({ ...v, subs: e.target.value })} placeholder="e.g. #12" />
      </Field>
      <p className="small">{nums.length || subs.length ? <>Read as: <span className="mono">{nums.join(" ")}</span>{subs.length ? <> · subs <span className="mono">{subs.join(" ")}</span></> : null}</> : <span className="muted">Blank -- this team is not used.</span>}</p>
      {dup.length > 0 && <div className="note bad small">{dup.map((n) => `#${n}`).join(", ")} is both a starter and a sub</div>}
      {(nums.length > 0 || subs.length > 0) && (
        <Field label="Player names" help="Optional, one per line: the number then the name (7 Tyrees Todd). Shown in the Players tab and the player dossier; never used to read numbers.">
          <textarea className="textarea" style={{ minHeight: 90 }} value={v.names} onChange={(e) => set({ ...v, names: e.target.value })} placeholder={"1 First Last\n2 First Last"} />
        </Field>
      )}
      {strays(v.names, nums, subs).length > 0 && <div className="note warn small">No such number on the sheet: {strays(v.names, nums, subs).map((n) => `#${n}`).join(", ")} -- that line is not saved</div>}
    </div>
  );
  return (
    <Modal title="Team sheet" wide onClose={onClose} footer={<>
      <button className="btn quiet" onClick={onClose}>Cancel</button>
      <button className="btn" disabled={busy || hc.length > 0 || ac.length > 0} onClick={submit}>{busy ? "Saving…" : "Save for this game"}</button>
    </>}>
      <p className="small">Which kit does the home team wear? The other kit is the visiting team's.</p>
      <div className="seg" style={{ marginBottom: 12 }}>
        {["blue", "yellow"].map((s) => (
          <button key={s} className={homeSlot === s ? "on" : ""} onClick={() => setHomeSlot(s)}>
            <Swatch hex={d.slots[s].hex} /> Home wears kit {d.slots[s].letter}{d.slots[s].kit ? ` (${d.slots[s].kit})` : ""}
          </button>
        ))}
      </div>
      <div className="row" style={{ alignItems: "flex-start", gap: 24 }}>
        {block("Home team", home, setHome, homeSlot, hn, hs, hc)}
        {block("Visiting team", away, setAway, awaySlot, an, as_, ac)}
      </div>
      <ErrorNote error={err} />
    </Modal>
  );
}
