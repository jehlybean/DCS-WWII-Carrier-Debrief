# Changelog

Newest first. Release numbers (v1.0.1 and so on) are the GitHub releases, also in the `VERSION` file.
The plugin's internal version number (`plugins/wwiidebrief/version.py`) stays at 1.0.0 on purpose:
changing it breaks DCSServerBot's database migration check for this plugin. Entries below v1.0.0 are
the development history before the first public release.

## v1.4.0 — 2026-12-23 — one row per pilot, late grades, recent average

- **One pilot, one row.** Passes are matched to the pilot who flew them, not just the name: each new pass
  records the pilot's DCS UCID (and Discord account, if they used `/link`) from DCSServerBot, and older
  passes are matched through the bot's player name history. A pilot who flew under several names now
  shows as one row on the greenie board and in `/wwii_traps` (findable by any of their names), under the
  name they flew most recently. A name used by more than one player is left as a name. New setting
  `greenie_identity`: `discord` (default), `ucid` or `name` (as before).
- **Late grades.** If GT's grade arrives after a pass was posted ungraded (the pilot sat on the wire before
  taxiing forward), the pass now gets that grade: the trap sheet is redrawn, its Discord post is updated in
  place, and the board redraws.
- **Fix:** a grade always goes to the pass closest in time. Before, if the bot caught up on several passes
  at once (after a restart), a pass could get the pilot's next grade.
- New setting `gt_grade_wait_s` (default 60, was a fixed 120): the longest a pass waits for GT's grade
  before posting. Graded passes still post as soon as the grade arrives.
- Passes are ordered by when they were flown, not by file date.
- The greenie board's average grade now covers each pilot's last 10 passes, the same passes shown as
  squares, instead of every pass on file. New setting `greenie_avg_passes`: 10 (default), any number,
  or 0 for every pass on file (as before). The column header reads "AVG • LAST 10", and `/wwii_traps`
  says "Average (last 10 passes)". Boarding rate and pass counts still cover every pass on file.

## v1.3.0 — 2026-12-22 — greenie board landing minimums

- New setting `greenie_min_landings`: a pilot appears on the greenie board once they have that many
  landings (traps). 0 (default) shows everyone from their first pass, as before; 5 waits for the fifth.
  Wave-offs and bolters don't count as landings. Pilots still waiting are counted in the board's footer,
  and their passes are still kept and still count in the "passes recorded" total and in `/wwii_traps`.
- New setting `greenie_avg_min_landings`: a pilot's average grade is given once they have that many
  landings (traps); until then the board shows "after 5 traps (3 so far)" and ranks them below pilots
  with an average. 0 (default) averages from the first landing, as before. Also used by `/wwii_traps`.

## v1.2.2 — 2026-12-20 — greenie board wording

- The greenie board says "1 trap" instead of "1 traps".

## v1.2.1 — 2026-12-20 — LSO call timing and pilot names

- The cut / wave-off mark now sits where the LSO first gave the call. GT's script repeats the same call
  over a few seconds, and the mark used to land on the last repeat (2–3 s late on real wave-offs).
  New setting `signal_timing`: `first` (default) or `last` (the old behavior).
- Pilot names show as GT's script spells them, e.g. "Candyman|VMF-321|vCTF-58" rather than
  "Candyman_VMF-321_vCTF-58" (the recorder writes `|` as `_`). Used on the trap sheet, the Discord post,
  the greenie board and `/wwii_traps`. New setting `gt_pilot_names`: `true` (default) or `false`.
  Pilot history is unaffected: both spellings count as the same pilot.
- Both apply to passes flown after the update. No mission or recorder change.

## v1.2.0 — 2026-12-20 — date and time

- The trap sheet shows the date and time of the pass in its header (e.g. "15 DEC 2026  17:36 UTC"), taken
  from the touchdown line in dcs.log, which logs in UTC.
