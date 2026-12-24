import asyncio
from .realtime import RealtimeRecoveryProcessor
from . import greenie

import hashlib
import json
import os
import re

from datetime import datetime, timedelta, timezone
from pathlib import Path

import discord

from core import Plugin, command, utils
from discord import app_commands
from discord.ext import tasks
from services.bot import DCSServerBot


REPORT_RE = re.compile(
    r"^wwii_recovery_(.+)_auto\.png$"
)


async def _pilot_autocomplete(interaction: discord.Interaction, current: str):
    cog = interaction.client.cogs.get('WWIIDebrief')
    if cog is None:
        return []
    try:
        _, directory, _ = cog._paths()
        passes = await cog._passes(directory)
    except Exception:
        return []
    names, seen = [], set()
    for p in reversed(passes):
        key = p.get('ident') or greenie.norm(p['pilot'])
        if key in seen:
            continue
        seen.add(key)
        if greenie.norm(current) in greenie.norm(p['pilot']):
            names.append(p['pilot'])
    return [app_commands.Choice(name=n[:100], value=n[:100]) for n in names[:25]]


class WWIIDebrief(Plugin):
    """
    WWII Carrier Recovery publisher.

    Uses the bot's existing Discord connection.

    Does not:
      - Assign landing grades
      - Modify GreenieBoard
      - Write to the traps database
      - Interact with OMS or Wizard
    """

    async def cog_load(self):
        await super().cog_load()
        self._wwii_scan_lock = asyncio.Lock()
        self._wwii_realtime_worker = None
        self._wwii_last_cleanup = None
        self.delivery_loop.start()
        self.realtime_loop.start()

    async def cog_unload(self):
        self.realtime_loop.cancel()
        self.delivery_loop.cancel()
        await super().cog_unload()

    def _paths(self):

        cfg = self.get_config()

        directory = Path(
            str(cfg.get("reports_path", ""))
        )

        state_file = (
            directory / ".wwii_discord_delivery.json"
        )

        return cfg, directory, state_file

    @staticmethod
    def _display_names(cfg):
        """Short display names (full in-game name -> short name) for the trap sheet and greenie board."""
        for key in ("display_names", "greenie_names"):
            names = cfg.get(key)
            if isinstance(names, dict) and names:
                return {str(k): str(v) for k, v in names.items() if str(v).strip()}
        return {}

    def _write_display_names(self, cfg, directory):
        """The renderer runs as a separate process; it reads the short names from this file."""
        names = self._display_names(cfg)
        path = directory / "display_names.json"
        text = json.dumps(names, ensure_ascii=False, sort_keys=True, indent=1)
        try:
            if names:
                if not path.is_file() or path.read_text(encoding="utf-8") != text:
                    directory.mkdir(parents=True, exist_ok=True)
                    path.write_text(text, encoding="utf-8")
            elif path.is_file():
                path.unlink()
        except OSError:
            self.log.exception("WWII Debrief: could not write display_names.json")

    def _write_sheet_settings(self, cfg, directory):
        """Settings the renderer (a separate process) reads: distance_units (yards/feet), signal_label (simple/detailed)."""
        units = str(cfg.get("distance_units", "yards") or "yards").strip().lower()
        units = "feet" if units in ("feet", "ft", "foot") else "yards"
        path = directory / "sheet_settings.json"
        signal = "detailed" if str(cfg.get("signal_label", "simple") or "").strip().lower() == "detailed" else "simple"
        shown = {f"show_{k}": self._switch(cfg, f"show_{k}") for k in ("gear", "flaps", "hook")}
        zone = str(cfg.get("time_zone", "UTC") or "UTC").strip()
        text = json.dumps(dict({"distance_units": units, "signal_label": signal, "time_zone": zone},
                               **self._branding(cfg), **shown),
                          indent=1)
        try:
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                directory.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
        except OSError:
            self.log.exception("WWII Debrief: could not write sheet_settings.json")

    @staticmethod
    def _switch(cfg, key, default=True):
        """A yes/no setting: true/false, yes/no, on/off or 1/0."""
        value = cfg.get(key, default)
        if isinstance(value, str):
            return value.strip().lower() not in ("false", "no", "off", "0", "")
        return bool(value)

    @staticmethod
    def _branding(cfg):
        """group_name, group_tagline, header_image, accent_color from the config (all optional)."""
        return {key: str(cfg.get(key, "") or "").strip()
                for key in ("group_name", "group_tagline", "header_image", "accent_color")}

    def _title(self, what, cfg=None):
        cfg = cfg if cfg is not None else self._paths()[0]
        group = self._branding(cfg)["group_name"]
        return f"{group} | {what}" if group else what

    def _color(self, cfg=None):
        cfg = cfg if cfg is not None else self._paths()[0]
        accent = self._branding(cfg)["accent_color"].lstrip("#")
        return int(accent, 16) if re.fullmatch(r"[0-9a-fA-F]{6}", accent) else 0xD8B97A

    @staticmethod
    def _min_landings(cfg, key="greenie_min_landings"):
        try:
            return max(0, int(cfg.get(key, 0) or 0))
        except (TypeError, ValueError):
            return 0

    @classmethod
    def _avg_min_landings(cls, cfg):
        return cls._min_landings(cfg, "greenie_avg_min_landings")

    @staticmethod
    def _avg_passes(cfg):
        try:
            return max(0, int(cfg.get("greenie_avg_passes", 10)))
        except (TypeError, ValueError):
            return 10

    # ---------------------------------------------------------------- pilot identity (UCID / /link)
    @staticmethod
    def _identity_mode(cfg):
        mode = str(cfg.get("greenie_identity", "discord") or "discord").strip().lower()
        return mode if mode in ("discord", "ucid", "name") else "discord"

    @staticmethod
    def _identities_path(directory):
        return Path(directory) / "pilot_identities.json"

    def _read_identities(self, directory):
        try:
            data = json.loads(self._identities_path(directory).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _record_identities(self, directory, track_ids):
        """Note who flew each new pass (UCID, and Discord account if linked) while they are still on the server."""
        known = self._read_identities(directory)
        changed = False
        for track_id in track_ids:
            if track_id in known:
                continue
            try:
                data = json.loads((Path(directory) / f"wwii_recovery_{track_id}.json").read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            wanted = {greenie.norm(data.get("pilot_display") or ""), greenie.norm(data.get("pilot") or "")} - {""}
            for server in list(getattr(self.bot, "servers", {}).values()):
                try:
                    players = list(server.players.values())
                except Exception:
                    continue
                match = next((pl for pl in players if greenie.norm(getattr(pl, "name", "")) in wanted
                              and getattr(pl, "ucid", None)), None)
                if match:
                    member = getattr(match, "member", None)
                    known[track_id] = {"ucid": match.ucid, "discord_id": getattr(member, "id", None),
                                       "name": match.name}
                    changed = True
                    break
        if changed:
            path = self._identities_path(directory)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(known, indent=1), encoding="utf-8")
            os.replace(tmp, path)

    async def _identity_maps(self):
        """From the bot's database: every name each UCID has used, and the Discord account /link attached."""
        now = datetime.now()
        cached = getattr(self, "_wwii_id_cache", None)
        if cached and now - cached[0] < timedelta(minutes=5):
            return cached[1], cached[2]
        names, linked = {}, {}
        try:
            async with self.apool.connection() as conn:
                cursor = await conn.execute(
                    "SELECT ucid, name FROM players WHERE name IS NOT NULL "
                    "UNION SELECT ucid, name FROM players_hist WHERE name IS NOT NULL")
                for ucid, name in await cursor.fetchall():
                    names.setdefault(greenie.norm(name), set()).add(ucid)
                cursor = await conn.execute("SELECT ucid, discord_id FROM players WHERE discord_id IS NOT NULL "
                                            "AND discord_id <> -1")
                for ucid, discord_id in await cursor.fetchall():
                    linked[ucid] = discord_id
        except Exception:
            self.log.warning("WWII greenie: couldn't read player names from the database; matching by name",
                             exc_info=True)
        names.pop("", None)
        self._wwii_id_cache = (now, names, linked)
        return names, linked

    async def _passes(self, directory, cfg=None):
        """All passes, each tagged with who flew it (see greenie.assign_identities)."""
        if cfg is None:
            cfg, _, _ = self._paths()
        passes = await asyncio.to_thread(greenie.load_passes, directory)
        mode = self._identity_mode(cfg)
        if mode == "name":
            return greenie.assign_identities(passes, mode="name")
        names, linked = await self._identity_maps()
        return greenie.assign_identities(passes, self._read_identities(directory), names, linked, mode)

    @staticmethod
    def _grade_wait(cfg):
        try:
            return max(0.0, float(cfg.get("gt_grade_wait_s", 60)))
        except (TypeError, ValueError):
            return 60.0

    @staticmethod
    def _best_days(cfg):
        try:
            return max(0, int(cfg.get("personal_best_days", 0) or 0))
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _retention(cfg):
        """(png_days, json_days); 0 keeps files forever. Anything set is at least 14 days."""
        out = []
        for key in ("cleanup_png_days", "cleanup_json_days"):
            try:
                days = int(cfg.get(key, 0) or 0)
            except (TypeError, ValueError):
                days = 0
            out.append(0 if days <= 0 else max(days, 14))
        return tuple(out)

    def _ignore_before(self, cfg):
        days = [d for d in self._retention(cfg) if d]
        # dcs.log stamps are UTC, so the cutoff is too.
        return datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=min(days) - 1) if days else None

    def _cleanup(self, cfg, directory):
        """Delete trap-sheet PNGs and pass JSON files older than the configured number of days."""
        png_days, json_days = self._retention(cfg)
        if not (png_days or json_days) or not directory.is_dir():
            return 0
        now = datetime.now().timestamp()
        removed = 0
        for days, pattern in ((png_days, "wwii_recovery_*_auto.png"), (json_days, "wwii_recovery_*.json")):
            if not days:
                continue
            cutoff = now - days * 86400
            for path in directory.glob(pattern):
                try:
                    if path.is_file() and path.stat().st_mtime < cutoff:
                        path.unlink()
                        removed += 1
                except OSError:
                    self.log.warning("WWII Debrief: could not remove %s", path)
        if removed:
            self.log.info("WWII Debrief: removed %d old recovery files", removed)
        return removed

    @staticmethod
    def _read_state(path):

        if not path.is_file():
            return None

        with path.open(
            "r",
            encoding="utf-8-sig"
        ) as stream:
            state = json.load(stream)

        if (
            not isinstance(state, dict)
            or not isinstance(
                state.get("reports"), dict
            )
        ):
            raise ValueError(
                "Invalid WWII publisher delivery state"
            )

        return state

    @staticmethod
    def _write_state(path, state):

        temp = path.with_name(
            path.name + ".tmp"
        )

        try:
            with temp.open(
                "w",
                encoding="utf-8",
                newline="\n"
            ) as stream:

                json.dump(
                    state,
                    stream,
                    indent=2,
                    ensure_ascii=False
                )

            os.replace(temp, path)

        finally:
            if temp.exists():
                temp.unlink()

    @staticmethod
    def _pilot_from_log(log_path, track_id):

        if not log_path.is_file():
            return None

        needle = (
            "WWII_DEBRIEF|START|"
            + track_id
            + "|"
        )

        with log_path.open(
            "r",
            encoding="utf-8",
            errors="replace"
        ) as stream:

            for line in stream:

                if needle not in line:
                    continue

                payload = line.split(
                    needle, 1
                )[1].strip()

                fields = payload.rsplit("|", 3)

                if (
                    len(fields) != 4
                    or fields[2] != "F4U-1D"
                ):
                    continue

                pilot_and_unit = fields[0]

                if "|" in pilot_and_unit:
                    return pilot_and_unit.rsplit(
                        "|", 1
                    )[0]

        return None

    @staticmethod
    def _signal_text(metadata, touchdown_s=None):
        """'LSO gave the cut.' (simple), or with seconds before touchdown when touchdown_s is given."""
        sig = metadata.get("lso_signal")
        if not isinstance(sig, dict) or sig.get("signal") not in ("cut", "waveoff"):
            return ""
        text = " LSO gave the " + ("cut" if sig["signal"] == "cut" else "wave-off")
        try:
            before = float(touchdown_s) - float(sig["time_s"])
            if before > 0:
                text += f" {before:.1f} s before touchdown"
        except (KeyError, TypeError, ValueError):
            pass
        return text + "."

    def _touchdown_s(self, metadata):
        """Touchdown as the trap sheet works it out (from the flight data; DCS's carrier touchdown
        event fires late). None if the sheet renderer cannot be loaded."""
        try:
            if getattr(self, "_wwii_sheet_module", None) is None:
                import importlib.util
                _, directory, _ = self._paths()
                path = directory.parent / "render_v3_1.py"
                spec = importlib.util.spec_from_file_location("wwii_trapsheet_renderer", path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                self._wwii_sheet_module = module
            _, analysis = self._wwii_sheet_module.analyze(metadata)
            return analysis.get("touch")
        except Exception:
            self.log.debug("WWII Debrief: touchdown for the Discord text unavailable", exc_info=True)
            return None

    async def _signal_line(self, metadata):
        cfg, _, _ = self._paths()
        if str(cfg.get("signal_label", "simple") or "").strip().lower() != "detailed":
            return self._signal_text(metadata)
        touchdown = await asyncio.to_thread(self._touchdown_s, metadata)
        return self._signal_text(metadata, touchdown)

    @staticmethod
    def _wwii_description(metadata, signal_text=""):
        grade = metadata.get("lso_grade")
        result = metadata.get("result")
        lead = {"bolter_graded": "**BOLTER.** ", "waveoff_graded": "**WAVED OFF.** "}.get(result, "")
        if isinstance(grade, dict) and grade.get("grade"):
            text = f"{lead}LSO grade **{grade['grade']}** ({float(grade.get('score', 0)):.1f} / 100)"
            if grade.get("wire"):
                text += f", wire {int(grade['wire'])}"
            if grade.get("waveoff_reason"):
                text += f". Reason: {str(grade['waveoff_reason'])[:200]}"
            return text + "." + signal_text
        return "DCS LAND event detected. Not graded (GTFreeFlyer's recovery script did not report a grade)."

    async def _deliver(
        self,
        channel,
        image_path,
        metadata,
        track_id,
        log_path
    ):
        embed = await self._embed(image_path, metadata, track_id, log_path)
        with image_path.open("rb") as image:
            message = await channel.send(
                embed=embed,
                file=discord.File(fp=image, filename=image_path.name),
                allowed_mentions=discord.AllowedMentions.none()
            )
        return message.id

    async def _update_post(self, track_id):
        """A late grade: replace the posted trap sheet (same Discord message) with the graded one."""
        cfg, directory, state_file = self._paths()
        async with self._wwii_scan_lock:
            state = self._read_state(state_file) or {"reports": {}}
            entry = state.get("reports", {}).get(track_id) or {}
            if entry.get("status") != "sent" or not entry.get("message_id"):
                return      # not posted yet: the normal scan posts the graded sheet
            image_path = directory / f"wwii_recovery_{track_id}_auto.png"
            metadata = json.loads((directory / f"wwii_recovery_{track_id}.json").read_text(encoding="utf-8-sig"))
            channel_id = int(entry.get("channel_id") or cfg.get("channel_id", 0) or 0)
            channel = self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)
            try:
                message = await channel.fetch_message(int(entry["message_id"]))
            except (discord.NotFound, discord.Forbidden, ValueError):
                self.log.warning("WWII: post for %s is gone; not updating", track_id)
                return
            embed = await self._embed(image_path, metadata, track_id, Path(str(cfg.get("dcs_log_path", ""))))
            with image_path.open("rb") as image:
                await message.edit(embed=embed, attachments=[discord.File(fp=image, filename=image_path.name)])
            entry["regraded_at_utc"] = datetime.now(timezone.utc).isoformat()
            state["reports"][track_id] = entry
            self._write_state(state_file, state)

    async def _embed(self, image_path, metadata, track_id, log_path):

        pilot = (
            metadata.get("pilot_display")
            or metadata.get("pilot")
            or metadata.get("pilot_name")
            or metadata.get("player_name")
        )

        if not pilot:
            pilot = self._pilot_from_log(
                log_path,
                track_id
            )

        if not pilot:
            pilot = "Unknown pilot"

        aircraft = (
            metadata.get("aircraft_type")
            or metadata.get("unit_type")
            or "F4U-1D"
        )

        carrier = (
            metadata.get("carrier_name")
            or "Unknown carrier"
        )

        samples = len(
            metadata.get("samples", [])
        )

        embed = discord.Embed(
            title=self._title("WWII Carrier Recovery Debrief"),
            description=self._wwii_description(metadata, await self._signal_line(metadata)),
            color=self._color(),
        )
        try:   # Discord shows this in each reader's own time zone
            embed.timestamp = datetime.strptime(str(metadata.get("recorded_utc")), "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc)
        except (TypeError, ValueError):
            pass

        embed.add_field(
            name="Pilot",
            value=str(pilot)[:1024],
            inline=False
        )

        embed.add_field(
            name="Aircraft",
            value=str(aircraft)[:1024]
        )

        embed.add_field(
            name="Carrier",
            value=str(carrier)[:1024]
        )

        embed.add_field(
            name="Telemetry",
            value=f"{samples} samples"
        )

        embed.set_footer(
            text=(
                f"Track {track_id} | "
                "Measured DCS telemetry"
                + (" | Grade: GTFreeFlyer WWII Carrier Recovery"
                   if isinstance(metadata.get("lso_grade"), dict) else "")
            )
        )

        embed.set_image(
            url=f"attachment://{image_path.name}"
        )
        return embed

    async def _repair_previous_pilot_embed(
        self, cfg, directory, state_file, state
    ):
        track = str(
            cfg.get("repair_sent_track", "") or ""
        ).strip()

        expected_id = str(
            cfg.get("repair_sent_message_id", "") or ""
        ).strip()

        if not track or not expected_id:
            return

        record = state["reports"].get(track)

        if not isinstance(record, dict):
            return

        if record.get("status") != "sent":
            return

        if record.get("pilot_embed_repaired"):
            return

        if str(record.get("message_id")) != expected_id:
            raise ValueError(
                "Message repair ID does not match delivery history"
            )

        channel_id = int(record["channel_id"])

        if channel_id != int(cfg.get("channel_id", 0) or 0):
            raise ValueError(
                "Message repair channel does not match configuration"
            )

        metadata_path = (
            directory / f"wwii_recovery_{track}.json"
        )

        with metadata_path.open(
            "r", encoding="utf-8-sig"
        ) as stream:
            metadata = json.load(stream)

        if metadata.get("result") not in ("land_event_unverified", "deck_stopped_unverified", "deck_touch_unverified", "bolter_graded", "waveoff_graded"):
            raise ValueError("Unexpected recovery result")

        pilot = metadata.get("pilot_display") or metadata.get("pilot")

        if not isinstance(pilot, str) or not pilot.strip():
            raise ValueError("Pilot name missing from recovery")

        channel = self.bot.get_channel(channel_id)

        if channel is None:
            channel = await self.bot.fetch_channel(channel_id)

        message = await channel.fetch_message(
            int(expected_id)
        )

        if (
            self.bot.user is None
            or message.author.id != self.bot.user.id
        ):
            raise ValueError(
                "Refusing to edit a message not owned by this bot"
            )

        # The original Discord embed can contain an image
        # even when the API returns no message attachments.
        #
        # Use our verified local report for the repair.

        image_path = (
            directory /
            f"wwii_recovery_{track}_auto.png"
        )

        if (
            not image_path.is_file()
            or image_path.stat().st_size == 0
        ):
            raise ValueError(
                "Local recovery PNG missing or empty"
            )

        if len(message.embeds) != 1:
            raise ValueError("Unexpected number of embeds")

        original = message.embeds[0]

        if not str(original.title or "").endswith(
            "WWII Carrier Recovery Debrief"
        ):
            raise ValueError(
                "Message is not the expected WWII recovery report"
            )

        pilot_fields = [
            index
            for index, field in enumerate(original.fields)
            if field.name == "Pilot"
        ]

        if len(pilot_fields) != 1:
            raise ValueError("Expected one Pilot field")

        index = pilot_fields[0]
        current_name = original.fields[index].value

        if current_name not in ("Unknown pilot", pilot):
            raise ValueError(
                "Pilot field already has unexpected content"
            )

        if current_name != pilot:
            updated = original.copy()

            updated.set_field_at(
                index,
                name="Pilot",
                value=pilot,
                inline=original.fields[index].inline
            )

            # Update the existing embed and upload the
            # original graphical report again.
            #
            # The message ID does not change.

            updated.set_image(
                url=f"attachment://{image_path.name}"
            )

            with image_path.open("rb") as image:

                await message.edit(
                    embed=updated,
                    attachments=[
                        *message.attachments,
                        discord.File(
                            fp=image,
                            filename=image_path.name
                        )
                    ],
                    allowed_mentions=(
                        discord.AllowedMentions.none()
                    )
                )

        # Confirm the edit against Discord before recording
        # the repair as completed.

        refreshed = await channel.fetch_message(
            int(expected_id)
        )

        if len(refreshed.embeds) != 1:
            raise ValueError(
                "Updated Discord message has unexpected embeds"
            )

        refreshed_pilot = [
            field.value
            for field in refreshed.embeds[0].fields
            if field.name == "Pilot"
        ]

        if refreshed_pilot != [pilot]:
            raise ValueError(
                "Discord did not confirm the corrected pilot"
            )

        if not refreshed.embeds[0].image.url:
            raise ValueError(
                "Updated Discord embed has no image"
            )

        record["pilot_embed_repaired"] = True
        record["pilot_embed_value"] = pilot

        self._write_state(state_file, state)

        self.log.info(
            "WWII Debrief: repaired pilot on message %s",
            expected_id
        )

    @tasks.loop(seconds=3)
    async def realtime_loop(self):
        # Disabled by default. Do not enable while Windows Task Scheduler
        # is also producing recovery JSONs / PNGs.
        try:
            cfg, directory, _ = self._paths()
            if not bool(cfg.get('realtime_enabled', False)):
                return
            if not bool(cfg.get('enabled', False)):
                return
            log_text = str(cfg.get('dcs_log_path', '') or '').strip()
            if not log_text:
                raise ValueError('WWII realtime requires dcs_log_path')
            log_path = Path(log_text)
            # renderer: 'trapsheet' (v3.1, default), 'trapsheet_v30', 'trapsheet_v2' or 'classic' (v1.5 frame sheet).
            choice = str(cfg.get('renderer', 'trapsheet') or 'trapsheet').strip().lower()
            renderer = directory.parent / {'trapsheet_v2': 'render_v2_0.py',
                                           'trapsheet_v30': 'render_v3_0.py'}.get(choice, 'render_v3_1.py')
            if choice == 'classic' or not renderer.is_file():
                renderer = directory.parent / 'render_v1_4_1.py'
                # Distribution fallback: the original classic frame is an optional asset.
                if not (directory.parent / 'wwii_classic_15' / 'frame.png').is_file():
                    renderer = directory.parent / 'render_v1_4_1_candidate.py'
            if not renderer.is_file():
                raise FileNotFoundError(f'WWII renderer not found: {renderer}')
            worker = self._wwii_realtime_worker
            if (worker is None or
                    worker.log_path != log_path or
                    worker.reports_dir != directory or
                    worker.renderer != renderer):
                worker = RealtimeRecoveryProcessor(log_path, directory, renderer)
                self._wwii_realtime_worker = worker
            worker.ignore_before = self._ignore_before(cfg)
            worker.signal_timing = "last" if str(cfg.get("signal_timing", "first") or "").strip().lower() == "last" else "first"
            worker.gt_pilot_names = self._switch(cfg, "gt_pilot_names", True)
            worker.grade_wait_s = self._grade_wait(cfg)
            self._write_display_names(cfg, directory)
            self._write_sheet_settings(cfg, directory)
            created = await asyncio.to_thread(worker.poll)
            regraded, worker.regraded = list(worker.regraded), []
            if created:
                self.log.info('WWII realtime rendered tracks: %s', ', '.join(created))
                try:
                    await asyncio.to_thread(self._record_identities, directory, created)
                except Exception:
                    self.log.exception('WWII: recording pilot identities failed')
            for track_id in regraded:
                self.log.info('WWII late grade for %s: updating its post', track_id)
                try:
                    await self._update_post(track_id)
                except Exception:
                    self.log.exception('WWII: updating the post for %s failed', track_id)
            if created or regraded:
                await self._scan()
                try:
                    await self._update_board()
                except Exception:
                    self.log.exception('WWII greenie board update failed')
        except Exception:
            self.log.exception('WWII realtime ingestion failed')

    @realtime_loop.before_loop
    async def before_realtime_loop(self):
        await self.bot.wait_until_ready()

    @tasks.loop(minutes=1)
    async def delivery_loop(self):

        try:
            cfg, directory, _ = self._paths()
            now = datetime.now()
            if self._wwii_last_cleanup is None or now - self._wwii_last_cleanup > timedelta(hours=24):
                self._wwii_last_cleanup = now
                await asyncio.to_thread(self._cleanup, cfg, directory)
        except Exception:
            self.log.exception("WWII Debrief cleanup failed")

        try:
            await self._scan()

        except Exception:
            self.log.exception(
                "WWII Debrief publisher scan failed"
            )

        try:
            await self._update_board()

        except Exception:
            self.log.exception(
                "WWII greenie board update failed"
            )

    async def _update_board(self, force=False):
        """Render the greenie board and keep one Discord message up to date (edited in place)."""
        cfg, directory, state_file = self._paths()
        if not bool(cfg.get("greenie_board", True)) or not directory.is_dir():
            return None
        async with self._wwii_scan_lock:
            passes = await self._passes(directory, cfg)
            state = self._read_state(state_file) or {"reports": {}}
            board = state.get("greenie") if isinstance(state.get("greenie"), dict) else {}
            # Redraw when passes or board settings change; with a day window, also once a day.
            look = json.dumps([self._branding(cfg), self._best_days(cfg), int(cfg.get("greenie_columns", 10) or 10),
                               self._display_names(cfg), self._min_landings(cfg), self._avg_min_landings(cfg), self._avg_passes(cfg),
                               self._identity_mode(cfg),
                               datetime.now().strftime("%Y-%m-%d") if self._best_days(cfg) else ""], sort_keys=True)
            fp = greenie.fingerprint(passes) + ":" + hashlib.sha1(look.encode()).hexdigest()[:12]
            if not force and board.get("fingerprint") == fp and (
                    board.get("message_id") or not self._board_posting(cfg)):
                return None
            columns = int(cfg.get("greenie_columns", 10) or 10)
            image = directory / "greenie_board.png"
            assets = directory.parent / "wwii_trapsheet_v2"
            aliases = self._display_names(cfg)
            await asyncio.to_thread(greenie.render_board, passes, image, assets, columns, 25,
                                    "GREENIE BOARD", aliases, self._best_days(cfg), self._branding(cfg),
                                    self._min_landings(cfg), self._avg_min_landings(cfg), self._avg_passes(cfg))
            board["fingerprint"] = fp
            if self._board_posting(cfg) and passes:
                channel_id = int(cfg.get("greenie_channel_id", 0) or cfg.get("channel_id", 0) or 0)
                channel = self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)
                embed = discord.Embed(title=self._title("Greenie Board", cfg), color=self._color(cfg))
                embed.set_image(url="attachment://greenie_board.png")
                embed.set_footer(text="Updated after every graded pass | /wwii_traps for a pilot's history")
                message = None
                if board.get("message_id"):
                    try:
                        message = await channel.fetch_message(int(board["message_id"]))
                    except (discord.NotFound, discord.Forbidden, ValueError):
                        message = None
                with image.open("rb") as fh:
                    file = discord.File(fh, filename="greenie_board.png")
                    if message is not None:
                        await message.edit(embed=embed, attachments=[file])
                    else:
                        message = await channel.send(embed=embed, file=file)
                        board["message_id"] = str(message.id)
                        try:
                            await message.pin(reason="greenie board")
                        except (discord.Forbidden, discord.HTTPException):
                            pass
            state["greenie"] = board
            self._write_state(state_file, state)
            self.log.info("WWII greenie board updated (%s passes)", len(passes))
            return image

    @staticmethod
    def _board_posting(cfg):
        return bool(cfg.get("enabled", False)) and not bool(cfg.get("dry_run", True)) and bool(
            int(cfg.get("greenie_channel_id", 0) or cfg.get("channel_id", 0) or 0))

    @delivery_loop.before_loop
    async def before_delivery_loop(self):

        await self.bot.wait_until_ready()

    async def _scan(self):
        # Guard against overlapping minute-loop and realtime delivery scans.
        async with self._wwii_scan_lock:
            return await self._scan_unlocked()

    async def _scan_unlocked(self):

        cfg, directory, state_file = (
            self._paths()
        )

        if not directory.is_dir():

            self.log.warning(
                "WWII Debrief report folder "
                "does not exist: %s",
                directory
            )

            return

        images = sorted(
            p
            for p in directory.glob(
                "wwii_recovery_*_auto.png"
            )
            if (
                p.is_file()
                and REPORT_RE.fullmatch(p.name)
            )
        )

        state = self._read_state(
            state_file
        )

        # First startup:
        # Index existing reports without posting them.

        if state is None:

            state = {
                "version": 1,
                "reports": {}
            }

            for image in images:

                track_id = REPORT_RE.fullmatch(
                    image.name
                ).group(1)

                state["reports"][track_id] = {
                    "status": "baseline"
                }

            self._write_state(
                state_file,
                state
            )

            self.log.info(
                "WWII Debrief: baseline of "
                "%d existing reports created; "
                "nothing posted",
                len(images)
            )

            return

        await self._repair_previous_pilot_embed(
            cfg, directory, state_file, state
        )
        enabled = bool(
            cfg.get("enabled", False)
        )

        dry_run = bool(
            cfg.get("dry_run", True)
        )

        channel = None

        for image in images:

            track_id = REPORT_RE.fullmatch(
                image.name
            ).group(1)

            test_track_id = str(cfg.get("test_track_id", "") or "").strip()

            if test_track_id and track_id != test_track_id:
                continue
            old = state["reports"].get(
                track_id, {}
            )

            if old.get("status") in (
                "baseline",
                "sent"
            ):
                continue

            metadata_path = (
                directory
                / f"wwii_recovery_{track_id}.json"
            )

            if not metadata_path.is_file():
                continue

            with metadata_path.open(
                "r",
                encoding="utf-8-sig"
            ) as source:

                metadata = json.load(source)

            # Only completed LAND-event recordings.

            if metadata.get("result") not in ("land_event_unverified", "deck_stopped_unverified", "deck_touch_unverified", "bolter_graded", "waveoff_graded"):
                continue

            # Disabled mode: do not publish.

            if not enabled:

                state["reports"][track_id] = {
                    "status": "baseline"
                }

                self._write_state(
                    state_file,
                    state
                )

                continue

            # Dry-run mode: log without publishing.

            if dry_run:

                if old.get("status") != "dry_run":

                    self.log.info(
                        "WWII Debrief DRY RUN: "
                        "would publish %s",
                        image.name
                    )

                    state["reports"][track_id] = {
                        "status": "dry_run"
                    }

                    self._write_state(
                        state_file,
                        state
                    )

                continue

            channel_id = int(
                cfg.get("channel_id", 0) or 0
            )

            if channel_id <= 0:

                self.log.error(
                    "WWII Debrief enabled but "
                    "channel_id is not configured"
                )

                return

            if channel is None:

                channel = self.bot.get_channel(
                    channel_id
                )

                if channel is None:

                    channel = (
                        await self.bot.fetch_channel(
                            channel_id
                        )
                    )

                if (
                    not hasattr(channel, "guild")
                    or not hasattr(channel, "send")
                ):
                    raise ValueError(
                        "Destination must be "
                        "a Discord guild channel"
                    )

            log_path = Path(
                str(cfg.get("dcs_log_path", ""))
            )

            message_id = await self._deliver(
                channel,
                image,
                metadata,
                track_id,
                log_path
            )

            # Only mark delivered after Discord
            # confirms a successful send.

            state["reports"][track_id] = {
                "status": "sent",
                "message_id": str(message_id),
                "channel_id": str(channel_id),
                "sent_at_utc": (
                    datetime.now(
                        timezone.utc
                    ).isoformat()
                )
            }

            self._write_state(
                state_file,
                state
            )

            self.log.info(
                "WWII Debrief sent %s "
                "as Discord message %s",
                track_id,
                message_id
            )

    @command(
        description=(
            "Check the WWII recovery "
            "debrief publisher."
        )
    )
    @app_commands.guild_only()
    @utils.app_has_role("DCS Admin")
    async def wwii_debrief_status(
        self,
        interaction: discord.Interaction
    ):

        cfg, directory, state_file = (
            self._paths()
        )

        try:

            state = self._read_state(
                state_file
            )

            counts = {}

            for item in (
                (state or {})
                .get("reports", {})
                .values()
            ):

                status = item.get(
                    "status", "unknown"
                )

                counts[status] = (
                    counts.get(status, 0) + 1
                )

            details = ", ".join(
                f"{name}={count}"
                for name, count in sorted(
                    counts.items()
                )
            )

            details = (
                details or "no reports indexed"
            )

            await interaction.response.send_message(
                (
                    "WWII publisher: "
                    f"enabled={bool(cfg.get('enabled', False))}, "
                    f"dry_run={bool(cfg.get('dry_run', True))}, "
                    f"channel_id={cfg.get('channel_id', 0)}\n"
                    f"Report folder exists: {directory.is_dir()}\n"
                    f"{details}"
                ),
                ephemeral=True
            )

        except Exception as error:

            self.log.exception(
                "WWII Debrief status failed"
            )

            await interaction.response.send_message(
                f"WWII publisher status error: {error}",
                ephemeral=True
            )

    @command(description="Show a pilot's carrier landing history.")
    @app_commands.guild_only()
    @app_commands.describe(pilot="Pilot name as it appears on the greenie board")
    @app_commands.autocomplete(pilot=_pilot_autocomplete)
    async def wwii_traps(self, interaction: discord.Interaction, pilot: str):
        _, directory, _ = self._paths()
        try:
            cfg, _, _ = self._paths()
            passes = await self._passes(directory, cfg)
            stats = greenie.pilot_stats(passes, self._best_days(cfg), self._avg_min_landings(cfg),
                                        self._avg_passes(cfg))
            # find the pilot by any name they have flown under
            entry = next((st for st in stats.values()
                          if any(greenie.norm(p['pilot']) == greenie.norm(pilot) for p in st['passes'])), None)
            if entry is None:
                await interaction.response.send_message(
                    f"No carrier passes recorded for **{discord.utils.escape_markdown(pilot)}** yet.",
                    ephemeral=True)
                return
            summary = greenie.pilot_summary(entry, best_days=self._best_days(cfg))
            embed = discord.Embed(
                title=f"{entry['pilot']} | Carrier Landings",
                description=summary["header"],
                color=self._color(cfg),
            )
            embed.add_field(name=f"Last {len(summary['recent'])} passes",
                            value="\n".join(summary["recent"])[:1024] or "—", inline=False)
            embed.add_field(name="Most common deductions",
                            value="\n".join(summary["common"])[:1024] or "None yet. Clean passes!",
                            inline=False)
            embed.set_footer(text=f"{len(entry['passes'])} passes, {entry['graded']} graded | "
                                  "Grades: GTFreeFlyer WWII Carrier Recovery")
            await interaction.response.send_message(embed=embed)
        except Exception as error:
            self.log.exception("WWII traps command failed")
            if not interaction.response.is_done():
                await interaction.response.send_message(f"Couldn't read the landing history: {error}",
                                                        ephemeral=True)

    @command(description="Redraw and repost the WWII greenie board now.")
    @app_commands.guild_only()
    @utils.app_has_role("DCS Admin")
    async def wwii_greenieboard_refresh(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            image = await self._update_board(force=True)
            cfg, _, _ = self._paths()
            where = "posted/updated in Discord" if self._board_posting(cfg) else \
                "rendered only (publisher disabled or dry_run on)"
            await interaction.followup.send(f"Greenie board {where}: {image}", ephemeral=True)
        except Exception as error:
            self.log.exception("WWII greenie board refresh failed")
            await interaction.followup.send(f"Greenie board refresh failed: {error}", ephemeral=True)


async def setup(bot: DCSServerBot):

    await bot.add_cog(
        WWIIDebrief(bot)
    )