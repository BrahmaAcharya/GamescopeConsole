"""THE PLAYER DOSSIER (eve-10, 13 Oct 2026; user: "until the app team is ready, can we have a combined PDF dossier for
all the players (white team). Make it professional ... I should be able to download from the console itself").

One A4 PDF per run, from the same data as the Players tab (services/players.py: each part's newest data zip):
  1. the cover -- the match, the score (per half), the date, the contents;
  2. the squad overview -- every identified player in one table with the team's totals, the team's leaders, the
     distance and time-on-the-ball charts;
  3. one page per player -- the headline numbers, the heatmap on the pitch (the halves summed, the attacking direction
     when it held all match), distance by speed, the halves side by side, the pass partners, the key moments;
  4. how to read the numbers.
Drawn with reportlab (vector: tables, the pitch and the heatmap cells are shapes). Pure apart from the reads the Players
tab already makes; nothing is written anywhere."""
from __future__ import annotations

import datetime as dt
import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle

from .. import models
from . import players as pl

INK, INK2, MUTED, FAINT = (colors.HexColor(h) for h in ("#16212B", "#3A4A57", "#6B7C8A", "#B9C4CD"))
LINE, SOFT, ACCENT, ACCENT_DEEP = (colors.HexColor(h) for h in ("#DDE3E8", "#F3F6F8", "#14A5E1", "#0B7FB0"))
WASH, PITCH, PITCH_LINE = (colors.HexColor(h) for h in ("#E8F6FC", "#EEF5F0", "#C2D1C7"))
PW, PH = A4
M = 40                                   # page margin (pt)
CW = PW - 2 * M                          # content width
FONT, BOLD = "Helvetica", "Helvetica-Bold"


# ── small formatters ────────────────────────────────────────────────────────────────────────────

def km(m) -> str:
    return f"{(m or 0) / 1000:.2f}"


def mmss(s) -> str:
    t = int(round(s or 0))
    return f"{t // 60}:{t % 60:02d}"


def minutes(s) -> int:
    return int(round((s or 0) / 60))


def _ink_on(hexcol: str):
    try:
        c = colors.HexColor(hexcol)
    except (ValueError, TypeError):
        return colors.white
    return INK if (0.299 * c.red + 0.587 * c.green + 0.114 * c.blue) > 0.6 else colors.white


def _colour(hexcol: str, default=ACCENT):
    try:
        return colors.HexColor(hexcol)
    except (ValueError, TypeError, AttributeError):
        return default


def _safe(text: str) -> str:
    """The standard fonts are WinAnsi (cp1252): anything else becomes a close ASCII form (never a crash on a name)."""
    import unicodedata
    out = []
    for ch in str(text or ""):
        try:
            ch.encode("cp1252")
            out.append(ch)
        except UnicodeEncodeError:
            out.append(unicodedata.normalize("NFKD", ch).encode("ascii", "ignore").decode() or "?")
    return "".join(out)


def long_date(d) -> str:
    return f"{d:%A} {d.day} {d:%B %Y}"


def short_date(d) -> str:
    return f"{d.day} {d:%B %Y}"


def segments(path: dict, fps: float, gap_s: float = 2.0, jump_m: float = 8.0) -> list:
    """The 1 Hz path split where the player was not tracked (a frame gap) or jumped -- never a line across the pitch."""
    xs, ys, fs = path.get("x") or [], path.get("y") or [], path.get("f") or []
    out, cur = [], []
    for k, (x, y) in enumerate(zip(xs, ys)):
        if cur:
            px, py = cur[-1]
            gap = (fs[k] - fs[k - 1]) / fps if len(fs) == len(xs) and k else 0
            if gap > gap_s or ((x - px) ** 2 + (y - py) ** 2) ** 0.5 > jump_m:
                out.append(cur)
                cur = []
        cur.append((x, y))
    if cur:
        out.append(cur)
    return [s for s in out if len(s) > 1]


def pitch_point(x0, y0, w, L, W, px, py) -> tuple:
    """A pitch point (px across, -W/2..W/2; py along, 0..L) on the page: the length left to right, and +x DOWN the
    page -- the view from above (the Players tab's own drawing). PDF y grows upwards, so +x is the box's bottom.
    (eve-10, user-caught: drawn +x up, the dossier was the mirror image -- a left wing-back on the right.)"""
    s = w / L
    return x0 + py * s, y0 + (W / 2 - px) * s


