import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../../lib/api";
import { dateLong } from "../../lib/format";
import { Card, Code, ErrorNote, Field, Loading, Pill, useToast } from "../../components/ui";

// The Check: each window's acceptance numbers (written by its fusion unit) against thresholds from your own history,
// and your verdict. On a sample the OK opens "process the rest".
export default function Check({ game }: { game: any }) {
  const q = useQuery({ queryKey: ["check", game.slug], queryFn: () => get(`/api/games/${game.slug}/check`), refetchInterval: 20000 });
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<any>(null);
  const [open, setOpen] = useState<string | null>(null);
  const qc = useQueryClient();
  const say = useToast();
  if (q.isLoading) return <Loading />;
  const d = q.data;
  const v = d.verdict;
  async function verdict(state: string) {
    setBusy(state); setErr(null);
    try {
      await post(`/api/games/${game.slug}/verdict`, { state, note: note || null });
      say(state === "ok" ? (d.gate ? "OK given: the rest of the game can run" : "OK given") : "Marked no-go", state === "ok" ? "ok" : "bad");
      qc.invalidateQueries({ queryKey: ["check", game.slug] });
      qc.invalidateQueries({ queryKey: ["game", game.slug] });
      if (game.parent) qc.invalidateQueries({ queryKey: ["game", game.parent.slug] });
    } catch (e) { setErr(e); } finally { setBusy(null); }
  }
  const shown = d.windows.find((w: any) => w.window === open) || d.windows[0];
  return (
    <div className="stack">
      <Card title="Check" hint={d.gate ? "the full game waits for your OK on this sample" : "your verdict on this run"}
        right={v?.state ? <Pill state={v.state} /> : d.all_processed ? <Pill state="waiting">Waiting for you</Pill> : <Pill state="running">Processing</Pill>}>
        <p className="muted small">Numbers per window, from the boxes. The sway, clock and paint thresholds come from your history and are provisional until this first sample tunes them. The camera-pair box numbers are shown, not graded: they count bodies the other camera never saw, so on good maps they still read 0.8-2.8 m. A clock the boxes could not measure reads as a note, never as a pass. The eye check stays yours: open a window locally below.</p>
        {d.windows.length === 0 ? <p className="muted">No windows yet: cut and process the run first.</p> : (
          <div className="table-wrap">
            <table className="t">
              <thead><tr><th>Window</th><th>Fusion</th><th>Check</th><th>To look at</th></tr></thead>
              <tbody>{d.windows.map((w: any) => {
                const notes = w.items.filter((i: any) => i.state === "look" || i.state === "fail");
                return (
                  <tr key={w.window} className={`click ${shown?.window === w.window ? "sel" : ""}`} onClick={() => setOpen(w.window)}>
                    <td className="mono small">{w.window}</td>
                    <td><Pill state={w.fusion || "waiting"} /></td>
                    <td>{w.state === "pending" ? <span className="muted small">waiting for numbers</span> : <Pill state={w.state} />}</td>
                    <td className="small">{notes.length ? notes.slice(0, 3).map((i: any) => i.label).join(" · ") + (notes.length > 3 ? ` · +${notes.length - 3}` : "") : <span className="muted">—</span>}</td>
                  </tr>
                );
              })}</tbody>
            </table>
          </div>
        )}
      </Card>

      {shown && shown.items.length > 0 && (
        <Card title={shown.window} hint="every number the boxes wrote for this window">
          <div className="table-wrap">
            <table className="t">
              <tbody>{shown.items.map((i: any, n: number) => (
                <tr key={n}><td style={{ width: 230 }}>{i.label}</td><td><Pill state={i.state} /></td><td className="small">{i.detail}</td></tr>
              ))}</tbody>
            </table>
          </div>
        </Card>
      )}

      <div className="grid">
        <Card className="s7" title="Your verdict" hint={v?.state ? `given ${v.at ? dateLong(v.at) : ""} by ${v.name || "?"}` : "after every window is processed"}>
          {v?.note && <div className="note small">{v.note}</div>}
          <Field label="Note" help="What you looked at, and why. Kept with the numbers as they stand now." full>
            <textarea className="textarea" value={note} onChange={(e) => setNote(e.target.value)} placeholder="Scrubbed the late window in inspect_rig; camera_02 sits on the paint." />
          </Field>
          <ErrorNote error={err} />
          <div className="row">
            <button className="btn" disabled={!!busy || !d.all_processed} onClick={() => verdict("ok")}>{busy === "ok" ? "Saving…" : d.gate ? "OK: process the rest" : "OK"}</button>
            <button className="btn quiet" disabled={!!busy} onClick={() => verdict("no_go")}>{busy === "no_go" ? "Saving…" : "No-go"}</button>
            {d.gate && v?.state === "ok" && game.parent && <Link className="btn ghost" to={`/games/${game.parent.slug}`}>Go to the game's runs</Link>}
          </div>
          {d.gate && <p className="muted small">No-go means the calibration or the frame-lock needs another look: recalibrate on the game, then start a new sample.</p>}
        </Card>
        <Card className="s5" title="Open a window locally" hint="the by-eye check, as on Sep-19">
          <p className="small">From the CV checkout (it reads the hub; you run it). It prints the scrubviz and inspect_rig commands when done.</p>
          <Code text={`python match_worker.py pull --config <match folder>\\worker_aws.json --match ${game.slug} --windows ${shown?.window || "<window>"} --dest <match folder>\\cloud --lean`} />
        </Card>
      </div>
    </div>
  );
}
