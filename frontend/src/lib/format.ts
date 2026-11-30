// Time and number formatting. The operator works from India: times show in the browser's own zone, and durations
// are given as durations -- never "tonight" or "tomorrow morning".

export function mins(m: number | null | undefined): string {
  if (m === null || m === undefined || !isFinite(m)) return "—";
  if (m < 1) return `${Math.max(1, Math.round(m * 60))} s`;
  if (m < 60) return `${m < 10 ? m.toFixed(1) : Math.round(m)} min`;
  const h = Math.floor(m / 60);
  const r = Math.round(m - h * 60);
  return r === 60 ? `${h + 1} h` : `${h} h ${String(r).padStart(2, "0")} m`;
}

export function hm(m: number | null | undefined): string {
  if (m === null || m === undefined || !isFinite(m)) return "—";
  const h = Math.floor(m / 60);
  const r = Math.round(m - h * 60);
  return `${h}:${String(r).padStart(2, "0")}`;
}

export function clock(iso?: string | null, withDate = false): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return "—";
  const opts: Intl.DateTimeFormatOptions = { hour: "2-digit", minute: "2-digit" };
  if (withDate) Object.assign(opts, { day: "numeric", month: "short" });
  return d.toLocaleString(undefined, opts);
}

export function dateLong(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

export function ago(iso?: string | null): string {
  if (!iso) return "—";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

export function untilMin(iso?: string | null): number | null {
  if (!iso) return null;
  return (new Date(iso).getTime() - Date.now()) / 60000;
}

export function bytes(n: number | null | undefined): string {
  if (!n && n !== 0) return "—";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let v = n;
  while (v >= 1000 && i < u.length - 1) {
    v /= 1000;
    i++;
  }
  return `${v < 10 && i ? v.toFixed(1) : Math.round(v)} ${u[i]}`;
}

export function money(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  return `$${n < 10 ? n.toFixed(2) : Math.round(n).toLocaleString()}`;
}

export function shortArn(arn?: string | null): string {
  if (!arn) return "—";
  return arn.split("/").slice(-1)[0];
}

export const STATE_PILL: Record<string, string> = {
  done: "ok", running: "run", planned: "idle", queued: "idle", waiting: "idle", failed: "bad", interrupted: "warn", lost: "bad",
  cancelled: "idle", ready: "ok", uploading: "run", unconfirmed: "warn", partial: "warn", confirmed: "ok", pending: "idle",
  unknown: "idle", sample_running: "run", sample_ready: "run", uploaded: "warn", new: "idle",
  pass: "ok", look: "warn", fail: "bad", info: "idle", ok: "ok", no_go: "bad",
};

export const STATE_WORD: Record<string, string> = {
  done: "Done", running: "Running", planned: "Planned", queued: "Queued", waiting: "Waiting", failed: "Failed",
  interrupted: "Interrupted", lost: "Lost", cancelled: "Cancelled", ready: "Ready", uploading: "Uploading", unconfirmed: "Unconfirmed",
  partial: "Partial", confirmed: "Confirmed", pending: "Pending", unknown: "Unknown", sample_running: "Cutting sample",
  sample_ready: "Sample ready", uploaded: "Checking", new: "Not started",
  pass: "Pass", look: "Look", fail: "Fail", info: "Info", ok: "OK", no_go: "No-go",
};
