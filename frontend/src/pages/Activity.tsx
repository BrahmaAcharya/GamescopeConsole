import { Fragment, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { get } from "../lib/api";
import { clock, shortArn } from "../lib/format";
import { Shell } from "../components/Shell";
import { Card, Loading, Pill } from "../components/ui";

export function AuditTable({ rows, showGame }: { rows: any[]; showGame?: boolean }) {
  const [open, setOpen] = useState<number | null>(null);
  if (!rows.length) return <p className="muted">Nothing recorded yet.</p>;
  return (
    <div className="table-wrap">
      <table className="t">
        <thead><tr><th>When</th><th>Who</th>{showGame && <th>Game</th>}<th>Action</th><th>Result</th></tr></thead>
        <tbody>{rows.map((r) => (
          <Fragment key={r.id}>
            <tr className="click" onClick={() => setOpen(open === r.id ? null : r.id)}>
              <td className="nowrap tnum small">{clock(r.at, true)}</td>
              <td className="small">{shortArn(r.actor)}</td>
              {showGame && <td className="mono small">{r.game ? <Link to={`/games/${r.game}`} onClick={(e) => e.stopPropagation()}>{r.game}</Link> : "—"}</td>}
              <td><span className="mono small">{r.action}</span>{r.entity ? <span className="muted small"> · {r.entity} {r.entity_id}</span> : null}</td>
              <td>{r.outcome === "ok" ? <Pill state="done">OK</Pill> : <Pill state="failed">Error</Pill>}</td>
            </tr>
            {open === r.id && (
              <tr><td colSpan={showGame ? 5 : 4}>
                {r.error && <div className="note bad small" style={{ marginBottom: 8 }}>{r.error}</div>}
                <div className="log">{JSON.stringify(r.details, null, 2)}</div>
              </td></tr>
            )}
          </Fragment>
        ))}</tbody>
      </table>
    </div>
  );
}

export default function ActivityPage() {
  const [action, setAction] = useState("");
  const q = useQuery({ queryKey: ["audit", action], queryFn: () => get<any[]>(`/api/audit?limit=500${action ? `&action=${encodeURIComponent(action)}` : ""}`), refetchInterval: 30000 });
  return (
    <Shell title={<b>Activity</b>} crumbs={<span>Every action, by everyone</span>}>
      <Card title="Activity log" hint="kept in the database; secrets are never recorded"
        right={<select className="select" style={{ width: 200 }} value={action} onChange={(e) => setAction(e.target.value)}>
          <option value="">Every action</option>{["auth", "game", "source", "marks", "ingest", "calibration", "fleet", "unit", "review", "rerun", "delivery", "environment", "request"].map((a) => <option key={a} value={a}>{a}</option>)}</select>}>
        {q.isLoading ? <Loading /> : <AuditTable rows={q.data || []} showGame />}
      </Card>
    </Shell>
  );
}
