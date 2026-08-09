"""
Main entry point.

This is a fresh bot scaffold. If you already have an existing bot, do NOT
replace your bot.py with this file — instead:

    1. Copy cogs/voice_management.py, cogs/voice_announcements.py,
       cogs/voice_fun.py, cogs/voice_tts.py, the whole utils/ package, and
       the assets/sounds/ folder into your project.
    2. In your existing bot's setup (wherever you construct `commands.Bot`
       and add cogs), add:

           from config import Config
           from utils.voice_state import VoiceStateManager
           from utils.tts_manager import TTSManager
           from utils.announcement_queue import AnnouncementQueueManager
           from cogs.voice_management import VoiceManagementCog
           from cogs.voice_announcements import VoiceAnnouncementsCog
           from cogs.voice_fun import VoiceFunCog
           from cogs.voice_tts import VoiceTTSCog
           from cogs.voice_selection import VoiceSelectionCog

           config = Config.load()
           state_manager = VoiceStateManager()
           # Share one TTS/queue pair between all three announcement-playing
           # cogs so they never talk over each other in the same VC.
           shared_tts = TTSManager(voice=config.tts_voice, rate=config.tts_rate, volume=config.tts_volume, pitch=config.tts_pitch)
           shared_queues = AnnouncementQueueManager(shared_tts)
           await bot.add_cog(VoiceManagementCog(bot, config, state_manager))
           await bot.add_cog(VoiceAnnouncementsCog(bot, config, state_manager, tts_manager=shared_tts, queue_manager=shared_queues))
           await bot.add_cog(VoiceFunCog(bot, config, state_manager, tts_manager=shared_tts, queue_manager=shared_queues))
           await bot.add_cog(VoiceTTSCog(bot, config, state_manager, tts_manager=shared_tts, queue_manager=shared_queues))
           await bot.add_cog(VoiceSelectionCog(bot, config, state_manager))

    3. Make sure your bot's intents include `voice_states = True` and
       `members = True` (required for join/leave announcements and
       display names).

Everything below is a minimal, complete, standalone bot for the "start
fresh" case.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal

import discord
from discord.ext import commands
from dotenv import load_dotenv

from config import Config
from utils import embeds
from utils.help_view import build_help
from utils.logging_config import setup_logging, get_logger
from utils.voice_state import VoiceStateManager
from utils.discord_log_handler import DiscordChannelLogHandler
from utils.tts_manager import TTSManager
from utils.announcement_queue import AnnouncementQueueManager
from cogs.voice_management import VoiceManagementCog
from cogs.voice_announcements import VoiceAnnouncementsCog
from cogs.voice_fun import VoiceFunCog
from cogs.voice_tts import VoiceTTSCog
from cogs.voice_selection import VoiceSelectionCog

logger = get_logger("bot")

# Loggers whose output gets mirrored into the bot-updates channel. Deliberately
# excludes "discord"/"discord.*" (library internals) to avoid flooding the
# channel — only this project's own status lines are forwarded.
_FORWARDED_LOGGER_NAMES = ("bot", "voice", "announcements", "tts")


def build_intents() -> discord.Intents:
    intents = discord.Intents.default()
    # message_content is kept ONLY for the live chat-to-voice relay feature
    # (cogs/voice_tts.py, "/tts start"), which needs to read the content
    # of ordinary chat messages from members who've opted in. It is no
    # longer needed for command parsing — this bot is slash-only, see
    # on_message below.
    intents.message_content = True
    intents.voice_states = True      # required for voice connections + announcements
    intents.members = True           # required for reliable display names
    return intents


def build_bot(config: Config) -> commands.Bot:
    # help_command=None: the built-in default help embed doesn't match this
    # project's styling, so it's replaced below with a branded `/wisp help`.
    #
    # command_prefix is required by discord.py's commands.Bot constructor
    # but is never actually usable here: this bot is slash-command-only
    # (see on_message below, which unconditionally ignores every message
    # for command-parsing purposes). The value is an inert placeholder that
    # can never legitimately appear at the start of a real command.
    bot = commands.Bot(
        command_prefix="\0-disabled-prefix-\0", intents=build_intents(), help_command=None
    )
    bot._synced_once = False  # guards against re-syncing the command tree on every reconnect

    @bot.event
    async def on_message(message: discord.Message) -> None:
        # This bot only responds to slash ("/") commands. Overriding
        # on_message with a no-op means discord.py's default prefix-command
        # parsing (which would otherwise run here) never happens, so no
        # "!" — or any other prefix — command can ever be invoked, no
        # matter what command_prefix is set to above.
        #
        # This does NOT affect the live chat-to-voice relay: that feature
        # listens for messages independently via @commands.Cog.listener()
        # in cogs/voice_tts.py, which discord.py dispatches separately from
        # this method and is unaffected by overriding it.
        return

    @bot.event
    async def on_ready() -> None:
        logger.info("[Bot] Logged in as %s (ID: %s)", bot.user, bot.user.id if bot.user else "unknown")
        logger.info("[Bot] Connected to %d guild(s)", len(bot.guilds))

        activity = discord.Activity(type=discord.ActivityType.listening, name="/wisp help")
        await bot.change_presence(status=discord.Status.online, activity=activity)

        # Publish every hybrid command (vc, speak, fun, tts, voice, help, ...)
        # as a "/" slash command so people get Discord's built-in
        # autocomplete/recommendations while typing. Only run once per
        # process — on_ready can fire again after a reconnect, and syncing
        # is a rate-limited, guild-propagating operation that doesn't need
        # to repeat. Global syncs can take up to ~1 hour to show up on every
        # server the first time; set a SYNC_GUILD_ID env var during
        # development to sync instantly to one test server instead.
        if not bot._synced_once:
            try:
                sync_guild_id = os.getenv("SYNC_GUILD_ID")
                if sync_guild_id:
                    guild_obj = discord.Object(id=int(sync_guild_id))
                    synced = await bot.tree.sync(guild=guild_obj)
                    logger.info(
                        "[Bot] Synced %d slash command(s) to guild %s (instant)",
                        len(synced), sync_guild_id,
                    )
                else:
                    synced = await bot.tree.sync()
                    logger.info(
                        "[Bot] Synced %d slash command(s) globally (may take up to ~1h "
                        "to appear everywhere the first time)", len(synced),
                    )
                bot._synced_once = True
            except discord.HTTPException:
                logger.exception("[Bot] Failed to sync slash commands")

    @bot.event
    async def on_command_error(ctx: commands.Context, error: commands.CommandError) -> None:
        # Global fallback for errors not already handled by a cog's own
        # cog_command_error (e.g. unknown command, command not found).
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, commands.CheckFailure):
            return  # cogs already report permission errors themselves
        logger.exception("[Bot] Unhandled command error: %s", error)

    # "/wisp" — top-level bot-wide commands (interactive help panel,
    # owner-only resync). Named "wisp" (rather than "help"/"sync" as
    # standalone top-level commands, or folded into "/vc" or "/voice")
    # because those two names are already taken by per-feature command
    # groups (cogs/voice_management.py's "/vc help" and
    # cogs/voice_selection.py's "/voice help") — "/wisp" avoids colliding
    # with either.
    wisp_group = discord.app_commands.Group(
        name="wisp", description="Wisp Voice bot-wide commands (help, sync)."
    )

    @wisp_group.command(name="help", description="Show the interactive command help panel.")
    async def wisp_help(interaction: discord.Interaction) -> None:
        # Interactive panel: an embed + dropdown that lets people browse
        # each feature's full command list without a wall of text up front.
        embed, view = build_help("/")
        await interaction.response.send_message(embed=embed, view=view)
        view.message = await interaction.original_response()

    @wisp_group.command(name="sync", description="Owner-only: force an immediate slash-command resync.")
    async def wisp_sync(interaction: discord.Interaction) -> None:
        if not await bot.is_owner(interaction.user):
            await interaction.response.send_message(
                embed=embeds.error_embed("Permission denied", "This command is owner-only."),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        synced = await bot.tree.sync()
        await interaction.followup.send(embed=embeds.success_embed(
            "Synced", f"Synced **{len(synced)}** slash command(s) globally."
        ))

    bot.tree.add_command(wisp_group)

    return bot


async def main() -> None:
    # Load variables from a local .env file (if present) into the process
    # environment BEFORE anything reads os.getenv (notably Config.load()
    # right below). This is what makes "copy .env.example to .env and fill
    # it in" actually work when running locally with `python bot.py` —
    # without it, a .env file sits on disk but is never read, and
    # DISCORD_BOT_TOKEN etc. would appear unset even though the file looks
    # correct. Harmless no-op in production (e.g. Railway), which injects
    # real environment variables directly and has no .env file to find.
    load_dotenv()

    config = Config.load()
    setup_logging(config.log_level)

    bot = build_bot(config)
    state_manager = VoiceStateManager()

    # Mirror this project's own log lines into the configured bot-updates
    # channel, in addition to the console. Started via an additional
    # on_ready listener (bot.add_listener rather than @bot.event, so it
    # doesn't clobber the on_ready already defined in build_bot).
    log_handler = DiscordChannelLogHandler(bot, config.bot_updates_channel_id)
    for logger_name in _FORWARDED_LOGGER_NAMES:
        logging.getLogger(logger_name).addHandler(log_handler)

    async def _start_log_forwarding() -> None:
        log_handler.start()

    bot.add_listener(_start_log_forwarding, "on_ready")

    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    def _handle_shutdown_signal() -> None:
        logger.info("[Bot] Shutdown signal received")
        stop_event.set()

    # Graceful shutdown on SIGTERM/SIGINT (Railway sends SIGTERM on redeploy
    # / stop). Falls back silently on platforms without signal support
    # (e.g. some Windows setups) — Ctrl+C via KeyboardInterrupt still works.
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, _handle_shutdown_signal)
        except (NotImplementedError, RuntimeError):
            pass

    async def _runner() -> None:
        async with bot:
            # Cogs are added here, inside the async context manager, rather
            # than before it. VoiceManagementCog starts a background
            # tasks.loop watchdog in its __init__ whose before_loop calls
            # bot.wait_until_ready() — that call requires the bot's async
            # runtime state (set up by `async with bot:` / _async_setup_hook)
            # to already exist. Adding cogs before entering this block makes
            # that first watchdog tick raise immediately on every startup
            # ("Client has not been properly initialised..."), permanently
            # killing the watchdog task before the bot even logs in.
            # Shared between VoiceAnnouncementsCog, VoiceFunCog, and
            # VoiceTTSCog so that regular join/leave announcements, funny
            # sounds, and live chat-to-voice TTS all play through one
            # serialized per-guild queue instead of independent queues
            # fighting over the same voice client.
            shared_tts = TTSManager(
                voice=config.tts_voice,
                rate=config.tts_rate,
                volume=config.tts_volume,
                pitch=config.tts_pitch,
            )
            shared_queues = AnnouncementQueueManager(shared_tts)

            await bot.add_cog(VoiceManagementCog(bot, config, state_manager))
            await bot.add_cog(
                VoiceAnnouncementsCog(
                    bot, config, state_manager, tts_manager=shared_tts, queue_manager=shared_queues
                )
            )
            await bot.add_cog(
                VoiceFunCog(bot, config, state_manager, tts_manager=shared_tts, queue_manager=shared_queues)
            )
            await bot.add_cog(
                VoiceTTSCog(bot, config, state_manager, tts_manager=shared_tts, queue_manager=shared_queues)
            )
            await bot.add_cog(VoiceSelectionCog(bot, config, state_manager))

            try:
                await bot.start(config.bot_token)
            except discord.PrivilegedIntentsRequired as exc:
                logger.error(
                    "[Bot] Login rejected: privileged intents are not enabled for this "
                    "application. Go to https://discord.com/developers/applications -> "
                    "your app -> Bot, and turn ON 'Server Members Intent' and 'Message "
                    "Content Intent' (both are required by this bot). Original error: %s",
                    exc,
                )
                raise
            except discord.LoginFailure as exc:
                logger.error(
                    "[Bot] Login rejected: the bot token is missing or invalid. Check "
                    "the DISCORD_BOT_TOKEN environment variable in your deployment. "
                    "Original error: %s",
                    exc,
                )
                raise

    bot_task = asyncio.create_task(_runner())
    stop_task = asyncio.create_task(stop_event.wait())

    done, pending = await asyncio.wait({bot_task, stop_task}, return_when=asyncio.FIRST_COMPLETED)

    if stop_task in done:
        logger.info("[Bot] Shutting down gracefully...")
        log_handler.stop()
        await bot.close()

    for task in pending:
        task.cancel()

    if bot_task in done and bot_task.exception():
        raise bot_task.exception()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.getLogger("bot").info("[Bot] Interrupted, exiting.")
