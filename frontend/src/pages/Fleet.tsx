import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../lib/api";
import { ago, clock } from "../lib/format";
import { Shell } from "../components/Shell";
import { Card, Confirm, ErrorNote, Field, Loading, Pill, Stat, useToast } from "../components/ui";
import { DeadLetters } from "../components/DeadLetters";

export default function FleetPage() {
  const q = useQuery({ queryKey: ["fleet"], queryFn: () => get("/api/fleet"), refetchInterval: 20000 });
  const [scale, setScale] = useState<number | "">("");
  const [ask, setAsk] = useState<null | "scale" | "down" | "push">(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const qc = useQueryClient();
  const say = useToast();
  const d = q.data;
  async function act(kind: "scale" | "down" | "push") {
    setBusy(true); setErr(null);
    try {
      if (kind === "scale") await post("/api/fleet/scale", { boxes: Number(scale) });
      if (kind === "down") await post("/api/fleet/down");
      if (kind === "push") { const r = await post("/api/fleet/push-code"); say(`Pushed ${r.files} files (${r.mb} MB) as ${r.key}`, "ok"); }
      else say("Done", "ok");
      setAsk(null);
      qc.invalidateQueries({ queryKey: ["fleet"] });
    } catch (e) { setErr(e); setAsk(null); } finally { setBusy(false); }
  }
  const asg = d?.asg;
  return (
    <Shell title={<b>Fleet</b>} crumbs={<span>{d?.environment ? `${d.environment.name} · ${d.environment.region}` : "AWS"}</span>}>
      <ErrorNote error={q.error || err} />
      {q.isLoading ? <Loading what="Reading the fleet" /> : d && (
        <>
          <Card title="Right now" right={<>
            <button className="btn quiet sm" onClick={() => setAsk("push")}>Push the pipeline code</button>
            {asg?.exists && asg.desired > 0 && <button className="btn quiet sm" onClick={() => setAsk("down")}>Stop the fleet</button>}
          </>}>
            <div className="stats">
              <Stat v={asg?.instances?.length ?? 0} k="boxes" />
              <Stat v={asg?.desired ?? 0} k="asked for" />
              <Stat v={asg?.running_spot ?? 0} k="spot" />
              <Stat v={asg?.running_on_demand ?? 0} k="on-demand" />
              <Stat v={d.queues?.camera?.ready ?? "—"} k="camera units waiting" />
              <Stat v={d.queues?.fuse?.ready ?? "—"} k="fusion units waiting" />
              <Stat v={d.queues?.dlq?.ready ?? "—"} k="dead letters" />
            </div>
            <div className="row small muted">Code on new boxes: <span className="mono">{d.code || "—"}</span> · auto top-up {d.environment.auto_topup ? "on" : "off"} · types {(asg?.types?.length ? asg.types : d.environment.types).join(", ")}</div>
            <div className="row" style={{ alignItems: "flex-end" }}>
              <Field label="Set the fleet to"><input className="input" type="number" min={0} max={d.environment.max_boxes} value={scale} onChange={(e) => setScale(e.target.value === "" ? "" : Number(e.target.value))} style={{ width: 120 }} /></Field>
              <button className="btn ghost" disabled={scale === "" || !asg?.exists} onClick={() => setAsk("scale")}>Apply</button>
              {!asg?.exists && <span className="muted small">Start the fleet from a game's Process tab.</span>}
            </div>
          </Card>
          <DeadLetters />
          <Card title="Boxes" hint={`${asg?.instances?.length ?? 0} in the group`}>
            {asg?.instances?.length ? (
              <div className="table-wrap"><table className="t">
                <thead><tr><th>Box</th><th>Type</th><th>Market</th><th>Zone</th><th>State</th><th>Up since</th></tr></thead>
                <tbody>{asg.instances.map((i: any) => (
                  <tr key={i.id}><td className="mono small">{i.id}</td><td className="mono small">{i.type}</td><td>{i.market === "spot" ? <Pill state="running">Spot</Pill> : <Pill state="idle">On-demand</Pill>}</td>
                    <td className="small">{i.zone}</td><td className="small">{i.lifecycle}</td><td className="small">{i.launched ? `${clock(i.launched, true)} (${ago(i.launched)})` : "—"}</td></tr>
                ))}</tbody></table></div>
            ) : <p className="muted">No boxes running.</p>}
          </Card>
          <Card title="Fleet decisions" hint="every start, scale, stop and top-up">
            {(d.events || []).length ? (
              <table className="t"><tbody>{d.events.map((e: any) => (
                <tr key={e.id}><td className="nowrap small tnum">{clock(e.at, true)}</td><td><Pill state={e.kind === "down" ? "cancelled" : e.kind === "topup" ? "interrupted" : "running"}>{e.kind}</Pill></td>
                  <td className="small">{e.desired != null ? `${e.desired} boxes` : ""}{e.on_demand_base ? ` · ${e.on_demand_base} on-demand` : ""}</td><td className="small muted">{e.reason}</td></tr>
              ))}</tbody></table>
            ) : <p className="muted">None yet.</p>}
          </Card>
        </>
      )}
      {ask === "scale" && <Confirm title={`Set the fleet to ${scale} boxes`} busy={busy} onClose={() => setAsk(null)} onConfirm={() => act("scale")}><p>The group removes the boxes above the new count. Their units go back on the queue and resume from the last checkpoint on another box.</p></Confirm>}
      {ask === "down" && <Confirm title="Stop the fleet" danger confirm="Stop every box" busy={busy} onClose={() => setAsk(null)} onConfirm={() => act("down")}><p>Every fleet box terminates. Running units go back on the queue and resume from their last checkpoint later; S3 keeps every result.</p></Confirm>}
      {ask === "push" && <Confirm title="Push the pipeline code" busy={busy} onClose={() => setAsk(null)} onConfirm={() => act("push")}><p>Packs the CV checkout (tracked files plus uncommitted changes, never ignored files) and points <code>code/CURRENT</code> at it. Boxes started from now on run it; running boxes keep theirs.</p></Confirm>}
    </Shell>
  );
}
