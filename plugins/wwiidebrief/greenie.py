"""Greenie board and pilot history from the saved recovery JSON files.

Reads tools/wwii_carrier_debrief/recoveries/wwii_recovery_*.json (written by the
realtime worker). Grades come from GTFreeFlyer's WWII Carrier Recovery script
when it was running; ungraded traps still count toward boarding rate.

Traditional board colors: green OK (A), yellow fair (B), brown no-grade (C),
red cut (D/F), blue bolter; wave-offs dark gray; ungraded traps light gray.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

JSON_RE = re.compile(r'^wwii_recovery_(.+)\.json$')
TRAP_RESULTS = {'land_event_unverified', 'deck_stopped_unverified', 'deck_touch_unverified'}

CATS = {
    # key: (label in square, board color, emoji, words)
    'ok': ('OK', '#3fbf6f', '🟩', 'OK'),
    'fair': ('F', '#e8c547', '🟨', 'fair'),
    'nograde': ('NG', '#9a6b3c', '🟫', 'no grade'),
    'cut': ('C', '#e0524f', '🟥', 'cut'),
    'bolter': ('B', '#4a8fe0', '🟦', 'bolter'),
    'waveoff': ('WO', '#5b6770', '⬛', 'wave-off'),
    'ungraded': ('—', '#a9b4ba', '⬜', 'not graded'),
}


def norm(name):
    return re.sub(r'[^0-9a-z]', '', str(name or '').lower())


def category(p):
    if p['result'] == 'bolter_graded':
        return 'bolter'
    if p['result'] == 'waveoff_graded':
        return 'waveoff'
    g = (p.get('grade') or '')[:1].upper()
    if not g:
        return 'ungraded'
    return {'A': 'ok', 'B': 'fair', 'C': 'nograde'}.get(g, 'cut')


def _recorded(data):
    """The pass's own time (recorded_utc), if the record has one; older records fall back to the file time."""
    try:
        return datetime.strptime(str(data.get('recorded_utc')), '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def load_passes(directory):
    """All passes, oldest first."""
    out = []
    directory = Path(directory)
    if not directory.is_dir():
        return out
    for path in directory.glob('wwii_recovery_*.json'):
        m = JSON_RE.match(path.name)
        if not m:
            continue
        try:
            data = json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            continue
        result = data.get('result')
        if result not in TRAP_RESULTS and result not in ('bolter_graded', 'waveoff_graded'):
            continue
        pilot = str(data.get('pilot_display') or data.get('pilot') or '').strip()
        if not pilot:
            continue
        g = data.get('lso_grade') if isinstance(data.get('lso_grade'), dict) else {}
        deductions = []
        for sec in g.get('sections', []) or []:
            try:
                pts = float(sec.get('points') or 0)
            except (TypeError, ValueError):
                pts = 0.0
            if pts < 0 and sec.get('name') not in ('BOLTER',):
                worst = min(sec.get('items') or [{'text': '', 'points': 0}],
                            key=lambda it: float(it.get('points') or 0))
                deductions.append((str(sec.get('name')), pts, str(worst.get('text', ''))))
        p = {
            'track': m.group(1), 'pilot': pilot, 'result': result,
            'aircraft': data.get('aircraft_type'), 'carrier': data.get('carrier_name'),
            'grade': g.get('grade'), 'score': g.get('score'), 'wire': g.get('wire'),
            'reason': g.get('waveoff_reason'), 'deductions': deductions,
            'when': _recorded(data) or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc),
            'mtime': path.stat().st_mtime,
        }
        p['cat'] = category(p)
        out.append(p)
    # in the order they were flown (a pass re-rendered with a late grade keeps its place)
    out.sort(key=lambda p: (p['when'], p['track']))
    return out


def assign_identities(passes, recorded=None, names_to_ucids=None, discord_by_ucid=None, mode='discord'):
    """Give each pass an 'ident' so one pilot under several names shows as one row.

    recorded: {track id: {'ucid', 'discord_id'}} saved when the pass was flown.
    names_to_ucids: {normalized name: set of UCIDs} from the bot's player name history, for older passes.
    discord_by_ucid: {UCID: Discord id} from /link.
    mode: 'discord' (linked Discord account, else UCID, else name), 'ucid' (UCID, else name) or 'name'."""
    recorded = recorded or {}
    names_to_ucids = names_to_ucids or {}
    discord_by_ucid = discord_by_ucid or {}
    mode = str(mode or 'discord').strip().lower()
    for p in passes:
        p['ident'] = 'n:' + norm(p['pilot'])
        if mode == 'name':
            continue
        rec = recorded.get(p['track']) or {}
        ucid = rec.get('ucid')
        if not ucid:
            found = names_to_ucids.get(norm(p['pilot'])) or set()
            if len(found) == 1:          # a name used by more than one player stays as a name
                ucid = next(iter(found))
        if not ucid:
            continue
        p['ucid'] = ucid
        discord_id = discord_by_ucid.get(ucid) or rec.get('discord_id')
        if mode == 'discord' and discord_id:
            p['ident'] = f'd:{discord_id}'
        else:
            p['ident'] = f'u:{ucid}'
    return passes