def player_title(p: dict) -> str:
    return _safe(p.get("name") or f"Player #{p['number']}")


# ── the data ────────────────────────────────────────────────────────────────────────────────────

def gather(s, game: models.Game, store, plans: list) -> dict:
    """Everything the dossier prints, from the Players tab's own reads."""
    from . import runs
    v = pl.view(s, game, store, plans)
    parts = pl._parts(s, game, store, plans)
    home = runs.home(s, game)
    sheet = pl._sheet(s, game)
    tnames = pl.sheet_team_names(sheet)
    roles = {slot: (tm or {}).get("role") for slot, tm in ((sheet or {}).get("teams") or {}).items()}
    halves = []
    for p in parts:
        em = p.get("events_meta") or {}
        a, b = em.get("score_start") or {}, em.get("score_end") or {}
        if b:
            halves.append({"label": p["label"], "score": {t: int(b.get(t, 0)) - int(a.get(t, 0)) for t in ("blue", "yellow")},
                           "attack": em.get("attack") or {}})
    last = next((p.get("events_meta", {}).get("score_end") for p in reversed(parts)
                 if (p.get("events_meta") or {}).get("score_end")), None)
    home_slot = next((s_ for s_, r in roles.items() if r == "home"), "blue")
    away_slot = "yellow" if home_slot == "blue" else "blue"
    team = {"blue": tnames.get("blue") or home.home_team or "Blue", "yellow": tnames.get("yellow") or home.away_team or "Yellow"}
    rows = sorted(v["players"], key=lambda r: (r["team"] != home_slot, r["number"]))
    details = {(r["team"], r["number"]): pl.detail(s, game, store, plans, r["team"], r["number"]) for r in rows}
    teams_shown = sorted({r["team"] for r in rows}, key=lambda t: (t != home_slot, t))
    return {"title": _safe(home.name or game.name or game.slug), "date": home.played_on, "venue": _safe(home.venue or ""),
            "team": team, "home": home_slot, "away": away_slot, "score": last, "halves": halves,
            "parts": [{"label": p["label"], "zip": p.get("name")} for p in parts], "players": rows,
            "details": details, "teams_shown": teams_shown, "colour": {t: (v["teams"].get(t) or {}).get("colour", "")
                                                                      for t in ("blue", "yellow")}}


# ── drawing helpers ─────────────────────────────────────────────────────────────────────────────