- New setting `time_zone`: `UTC` (default), `local` (the server's own clock), a zone name such as
  `America/Los_Angeles` (shown as PST/PDT), or `off`. An unknown name falls back to UTC.
- The Discord post carries the same time as its timestamp, which Discord shows in each reader's own time.
- Each pass file stores `recorded_utc`; the greenie board and personal bests use it for their dates
  (older pass files keep using the file date).
- `tzdata` added to `requirements.txt` so zone names work on Windows.
- Fix: the cleanup's safety cutoff now compares in UTC, like dcs.log.

## v1.1.0 — 2026-12-17 — gear, flaps and hook

- **Recorder v0.4.4** (`Debrief_Recorder_v0_4_4.lua`) also logs gear, flaps and hook positions, read from
  the same DCS animation values GTFreeFlyer's script uses for the Corsair. Replace the recorder in the
  mission's MISSION START trigger. Older recorders keep working, without these marks.
- Trap sheet v3.3 shows, in lavender, where the hook and gear came down and where the flaps reached 30°
  and full: on the plan view and on the altitude line, with a flap band under the airspeed. Anything
  still up at the start of the groove (gear, hook, flaps under 30°) gets a red warning on the plan view,
  which also covers the wave-offs GTFreeFlyer's script gives for this without a logged time.
- New settings `show_gear`, `show_flaps`, `show_hook` (true / false) to show or hide each.
- Times are when the gear, hook or flaps finished moving, not when the pilot moved the handle.
- Label placement keeps leader lines off other labels; the legend is sized to its text, so the group
  name in the corner always fits.

## v1.0.1 — 2026-12-16 — US spelling

- US spelling throughout: color, colored, center, centerline, gray, meters, labeled, normalized and
  analyze, in the docs, config comments and code. Setting names are unchanged, so existing configs keep
  working. Sheets, board and Discord posts look exactly as in v1.0.0.
- README: current release and a License section (MIT). Adds the `VERSION` file and `.gitignore`.

## v1.0.0 — 2026-12-16 — first public release: touchdown fix, personal bests, group branding

- Touchdown now comes from the flight data: the first moment after the ramp that the aircraft is within
  1 ft of the deck. DCS's carrier touchdown event fires 1–2 s late, at the end of the run-out, which put
  the touchdown mark past the wire caught and past where the aircraft stopped. Affects the touchdown
  mark and distance, the "TD" time axis, and the seconds before touchdown (sheet and Discord). Falls back
  to DCS's event when the data cannot show it. Grades, wires and scores are unchanged (GTFreeFlyer's).
- Legend names the markers: LSO cut / wave-off, touchdown, stopped.
- Discord post follows `signal_label`: "LSO gave the cut." (simple) or with seconds before touchdown
  (detailed).
- Greenie board: PERSONAL BEST column (grade, score, wire, date), a gold ring around that pass on the
  board, and a NEW tag when the latest pass set it. `/wwii_traps` shows it too. New setting
  `personal_best_days` (0 = all time, e.g. 30 = best in the last 30 days).
- Group branding settings: `group_name`, `group_tagline`, `header_image`, `accent_color`, used on the trap
  sheet, greenie board and Discord posts. Nothing vCTF58-specific is hard-coded any more.
- The board redraws when its settings change, and once a day when `personal_best_days` is set.

## 2026-12-15 — readability, short names, cleanup

- Distances in yards by default, matching GTFreeFlyer's script: groove length, distance abeam, break
  past the bow, distance astern at the cut or wave-off, touchdown point, the grading lanes and the ramp
  view's scale. Heights above the sea or deck and lineup stay in feet, as in his script. New setting
  `distance_units: yards | feet`; the renderer also takes `--units` on the command line.
- LSO cut / wave-off marker is simpler by default: just "CUT" or "WAVE-OFF" beside the marker. New setting
  `signal_label: simple | detailed`; `detailed` brings back the seconds before touchdown, distance astern,
  height and wave-off reason. The renderer also takes `--signal`.
- Deck view shows the LSO cut / wave-off marker too, so you can see the lineup at the moment of the call.
  It appears only when the call falls inside the deck view (within about 80 yd of the ramp); calls given
  further out are still marked on the altitude, airspeed and ramp panels.

- Ramp view now reads left to right: the aircraft comes in from the left and crosses the ramp toward the
  deck view beside it, like every other panel on the sheet.
