"""Extract vCTF58 WWII_DEBRIEF mission-log telemetry into the existing renderer JSON format.
Usage: python wwii_debrief_from_log.py dcs.log output_dir
Only completed tracks with >=2 samples are exported. No grading is inferred.
"""
import json
import re
import sys
from pathlib import Path

MARKER = 'WWII_DEBRIEF|'

def main(logfile: Path, folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    tracks = {}
    for line in logfile.open('r', encoding='utf-8-sig', errors='replace'):
        if MARKER not in line:
            continue
        fields = line.split(MARKER, 1)[1].strip().split('|')
        kind = fields[0]
        if kind == 'START' and len(fields) >= 6:
            _, key, pilot, unit, plane, carrier = fields[:6]
            tracks[key] = dict(pilot=pilot, aircraft_type=plane,
                               carrier_name=carrier, unit_name=unit,
                               samples=[], result='unfinished')
        elif kind == 'SAMPLE' and len(fields) == 12:
            _, key, *nums = fields
            if key not in tracks:
                continue
            try:
                t, ax, az, alt, cx, cz, fx, fz, rx, rz = map(float, nums)
            except ValueError:
                continue
            tracks[key]['samples'].append(dict(
                time=t,
                aircraft=dict(x=ax, z=az, alt_m=alt),
                carrier=dict(x=cx, z=cz, forward=[fx, fz], right=[rx, rz])
            ))
        elif kind == 'END' and len(fields) >= 3 and fields[1] in tracks:
            tracks[fields[1]]['result'] = fields[2]
    count = 0
    for key, track in tracks.items():
        if len(track['samples']) < 2:
            continue
        path = folder / f'wwii_recovery_{re.sub(r"[^A-Za-z0-9_-]", "_", key)}.json'
        path.write_text(json.dumps(track, indent=2), encoding='utf-8')
        print(f'{path} | {len(track["samples"])} samples | {track["result"]}')
        count += 1
    print(f'Exported {count} tracks')

if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(Path(sys.argv[1]), Path(sys.argv[2]))
