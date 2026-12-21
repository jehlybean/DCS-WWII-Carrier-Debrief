#!/usr/bin/env python3
"""WWII carrier trap sheet, renderer v3.1.

Drop-in replacement for the earlier renderers:
    python render_v3_1.py flight.json output.png [pilot] [--touch-time S] [--land-time S]

v3.1 is built around GTFreeFlyer's WWII Carrier Recovery grading script
(https://github.com/GTFreeFlyer/DCS_WWII_Carrier_Recovery, v2.6):
  * The dashed reference lines use the same windows that script grades
    against (initial, upwind, break, downwind, groove, stern crossing),
    its LSO wave-off limits, and its Essex geometry (deck 69.4 ft,
    stern and centerline offsets, wire positions and wire penalties).
  * When the recovery JSON carries the script's own score summary
    ('lso_grade', added by the realtime worker from dcs.log), the sheet
    shows that grade, score, wire and every deduction. Without it, the
    sheet still draws the pass against the same windows but shows no grade.

Colors: green dashed = target, yellow dashed = edge of the no-deduction
window, red dashed = maximum deduction or LSO wave-off limit.
"""
from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib import patheffects as pe
from matplotlib.textpath import TextPath
from matplotlib.patches import FancyBboxPatch, Polygon, Rectangle

HERE = Path(__file__).resolve().parent
ASSETS = HERE / 'wwii_trapsheet_v2'
VERSION = '3.3'
FT = 3.28083989501312
KT = 1.9438444924406

# --------------------------------------------------------------------------- Essex geometry (GTFF v2.6)
G_DECK_FT = 69.4                       # deck height above the sea
G_BOW_FT, G_LEN_FT = 469.1, 882.5      # bow distance from model center, landing-area length
G_STBD_FT, G_WIDTH_FT = 55.8, 118.1
G_CL_FT = -8.2                         # deck centerline, ft right of the model center
STERN_M = (G_BOW_FT - G_LEN_FT) / FT   # -126.0 m
BOW_M = G_BOW_FT / FT                  # 143.0 m
PORT_EDGE_FT = G_STBD_FT - G_WIDTH_FT  # -62.3 ft (groove entry: crossing the port edge)
CL_M = G_CL_FT / FT
DECK_M = G_DECK_FT / FT
WIRES_M = [-104.057, -97.648, -91.241, -84.838, -78.439, -72.232, -67.027, -61.820, -53.420,
           -48.017, -40.465, -20.108, -12.567, -4.977, 2.637]
WIRE_PENALTY = [0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7]
WIRE_STOP_CAL_M = -29.033              # Corsair: stop position + this = wire position

# --------------------------------------------------------------------------- grading windows (GTFF v2.6)
GT = {
    'initial': dict(kt=(115, 125), alt=(250, 350), abeam_ft=(750, 1050)),
    'upwind': dict(kt=(115, 125), alt=(250, 350), break_past_bow_ft=3000, course_deg=3),
    'break': dict(bank=(15, 45)),
    'downwind': dict(kt=(90, 110), alt=(100, 200), abeam_ft=(3000, 3600)),
    'groove': dict(astern_ft=(450, 600), lso_kt=(80, 90)),
    'stern': dict(kt=(70, 90), above_deck=(0, 40), lineup_ft=20, heading_deg=5),
    'waveoff': dict(low=5, high=40, lineup_ft=50, kt=95, bank=30, course=15),
    'max_alt_dev': 100, 'max_kt_dev': 30,   # deviation from target that costs the 10-point maximum
}

BG = '#06141f'
PANEL = '#0c2131'
EDGE = '#c9a045'
GOLD = '#f2b632'
GOLD_DIM = '#9c7b3a'
DEFAULT_ACCENT = (EDGE, GOLD, GOLD_DIM)
INK = '#f4efe2'
MUTED = '#8aa3b0'
SOFT = '#b9c8d0'
GRID = '#183447'
SHIP = '#4d5d66'
SHIP_EDGE = '#8b989b'
G_OK = '#5fe08f'
G_WARN = '#f2c94c'
G_BAD = '#ff6b6b'
TD_COL = '#ff8a5c'
CFG_COL = '#c39bff'      # gear / flaps / hook
# Gear / flaps / hook (recorder v0.4.4): DCS animation values, 0 = up, 1 = down / full.
# Gear and hook count as down at 0.95 (as GTFreeFlyer's script checks); the Corsair's flaps go to 50 deg,
# so 0.59 is about 30 deg (his script's minimum on final) and 0.97 is full.
CFG_EVENTS = (('hook', 'hook', 0.95, 'HOOK DOWN', 'HOOK NOT DOWN'),
              ('gear', 'gear', 0.95, 'GEAR DOWN', 'GEAR NOT DOWN'),
              ('flaps', 'flaps30', 0.59, 'FLAPS 30°', 'FLAPS UNDER 30°'),
              ('flaps', 'flapsfull', 0.97, 'FLAPS FULL', None))
SIG_CUT = '#7fd8ff'      # the LSO's cut signal
SIG_WO = G_BAD           # the LSO's wave-off signal

RESULTS = {
    'land_event_unverified': ('ON DECK', G_OK),
    'deck_stopped_unverified': ('STOPPED ON DECK', G_OK),
    'deck_touch_unverified': ('DECK TOUCH', GOLD),
    'bolter_graded': ('BOLTER', G_WARN),
    'waveoff_graded': ('WAVED OFF', G_BAD),
}
W = 1600
H = 2200


def _fonts():
    out = {}
    for w in ('Regular', 'Medium', 'SemiBold', 'Bold', 'ExtraBold'):
        p = ASSETS / f'BarlowCondensed-{w}.ttf'
        if p.is_file():
            font_manager.fontManager.addfont(str(p))
            out[w] = font_manager.FontProperties(fname=str(p))
        else:
            out[w] = font_manager.FontProperties(family='DejaVu Sans Condensed')
    return out


F = _fonts()


def txt(ax, x, y, s, size, weight='Medium', color=INK, ha='left', va='baseline', **kw):
    return ax.text(x, y, s, fontproperties=F[weight], fontsize=size, color=color, ha=ha, va=va, **kw)