- Plan view labels are placed clear of the flight path. Each label tries positions around its point and
  takes the first one that misses the track, the ship, the markers and the other labels. Lane and gate
  labels stay beside their own lane. More room under the initial leg so its label is not clipped.
- Short names on the trap sheet: the header uses `display_names` if set (the older `greenie_names` key
  still works), otherwise shrinks long names and then drops the squadron tag. Discord posts and
  `/wwii_traps` keep the full in-game name.
- Optional cleanup: `cleanup_png_days` and `cleanup_json_days` delete old trap-sheet images and pass
  files once a day (off by default, minimum 14 days). The board image and delivery state are never
  touched. Passes older than the shortest retention are never re-rendered from dcs.log, so deleted
  passes cannot be posted again.
- Recorder renamed to **Debrief Recorder** (`Debrief_Recorder_v0_4_3.lua`, was
  `WWII_Carrier_Recovery_v0_4_2.lua`) so it is not confused with GTFreeFlyer's WWII Carrier Recovery
  script. Corrected LOADED description in dcs.log. Records exactly what v0.4.2 did; replace the old file
  in the mission's trigger.
- Docs: DCSServerBot listed as required, and GTFreeFlyer's script as required for full grading.

## Trap sheet v3.2 — LSO cut and wave-off signal

- The trap sheet (now v3.2) marks the moment GTFreeFlyer's script gives the cut or wave-off: a dotted
  line on the altitude and airspeed panels ("CUT 3.0 s before touchdown"), a diamond on the ramp view
  with distance astern, height above deck and the wave-off reason, and a diamond on the plan view.
  Cut is light blue, wave-off red.
- The Discord post adds "LSO gave the cut 3.0 s before touchdown."
- Each pass keeps its own signal, so a bolter and the following trap each show their own cut.
- Read from the script's "LSO's landing decision" log line; nothing new is needed in the mission.
  Wave-offs the script gives for gear, flaps or hook up, or for being below deck level, are not logged
  with a time, so those passes show the reason in the grade only.
- Greenie board: long pilot names shrink or drop the squadron tag to fit; optional `greenie_names`
  map for short board names.

## Greenie board and pilot history

- Greenie board: one Discord message (pinned) showing each pilot's last 10 passes as colored squares
  (green OK, yellow fair, brown no-grade, red cut, blue bolter, gray wave-off / not graded) with the wire
  number, average grade and boarding rate. Edited in place whenever a pass is added. Config:
  `greenie_board` (default true), `greenie_channel_id` (0 = trap-sheet channel), `greenie_columns`.
  Follows `enabled` / `dry_run` like the trap sheets; with dry_run on it is only rendered to
  recoveries/greenie_board.png.
- `/wwii_traps pilot`: a pilot's last passes, average grade, boarding rate and most common deductions
  (pilot names autocomplete). Open to everyone.
- `/wwii_greenieboard_refresh` (DCS Admin): redraw and repost the board now.
- Built from the saved recovery JSON files; nothing new is needed in the mission.

## Trap sheet v3.1 — GTFreeFlyer grading

- Bolters and wave-offs: when GTFreeFlyer's script posts a bolter or wave-off grade, the worker cuts
  that pass out of the pilot's running recording and posts its own sheet (result `bolter_graded` /
  `waveoff_graded`, "PASS n"). The later trap sheet starts after the go-around.
- Recorder v0.4.2: logs a new deck touch per pass (after a 30 s gap) so a trap after a bolter keeps its
  touchdown time; a vanished aircraft counts as a deck touch only within 60 s of touching down.
- Discord message text now gives the LSO grade, score and wire (or BOLTER / WAVED OFF and the reason).

