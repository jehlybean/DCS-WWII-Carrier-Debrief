# wwiidebrief plugin

DCSServerBot plugin that turns WWII carrier recoveries recorded in dcs.log into trap sheets and a greenie
board on Discord. See the README.md and INSTALL.md at the top of this repository.

Requires DCSServerBot. Full grading requires GTFreeFlyer's WWII Carrier Recovery script in the mission
(https://github.com/GTFreeFlyer/DCS_WWII_Carrier_Recovery).

- `commands.py`: the plugin (Discord posting, greenie board, commands, cleanup).
- `realtime.py`: reads dcs.log, cuts out each pass, attaches GTFreeFlyer's grade and the LSO signal, and
  runs the renderer.
- `greenie.py`: greenie board image and pilot history.
- `version.py`: keep at 1.0.0 (DCSServerBot stores it in its database).
