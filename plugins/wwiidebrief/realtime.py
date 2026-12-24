"""Realtime worker: reads dcs.log as it is written and turns each recovery into a pass record and sheet.

Reads the recorder's WWII_DEBRIEF lines (START / SAMPLE / KIN / EVENT / END), GTFreeFlyer's score
summaries and LSO decisions when his script is in the mission, and runs the trap-sheet renderer.
Repeated mission-time track IDs never overwrite an earlier report; a content-derived suffix is used.
No Discord calls and no DCS mission changes.
"""
from __future__ import annotations

import hashlib
import math
import json
import os
import re
import subprocess
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path

RESULTS = frozenset({
    'land_event_unverified',
    'deck_stopped_unverified',
    'deck_touch_unverified',
})
# Graded passes that did not end on deck, cut out of a still-running recording.
PASS_RESULTS = {'bolter': 'bolter_graded', 'waveoff': 'waveoff_graded'}
MARKER = 'WWII_DEBRIEF|'
# GTFreeFlyer's WWII Carrier Recovery script (graded in DCS) writes its final
# score summary to dcs.log. When it is in the mission, the worker waits a short
# while after a landing for that summary and stores it with the recovery.
GTFF_LOADED = "GTFreeFlyer's WWII Recovery script v"
GTFF_SUMMARY = 'SCORE SUMMARY FOR '
GTFF_WAIT_S = 60.0           # default log seconds to wait after END for the grade (config: gt_grade_wait_s)
GTFF_BEFORE_S = 60.0         # a summary may also arrive just before END
GTFF_AFTER_S = 240.0
GRADE_RE = re.compile(r'FINAL GRADE:\s*([A-F][+-]?)\s*\|\s*(-?[\d.]+)\s*pts')
POINTS_RE = re.compile(r'\|\s*-\s*([\d.]+)\s*pts|\(-\s*([\d.]+)(?:\s*pts)?\)')
WIRE_RE = re.compile(r'Caught wire (\d+)')
# The LSO's cut / wave-off call, logged the moment the script gives the signal.
DECISION_RE = re.compile(r"LSO's landing decision for (.+?): (cut|waveoff)\. Reason for waveoff \(if applicable\): (.*)$")
# Repeated LSO calls closer together than this are one call (GT logs the decision every few frames).
SIGNAL_RUN_GAP_S = 10.0
# Stored with a pass but not part of its telemetry identity (see _fingerprint and _same_record).
META_KEYS = ('event_times_s', 'lso_grade', 'lso_signal', 'recorded_utc', 'pilot_display')
CUT_WINDOW_RE = re.compile(r'^(.+?) within distance for cut signal \((-?[\d.]+) ft\).*?\((-?[\d.]+) ft above deck\)')


def parse_gtff_summary(text):
    """Parse GTFreeFlyer's score summary into sections, deductions, grade and wire."""
    out = {'source': 'GTFreeFlyer WWII Carrier Recovery', 'sections': [], 'conditions': []}
    section = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip() or set(line.strip()) <= {'-'}:
            continue
        m = GRADE_RE.search(line)
        if m:
            out['grade'], out['score'] = m.group(1), float(m.group(2))
            continue
        head = line.strip()
        if not head.startswith('-') and head.endswith(':') and head[:-1].upper() == head[:-1]:
            name = head[:-1].strip()
            if name == 'CONDITIONS':
                section = None
                out['_cond'] = True
                continue
            out.pop('_cond', None)
            section = {'name': name, 'items': [], 'points': 0.0}
            out['sections'].append(section)
            continue
        if head.startswith('-'):
            item = head[1:].strip()
            if out.get('_cond'):
                out['conditions'].append(item)
                continue
            if section is None:
                continue
            pm = POINTS_RE.search(item)
            pts = float(pm.group(1) or pm.group(2)) if pm else 0.0
            wm = WIRE_RE.search(item)
            if wm:
                out['wire'] = int(wm.group(1))
            if item.startswith('Reason'):
                out['waveoff_reason'] = item.split(':', 1)[-1].strip()
            text_only = POINTS_RE.sub('', item).strip(' |')
            section['items'].append({'text': text_only, 'points': round(-pts, 2)})
            section['points'] = round(section['points'] - pts, 2)
    out.pop('_cond', None)
    if 'grade' not in out:
        return None
    texts = ' '.join(it['text'] for sec in out['sections'] for it in sec['items'])
    names = ' '.join(sec['name'] for sec in out['sections'])
    if 'wire' in out:
        out['kind'] = 'trap'
    elif 'Waved off' in texts:
        out['kind'] = 'waveoff'
    elif 'Bolter' in texts or 'BOLTER' in names:
        out['kind'] = 'bolter'
    else:
        out['kind'] = 'other'       # landed without a wire, crash, took off again
    return out

ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,80}$')
STAMP_RE = re.compile(r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}')