class Doc:
    def __init__(self, data: dict, total: int):
        self.d, self.total, self.page = data, total, 0
        self.buf = io.BytesIO()
        self.c = canvas.Canvas(self.buf, pagesize=A4, pageCompression=1)
        self.c.setTitle(f"Player dossier - {data['title']}")
        self.c.setAuthor("Gamescope")
        self.c.setSubject("Player dossier")

    # page furniture
    def start(self, section: str):
        self.page += 1
        c = self.c
        c.setFillColor(ACCENT)
        c.rect(0, PH - 5, PW, 5, stroke=0, fill=1)
        if self.page > 1:
            c.setFillColor(MUTED)
            c.setFont(BOLD, 7.5)
            c.drawString(M, PH - 26, "PLAYER DOSSIER")
            c.setFont(FONT, 7.5)
            c.drawString(M + c.stringWidth("PLAYER DOSSIER  ", BOLD, 7.5), PH - 26, f"{self.d['title']}  ·  {section}")
            if self.d["date"]:
                c.drawRightString(PW - M, PH - 26, short_date(self.d["date"]))
            c.setStrokeColor(LINE)
            c.setLineWidth(0.6)
            c.line(M, PH - 32, PW - M, PH - 32)
        c.setStrokeColor(LINE)
        c.setLineWidth(0.6)
        c.line(M, 34, PW - M, 34)
        c.setFillColor(MUTED)
        c.setFont(FONT, 7)
        c.drawString(M, 22, "Gamescope")
        zips = " · ".join(p["zip"] for p in self.d["parts"] if p.get("zip"))
        c.drawCentredString(PW / 2, 22, _safe(f"data {zips}") if zips else "")
        c.drawRightString(PW - M, 22, f"page {self.page} of {self.total}")

    def end(self):
        self.c.showPage()

    def label(self, x, y, text):
        c = self.c
        c.setFillColor(MUTED)
        c.setFont(BOLD, 7.5)
        c.drawString(x, y, text.upper())

    def shirt(self, x, y, r, number, hexcol):
        c = self.c
        c.setFillColor(_colour(hexcol, ACCENT))
        c.setStrokeColor(INK2)
        c.setLineWidth(1)
        c.circle(x, y, r, stroke=1, fill=1)
        c.setFillColor(_ink_on(hexcol))
        c.setFont(BOLD, r * 0.95)
        c.drawCentredString(x, y - r * 0.34, str(number))

    def tile(self, x, y, w, h, value, unit, label):
        c = self.c
        c.setFillColor(SOFT)
        c.setStrokeColor(LINE)
        c.setLineWidth(0.5)
        c.roundRect(x, y, w, h, 4, stroke=1, fill=1)
        c.setFillColor(INK)
        c.setFont(FONT, 17)
        c.drawString(x + 9, y + h - 24, str(value))
        if unit:
            c.setFillColor(MUTED)
            c.setFont(FONT, 8)
            c.drawString(x + 11 + c.stringWidth(str(value), FONT, 17), y + h - 24, unit)
        c.setFillColor(MUTED)
        c.setFont(FONT, 7)
        c.drawString(x + 9, y + 8, _safe(label).upper())

    def bars(self, x, y, w, rows, fmt=str, label_w=118, row_h=13, colour=ACCENT, vmax=None):
        """rows = [(label, value)] drawn top-down from y; returns the y below the last row."""
        c = self.c
        top = vmax if vmax is not None else max([v for _, v in rows] + [1e-9])
        track = w - label_w - 46
        for i, (lab, v) in enumerate(rows):
            yy = y - (i + 1) * row_h
            c.setFillColor(INK2)
            c.setFont(FONT, 7.5)
            c.drawString(x, yy + 3, _safe(lab))
            c.setFillColor(LINE)
            c.roundRect(x + label_w, yy + 3.5, track, 4, 2, stroke=0, fill=1)
            c.setFillColor(colour)
            c.roundRect(x + label_w, yy + 3.5, max(2, track * (v / top if top else 0)), 4, 2, stroke=0, fill=1)
            c.setFillColor(INK)
            c.drawRightString(x + w, yy + 3, fmt(v))
        return y - len(rows) * row_h

    def table(self, x, y_top, data, col_w, align_right_from=2, bold_last=False, font=7.6):
        t = Table(data, colWidths=col_w, rowHeights=None)
        st = [("FONT", (0, 0), (-1, 0), BOLD, 6.6), ("TEXTCOLOR", (0, 0), (-1, 0), MUTED),
              ("FONT", (0, 1), (-1, -1), FONT, font), ("TEXTCOLOR", (0, 1), (-1, -1), INK),
              ("ALIGN", (align_right_from, 0), (-1, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
              ("LINEBELOW", (0, 0), (-1, 0), 0.6, LINE), ("TOPPADDING", (0, 0), (-1, -1), 3.2),
              ("BOTTOMPADDING", (0, 0), (-1, -1), 3.2), ("LEFTPADDING", (0, 0), (-1, -1), 4),
              ("RIGHTPADDING", (0, 0), (-1, -1), 4)]
        for i in range(1, len(data)):
            if i % 2 == 0:
                st.append(("BACKGROUND", (0, i), (-1, i), SOFT))
        if bold_last:
            st += [("FONT", (0, -1), (-1, -1), BOLD, font), ("LINEABOVE", (0, -1), (-1, -1), 0.8, INK2),
                   ("BACKGROUND", (0, -1), (-1, -1), WASH)]
        t.setStyle(TableStyle(st))
        _w, h = t.wrapOn(self.c, sum(col_w), 1000)
        t.drawOn(self.c, x, y_top - h)
        return y_top - h

    def pitch(self, x, y, w, L, W, grid=None, cell=5.0, path=None, arrow=None):
        """The pitch landscape (its length left to right), heat cells shaded by time, lines on top."""
        c = self.c
        s = w / L
        h = W * s
        c.setFillColor(PITCH)
        c.setStrokeColor(PITCH_LINE)
        c.rect(x, y, w, h, stroke=0, fill=1)
        if grid:
            vmax = max([v for row in grid for v in row] + [1e-9])
            for j, row in enumerate(grid):
                for i, v in enumerate(row):
                    if v <= 0:
                        continue
                    a = 0.08 + 0.82 * (v / vmax) ** 0.6
                    c.setFillColor(colors.Color(ACCENT.red, ACCENT.green, ACCENT.blue, alpha=a))
                    hx = min(cell, W - i * cell)               # cell i covers px in [-W/2 + i*cell, + hx)
                    cx, cy = pitch_point(x, y, w, L, W, -W / 2 + i * cell + hx, j * cell)
                    c.rect(cx, cy, min(cell, L - j * cell) * s, hx * s, stroke=0, fill=1)
        if path:
            c.setStrokeColor(colors.Color(INK2.red, INK2.green, INK2.blue, alpha=0.22))
            c.setLineWidth(0.35)
            for pts in path:
                if len(pts) > 1:
                    p = c.beginPath()
                    p.moveTo(*pitch_point(x, y, w, L, W, pts[0][0], pts[0][1]))
                    for px, py in pts[1:]:
                        p.lineTo(*pitch_point(x, y, w, L, W, px, py))
                    c.drawPath(p, stroke=1, fill=0)
        c.setStrokeColor(PITCH_LINE)
        c.setLineWidth(0.8)
        c.rect(x, y, w, h, stroke=1, fill=0)
        c.line(x + w / 2, y, x + w / 2, y + h)
        c.circle(x + w / 2, y + h / 2, 9.15 * s, stroke=1, fill=0)
        box, ga = min(40.32, W - 4), min(18.32, W - 8)
        for end in (0, 1):
            bx = x if end == 0 else x + w - 16.5 * s
            c.rect(bx, y + (W - box) / 2 * s, 16.5 * s, box * s, stroke=1, fill=0)
            gx = x if end == 0 else x + w - 5.5 * s
            c.rect(gx, y + (W - ga) / 2 * s, 5.5 * s, ga * s, stroke=1, fill=0)
            sx = x + (11 if end == 0 else L - 11) * s
            c.setFillColor(PITCH_LINE)
            c.circle(sx, y + h / 2, 0.9, stroke=0, fill=1)
            gw = min(7.32, W) * s
            c.rect(x - 2.4 * s if end == 0 else x + w, y + h / 2 - gw / 2, 2.4 * s, gw, stroke=1, fill=0)
        c.setFillColor(PITCH_LINE)
        c.circle(x + w / 2, y + h / 2, 1.0, stroke=0, fill=1)
        if arrow:
            c.setFillColor(MUTED)
            c.setStrokeColor(MUTED)
            c.setFont(FONT, 7)
            txt = _safe(f"{arrow[1]} attacking")
            tw = c.stringWidth(txt, FONT, 7)
            ax = x + w - tw - 30 if arrow[0] > 0 else x
            c.drawString(ax + (0 if arrow[0] > 0 else 30), y - 11, txt)
            x0, x1 = (ax + tw + 6, ax + tw + 26) if arrow[0] > 0 else (ax + 24, ax + 4)
            c.setLineWidth(0.8)
            c.line(x0, y - 8.5, x1, y - 8.5)
            tip = c.beginPath()
            d_ = 1 if arrow[0] > 0 else -1
            tip.moveTo(x1, y - 8.5)
            tip.lineTo(x1 - 4 * d_, y - 6.2)
            tip.lineTo(x1 - 4 * d_, y - 10.8)
            tip.close()
            c.drawPath(tip, stroke=0, fill=1)
        return h


# ── the pages ───────────────────────────────────────────────────────────────────────────────────

def cover(doc: Doc):
    d, c = doc.d, doc.c
    doc.start("Cover")
    c.setFillColor(ACCENT_DEEP)
    c.setFont(BOLD, 9)
    c.drawString(M, PH - 120, "PLAYER DOSSIER")
    c.setFillColor(INK)
    c.setFont(FONT, 26)
    c.drawString(M, PH - 152, d["title"])
    c.setFillColor(MUTED)
    c.setFont(FONT, 10)
    line = " · ".join(x for x in (long_date(d["date"]) if d["date"] else "", d["venue"]) if x)
    if line:
        c.drawString(M, PH - 172, line)
    # the score card
    y0 = PH - 300
    c.setFillColor(SOFT)
    c.setStrokeColor(LINE)
    c.roundRect(M, y0, CW, 100, 8, stroke=1, fill=1)
    hs, as_ = d["home"], d["away"]
    sc = d["score"] or {}
    c.setFillColor(INK)
    c.setFont(FONT, 16)
    c.drawString(M + 24, y0 + 56, _safe(d["team"][hs]))
    c.drawRightString(M + CW - 24, y0 + 56, _safe(d["team"][as_]))
    c.setFont(FONT, 7.5)
    c.setFillColor(MUTED)
    c.drawString(M + 24, y0 + 42, "HOME")
    c.drawRightString(M + CW - 24, y0 + 42, "VISITING")
    if sc:
        c.setFillColor(INK)
        c.setFont(BOLD, 36)
        c.drawCentredString(PW / 2, y0 + 50, f"{sc.get(hs, 0)} \u2013 {sc.get(as_, 0)}")
        parts = "   ·   ".join(f"{h['label']} {h['score'][hs]} \u2013 {h['score'][as_]}" for h in d["halves"])
        c.setFillColor(MUTED)
        c.setFont(FONT, 8)
        c.drawCentredString(PW / 2, y0 + 18, _safe(parts))
    # contents
    y = y0 - 40
    doc.label(M, y, "Contents")
    y -= 18
    c.setFont(FONT, 9.5)
    c.setFillColor(INK)
    c.drawString(M, y, "Squad overview")
    c.drawRightString(M + CW / 2 - 20, y, "2")
    y -= 15
    for k, r in enumerate(d["players"]):
        col = 0 if k < (len(d["players"]) + 1) // 2 else 1
        row = k if col == 0 else k - (len(d["players"]) + 1) // 2
        xx = M + col * (CW / 2 + 10)
        yy = y - row * 15
        c.setFillColor(INK)
        c.drawString(xx, yy, _safe(f"#{r['number']}  {r['name'] or d['team'][r['team']]}"))
        c.setFillColor(MUTED)
        c.drawRightString(xx + CW / 2 - 30, yy, str(3 + k))
    rows_n = (len(d["players"]) + 1) // 2
    yy = y - rows_n * 15 - 4
    c.setFillColor(INK)
    c.drawString(M, yy, "How to read these numbers")
    c.drawRightString(M + CW / 2 - 20, yy, str(doc.total))
    # the note
    c.setFillColor(MUTED)
    c.setFont(FONT, 7.5)
    teams = ", ".join(_safe(d["team"][t]) for t in d["teams_shown"])
    c.drawString(M, 70, _safe(f"{len(d['players'])} identified players ({teams}), measured by four fixed cameras around the "
                             f"pitch; every number counts the time a player was tracked."))
    c.drawString(M, 58, f"Generated {short_date(dt.date.today())} by Gamescope.")
    doc.end()


def squad(doc: Doc):
    d, c = doc.d, doc.c
    doc.start("Squad overview")
    c.setFillColor(INK)
    c.setFont(FONT, 18)
    c.drawString(M, PH - 66, "Squad overview")
    c.setFillColor(MUTED)
    c.setFont(FONT, 9)
    c.drawString(M, PH - 81, _safe(" · ".join(d["team"][t] for t in d["teams_shown"]) + " · whole match"))
    rows = sorted(d["players"], key=lambda r: (r["team"] != d["home"], r["number"]))
    m = [r["match"] for r in rows]
    tot = lambda k: sum(x[k] for x in m)                       # noqa: E731
    lead = lambda k: max(rows, key=lambda r: r["match"][k]) if rows else None   # noqa: E731
    tw = (CW - 3 * 8) / 4
    y = PH - 140
    tiles = [(km(tot("distance_m")), "km", "distance covered"),
             (f"{lead('top_speed_kmh')['match']['top_speed_kmh']:.1f}", "km/h", f"fastest · #{lead('top_speed_kmh')['number']}"),
             (mmss(lead("possession_s")["match"]["possession_s"]), "", f"most on the ball · #{lead('possession_s')['number']}"),
             (lead("passes_made")["match"]["passes_made"], "", f"most passes · #{lead('passes_made')['number']}")] if rows else []
    for k, (v, u, lab) in enumerate(tiles):
        doc.tile(M + k * (tw + 8), y, tw, 44, v, u, lab)
    head = ["#", "PLAYER", "MIN", "KM", "TOP KM/H", "SPRINTS", "HSR M", "ON BALL", "PASSES", "RECEIVED", "SHOTS", "GOALS", "AST"]
    data = [head]
    for r in rows:
        x = r["match"]
        data.append([r["number"], _safe(r["name"] or d["team"][r["team"]]), minutes(x["seconds_tracked"]),
                     km(x["distance_m"]), f"{x['top_speed_kmh']:.1f}", x["sprints"], int(round(x["high_speed_running_m"])),
                     mmss(x["possession_s"]), x["passes_made"], x["passes_received"], x["shots"], x["goals"], x["assists"]])
    if rows:
        data.append(["", "Team", "", km(tot("distance_m")), f"{max(x['top_speed_kmh'] for x in m):.1f}", tot("sprints"),
                     int(round(tot("high_speed_running_m"))), mmss(tot("possession_s")), tot("passes_made"),
                     tot("passes_received"), tot("shots"), tot("goals"), tot("assists")])
    cw = [20, 100, 28, 34, 42, 38, 36, 40, 38, 42, 32, 32]
    cw.append(CW - sum(cw))
    y = doc.table(M, y - 18, data, cw, align_right_from=2, bold_last=bool(rows))
    # the charts
    y -= 30
    half = (CW - 20) / 2
    doc.label(M, y, "Distance covered (km)")
    doc.label(M + half + 20, y, "Time on the ball")
    by_d = sorted(rows, key=lambda r: -r["match"]["distance_m"])
    by_b = sorted(rows, key=lambda r: -r["match"]["possession_s"])
    lab = lambda r: f"#{r['number']} {r['name']}".strip() if r["name"] else f"#{r['number']}"   # noqa: E731
    y1 = doc.bars(M, y - 4, half, [(lab(r), r["match"]["distance_m"]) for r in by_d], fmt=km, label_w=96)
    doc.bars(M + half + 20, y - 4, half, [(lab(r), r["match"]["possession_s"]) for r in by_b], fmt=mmss, label_w=96,
             colour=ACCENT_DEEP)
    y = y1 - 26
    doc.label(M, y, "High-speed running (m)")
    doc.label(M + half + 20, y, "Passes made")
    by_h = sorted(rows, key=lambda r: -r["match"]["high_speed_running_m"])
    by_p = sorted(rows, key=lambda r: -r["match"]["passes_made"])
    doc.bars(M, y - 4, half, [(lab(r), r["match"]["high_speed_running_m"]) for r in by_h],
             fmt=lambda v: str(int(round(v))), label_w=96)
    doc.bars(M + half + 20, y - 4, half, [(lab(r), r["match"]["passes_made"]) for r in by_p], fmt=lambda v: str(int(v)),
             label_w=96, colour=ACCENT_DEEP)
    doc.end()


def _key_moments(det: dict) -> list:
    out = []
    word = {("goal", "player"): "Goal", ("goal", "player2"): "Assist", ("shot", "player"): "Shot",
            ("crucial-pass", "player"): "Key pass", ("crucial-pass", "player2"): "Received a key pass"}
    sub = {"on-target": "on target", "saved": "saved", "off-target": "off target", "blocked": "blocked"}
    for p in det["parts"]:
        for e in p["events"]:
            w = word.get((e["type"], e["role"]))
            if not w or (e["type"] == "shot" and e.get("subtype") == "goal"):
                continue                                   # a goal's own shot row: the goal says it
            if e["type"] == "shot" and sub.get(e.get("subtype") or ""):
                w += f" ({sub[e['subtype']]})"
            out.append((p["label"], e.get("time_s") or 0, w))
    order = {"Goal": 0, "Assist": 1}
    out.sort(key=lambda m: (order.get(m[2], 2), m[0], m[1]))
    return out


def player_page(doc: Doc, r: dict):
    d, c = doc.d, doc.c
    det = d["details"][(r["team"], r["number"])]
    x = det["match"]
    doc.start(f"#{r['number']}")
    # the title
    doc.shirt(M + 22, PH - 72, 21, r["number"], r.get("colour") or d["colour"].get(r["team"], ""))
    c.setFillColor(INK)
    c.setFont(FONT, 20)
    c.drawString(M + 54, PH - 72, player_title(r))
    c.setFillColor(MUTED)
    c.setFont(FONT, 9)
    halves = " + ".join(p["label"].lower() for p in det["parts"])
    c.drawString(M + 54, PH - 87, _safe(f"{d['team'][r['team']]} · shirt #{r['number']} · whole match ({halves})"))
    # the tiles
    tw = (CW - 3 * 8) / 4
    y = PH - 160
    tiles = [(minutes(x["seconds_tracked"]), "min", "tracked"), (km(x["distance_m"]), "km", "distance"),
             (f"{x['top_speed_kmh']:.1f}", "km/h", "top speed"), (x["sprints"], "", "sprints"),
             (int(round(x["high_speed_running_m"])), "m", "high-speed running"), (mmss(x["possession_s"]), "", "on the ball"),
             (f"{x['passes_made']} / {x['passes_received']}", "", "passes made / received"),
             (f"{x['goals']} · {x['assists']} · {x['shots']}", "", "goals · assists · shots")]
    for k, (v, u, lab) in enumerate(tiles):
        doc.tile(M + (k % 4) * (tw + 8), y - (k // 4) * 52, tw, 44, v, u, lab)
    # the heatmap
    y = PH - 240
    doc.label(M, y, "Where they played")
    c.setFillColor(MUTED)
    c.setFont(FONT, 7)
    c.drawRightString(PW - M, y, "time spent in each 5 m square \u2013 darker is more")
    p0 = det["parts"][0]
    L, W = float(p0["pitch"]["length"]), float(p0["pitch"]["width"])
    h0 = p0["heatmap"]
    grid = [[0.0] * h0["nx"] for _ in range(h0["ny"])]
    for p in det["parts"]:
        hm = p["heatmap"]
        if hm["nx"] == h0["nx"] and hm["ny"] == h0["ny"]:
            for j, row in enumerate(hm["seconds"]):
                for i, v in enumerate(row):
                    grid[j][i] += v
    att = {a for a in (h.get("attack", {}).get(r["team"]) for h in d["halves"]) if a}
    arrow = ((-1 if att == {"-y"} else 1), d["team"][r["team"]]) if len(att) == 1 else None
    pw_ = CW - 30
    ph_ = W * pw_ / L
    doc.pitch(M + 15, y - 10 - ph_, pw_, L, W, grid=grid, cell=float(h0["cell_m"]),
              path=[seg for p in det["parts"] for seg in segments(p["path"], float(p.get("fps") or 29.97))],
              arrow=arrow)
    y = y - 10 - ph_ - 30
    # the bottom: speed + halves | partners + moments
    col = (CW - 24) / 2
    doc.label(M, y, "Distance by speed")
    b = x.get("bands") or {}
    yb = doc.bars(M, y - 2, col, [("Walking (under 7 km/h)", b.get("walk", 0)), ("Jogging (7-20 km/h)", b.get("jog", 0)),
                                  ("High speed (20-25 km/h)", b.get("high_speed", 0)),
                                  ("Sprinting (over 25 km/h)", b.get("sprint", 0))],
                  fmt=lambda v: f"{int(round(v))} m", label_w=104)
    yb -= 16
    doc.label(M, yb, "By half")
    data = [["", "MIN", "KM", "TOP", "BALL", "PASSES", "SHOTS"]]
    for p in det["parts"]:
        q = p["row"]
        data.append([_safe(p["label"]), minutes(q["seconds_tracked"]), km(q["distance_m"]), f"{q['top_speed_kmh']:.1f}",
                     mmss(q["possession_s"]), q["passes_made"], q["shots"]])
    widths = [62, 26, 32, 30, 34, 32]
    doc.table(M, yb - 4, data, widths + [col - sum(widths)], align_right_from=1, font=7.4)
    xr = M + col + 24
    doc.label(xr, y, "Pass partners")
    to = {}
    fr = {}
    for p in det["parts"]:
        for k, v in (p["possession"].get("passes_to") or {}).items():
            to[k] = to.get(k, 0) + v
        for k, v in (p["possession"].get("passes_from") or {}).items():
            fr[k] = fr.get(k, 0) + v
    nm = {(rr["team"][0] + "#" + str(rr["number"])): (rr["name"] or "") for rr in d["players"]}
    lab = lambda k: _safe(f"{k.replace('b#', '#').replace('y#', '#')} {nm.get(k, '')}".strip())   # noqa: E731
    top_to = sorted(to.items(), key=lambda kv: -kv[1])[:3]
    top_fr = sorted(fr.items(), key=lambda kv: -kv[1])[:3]
    vmax = max([v for _, v in top_to + top_fr] + [1])
    c.setFillColor(MUTED)
    c.setFont(FONT, 7)
    c.drawString(xr, y - 12, "passed to")
    yp = doc.bars(xr, y - 14, col, [(lab(k), v) for k, v in top_to] or [("none", 0)], label_w=96, row_h=12, vmax=vmax)
    c.setFillColor(MUTED)
    c.setFont(FONT, 7)
    c.drawString(xr, yp - 10, "received from")
    yp = doc.bars(xr, yp - 12, col, [(lab(k), v) for k, v in top_fr] or [("none", 0)], label_w=96, row_h=12,
                  colour=ACCENT_DEEP, vmax=vmax)
    yp -= 18
    doc.label(xr, yp, "Key moments")
    km_ = _key_moments(det)
    c.setFont(FONT, 7.6)
    if not km_:
        c.setFillColor(MUTED)
        c.drawString(xr, yp - 13, "No goal, assist, shot or key pass in the data.")
    room = max(1, int((yp - 13 - 46) // 11.5) + 1)          # rows that fit above the footer
    show = km_ if len(km_) <= room else km_[:room - 1]
    for k, (half, t, w) in enumerate(show):
        yy = yp - 13 - k * 11.5
        c.setFillColor(MUTED)
        c.drawString(xr, yy, _safe(f"{half}  {mmss(t)}"))
        c.setFillColor(INK)
        c.drawString(xr + 82, yy, _safe(w))
    if len(show) < len(km_):
        c.setFillColor(MUTED)
        c.drawString(xr, yp - 13 - len(show) * 11.5, f"+ {len(km_) - len(show)} more")
    doc.end()


def notes(doc: Doc):
    c = doc.c
    doc.start("How to read these numbers")
    c.setFillColor(INK)
    c.setFont(FONT, 18)
    c.drawString(M, PH - 66, "How to read these numbers")
    items = [
        ("Tracked time", "Every number counts the time the player was tracked by the cameras. A substitute, or a player "
                         "far from every camera, reads low \u2013 compare players on similar minutes."),
        ("Distance and speed", "From the player's tracked path, smoothed over half a second. Top speed is the best "
                               "sustained one-second speed, never a single frame. Speed bands: walking under 7 km/h, "
                               "jogging 7-20, high speed 20-25, sprinting over 25 km/h; a sprint lasts at least a second."),
        ("High-speed running", "Distance covered at 20 km/h or more."),
        ("On the ball", "Time the player was the nearest player to a live ball within reach (possession); passes are "
                        "possession moving between two players of the same team."),
        ("Goals, assists, shots, key passes", "Detected from the ball and the players by the events layer and checked by "
                                              "a person for the goals; a scorer the data could not name is left blank."),
        ("The heatmap", "Seconds spent in each 5 m square of the pitch, both halves together; the darker the square, the "
                        "more time. The faint line is the player's path."),
        ("Players listed", "Only players identified by their shirt number. A team that plays without numbers appears in "
                           "the match data as the team, not as individuals."),
    ]
    y = PH - 110
    for head, body in items:
        c.setFillColor(INK)
        c.setFont(BOLD, 9.5)
        c.drawString(M, y, head)
        y -= 14
        c.setFillColor(INK2)
        c.setFont(FONT, 9)
        for line in _wrap(body, CW, FONT, 9, c):
            c.drawString(M, y, line)
            y -= 12.5
        y -= 12
    doc.end()


def _wrap(text, width, font, size, c) -> list:
    words, lines, cur = _safe(text).split(), [], ""
    for w in words:
        t = f"{cur} {w}".strip()
        if c.stringWidth(t, font, size) <= width:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def build(s, game: models.Game, store, plans: list) -> tuple[str, bytes]:
    d = gather(s, game, store, plans)
    if not d["players"]:
        raise LookupError("no identified player in this run's data")
    doc = Doc(d, total=3 + len(d["players"]))
    cover(doc)
    squad(doc)
    for r in d["players"]:                         # already in the cover's order (home team first, by number)
        player_page(doc, r)
    notes(doc)
    doc.c.save()
    return f"{game.slug}_player_dossier.pdf", doc.buf.getvalue()