- New default renderer `render_v3_1.py`, built around GTFreeFlyer's WWII Carrier Recovery script v2.6
  (https://github.com/GTFreeFlyer/DCS_WWII_Carrier_Recovery):
  - Reference lines use the script's grading windows: initial/upwind 115-125 kt and 250-350 ft,
    750-1,050 ft abeam; break no earlier than 3,000 ft past the bow; downwind 90-110 kt, 100-200 ft,
    3,000-3,600 ft abeam; base turn between stern and bow; groove 450-600 ft; stern crossing
    70-90 kt, 0-40 ft above deck, within 20 ft; LSO wave-off limits (5 ft, 40 ft, 50 ft, 95 kt).
  - Essex geometry from the script: deck 69.4 ft, stern, centerline offset, 15 wire positions and
    wire penalties. Altitude is shown above the sea, as the script grades it.
  - Plan view shows the grading lanes and gates (initial lane, break gate, downwind lane with base-turn
    marks, groove gate, lineup fan). Deck view shows all 15 wires and the wire caught.
  - LSO GRADE panel: the script's own grade, score, wire and every deduction, plus conditions.
- Worker reads the script's SCORE SUMMARY from dcs.log and stores it in the recovery JSON as
  `lso_grade`. When the script is loaded in the mission, the worker waits up to 120 s after a landing
  for the summary before rendering; without the script, nothing changes.
- `renderer` option: `trapsheet` (v3.1), `trapsheet_v30`, `trapsheet_v2`, or `classic`.

## Trap sheet v3.0 / recorder v0.4.2

- Whole circuit: the plan view shows the initial, break, downwind and approach; HEIGHT and AIRSPEED
  run on a time axis over the whole circuit (from 20 s before the break to touchdown) with phase bands.
  Downwind distance abeam is measured at the start of the turn.
- Recorder starts at 6 km (was 3.5 km) and records up to 10 minutes (was 4), so the break and a long
  pattern or wave-off are captured instead of ending as 'recording_limit'.

- New default renderer `render_v3_0.py`, laid out like the AIRBOSS trap sheet but with WWII
  straight-deck "paddles" references: dashed target (green), caution (yellow) and limit (red) lines.
  Panels: THE PASS (plan view with lineup fan), HEIGHT along the approach (descending turn from
  150 ft to 25 ft over the ramp), AIRSPEED (90 kt band), RAMP side view, DECK top view.
- All reference numbers live in the REF table at the top of render_v3_0.py.
- Recorder v0.4.2 (`WWII_Carrier_Recovery_v0_4_2.lua`): logs wind at the aircraft plus pitch and
  bank so the sheet can show airspeed; also records the F4U-1D Mk.IV (`F4U-1D_CW`).
  Must be added to the .miz in place of v0.4.1.
- Worker reads the extended KIN record and stores airspeed, pitch and bank in the recovery JSON.
  Older recordings still render; the speed panel then shows speed relative to the ship.
- `renderer` option: `trapsheet` (v3.0), `trapsheet_v2`, or `classic`.

## Trap sheet v2.0

- New trap sheet renderer v2.0 (`tools/wwii_carrier_debrief/render_v2_0.py`), now the default.
  Built for the WWII curving approach: plan view of the pass in the carrier's frame, colored by height;
  checkpoints at the start of the turn, the 90, the 45, wings level, the ramp and touchdown;
  height and closure profile; touchdown spot on the stern half of the deck; six headline numbers.
- Closure, groundspeed and sink rate are now derived from position samples when KIN data is missing.
- Fonts (Barlow Condensed, SIL Open Font License) and header photo bundled in `wwii_trapsheet_v2/`,
  so the sheet looks the same on any server without Windows fonts.
- New `renderer` option in wwiidebrief.yaml: `trapsheet` (default) or `classic` for the v1.5 sheet.
- Same command line and JSON input as render_v1_4_1.py; recorder Lua and worker unchanged.

## recovered snapshot 1.0.0

- Installed plugin and v2.3 worker recovered from the server (December 12, 2026 export).
- Worker supports collision-safe track identity, optional KIN velocity data and sample-relative DCS event timing.
- Existing publisher, embed repair and status command retained.
- Installed classic renderer and its own analysis dependency retained; recovered precision v1.4.1 renderer provided as fallback when the frame is missing.
- Latest recovered Lua candidate v0.4.1 includes inbound gating, rearming, velocity samples, first-event retention and respawn guard.
- Distribution-only changes: renderer fallback in commands.py, sanitized disabled-by-default YAML, dependencies and setup documentation. Old candidates, backup folders, logs and historical reports excluded.
- Bundled the supplied classic artwork as frame.png; verified rendering with synthetic telemetry.