def finite(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


# --------------------------------------------------------------------------- analysis
def telemetry(data):
    rows, air, cfg = [], [], []
    for s in data['samples']:
        c_ = (s.get('aircraft') or {}).get('config') or {}
        cfg.append([finite(c_.get(k)) for k in ('gear', 'flaps', 'hook')])
        a, c = s['aircraft'], s['carrier']
        dx, dz = float(a['x']) - float(c['x']), float(a['z']) - float(c['z'])
        fx, fz = c['forward']
        rx, rz = c['right']
        rows.append((float(s['time']), dx * fx + dz * fz, dx * rx + dz * rz, float(a['alt_m'])))
        air.append(finite((s.get('kinematics') or {}).get('aircraft_airspeed_kt')))
    arr = np.array(rows, dtype=float)
    if len(arr) < 3 or np.any(np.diff(arr[:, 0]) <= 0):
        raise ValueError('Need at least three strictly time-increasing samples')
    t, fore, right, alt = arr.T
    vf, vr = np.gradient(fore, t), np.gradient(right, t)
    sink = -np.gradient(alt, t) * FT * 60
    for i, s in enumerate(data['samples']):
        v = finite((s.get('kinematics') or {}).get('aircraft_vertical_speed_fpm'))
        if v is not None:
            sink[i] = -v
    have_air = sum(a is not None for a in air) >= 0.6 * len(air)
    cfg = np.array([[np.nan if v is None else v for v in row] for row in cfg], dtype=float)
    have_cfg = int(np.sum(np.isfinite(cfg[:, 0]))) >= 0.5 * len(cfg)
    seg = np.hypot(np.diff(fore), np.diff(right))
    return dict(t=t, fore=fore, right=right, msl=alt * FT, h=(alt - DECK_M) * FT, sink=sink,
                line=(right - CL_M) * FT, closure=np.hypot(vf, vr) * KT,
                ang=np.degrees(np.abs(np.arctan2(vr, vf))),
                airspeed=np.array([np.nan if a is None else a for a in air], dtype=float),
                have_air=have_air, path=np.concatenate([[0.0], np.cumsum(seg)]),
                gear=cfg[:, 0], flaps=cfg[:, 1], hook=cfg[:, 2], have_cfg=have_cfg)


def config_events(T, A, show):
    """When gear, flaps and hook reached their positions (the last time before the ramp), and any that
    were still not down at the start of the groove. show = {'gear': bool, 'flaps': bool, 'hook': bool}."""
    events, missing = [], []
    if not T.get('have_cfg'):
        return events, missing
    t = T['t']
    t_hi = A['ramp'] if A['ramp'] is not None else (A['touch'] if A['touch'] is not None else t[-1])
    check_at = A['level'] if A['level'] is not None else A['ramp']
    for group, key, thr, label, warn in CFG_EVENTS:
        if not show.get(group, True):
            continue
        v = T[group]
        hit = None
        for i in range(len(t) - 1):
            if t[i + 1] > t_hi:
                break
            if np.isfinite(v[i]) and np.isfinite(v[i + 1]) and v[i] < thr <= v[i + 1]:
                hit = float(t[i] + (thr - v[i]) / (v[i + 1] - v[i]) * (t[i + 1] - t[i]))
        if hit is not None:
            events.append(dict(key='CFG_' + key, label=label, t=hit))
        if warn and check_at is not None:
            now = float(np.interp(check_at, t[np.isfinite(v)], v[np.isfinite(v)])) if np.isfinite(v).any() else None
            if now is not None and now < thr:
                missing.append(dict(key='CFGW_' + key, label=warn, t=float(check_at)))
    return events, missing


def at(T, key, when):
    return float(np.interp(when, T['t'], T[key]))


def _cross(T, key, level, before, rising):
    t, v = T['t'], T[key]
    hit = None
    for i in range(len(t) - 1):
        if t[i + 1] > before:
            break
        a, b = v[i], v[i + 1]
        if (rising and a < level <= b) or (not rising and a > level >= b):
            hit = t[i] + (level - a) / (b - a) * (t[i + 1] - t[i]) if a != b else t[i]
    return hit


def event_time(data, name, override, T):
    if override is not None:
        return override
    raw = data.get('event_times_s')
    v = finite(raw.get(name)) if isinstance(raw, dict) else None
    return v if v is not None and T['t'][0] <= v <= T['t'][-1] else None


def analyze(data, touch=None, land=None):
    T = telemetry(data)
    touch = event_time(data, 'RUNWAY_TOUCH', touch, T)
    land = event_time(data, 'LAND', land, T)
    ref = touch if touch is not None else (land if land is not None else T['t'][-1])
    t, fore = T['t'], T['fore']
    ramp = None
    for i in range(len(t) - 1):
        if t[i + 1] <= ref + 1e-6 and fore[i] < STERN_M <= fore[i + 1]:
            ramp = t[i] + (STERN_M - fore[i]) / (fore[i + 1] - fore[i]) * (t[i + 1] - t[i])
    # Touchdown from the flight data: DCS's carrier touchdown event fires late, at the end of the run-out.
    # First moment after the ramp that the aircraft is within 1 ft of the deck, between samples.
    if ramp is not None:
        h = T['h']
        for i in range(len(t) - 1):
            if t[i + 1] < ramp:
                continue
            if h[i] > 1.0 >= h[i + 1]:
                td = float(t[i] + (h[i] - 1.0) / (h[i] - h[i + 1]) * (t[i + 1] - t[i]))
                if touch is None or td <= touch + 1.0:
                    touch = td
                break
    end = ramp if ramp is not None else ref
    level = None
    idx = np.where(t <= end)[0]
    if len(idx) and T['ang'][idx[-1]] <= 10:
        j = idx[-1]
        while j > 0 and T['ang'][j - 1] <= 10:
            j -= 1
        level = float(t[j])
    cut = level if level is not None else end
    the45 = _cross(T, 'ang', 45, cut + 0.01, False)
    the90 = _cross(T, 'ang', 90, (the45 or cut) + 0.01, False)
    turn = _cross(T, 'ang', 165, (the90 or cut) + 0.01, False)
    downwind = _cross(T, 'ang', 150, turn, True) if turn is not None else None
    brk = _cross(T, 'ang', 20, downwind, True) if downwind is not None else None
    # Initial pass is scored abeam the ship's center on the starboard side.
    abeam = None
    if brk is not None:
        for i in range(len(t) - 1):
            if t[i + 1] > brk:
                break
            if fore[i] < 0 <= fore[i + 1] and T['right'][i] > 0:
                abeam = t[i] + (0 - fore[i]) / (fore[i + 1] - fore[i]) * (t[i + 1] - t[i])
    # Groove entry as the grading script defines it: crossing the port deck edge line, astern.
    groove = None
    edge = PORT_EDGE_FT / FT
    for i in range(len(t) - 1):
        if t[i + 1] > end + 1e-6:
            break
        if T['right'][i] <= edge < T['right'][i + 1] and fore[i] < STERN_M and (turn is None or t[i] >= turn):
            groove = t[i] + (edge - T['right'][i]) / (T['right'][i + 1] - T['right'][i]) * (t[i + 1] - t[i])
    # Where the aircraft came to rest on deck (for an estimated wire).
    stop = None
    if touch is not None:
        after = np.where((t > touch) & (T['closure'] < 2.0))[0]
        if len(after):
            stop = float(t[after[0]])
    T['to_ramp'] = (at(T, 'path', end) - T['path']) * FT
    pts = {}
    for key, when in (('ABEAM', abeam), ('BREAK', brk), ('DOWNWIND', downwind), ('TURN', turn),
                      ('90', the90), ('45', the45), ('GROOVE', groove), ('LEVEL', level), ('RAMP', ramp),
                      ('TD', touch), ('STOP', stop)):
        pts[key] = None if when is None else dict(
            t=when, h=at(T, 'h', when), msl=at(T, 'msl', when), s=at(T, 'to_ramp', when),
            fore=at(T, 'fore', when), right_ft=at(T, 'right', when) * FT, line=at(T, 'line', when),
            closure=at(T, 'closure', when), air=at(T, 'airspeed', when) if T['have_air'] else None)
    return T, dict(touch=touch, land=land, ramp=ramp, level=level, turn=turn, end=end, pts=pts,
                   brk=brk, downwind=downwind, abeam=abeam, groove=groove, stop=stop)


def estimate_wire(P):
    p = P.get('STOP')
    if not p:
        return None
    look = p['fore'] + WIRE_STOP_CAL_M
    if look < WIRES_M[0] - 5 or look > WIRES_M[-1] + 5:
        return None
    return int(np.argmin([abs(w - look) for w in WIRES_M])) + 1


# --------------------------------------------------------------------------- drawing helpers
def R(x, y, w, h):
    return (x / W, 1 - (y + h) / H, w / W, h / H)


def panel(fig, x, y, w, h, title, sub=None):
    bg = fig.add_axes(R(x, y, w, h), zorder=0)
    bg.set_axis_off()
    bg.set_xlim(0, w)
    bg.set_ylim(h, 0)
    bg.add_patch(FancyBboxPatch((1, 1), w - 2, h - 2, boxstyle='round,pad=0,rounding_size=10',
                                facecolor=PANEL, edgecolor=EDGE, linewidth=1.3))
    tw = len(title) * 11 + 34
    bg.add_patch(Polygon([(1, 39), (1, 1), (tw + 16, 1), (tw, 39)], closed=True, facecolor=GOLD, edgecolor='none'))
    txt(bg, 14, 20, title, 18, 'ExtraBold', '#0a1a24', va='center')
    if sub:
        txt(bg, w - 14, 20, sub, 14, 'Medium', MUTED, ha='right', va='center')
    return bg


def plot_ax(fig, x, y, w, h):
    ax = fig.add_axes(R(x, y, w, h))
    ax.set_facecolor(PANEL)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.tick_params(colors=MUTED, length=0, pad=3)
    ax.grid(True, color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    return ax


def style_ticks(ax, size=13):
    for lab in ax.get_xticklabels() + ax.get_yticklabels():
        lab.set_fontproperties(F['SemiBold'])
        lab.set_fontsize(size)
        lab.set_color(MUTED)


def dashed(ax, x, y, color, lw=1.6, z=3):
    ax.plot(x, y, color=color, lw=lw, ls=(0, (5, 4)), zorder=z)


def track(ax, x, y, z=6, lw=3.2, color=INK):
    ax.plot(x, y, color=color, lw=lw, zorder=z, solid_capstyle='round',
            path_effects=[pe.Stroke(linewidth=lw + 3, foreground='#02080c'), pe.Normal()])


def marker(ax, x, y, color=None, size=110, mk='o', z=9):
    color = color or GOLD
    ax.scatter([x], [y], s=size, marker=mk, color=color, edgecolor='#02080c', linewidth=1.5, zorder=z)


def callout(ax, x, y, label, dx, dy, color=None, size=15):
    color = color or GOLD
    ax.annotate(label, xy=(x, y), xytext=(x + dx, y + dy), fontproperties=F['Bold'], fontsize=size,
                color=color, ha='center', va='center', zorder=11,
                bbox=dict(facecolor=PANEL, edgecolor='none', pad=1.5),
                arrowprops=dict(arrowstyle='-', color=color, lw=1.2, shrinkA=2, shrinkB=4))


def carrier_plan(ax):
    """Essex plan view in meters; y = -right (port side up)."""
    hull = [(STERN_M - 4, 0), (STERN_M, -13), (-60, -16), (60, -16), (118, -12), (BOW_M + 4, -5), (BOW_M + 10, 0),
            (BOW_M + 4, 5), (118, 12), (60, 16), (-60, 16), (STERN_M, 13)]
    ax.add_patch(Polygon([(x, -y) for x, y in hull], closed=True, facecolor='#2b3a42',
                         edgecolor=SHIP_EDGE, lw=1.0, zorder=3))
    deck = [(STERN_M, G_STBD_FT / FT), (BOW_M - 6, G_STBD_FT / FT), (BOW_M, 4), (BOW_M, PORT_EDGE_FT / FT + 4),
            (BOW_M - 6, PORT_EDGE_FT / FT), (STERN_M, PORT_EDGE_FT / FT)]
    ax.add_patch(Polygon([(x, -y) for x, y in deck], closed=True, facecolor=SHIP, edgecolor='none', zorder=4))
    ax.add_patch(Rectangle((-5, -(G_STBD_FT / FT) - 7), 46, 7, facecolor='#1f2c33', edgecolor=SHIP_EDGE,
                           lw=0.8, zorder=5))
    ax.plot([STERN_M + 2, BOW_M - 4], [-CL_M, -CL_M], color='#e9d79f', lw=1.0, ls=(0, (6, 5)), zorder=5)


def lineup_fan(ax, length_m):
    x = np.array([STERN_M, STERN_M - length_m])
    dashed(ax, x, [-CL_M] * 2, G_OK, 1.5, z=2)
    for w0, deg, col in ((GT['stern']['lineup_ft'], 1.2, G_WARN), (GT['waveoff']['lineup_ft'], 2.5, G_BAD)):
        w = np.array([w0 / FT, w0 / FT + length_m * math.tan(math.radians(deg))])
        dashed(ax, x, -CL_M + w, col, 1.3, z=2)
        dashed(ax, x, -CL_M - w, col, 1.3, z=2)


def fmt(v, unit='', d=0):
    return '—' if v is None else f'{v:,.{d}f}{unit}'


# Horizontal distances: yards by default, as GTFreeFlyer's script reports them; heights and lineup stay
# in feet. Set by render() from distance_units ('yards' or 'feet').
DIST_UNITS = 'yards'
# LSO signal labels: 'simple' (just CUT / WAVE-OFF) or 'detailed' (time, distance, height, reason).
SIGNAL_LABELS = 'simple'


def dist(v_ft, d=0):
    """A horizontal distance given in feet, in the sheet's distance unit."""
    if v_ft is None:
        return '—'
    return fmt(v_ft / 3, ' yd', d) if DIST_UNITS == 'yards' else fmt(v_ft, ' ft', d)


def span_txt(lo_ft, hi_ft):
    if DIST_UNITS == 'yards':
        return f'{lo_ft / 3:,.0f}–{hi_ft / 3:,.0f} yd'
    return f'{lo_ft:,.0f}–{hi_ft:,.0f} ft'


def side(v):
    if v is None:
        return '—'
    return 'ON CENTERLINE' if abs(v) < 1.5 else f'{abs(v):.0f} FT {"RIGHT" if v > 0 else "LEFT"}'


def window_col(v, lo, hi, red_lo=None, red_hi=None):
    if v is None:
        return MUTED
    if lo <= v <= hi:
        return G_OK
    if (red_lo is not None and v < red_lo) or (red_hi is not None and v > red_hi):
        return G_BAD
    return G_WARN


def grade_col(g):
    g = (g or '?')[0]
    return {'A': G_OK, 'B': GOLD, 'C': G_WARN}.get(g, G_BAD)


# --------------------------------------------------------------------------- render
SEPARATORS = re.compile(r'\s*[_|/\\\[\(]\s*')


def load_names(*folders):
    """Short display names written by the plugin (display_names.json), if any."""
    for folder in folders:
        path = Path(folder) / 'display_names.json'
        try:
            names = json.loads(path.read_text(encoding='utf-8-sig'))
            if isinstance(names, dict):
                return names
        except (OSError, ValueError):
            pass
    return {}


def _hex(c):
    c = str(c or '').strip().lstrip('#')
    if not re.fullmatch(r'[0-9a-fA-F]{6}', c):
        return None
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _blend(rgb, other, keep):
    return '#' + ''.join(f'{round(a * keep + b * (1 - keep)):02x}' for a, b in zip(rgb, other))


def apply_branding(branding):
    """Accent color: GOLD is the accent itself; panel edges and dim text are mixed toward the background."""
    global EDGE, GOLD, GOLD_DIM
    rgb = _hex((branding or {}).get('accent_color'))
    if rgb is None:
        EDGE, GOLD, GOLD_DIM = DEFAULT_ACCENT
        return
    bg = _hex(BG)
    GOLD, EDGE, GOLD_DIM = _blend(rgb, bg, 1.0), _blend(rgb, bg, 0.82), _blend(rgb, bg, 0.6)


def header_line(branding, what):
    """'<group> • <tagline> • <what>', leaving out whatever is empty."""
    b = branding or {}
    parts = [str(b.get('group_name') or '').strip(), str(b.get('group_tagline') or '').strip(), what]
    return '  •  '.join(x for x in parts if x)


def header_photo(branding, default):
    """The group's own header picture if set and present (absolute, or relative to this folder)."""
    raw = str((branding or {}).get('header_image') or '').strip()
    if raw:
        path = Path(raw)
        if not path.is_absolute():
            path = HERE / path
        if path.is_file():
            return path, False
    return default, True


def fit_line(text, max_px, sizes=(18, 16, 14, 12), weight='Bold'):
    for size in sizes:
        fp = F[weight].copy()
        fp.set_size(size)
        if TextPath((0, 0), text, prop=fp).get_extents().width * 100 / 72 <= max_px:
            return size
    return sizes[-1]


def pass_time(data, settings):
    """'18 DEC 2026  19:48 UTC' from the pass's recorded_utc, in settings['time_zone']:
    UTC (default), local (the server's own clock), or a zone name such as America/Los_Angeles.
    'off' leaves it out. An unknown zone name falls back to UTC."""
    import datetime as _dt
    raw = str(data.get('recorded_utc') or '').strip()
    zone = str((settings or {}).get('time_zone', 'UTC') or 'UTC').strip()
    if not raw or zone.lower() in ('off', 'none', 'false', 'no'):
        return None
    try:
        when = _dt.datetime.strptime(raw, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=_dt.timezone.utc)
    except ValueError:
        return None
    label = 'UTC'
    if zone.lower() == 'local':
        when = when.astimezone()
        label = when.tzname() or ''
    elif zone.upper() not in ('UTC', 'Z', 'GMT', 'ZULU'):
        try:
            from zoneinfo import ZoneInfo
            when = when.astimezone(ZoneInfo(zone))
            label = when.tzname() or ''
        except Exception:
            label = 'UTC'
    if not label or len(label) > 5:          # e.g. Windows 'Pacific Standard Time': show the offset instead
        off = when.utcoffset().total_seconds() / 3600 if when.utcoffset() is not None else 0
        label = 'UTC' if off == 0 else f"UTC{off:+g}"
    return f"{when.strftime('%d %b %Y').upper()}  {when.strftime('%H:%M')} {label}"


def load_settings(*folders):
    """Sheet settings written by the plugin (sheet_settings.json), if any."""
    for folder in folders:
        try:
            data = json.loads((Path(folder) / 'sheet_settings.json').read_text(encoding='utf-8-sig'))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {}


def display_name(name, names):
    key = re.sub(r'[^0-9a-z]', '', str(name).lower())
    for full, short in (names or {}).items():
        if re.sub(r'[^0-9a-z]', '', str(full).lower()) == key and str(short).strip():
            return str(short).strip()
    return name


def fit_header(name, max_px, sizes=(46, 42, 38, 34)):
    """Largest size that fits; if none, drop squadron tags after _ | / [ ( ; finally trim."""
    def width(text, size):
        fp = F['ExtraBold'].copy()
        fp.set_size(size)
        return TextPath((0, 0), text, prop=fp).get_extents().width * 100 / 72
    text = name.upper()
    for size in sizes:
        if width(text, size) <= max_px:
            return text, size
    head = SEPARATORS.split(name.strip())[0].strip()
    if head and head != name:
        text = head.upper()
        for size in sizes:
            if width(text, size) <= max_px:
                return text, size
    size = sizes[-1]
    while len(text) > 3 and width(text + '…', size) > max_px:
        text = text[:-1]
    return text.rstrip() + '…', size


def render(data, out, pilot_override=None, land_time=None, touch_time=None, names=None, units=None,
           signal_labels=None, branding=None):
    global DIST_UNITS, SIGNAL_LABELS
    apply_branding(branding)
    SIGNAL_LABELS = 'detailed' if str(signal_labels or '').strip().lower() == 'detailed' else 'simple'
    DIST_UNITS = 'feet' if str(units or '').strip().lower() in ('feet', 'ft', 'foot') else 'yards'
    global H
    T, A = analyze(data, touch_time, land_time)
    P = A['pts']
    settings = branding or {}
    show_cfg = {g: str(settings.get('show_' + g, True)).strip().lower() not in ('false', '0', 'no', 'off')
                for g in ('gear', 'flaps', 'hook')}
    CFG, CFG_MISSING = config_events(T, A, show_cfg)
    for ev in CFG + CFG_MISSING:
        w = ev['t']
        P[ev['key']] = dict(t=w, h=at(T, 'h', w), msl=at(T, 'msl', w), s=at(T, 'to_ramp', w),
                            fore=at(T, 'fore', w), right_ft=at(T, 'right', w) * FT,
                            air=at(T, 'airspeed', w) if T['have_air'] else None)
    grade = data.get('lso_grade') if isinstance(data.get('lso_grade'), dict) else None
    sections = [s for s in (grade or {}).get('sections', []) if isinstance(s, dict)]
    rows = (len(sections) + 1) // 2
    grade_h = (96 + rows * 74) if grade else 96
    H = 1676 + grade_h + 14 + 118
    fig = plt.figure(figsize=(W / 100, H / 100), dpi=100, facecolor=BG)
    t_end = A['touch'] if A['touch'] is not None else T['t'][-1]
    s_turn = P['TURN']['s'] if P['TURN'] else float(np.nanmax(T['to_ramp']))
    wire = (grade or {}).get('wire') if grade else None
    wire_est = estimate_wire(P)
    shown_wire = wire if wire is not None else wire_est
    # The LSO's cut or wave-off signal, timed from the grading script's own log line.
    SIG = None
    raw_sig = data.get('lso_signal') if isinstance(data.get('lso_signal'), dict) else None
    ts = finite(raw_sig.get('time_s')) if raw_sig else None
    if ts is not None and T['t'][0] <= ts <= T['t'][-1]:
        cut_sig = raw_sig.get('signal') == 'cut'
        SIG = dict(t=ts, x=ts - t_end, col=SIG_CUT if cut_sig else SIG_WO, label='CUT' if cut_sig else 'WAVE-OFF',
                   h=at(T, 'h', ts), msl=at(T, 'msl', ts), s=at(T, 'to_ramp', ts), fore=at(T, 'fore', ts),
                   right=at(T, 'right', ts), reason=raw_sig.get('reason'))

    # ------------------------------------------------------------ header
    hdr = fig.add_axes(R(0, 0, W, 150))
    hdr.set_axis_off()
    hdr.set_xlim(0, W)
    hdr.set_ylim(150, 0)
    photo, stock = header_photo(branding, ASSETS / 'header_photo.png')
    if photo.is_file():
        img = plt.imread(str(photo))
        ph = fig.add_axes(R(18, 16, 236, 122))
        hh, ww = img.shape[:2]
        if ww / hh >= 236 / 122:      # crop the sides to fit the frame
            cw = int(hh * 236 / 122)
            x0 = min(max(0, (ww - cw) // 2 + (40 if stock else 0)), ww - cw)
            img = img[:, x0:x0 + cw]
        else:                         # crop top and bottom
            ch = int(ww * 122 / 236)
            y0 = (hh - ch) // 2
            img = img[y0:y0 + ch]
        ph.imshow(img, aspect='auto')
        ph.set_axis_off()
        ph.add_patch(Rectangle((0, 0), 1, 1, transform=ph.transAxes, fill=False, edgecolor=EDGE, lw=1.5))
    line = header_line(branding, 'CARRIER LANDING DEBRIEF')
    txt(hdr, 276, 40, line, fit_line(line, (1236 if grade else 1296) - 276 - 24), 'Bold', GOLD, va='center')
    pilot = pilot_override or display_name(data.get('pilot_display') or data.get('pilot') or 'Unknown pilot', names)
    head_text, head_size = fit_header(pilot, (1236 if grade else 1296) - 274 - 24)
    txt(hdr, 274, 88, head_text, head_size, 'ExtraBold', INK, va='center')
    plane = str(data.get('aircraft_type') or 'Unknown').upper()
    plane = {'F4U-1D': 'F4U-1D CORSAIR', 'F4U-1D_CW': 'CORSAIR MK.IV'}.get(plane, plane)
    ship = str(data.get('carrier_name') or 'Unknown').strip().upper()
    pass_no = data.get('pass_number')
    stamp = pass_time(data, branding)
    sub = f'{plane}   •   {ship}' + (f'   •   PASS {int(pass_no)}' if pass_no else '') + (f'   •   {stamp}' if stamp else '')
    txt(hdr, 276, 128, sub, fit_line(sub, (1236 if grade else 1296) - 276 - 24, (20, 18, 16), 'SemiBold'), 'SemiBold',
        MUTED, va='center')
    label, color = RESULTS.get(data.get('result'), ('NO LANDING', G_BAD))
    if grade:
        gc = grade_col(grade.get('grade'))
        hdr.add_patch(FancyBboxPatch((1236, 22), 346, 112, boxstyle='round,pad=0,rounding_size=8',
                                     facecolor='none', edgecolor=gc, lw=2.4))
        txt(hdr, 1310, 80, grade.get('grade', '?'), 64, 'ExtraBold', gc, ha='center', va='center')
        txt(hdr, 1384, 46, 'LSO GRADE', 15, 'Bold', MUTED, va='center')
        txt(hdr, 1384, 84, f"{grade.get('score', 0):.1f} / 100", 32, 'ExtraBold', INK, va='center')
        extra = f'WIRE {wire}' if wire else label
        if grade.get('kind') == 'bolter':
            extra = 'BOLTER'
        if grade.get('kind') == 'waveoff' or grade.get('waveoff_reason'):
            extra = 'WAVED OFF'
        txt(hdr, 1384, 118, f'{extra}', 17, 'Bold', gc if wire else color, va='center')
    else:
        hdr.add_patch(FancyBboxPatch((1296, 34), 286, 88, boxstyle='round,pad=0,rounding_size=8',
                                     facecolor='none', edgecolor=color, lw=2.2))
        txt(hdr, 1439, 58, 'RESULT', 15, 'Bold', MUTED, ha='center', va='center')
        txt(hdr, 1439, 94, label, 34 if len(label) < 12 else 27, 'ExtraBold', color, ha='center', va='center')
    hdr.plot([18, W - 18], [148, 148], color=EDGE, lw=1.2)

    # ------------------------------------------------------------ headline tiles (judged against the grading windows)
    pr = P['RAMP']
    gs = GT['stern']
    wo = GT['waveoff']
    groove_len = (STERN_M - P['GROOVE']['fore']) * FT if P['GROOVE'] else None
    dw_abeam = -P['TURN']['right_ft'] if P['TURN'] else None
    tiles = [
        ('HEIGHT OVER RAMP', fmt(pr['h'] if pr else None, ' ft'), 'window 0–40 ft above deck',
         window_col(pr['h'] if pr else None, *gs['above_deck'], wo['low'], wo['high'])),
        ('AIRSPEED AT RAMP' if T['have_air'] else 'CLOSURE AT RAMP',
         fmt(pr['air'] if pr and T['have_air'] else (pr['closure'] if pr else None), ' kt'),
         'window 70–90 kt' if T['have_air'] else 'relative to ship',
         window_col(pr['air'], *gs['kt'], None, wo['kt']) if pr and T['have_air'] else MUTED),
        ('LINEUP AT RAMP', side(pr['line'] if pr else None), 'within 20 ft',
         window_col(abs(pr['line']) if pr else None, 0, gs['lineup_ft'], None, wo['lineup_ft'])),
        ('GROOVE LENGTH', dist(groove_len), f"window {span_txt(*GT['groove']['astern_ft'])}",
         window_col(groove_len, *GT['groove']['astern_ft'], 150, 900)),
        ('DOWNWIND ABEAM', dist(dw_abeam), f"window {span_txt(*GT['downwind']['abeam_ft'])}",
         window_col(dw_abeam, *GT['downwind']['abeam_ft'], 2250, 4350)),
        ('WIRE', (f'#{shown_wire}' if shown_wire else ('BOLTER' if data.get('result') == 'bolter_graded' else
                  ('WAVED OFF' if data.get('result') == 'waveoff_graded' else '—'))),
         ('from the LSO grade' if wire else ('estimated from the stop' if wire_est else
          ('no wire caught' if data.get('result') in ('bolter_graded', 'waveoff_graded') else 'not detected'))),
         (G_OK if shown_wire and WIRE_PENALTY[shown_wire - 1] == 0 else (G_WARN if shown_wire else MUTED))),
    ]
    x = 18
    for title, value, unit, col in tiles:
        ax = fig.add_axes(R(x, 164, 252, 96))
        ax.set_axis_off()
        ax.add_patch(FancyBboxPatch((0.01, 0.02), 0.98, 0.96, boxstyle='round,pad=0,rounding_size=0.06',
                                    transform=ax.transAxes, facecolor=PANEL, edgecolor=GRID, lw=1.2))
        ax.add_patch(Rectangle((0.01, 0.02), 0.024, 0.96, transform=ax.transAxes,
                               facecolor=col if col != MUTED else GOLD, edgecolor='none'))
        txt(ax, 0.08, 0.80, title, 15, 'Bold', GOLD, va='center', transform=ax.transAxes)
        txt(ax, 0.08, 0.47, value, 31 if len(value) < 13 else 24, 'ExtraBold',
            INK if col == MUTED else col, va='center', transform=ax.transAxes)
        txt(ax, 0.08, 0.15, unit, 13, 'Medium', MUTED, va='center', transform=ax.transAxes)
        x += 265

    # ------------------------------------------------------------ 1. the pass (plan, whole circuit)
    panel(fig, 18, 276, 1564, 530, 'THE PASS', 'seen from above • ship moving right • port side up • '
          'dashed lanes and gates are the grading windows')
    pv = fig.add_axes(R(30, 322, 1540, 474))
    pv.set_facecolor(PANEL)
    pv.set_axis_off()
    upto = (A['land'] if A['land'] is not None else t_end) + 3
    t_first = max(T['t'][0], A['brk'] - 25) if A['brk'] is not None else T['t'][0]
    m = (T['t'] <= upto) & (T['t'] >= t_first)
    X, Y = T['fore'][m], -T['right'][m]
    dw_lo, dw_hi = (v / FT for v in GT['downwind']['abeam_ft'])
    statics = []
    in_lo, in_hi = (v / FT for v in GT['initial']['abeam_ft'])
    brk_x = BOW_M + GT['upwind']['break_past_bow_ft'] / FT
    pad = 60
    x0 = min(X.min(), STERN_M - 700 / FT) - pad
    x1 = max(X.max(), BOW_M) + pad
    y0 = min(Y.min(), -in_hi if A['brk'] is not None else -40) - pad * 1.8
    y1 = max(Y.max(), dw_hi if A['downwind'] is not None else 40) + pad
    ratio = 1540 / 474
    if (x1 - x0) / (y1 - y0) < ratio:
        c, half = (x0 + x1) / 2, (y1 - y0) * ratio / 2
        x0, x1 = c - half, c + half
    else:
        c, half = (y0 + y1) / 2, (x1 - x0) / ratio / 2
        y0, y1 = c - half, c + half
    pv.set_xlim(x0, x1)
    pv.set_ylim(y0, y1)
    pv.set_aspect('equal')
    span = x1 - x0
    # Initial lane (starboard), break gate, downwind lane (port), base-turn window, groove gate.
    if A['brk'] is not None:
        xs = [STERN_M - 300, brk_x + 150]
        dashed(pv, xs, [-in_lo] * 2, G_WARN, 1.3, z=2)
        dashed(pv, xs, [-in_hi] * 2, G_WARN, 1.3, z=2)
        dashed(pv, xs, [-(in_lo + in_hi) / 2] * 2, G_OK, 1.3, z=2)
        statics.append((f"INITIAL {span_txt(*GT['initial']['abeam_ft'])}", [(xa, yy, sd) for yy, sd in ((-in_hi, -1), (-in_lo, 1))
                        for xa in np.linspace(STERN_M - 250, brk_x - 50, 6)]))
        if x0 < brk_x < x1:
            dashed(pv, [brk_x, brk_x], [-in_hi - 60, dw_hi + 40], G_WARN, 1.3, z=2)
            statics.append((f"BREAK NO EARLIER • {dist(GT['upwind']['break_past_bow_ft'])} past the bow",
                            [(brk_x, y, d) for y in (-CL_M + 0.35 * (dw_hi + in_hi), -CL_M, -CL_M + 0.7 * (dw_hi + in_hi))
                             for d in (2, -2)]))
    if A['downwind'] is not None:
        xs = [STERN_M - 700, BOW_M + 400]
        dashed(pv, xs, [dw_lo] * 2, G_WARN, 1.3, z=2)
        dashed(pv, xs, [dw_hi] * 2, G_WARN, 1.3, z=2)
        dashed(pv, xs, [(dw_lo + dw_hi) / 2] * 2, G_OK, 1.3, z=2)
        for xg in (STERN_M, BOW_M):
            dashed(pv, [xg, xg], [dw_lo - 40, dw_hi + 40], G_OK, 1.3, z=2)
        statics.append((f"DOWNWIND {span_txt(*GT['downwind']['abeam_ft'])}  •  base turn between the marks",
                        [(xa, yy, sd) for yy, sd in ((dw_hi, 1), (dw_lo, -1))
                         for xa in np.linspace(STERN_M - 600, BOW_M + 300, 6)]))
    for d_ft, col in ((450, G_WARN), (600, G_WARN), (525, G_OK)):
        xg = STERN_M - d_ft / FT
        dashed(pv, [xg, xg], [-PORT_EDGE_FT / FT - 10, -PORT_EDGE_FT / FT + 150], col, 1.3, z=2)
    statics.append((f"GROOVE {span_txt(*GT['groove']['astern_ft'])}", [(STERN_M - 525 / FT, -PORT_EDGE_FT / FT - 10, -1),
                                          (STERN_M - 525 / FT, -PORT_EDGE_FT / FT + 150, 1)]))
    lineup_fan(pv, 700 / FT)
    carrier_plan(pv)
    if A['turn'] is not None:
        early = T['t'][m] <= A['turn']
        track(pv, X[early], Y[early], lw=2.6, color=SOFT)
        late = np.where(~early)[0]
        if len(late):
            i0 = max(late[0] - 1, 0)
            track(pv, X[i0:], Y[i0:])
    else:
        track(pv, X, Y)
    for frac in (0.1, 0.3, 0.5, 0.7, 0.88):
        i = int((len(X) - 2) * frac)
        pv.annotate('', xy=(X[i + 1], Y[i + 1]), xytext=(X[i], Y[i]),
                    arrowprops=dict(arrowstyle='-|>', color=INK, lw=0, mutation_scale=20), zorder=7)

    # ---- label placement: every label goes to a spot clear of the flight path, markers and other labels
    pv.apply_aspect()
    to_px = pv.transData.transform
    to_data = pv.transData.inverted().transform
    box = pv.get_window_extent()
    dense_t = np.linspace(T['t'][m][0], T['t'][m][-1], len(X) * 4)
    path_px = to_px(np.column_stack([np.interp(dense_t, T['t'][m], X), np.interp(dense_t, T['t'][m], Y)]))
    ship_px = to_px(np.array([[STERN_M, -PORT_EDGE_FT / FT - 10], [BOW_M, -G_STBD_FT / FT + 10]]))
    taken = [(min(ship_px[:, 0]), min(ship_px[:, 1]), max(ship_px[:, 0]), max(ship_px[:, 1]))]
    center = path_px.mean(axis=0)
    # Lanes and gates: soft obstacles (labels avoid them when there is room).
    soft = []
    def soft_line(xs, ys):
        soft.append(to_px(np.column_stack([np.linspace(xs[0], xs[1], 60), np.linspace(ys[0], ys[1], 60)])))
    if A['brk'] is not None:
        for yy in (-in_lo, -in_hi, -(in_lo + in_hi) / 2):
            soft_line([STERN_M - 300, brk_x + 150], [yy, yy])
        soft_line([brk_x, brk_x], [-in_hi - 60, dw_hi + 40])
    if A['downwind'] is not None:
        for yy in (dw_lo, dw_hi, (dw_lo + dw_hi) / 2):
            soft_line([STERN_M - 700, BOW_M + 400], [yy, yy])
    soft_px = np.vstack(soft) if soft else np.zeros((0, 2))
    gate = to_px(np.array([[STERN_M - 600 / FT, -PORT_EDGE_FT / FT - 10], [STERN_M - 450 / FT, -PORT_EDGE_FT / FT + 150]]))

    def text_size(text, size):
        from matplotlib.textpath import TextPath
        fp = F['Bold'].copy()
        fp.set_size(size)
        lines = text.split('\n')
        w = max(TextPath((0, 0), ln, prop=fp).get_extents().width for ln in lines) * 100 / 72
        return w, size * 100 / 72 * 1.25 * len(lines)

    def clash(b, pad=5):
        a0, b0, a1, b1 = b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad
        if a0 < box.x0 + 4 or a1 > box.x1 - 4 or b0 < box.y0 + 4 or b1 > box.y1 - 4:
            return 1000
        hits = int(np.sum((path_px[:, 0] > a0) & (path_px[:, 0] < a1) & (path_px[:, 1] > b0) & (path_px[:, 1] < b1)))
        hits += 0 if nonlocal_flag[0] else 0.3 * int(np.sum((soft_px[:, 0] > a0) & (soft_px[:, 0] < a1) & (soft_px[:, 1] > b0) & (soft_px[:, 1] < b1)))
        for t0, u0, t1, u1 in taken:
            if a0 < t1 and t0 < a1 and b0 < u1 and u0 < b1:
                hits += 50
        return hits

    def leader_hits(anchor, cx, cy, b):
        """Leader lines must not run through other labels."""
        if anchor is None:
            return 0
        hits = 0
        for k in np.linspace(0.12, 0.95, 12):
            px, py = anchor[0] + (cx - anchor[0]) * k, anchor[1] + (cy - anchor[1]) * k
            if b[0] <= px <= b[2] and b[1] <= py <= b[3]:
                continue
            for t0, u0, t1, u1 in taken:
                if t1 - t0 > 20 and t0 - 2 < px < t1 + 2 and u0 - 2 < py < u1 + 2:
                    hits += 1
                    break
        return 40 * hits

    def best(cands, w, h, anchor=None):
        scored = []
        for i, (cx, cy) in enumerate(cands):
            b = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
            scored.append((clash(b) + leader_hits(anchor, cx, cy, b), i, cx, cy, b))
            if not nonlocal_flag[0]:
                g = (min(gate[:, 0]), min(gate[:, 1]), max(gate[:, 0]), max(gate[:, 1]))
                if b[0] < g[2] and g[0] < b[2] and b[1] < g[3] and g[1] < b[3]:
                    scored[-1] = (scored[-1][0] + 60,) + scored[-1][1:]
            if scored[-1][0] < 1:
                break
        return min(scored)

    def plan_label(key, text, col, dx=None, dy=None):
        p = P[key]
        if not p:
            return
        px, py = p['fore'], -p['right_ft'] / FT
        marker(pv, px, py, col, 85)
        ax_, ay_ = to_px((px, py))
        taken.append((ax_ - 8, ay_ - 8, ax_ + 8, ay_ + 8))
        w, h = text_size(text, 14)
        inward = math.atan2(center[1] - ay_, center[0] - ax_)
        angles = sorted(np.radians(np.arange(0, 360, 30)), key=lambda a: abs(math.remainder(a - inward, 2 * math.pi)))
        cands = [(ax_ + (r + w / 2 * abs(math.cos(a))) * math.cos(a), ay_ + (r + h / 2 * abs(math.sin(a))) * math.sin(a))
                 for r in (40, 70, 110, 160, 220, 300) for a in angles]
        _, _, cx, cy, b = best(cands, w, h, (ax_, ay_))
        taken.append(b)
        tx, ty = to_data((cx, cy))
        callout(pv, px, py, text, tx - px, ty - py, col, 14)

    nonlocal_flag = [False]

    def place_statics():
        nonlocal_flag[0] = True
        for text, anchors in statics:
            w, h = text_size(text, 13)
            cands = []
            for axd, ayd, side in anchors:
                qx, qy = to_px((axd, ayd))
                if abs(side) == 2:     # beside a vertical gate
                    cands.append((qx + np.sign(side) * (w / 2 + 8), qy))
                else:                  # above / below a lane or gate end
                    cands.append((qx + w / 2, qy + side * (h / 2 + 6)))
                    cands.append((qx - w / 2, qy + side * (h / 2 + 6)))
            score, _, cx, cy, b = best(cands, w, h)
            if score >= 1 and text.startswith('GROOVE'):   # the gate label may sit a little further out
                qx, qy = to_px(anchors[0][:2])
                ring = [(qx + r * math.cos(a), qy + r * math.sin(a))
                        for r in (40, 80, 130, 190) for a in np.radians(np.arange(0, 360, 30))]
                score2, _, cx2, cy2, b2 = best(ring, w, h)
                if score2 < score:
                    score, cx, cy, b = score2, cx2, cy2, b2
            if score >= 1000:
                continue
            taken.append(b)
            tx, ty = to_data((cx, cy))
            txt(pv, tx, ty, text, 13, 'Bold', '#7a8f99', ha='center', va='center', zorder=3,
                bbox=dict(facecolor=PANEL, edgecolor='none', pad=1))

    def kt(p):
        return f" • {p['air']:.0f} kt" if p and p.get('air') is not None else ''

    if P['ABEAM']:
        p = P['ABEAM']
        plan_label('ABEAM', f"INITIAL ABEAM {p['msl']:.0f} ft{kt(p)} • {dist(p['right_ft'])} out", SOFT, 0, -0.1)
    if P['BREAK']:
        p = P['BREAK']
        plan_label('BREAK', f"BREAK {dist((p['fore'] - BOW_M) * FT)} past bow", SOFT, 0.03, -0.1)
    if P['TURN']:
        p = P['TURN']
        plan_label('TURN', f"BASE TURN {p['msl']:.0f} ft{kt(p)} • {dist(-p['right_ft'])} abeam", GOLD, 0.06, -0.08)
    if P['90']:
        plan_label('90', f"THE 90  {P['90']['h']:.0f} ft", GOLD, -0.07, 0.06)
    if P['GROOVE']:
        plan_label('GROOVE', f"GROOVE  {dist(groove_len)} astern", GOLD, -0.08, -0.09)
    for ev in CFG:
        plan_label(ev['key'], ev['label'], CFG_COL)
    for ev in CFG_MISSING:
        plan_label(ev['key'], ev['label'], G_BAD)
    place_statics()
    if P['TD']:
        marker(pv, P['TD']['fore'], -P['TD']['right_ft'] / FT, TD_COL, 140, 'X')
    if SIG:
        marker(pv, SIG['fore'], -SIG['right'], SIG['col'], 120, 'D', z=10)

    # ------------------------------------------------------------ shared time axis
    tt = T['t'] - t_end
    sel = (T['t'] <= t_end + 2.0) & (T['t'] >= t_first)
    xmin, xmax = float(t_first - t_end), (2.0 if A['touch'] is not None else 0.5)
    if data.get('result') in ('bolter_graded', 'waveoff_graded') and A['touch'] is not None:
        xmax = min(6.0, float(T['t'][-1] - t_end) + 0.5)
        sel = (T['t'] <= t_end + xmax) & (T['t'] >= t_first)
    phases = [('INITIAL / UPWIND', t_first, A['brk']), ('BREAK', A['brk'], A['downwind']),
              ('DOWNWIND', A['downwind'], A['turn']), ('BASE TURN', A['turn'], A['level']),
              ('GROOVE', A['level'], A['end'])]

    def phase_mask(a0, a1):
        if a0 is None or a1 is None:
            return np.zeros(len(T['t']), bool)
        return (T['t'] >= a0) & (T['t'] <= a1)

    up_m = phase_mask(t_first, A['brk']) if A['brk'] is not None else np.zeros(len(T['t']), bool)
    dw_m = phase_mask(A['downwind'], A['turn'])
    ap_m = phase_mask(A['turn'], A['end'])
    k_ap = np.clip(T['to_ramp'] / max(s_turn, 1.0), 0, 1)

    def bands(ax, lines):
        for y, col, lw in lines:
            dashed(ax, tt, y, col, lw)

    def phase_bands(ax):
        for i, (lab, a0, a1) in enumerate(phases):
            if a0 is None or a1 is None or a1 <= a0:
                continue
            p0, p1 = max(a0 - t_end, xmin), a1 - t_end
            if i % 2:
                ax.axvspan(p0, p1, color='#10293b', zorder=0, lw=0)
            if (p1 - p0) / (xmax - xmin) > 0.07:
                txt(ax, (p0 + p1) / 2, 0.97, lab, 13, 'Bold', '#6f90a3', ha='center', va='top', zorder=4,
                    transform=ax.get_xaxis_transform())

    def time_axis(ax):
        ax.set_xlim(xmin, xmax)
        ax.xaxis.set_major_locator(matplotlib.ticker.MultipleLocator(10 if xmax - xmin <= 130 else 20))
        ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(
            lambda v, _: ('TD' if A['touch'] is not None else 'END') if abs(v) < 1e-6 else (f'{v:.0f} s' if v < 0 else '')))

    def window_lines(mask, lo, hi, red_lo, red_hi):
        target = (lo + hi) / 2
        out = [(np.where(mask, target, np.nan), G_OK, 1.8),
               (np.where(mask, lo, np.nan), G_WARN, 1.5), (np.where(mask, hi, np.nan), G_WARN, 1.5)]
        if red_lo is not None:
            out.append((np.where(mask, red_lo, np.nan), G_BAD, 1.4))
        if red_hi is not None:
            out.append((np.where(mask, red_hi, np.nan), G_BAD, 1.4))
        return out

    def signal_line(ax, label=True, top=False):
        if not SIG:
            return
        ax.axvline(SIG['x'], color=SIG['col'], lw=1.8, ls=(0, (2, 2)), zorder=5)
        if label:
            text = SIG['label']
            if SIGNAL_LABELS == 'detailed' and A['touch'] is not None and SIG['x'] < 0:
                text += f"  {-SIG['x']:.1f} s before touchdown"
            high = top and SIGNAL_LABELS == 'simple'     # clear of the track as it comes down to the deck
            ax.annotate(text, xy=(SIG['x'], 0.80 if high else 0.05), xycoords=ax.get_xaxis_transform(),
                        xytext=(-6, 0), textcoords='offset points', fontproperties=F['Bold'], fontsize=13,
                        color=SIG['col'], ha='right', va='bottom', zorder=10, bbox=dict(facecolor=PANEL, edgecolor='none', pad=1))

    def dot(ax, key, val, col, fmt_s):
        p = P[key]
        if p and val is not None:
            marker(ax, p['t'] - t_end, val, col, 75)
            right = p['t'] - t_end > xmax - 0.12 * (xmax - xmin)
            ax.annotate(fmt_s, xy=(p['t'] - t_end, val), xytext=(-8 if right else 8, 8), textcoords='offset points',
                        fontproperties=F['Bold'], fontsize=14, color=col, ha='right' if right else 'left',
                        va='bottom', zorder=10,
                        bbox=dict(facecolor=PANEL, edgecolor='none', pad=1))

    # ------------------------------------------------------------ 2. altitude (what the grader scores)
    panel(fig, 18, 820, 1564, 276, 'ALTITUDE', 'feet above the sea, as graded • deck at 69 ft • seconds before touchdown')
    hx = plot_ax(fig, 76, 864, 1488, 196)
    a_up, a_dw = GT['upwind']['alt'], GT['downwind']['alt']
    md = GT['max_alt_dev']
    lines = window_lines(up_m, *a_up, sum(a_up) / 2 - md, sum(a_up) / 2 + md)
    lines += window_lines(dw_m, *a_dw, sum(a_dw) / 2 - md, sum(a_dw) / 2 + md)
    # Base turn and groove: from the downwind window to the stern-crossing window (0-40 ft above deck).
    st_lo, st_hi = G_DECK_FT + gs['above_deck'][0], G_DECK_FT + gs['above_deck'][1]
    lerp = lambda a, b: np.where(ap_m, b + (a - b) * k_ap, np.nan)
    lines += [(lerp(sum(a_dw) / 2, (st_lo + st_hi) / 2), G_OK, 1.8), (lerp(a_dw[0], st_lo), G_WARN, 1.5),
              (lerp(a_dw[1], st_hi), G_WARN, 1.5), (lerp(a_dw[1] + 50, G_DECK_FT + wo['high']), G_BAD, 1.4),
              (lerp(a_dw[0] - 50, G_DECK_FT + wo['low']), G_BAD, 1.4)]
    bands(hx, lines)
    hx.axhline(G_DECK_FT, color=SHIP_EDGE, lw=1.4, zorder=2)
    hx.axhspan(-50, G_DECK_FT, color='#0f2433', zorder=0, lw=0)
    txt(hx, xmin + 0.005 * (xmax - xmin), G_DECK_FT - 4, 'DECK 69 ft', 12, 'Bold', SHIP_EDGE, va='top', zorder=4)
    track(hx, tt[sel], T['msl'][sel])
    top = max(a_up[1] + md + 30, float(np.nanmax(T['msl'][sel])) * 1.18)
    hx.set_ylim(30, top)
    time_axis(hx)
    hx.yaxis.set_major_locator(matplotlib.ticker.MultipleLocator(100))
    hx.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f'{v:.0f} ft'))
    style_ticks(hx)
    phase_bands(hx)
    signal_line(hx, top=True)
    for i, ev in enumerate(sorted(CFG, key=lambda e: e['t'])):
        x, y = ev['t'] - t_end, P[ev['key']]['msl']
        if x < xmin:
            continue
        hx.scatter([x], [y], s=90, marker='v', color=CFG_COL, edgecolor='#02080c', linewidth=1.2, zorder=9)
        hx.annotate(ev['label'], xy=(x, y), xytext=(0, 14 + 17 * (i % 2)), textcoords='offset points',
                    ha='center', va='bottom', fontproperties=F['Bold'], fontsize=12, color=CFG_COL, zorder=10,
                    bbox=dict(facecolor=PANEL, edgecolor='none', pad=1))
    if P['ABEAM']:
        dot(hx, 'ABEAM', P['ABEAM']['msl'], window_col(P['ABEAM']['msl'], *a_up), f"{P['ABEAM']['msl']:.0f}")
    if P['TURN']:
        dot(hx, 'TURN', P['TURN']['msl'], window_col(P['TURN']['msl'], *a_dw), f"{P['TURN']['msl']:.0f}")
    if pr:
        dot(hx, 'RAMP', pr['msl'], window_col(pr['h'], *gs['above_deck'], wo['low'], wo['high']),
            f"{pr['h']:.0f} over deck")

    # ------------------------------------------------------------ 3. airspeed
    have_air = T['have_air']
    panel(fig, 18, 1110, 1564, 236, 'AIRSPEED' if have_air else 'SPEED OVER THE SHIP',
          'knots, as graded (initial 115–125, downwind 90–110, LSO on-speed 80–90, stern 70–90, wave-off over 95)'
          if have_air else 'airspeed needs recorder v0.4.2 or later in the mission • showing speed relative to the ship')
    sx = plot_ax(fig, 76, 1154, 1488, 158)
    if have_air:
        k_up, k_dw = GT['upwind']['kt'], GT['downwind']['kt']
        mk = GT['max_kt_dev']
        lines = window_lines(up_m, *k_up, sum(k_up) / 2 - mk, sum(k_up) / 2 + mk)
        lines += window_lines(dw_m, *k_dw, sum(k_dw) / 2 - mk, sum(k_dw) / 2 + mk)
        lines += window_lines(ap_m, *GT['groove']['lso_kt'], None, wo['kt'])
        bands(sx, lines)
        ys = T['airspeed']
        lo = min(60.0, np.nanmin(ys[sel]) - 5)
        hi = max(160.0, np.nanmax(ys[sel]) + 12)
        if P['ABEAM'] and P['ABEAM']['air'] is not None:
            dot(sx, 'ABEAM', P['ABEAM']['air'], window_col(P['ABEAM']['air'], *k_up), f"{P['ABEAM']['air']:.0f}")
        if P['TURN'] and P['TURN']['air'] is not None:
            dot(sx, 'TURN', P['TURN']['air'], window_col(P['TURN']['air'], *k_dw), f"{P['TURN']['air']:.0f}")
        if pr and pr['air'] is not None:
            dot(sx, 'RAMP', pr['air'], window_col(pr['air'], *gs['kt'], None, wo['kt']), f"{pr['air']:.0f}")
    else:
        ys = T['closure']
        lo, hi = max(0.0, np.nanpercentile(ys[sel], 2) - 8), np.nanpercentile(ys[sel], 98) + 8
    track(sx, tt[sel], ys[sel], lw=2.8)
    sx.set_ylim(lo, hi)
    time_axis(sx)
    sx.yaxis.set_major_locator(matplotlib.ticker.MultipleLocator(20 if hi - lo > 70 else 10))
    sx.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f'{v:.0f} kt'))
    style_ticks(sx)
    phase_bands(sx)
    signal_line(sx)
    if show_cfg['flaps'] and T.get('have_cfg') and np.isfinite(T['flaps'][sel]).any():
        # Flap position as a band along the bottom (full flaps = 10 % of the panel height).
        band = matplotlib.transforms.blended_transform_factory(sx.transData, sx.transAxes)
        fv = np.nan_to_num(T['flaps'][sel], nan=0.0)
        sx.fill_between(tt[sel], 0, fv * 0.10, transform=band, color=CFG_COL, alpha=0.55, lw=0, zorder=4)
        sx.plot(tt[sel], fv * 0.10, transform=band, color=CFG_COL, lw=1.4, zorder=4)
        sx.text(0.004, 0.115, 'FLAPS', transform=sx.transAxes, fontproperties=F['Bold'], fontsize=11,
                color=CFG_COL, va='bottom', zorder=10)

    # ------------------------------------------------------------ 4. ramp (side)
    td_past = (P['TD']['fore'] - STERN_M) * FT if P['TD'] else None
    panel(fig, 18, 1360, 772, 300, 'RAMP', 'side view • approach from the left • height above deck')
    rx = plot_ax(fig, 64, 1404, 712, 222)
    rmin = -max(250.0, (td_past or 0) + 60)
    near = (T['t'] <= t_end + 0.01) & (T['to_ramp'] <= 900) & (T['to_ramp'] >= rmin)
    s_line = np.linspace(0, 900, 100)
    kk = np.clip(s_line / max(s_turn, 1.0), 0, 1)
    dwc = sum(a_dw) / 2 - G_DECK_FT
    for a, b, col, lw in ((dwc, 20, G_OK, 1.8), (a_dw[0] - G_DECK_FT, 0, G_WARN, 1.5),
                          (a_dw[1] - G_DECK_FT, 40, G_WARN, 1.5), (a_dw[1] + 50 - G_DECK_FT, wo['high'], G_BAD, 1.4),
                          (a_dw[0] - 50 - G_DECK_FT, wo['low'], G_BAD, 1.4)):
        dashed(rx, s_line, b + (a - b) * kk, col, lw)
    rx.fill_between([rmin - 50, 0, 18], [-55, -55, -55], [0, 0, -6], color=SHIP, zorder=2, lw=0)
    rx.plot([rmin - 50, 0], [0, 0], color=SHIP_EDGE, lw=1.2, zorder=2)
    track(rx, T['to_ramp'][near], T['h'][near])
    if pr:
        col = window_col(pr['h'], *gs['above_deck'], wo['low'], wo['high'])
        marker(rx, 0, pr['h'], col)
        callout(rx, 0, pr['h'], f"over the ramp {pr['h']:.0f} ft", 170, 34, col)
    if SIG and rmin <= SIG['s'] <= 900:
        marker(rx, SIG['s'], SIG['h'], SIG['col'], 120, 'D', z=10)
        sig_text = SIG['label'] if SIGNAL_LABELS == 'simple' else f"{SIG['label']} {dist(SIG['s'])} astern, {SIG['h']:.0f} ft up"
        callout(rx, SIG['s'], SIG['h'], sig_text
                + (f" • {SIG['reason'].lower()}" if SIG['reason'] and SIGNAL_LABELS == 'detailed' else ''),
                *((40, -24) if SIGNAL_LABELS == 'simple' else (330, 40)), SIG['col'], 14)
    if P['TD']:
        marker(rx, P['TD']['s'], max(P['TD']['h'], 0), TD_COL, 140, 'X')
        callout(rx, P['TD']['s'], max(P['TD']['h'], 0), f'touchdown {dist(td_past)} past', 40, -30, INK, 14)
    rx.set_xlim(900, rmin)   # approach from the left, flowing into the deck view
    rx.set_ylim(-55, 90)
    rx.yaxis.set_major_locator(matplotlib.ticker.MultipleLocator(20))
    rx.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f'{v:.0f} ft' if v >= 0 else ''))
    if DIST_UNITS == 'yards':
        rx.xaxis.set_major_locator(matplotlib.ticker.MultipleLocator(150))   # every 50 yd
    rx.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: dist(v) if v > 0 else ''))
    style_ticks(rx)

    # ------------------------------------------------------------ 5. deck (top) with wires
    panel(fig, 810, 1360, 772, 300, 'DECK', 'top view • lineup and wires (1–8 no penalty, 9–15 long)')
    dk = fig.add_axes(R(822, 1404, 748, 236))
    dk.set_facecolor(PANEL)
    dk.set_axis_off()
    dx0 = STERN_M - 240 / FT
    dx1 = max(WIRES_M[-1] + 20, (P['STOP']['fore'] + 15) if P['STOP'] else 0, (P['TD']['fore'] + 15) if P['TD'] else 0)
    dk.set_xlim(dx0, dx1)
    yr = (dx1 - dx0) * 236 / 748 / 2
    dk.set_ylim(-yr - CL_M * -1 * 0, yr)
    dk.set_aspect('equal')
    lineup_fan(dk, 240 / FT)
    carrier_plan(dk)
    for i, wx in enumerate(WIRES_M):
        col = '#cfd8dc' if WIRE_PENALTY[i] == 0 else ('#f2c94c' if WIRE_PENALTY[i] < 4 else '#ff8f7a')
        lw = 1.3
        if shown_wire == i + 1:
            col, lw = GOLD, 3.2
        dk.plot([wx, wx], [-(G_STBD_FT / FT) + 3, -(PORT_EDGE_FT / FT) - 3], color=col, lw=lw, zorder=6)
        if i in (0, 7, 8, 14) or shown_wire == i + 1:
            txt(dk, wx, -(PORT_EDGE_FT / FT) + 1, str(i + 1), 12, 'Bold', col, ha='center', va='bottom', zorder=7)
    fin = (T['t'] <= (A['stop'] or (t_end + (4 if data.get('result') == 'bolter_graded' else 0))) + 0.6) \
        & (T['fore'] > dx0 - 20) & (T['fore'] < dx1 + 50)
    track(dk, T['fore'][fin], -T['right'][fin], lw=2.8)
    if pr:
        col = window_col(abs(pr['line']), 0, gs['lineup_ft'], None, wo['lineup_ft'])
        marker(dk, STERN_M, -pr['right_ft'] / FT, col, 90)
        callout(dk, STERN_M, -pr['right_ft'] / FT, f"ramp: {side(pr['line']).lower()}", -22, -16, col, 14)
    if P['TD']:
        marker(dk, P['TD']['fore'], -P['TD']['right_ft'] / FT, TD_COL, 140, 'X')
    if P['STOP']:
        marker(dk, P['STOP']['fore'], -P['STOP']['right_ft'] / FT, INK, 90, 's')
    if SIG and dx0 + 4 <= SIG['fore'] <= dx1 and abs(SIG['right']) <= yr - 4:
        # Only when the call falls inside the deck view; further out it is on the ramp and time panels.
        marker(dk, SIG['fore'], -SIG['right'], SIG['col'], 110, 'D', z=10)
        callout(dk, SIG['fore'], -SIG['right'], SIG['label'] if SIGNAL_LABELS == 'simple'
                else f"{SIG['label']} {dist(SIG['s'])} astern", 14, 11, SIG['col'], 14)
    if shown_wire:
        wx = WIRES_M[shown_wire - 1]
        callout(dk, wx, -(G_STBD_FT / FT) + 3, f"WIRE {shown_wire}" + ('' if wire else ' (est.)'), 0, -9, GOLD, 15)

    # ------------------------------------------------------------ 6. LSO grade (GTFreeFlyer script)
    gy = 1676
    gp = panel(fig, 18, gy, 1564, grade_h, 'LSO GRADE',
               "GTFreeFlyer's WWII Carrier Recovery script" if grade else None)
    if grade:
        cond = '   •   '.join(grade.get('conditions', [])[:2])
        txt(gp, 300, 20, cond, 14, 'Medium', MUTED, va='center')
        colw = 1564 / 2
        for i, sec in enumerate(sections):
            col_i, row_i = i % 2, i // 2
            bx, by = 24 + col_i * colw, 62 + row_i * 74
            pts = float(sec.get('points') or 0)
            bad = [it for it in sec.get('items', []) if float(it.get('points') or 0) < 0
                   or any(k in it.get('text', '') for k in ('wire', 'Waved', 'Bolter', 'Reason', 'Skipped'))]
            ok = pts == 0 and not any('Waved' in it.get('text', '') or 'Bolter' in it.get('text', '') for it in bad)
            gp.add_patch(Rectangle((bx - 8, by - 6), colw - 32, 66, facecolor='#0f283a' if row_i % 2 == 0 else PANEL,
                                   edgecolor='none'))
            txt(gp, bx, by + 12, sec.get('name', '').title(), 17, 'Bold', GOLD, va='center')
            score_col = G_OK if ok else (G_WARN if pts > -4 else G_BAD)
            if ok:
                gp.text(bx + colw - 54, by + 12, '✓', fontproperties=font_manager.FontProperties(
                    family='DejaVu Sans', weight='bold'), fontsize=18, color=score_col, ha='right', va='center')
            else:
                txt(gp, bx + colw - 54, by + 12, f'{pts:+.1f}', 18, 'ExtraBold', score_col, ha='right', va='center')
            detail = ' • '.join(it['text'] for it in bad[:2]) if bad else (sec['items'][0]['text'] if sec.get('items') else '')
            if len(detail) > 92:
                detail = detail[:90] + '…'
            txt(gp, bx, by + 40, detail, 14, 'Medium', INK if bad else MUTED, va='center')
    else:
        txt(gp, 24, 66, 'No LSO grade for this recovery. Run GTFreeFlyer\'s WWII Carrier Recovery script in the mission '
            'to have the grade, score and deductions added here.', 15, 'Medium', MUTED, va='center')

    # ------------------------------------------------------------ legend
    ly = gy + grade_h + 14
    lg = fig.add_axes(R(18, ly, 1564, 110))
    lg.set_axis_off()
    lg.set_xlim(0, 1564)
    lg.set_ylim(110, 0)
    lg.add_patch(FancyBboxPatch((2, 3), 1560, 104, boxstyle='round,pad=0,rounding_size=8',
                                facecolor=PANEL, edgecolor=GRID, lw=1.2))
    xx = 28
    def legend_w(text):
        fp_ = F['SemiBold'].copy()
        fp_.set_size(15)
        return TextPath((0, 0), text, prop=fp_).get_extents().width * 100 / 72

    for col, lab in ((G_OK, 'target'), (G_WARN, 'no-deduction edge'),
                     (G_BAD, 'max deduction / wave-off')):
        lg.plot([xx, xx + 46], [32, 32], color=col, lw=2, ls=(0, (5, 4)))
        txt(lg, xx + 56, 32, lab, 15, 'SemiBold', INK, va='center')
        xx += 56 + legend_w(lab) + 30
    lg.plot([xx, xx + 46], [32, 32], color=INK, lw=3.2)
    txt(lg, xx + 56, 32, 'your pass', 15, 'SemiBold', INK, va='center')
    xx += 56 + legend_w('your pass') + 26
    marks = []
    if SIG:
        marks.append(('D', SIG['col'], f"LSO {SIG['label'].lower()}", 90))
    if P['TD']:
        marks.append(('X', TD_COL, 'touchdown', 120))
    if P['STOP']:
        marks.append(('s', INK, 'stopped', 80))
    if CFG:
        marks.append(('v', CFG_COL, 'gear/flaps/hook', 90))
    for mk, mcol, lab, size in marks:
        lg.scatter([xx + 8], [32], s=size, marker=mk, color=mcol, edgecolor='#02080c', linewidth=1.5)
        txt(lg, xx + 24, 32, lab, 15, 'SemiBold', INK, va='center')
        xx += 24 + legend_w(lab) + 24
    group = str((branding or {}).get('group_name') or '').strip()
    corner = f'{group} TRAP SHEET v{VERSION}'.strip()[-40:]
    fp = F['Bold'].copy()
    fp.set_size(13)
    if xx + 10 < 1536 - TextPath((0, 0), corner, prop=fp).get_extents().width * 100 / 72:   # only if it fits
        txt(lg, 1536, 32, corner, 13, 'Bold', GOLD_DIM, ha='right', va='center')
    txt(lg, 28, 74, "Windows and Essex geometry from GTFreeFlyer's WWII Carrier Recovery script v2.6. Measured from DCS "
        'telemetry; airspeed is true airspeed (close to indicated near the sea). The grade, when shown, is the '
        "script's own.", 13.5, 'Medium', MUTED, va='center')

    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, facecolor=BG, dpi=100)
    plt.close(fig)
    print('Created', out, len(T['t']), 'samples', A['touch'], A['land'])


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument('json_file', type=Path)
    p.add_argument('output_png', type=Path)
    p.add_argument('pilot', nargs='?', default=None)
    p.add_argument('land_time', nargs='?', type=float, default=None, help='Legacy positional LAND time')
    p.add_argument('--touch-time', type=float, default=None)
    p.add_argument('--land-time', dest='land_override', type=float, default=None)
    p.add_argument('--photo', type=Path, default=None, help='Accepted for compatibility; ignored')
    p.add_argument('--signal', choices=('simple', 'detailed'), default=None,
                   help='LSO cut / wave-off labels (default: sheet_settings.json from the plugin, else simple)')
    p.add_argument('--units', choices=('yards', 'feet'), default=None,
                   help='Horizontal distances (default: sheet_settings.json from the plugin, else yards)')
    a = p.parse_args()
    with a.json_file.open(encoding='utf-8-sig') as fp:
        data = json.load(fp)
    render(data, a.output_png, a.pilot,
           a.land_override if a.land_override is not None else a.land_time, a.touch_time,
           load_names(a.output_png.parent, a.json_file.parent),
           a.units or load_settings(a.output_png.parent, a.json_file.parent).get('distance_units'),
           a.signal or load_settings(a.output_png.parent, a.json_file.parent).get('signal_label'),
           load_settings(a.output_png.parent, a.json_file.parent))


if __name__ == '__main__':
    main()
