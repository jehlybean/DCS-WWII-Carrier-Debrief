#!/usr/bin/env python3
"""vCTF58 WWII carrier recovery trap sheet, renderer v2.0.

Drop-in replacement for render_v1_4_1.py:
    python render_v2_0.py flight.json output.png [pilot] [--touch-time S] [--land-time S]

Built for the WWII curving approach: the pass is shown from above in the
carrier's own frame, with checkpoints at the start of the turn, the 90, the 45,
wings level in the groove, the ramp and touchdown. Everything is measured from
DCS telemetry. No LSO grade, wire or arrestment is inferred.

Dependencies: matplotlib, numpy, Pillow. Fonts (Barlow Condensed, SIL OFL)
and the header photo live in the folder next to this file.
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
from matplotlib.collections import LineCollection
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.patches import FancyBboxPatch, Polygon, Rectangle
from matplotlib import patheffects as pe

HERE = Path(__file__).resolve().parent
ASSETS = HERE / 'wwii_trapsheet_v2'
VERSION = '2.0'

# Carrier model geometry (same values as analysis_v0_1). Ship frame: +fore toward bow, +right to starboard.
STERN_M, BOW_M = -130.569, 154.314
PORT_M, STBD_M = -26.233, 24.268
DECK_REF_M = 19.251          # provisional deck reference (aircraft model origin), as before
FT = 3.28083989501312
KT = 1.9438444924406

# Palette: the vCTF58 navy and gold.
BG = '#06141f'
PANEL = '#0b2232'
PANEL_EDGE = '#c9a045'
GOLD = '#f2b632'
GOLD_DIM = '#a8823a'
INK = '#f4efe2'
MUTED = '#8fa7b3'
GRID = '#1b3a4d'
SEA = '#0a1d2b'
DECK = '#5b6a70'
GOOD = '#7fe0a8'
WARN = '#ff9d5c'
HEIGHT_CMAP = LinearSegmentedColormap.from_list('h', ['#ffe08a', '#f2b632', '#ff8a4c', '#e0567a', '#9b6cff', '#5fc8ff'])

RESULTS = {
    'land_event_unverified': ('ON DECK', GOOD),
    'deck_stopped_unverified': ('STOPPED ON DECK', GOOD),
    'deck_touch_unverified': ('DECK TOUCH', GOLD),
}


# --------------------------------------------------------------------------- fonts
def _load_fonts():
    names = {}
    for weight in ('Regular', 'Medium', 'SemiBold', 'Bold', 'ExtraBold'):
        path = ASSETS / f'BarlowCondensed-{weight}.ttf'
        if path.is_file():
            font_manager.fontManager.addfont(str(path))
            names[weight] = font_manager.FontProperties(fname=str(path))
    fallback = font_manager.FontProperties(family='DejaVu Sans Condensed')
    return {w: names.get(w, fallback) for w in ('Regular', 'Medium', 'SemiBold', 'Bold', 'ExtraBold')}


F = _load_fonts()


def txt(ax, x, y, s, size, weight='Medium', color=INK, ha='left', va='baseline', **kw):
    return ax.text(x, y, s, fontproperties=F[weight], fontsize=size, color=color, ha=ha, va=va, **kw)


# --------------------------------------------------------------------------- analysis
def finite(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def telemetry(data):
    rows = []
    for s in data['samples']:
        a, c = s['aircraft'], s['carrier']
        dx, dz = float(a['x']) - float(c['x']), float(a['z']) - float(c['z'])
        fx, fz = c['forward']
        rx, rz = c['right']
        rows.append((float(s['time']), dx * fx + dz * fz, dx * rx + dz * rz,
                     float(a['alt_m']), float(a['x']), float(a['z'])))
    arr = np.array(rows, dtype=float)
    if len(arr) < 3 or np.any(np.diff(arr[:, 0]) <= 0):
        raise ValueError('Need at least three strictly time-increasing samples')
    t, fore, right, alt, wx, wz = arr.T
    h_ft = (alt - DECK_REF_M) * FT
    # Ship-relative velocity (what the LSO sees) and world velocity, by central differences.
    vf, vr = np.gradient(fore, t), np.gradient(right, t)
    closure_kt = np.hypot(vf, vr) * KT
    ground_kt = np.hypot(np.gradient(wx, t), np.gradient(wz, t)) * KT
    sink_fpm = -np.gradient(alt, t) * FT * 60
    # Track angle relative to ship heading: 0 = lined up heading for the bow, 180 = downwind.
    ang = np.degrees(np.abs(np.arctan2(vr, vf)))
    # Prefer recorded world velocity where the recorder supplied it.
    for i, s in enumerate(data['samples']):
        kin = s.get('kinematics') or {}
        g = finite(kin.get('aircraft_groundspeed_kt'))
        if g is not None:
            ground_kt[i] = g
        v = finite(kin.get('aircraft_vertical_speed_fpm'))
        if v is not None:
            sink_fpm[i] = -v
    return dict(t=t, fore=fore, right=right, h=h_ft, closure=closure_kt,
                ground=ground_kt, sink=sink_fpm, ang=ang)


def interp_at(T, key, when):
    return float(np.interp(when, T['t'], T[key]))


def crossing(T, key, level, before, after=None, falling=True):
    """Last time before `before` (and after `after`) that T[key] crosses `level`."""
    t, v = T['t'], T[key]
    hit = None
    for i in range(len(t) - 1):
        if t[i + 1] > before or (after is not None and t[i] < after):
            continue
        a, b = v[i], v[i + 1]
        if (falling and a > level >= b) or (not falling and a < level <= b):
            frac = (a - level) / (a - b) if a != b else 0
            hit = t[i] + frac * (t[i + 1] - t[i])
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

    # Ramp: last time the aircraft passes the stern going forward before the reference point.
    ramp = None
    t, fore = T['t'], T['fore']
    for i in range(len(t) - 1):
        if t[i + 1] <= ref + 1e-6 and fore[i] < STERN_M <= fore[i + 1]:
            ramp = t[i] + (STERN_M - fore[i]) / (fore[i + 1] - fore[i]) * (t[i + 1] - t[i])
    end_of_approach = ramp if ramp is not None else ref

    # Wings level in the groove: the final stretch before the ramp flown within 10 deg of the deck axis.
    groove = None
    idx = np.where(t <= end_of_approach)[0]
    if len(idx):
        j = idx[-1]
        if T['ang'][j] <= 10:
            while j > 0 and T['ang'][j - 1] <= 10:
                j -= 1
            groove = float(t[j])
    cut = groove if groove is not None else end_of_approach
    the45 = crossing(T, 'ang', 45, cut + 0.01)
    the90 = crossing(T, 'ang', 90, the45 if the45 else cut + 0.01)
    turn = crossing(T, 'ang', 165, the90 if the90 else cut + 0.01)

    points = []
    for label, when in (('START OF TURN', turn), ('THE 90', the90), ('THE 45', the45),
                        ('WINGS LEVEL', groove), ('RAMP', ramp), ('TOUCHDOWN', touch)):
        if when is None:
            points.append(dict(label=label, t=None))
            continue
        points.append(dict(
            label=label, t=when,
            h=interp_at(T, 'h', when),
            astern_ft=(STERN_M - interp_at(T, 'fore', when)) * FT,
            right_ft=interp_at(T, 'right', when) * FT,
            closure=interp_at(T, 'closure', when),
            sink=interp_at(T, 'sink', when),
        ))
    summary = dict(
        ramp_h=points[4].get('h') if ramp is not None else None,
        td_from_ramp=(interp_at(T, 'fore', touch) - STERN_M) * FT if touch is not None else None,
        td_lineup=interp_at(T, 'right', touch) * FT if touch is not None else None,
        closure_ramp=points[4].get('closure') if ramp is not None else None,
        groove_s=(end_of_approach - groove) if groove is not None else None,
        sink_td=interp_at(T, 'sink', touch - 0.5) if touch is not None and touch - 0.5 >= t[0] else None,
        turn_s=(cut - turn) if turn is not None else None,
    )
    return T, dict(touch=touch, land=land, ramp=ramp, groove=groove, ref=ref, points=points, summary=summary)


# --------------------------------------------------------------------------- drawing helpers
def panel(fig, rect, title, sub=None):
    x, y, w, h = rect
    bg = fig.add_axes(rect, zorder=0)
    bg.set_axis_off()
    bg.add_patch(FancyBboxPatch((0.004, 0.006), 0.992, 0.988, boxstyle='round,pad=0,rounding_size=0.012',
                                transform=bg.transAxes, facecolor=PANEL, edgecolor=PANEL_EDGE, linewidth=1.4))
    # Gold title tab with the vCTF58 slanted edge.
    tab_w = min(0.9, (len(title) * 0.0078 + 0.035) / w)
    th = 0.046 / h
    bg.add_patch(Polygon([(0.004, 1 - th - 0.006), (0.004, 0.994), (tab_w + 0.02, 0.994), (tab_w, 1 - th - 0.006)],
                         closed=True, transform=bg.transAxes, facecolor=GOLD, edgecolor='none'))
    txt(bg, 0.018, 1 - th / 2 - 0.006, title, 19, 'ExtraBold', color='#0a1a24', va='center', transform=bg.transAxes)
    if sub:
        txt(bg, 0.985, 1 - th / 2 - 0.006, sub, 14, 'Medium', color=MUTED, ha='right', va='center', transform=bg.transAxes)
    return bg


def style_axes(ax):
    ax.set_facecolor(PANEL)
    for s in ax.spines.values():
        s.set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=13, length=0, pad=4)
    for lab in ax.get_xticklabels() + ax.get_yticklabels():
        lab.set_fontproperties(F['Medium'])
        lab.set_fontsize(13)
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def fmt(v, unit='', digits=0, sign=False):
    if v is None:
        return '—'
    s = f'{v:+.{digits}f}' if sign else f'{v:.{digits}f}'
    return f'{s}{unit}'


def side(v_ft):
    if v_ft is None:
        return '—'
    if abs(v_ft) < 1.5:
        return 'ON CENTERLINE'
    return f'{abs(v_ft):.0f} FT {"RIGHT" if v_ft > 0 else "LEFT"}'


def draw_carrier(ax, scale=1.0, detail=True, centerline=True):
    """Essex-class plan view in ship-frame metres (x = fore, y = -right so port is up)."""
    hull = [(STERN_M, 0), (STERN_M + 4, -13), (-60, -16), (60, -16), (118, -12), (148, -5), (BOW_M, 0),
            (148, 5), (118, 12), (60, 16), (-60, 16), (STERN_M + 4, 13)]
    ax.add_patch(Polygon([(x, -y) for x, y in hull], closed=True, facecolor='#33434b', edgecolor='#aeb8b6', lw=1.0, zorder=3))
    deck = [(STERN_M + 2, -14), (140, -14), (150, -7), (150, 7), (140, 14), (STERN_M + 2, 14)]
    ax.add_patch(Polygon([(x, -y) for x, y in deck], closed=True, facecolor=DECK, edgecolor='none', zorder=4))
    if centerline:
        ax.plot([STERN_M + 6, 145], [0, 0], color='#f3dc9a', lw=1.0 * scale, ls=(0, (6, 5)), zorder=5)
    if detail:
        # Island on the starboard side (drawn below the deck because port is up).
        ax.add_patch(Rectangle((-5, -24.3), 46, 9, facecolor='#22323a', edgecolor='#aeb8b6', lw=0.8, zorder=5))
        for x0 in (-95, 10, 85):
            ax.add_patch(Rectangle((x0, -7), 14, 14, facecolor='#4b585d', edgecolor='#7c898c', lw=0.6, zorder=5))
        # Deck-edge elevator to port.
        ax.add_patch(Rectangle((-20, 14), 15, 6, facecolor='#4b585d', edgecolor='#aeb8b6', lw=0.6, zorder=5))


# --------------------------------------------------------------------------- render
def render(data, out, pilot_override=None, land_time=None, touch_time=None):
    T, A = analyse(data, touch_time, land_time)
    S = A['summary']
    pts = A['points']
    t_end = A['touch'] if A['touch'] is not None else T['t'][-1]

    fig = plt.figure(figsize=(16, 10), dpi=100, facecolor=BG)
    W, H = 1600, 1000

    def R(x, y, w, h):  # pixel box -> figure rect (origin top-left)
        return (x / W, 1 - (y + h) / H, w / W, h / H)

    # ---------------------------------------------------------------- header
    hdr = fig.add_axes(R(0, 0, W, 150))
    hdr.set_axis_off()
    hdr.set_xlim(0, W)
    hdr.set_ylim(150, 0)
    photo = ASSETS / 'header_photo.png'
    if photo.is_file():
        img = plt.imread(str(photo))
        ph = fig.add_axes(R(18, 16, 236, 122))
        h_img, w_img = img.shape[:2]
        crop_w = int(h_img * 236 / 122)
        x0 = max(0, (w_img - crop_w) // 2 + 40)
        ph.imshow(img[:, x0:x0 + crop_w], aspect='auto')
        ph.set_axis_off()
        ph.add_patch(Rectangle((0, 0), 1, 1, transform=ph.transAxes, fill=False, edgecolor=PANEL_EDGE, lw=1.5))
    txt(hdr, 276, 40, 'vCTF58  •  U.S. NAVAL AVIATION  •  CARRIER LANDING DEBRIEF', 18, 'Bold', GOLD, va='center')
    pilot = pilot_override or data.get('pilot') or 'Unknown pilot'
    txt(hdr, 274, 88, pilot.upper(), 46, 'ExtraBold', INK, va='center')
    plane = str(data.get('aircraft_type') or 'Unknown').upper()
    if plane == 'F4U-1D':
        plane = 'F4U-1D CORSAIR'
    ship = str(data.get('carrier_name') or 'Unknown').strip().upper()
    if ship in ('CV-18', 'WASP', 'USS WASP'):
        ship = 'USS WASP (CV-18)'
    txt(hdr, 276, 128, f'{plane}   •   {ship}', 20, 'SemiBold', MUTED, va='center')
    label, colour = RESULTS.get(data.get('result'), ('NO LANDING', WARN))
    hdr.add_patch(FancyBboxPatch((1296, 34), 286, 88, boxstyle='round,pad=0,rounding_size=8',
                                 facecolor='none', edgecolor=colour, lw=2.2))
    txt(hdr, 1439, 58, 'RESULT', 15, 'Bold', MUTED, ha='center', va='center')
    txt(hdr, 1439, 94, label, 34 if len(label) < 12 else 27, 'ExtraBold', colour, ha='center', va='center')
    hdr.plot([18, W - 18], [148, 148], color=PANEL_EDGE, lw=1.2)

    # ---------------------------------------------------------------- headline numbers
    tiles = [
        ('HEIGHT AT RAMP', fmt(S['ramp_h'], ' ft'), 'above deck'),
        ('TOUCHDOWN', fmt(S['td_from_ramp'], ' ft'), 'past the ramp'),
        ('LINEUP AT TOUCHDOWN', side(S['td_lineup']), 'from centerline'),
        ('CLOSURE AT RAMP', fmt(S['closure_ramp'], ' kt'), 'relative to ship'),
        ('SINK RATE AT TOUCHDOWN', fmt(S['sink_td'], ' fpm'), 'vertical speed'),
        ('STRAIGHTAWAY', fmt(S['groove_s'], ' s', 1), 'wings level to ramp'),
    ]
    tile_w, gap, x = 252, 13, 18
    for title, value, unit in tiles:
        ax = fig.add_axes(R(x, 166, tile_w, 96))
        ax.set_axis_off()
        ax.add_patch(FancyBboxPatch((0.01, 0.02), 0.98, 0.96, boxstyle='round,pad=0,rounding_size=0.06',
                                    transform=ax.transAxes, facecolor=PANEL, edgecolor=GRID, lw=1.2))
        ax.add_patch(Rectangle((0.01, 0.02), 0.022, 0.96, transform=ax.transAxes, facecolor=GOLD, edgecolor='none'))
        txt(ax, 0.08, 0.80, title, 15, 'Bold', GOLD, va='center', transform=ax.transAxes)
        txt(ax, 0.08, 0.47, value, 31 if len(value) < 13 else 24, 'ExtraBold', INK, va='center', transform=ax.transAxes)
        txt(ax, 0.08, 0.15, unit, 13, 'Medium', MUTED, va='center', transform=ax.transAxes)
        x += tile_w + gap

    # ---------------------------------------------------------------- plan view of the pass
    panel(fig, R(18, 278, 930, 520), 'THE PASS  —  SEEN FROM ABOVE', 'ship frame  •  ship moving right  •  port side up')
    pv = fig.add_axes(R(30, 330, 910, 460))
    pv.set_facecolor(SEA)
    x_ft, y_ft = T['fore'], -T['right']           # metres; port up
    mask = T['t'] <= (A['land'] if A['land'] is not None else t_end) + 4
    seg_x, seg_y, seg_h = x_ft[mask], y_ft[mask], T['h'][mask]
    xs = np.concatenate([seg_x, [STERN_M, BOW_M]])
    ys = np.concatenate([seg_y, [PORT_M, STBD_M]])
    pad = 30
    x0, x1 = xs.min() - pad, xs.max() + pad
    y0, y1 = ys.min() - pad, ys.max() + pad
    # Equal aspect: widen whichever span is short for the 890x496 box.
    box_ratio = 910 / 460
    if (x1 - x0) / (y1 - y0) < box_ratio:
        c, half = (x0 + x1) / 2, (y1 - y0) * box_ratio / 2
        x0, x1 = c - half, c + half
    else:
        c, half = (y0 + y1) / 2, (x1 - x0) / box_ratio / 2
        y0, y1 = c - half, c + half
    pv.set_xlim(x0, x1)
    pv.set_ylim(y0, y1)
    pv.set_aspect('equal')
    pv.set_xticks([])
    pv.set_yticks([])
    for s in pv.spines.values():
        s.set_visible(False)
    # Range rings from the ramp every 500 ft.
    for r_ft in range(500, 5001, 500):
        r = r_ft / FT
        th = np.linspace(0, 2 * np.pi, 400)
        pv.plot(STERN_M + r * np.cos(th), r * np.sin(th), color=GRID, lw=0.9, zorder=1)
        lx, ly = STERN_M - r * math.cos(math.radians(30)), r * math.sin(math.radians(30))
        if x0 < lx < x1 and y0 < ly < y1:
            txt(pv, lx, ly, f'{r_ft:,} ft', 12, 'SemiBold', '#3f6378', ha='center', va='center', zorder=2,
                bbox=dict(facecolor=SEA, edgecolor='none', pad=1))
    pv.plot([x0, STERN_M], [0, 0], color='#2c5168', lw=1.0, ls=(0, (2, 4)), zorder=1)
    draw_carrier(pv)
    # Track coloured by height above deck.
    xy = np.column_stack([seg_x, seg_y])
    segs = np.stack([xy[:-1], xy[1:]], axis=1)
    hmax = max(150.0, float(np.nanmax(seg_h)))
    lc = LineCollection(segs, cmap=HEIGHT_CMAP, norm=plt.Normalize(0, hmax), linewidths=5, capstyle='round', zorder=6)
    lc.set_array((seg_h[:-1] + seg_h[1:]) / 2)
    lc.set_path_effects([pe.Stroke(linewidth=8, foreground='#02090e'), pe.Normal()])
    pv.add_collection(lc)
    # Direction arrows.
    for frac in (0.12, 0.3, 0.5, 0.68):
        i = int((len(seg_x) - 2) * frac)
        pv.annotate('', xy=(seg_x[i + 1], seg_y[i + 1]), xytext=(seg_x[i], seg_y[i]),
                    arrowprops=dict(arrowstyle='-|>', color=INK, lw=0, mutation_scale=22), zorder=7)
    # Checkpoints.
    span = x1 - x0
    for k, p in enumerate(pts):
        if p['t'] is None:
            continue
        px, py = interp_at(T, 'fore', p['t']), -interp_at(T, 'right', p['t'])
        is_td = p['label'] == 'TOUCHDOWN'
        pv.scatter([px], [py], s=170 if is_td else 110, marker='X' if is_td else 'o', color=GOLD if not is_td else WARN,
                   edgecolor='#02090e', linewidth=1.6, zorder=9)
        if p['label'] in ('RAMP', 'TOUCHDOWN'):
            continue  # labelled in the deck close-up and table
        dx = -0.075 * span if py >= 0 else -0.06 * span
        dy = (0.06 if py >= 0 else -0.07) * span
        if p['label'] == 'WINGS LEVEL':
            dx, dy = -0.04 * span, -0.07 * span
        tx = min(max(px + dx, x0 + 0.06 * span), x1 - 0.06 * span)
        ty = min(max(py + dy, y0 + 0.09 * (y1 - y0)), y1 - 0.09 * (y1 - y0))
        pv.annotate(f"{p['label']}\n{p['h']:.0f} ft", xy=(px, py), xytext=(tx, ty),
                    fontproperties=F['Bold'], fontsize=14, color=INK, ha='center', va='center', zorder=10,
                    bbox=dict(boxstyle='round,pad=0.35', facecolor='#0b2232', edgecolor=GOLD, lw=1.2),
                    arrowprops=dict(arrowstyle='-', color=GOLD, lw=1.2))
    # Height legend.
    cax = fig.add_axes(R(760, 758, 160, 10))
    cax.imshow(np.linspace(0, 1, 256)[None, :], aspect='auto', cmap=HEIGHT_CMAP, extent=(0, hmax, 0, 1))
    cax.set_yticks([])
    cax.set_xticks([0, hmax])
    cax.set_xticklabels(['deck', f'{hmax:.0f} ft'])
    cax.tick_params(colors=MUTED, length=0, labelsize=12, pad=2)
    for lab in cax.get_xticklabels():
        lab.set_fontproperties(F['SemiBold'])
        lab.set_fontsize(12)
    for s in cax.spines.values():
        s.set_visible(False)
    txt(fig.axes[-1], 0.5, 2.6, 'HEIGHT ABOVE DECK', 12, 'Bold', MUTED, ha='center', va='center', transform=cax.transAxes)

    # ---------------------------------------------------------------- checkpoint table
    panel(fig, R(962, 278, 620, 300), 'CHECKPOINTS')
    tb = fig.add_axes(R(962, 318, 620, 256))
    tb.set_axis_off()
    tb.set_xlim(0, 620)
    tb.set_ylim(256, 0)
    cols = [(18, 'left', ''), (262, 'right', 'HEIGHT'), (378, 'right', 'FROM RAMP'), (480, 'right', 'LINEUP'), (600, 'right', 'CLOSURE')]
    for cx, ha, name in cols:
        txt(tb, cx, 16, name, 14, 'Bold', MUTED, ha=ha, va='center')
    row_h = 38
    for r, p in enumerate(pts):
        y = 50 + r * row_h
        if r % 2 == 0:
            tb.add_patch(Rectangle((8, y - row_h / 2), 604, row_h, facecolor='#0f2b3e', edgecolor='none'))
        txt(tb, 18, y, p['label'], 18, 'Bold', GOLD if p['t'] is not None else GOLD_DIM, va='center')
        if p['t'] is None:
            txt(tb, 600, y, 'not flown / not detected', 15, 'Medium', MUTED, ha='right', va='center')
            continue
        astern = p['astern_ft']
        if p['label'] == 'RAMP' or abs(astern) < 1:
            astern_s = 'at ramp'
        elif astern > 0:
            astern_s = f'{astern:,.0f} behind'
        else:
            astern_s = f'{-astern:,.0f} past'
        lineup = 'ctr' if abs(p['right_ft']) < 1.5 else f"{abs(p['right_ft']):,.0f} ft {'R' if p['right_ft'] > 0 else 'L'}"
        vals = [f"{p['h']:.0f} ft", astern_s, lineup, f"{p['closure']:.0f} kt"]
        for (cx, ha, _), v in zip(cols[1:], vals):
            txt(tb, cx, y, v, 18, 'SemiBold', INK, ha=ha, va='center')

    # ---------------------------------------------------------------- profile (height & closure vs time)
    panel(fig, R(962, 590, 620, 236), 'APPROACH PROFILE', 'seconds before touchdown')
    t0 = max(T['t'][0], t_end - 45)
    sel = (T['t'] >= t0) & (T['t'] <= t_end + 0.01)
    tt = T['t'][sel] - t_end
    ph = fig.add_axes(R(1016, 634, 548, 104))
    style_axes(ph)
    ph.fill_between(tt, 0, T['h'][sel], color=GOLD, alpha=0.12, lw=0)
    ph.plot(tt, T['h'][sel], color=GOLD, lw=3)
    ph.set_ylim(0, max(60, float(T['h'][sel].max()) * 1.15))
    ph.set_xlim(tt[0], 0)
    ph.set_xticklabels([])
    ph.set_ylabel('HEIGHT ft', fontproperties=F['Bold'], fontsize=12, color=MUTED)
    pc = fig.add_axes(R(1016, 746, 548, 50))
    style_axes(pc)
    pc.plot(tt, T['closure'][sel], color='#5fc8ff', lw=2.4)
    lo, hi = float(T['closure'][sel].min()), float(T['closure'][sel].max())
    pc.set_ylim(math.floor(lo / 10) * 10 - 5, math.ceil(hi / 10) * 10 + 5)
    pc.set_xlim(tt[0], 0)
    pc.yaxis.set_major_locator(matplotlib.ticker.MaxNLocator(2))
    pc.set_ylabel('CLOSURE kt', fontproperties=F['Bold'], fontsize=12, color=MUTED)
    for p in pts:
        if p['t'] is None or p['t'] - t_end < tt[0]:
            continue
        for ax in (ph, pc):
            ax.axvline(p['t'] - t_end, color=GOLD_DIM, lw=1, ls=(0, (3, 3)))
        short = {'START OF TURN': 'TURN', 'THE 90': '90', 'THE 45': '45', 'WINGS LEVEL': 'LEVEL',
                 'RAMP': 'RAMP', 'TOUCHDOWN': 'TD'}[p['label']]
        txt(ph, p['t'] - t_end, ph.get_ylim()[1] * 0.97, short, 12, 'Bold', GOLD, ha='center', va='top',
            bbox=dict(facecolor=PANEL, edgecolor='none', pad=1))

    # ---------------------------------------------------------------- deck close-up
    panel(fig, R(18, 812, 930, 172), 'TOUCHDOWN ON DECK', 'stern half of the flight deck')
    dk = fig.add_axes(R(30, 864, 910, 112))
    dk.set_facecolor(PANEL)
    dk.set_axis_off()
    dk.set_xlim(STERN_M - 22, 40)
    dk.set_ylim(-30, 24)
    dk.set_aspect('auto')
    draw_carrier(dk, detail=False)
    # Distance markers from the ramp.
    for d_ft in range(100, 501, 100):
        xm = STERN_M + d_ft / FT
        if xm < 40:
            dk.plot([xm, xm], [14, 15.5], color=INK, lw=1, zorder=6)
            txt(dk, xm, 17.5, f'{d_ft} ft', 11, 'SemiBold', MUTED, ha='center', va='center', zorder=6)
    txt(dk, STERN_M + 3, 17.5, 'RAMP', 14, 'Bold', GOLD, ha='center', va='center', zorder=6)
    dk.plot([STERN_M + 2, STERN_M + 2], [14, 15.5], color=GOLD, lw=1.4, zorder=6)
    fin = (T['t'] >= t_end - 4) & (T['t'] <= t_end + 0.01)
    dk.plot(T['fore'][fin], -T['right'][fin], color=GOLD, lw=2.5, zorder=7)
    if A['touch'] is not None:
        fx_, fy_ = interp_at(T, 'fore', A['touch']), -interp_at(T, 'right', A['touch'])
        dk.scatter([fx_], [fy_], marker='X', s=190, color=WARN, edgecolor='#02090e', lw=1.6, zorder=9)
        lbl = f"TOUCHDOWN  {S['td_from_ramp']:.0f} ft past the ramp  •  {side(S['td_lineup']).lower()}"
        dk.annotate(lbl, xy=(fx_, fy_), xytext=(fx_, -24.5), fontproperties=F['Bold'], fontsize=15, color=INK,
                    ha='center', va='center', zorder=9, arrowprops=dict(arrowstyle='-', color=WARN, lw=1.2))
    else:
        txt(dk, -45, -23.5, 'No timed touchdown in the recording', 15, 'Bold', MUTED, ha='center', va='center')

    # ---------------------------------------------------------------- footer
    ft = fig.add_axes(R(962, 840, 620, 144))
    ft.set_axis_off()
    ft.add_patch(FancyBboxPatch((0.004, 0.02), 0.992, 0.96, boxstyle='round,pad=0,rounding_size=0.04',
                                transform=ft.transAxes, facecolor=PANEL, edgecolor=GRID, lw=1.2))
    lines = [
        ('TIME IN THE TURN', fmt(S['turn_s'], ' s', 1)),
        ('SAMPLES', f"{len(T['t'])}  over {T['t'][-1] - T['t'][0]:.0f} s"),
    ]
    for i, (k, v) in enumerate(lines):
        txt(ft, 0.04, 0.78 - i * 0.24, k, 15, 'Bold', GOLD, va='center', transform=ft.transAxes)
        txt(ft, 0.96, 0.78 - i * 0.24, v, 17, 'SemiBold', INK, ha='right', va='center', transform=ft.transAxes)
    txt(ft, 0.04, 0.2, 'Measured from DCS telemetry. Not an LSO grade; wire and arrestment are not detected.',
        12.5, 'Medium', MUTED, va='center', transform=ft.transAxes)
    txt(ft, 0.96, 0.07, f'TRAP SHEET v{VERSION}', 11, 'Bold', GOLD_DIM, ha='right', va='center', transform=ft.transAxes)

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
