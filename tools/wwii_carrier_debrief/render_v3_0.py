#!/usr/bin/env python3
"""vCTF58 WWII carrier trap sheet, renderer v3.0.

Drop-in replacement for render_v1_4_1.py / render_v2_0.py:
    python render_v3_0.py flight.json output.png [pilot] [--touch-time S] [--land-time S]

Layout follows the AIRBOSS / greenieboard trap sheet (stacked panels with
dashed reference lines: green = target, yellow = caution, red = limit), but
the references describe a WWII straight-deck "paddles" pass, not a modern
jet glideslope:
  * PASS (plan view): the continuous curving approach and a lineup fan that
    only closes over the last few hundred feet before the ramp.
  * HEIGHT along the approach: a flat, gradually descending turn from the
    downwind height to the cut height over the ramp.
  * AIRSPEED: a narrow band around approach speed (needs recorder v0.4.2;
    older recordings fall back to speed relative to the ship, without bands).
  * RAMP and DECK close-ups.

All reference numbers are in REF below so the squadron can tune them.
Nothing here is an LSO grade; wire and arrestment are not detected.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib import patheffects as pe
from matplotlib.patches import FancyBboxPatch, Polygon, Rectangle

HERE = Path(__file__).resolve().parent
ASSETS = HERE / 'wwii_trapsheet_v2'
VERSION = '3.0'

# --------------------------------------------------------------------------- references
# Squadron-tunable WWII paddles-pass references. Heights are the aircraft
# model origin above the provisional deck reference (a Corsair sitting on deck
# reads about 3-4 ft), so they run a few feet above true wheel height.
REF = {
    'downwind_height_ft': 150,      # flat paddles pattern: low downwind, nominally 100-200 ft
    'ramp_height_ft': 25,           # height over the ramp at the cut (flat approach, ~20-30 ft wheels)
    'height_caution_ft': (14, 6),   # +/- yellow band at start of turn, at ramp
    'height_limit_ft': (30, 12),    # +/- red band at start of turn, at ramp
    'airspeed_kt': 90,              # DCS F4U-1D, gear and full flaps: about 5-10 kt above stall
    'airspeed_caution_kt': 4,
    'airspeed_limit_kt': 8,
    'lineup_caution_ft': (6, 1.5),  # yellow fan: half-width at ramp (ft), spread (deg)
    'lineup_limit_ft': (14, 3.0),   # red fan
    'fan_length_ft': 1400,
}

# Carrier model geometry (Essex). Ship frame: +fore toward bow, +right to starboard.
STERN_M, BOW_M = -130.569, 154.314
DECK_REF_M = 19.251
FT = 3.28083989501312
KT = 1.9438444924406

BG = '#06141f'
PANEL = '#0c2131'
EDGE = '#c9a045'
GOLD = '#f2b632'
GOLD_DIM = '#9c7b3a'
INK = '#f4efe2'
MUTED = '#8aa3b0'
GRID = '#183447'
SHIP = '#4d5d66'
SHIP_EDGE = '#8b989b'
G_OK = '#5fe08f'
G_WARN = '#f2c94c'
G_BAD = '#ff6b6b'

RESULTS = {
    'land_event_unverified': ('ON DECK', G_OK),
    'deck_stopped_unverified': ('STOPPED ON DECK', G_OK),
    'deck_touch_unverified': ('DECK TOUCH', GOLD),
}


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
    rows, air, roll = [], [], []
    for s in data['samples']:
        a, c = s['aircraft'], s['carrier']
        dx, dz = float(a['x']) - float(c['x']), float(a['z']) - float(c['z'])
        fx, fz = c['forward']
        rx, rz = c['right']
        rows.append((float(s['time']), dx * fx + dz * fz, dx * rx + dz * rz, float(a['alt_m'])))
        kin = s.get('kinematics') or {}
        air.append(finite(kin.get('aircraft_airspeed_kt')))
        roll.append(finite(kin.get('aircraft_bank_deg')))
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
    airspeed = np.array([np.nan if a is None else a for a in air], dtype=float)
    seg = np.hypot(np.diff(fore), np.diff(right))
    path = np.concatenate([[0.0], np.cumsum(seg)])          # metres flown in the ship frame
    return dict(t=t, fore=fore, right=right, h=(alt - DECK_REF_M) * FT, sink=sink,
                closure=np.hypot(vf, vr) * KT, ang=np.degrees(np.abs(np.arctan2(vr, vf))),
                airspeed=airspeed, have_air=have_air, path=path)


def at(T, key, when):
    return float(np.interp(when, T['t'], T[key]))


def crossing(T, key, level, before):
    t, v = T['t'], T[key]
    hit = None
    for i in range(len(t) - 1):
        if t[i + 1] > before:
            break
        a, b = v[i], v[i + 1]
        if a > level >= b:
            hit = t[i] + (a - level) / (a - b) * (t[i + 1] - t[i]) if a != b else t[i]
    return hit


def crossing_up(T, key, level, before):
    t, v = T['t'], T[key]
    hit = None
    for i in range(len(t) - 1):
        if t[i + 1] > before:
            break
        a, b = v[i], v[i + 1]
        if a < level <= b:
            hit = t[i] + (level - a) / (b - a) * (t[i + 1] - t[i]) if a != b else t[i]
    return hit


def event_time(data, name, override, T):
    if override is not None:
        return override
    raw = data.get('event_times_s')
    v = finite(raw.get(name)) if isinstance(raw, dict) else None
    return v if v is not None and T['t'][0] <= v <= T['t'][-1] else None


def analyse(data, touch=None, land=None):
    T = telemetry(data)
    touch = event_time(data, 'RUNWAY_TOUCH', touch, T)
    land = event_time(data, 'LAND', land, T)
    ref = touch if touch is not None else (land if land is not None else T['t'][-1])
    t, fore = T['t'], T['fore']
    ramp = None
    for i in range(len(t) - 1):
        if t[i + 1] <= ref + 1e-6 and fore[i] < STERN_M <= fore[i + 1]:
            ramp = t[i] + (STERN_M - fore[i]) / (fore[i + 1] - fore[i]) * (t[i + 1] - t[i])
    end = ramp if ramp is not None else ref
    groove = None
    idx = np.where(t <= end)[0]
    if len(idx) and T['ang'][idx[-1]] <= 10:
        j = idx[-1]
        while j > 0 and T['ang'][j - 1] <= 10:
            j -= 1
        groove = float(t[j])
    cut = groove if groove is not None else end
    the45 = crossing(T, 'ang', 45, cut + 0.01)
    the90 = crossing(T, 'ang', 90, (the45 or cut) + 0.01)
    turn = crossing(T, 'ang', 165, (the90 or cut) + 0.01)
    # Earlier circuit: downwind starts when the break turn reaches 150 deg; the break starts at 20 deg.
    downwind = crossing_up(T, 'ang', 150, turn) if turn is not None else None
    brk = crossing_up(T, 'ang', 20, downwind) if downwind is not None else None
    # Track distance to the ramp (ft): positive before the ramp, negative after.
    s_end = at(T, 'path', end)
    T['to_ramp'] = (s_end - T['path']) * FT
    pts = {}
    for key, when in (('BREAK', brk), ('DOWNWIND', downwind), ('TURN', turn), ('90', the90), ('45', the45), ('LEVEL', groove),
                      ('RAMP', ramp), ('TD', touch)):
        pts[key] = None if when is None else dict(
            t=when, h=at(T, 'h', when), s=at(T, 'to_ramp', when), fore=at(T, 'fore', when),
            right_ft=at(T, 'right', when) * FT, closure=at(T, 'closure', when),
            air=at(T, 'airspeed', when) if T['have_air'] else None)
    return T, dict(touch=touch, land=land, ramp=ramp, groove=groove, turn=turn, end=end, pts=pts,
                   brk=brk, downwind=downwind)


# --------------------------------------------------------------------------- references
def ideal_height(s_ft, s_turn):
    """Gradually descending turn: downwind height at the start of the turn to cut height at the ramp."""
    s = np.clip(s_ft, 0, None)
    k = np.clip(s / max(s_turn, 1.0), 0, 1)
    return REF['ramp_height_ft'] + (REF['downwind_height_ft'] - REF['ramp_height_ft']) * k, k


def band(k, pair):
    far, near = pair
    return near + (far - near) * k


# --------------------------------------------------------------------------- drawing helpers
def panel(fig, rect, title, sub=None):
    bg = fig.add_axes(rect, zorder=0)
    bg.set_axis_off()
    bg.add_patch(FancyBboxPatch((0.003, 0.008), 0.994, 0.984, boxstyle='round,pad=0,rounding_size=0.008',
                                transform=bg.transAxes, facecolor=PANEL, edgecolor=EDGE, linewidth=1.3))
    w_px, h_px = rect[2] * 1600, rect[3] * 1780
    tab_w = (len(title) * 11 + 34) / w_px
    th = 38 / h_px
    bg.add_patch(Polygon([(0.003, 0.992 - th), (0.003, 0.992), (tab_w + 16 / w_px, 0.992), (tab_w, 0.992 - th)],
                         closed=True, transform=bg.transAxes, facecolor=GOLD, edgecolor='none'))
    txt(bg, 14 / w_px, 0.992 - th / 2, title, 18, 'ExtraBold', '#0a1a24', va='center', transform=bg.transAxes)
    if sub:
        txt(bg, 1 - 14 / w_px, 0.992 - th / 2, sub, 14, 'Medium', MUTED, ha='right', va='center',
            transform=bg.transAxes)


def plot_ax(fig, rect):
    ax = fig.add_axes(rect)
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


def track(ax, x, y, z=6, lw=3.2):
    ax.plot(x, y, color=INK, lw=lw, zorder=z, solid_capstyle='round',
            path_effects=[pe.Stroke(linewidth=lw + 3, foreground='#02080c'), pe.Normal()])


def marker(ax, x, y, color=GOLD, size=110, mk='o', z=9):
    ax.scatter([x], [y], s=size, marker=mk, color=color, edgecolor='#02080c', linewidth=1.5, zorder=z)


def callout(ax, x, y, label, dx, dy, color=GOLD, size=15):
    ax.annotate(label, xy=(x, y), xytext=(x + dx, y + dy), fontproperties=F['Bold'], fontsize=size,
                color=color, ha='center', va='center', zorder=11,
                arrowprops=dict(arrowstyle='-', color=color, lw=1.2, shrinkA=2, shrinkB=4))


def carrier_plan(ax, sign=-1):
    """Essex plan view in metres; y = sign * right (sign=-1 puts the port side up)."""
    hull = [(STERN_M, 0), (STERN_M + 4, -13), (-60, -16), (60, -16), (118, -12), (148, -5), (BOW_M, 0),
            (148, 5), (118, 12), (60, 16), (-60, 16), (STERN_M + 4, 13)]
    ax.add_patch(Polygon([(x, sign * y) for x, y in hull], closed=True, facecolor='#2b3a42',
                         edgecolor=SHIP_EDGE, lw=1.0, zorder=3))
    deck = [(STERN_M + 2, -14), (140, -14), (150, -7), (150, 7), (140, 14), (STERN_M + 2, 14)]
    ax.add_patch(Polygon([(x, sign * y) for x, y in deck], closed=True, facecolor=SHIP, edgecolor='none', zorder=4))
    ax.add_patch(Rectangle((-5, sign * 24.3 if sign < 0 else 15.3), 46, 9, facecolor='#1f2c33',
                           edgecolor=SHIP_EDGE, lw=0.8, zorder=5))
    ax.plot([STERN_M + 4, 146], [0, 0], color='#e9d79f', lw=1.0, ls=(0, (6, 5)), zorder=5)


def lineup_fan(ax, sign=-1, length_ft=None):
    """Dashed lineup references from the ramp aft: green centerline, yellow and red fans."""
    L = (length_ft or REF['fan_length_ft']) / FT
    x = np.array([STERN_M, STERN_M - L])
    dashed(ax, x, [0, 0], G_OK, 1.5, z=2)
    for (w0, deg), col in ((REF['lineup_caution_ft'], G_WARN), (REF['lineup_limit_ft'], G_BAD)):
        w = np.array([w0 / FT, w0 / FT + L * math.tan(math.radians(deg))])
        dashed(ax, x, sign * w, col, 1.3, z=2)
        dashed(ax, x, -sign * w, col, 1.3, z=2)
        # Continue the band down the deck to touchdown.
        dashed(ax, [STERN_M, STERN_M + 70], [sign * w[0]] * 2, col, 1.1, z=5)
        dashed(ax, [STERN_M, STERN_M + 70], [-sign * w[0]] * 2, col, 1.1, z=5)


def fmt(v, unit='', d=0):
    return '—' if v is None else f'{v:.{d}f}{unit}'


def side(v):
    if v is None:
        return '—'
    return 'ON CENTERLINE' if abs(v) < 1.5 else f'{abs(v):.0f} FT {"RIGHT" if v > 0 else "LEFT"}'


def judge(value, target, caution, limit):
    if value is None:
        return MUTED
    d = abs(value - target)
    return G_OK if d <= caution else (G_WARN if d <= limit else G_BAD)


# --------------------------------------------------------------------------- render
def render(data, out, pilot_override=None, land_time=None, touch_time=None):
    T, A = analyse(data, touch_time, land_time)
    P = A['pts']
    W, H = 1600, 1780
    fig = plt.figure(figsize=(W / 100, H / 100), dpi=100, facecolor=BG)

    def R(x, y, w, h):
        return (x / W, 1 - (y + h) / H, w / W, h / H)

    t_end = A['touch'] if A['touch'] is not None else T['t'][-1]
    s_turn = P['TURN']['s'] if P['TURN'] else float(np.nanmax(T['to_ramp']))
    k_ramp = 0.0

    # ------------------------------------------------------------ header
    hdr = fig.add_axes(R(0, 0, W, 150))
    hdr.set_axis_off()
    hdr.set_xlim(0, W)
    hdr.set_ylim(150, 0)
    photo = ASSETS / 'header_photo.png'
    if photo.is_file():
        img = plt.imread(str(photo))
        ph = fig.add_axes(R(18, 16, 236, 122))
        hh, ww = img.shape[:2]
        cw = int(hh * 236 / 122)
        x0 = max(0, (ww - cw) // 2 + 40)
        ph.imshow(img[:, x0:x0 + cw], aspect='auto')
        ph.set_axis_off()
        ph.add_patch(Rectangle((0, 0), 1, 1, transform=ph.transAxes, fill=False, edgecolor=EDGE, lw=1.5))
    txt(hdr, 276, 40, 'vCTF58  •  U.S. NAVAL AVIATION  •  CARRIER LANDING DEBRIEF', 18, 'Bold', GOLD, va='center')
    pilot = pilot_override or data.get('pilot') or 'Unknown pilot'
    txt(hdr, 274, 88, pilot.upper(), 46, 'ExtraBold', INK, va='center')
    plane = str(data.get('aircraft_type') or 'Unknown').upper()
    plane = {'F4U-1D': 'F4U-1D CORSAIR', 'F4U-1D_CW': 'CORSAIR MK.IV'}.get(plane, plane)
    ship = str(data.get('carrier_name') or 'Unknown').strip().upper()
    txt(hdr, 276, 128, f'{plane}   •   {ship}', 20, 'SemiBold', MUTED, va='center')
    label, colour = RESULTS.get(data.get('result'), ('NO LANDING', G_BAD))
    hdr.add_patch(FancyBboxPatch((1296, 34), 286, 88, boxstyle='round,pad=0,rounding_size=8',
                                 facecolor='none', edgecolor=colour, lw=2.2))
    txt(hdr, 1439, 58, 'RESULT', 15, 'Bold', MUTED, ha='center', va='center')
    txt(hdr, 1439, 94, label, 34 if len(label) < 12 else 27, 'ExtraBold', colour, ha='center', va='center')
    hdr.plot([18, W - 18], [148, 148], color=EDGE, lw=1.2)

    # ------------------------------------------------------------ headline tiles
    pr, ptd = P['RAMP'], P['TD']
    ramp_h = pr['h'] if pr else None
    ramp_air = pr['air'] if pr else None
    ramp_line = pr['right_ft'] if pr else None
    td_past = (ptd['fore'] - STERN_M) * FT if ptd else None
    sink_td = at(T, 'sink', A['touch'] - 0.5) if A['touch'] is not None and A['touch'] - 0.5 >= T['t'][0] else None
    groove_s = (A['end'] - A['groove']) if A['groove'] is not None else None
    hc, hl = REF['height_caution_ft'][1], REF['height_limit_ft'][1]
    lc, ll = REF['lineup_caution_ft'][0], REF['lineup_limit_ft'][0]
    tiles = [
        ('HEIGHT OVER RAMP', fmt(ramp_h, ' ft'), f"target {REF['ramp_height_ft']} ft",
         judge(ramp_h, REF['ramp_height_ft'], hc, hl)),
        ('AIRSPEED AT RAMP' if T['have_air'] else 'CLOSURE AT RAMP',
         fmt(ramp_air, ' kt') if T['have_air'] else fmt(pr['closure'] if pr else None, ' kt'),
         f"target {REF['airspeed_kt']} kt" if T['have_air'] else 'relative to ship',
         judge(ramp_air, REF['airspeed_kt'], REF['airspeed_caution_kt'], REF['airspeed_limit_kt'])
         if T['have_air'] else MUTED),
        ('LINEUP AT RAMP', side(ramp_line), 'from centerline', judge(ramp_line, 0, lc, ll)),
        ('TOUCHDOWN', fmt(td_past, ' ft'), 'past the ramp', MUTED),
        ('SINK AT TOUCHDOWN', fmt(sink_td, ' fpm'), 'vertical speed', MUTED),
        ('STRAIGHTAWAY', fmt(groove_s, ' s', 1), 'wings level to ramp', MUTED),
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

    # ------------------------------------------------------------ 1. the pass (plan)
    panel(fig, R(18, 276, 1564, 470), 'THE PASS', 'seen from above • ship moving right • port side up • '
          'dashed: lineup centerline, caution, limit')
    pv = fig.add_axes(R(30, 322, 1540, 414))
    pv.set_facecolor(PANEL)
    pv.set_axis_off()
    upto = (A['land'] if A['land'] is not None else t_end) + 3
    t_first = max(T['t'][0], A['brk'] - 20) if A['brk'] is not None else T['t'][0]
    m = (T['t'] <= upto) & (T['t'] >= t_first)
    X, Y = T['fore'][m], -T['right'][m]
    pad = 40
    x0, x1 = min(X.min(), STERN_M - REF['fan_length_ft'] / FT * 0.6) - pad, max(X.max(), BOW_M) + pad
    y0, y1 = min(Y.min(), -30) - pad, max(Y.max(), 30) + pad
    ratio = 1540 / 414
    if (x1 - x0) / (y1 - y0) < ratio:
        c, half = (x0 + x1) / 2, (y1 - y0) * ratio / 2
        x0, x1 = c - half, c + half
    else:
        c, half = (y0 + y1) / 2, (x1 - x0) / ratio / 2
        y0, y1 = c - half, c + half
    pv.set_xlim(x0, x1)
    pv.set_ylim(y0, y1)
    pv.set_aspect('equal')
    # Distance rings from the ramp every 1,000 ft.
    for r_ft in range(1000, 8001, 1000):
        r = r_ft / FT
        th = np.linspace(0, 2 * np.pi, 500)
        pv.plot(STERN_M + r * np.cos(th), r * np.sin(th), color=GRID, lw=0.9, zorder=1)
        lx, ly = STERN_M - r * math.cos(math.radians(35)), -r * math.sin(math.radians(35))
        if x0 < lx < x1 and y0 < ly < y1:
            txt(pv, lx, ly, f'{r_ft:,} ft', 12, 'SemiBold', '#3e6176', ha='center', va='center', zorder=2,
                bbox=dict(facecolor=PANEL, edgecolor='none', pad=1))
    lineup_fan(pv, -1)
    carrier_plan(pv, -1)
    span = x1 - x0
    if A['turn'] is not None:
        early = T['t'][m] <= A['turn']
        pv.plot(X[early], Y[early], color='#b9c8d0', lw=2.6, zorder=6, solid_capstyle='round',
                path_effects=[pe.Stroke(linewidth=5.6, foreground='#02080c'), pe.Normal()])
        late = ~early
        late[np.argmax(late) - 1 if late.any() and np.argmax(late) > 0 else 0] = True
        track(pv, X[late], Y[late])
    else:
        track(pv, X, Y)
    txt(pv, X[0], Y[0] - 0.035 * (y1 - y0) * (1 if Y[0] >= 0 else -1), 'INITIAL', 14, 'Bold', '#b9c8d0',
        ha='left', va='top' if Y[0] >= 0 else 'bottom', zorder=8)
    for key, lab in (('BREAK', 'BREAK'), ('DOWNWIND', 'DOWNWIND')):
        p = P[key]
        if p:
            px, py = p['fore'], -p['right_ft'] / FT
            marker(pv, px, py, '#b9c8d0', 80)
            extra = ''
            if key == 'DOWNWIND' and P['TURN']:
                extra = f"  {abs(P['TURN']['right_ft']):,.0f} ft abeam"
            ha = 'right' if px > x1 - 0.18 * span else ('left' if px < x0 + 0.18 * span else 'center')
            ly = min(max(py + 0.05 * (y1 - y0) * (1 if py >= 0 else -1), y0 + 0.07 * (y1 - y0)), y1 - 0.07 * (y1 - y0))
            txt(pv, px, ly, f'{lab}  {p["h"]:.0f} ft{extra}', 14,
                'Bold', '#b9c8d0', ha=ha, va='bottom' if py >= 0 else 'top', zorder=11,
                bbox=dict(facecolor=PANEL, edgecolor='none', pad=1.5))
    for frac in (0.15, 0.35, 0.55, 0.75, 0.9):
        i = int((len(X) - 2) * frac)
        pv.annotate('', xy=(X[i + 1], Y[i + 1]), xytext=(X[i], Y[i]),
                    arrowprops=dict(arrowstyle='-|>', color=INK, lw=0, mutation_scale=20), zorder=7)
    span = x1 - x0
    names = {'TURN': 'START OF TURN', '90': 'THE 90', '45': 'THE 45', 'LEVEL': 'WINGS LEVEL'}
    for key in ('TURN', '90', '45', 'LEVEL'):
        p = P[key]
        if not p:
            continue
        px, py = p['fore'], -p['right_ft'] / FT
        marker(pv, px, py)
        dx = -0.06 * span
        dy = 0.09 * (y1 - y0) * (1 if py > 0 else -1)
        if key == 'TURN':
            dx, dy = 0.02 * span, -0.13 * (y1 - y0)
        if key == 'LEVEL':
            dx, dy = -0.03 * span, -0.14 * (y1 - y0)
        tx = min(max(px + dx, x0 + 0.05 * span), x1 - 0.05 * span)
        ty = min(max(py + dy, y0 + 0.08 * (y1 - y0)), y1 - 0.08 * (y1 - y0))
        pv.annotate(f"{names[key]}  {p['h']:.0f} ft", xy=(px, py), xytext=(tx, ty), fontproperties=F['Bold'],
                    fontsize=15, color=GOLD, ha='center', va='center', zorder=11,
                    arrowprops=dict(arrowstyle='-', color=GOLD, lw=1.2, shrinkB=5))
    if ptd:
        marker(pv, ptd['fore'], -ptd['right_ft'] / FT, '#ff8a5c', 150, 'X')

    # ------------------------------------------------------------ shared time axis: the whole run
    tt = T['t'] - t_end
    t_first = max(T['t'][0], A['brk'] - 20) if A['brk'] is not None else T['t'][0]
    sel = (T['t'] <= t_end + 2.0) & (T['t'] >= t_first)
    xmin, xmax = float(t_first - t_end), 2.0
    phases = [('INITIAL', t_first, A['brk']), ('BREAK', A['brk'], A['downwind']),
              ('DOWNWIND', A['downwind'], A['turn']), ('APPROACH TURN', A['turn'], A['groove']),
              ('STRAIGHT', A['groove'], A['end'])]
    gate_keys = [('BREAK', 'BREAK'), ('DOWNWIND', 'DOWNWIND'), ('TURN', 'TURN'), ('90', '90'), ('45', '45'),
                 ('LEVEL', 'LEVEL'), ('RAMP', 'RAMP')]
    # Reference profiles per sample: downwind height on the downwind, then the descending turn.
    ideal_h = np.full(len(T['t']), np.nan)
    k_all = np.zeros(len(T['t']))
    if A['turn'] is not None:
        dw0 = A['downwind'] if A['downwind'] is not None else A['turn']
        on_dw = (T['t'] >= dw0) & (T['t'] < A['turn'])
        ideal_h[on_dw] = REF['downwind_height_ft']
        k_all[on_dw] = 1.0
        app = (T['t'] >= A['turn']) & (T['t'] <= A['end'])
        ih, kk = ideal_height(T['to_ramp'][app], s_turn)
        ideal_h[app], k_all[app] = ih, kk

    def phase_bands(ax, ytop):
        for i, (lab, a0, a1) in enumerate(phases):
            if a0 is None or a1 is None or a1 <= a0:
                continue
            x0p, x1p = a0 - t_end, a1 - t_end
            if i % 2:
                ax.axvspan(x0p, x1p, color='#10293b', zorder=0, lw=0)
            if (x1p - x0p) / (xmax - xmin) > 0.07:
                txt(ax, (x0p + x1p) / 2, 0.97, lab, 13, 'Bold', '#6f90a3', ha='center', va='top', zorder=4,
                    transform=ax.get_xaxis_transform())

    def gates(ax, ytxt, keys=None):
        for key, lab in gate_keys:
            p = P[key]
            if not p or (keys and key not in keys):
                continue
            ax.axvline(p['t'] - t_end, color='#2d5068', lw=1, ls=(0, (2, 3)), zorder=1)

    def ref_lines(ax, center, lo_band, hi_band, mask):
        for b_lo, b_hi, col in lo_band:
            for sign in (1, -1):
                y = np.where(mask, center + sign * b_lo, np.nan)
                dashed(ax, tt, y, col)
        y = np.where(mask, center, np.nan)
        dashed(ax, tt, y, G_OK, 1.8)

    def time_axis(ax):
        ax.set_xlim(xmin, xmax)
        ax.xaxis.set_major_locator(matplotlib.ticker.MultipleLocator(10 if xmax - xmin <= 120 else 20))
        ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(
            lambda v, _: 'TD' if abs(v) < 1e-6 else (f'{v:.0f} s' if v < 0 else '')))

    # ------------------------------------------------------------ 2. height
    panel(fig, R(18, 760, 1564, 276), 'HEIGHT', 'feet above deck • the whole circuit • seconds before touchdown')
    hx = plot_ax(fig, R(70, 804, 1494, 196))
    have_ref = ~np.isnan(ideal_h)
    for pair, col in ((REF['height_caution_ft'], G_WARN), (REF['height_limit_ft'], G_BAD)):
        b = band(k_all, pair)
        dashed(hx, tt, np.where(have_ref, ideal_h + b, np.nan), col)
        dashed(hx, tt, np.where(have_ref, ideal_h - b, np.nan), col)
    dashed(hx, tt, np.where(have_ref, ideal_h, np.nan), G_OK, 1.8)
    track(hx, tt[sel], T['h'][sel])
    top = max(REF['downwind_height_ft'] + REF['height_limit_ft'][0] + 40, float(np.nanmax(T['h'][sel])) * 1.25)
    hx.set_ylim(-10, top)
    time_axis(hx)
    hx.yaxis.set_major_locator(matplotlib.ticker.MultipleLocator(50 if top <= 260 else 100))
    hx.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f'{v:.0f} ft' if v >= 0 else ''))
    style_ticks(hx)
    phase_bands(hx, top - 4)
    gates(hx, 0)
    for key in ('DOWNWIND', 'TURN', '90', '45', 'RAMP'):
        p = P[key]
        if not p:
            continue
        i = int(np.argmin(np.abs(T['t'] - p['t'])))
        if have_ref[i]:
            kk = k_all[i]
            col = judge(p['h'], ideal_h[i], band(kk, REF['height_caution_ft']), band(kk, REF['height_limit_ft']))
        else:
            col = MUTED
        marker(hx, p['t'] - t_end, p['h'], col, 80)
        txt(hx, p['t'] - t_end, p['h'] + 0.07 * top, f"{p['h']:.0f}", 14, 'Bold', col, ha='center',
            va='bottom', zorder=10, bbox=dict(facecolor=PANEL, edgecolor='none', pad=1))

    # ------------------------------------------------------------ 3. airspeed
    have_air = T['have_air']
    panel(fig, R(18, 1050, 1564, 236), 'AIRSPEED' if have_air else 'SPEED OVER THE SHIP',
          'knots • approach band from the start of the turn to the ramp' if have_air else
          'airspeed needs recorder v0.4.2 in the mission • showing speed relative to the ship')
    sx = plot_ax(fig, R(70, 1094, 1494, 158))
    if have_air:
        v = REF['airspeed_kt']
        app = np.zeros(len(T['t']), bool)
        if A['turn'] is not None:
            app = (T['t'] >= A['turn']) & (T['t'] <= A['end'])
        if app.any():
            sx.fill_between(tt, v - REF['airspeed_caution_kt'], v + REF['airspeed_caution_kt'], where=app,
                            color=G_OK, alpha=0.10, lw=0)
        for d, col in ((REF['airspeed_caution_kt'], G_WARN), (REF['airspeed_limit_kt'], G_BAD)):
            dashed(sx, tt, np.where(app, v + d, np.nan), col)
            dashed(sx, tt, np.where(app, v - d, np.nan), col)
        dashed(sx, tt, np.where(app, v, np.nan), G_OK, 1.8)
        ys = T['airspeed']
        lo = min(v - REF['airspeed_limit_kt'] - 6, np.nanmin(ys[sel]) - 4)
        hi = max(v + REF['airspeed_limit_kt'] + 6, np.nanmax(ys[sel]) + 0.25 * (np.nanmax(ys[sel]) - lo))
        if app.any():
            mean = float(np.nanmean(ys[app]))
            txt(sx, xmax - 0.01 * (xmax - xmin), lo + 0.06 * (hi - lo), f'mean turn to ramp {mean:.0f} kt',
                14, 'Bold', INK, ha='right', va='bottom', zorder=10, bbox=dict(facecolor=PANEL, edgecolor='none', pad=1))
        for key in ('BREAK', 'DOWNWIND', 'TURN', 'RAMP'):
            p = P[key]
            if p and p['air'] is not None:
                col = judge(p['air'], v, REF['airspeed_caution_kt'], REF['airspeed_limit_kt']) \
                    if key in ('TURN', 'RAMP') else MUTED
                marker(sx, p['t'] - t_end, p['air'], col, 70)
                txt(sx, p['t'] - t_end, p['air'] + 0.08 * (hi - lo), f"{p['air']:.0f}", 14, 'Bold', col,
                    ha='center', va='bottom', zorder=10, bbox=dict(facecolor=PANEL, edgecolor='none', pad=1))
    else:
        ys = T['closure']
        lo, hi = max(0.0, np.nanpercentile(ys[sel], 2) - 8), np.nanpercentile(ys[sel], 98) + 8
    track(sx, tt[sel], ys[sel], lw=2.8)
    sx.set_ylim(lo, hi)
    time_axis(sx)
    sx.yaxis.set_major_locator(matplotlib.ticker.MultipleLocator(5 if hi - lo <= 30 else (10 if hi - lo <= 70 else 20)))
    sx.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f'{v:.0f} kt'))
    style_ticks(sx)
    phase_bands(sx, hi - (hi - lo) * 0.03)
    gates(sx, 0)
    xmin = -max(250.0, (td_past or 0) + 60)

    # ------------------------------------------------------------ 4. ramp (side, zoomed)
    panel(fig, R(18, 1300, 772, 300), 'RAMP', 'side view • last 900 ft')
    rx = plot_ax(fig, R(64, 1344, 712, 222))
    near = (T['t'] <= t_end + 0.01) & (T['to_ramp'] <= 900) & (T['to_ramp'] >= xmin)
    s_line = np.linspace(0, 900, 100)
    ih, k = ideal_height(s_line, s_turn)
    for pair, col in ((REF['height_caution_ft'], G_WARN), (REF['height_limit_ft'], G_BAD)):
        b = band(k, pair)
        dashed(rx, s_line, ih + b, col)
        dashed(rx, s_line, ih - b, col)
    dashed(rx, s_line, ih, G_OK, 1.8)
    # Hull side profile: flight deck at 0 ft, hull below, island forward.
    rx.fill_between([xmin - 50, 0, 18], [-55, -55, -55], [0, 0, -6], color=SHIP, zorder=2, lw=0)
    rx.plot([xmin - 50, 0], [0, 0], color=SHIP_EDGE, lw=1.2, zorder=2)
    isl0, isl1 = (STERN_M - 41) * FT, (STERN_M + 5) * FT
    rx.add_patch(Rectangle((isl0, 0), isl1 - isl0, 55, facecolor=SHIP, edgecolor='none', zorder=2))
    track(rx, T['to_ramp'][near], T['h'][near])
    if pr:
        col = judge(pr['h'], REF['ramp_height_ft'], hc, hl)
        marker(rx, 0, pr['h'], col)
        callout(rx, 0, pr['h'], f"over the ramp {pr['h']:.0f} ft", 170, 38, col)
    if ptd:
        marker(rx, ptd['s'], max(ptd['h'], 0), '#ff8a5c', 140, 'X')
        callout(rx, ptd['s'], max(ptd['h'], 0), f'touchdown {td_past:.0f} ft past', 150, -30, INK, 14)
    rx.set_xlim(xmin, 900)
    rx.set_ylim(-55, max(80, REF['ramp_height_ft'] + REF['height_limit_ft'][0] + 35))
    rx.yaxis.set_major_locator(matplotlib.ticker.MultipleLocator(20))
    rx.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f'{v:.0f} ft' if v >= 0 else ''))
    rx.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f'{v:,.0f} ft' if v > 0 else ''))
    style_ticks(rx)

    # ------------------------------------------------------------ 5. deck (top, zoomed)
    panel(fig, R(810, 1300, 772, 300), 'DECK', 'top view • lineup to touchdown')
    dk = fig.add_axes(R(822, 1346, 748, 236))
    dk.set_facecolor(PANEL)
    dk.set_axis_off()
    dx0 = STERN_M - 260 / FT
    dx1 = max(STERN_M + 120, (ptd['fore'] + 18) if ptd else 0)
    dk.set_xlim(dx0, dx1)
    yr = (dx1 - dx0) * 236 / 748 / 2
    dk.set_ylim(-yr, yr)
    dk.set_aspect('equal')
    lineup_fan(dk, -1, 900)
    carrier_plan(dk, -1)
    fin = (T['t'] <= t_end + 0.6) & (T['fore'] > dx0 - 20)
    track(dk, T['fore'][fin], -T['right'][fin], lw=2.8)
    for d_ft in (100, 200, 300):
        xm = STERN_M + d_ft / FT
        if xm < dx1:
            txt(dk, xm, -15.5, f'{d_ft} ft', 12, 'SemiBold', MUTED, ha='center', va='top', zorder=6)
    txt(dk, STERN_M, -15.5, 'RAMP', 12, 'Bold', GOLD, ha='center', va='top', zorder=6)
    if pr:
        col = judge(pr['right_ft'], 0, lc, ll)
        marker(dk, STERN_M, -pr['right_ft'] / FT, col, 90)
        callout(dk, STERN_M, -pr['right_ft'] / FT, f"ramp: {side(pr['right_ft']).lower()}", -28, 17, col, 14)
    if ptd:
        marker(dk, ptd['fore'], -ptd['right_ft'] / FT, '#ff8a5c', 140, 'X')

    # ------------------------------------------------------------ legend / footer
    lg = fig.add_axes(R(18, 1614, 1564, 150))
    lg.set_axis_off()
    lg.set_xlim(0, 1564)
    lg.set_ylim(150, 0)
    lg.add_patch(FancyBboxPatch((2, 4), 1560, 142, boxstyle='round,pad=0,rounding_size=8',
                                facecolor=PANEL, edgecolor=GRID, lw=1.2))
    items = [(G_OK, 'target'), (G_WARN, 'caution'), (G_BAD, 'limit')]
    xx = 28
    for col, lab in items:
        lg.plot([xx, xx + 46], [36, 36], color=col, lw=2, ls=(0, (5, 4)))
        txt(lg, xx + 56, 36, lab, 15, 'SemiBold', INK, va='center')
        xx += 160
    lg.plot([xx, xx + 46], [36, 36], color=INK, lw=3.2)
    txt(lg, xx + 56, 36, 'your pass', 15, 'SemiBold', INK, va='center')
    refs = (f"References: {REF['downwind_height_ft']} ft at the start of the turn, a steady descending turn to "
            f"{REF['ramp_height_ft']} ft over the ramp, {REF['airspeed_kt']} kt, wings level on centerline "
            f"just before the cut.")
    txt(lg, 28, 76, refs, 15, 'Medium', INK, va='center')
    txt(lg, 28, 108, 'Measured from DCS telemetry. Not an LSO grade; wire and arrestment are not detected. '
        'Heights are the aircraft origin above deck (about 3-4 ft above the wheels).', 13.5, 'Medium', MUTED,
        va='center')
    txt(lg, 1536, 36, f'vCTF58 TRAP SHEET v{VERSION}', 13, 'Bold', GOLD_DIM, ha='right', va='center')
    if A['turn'] is not None and A['groove'] is not None:
        txt(lg, 1536, 108, f"time in the turn {A['groove'] - A['turn']:.1f} s", 14, 'SemiBold', INK,
            ha='right', va='center')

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
    a = p.parse_args()
    with a.json_file.open(encoding='utf-8-sig') as fp:
        data = json.load(fp)
    render(data, a.output_png, a.pilot,
           a.land_override if a.land_override is not None else a.land_time, a.touch_time)


if __name__ == '__main__':
    main()
