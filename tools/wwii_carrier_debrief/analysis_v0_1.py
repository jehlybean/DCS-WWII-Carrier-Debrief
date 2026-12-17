#!/usr/bin/env python3
"""vCTF58 WWII recovery descriptive analysis v0.1 -- offline, read-only source.

Computes carrier-relative geometry and recorded v0.4 velocity without grading.
The optional --touch-time and --land-time parameters are OPERATOR-SUPPLIED
DCS event timestamps, because recovery JSON v0.3/v0.4 has no event records.
DCS LAND does not establish a hooked arrestment, wire, LSO grade or trap.
DCS getPosition aircraft model origin + approximate deck height does not
establish landing-gear clearance or ramp safety.
"""
from __future__ import annotations
import argparse
import json
import math
from pathlib import Path
from statistics import mean, median

FT = 3.28083989501312
STERN_M, BOW_M = -130.569, 154.314
PORT_M, STBD_M = -26.233, 24.268
DECK_REFERENCE_M = 19.251  # provisional model reference, NOT ramp clearance
KNOTS_PER_MPS = 1.9438444924406
KIN_KEYS = (
    'aircraft_groundspeed_kt', 'carrier_groundspeed_kt',
    'carrier_relative_speed_kt', 'aircraft_vertical_speed_fpm',
    'aircraft_descent_rate_fpm',
)


def finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def measured_points(data):
    pts = []
    for sample in data['samples']:
        a, c = sample['aircraft'], sample['carrier']
        t = float(sample['time'])
        dx, dz = float(a['x']) - float(c['x']), float(a['z']) - float(c['z'])
        fx, fz = c['forward']
        rx, rz = c['right']
        p = {
            'time_s': t,
            'fore_m': dx * float(fx) + dz * float(fz),
            'lateral_ft': (dx * float(rx) + dz * float(rz)) * FT,
            'height_above_provisional_reference_ft': (float(a['alt_m']) - DECK_REFERENCE_M) * FT,
            'kinematics': {},
        }
        kin = sample.get('kinematics')
        if isinstance(kin, dict):
            for key in KIN_KEYS:
                val = finite_number(kin.get(key))
                if val is not None:
                    p['kinematics'][key] = val
        pts.append(p)
    if len(pts) < 3 or any(b['time_s'] <= a['time_s'] for a, b in zip(pts, pts[1:])):
        raise ValueError('Require at least three strictly time-increasing samples')
    return pts


def interpolate(p, q, fraction):
    return {key: p[key] + fraction * (q[key] - p[key]) for key in
            ('time_s','fore_m','lateral_ft','height_above_provisional_reference_ft')}


def at_time(points, t):
    if t < points[0]['time_s'] or t > points[-1]['time_s']:
        return None
    for p, q in zip(points, points[1:]):
        if p['time_s'] <= t <= q['time_s']:
            frac = (t - p['time_s']) / (q['time_s'] - p['time_s'])
            return interpolate(p, q, frac)
    return None


def stern_crossing(points, cutoff):
    """Last carrier MODEL stern-coordinate crossing prior to event or end."""
    result = None
    for p, q in zip(points, points[1:]):
        if q['time_s'] > cutoff or p['fore_m'] >= STERN_M or q['fore_m'] < STERN_M:
            continue
        delta = q['fore_m'] - p['fore_m']
        if delta <= 0:
            continue
        crossed = interpolate(p, q, (STERN_M - p['fore_m']) / delta)
        result = {
            'time_s': round(crossed['time_s'], 3),
            'model_origin_height_over_provisional_reference_ft': round(
                crossed['height_above_provisional_reference_ft'], 2),
            'meaning': 'Aircraft model origin above provisional ship model reference; NOT landing-gear ramp clearance',
        }
    return result


def final_window(points, t, seconds):
    window = [p for p in points if t - seconds <= p['time_s'] <= t]
    if not window:
        return {'window_s': seconds, 'samples': 0, 'lineup': None, 'kinematics': {}}
    vals = [p['lateral_ft'] for p in window]
    kin = {}
    for key in KIN_KEYS:
        samples = [p['kinematics'][key] for p in window if key in p['kinematics']]
        kin[key] = {'samples': len(samples), 'median': round(median(samples), 2),
                    'minimum': round(min(samples), 2), 'maximum': round(max(samples), 2)} if samples else None
    return {
        'window_s': seconds,
        'samples': len(window),
        'lineup': {
            'mean_signed_ft': round(mean(vals), 2),
            'rms_offset_ft': round(math.sqrt(mean([v*v for v in vals])), 2),
            'maximum_absolute_offset_ft': round(max(abs(v) for v in vals), 2),
            'last_sample_offset_ft': round(vals[-1], 2),
        },
        'kinematics': kin,
    }


