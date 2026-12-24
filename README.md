# WWII Carrier Debrief for DCSServerBot

**Current release: v1.4.0.** See [CHANGELOG.md](CHANGELOG.md) for what changed.

Live carrier-landing trap sheets and a greenie board on Discord for WWII carrier operations in DCS World,
built for F4U Corsairs on Essex-class carriers.

> **Requirements**
> - **[DCSServerBot](https://github.com/Special-K-s-Flightsim-Bots/DCSServerBot) is required.** This is a
>   DCSServerBot plugin; it does not run on its own.
> - **For full grading, [GTFreeFlyer's WWII Carrier Recovery script](https://github.com/GTFreeFlyer/DCS_WWII_Carrier_Recovery)
>   is required** in the mission. Without it you still get the trap sheet, but no LSO grade, deductions,
>   bolter or wave-off sheets, or greenie-board colors.

After every recovery the bot posts a trap sheet to your Discord channel:

- **The pass**: the whole circuit seen from above (initial, break, downwind, base turn, groove), with the
  grading windows drawn as dashed lanes and gates.
- **Altitude and airspeed**: the whole circuit against time, with target, window and wave-off lines.
- **Ramp and deck**: height over the ramp, lineup, touchdown point and the wire.
- **LSO grade**: the grade, score and every deduction, plus the moment the LSO gave the cut or wave-off
  (when GTFreeFlyer's grading script is in the mission, see below).
- **Gear, flaps and hook**: where each came down on the circuit, flap position against airspeed, and a
  red warning if any was still up at the start of the groove (each can be switched off).
- **Bolters and wave-offs**: each pass gets its own sheet, and the trap that follows gets another.

It also keeps a **greenie board** (one pinned Discord message, edited after every pass) with each pilot's
personal best, and offers `/wwii_traps` for any pilot's history.

![Example trap sheet](docs/trap-sheet-example.png)

![Example greenie board](docs/greenie-board-example.png)

The examples use test flights and made-up pilots.

## How it works

1. A small recorder script in your mission (`Debrief_Recorder_v0_4_4.lua`) writes the Corsair's
   position, speed, attitude, and gear, flaps and hook positions to dcs.log twice a second while it
   flies the pattern.
2. The DCSServerBot plugin reads dcs.log as it is written, cuts out each recovery, and renders the sheet.
3. If [GTFreeFlyer's WWII Carrier Recovery script](https://github.com/GTFreeFlyer/DCS_WWII_Carrier_Recovery)
   is also in the mission, the plugin reads its grade from dcs.log and adds it to the sheet.

Nothing is written outside dcs.log by the mission scripts, so no changes to the DCS mission sandbox are
needed.

## With or without GTFreeFlyer's grading script

The plugin works either way, but **full grading requires GTFreeFlyer's script**: it does the grading,
and this plugin draws it. The Debrief Recorder is a separate script that only records the flight; it is
not part of, or a replacement for, GTFreeFlyer's script.

| | Recorder only | Recorder + GTFreeFlyer's script |
|---|---|---|
| Trap sheet with the circuit, altitude, airspeed, ramp and deck | Yes | Yes |
| Grading windows drawn on the sheet | Yes | Yes |
| LSO grade, score and deductions | No | Yes |
| Wire caught | Estimated from where the aircraft stopped | From the grade |
| Separate sheets for bolters and wave-offs | No | Yes |
| Moment of the LSO's cut or wave-off | No | Yes |
| Greenie board | Passes show as "not graded" | Colored by grade |

Without the grading script the sheet looks like
[this ungraded example](docs/trap-sheet-ungraded-example.png).

To use the grading, add GTFreeFlyer's script to the mission following
[his instructions](https://github.com/GTFreeFlyer/DCS_WWII_Carrier_Recovery). This plugin does not
include or change his script; it only reads what his script writes to dcs.log. Pilots are graded only
when they fly the pattern his script expects (entering its initial zone behind the carrier).

## Requirements

| What | Needed for | |
|---|---|---|
| [DCSServerBot](https://github.com/Special-K-s-Flightsim-Bots/DCSServerBot) | Everything | **Required** (built and tested on 3.0.5.7, Python 3.12) |
| DCS World dedicated server, mission with F4U-1D or F4U-1D Mk.IV (`F4U-1D_CW`) and an Essex-class carrier | Everything | **Required** |
| Debrief Recorder (`Debrief_Recorder_v0_4_4.lua`, included) in the mission | Everything | **Required** |
| Python packages matplotlib, numpy, Pillow in the bot's environment (`requirements.txt`) | Drawing the sheets | **Required** |
| [GTFreeFlyer's WWII Carrier Recovery script](https://github.com/GTFreeFlyer/DCS_WWII_Carrier_Recovery) v2.6 in the mission | LSO grade, deductions, wire, bolter/wave-off sheets, cut and wave-off signal, greenie-board colors | **Required for full grading** |

## Install

See [INSTALL.md](INSTALL.md).

## Discord commands

| Command | Who | What |
|---|---|---|
| `/wwii_traps pilot` | Everyone | A pilot's last passes, average grade, boarding rate and most common deductions |
| `/wwii_greenieboard_refresh` | DCS Admin | Redraw and repost the greenie board now |
| `/wwii_debrief_status` | DCS Admin | Plugin status and delivery state |

## Settings (`config/plugins/wwiidebrief.yaml`)

| Setting | Default | Meaning |
|---|---|---|
| `enabled` | false | Turn the plugin on |
| `group_name` | "" | Your group's name on the sheets, greenie board and Discord posts ("" leaves it off) |
| `group_tagline` | U.S. NAVAL AVIATION | Middle of the sheet and board header line ("" leaves it off) |
| `header_image` | "" | Your own header picture (PNG or JPG), full path or relative to `tools/wwii_carrier_debrief`; "" uses the Corsair photo |
| `accent_color` | "" | Accent color as a hex code, e.g. `#4fa3ff`; "" keeps the gold |
| `realtime_enabled` | false | Read dcs.log live and render passes as they finish |
| `dry_run` | true | Render but do not post to Discord |
| `channel_id` | 0 | Discord channel for trap sheets |
| `dcs_log_path` | "" | Full path to the server's dcs.log |
| `reports_path` | tools/wwii_carrier_debrief/recoveries | Where sheets and pass files are saved |
| `renderer` | trapsheet | `trapsheet` (current), `trapsheet_v30`, `trapsheet_v2` or `classic` |
| `time_zone` | UTC | Date and time on the sheet: `UTC`, `local` (the server's clock), a zone name such as `America/Los_Angeles`, or `off` |
| `distance_units` | yards | Horizontal distances on the sheet in `yards` (as GTFreeFlyer's script reports them) or `feet`. Heights, lineup and airspeed are unchanged |
| `show_gear` | true | Show when the gear came down (and warn if it was still up in the groove) |
| `show_flaps` | true | Show flaps 30° and full, the flap band under the airspeed, and warn if under 30° in the groove |
| `show_hook` | true | Show when the hook came down (and warn if it was still up in the groove) |
| `signal_label` | simple | LSO cut / wave-off marker: `simple` shows just CUT or WAVE-OFF; `detailed` adds seconds before touchdown, distance astern, height and the wave-off reason |
| `gt_grade_wait_s` | 60 | Longest a pass waits for GT's grade before it is posted ungraded. A graded pass posts as soon as its grade arrives; a grade that comes later still updates the post and the board |
| `signal_timing` | first | Where the cut / wave-off mark goes when GT's script repeats the call: `first` (when the LSO first gave it) or `last` (the last repeat) |
| `gt_pilot_names` | true | Show pilot names as GT's script spells them (e.g. `Michel \| VMF-225`); the recorder writes `\|` as `_`. `false` keeps the recorder's spelling |
| `greenie_board` | true | Keep the greenie board message up to date |
| `greenie_channel_id` | 0 | Channel for the board (0 = the trap-sheet channel) |
| `greenie_columns` | 10 | Passes shown per pilot on the board |
| `greenie_min_landings` | 0 | A pilot appears on the greenie board once they have this many landings (traps). 0 = from their first pass; 5 = after their fifth landing |
| `greenie_avg_min_landings` | 0 | The average grade (on the board and in `/wwii_traps`) is given once a pilot has this many landings; until then the board shows progress, e.g. "after 5 traps (3 so far)". 0 = from the first landing |
| `greenie_avg_passes` | 10 | The average grade (board and `/wwii_traps`) covers each pilot's last N passes, matching the squares on the board. 0 = every pass on file (up to `cleanup_json_days`) |
| `greenie_identity` | discord | How passes are matched to pilots, so one pilot flying under different names is one row: `discord` (the Discord account `/link` attached, else the DCS UCID, else the name), `ucid`, or `name` |
| `personal_best_days` | 0 | Personal best on the board and in `/wwii_traps`: 0 = best ever, 30 = best in the last 30 days |
| `display_names` | {} | Short names for the sheet and board, e.g. `{"Pappy_VMF-214_Blacksheep": "Pappy"}` |
| `cleanup_png_days` | 0 | Delete trap-sheet images older than this (0 = never, minimum 14) |
| `cleanup_json_days` | 0 | Delete pass files older than this (0 = never, minimum 14). This also removes those passes from the board and `/wwii_traps` |

Long pilot names that have no short name set are shrunk to fit, then shortened to the part before the
first `_`, `|`, `/`, `[` or `(`.

## Re-render a saved pass

From the bot's Python environment:

    python tools/wwii_carrier_debrief/render_v3_1.py recoveries/wwii_recovery_<id>.json sheet.png

Add `--units feet` or `--units yards` to choose the distance unit, and `--signal simple` or `--signal detailed` for the cut / wave-off labels, for that render.

## Credits

- **Grading: GTFreeFlyer**, author of the
  [DCS WWII Carrier Recovery script](https://github.com/GTFreeFlyer/DCS_WWII_Carrier_Recovery). The
  grade, score, deductions, wire, bolter and wave-off calls, the LSO's cut and wave-off signal, and the
  grading windows and Essex deck geometry drawn on the sheet all come from his script. Thank you.
- Built for the vCTF58 virtual squadron.
- See [CREDITS.md](CREDITS.md) for fonts and imagery.

## License

MIT. See [LICENSE](LICENSE). GTFreeFlyer's script, the Barlow Condensed fonts and the header photograph
keep their own terms; see [CREDITS.md](CREDITS.md).

DCS World is a trademark of Eagle Dynamics. This project is not affiliated with Eagle Dynamics or with
GTFreeFlyer.
