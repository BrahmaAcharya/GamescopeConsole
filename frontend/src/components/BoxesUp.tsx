import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../lib/api";
import { clock } from "../lib/format";
import { Code, Confirm, useToast } from "./ui";

/** The ingest / delivery boxes that are up: one of each kind at a time, so a box still up blocks the next launch.
 *  A FAILED box is kept 45 min for a look; "Shut it down" ends the hold now (a stop note the box polls for). */
export function BoxesUp({ game, kind, skip = [] }: { game: any; kind: "ingest" | "deliver"; skip?: (number | undefined)[] }) {
  const q = useQuery({ queryKey: ["boxes", game.slug], queryFn: () => get(`/api/games/${game.slug}/boxes`), refetchInterval: 15000 });
  const qc = useQueryClient();
  const say = useToast();
  const [ask, setAsk] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  // `skip`: runs the page already shows in full (its own live run)
  const boxes = (q.data?.boxes || []).filter((b: any) => b.kind === kind && !(b.run && skip.includes(b.run.id) && ["running", "planned"].includes(b.run.state)));
  if (!boxes.length) return null;
  async function stop() {
    setBusy(true);
    try {
      await post(`/api/games/${game.slug}/boxes/${ask.id}/stop`);
      say("Asked the box to shut down: it powers off within a minute", "ok");
      setAsk(null);
      qc.invalidateQueries({ queryKey: ["boxes", game.slug] });
    } catch (e: any) { say(e?.message || "Could not ask the box to shut down", "bad"); setAsk(null); } finally { setBusy(false); }
  }
  return (
    <div className="stack">
      {boxes.map((b: any) => {
        const r = b.run;
        const what = r ? <><b>{r.label} #{r.id}</b>{r.game !== game.slug ? <> of <b>{r.game}</b></> : null}</> : null;
        const term = `aws ec2 terminate-instances --instance-ids ${b.id}`;
        if (["shutting-down", "stopping"].includes(b.state))
          return <div key={b.id} className="note small">Box <span className="mono">{b.id}</span> is shutting down.</div>;
        if (!r)
          return (
            <div key={b.id} className="note warn small">
              <div>Box <span className="mono">{b.id}</span> is up and no run of the app owns it (started by hand?). It blocks the next {kind === "deliver" ? "delivery" : "ingest"} box. End it from a terminal with an admin profile:</div>
              <Code text={term} />
            </div>
          );
        if (r.state === "running" || r.state === "planned")
          return <div key={b.id} className="note small">Box <span className="mono">{b.id}</span> is working on {what}. One {kind === "deliver" ? "delivery" : "ingest"} box at a time: the next launch waits for it to end.</div>;
        if (r.stop_requested)
          return <div key={b.id} className="note small">Box <span className="mono">{b.id}</span> ({what}) was asked to shut down at {clock(r.stop_requested)}: it powers off within a minute.</div>;
        return (
          <div key={b.id} className="note warn small">
            <div className="spread">
              <span>Box <span className="mono">{b.id}</span> ({what}) failed{r.ended_at ? ` at ${clock(r.ended_at)}` : ""}. It is kept for a look{r.hold_until ? ` until about ${clock(r.hold_until)}` : ""}, then ends itself; until then it blocks the next {kind === "deliver" ? "delivery" : "ingest"} box.</span>
              {b.stoppable && <button className="btn sm" onClick={() => setAsk(b)}>Shut it down</button>}
            </div>
            {!b.stoppable && <><div>It was launched before the app could shut boxes down. End it from a terminal with an admin profile:</div><Code text={term} /></>}
          </div>
        );
      })}
      {ask && <Confirm title="Shut the box down" confirm="Shut it down" danger busy={busy} onClose={() => setAsk(null)} onConfirm={stop}>
        <p>Box <span className="mono">{ask.id}</span> ({ask.run?.label} #{ask.run?.id}) powers off and is deleted within a minute. Its log stays in the hub.</p>
      </Confirm>}
    </div>
  );
}