class RealtimeRecoveryProcessor:
    def __init__(self, log_path, reports_dir, renderer, *, only_track=None):
        self.log_path = Path(log_path)
        self.reports_dir = Path(reports_dir)
        self.renderer = Path(renderer)
        self.only_track = only_track
        # Passes that ended before this (DCS log clock) are never rendered: their files may have
        # been removed by the retention cleanup, and must not be re-rendered and reposted.
        self.ignore_before = None
        # signal_timing (config): 'first' marks the LSO's cut/wave-off at the first line of the final call,
        # 'last' at the last line. gt_pilot_names (config): show the pilot's name as GT's script spells it.
        self.signal_timing = 'first'
        self.gt_pilot_names = True
        # gt_grade_wait_s (config): the longest a pass waits for GT's grade before it is posted ungraded.
        self.grade_wait_s = GTFF_WAIT_S
        # Passes posted without a grade, kept a few minutes so a late grade can still be added
        # (track id -> {'track', 'end', 'pilot'}). Ids re-rendered with a late grade are left in
        # 'regraded' for the bot to update the Discord post.
        self.ungraded = {}
        self.regraded = []
        self.used_grades = set()
        self.offset = 0
        self.log_identity = None
        self.signature = None
        self.active = {}
        # Keyed by (raw DCS ID, telemetry hash) to preserve multiple completed
        # flights with the same DCS ID during a catch-up read of one log.
        self.pending = {}
        self.gtff_seen = False
        self.grades = []             # (log stamp, pilot name, parsed summary)
        self._gtff_block = None
        self.last_stamp = None

    @staticmethod
    def _public(track):
        return {key: value for key, value in track.items() if not key.startswith('_')}

    @staticmethod
    def _recorded_utc(track, limit=None):
        """When the pass happened: the touchdown (or landing) in dcs.log, which logs in UTC; otherwise the
        end of the pass. ISO 8601 with a Z, e.g. 2026-12-18T19:48:13Z."""
        events = track.get('_events') or {}
        when = None
        for kind in ('RUNWAY_TOUCH', 'LAND'):
            stamp = events.get(kind)
            if stamp is not None and (limit is None or stamp <= limit):
                when = stamp
                break
        if when is None:
            when = limit or track.get('_end_stamp')
        return when.strftime('%Y-%m-%dT%H:%M:%SZ') if when is not None else None

    @staticmethod
    def _fingerprint(public_track):
        # Event timestamps are new v2.3 metadata, not part of the original
        # v2.2 telemetry identity. Keep historical collision suffixes STABLE.
        identity = {k: v for k, v in public_track.items()
                    if k not in META_KEYS}
        payload = json.dumps(
            identity, sort_keys=True, ensure_ascii=False,
            separators=(',', ':'), allow_nan=False
        ).encode('utf-8')
        return hashlib.sha256(payload).hexdigest()

    @staticmethod
    def _same_record(path, public_track):
        if not path.is_file():
            return False
        try:
            with path.open('r', encoding='utf-8-sig') as stream:
                existing = json.load(stream)
        except (ValueError, OSError, UnicodeError):
            return False
        # Renderer annotations are not stored in JSON, and legacy JSON may
        # format whitespace differently. Compare actual content, not bytes.
        if not isinstance(existing, dict):
            return False
        # Existing v2.2 reports do not have event_times_s. Treat missing
        # optional metadata as the same telemetry; NEVER re-render / repost.
        if not all(existing.get(k) == v for k, v in public_track.items()
                   if k not in META_KEYS):
            return False
        old_events = existing.get('event_times_s')
        new_events = public_track.get('event_times_s')
        return old_events is None or new_events is None or old_events == new_events

    def _gtff_line(self, line):
        found = STAMP_RE.match(line)
        stamp = None
        if found:
            try:
                stamp = datetime.strptime(found.group(0), '%Y-%m-%d %H:%M:%S.%f')
            except ValueError:
                stamp = None
            self.last_stamp = stamp or self.last_stamp
        message = line.split('): ', 1)[1] if (found and '): ' in line) else line
        block = self._gtff_block
        if block is not None:
            complete = GRADE_RE.search('\n'.join(block['lines'])) is not None
            # Stop at the first timestamped line after FINAL GRADE (DCS writes the
            # continuation lines unprefixed), or at another script's line.
            if (found and (complete or MARKER in line or GTFF_SUMMARY in message
                           or len(block['lines']) > 80)) or (not found and complete):
                parsed = parse_gtff_summary('\n'.join(block['lines']))
                if parsed:
                    self.grades.append((block['stamp'], block['name'], parsed))
                    self.grades = self.grades[-50:]
                    if parsed.get('kind') in PASS_RESULTS:
                        self._pass_sheet(block['stamp'], block['name'], parsed)
                self._gtff_block = None
            else:
                block['lines'].append(message)
                return True
        if GTFF_LOADED in line:
            self.gtff_seen = True
        if found and self._signal_line(message.strip(), stamp):
            return True
        if GTFF_SUMMARY in message:
            name = message.split(GTFF_SUMMARY, 1)[1].rstrip()
            if name.endswith(':'):
                name = name[:-1]
            self._gtff_block = {'stamp': stamp, 'name': name.strip(), 'lines': []}
            return True
        return False

    def _track_for(self, name):
        matches = [tr for tr in self.active.values() if self._norm(tr.get('pilot')) == self._norm(name)]
        if matches and str(name).strip():
            matches[-1]['_gt_name'] = str(name).strip()
        return matches[-1] if matches else None

    def _signal_line(self, message, stamp):
        """The LSO's cut or wave-off call, kept with the pilot's running track."""
        hit = CUT_WINDOW_RE.match(message)
        if hit:
            track = self._track_for(hit.group(1))
            if track is not None:
                track['_cut_window'] = (float(hit.group(2)), float(hit.group(3)))
            return True
        hit = DECISION_RE.search(message)
        if not hit:
            return False
        track = self._track_for(hit.group(1))
        if track is None or stamp is None:
            return True
        reason = hit.group(3).strip()
        previous, seen = track.get('_signal'), track.get('_signal_seen')
        track['_signal_seen'] = stamp
        if (self.signal_timing != 'last' and previous and previous.get('signal') == hit.group(2)
                and seen is not None and (stamp - seen).total_seconds() <= SIGNAL_RUN_GAP_S):
            # The same call repeated: keep the moment (and reason) it was first given.
            return True
        signal = {'signal': hit.group(2), 'reason': None if reason.lower() == 'none' else reason[:120]}
        window = track.pop('_cut_window', None)
        if window:
            signal['distance_to_wire1_ft'] = round(window[0], 1)
            signal['height_above_deck_ft'] = round(window[1], 1)
        track['_signal'] = signal
        track['_events']['LSO_SIGNAL'] = stamp
        return True

    def _signal_record(self, track):
        signal = track.get('_signal')
        if not signal:
            return None
        out = dict(signal)
        when = self._event_second(track, 'LSO_SIGNAL')
        if when is not None:
            out['time_s'] = round(when, 3)
        return out

    def _pass_sheet(self, stamp, name, parsed):
        """A bolter or wave-off: cut this pass out of the pilot's running recording."""
        if stamp is None:
            return
        matches = [(tid, tr) for tid, tr in self.active.items()
                   if self._norm(tr.get('pilot')) == self._norm(name)]
        if not matches:
            return
        track_id, track = matches[-1]
        anchors = [(t, st) for t, st in track['_sample_log_clock'] if st <= stamp + timedelta(seconds=2)]
        if not anchors:
            return
        t_cut = anchors[-1][0]
        t_from = track.get('_pass_cut_t', float('-inf'))
        samples = [dict(s) for s in track['samples'] if t_from < s['time'] <= t_cut]
        if len(samples) < 3:
            return
        number = track.get('_passes', 0) + 1
        track['_passes'] = number
        track['_pass_cut_t'] = t_cut
        events = {k: v for k, v in track['_events'].items() if v is not None and v <= stamp}
        record = {
            'pilot': track['pilot'], 'aircraft_type': track['aircraft_type'],
            'carrier_name': track['carrier_name'], 'unit_name': track['unit_name'],
            'samples': samples, 'result': PASS_RESULTS[parsed['kind']], 'lso_grade': parsed,
            'pass_of': track_id, 'pass_number': number,
            '_events': events,
            '_sample_log_clock': [(t, st) for t, st in track['_sample_log_clock'] if t_from < t <= t_cut],
            '_end_stamp': stamp,
            '_gt_name': str(name).strip(),
        }
        times = {}
        for kind in ('RUNWAY_TOUCH',):
            when = self._event_second(record, kind)
            if when is not None:
                times[kind] = round(when, 3)
        if times:
            record['event_times_s'] = times
        when = self._recorded_utc(record, stamp)
        if when:
            record['recorded_utc'] = when
        if track.get('_signal') and track['_events'].get('LSO_SIGNAL') and track['_events']['LSO_SIGNAL'] <= stamp:
            record['_signal'] = track['_signal']
            signal = self._signal_record(record)
            if signal:
                record['lso_signal'] = signal
        # The next pass starts clean.
        track.pop('_signal', None)
        track.pop('_signal_seen', None)
        track.pop('_cut_window', None)
        track['_events'].pop('LSO_SIGNAL', None)
        raw_id = f'{track_id}_p{number}'
        if ID_RE.fullmatch(raw_id):
            self.pending[(raw_id, self._fingerprint(self._public(record)))] = record

    @staticmethod
    def _norm(name):
        return re.sub(r'[^0-9a-z]', '', str(name or '').lower())

    def _attach_grade(self, track):
        if track.get('lso_grade') is not None or track.get('_end_stamp') is None:
            return
        end = track['_end_stamp']
        best = None
        for stamp, name, parsed in self.grades:
            if stamp is None or self._norm(name) != self._norm(track.get('pilot')):
                continue
            if parsed.get('kind') in PASS_RESULTS or (stamp, self._norm(name)) in self.used_grades:
                continue
            delta = (stamp - end).total_seconds()
            # the grade closest in time to this landing (never the pilot's next one)
            if -GTFF_BEFORE_S <= delta <= GTFF_AFTER_S and (best is None or abs(delta) < best[0]):
                best = (abs(delta), stamp, parsed, str(name).strip())
        if best:
            self.used_grades.add((best[1], self._norm(best[3])))
            track['lso_grade'] = best[2]
            if best[3]:
                track['_gt_name'] = best[3]

    def _late_grades(self):
        """Give a grade that arrived after its pass was posted to that pass, and re-render it."""
        if not self.ungraded:
            return
        for stamp, name, parsed in self.grades:
            key = (stamp, self._norm(name))
            if stamp is None or key in self.used_grades or parsed.get('kind') in PASS_RESULTS:
                continue
            # A pass of the same pilot that has landed but not finished recording: the grade may be for it.
            if any(self._norm(tr.get('pilot')) == key[1] and tr.get('_end_stamp') is None
                   and ((tr.get('_events') or {}).get('LAND') or (tr.get('_events') or {}).get('RUNWAY_TOUCH'))
                   for tr in self.active.values()):
                continue
            best = None
            for tid, entry in self.ungraded.items():
                if entry['pilot'] != key[1]:
                    continue
                delta = (stamp - entry['end']).total_seconds()
                if -GTFF_BEFORE_S <= delta <= GTFF_AFTER_S and (best is None or abs(delta) < best[0]):
                    best = (abs(delta), tid)
            for track in self.pending.values():     # a pass not yet posted is closer: it takes the grade
                if (self._norm(track.get('pilot')) == key[1] and track.get('_end_stamp') is not None and best
                        and abs((stamp - track['_end_stamp']).total_seconds()) < best[0]):
                    best = None
                    break
            if not best:
                continue
            entry = self.ungraded.pop(best[1])
            track = entry['track']
            self.used_grades.add(key)
            track['lso_grade'] = parsed
            if str(name).strip():
                track['_gt_name'] = str(name).strip()
            if self._render_one(None, track, None, replace_id=best[1]):
                self.regraded.append(best[1])

    def _ready(self, track, flush=False):
        if flush or not self.gtff_seen or track.get('lso_grade') is not None:
            return True
        end = track.get('_end_stamp')
        if end is None or self.last_stamp is None:
            return True
        return (self.last_stamp - end).total_seconds() >= float(self.grade_wait_s)

    def _line(self, line):
        if self._gtff_line(line):
            return
        if MARKER not in line:
            return
        prefix, payload = line.split(MARKER, 1)
        fields = payload.strip().split('|')
        if not fields:
            return
        kind = fields[0]
        stamp = None
        found = STAMP_RE.match(prefix)
        if found:
            try:
                stamp = datetime.strptime(found.group(0), '%Y-%m-%d %H:%M:%S.%f')
            except ValueError:
                pass

        if kind == 'START' and len(fields) >= 6:
            _, track_id, pilot, unit, aircraft, carrier = fields[:6]
            if not ID_RE.fullmatch(track_id):
                return
            if self.only_track and track_id != self.only_track:
                return
            self.active[track_id] = {
                'pilot': pilot,
                'aircraft_type': aircraft,
                'carrier_name': carrier,
                'unit_name': unit,
                'samples': [],
                'result': 'unfinished',
                '_events': {},
                '_sample_log_clock': [],
            }
        elif kind == 'SAMPLE' and len(fields) == 12:
            track = self.active.get(fields[1])
            if track is None:
                return
            try:
                t, ax, az, alt, cx, cz, fx, fz, rx, rz = map(float, fields[2:])
            except ValueError:
                return
            if len(track['samples']) >= 2400:
                return
            # Preserve only clock anchors, never add absolute DCS log times
            # to the public recovery JSON. Anchors allow exact alignment of
            # RUNWAY_TOUCH / LAND events to sample-relative seconds.
            if stamp is not None:
                track['_sample_log_clock'].append((t, stamp))
            track['samples'].append({
                'time': t,
                'aircraft': {'x': ax, 'z': az, 'alt_m': alt},
                'carrier': {
                    'x': cx, 'z': cz,
                    'forward': [fx, fz], 'right': [rx, rz]
                },
            })
        elif kind == 'KIN' and len(fields) in (9, 14, 17):
            # v0.4 adds optional world-frame velocity. A KIN line follows
            # the corresponding SAMPLE immediately in the DCS log. Legacy
            # v0.3 tracks have no KIN and retain their original JSON schema.
            track = self.active.get(fields[1])
            if track is None or not track['samples']:
                return
            try:
                t, avx, avy, avz, cvx, cvy, cvz = map(float, fields[2:9])
                extra = tuple(map(float, fields[9:14]))
                # Recorder v0.4.4: gear, flaps, hook positions (0 = up, 1 = down / full).
                config = tuple(map(float, fields[14:17]))
            except ValueError:
                return
            if config and not all(math.isfinite(x) and -0.05 <= x <= 1.05 for x in config):
                config = ()
            values = (t, avx, avy, avz, cvx, cvy, cvz) + extra
            # Discard corrupted/non-finite velocity records rather than
            # publishing misleading calculations or invalid JSON.
            if not all(math.isfinite(x) for x in values):
                return
            if any(abs(x) > 2500 for x in values[1:]):
                return
            if extra and (any(abs(x) > 150 for x in extra[:3]) or abs(extra[3]) > 90 or abs(extra[4]) > 180):
                extra = ()
            sample = track['samples'][-1]
            if abs(sample['time'] - t) > 0.0006:
                return
            sample['aircraft']['velocity_mps'] = {'x': avx, 'y': avy, 'z': avz}
            sample['carrier']['velocity_mps'] = {'x': cvx, 'y': cvy, 'z': cvz}
            # Derived from WORLD velocity, not cockpit IAS or AoA.
            # 'Relative speed' is magnitude of the horizontal velocity
            # difference, not closing rate along the approach path.
            knots = 1.9438444924406
            feet_per_minute = 196.8503937007874
            sample['kinematics'] = {
                'aircraft_groundspeed_kt': round(math.hypot(avx, avz) * knots, 2),
                'carrier_groundspeed_kt': round(math.hypot(cvx, cvz) * knots, 2),
                'carrier_relative_speed_kt': round(math.hypot(avx-cvx, avz-cvz) * knots, 2),
                'aircraft_vertical_speed_fpm': round(avy * feet_per_minute, 1),
                'aircraft_descent_rate_fpm': round(max(0.0, -avy) * feet_per_minute, 1),
            }
            if extra:
                # Recorder v0.4.2: wind at the aircraft and attitude. True
                # airspeed (close to indicated this near sea level).
                wx, wy, wz, pitch, bank = extra
                sample['aircraft']['wind_mps'] = {'x': wx, 'y': wy, 'z': wz}
                sample['kinematics']['aircraft_airspeed_kt'] = round(
                    math.sqrt((avx-wx)**2 + (avy-wy)**2 + (avz-wz)**2) * knots, 2)
                sample['kinematics']['aircraft_pitch_deg'] = round(pitch, 2)
                sample['kinematics']['aircraft_bank_deg'] = round(bank, 2)
            if config:
                gear, flaps, hook = (min(1.0, max(0.0, x)) for x in config)
                sample['aircraft']['config'] = {'gear': round(gear, 2), 'flaps': round(flaps, 2),
                                                'hook': round(hook, 2)}
        elif kind == 'EVENT' and len(fields) >= 3:
            track = self.active.get(fields[1])
            if track is not None and fields[2] in ('LAND', 'RUNWAY_TOUCH'):
                track['_events'][fields[2]] = stamp
        elif kind == 'END' and len(fields) >= 3:
            track_id = fields[1]
            track = self.active.pop(track_id, None)
            if track is None:
                return
            if fields[2] not in RESULTS or len(track['samples']) < 3:
                return
            track['result'] = fields[2]
            track['_end_stamp'] = stamp
            cut = track.get('_pass_cut_t')
            if cut is not None:
                track['samples'] = [s for s in track['samples'] if s['time'] > cut]
                track['pass_number'] = track.get('_passes', 0) + 1
                if len(track['samples']) < 3:
                    return
            times = {}
            for name in ('RUNWAY_TOUCH', 'LAND'):
                when = self._event_second(track, name)
                if when is not None:
                    times[name] = round(when, 3)
            if times:
                track['event_times_s'] = times
            when = self._recorded_utc(track)
            if when:
                track['recorded_utc'] = when
            signal = self._signal_record(track)
            if signal:
                track['lso_signal'] = signal
            digest = self._fingerprint(self._public(track))
            self.pending[(track_id, digest)] = track

    def _event_second(self, track, kind):
        """Locate log EVENT in SAMPLE-relative time, not END-relative time.

        END can arrive half a sample after the final SAMPLE, so anchoring an
        event to END creates a systematic ~0.5 sec touchdown error. Instead
        match the event's DCS log clock to logged SAMPLE clocks. If the log
        clocks do not advance approximately with sample time, decline to
        estimate rather than storing a misleading event time.
        """
        event_stamp = track['_events'].get(kind)
        anchors = track.get('_sample_log_clock', [])
        if event_stamp is None or len(anchors) < 2 or not track['samples']:
            return None
        first_t, first_stamp = anchors[0]
        last_t, last_stamp = anchors[-1]
        duration = last_t - first_t
        elapsed = (last_stamp - first_stamp).total_seconds()
        if duration <= 0 or elapsed <= 0:
            return None
        # Reject synthetic logs with frozen/replayed timestamps, and logs
        # whose wall-clock time diverges materially from the sampled interval.
        if abs(elapsed - duration) > max(0.30, duration * 0.01):
            return None
        value = first_t + (event_stamp - first_stamp).total_seconds()
        if value < first_t or value > last_t:
            return None
        return value

    def _choose_output_id(self, raw_id, public_track, digest):
        """Legacy name if free; deterministic alternate if occupied.

        Crucially, previously sent reports remain intact when mission-time
        IDs repeat across mission restarts.
        """
        main_json = self.reports_dir / f'wwii_recovery_{raw_id}.json'
        main_png = self.reports_dir / f'wwii_recovery_{raw_id}_auto.png'

        if main_png.exists():
            if self._same_record(main_json, public_track) and main_png.stat().st_size > 0:
                return None  # Already processed this flight.
        elif not main_json.exists():
            return raw_id  # Fresh ID: keep current name.
        else:
            # Preserve even unfinished historical JSON reports. If a
            # different flight reuses the raw DCS ID, allocate an alternate.
            if self._same_record(main_json, public_track):
                return raw_id

        # Collision: a legacy report exists for a different flight.
        # Include content fingerprint to get a deterministic, unique key
        # that remains stable across replays and bot restarts.
        alternate = f'{raw_id}_r{digest[:16]}'
        if not ID_RE.fullmatch(alternate):
            raise ValueError(f'Recovery ID too long after collision: {raw_id}')
        return alternate

    @staticmethod
    def _write_json(path, public_track, replace=False):
        # Never overwrite different prior recoveries, including unfinished
        # records. A collision must instead receive its own distinct ID.
        # replace: the same recovery again with a late grade (same telemetry, new metadata).
        if path.exists() and not (replace and RealtimeRecoveryProcessor._same_record(path, public_track)):
            if RealtimeRecoveryProcessor._same_record(path, public_track):
                return
            raise ValueError(f'Refusing to overwrite different recovery: {path.name}')
        tmp_json = path.with_name(f'.{path.stem}.{uuid.uuid4().hex}.tmp')
        try:
            tmp_json.write_text(json.dumps(public_track, indent=2), encoding='utf-8')
            os.replace(tmp_json, path)
        finally:
            tmp_json.unlink(missing_ok=True)

    def _render_one(self, raw_id, track, digest, replace_id=None):
        """Write the JSON and PNG for a pass. replace_id re-renders an already published pass in place."""
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        gt_name = track.get('_gt_name')
        if (self.gt_pilot_names and gt_name and gt_name != track.get('pilot')
                and self._norm(gt_name) == self._norm(track.get('pilot'))):
            track['pilot_display'] = gt_name
        public_track = self._public(track)
        track_id = replace_id or self._choose_output_id(raw_id, public_track, digest)
        if track_id is None:
            return None
        stem = f'wwii_recovery_{track_id}'
        json_path = self.reports_dir / f'{stem}.json'
        png_path = self.reports_dir / f'{stem}_auto.png'

        # Do not rewrite, resend, or touch a completed report (unless re-rendering it with a late grade).
        if png_path.exists() and not replace_id:
            if self._same_record(json_path, public_track) and png_path.stat().st_size > 0:
                return None
            raise ValueError(f'Existing PNG is not the same recording: {png_path.name}')

        if not self.renderer.is_file():
            raise FileNotFoundError(f'WWII renderer missing: {self.renderer}')

        self._write_json(json_path, public_track, replace=bool(replace_id))
        tmp_png = self.reports_dir / f'.{stem}.{uuid.uuid4().hex}.tmp.png'
        args = [sys.executable, str(self.renderer), str(json_path), str(tmp_png)]
        land = self._event_second(track, 'LAND')
        touch = self._event_second(track, 'RUNWAY_TOUCH')
        if land is not None:
            args.extend(['--land-time', f'{land:.3f}'])
        if touch is not None:
            args.extend(['--touch-time', f'{touch:.3f}'])
        try:
            completed = subprocess.run(args, capture_output=True, text=True, timeout=90)
            if completed.returncode:
                raise RuntimeError(
                    f'Renderer returned {completed.returncode}: '
                    f'{(completed.stderr or completed.stdout)[-1600:]}'
                )
            if not tmp_png.is_file() or tmp_png.stat().st_size < 1000:
                raise RuntimeError(f'No valid PNG produced: {tmp_png}')
            if png_path.exists() and not replace_id:
                # Another producer won the race. Never replace its report.
                if self._same_record(json_path, public_track) and png_path.stat().st_size > 0:
                    return None
                raise ValueError(f'PNG appeared during render: {png_path.name}')
            os.replace(tmp_png, png_path)
            return track_id
        finally:
            tmp_png.unlink(missing_ok=True)

    def poll(self, flush=False):
        """Read appended complete log lines; produce and return new track IDs.

        flush=True renders pending recoveries without waiting for a grade."""
        if not self.log_path.is_file():
            return []
        stat = self.log_path.stat()
        identity = (stat.st_dev, stat.st_ino)
        with self.log_path.open('rb') as handle:
            signature = handle.read(96)
            if (self.log_identity is not None and
                (stat.st_size < self.offset or
                 (identity != self.log_identity and stat.st_ino != 0) or
                 signature != self.signature)):
                self.offset = 0
                self.active.clear()
                self.pending.clear()
                self.grades.clear()
                self.ungraded.clear()
                self.used_grades.clear()
                self._gtff_block = None
                self.gtff_seen = False
            self.log_identity = identity
            self.signature = signature
            handle.seek(self.offset)
            chunk = handle.read()
            boundary = chunk.rfind(b'\n')
            if boundary >= 0:
                self.offset += boundary + 1
                for line in chunk[:boundary + 1].decode('utf-8-sig', errors='replace').splitlines():
                    self._line(line)
        finished = []
        if self.last_stamp is not None:      # stop waiting for late grades after GT's window
            for tid in [k for k, e in self.ungraded.items()
                        if (self.last_stamp - e['end']).total_seconds() > GTFF_AFTER_S + 60]:
                self.ungraded.pop(tid, None)
        self._late_grades()
        for (raw_id, digest), track in list(self.pending.items()):
            end = track.get('_end_stamp')
            if self.ignore_before is not None and end is not None and end < self.ignore_before:
                self.pending.pop((raw_id, digest), None)
                continue
            self._attach_grade(track)
            if not self._ready(track, flush):
                continue
            try:
                published_id = self._render_one(raw_id, track, digest)
                if published_id:
                    finished.append(published_id)
                    if (self.gtff_seen and track.get('lso_grade') is None and track.get('_end_stamp') is not None
                            and not flush):
                        self.ungraded[published_id] = {'track': track, 'end': track['_end_stamp'],
                                                       'pilot': self._norm(track.get('pilot'))}
                self.pending.pop((raw_id, digest), None)
            except Exception:
                # Preserve pending data so next poll can retry.
                raise
        return finished


def _main():
    if len(sys.argv) != 6 or sys.argv[1] != '--self-test':
        raise SystemExit('Usage: realtime_v2_3_candidate.py --self-test dcs.log render_v1_4_candidate.py output_dir TRACK_ID')
    _, _, log, renderer, output, track_id = sys.argv
    worker = RealtimeRecoveryProcessor(log, output, renderer, only_track=track_id)
    produced = worker.poll(flush=True)
    assert produced == [track_id], f'Self-test did not generate expected track: {produced}'
    out = Path(output) / f'wwii_recovery_{track_id}_auto.png'
    print(f'PASS: recreated {track_id} from DCS log ({out.stat().st_size:,} bytes)')
    print('Test output isolated in:', output)


if __name__ == '__main__':
    _main()
