import { ReactNode, useEffect, useRef, useState } from "react";
import { Link, NavLink, useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { post } from "../lib/api";
import { clearCaches } from "../lib/cache";
import { clock } from "../lib/format";
import { useMe } from "../lib/session";
import { ICam, IChevDown, IEye, IFleet, IGames, IGear, IList, Mark } from "./icons";

const NAV = [
  { to: "/", label: "Games", icon: IGames, end: true },
  { to: "/phones", label: "Phones", icon: ICam },
  { to: "/fleet", label: "Fleet", icon: IFleet },
  { to: "/activity", label: "Activity", icon: IList },
];

export function Shell({ title, crumbs, tools, children }: { title: ReactNode; crumbs?: ReactNode; tools?: ReactNode; children: ReactNode }) {
  const me = useMe();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLButtonElement>(null);
  const nav = useNavigate();
  const qc = useQueryClient();
  useEffect(() => {
    const c = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    window.addEventListener("mousedown", c);
    return () => window.removeEventListener("mousedown", c);
  }, []);
  const d = me.data;
  return (
    <div className="app">
      <nav className="rail" aria-label="Main">
        <Link to="/" aria-label="Gamescope Console"><Mark /></Link>
        {NAV.map((n) => (
          <NavLink key={n.to} to={n.to} end={n.end} className={({ isActive }) => (isActive ? "active" : "")} aria-label={n.label}>
            <n.icon /><span className="tip">{n.label}</span>
          </NavLink>
        ))}
        <span className="spacer" />
        <NavLink to="/settings" className={({ isActive }) => (isActive ? "active" : "")} aria-label="Settings"><IGear /><span className="tip">Settings</span></NavLink>
      </nav>
      <div className="main">
        <header className="top">
          <div className="title">
            {crumbs && <div className="crumbs">{crumbs}</div>}
            <h1>{title}</h1>
          </div>
          <div className="tools">
            {tools}
            <button ref={ref} className="who" onClick={() => setOpen((x) => !x)} aria-haspopup="menu" aria-expanded={open}>
              {d?.signed_in ? d.name : "Operator"} <IChevDown />
              {open && d?.signed_in && (
                <div className="menu" role="menu" onClick={(e) => e.stopPropagation()}>
                  <div className="mh">Signed in as <b>{d.name}</b><br />{d.mode === "sso" ? "IAM Identity Center" : d.mode === "mfa_role" ? "IAM user + MFA" : "AWS profile (long-lived keys)"} · account {d.account}<br />Session ends {clock(d.expires_at, true)}</div>
                  <Link className="mi" to="/settings" onClick={() => setOpen(false)}>Settings</Link>
                  <Link className="mi" to="/activity" onClick={() => setOpen(false)}>Activity log</Link>
                  <button className="mi" onClick={async () => { await post("/api/auth/sign-out"); qc.clear(); clearCaches(); nav("/signin"); }}>Sign out</button>
                </div>
              )}
            </button>
          </div>
        </header>
        {d?.signed_in && d.mode === "dev" && (
          <div className="banner"><b>Development preview.</b> No AWS credentials in this session: the screens show what the database holds; every AWS action fails.</div>
        )}
        {d?.signed_in && d.mode === "profile" && (
          <div className="banner"><b>Long-lived keys.</b> This session signed in with an AWS profile. Turn on IAM Identity Center and switch the environment to it (Settings).</div>
        )}
        <div className="content">{children}</div>
      </div>
    </div>
  );
}

export { IEye };
