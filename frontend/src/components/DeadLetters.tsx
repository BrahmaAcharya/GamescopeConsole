import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "../lib/api";
import { clock } from "../lib/format";
import { Card, Pill, useToast } from "./ui";

// The units the queues gave up on (eve2s2-33). Shown only when there are some; `match` narrows it to one game.
export function DeadLetters({ match }: { match?: string }) {
  const q = useQuery({ queryKey: ["dead-letters"], queryFn: () => get("/api/fleet/dead-letters"), refetchInterval: 60000 });
  const [busy, setBusy] = useState<string | null>(null);
  const say = useToast();
  const qc = useQueryClient();
  const all: any[] = q.data?.letters || [];
  const rows = match ? all.filter((r) => r.match === match) : all;
  if (q.data?.error && !match) return <Card title="Dead letters"><div className="note warn small">{q.data.error}</div></Card>;
  if (!rows.length) return null;
  async function act(r: any, what: "resend" | "discard") {
    setBusy(r.id);
    try {
      await post(`/api/fleet/dead-letters/${r.id}/${what}`);
      say(what === "resend" ? "Back on the queue" : "Discarded", "ok");
      qc.invalidateQueries({ queryKey: ["dead-letters"] });
    } catch (e: any) { say(e.message, "bad"); } finally { setBusy(null); }
  }
  return (
    <Card title="Dead letters" hint="units the queues gave up on after 3 tries: nothing runs them until they are sent back">
      <table className="t"><tbody>{rows.map((r) => (
        <tr key={r.id}>
          <td className="mono small">{r.uid || "not a unit"}{!match && r.match ? ` · ${r.match}` : ""}</td>
          <td className="small nowrap tnum">{r.sent_at ? clock(r.sent_at, true) : "—"}</td>
          <td>{r.done ? <Pill state="done">Unit finished since</Pill> : <Pill state="failed">Not run</Pill>}</td>
          <td className="nowrap" style={{ textAlign: "right" }}>
            {r.uid && !r.done && <button className="btn sm" disabled={busy === r.id} onClick={() => act(r, "resend")}>Send back</button>}{" "}
            <button className="btn quiet sm" disabled={busy === r.id} onClick={() => act(r, "discard")}>Discard</button>
          </td>
        </tr>
      ))}</tbody></table>
    </Card>
  );
}