def fingerprint(passes):
    h = hashlib.sha256()
    for p in passes:
        h.update(f"{p['track']}|{p['cat']}|{p['grade']}|{p['score']}|{p['pilot']}|{p.get('ident')}\n".encode())
    return h.hexdigest()[:20]


def personal_best(ps, best_days=0, now=None):
    """Best graded trap (highest score; on a tie the earlier one, which set the mark).
    best_days > 0 looks only at the last that many days; 0 = all time."""
    traps = [p for p in ps if p['score'] is not None and p['result'] in TRAP_RESULTS]
    if best_days and best_days > 0:
        since = (now or datetime.now(timezone.utc)) - timedelta(days=best_days)
        traps = [p for p in traps if p['when'] >= since]
    if not traps:
        return None, False
    best = max(traps, key=lambda p: (float(p['score']), -p['when'].timestamp()))
    # "New" when the latest pass set it, and it beat at least one earlier trap in the window.
    return best, bool(best is ps[-1] and len(traps) > 1)


def pilot_stats(passes, best_days=0, avg_min_landings=0, avg_passes=10):
    """Per pilot (keyed by normalized name): display name, passes, averages, boarding rate, personal best.
    avg_min_landings: the average grade is given once a pilot has that many traps (0 = from the first).
    avg_passes: the average covers the pilot's last N passes (0 = every pass on file)."""
    by = defaultdict(list)
    for p in passes:
        by[p.get('ident') or norm(p['pilot'])].append(p)
    stats = {}
    for key, ps in by.items():
        graded = [p for p in ps if p['score'] is not None]
        window = ps[-avg_passes:] if avg_passes else ps
        avg_graded = [p for p in window if p['score'] is not None]
        traps = sum(1 for p in ps if p['result'] in TRAP_RESULTS)
        attempts = traps + sum(1 for p in ps if p['cat'] in ('bolter', 'waveoff'))
        dcount, dpts, dtext = Counter(), defaultdict(float), {}
        for p in graded:
            for name, pts, text in p['deductions']:
                dcount[name] += 1
                dpts[name] += pts
                dtext.setdefault(name, text)
        common = [(name, n, dpts[name] / n, dtext[name]) for name, n in dcount.most_common(3)]
        best, best_new = personal_best(ps, best_days)
        stats[key] = {
            'best': best, 'best_is_new': best_new,
            'pilot': ps[-1]['pilot'], 'passes': ps, 'traps': traps, 'attempts': attempts,
            'boarding': (traps / attempts) if attempts else None,
            'avg': (sum(float(p['score']) for p in avg_graded) / len(avg_graded))
                   if avg_graded and traps >= (avg_min_landings or 0) else None,
            'avg_waiting': (avg_min_landings or 0) if avg_graded and traps < (avg_min_landings or 0) else 0,
            'avg_passes': avg_passes,
            'graded': len(graded), 'common': common, 'last': ps[-1]['when'],
        }
    return stats


def letter(avg):
    if avg is None:
        return '—'
    for cut, g in ((97, 'A+'), (93, 'A'), (90, 'A-'), (87, 'B+'), (83, 'B'), (80, 'B-'),
                   (77, 'C+'), (73, 'C'), (70, 'C-'), (67, 'D+'), (63, 'D'), (60, 'D-')):
        if avg >= cut:
            return g
    return 'F'


def board_rows(stats, columns=10, max_pilots=25):
    rows = list(stats.values())
    rows.sort(key=lambda s: (s['avg'] is None, -(s['avg'] or 0), -s['traps'], s['pilot'].lower()))
    return [dict(s, recent=s['passes'][-columns:]) for s in rows[:max_pilots]]


# --------------------------------------------------------------------------- board image
SEPARATORS = re.compile(r'\s*[_|/\\\[\(]\s*')


