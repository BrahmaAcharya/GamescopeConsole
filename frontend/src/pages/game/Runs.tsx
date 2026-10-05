import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { post } from "../../lib/api";
import { dateLong } from "../../lib/format";
import { Card, ErrorNote, Pill, useToast } from "../../components/ui";
import { StageDots } from "../Games";

const ROLE = { sample: "Sample", full: "Full game", clip: "Clip" } as Record<string, string>;

// A game's runs: a full game is a 5 + 5 SAMPLE, your OK on its Check, then the FULL game cut around it;
// a small-clip game is one CLIP run per stretch.
export default function Runs({ game }: { game: any }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const qc = useQueryClient();
  const nav = useNavigate();
  const say = useToast();
  const runs: any[] = game.runs || [];
  const samples = runs.filter((r) => r.role === "sample");
  const full = runs.find((r) => r.role === "full");
  const ok = [...samples].reverse().find((r) => r.verdict?.state === "ok");
  const lastSample = samples[samples.length - 1];
  const stage = (k: string) => game.overview.stages.find((s: any) => s.key === k);
  const ready = ["source", "calibration"].every((k) => stage(k)?.state === "done");

  async function add(role: string) {
    setBusy(true); setErr(null);
    try {
      const r = await post(`/api/games/${game.slug}/runs`, { role });
      say(`${ROLE[role]} created`, "ok");
      await qc.invalidateQueries({ queryKey: ["game", game.slug] });
      qc.invalidateQueries({ queryKey: ["games"] });
      nav(`/games/${r.slug}/marks`);
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }

  let next: { label: string; role: string; why: string } | null = null;
  if (game.kind === "clip") next = { label: "Add a clip", role: "clip", why: "Mark its start and end (1 to 2 minutes), cut, process. Each clip ships on its own fixture." };
  else if (!lastSample || lastSample.verdict?.state === "no_go") next = { label: lastSample ? "Start a new sample" : "Start the sample (5 + 5)", role: "sample",
    why: "An early 5 minutes starting on the calibration clip (an A/B against the calibration) and a late 5 minutes (out of sample). Its Check needs your OK before the rest runs." };
  else if (ok && !full) next = { label: "Process the rest", role: "full", why: `Everything between the whistles, cut around ${ok.name} so it is never processed twice.` };

  return (
    <div className="stack">
      {!ready && <div className="note warn small">Connect the footage and finish the calibration first: every run uses them.</div>}
      {next && (
        <Card title={next.label} hint={game.kind === "clip" ? "small clip" : "full game"}>
          <p className="muted small">{next.why}</p>
          <ErrorNote error={err} />
          <div className="row"><button className="btn" disabled={busy || !ready} onClick={() => add(next!.role)}>{busy ? "Creating…" : next.label}</button></div>
        </Card>
      )}
      {!next && game.kind !== "clip" && lastSample && !ok && (
        <div className="note small">The sample is processing or waiting for your verdict on its <Link to={`/games/${lastSample.slug}/check`}>Check</Link>. The full game waits for your OK.</div>
      )}
      <Card title="Runs" hint={`${runs.length} so far`}>
        {runs.length === 0 ? <p className="muted">Nothing processed yet.</p> : (
          <div className="table-wrap">
            <table className="t">
              <thead><tr><th>Run</th><th>Journey</th><th>Now</th><th>Verdict</th><th className="num">Windows</th></tr></thead>
              <tbody>{runs.map((r) => {
                const cur = r.overview.stages.find((s: any) => s.key === r.overview.current);
                return (
                  <tr key={r.id} className="click" onClick={() => nav(`/games/${r.slug}`)}>
                    <td><div style={{ fontWeight: 600 }}>{r.name}</div><div className="muted small"><span className="mono">{r.slug}</span> · {ROLE[r.role]}</div></td>
                    <td><StageDots stages={r.overview.stages} /></td>
                    <td className="small">{cur?.name}: <span className="muted">{cur?.what}</span></td>
                    <td>{r.verdict?.state ? <><Pill state={r.verdict.state} /> <span className="muted small">{r.verdict.at ? dateLong(r.verdict.at) : ""}</span></> : <span className="muted small">—</span>}</td>
                    <td className="num">{r.windows || "—"}</td>
                  </tr>
                );
              })}</tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
