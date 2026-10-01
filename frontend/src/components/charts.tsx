import { useMemo, useRef, useState } from "react";
import { hm, mins } from "../lib/format";

const NS = { W: 760, H: 230, L: 34, R: 12, T: 14, B: 26 };

function niceMax(v: number) {
  if (v <= 5) return 5;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p;
  return 10 * p;
}

/** Units running over time (camera pale area, fusion solid), from each unit's start / end. */
export function UnitsChart({ units }: { units: any[] }) {
  const data = useMemo(() => {
    const us = units.filter((u) => u?.started_at);
    if (!us.length) return null;
    const t0 = Math.min(...us.map((u) => +new Date(u.started_at)));
    const now = Date.now();
    const t1 = Math.max(...us.map((u) => (u.ended_at ? +new Date(u.ended_at) : now)));
    const span = Math.max(1, (t1 - t0) / 60000);
    const step = span > 240 ? 5 : span > 60 ? 2 : 1;
    const pts: [number, number, number][] = [];
    for (let m = 0; m <= span + 0.001; m += step) {
      const t = t0 + m * 60000;
      let c = 0, f = 0;
      for (const u of us) {
        const a = +new Date(u.started_at), b = u.ended_at ? +new Date(u.ended_at) : now;
        if (a <= t && t < b) (u.kind === "camera" ? c++ : f++);
      }
      pts.push([m, c, f]);
    }
    return { pts, span, t0 };
  }, [units]);
  const [hover, setHover] = useState<number | null>(null);
  const ref = useRef<SVGSVGElement>(null);
  if (!data) return <div className="muted small">No unit has started yet.</div>;
  const { W, H, L, R, T, B } = NS;
  const ymax = niceMax(Math.max(...data.pts.map((p) => Math.max(p[1], p[2])), 1));
  const xs = (m: number) => L + (m / data.span) * (W - L - R);
  const ys = (v: number) => T + (1 - v / ymax) * (H - T - B);
  const path = (k: 1 | 2, close: boolean) => {
    let d = `M${xs(data.pts[0][0])} ${ys(data.pts[0][k])}`;
    for (const p of data.pts.slice(1)) d += ` H${xs(p[0]).toFixed(1)} V${ys(p[k]).toFixed(1)}`;
    d += ` H${xs(data.span).toFixed(1)}`;
    return close ? d + ` V${ys(0)} H${xs(0)} Z` : d;
  };
  const ticks = [0, ymax / 2, ymax];
  const xt = Array.from({ length: 5 }, (_, i) => (data.span * i) / 4);
  const hp = hover != null ? data.pts[hover] : null;
  return (
    <div className="chart">
      <div className="legend" style={{ marginBottom: 6 }}><span style={{ ["--c" as any]: "var(--accent-soft)", ["--b" as any]: "var(--accent)" }}>Camera units</span><span style={{ ["--c" as any]: "var(--accent)" }}>Fusion units</span></div>
      <svg ref={ref} viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Units running over time"
        onPointerMove={(e) => {
          const r = ref.current!.getBoundingClientRect();
          const x = ((e.clientX - r.left) / r.width) * W;
          const m = ((x - L) / (W - L - R)) * data.span;
          let best = 0;
          data.pts.forEach((p, i) => { if (Math.abs(p[0] - m) < Math.abs(data.pts[best][0] - m)) best = i; });
          setHover(best);
        }} onPointerLeave={() => setHover(null)}>
        <g className="axis">
          {ticks.map((v) => <g key={v}><line className="grid-line" x1={L} x2={W - R} y1={ys(v)} y2={ys(v)} /><text x={L - 8} y={ys(v) + 4} textAnchor="end">{Math.round(v)}</text></g>)}
          {xt.map((m) => <text key={m} x={xs(m)} y={H - 6} textAnchor="middle">{hm(m)}</text>)}
        </g>
        <path d={path(1, true)} fill="var(--accent-soft)" />
        <path d={path(1, false)} fill="none" stroke="var(--accent)" strokeWidth={1.4} />
        <path d={path(2, true)} fill="var(--accent)" fillOpacity={0.88} />
        <path d={path(2, false)} fill="none" stroke="var(--accent-deep)" strokeWidth={1.4} />
        {hp && <line x1={xs(hp[0])} x2={xs(hp[0])} y1={T} y2={ys(0)} stroke="var(--accent-deep)" strokeDasharray="3 3" />}
      </svg>
      {hp && (
        <div className="tip" style={{ left: `${(xs(hp[0]) / W) * 100}%`, top: 10 }}>
          <div>{hm(hp[0])} into the run</div>
          <div>Camera units <b className="tnum">{hp[1]}</b> · Fusion units <b className="tnum">{hp[2]}</b></div>
        </div>
      )}
    </div>
  );
}

export function BarList({ rows, max, fmt = (v: number) => String(v) }: { rows: [string, number][]; max?: number; fmt?: (v: number) => string }) {
  const m = max ?? Math.max(...rows.map((r) => r[1]), 1);
  return (
    <div className="barlist">
      {rows.map(([n, v]) => (
        <div key={n} style={{ display: "contents" }}>
          <span className="n">{n}</span>
          <span className="b"><i style={{ width: `${(100 * v) / m}%` }} /></span>
          <span className="h">{fmt(v)}</span>
        </div>
      ))}
    </div>
  );
}

/** Finish time against the number of boxes (the suggestion's curve). */
export function BoxesCurve({ curve, pick, target }: { curve: any[]; pick?: number; target?: number }) {
  const pts = curve.filter((c) => c.finish_min != null);
  if (pts.length < 2) return null;
  const { W, H, L, R, T, B } = { ...NS, H: 200 };
  const xmax = Math.max(...pts.map((p) => p.boxes));
  const ymax = niceMax(Math.max(...pts.map((p) => p.finish_min), target || 0));
  const xs = (b: number) => L + (b / xmax) * (W - L - R);
  const ys = (v: number) => T + (1 - v / ymax) * (H - T - B);
  const d = pts.map((p, i) => `${i ? "L" : "M"}${xs(p.boxes).toFixed(1)} ${ys(p.finish_min).toFixed(1)}`).join(" ");
  return (
    <div className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Finish time against boxes">
        <g className="axis">
          {[0, ymax / 2, ymax].map((v) => <g key={v}><line className="grid-line" x1={L} x2={W - R} y1={ys(v)} y2={ys(v)} /><text x={L - 8} y={ys(v) + 4} textAnchor="end">{hm(v)}</text></g>)}
          {pts.map((p) => <text key={p.boxes} x={xs(p.boxes)} y={H - 6} textAnchor="middle">{p.boxes}</text>)}
        </g>
        {target ? <line x1={L} x2={W - R} y1={ys(target)} y2={ys(target)} stroke="var(--warn)" strokeDasharray="4 4" /> : null}
        <path d={d} fill="none" stroke="var(--accent)" strokeWidth={2} />
        {pts.map((p) => <circle key={p.boxes} cx={xs(p.boxes)} cy={ys(p.finish_min)} r={p.boxes === pick ? 5 : 3}
          fill={p.boxes === pick ? "var(--accent-deep)" : "var(--surface)"} stroke="var(--accent)" strokeWidth={1.6}><title>{`${p.boxes} boxes: ${mins(p.finish_min)}`}</title></circle>)}
      </svg>
      <div className="muted small">Boxes (across) against the time to finish (up){target ? "; the dashed line is your target" : ""}.</div>
    </div>
  );
}