def short_name(name, aliases=None):
    """Board display name: a configured alias, else the name as flown."""
    for full, alias in (aliases or {}).items():
        if norm(full) == norm(name) and str(alias).strip():
            return str(alias).strip()
    return name


def fit_name(name, fontprop, max_px, sizes=(22, 20, 18, 16)):
    """Largest size that fits; if none, drop squadron tags after _ | / [ ( ; finally trim with an ellipsis."""
    from matplotlib.textpath import TextPath

    def width(text, size):
        fp = fontprop.copy()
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


def render_board(passes, out_png, assets_dir=None, columns=10, max_pilots=25, title='GREENIE BOARD',
                 aliases=None, best_days=0, branding=None, min_landings=0, avg_min_landings=0, avg_passes=10):
    """min_landings: a pilot appears once they have that many traps (0 = from their first pass)."""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from matplotlib.patches import FancyBboxPatch, Rectangle

    fonts = {}
    for w in ('Medium', 'SemiBold', 'Bold', 'ExtraBold'):
        f = Path(assets_dir or '.') / f'BarlowCondensed-{w}.ttf'
        if f.is_file():
            font_manager.fontManager.addfont(str(f))
            fonts[w] = font_manager.FontProperties(fname=str(f))
        else:
            fonts[w] = font_manager.FontProperties(family='DejaVu Sans Condensed')

    BG, PANEL, EDGE, GOLD, INK, MUTED, GRID = ('#06141f', '#0c2131', '#c9a045', '#f2b632', '#f4efe2',
                                               '#8aa3b0', '#183447')
    b = branding or {}
    accent = str(b.get('accent_color') or '').strip().lstrip('#')
    if re.fullmatch(r'[0-9a-fA-F]{6}', accent):
        rgb = [int(accent[i:i + 2], 16) for i in (0, 2, 4)]
        GOLD = '#' + accent.lower()
        EDGE = '#' + ''.join(f'{round(c * 0.82 + g * 0.18):02x}' for c, g in zip(rgb, (6, 20, 31)))
    stats = pilot_stats(passes, best_days, avg_min_landings, avg_passes)
    min_landings = max(0, int(min_landings or 0))
    waiting = 0
    if min_landings:
        waiting = sum(1 for s in stats.values() if s['traps'] < min_landings)
        stats = {k: s for k, s in stats.items() if s['traps'] >= min_landings}
    rows = board_rows(stats, columns, max_pilots)
    W = 1600
    row_h, top, legend_h = 64, 196, 96
    H = top + max(1, len(rows)) * row_h + legend_h + 40
    fig = plt.figure(figsize=(W / 100, H / 100), dpi=100, facecolor=BG)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(0, W)
    ax.set_ylim(H, 0)
    ax.set_axis_off()

    def t(x, y, s, size, w='Medium', c=INK, ha='left', va='center'):
        ax.text(x, y, s, fontproperties=fonts[w], fontsize=size, color=c, ha=ha, va=va)

    photo, stock = Path(assets_dir or '.') / 'header_photo.png', True
    custom = str(b.get('header_image') or '').strip()
    if custom:
        cp = Path(custom) if Path(custom).is_absolute() else Path(assets_dir or '.').parent / custom
        if cp.is_file():
            photo, stock = cp, False
    if photo.is_file():
        img = plt.imread(str(photo))
        ph = fig.add_axes((18 / W, 1 - 138 / H, 236 / W, 122 / H))
        hh, ww = img.shape[:2]
        if ww / hh >= 236 / 122:
            cw = int(hh * 236 / 122)
            x0 = min(max(0, (ww - cw) // 2 + (40 if stock else 0)), ww - cw)
            img = img[:, x0:x0 + cw]
        else:
            ch = int(ww * 122 / 236)
            img = img[(hh - ch) // 2:(hh - ch) // 2 + ch]
        ph.imshow(img, aspect='auto')
        ph.set_axis_off()
    line = '  •  '.join(x for x in (str(b.get('group_name') or '').strip(), str(b.get('group_tagline') or '').strip(),
                                    'LANDING SIGNAL OFFICER') if x)
    t(276, 42, line, 18 if len(line) < 70 else 15, 'Bold', GOLD)
    t(274, 90, title, 46, 'ExtraBold')
    total = len(passes)
    graded = sum(1 for p in passes if p['score'] is not None)
    t(276, 128, f'{total} passes recorded  •  {graded} graded  •  updated '
      f'{datetime.now(timezone.utc).strftime("%d %b %Y %H:%M")} UTC', 18, 'SemiBold', MUTED)
    ax.plot([18, W - 18], [148, 148], color=EDGE, lw=1.2)

    # column layout
    x_name, x_sq, sq, gap = 36, 330, 50, 8
    x_avg = x_sq + columns * (sq + gap) + 30
    x_best = x_avg + 150
    x_board, x_pass = x_best + 175, x_best + 300
    t(x_name, 176, 'PILOT', 15, 'Bold', MUTED)
    t(x_sq, 176, f'LAST {columns} PASSES  (oldest to newest • number = wire)', 15, 'Bold', MUTED)
    t(x_avg, 176, f'AVG • LAST {avg_passes}' if avg_passes else 'AVG GRADE', 15, 'Bold', MUTED)
    t(x_best, 176, 'PERSONAL BEST' if not best_days or best_days <= 0 else f'BEST, LAST {best_days} DAYS',
      15, 'Bold', MUTED)
    t(x_board, 176, 'BOARDING', 15, 'Bold', MUTED)
    t(x_pass, 176, 'PASSES', 15, 'Bold', MUTED)
    if not rows:
        t(W / 2, top + row_h / 2, f'No pilot has {min_landings} landings yet.' if passes and min_landings
          else 'No passes recorded yet.', 20, 'SemiBold', MUTED, ha='center')
    for i, r in enumerate(rows):
        y = top + i * row_h
        if i % 2 == 0:
            ax.add_patch(Rectangle((18, y), W - 36, row_h, facecolor=PANEL, edgecolor='none'))
        cy = y + row_h / 2
        name, size = fit_name(short_name(r['pilot'], aliases), fonts['Bold'], x_sq - x_name - 18)
        t(x_name, cy, name, size, 'Bold')
        recent = r['recent']
        pad = columns - len(recent)
        for k in range(columns):
            x = x_sq + k * (sq + gap)
            if k < pad:
                ax.add_patch(FancyBboxPatch((x, cy - sq / 2), sq, sq, boxstyle='round,pad=0,rounding_size=5',
                                            facecolor='none', edgecolor=GRID, lw=1.2))
                continue
            p = recent[k - pad]
            lab, col, _, _ = CATS[p['cat']]
            if p is r.get('best'):   # personal best: a gold ring just outside the square
                ax.add_patch(FancyBboxPatch((x - 4, cy - sq / 2 - 4), sq + 8, sq + 8,
                                            boxstyle='round,pad=0,rounding_size=7', facecolor='none',
                                            edgecolor=GOLD, lw=2.6))
            ax.add_patch(FancyBboxPatch((x, cy - sq / 2), sq, sq, boxstyle='round,pad=0,rounding_size=5',
                                        facecolor=col, edgecolor='#02080c', lw=1.2))
            inner = str(p['wire']) if p['wire'] and p['cat'] in ('ok', 'fair', 'nograde', 'cut') else lab
            dark = p['cat'] in ('fair', 'ungraded')
            t(x + sq / 2, cy, inner, 20 if len(inner) < 3 else 15, 'ExtraBold', '#10202b' if dark else INK,
              ha='center')
        avg = r['avg']
        col = (CATS['ok'][1] if avg >= 90 else CATS['fair'][1] if avg >= 80 else CATS['nograde'][1]
               if avg >= 70 else CATS['cut'][1]) if avg is not None else MUTED
        if r.get('avg_waiting'):
            # not enough landings for an average yet: show progress instead
            t(x_avg, cy - 9, '—', 24, 'ExtraBold', MUTED)
            t(x_avg, cy + 14, f"after {r['avg_waiting']} traps ({r['traps']} so far)", 12.5, 'SemiBold', MUTED)
        else:
            t(x_avg, cy, letter(avg), 28, 'ExtraBold', col)
            if avg is not None:
                t(x_avg + 62, cy, f'{avg:.1f}', 18, 'SemiBold', MUTED)
        best = r.get('best')
        if best is not None:
            sc = float(best['score'])
            bcol = (CATS['ok'][1] if sc >= 90 else CATS['fair'][1] if sc >= 80 else CATS['nograde'][1]
                    if sc >= 70 else CATS['cut'][1])
            t(x_best, cy - 9, f"{best.get('grade') or letter(sc)}", 24, 'ExtraBold', bcol)
            t(x_best + 52, cy - 9, f'{sc:.1f}', 18, 'SemiBold', INK)
            sub = (f"wire {best['wire']} • " if best.get('wire') else '') + best['when'].strftime('%d %b')
            t(x_best, cy + 15, sub, 13, 'Medium', MUTED)
            if r.get('best_is_new'):
                ax.add_patch(FancyBboxPatch((x_best + 108, cy - 21), 40, 22, boxstyle='round,pad=0,rounding_size=4',
                                            facecolor=GOLD, edgecolor='none'))
                t(x_best + 128, cy - 10, 'NEW', 13, 'ExtraBold', '#10202b', ha='center')
        else:
            t(x_best, cy, '—', 24, 'ExtraBold', MUTED)
        b = r['boarding']
        t(x_board, cy, '—' if b is None else f'{b * 100:.0f}%', 26, 'ExtraBold', INK)
        t(x_pass, cy, f"{len(r['passes'])}", 24, 'Bold', INK)
        t(x_pass + 44, cy, f"{r['traps']} trap{'' if r['traps'] == 1 else 's'}", 15, 'Medium', MUTED)

    ly = top + max(1, len(rows)) * row_h + 26
    ax.add_patch(FancyBboxPatch((18, ly), W - 36, legend_h - 20, boxstyle='round,pad=0,rounding_size=8',
                                facecolor=PANEL, edgecolor=GRID, lw=1.2))
    x = 40
    for key in ('ok', 'fair', 'nograde', 'cut', 'bolter', 'waveoff', 'ungraded'):
        lab, col, _, words = CATS[key]
        ax.add_patch(FancyBboxPatch((x, ly + 18), 30, 30, boxstyle='round,pad=0,rounding_size=4',
                                    facecolor=col, edgecolor='#02080c', lw=1))
        t(x + 40, ly + 33, words, 16, 'SemiBold')
        x += 40 + len(words) * 9 + 60
    t(40, ly + 62, 'Grades from GTFreeFlyer\'s WWII Carrier Recovery script (A = OK, B = fair, C = no grade, '
      'D/F = cut). Boarding rate = traps ÷ (traps + bolters + wave-offs).'
      + (f'  Pilots join the board after {min_landings} landing{"s" if min_landings != 1 else ""}'
         + (f' ({waiting} not there yet).' if waiting else '.') if min_landings else ''), 13.5, 'Medium', MUTED)
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, facecolor=BG, dpi=100)
    plt.close(fig)
    return out_png


# --------------------------------------------------------------------------- pilot history text
def pilot_summary(stats_entry, recent=5, best_days=0):
    s = stats_entry
    squares = ''.join(CATS[p['cat']][2] for p in s['passes'][-10:])
    lines = [squares]
    avg = s['avg']
    if s.get('avg_waiting'):
        lines.append(f"**Average:** after {s['avg_waiting']} landings ({s['traps']} so far)")
    else:
        label = f"Average (last {s['avg_passes']} passes)" if s.get('avg_passes') else 'Average'
        lines.append(f"**{label}:** {letter(avg)} ({avg:.1f})" if avg is not None else f'**{label}:** no graded passes yet')
    b = s['boarding']
    lines.append(f"**Boarding rate:** {b * 100:.0f}% ({s['traps']} of {s['attempts']})" if b is not None
                 else '**Boarding rate:** —')
    best = s.get('best')
    if best is not None:
        wire = f", wire {best['wire']}" if best.get('wire') else ''
        lines.append(f"**Personal best{f' (last {best_days} days)' if best_days else ''}:** {best.get('grade') or letter(float(best['score']))} "
                     f"({float(best['score']):.1f}{wire}, {best['when'].strftime('%d %b %Y')})")
    out = {'header': '\n'.join(lines), 'recent': [], 'common': []}
    for p in reversed(s['passes'][-recent:]):
        what = CATS[p['cat']][3]
        if p['cat'] in ('ok', 'fair', 'nograde', 'cut'):
            what = f"wire {p['wire']}" if p['wire'] else 'trap'
        elif p['cat'] == 'ungraded':
            what = 'trap, not graded'
        grade = f"**{p['grade']}** {float(p['score']):.1f}" if p['score'] is not None else '—'
        worst = min(p['deductions'], key=lambda d: d[1]) if p['deductions'] else None
        tail = f" — {worst[0].title()}: {worst[2]}" if worst and worst[2] else ''
        if p['reason']:
            tail = f" — {p['reason']}"
        out['recent'].append(f"{CATS[p['cat']][2]} {p['when'].strftime('%d %b %H:%M')}Z  {grade}  {what}{tail}"[:220])
    for name, n, avg_pts, text in s['common']:
        out['common'].append(f"**{name.title()}** — {n}× (avg {avg_pts:.1f} pts). e.g. {text}"[:220])
    return out