def assess(data, touch_time=None, land_time=None):
    pts = measured_points(data)
    for label, timestamp in (('touch', touch_time), ('land', land_time)):
        if timestamp is not None and at_time(pts, timestamp) is None:
            raise ValueError(f'Provided {label} time {timestamp} outside sample range')
    end = pts[-1]['time_s']
    contact = at_time(pts, touch_time) if touch_time is not None else None
    reference_t = touch_time if touch_time is not None else end
    crossing = stern_crossing(pts, reference_t)
    contact_position = None
    if contact is not None:
        fore, lateral_m = contact['fore_m'], contact['lateral_ft'] / FT
        contact_position = {
            'source': 'Interpolated aircraft model origin at operator-supplied DCS RUNWAY_TOUCH time',
            'fore_m': round(fore, 2),
            'lateral_ft': round(contact['lateral_ft'], 2),
            'model_origin_height_over_provisional_reference_ft': round(contact['height_above_provisional_reference_ft'], 2),
            'within_carrier_model_bounding_rectangle': STERN_M <= fore <= BOW_M and PORT_M <= lateral_m <= STBD_M,
            'caution': 'Bounding-box overlap does NOT prove flight-deck contact location, wire engagement, or a safe landing.',
        }
    windows = [final_window(pts, reference_t, n) for n in (15, 10, 5, 3)]
    return {
        'version': '0.1',
        'pilot': data.get('pilot', 'Unknown'),
        'aircraft_type': data.get('aircraft_type'),
        'carrier_name': data.get('carrier_name'),
        'recorder_result': data.get('result'),
        'sample_count': len(pts),
        'track_start_s': pts[0]['time_s'],
        'track_end_s': end,
        'touch_event_time_s': touch_time,
        'land_event_time_s': land_time,
        'event_time_provenance': 'Manually supplied from DCS log; NOT stored in recovery JSON' if (touch_time is not None or land_time is not None) else 'Not available from recovery JSON',
        'contact_at_touch': contact_position,
        'stern_model_crossing': crossing,
        'pre_contact_windows' if touch_time is not None else 'pre_end_windows_not_confirmed_pre_contact': windows,
        'unverified': ['arresting_wire', 'arrestment', 'LSO_grade', 'indicated_airspeed', 'AoA', 'gear_clearance'],
        'notes': [
            'Lineup is signed displacement relative to carrier model origin/heading, not a surveyed landing-area centerline.',
            'Vertical model height reference and stern coordinate are provisional ship-model geometry, not physical deck dimensions.',
            'v0.4 velocity fields are DCS WORLD velocity, not IAS. Carrier-relative speed is horizontal velocity magnitude, not closure along deck axis.',
            'No landing quality grade is computed. DCS LAND does not prove a wire arrestment.',
        ],
    }


def format_text(a):
    out = [
        'vCTF58 - WWII RECOVERY DESCRIPTIVE ANALYSIS v0.1',
        '=' * 58,
        f"Pilot: {a['pilot']}",
        f"Aircraft / ship: {a['aircraft_type']} / {a['carrier_name']}",
        f"Recorder result: {a['recorder_result']} (arrestment NOT verified)",
        f"Track: {a['sample_count']} samples; {a['track_end_s']-a['track_start_s']:.1f} seconds",
        f"DCS runway touch timestamp (supplied): {a['touch_event_time_s'] if a['touch_event_time_s'] is not None else 'Not available'}",
        f"DCS land timestamp (supplied): {a['land_event_time_s'] if a['land_event_time_s'] is not None else 'Not available'}",
    ]
    ev = a['contact_at_touch']
    if ev:
        out += [f"Interpolated lineup at touch event: {ev['lateral_ft']:+.2f} ft (model centerline)",
                f"Fore/aft at touch event: {ev['fore_m']:+.2f} m (ship model origin)",
                f"Within ship model bounding rectangle: {'Yes' if ev['within_carrier_model_bounding_rectangle'] else 'No'} (NOT physical deck proof)"]
    else:
        out.append('Touch-event location: Not determined; no event timestamp in JSON')
    crossing = a['stern_model_crossing']
    if crossing:
        out.append(f"Stern model crossing: {crossing['time_s']:.3f} s; aircraft model origin {crossing['model_origin_height_over_provisional_reference_ft']:.2f} ft above provisional reference")
    windows = a.get('pre_contact_windows') or a.get('pre_end_windows_not_confirmed_pre_contact')
    out.append('')
    out.append('PRE-TOUCHDOWN LINEUP WINDOWS' if a['touch_event_time_s'] is not None else 'PRE-RECORD-END WINDOWS (NOT PROVEN PRE-TOUCHDOWN)')
    for win in windows:
        line = win['lineup']
        if line:
            out.append(f"Last {win['window_s']:>2} s: {win['samples']:>2} samples | RMS {line['rms_offset_ft']:>6.2f} ft | max abs {line['maximum_absolute_offset_ft']:>6.2f} ft | signed mean {line['mean_signed_ft']:+7.2f} ft")
    out.append('')
    last15 = windows[0]['kinematics']
    if last15.get('aircraft_groundspeed_kt'):
        out.append('ACTUAL v0.4 KIN data, pre-event window median:')
        for key, unit in (('aircraft_groundspeed_kt','kt'), ('carrier_relative_speed_kt','kt'), ('aircraft_descent_rate_fpm','ft/min')):
            item = last15.get(key)
            out.append(f"  {key}: {item['median']:.2f} {unit}" if item else f'  {key}: Not recorded')
    else:
        out.append('Aircraft speed / relative speed / descent: NOT RECORDED (legacy v0.3)')
    out += ['', 'LIMITATIONS: These are descriptive measurements, not LSO grades, arrestment',
            'verification, IAS/AoA, or true gear clearance. Model bounds are schematic.']
    return '\n'.join(out)+'\n'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('recovery_json', type=Path)
    p.add_argument('--touch-time', type=float)
    p.add_argument('--land-time', type=float)
    p.add_argument('--output', type=Path, required=True, help='Output JSON; matching .txt also written')
    args = p.parse_args()
    data = json.loads(args.recovery_json.read_text(encoding='utf-8-sig'))
    result = assess(data, args.touch_time, args.land_time)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False)+'\n', encoding='utf-8')
    txt = args.output.with_suffix('.txt')
    txt.write_text(format_text(result), encoding='utf-8')
    print(format_text(result))
    print(f'[PASS] Created {args.output}')
    print(f'[PASS] Created {txt}')


if __name__ == '__main__':
    main()
