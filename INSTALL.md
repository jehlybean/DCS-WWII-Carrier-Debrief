# Installation

Windows dedicated server with DCSServerBot. Paths below are relative to your DCSServerBot folder.

**Before you start:**
- **DCSServerBot is required.** Install and set it up first:
  https://github.com/Special-K-s-Flightsim-Bots/DCSServerBot
- **For full grading, GTFreeFlyer's WWII Carrier Recovery script is required** (step 5):
  https://github.com/GTFreeFlyer/DCS_WWII_Carrier_Recovery

## 1. Copy the files

Stop the bot. Copy `plugins/wwiidebrief/` and `tools/wwii_carrier_debrief/` into your DCSServerBot
folder. On a new install, also copy `config/plugins/wwiidebrief.yaml`. On an update, keep your own
`wwiidebrief.yaml` and add any new settings from the one in this package by hand.

Do not copy this package's `README.md` or `requirements.txt` over the bot's own files.

## 2. Install the Python packages

Use the bot's own Python environment. Run this in PowerShell from the folder this package was
extracted to, with the path to your bot's environment:

    & "C:\Users\<you>\.dcssb\Scripts\python.exe" -m pip install -r requirements.txt

The environment's folder name can differ (for example `.dcssb-<botname>`); the bot's log shows the
Python path it runs from.

## 3. Turn the plugin on in DCSServerBot

Add `wwiidebrief` to the optional plugins list in the bot's main configuration, keeping the plugins you
already have. Then edit `config/plugins/wwiidebrief.yaml`:

- `reports_path`: full path to `tools/wwii_carrier_debrief/recoveries` (create the folder).
- `dcs_log_path`: full path to the server's dcs.log, with forward slashes, e.g.
  `C:/Users/DCS/Saved Games/DCS.server/Logs/dcs.log`.
- `channel_id`: the Discord channel for the trap sheets.

The bot needs View Channel, Send Messages, Embed Links, Attach Files and Read Message History in that
channel, and Manage Messages if you want the greenie board pinned.

## 4. Add the recorder to the mission

In the Mission Editor, add a trigger:

- Type: **MISSION START**
- Action: **DO SCRIPT FILE**, selecting `tools/wwii_carrier_debrief/Debrief_Recorder_v0_4_4.lua`

Only one copy of the recorder should run. If the mission has an older recorder
(`Debrief_Recorder_v0_4_3.lua` or `WWII_Carrier_Recovery_v0_4_x.lua`), remove that trigger action and add
this file instead. Older recorders still work, but without gear, flaps and hook on the sheet.
DO SCRIPT FILE copies the script into the .miz when you save, so save the mission after changing it. After loading the mission, dcs.log
should contain `WWII_DEBRIEF|LOADED|0.4.4`.

The recorder follows player F4U-1D and F4U-1D_CW aircraft near carriers whose name or type contains
"essex", "carrier", "cv-" or "cve-". Change `aircraft_types` or `carrier_terms` at the top of the file if
your mission differs.

## 5. Add GTFreeFlyer's grading script (required for full grading)

For LSO grades, bolter and wave-off sheets and the cut/wave-off signal, add
[GTFreeFlyer's WWII Carrier Recovery script](https://github.com/GTFreeFlyer/DCS_WWII_Carrier_Recovery)
to the mission as his instructions describe. Nothing needs configuring in this plugin; when his script
loads, dcs.log shows `GTFreeFlyer's WWII Recovery script v2.6 loaded successfully` and the plugin starts
using it.

## 6. Test, then go live

1. Start with `enabled: true`, `realtime_enabled: true`, `dry_run: true`. Restart the bot.
2. Fly a pattern and land. A sheet appears in `recoveries` (`wwii_recovery_<id>_auto.png`). With
   GTFreeFlyer's script loaded, the plugin waits up to 2 minutes after the landing for the grade.
3. When it looks right, set `dry_run: false` and restart. Sheets and the greenie board now post to
   Discord.

Keep `recoveries/.wwii_discord_delivery.json`. It records what has been posted, so nothing is posted
twice.

## Troubleshooting

- **No sheet after landing**: check that dcs.log shows the recorder's LOADED line and
  `WWII_DEBRIEF|START` / `SAMPLE` / `END` lines for the flight, that `dcs_log_path` is right, and the
  bot's log for errors.
- **Sheet but no grade**: check for GTFreeFlyer's "loaded successfully" line in dcs.log, and that the
  pilot entered his script's initial zone behind the carrier.
- **No Discord posts**: check `enabled`, `dry_run`, `channel_id`, the bot's channel permissions and
  `/wwii_debrief_status`.
- **Rendering errors**: install the packages in step 2 into the bot's own Python environment.
