import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, put } from "../../lib/api";
import { Card, Code, ErrorNote, Field, Loading, Pill, useToast } from "../../components/ui";
import TeamSheet from "./TeamSheet";

// A game's opponent: the kit colours every run is processed with, and the keeper rules of the era chain. Both go
// into each run's calibration bundle when it is cut.
export default function Kits({ game }: { game: any }) {
  const q = useQuery({ queryKey: ["kits", game.slug], queryFn: () => get(`/api/games/${game.slug}/kits`) });
  const [text, setText] = useState("");
  const [keepers, setKeepers] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const qc = useQueryClient();
  const say = useToast();
  useEffect(() => {
    if (!q.data) return;
    const shown = q.data.kits || q.data.uploaded_kits;
    setText(shown ? JSON.stringify(shown, null, 2) : "");
    setKeepers((q.data.keepers || []).join(", "));
  }, [q.data]);
  if (q.isLoading) return <Loading />;
  const d = q.data;
  let parsed: any = null, parseErr: string | null = null;
  if (text.trim()) {
    try { parsed = JSON.parse(text); } catch (e: any) { parseErr = `not valid JSON: ${e.message}`; }
  }
  const bands = (parsed || d.kits || d.uploaded_kits)?.hue_ranges || {};
  async function save(clear = false) {
    setBusy(true); setErr(null);
    try {
      const ks = keepers.split(",").map((x) => x.trim()).filter(Boolean);
      await put(`/api/games/${game.slug}/kits`, { kits: clear ? null : parsed, keepers: clear ? [] : ks });
      say(clear ? "Back to the colours measured on the calibration clip" : "Kit colours saved for this game", "ok");
      qc.invalidateQueries({ queryKey: ["kits", game.slug] });
      qc.invalidateQueries({ queryKey: ["game", game.slug] });
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  const state = d.kits ? <Pill state="done">Set for this opponent</Pill> : d.measured_on_calibration ? <Pill state="done">From the calibration clip</Pill> : <Pill state="waiting">Not set</Pill>;
  return (
    <div className="grid">
      <Card className="s7" title="Kit colours" hint="this opponent, every run of this game" right={state}>
        <p className="muted small">The team classifier sorts players by shirt hue. Wrong bands put players on the wrong team in every window, so check them for every new opponent.
          {d.measured_on_calibration && !d.kits ? " The calibration clip's own measurement is used until you set one here." : ""}</p>
        {Object.keys(bands).length > 0 && (
          <table className="t">
            <thead><tr><th>Team label</th><th>Hue bands (0-180)</th><th>Saturation floor</th><th>The app draws it</th></tr></thead>
            <tbody>{Object.entries(bands).map(([label, v]: any) => (
              <tr key={label}><td className="mono">{label}</td>
                <td className="mono small">{JSON.stringify(Array.isArray(v) ? v : v.hue)}</td>
                <td className="mono small">{!Array.isArray(v) && v.sat_min != null ? v.sat_min : "—"}</td>
                <td className="mono small">{d.display?.[label] ? <><span style={{ display: "inline-block", width: 12, height: 12, background: d.display[label], border: "1px solid #999", marginRight: 6, verticalAlign: "middle" }} />{d.display[label]}</> : "—"}</td></tr>
            ))}</tbody>
          </table>
        )}
        <Field label="kits.json" help={'Paste the file suggest_kits writes (calib\\kits.json), after checking its contact sheet. A slot\'s "display": "#1E6FD9" beside its bands is the colour the app draws that team with; set it when a slot holds more than its own kit band (a keeper folded in), else the app gets the first band\'s hue.'} full>
          <textarea className="textarea mono" style={{ minHeight: 180 }} value={text} onChange={(e) => setText(e.target.value)}
            placeholder={'{\n  "hue_ranges": {\n    "blue": {"hue": [[101, 112]], "sat_min": 90, "display": "#1E6FD9"},\n    "yellow": {"hue": [[0, 30], [160, 180]], "sat_min": 90}\n  }\n}'} />
        </Field>
        {!d.kits && d.uploaded_kits && <p className="muted small">This is the kits.json from the calibration upload, the one every run uses now. Change it and save to set this game's own.</p>}
        {parseErr && <div className="note bad small">{parseErr}</div>}
        <Field label="Keeper rules" help="Optional. When a keeper reads as an outfield colour's number, e.g. yellow:1:2 (Sep-19: both keepers read as yellow #1). Comma-separated." full>
          <input className="input mono" value={keepers} onChange={(e) => setKeepers(e.target.value)} placeholder="yellow:1:2" />
        </Field>
        <ErrorNote error={err} />
        <div className="row">
          <button className="btn" disabled={busy || !!parseErr || (!parsed && !keepers.trim())} onClick={() => save(false)}>{busy ? "Saving…" : "Save for this game"}</button>
          {d.kits && <button className="btn quiet" disabled={busy} onClick={() => save(true)}>Use the calibration clip's colours</button>}
        </div>
      </Card>
      <Card className="s5" title="Measure them" hint="on your machine, about 2 minutes on the GPU">
        <p className="small">In the CV checkout, against the calibration folder you downloaded:</p>
        <Code text={`python suggest_kits.py --config <calibration folder>\\rig.json --clip <calibration clip>`} />
        <p className="small">Open the contact sheet it writes: every row of crops is one band. When each row shows one team's shirts, add <code>--write</code>, then paste <code>calib\kits.json</code> here.</p>
        <p className="muted small">A striped or wraparound kit (red, pink) often needs a hand fix: Sep-19's pink was measured at 160-180 + 0-30.</p>
      </Card>
      <TeamSheet game={game} />
    </div>
  );
}
