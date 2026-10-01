// Line icons, 24x24, stroke = currentColor (the rail and buttons set the colour).
type P = { className?: string };
const S = (d: React.ReactNode) => (p: P) => (
  <svg viewBox="0 0 24 24" className={p.className} aria-hidden="true">{d}</svg>
);

export const Mark = () => (
  <svg className="mark" viewBox="0 0 34 34" aria-hidden="true">
    <circle cx="17" cy="17" r="15" fill="none" stroke="var(--accent)" strokeWidth="1.5" />
    <path d="M17 2 V32" stroke="var(--accent)" strokeWidth="1.5" />
    <circle cx="17" cy="17" r="5.5" fill="none" stroke="var(--accent)" strokeWidth="1.5" />
    <circle cx="17" cy="17" r="1.6" fill="var(--accent)" />
  </svg>
);
export const IGames = S(<><rect x="3" y="5" width="18" height="14" rx="1" /><path d="M12 5v14" /><circle cx="12" cy="12" r="2.6" /><path d="M3 9.5h2.5v5H3M21 9.5h-2.5v5H21" /></>);
export const IFleet = S(<><rect x="4" y="4" width="16" height="5" rx="1" /><rect x="4" y="11" width="16" height="5" rx="1" /><path d="M7 6.5h.01M7 13.5h.01M8 20h8" /></>);
export const IEye = S(<><path d="M2.5 12s3.5-6.5 9.5-6.5 9.5 6.5 9.5 6.5-3.5 6.5-9.5 6.5S2.5 12 2.5 12z" /><circle cx="12" cy="12" r="3" /></>);
export const ICam = S(<><path d="M4 8h3l1.5-2h7L17 8h3v11H4z" /><circle cx="12" cy="13" r="3.5" /></>);
export const IUp = S(<><path d="M12 15V4M7.5 8.5 12 4l4.5 4.5" /><path d="M4 14v5h16v-5" /></>);
export const IGear = S(<><circle cx="12" cy="12" r="3" /><path d="M12 2.8v2.4M12 18.8v2.4M2.8 12h2.4M18.8 12h2.4M5.5 5.5l1.7 1.7M16.8 16.8l1.7 1.7M5.5 18.5l1.7-1.7M16.8 7.2l1.7-1.7" /></>);
export const IList = S(<><path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01" /></>);
export const ICheck = S(<path d="m5 12.5 4.5 4.5L19 7.5" />);
export const ICheckSm = () => <svg viewBox="0 0 12 12"><path d="m2.5 6.2 2.3 2.3 4.7-4.9" /></svg>;
export const IBang = () => <svg viewBox="0 0 12 12"><path d="M6 3v3.6M6 8.8v.01" /></svg>;
export const IX = () => <svg viewBox="0 0 12 12"><path d="m3.5 3.5 5 5M8.5 3.5l-5 5" /></svg>;
export const IPlus = S(<path d="M12 5v14M5 12h14" />);
export const IRefresh = S(<><path d="M20 11a8 8 0 0 0-14.3-4.9L4 8" /><path d="M4 4v4h4" /><path d="M4 13a8 8 0 0 0 14.3 4.9L20 16" /><path d="M20 20v-4h-4" /></>);
export const ICopy = S(<><rect x="8" y="8" width="12" height="12" rx="1.5" /><path d="M16 8V5.5A1.5 1.5 0 0 0 14.5 4h-9A1.5 1.5 0 0 0 4 5.5v9A1.5 1.5 0 0 0 5.5 16H8" /></>);
export const IPlay = S(<path d="M7 5v14l11-7z" />);
export const IStop = S(<rect x="6" y="6" width="12" height="12" rx="1" />);
export const IDown = S(<><path d="M12 4v11M7.5 10.5 12 15l4.5-4.5" /><path d="M4 18v2h16v-2" /></>);
export const IFolder = S(<path d="M3.5 7.5a1.5 1.5 0 0 1 1.5-1.5h4l2 2h8a1.5 1.5 0 0 1 1.5 1.5v8A1.5 1.5 0 0 1 19 19H5a1.5 1.5 0 0 1-1.5-1.5z" />);
export const ISearch = S(<><circle cx="11" cy="11" r="6.5" /><path d="m16 16 4.5 4.5" /></>);
export const IBell = S(<><path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z" /><path d="M10 20.5a2 2 0 0 0 4 0" /></>);
export const IReplay = S(<><path d="M4 12a8 8 0 1 0 2.3-5.7" /><path d="M4 4v4h4" /><path d="M10 9.5v5l4-2.5z" /></>);
export const IClock = S(<><circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" /></>);
export const IShield = S(<><path d="M12 3.5 5 6v5.5c0 4.2 3 7.7 7 9 4-1.3 7-4.8 7-9V6z" /><path d="m9 12 2.2 2.2L15.5 10" /></>);
export const IDrive = S(<><path d="M8.5 4h7l5 8.5-3.5 6h-10L3.5 12.5z" /><path d="m8.5 4 5 8.5h7M3.5 12.5h10L10 18.5" /></>);
export const IBucket = S(<><ellipse cx="12" cy="6" rx="8" ry="2.5" /><path d="M4 6l1.8 12.3c.2 1.3 2.9 2.2 6.2 2.2s6-.9 6.2-2.2L20 6" /></>);
export const IChevron = S(<path d="m9 6 6 6-6 6" />);
export const IChevDown = () => <svg viewBox="0 0 12 12"><path d="m3 4.5 3 3 3-3" /></svg>;
