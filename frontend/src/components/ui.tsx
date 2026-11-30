import { createContext, ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { STATE_PILL, STATE_WORD } from "../lib/format";
import { IBang, ICheckSm, ICopy, IX } from "./icons";

// ── toasts ──────────────────────────────────────────────────────────────────
type Toast = { id: number; text: string; kind?: "ok" | "bad" };
const ToastCtx = createContext<(text: string, kind?: "ok" | "bad") => void>(() => {});
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const n = useRef(0);
  const say = useCallback((text: string, kind?: "ok" | "bad") => {
    const id = ++n.current;
    setItems((x) => [...x, { id, text, kind }]);
    setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), kind === "bad" ? 7000 : 3200);
  }, []);
  return (
    <ToastCtx.Provider value={say}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {items.map((t) => <div key={t.id} className={`toast ${t.kind ?? ""}`}>{t.text}</div>)}
      </div>
    </ToastCtx.Provider>
  );
}
export const useToast = () => useContext(ToastCtx);

// ── small pieces ────────────────────────────────────────────────────────────
export function Pill({ state, children }: { state: string; children?: ReactNode }) {
  return <span className={`pill ${STATE_PILL[state] ?? "idle"}`}>{children ?? STATE_WORD[state] ?? state}</span>;
}
export function Dot({ state }: { state: string }) {
  const k = { done: "ok", running: "run", failed: "bad", interrupted: "warn", lost: "bad", warn: "warn", ok: "ok" }[state] ?? "idle";
  return <span className={`dot ${k}`} />;
}
export function Card({ title, hint, right, children, className = "", id }: { title?: ReactNode; hint?: ReactNode; right?: ReactNode; children: ReactNode; className?: string; id?: string }) {
  return (
    <section className={`card ${className}`} id={id}>
      {(title || right) && (
        <div className="card-head">
          {title && <h2>{title}</h2>}
          {hint && <span className="hint">{hint}</span>}
          {right && <div className="right">{right}</div>}
        </div>
      )}
      {children}
    </section>
  );
}
export function Field({ label, help, error, children, full }: { label: ReactNode; help?: ReactNode; error?: string | null; children: ReactNode; full?: boolean }) {
  return (
    <div className={`field ${full ? "full" : ""}`}>
      <label>{label}</label>
      {children}
      {error ? <span className="err">{error}</span> : help ? <span className="help">{help}</span> : null}
    </div>
  );
}
export function Spinner() { return <span className="spin" aria-label="loading" />; }
export function Loading({ what = "Loading" }: { what?: string }) {
  return <div className="row muted" style={{ padding: 20 }}><Spinner /> {what}…</div>;
}
export function Empty({ title, children, icon }: { title: string; children?: ReactNode; icon?: ReactNode }) {
  return <div className="empty">{icon}<b>{title}</b>{children}</div>;
}
export function ErrorNote({ error }: { error: any }) {
  if (!error) return null;
  return <div className="note bad">{String(error?.message ?? error)}</div>;
}
export function Stat({ v, k, small }: { v: ReactNode; k: ReactNode; small?: ReactNode }) {
  return <div className="stat"><div className="v">{v}{small && <small>{small}</small>}</div><div className="k">{k}</div></div>;
}

export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const say = useToast();
  return (
    <button className="btn quiet sm" type="button" onClick={() => {
      navigator.clipboard?.writeText(text).then(() => say("Copied"), () => say("Copy blocked by the browser -- select the text instead", "bad"));
    }}><ICopy />{label}</button>
  );
}
export function Code({ text, wrap }: { text: string; wrap?: boolean }) {
  return <div className={`code ${wrap ? "wrap" : ""}`}><span className="copy"><CopyButton text={text} /></span>{text}</div>;
}

export function Modal({ title, onClose, children, footer, wide }: { title: ReactNode; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  return (
    <div className="scrim" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`modal ${wide ? "wide" : ""}`} role="dialog" aria-modal="true">
        <div className="mhd"><h3>{title}</h3></div>
        <div className="mbd">{children}</div>
        {footer && <div className="mft">{footer}</div>}
      </div>
    </div>
  );
}

export function Drawer({ title, sub, onClose, children }: { title: ReactNode; sub?: ReactNode; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  return (
    <>
      {/* the drawer's own scrim sits BELOW the drawer (.drawer z 40): the shared .scrim is z 50 for modals, and on
          top of the drawer it dimmed the panel and swallowed every click (nextgame-1, the Process window drawer) */}
      <div className="scrim" style={{ background: "rgba(15,28,38,.18)", zIndex: 39 }} onMouseDown={onClose} />
      <aside className="drawer" role="dialog" aria-modal="true">
        <div className="dhd">
          <div className="grow"><h3 style={{ fontSize: 18, fontWeight: 400 }}>{title}</h3>{sub && <div className="muted small">{sub}</div>}</div>
          <button className="icon-btn" onClick={onClose} aria-label="Close"><svg viewBox="0 0 24 24"><path d="m6 6 12 12M18 6 6 18" /></svg></button>
        </div>
        <div className="dbd">{children}</div>
      </aside>
    </>
  );
}

export function Checklist({ items, onFix, fixing }: { items: any[]; onFix?: (key: string) => void; fixing?: string | null }) {
  return (
    <div className="checklist">
      {items.map((i) => (
        <div key={i.key} className={`ci ${i.state}`}>
          <span className="ic">{i.state === "ok" ? <ICheckSm /> : i.state === "warn" ? <IBang /> : <IX />}</span>
          <div className="grow"><div className="lb">{i.label}</div>{i.detail && <div className="dt">{i.detail}</div>}
            {i.command && <div className="dt">Fix: <code>{i.command}</code></div>}</div>
          {i.fix && onFix ? <button className="btn ghost sm" disabled={fixing === i.key} onClick={() => onFix(i.key)}>{fixing === i.key ? "Fixing…" : "Fix"}</button> : <span />}
        </div>
      ))}
    </div>
  );
}

export function Confirm({ title, children, confirm = "Confirm", danger, onConfirm, onClose, busy }: { title: string; children: ReactNode; confirm?: string; danger?: boolean; onConfirm: () => void; onClose: () => void; busy?: boolean }) {
  return (
    <Modal title={title} onClose={onClose} footer={<>
      <button className="btn quiet" onClick={onClose}>Cancel</button>
      <button className={`btn ${danger ? "danger" : ""}`} onClick={onConfirm} disabled={busy}>{busy ? "Working…" : confirm}</button>
    </>}>{children}</Modal>
  );
}
