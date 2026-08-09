# Wisp Voice — Discord Voice Management Bot

A fresh Discord bot (discord.py) with an enterprise-grade voice management
system: persistent VC presence, timed/scheduled sessions, auto-reconnect,
TTS join/leave announcements, funny join/leave sound effects, and a live
chat-to-voice TTS relay — all through a single non-overlapping playback
queue per guild.

Speech defaults to a natural **American male** English voice
(`en-US-GuyNeural`), switchable per-server at any time with `/voice change`
to English (US/UK) or **Hindi (hi-IN)** / **Bangla/Bengali (bn-IN, bn-BD)**
neural voices. Devanagari, Bengali script, and Hinglish/Banglish
(romanized) text/names are all supported end-to-end regardless of which
voice is active — see [Language & voice tuning](#language--voice-tuning)
below.

All state is **in-memory only** — no database, per design for simple
Railway hosting. Timers, schedules, and live-TTS sessions reset if the
process restarts.

## Quick reference

| | |
|---|---|
| **Dependencies** | `discord.py[voice]>=2.4.0`, `PyNaCl>=1.5.0`, `edge-tts>=6.1.9`, `python-dotenv>=1.0.1` (see `requirements.txt`) |
| **`.env` setup** | Copy `.env.example` → `.env`, fill in `DISCORD_BOT_TOKEN` at minimum |
| **Install** | `pip install -r requirements.txt` |
| **Run** | `python bot.py` |
| **FFmpeg** | Required on `PATH` for voice playback — see [Setup](#setup) step 4 |
| **Discord intents** | `SERVER MEMBERS INTENT` + `MESSAGE CONTENT INTENT` (both privileged, enabled in the Dev Portal) — see below |
| **Discord permissions** | View Channel, Connect, Speak, Send Messages, Embed Links, Use Slash Commands |

Full walkthrough of each of these is in [Setup](#setup) right below.

## Project layout

```
bot.py                        # Entry point, wires everything together
config.py                     # Env-var based configuration
cogs/
  voice_management.py         # /vc ... commands, timers, scheduling, reconnect
  voice_announcements.py      # /speak ... commands, join/leave announcements
  voice_fun.py                 # /fun ... commands (incl. `list`), funny join/leave sounds
  voice_tts.py                  # /tts ... commands, live chat-to-voice relay
  voice_selection.py            # /voice ... commands, pick the TTS voice
utils/
  voice_state.py              # In-memory per-guild state model
  time_parser.py              # Duration / clock-time parsing
  tts_manager.py               # edge-tts generation + in-memory caching
  announcement_queue.py       # Per-guild sequential announcement playback
  fun_sounds.py                # Catalog of the 5 bundled funny sound effects
  voice_catalog.py             # Catalog of selectable TTS voices for /voice
  text_sanitize.py             # Name/message cleanup for speech (Unicode-safe)
  autocomplete.py              # Slash-command autocomplete (duration/voice/sound)
  permissions.py                # Role-based access control for voice commands
  help_view.py                  # The /wisp help interactive dropdown panel
  embeds.py                   # Consistent embed styling
  logging_config.py           # Central logging setup
  discord_log_handler.py       # Mirrors log lines into the bot-updates channel
assets/
  sounds/                      # The 5 bundled .mp3 funny sound effects
requirements.txt               # discord.py[voice], PyNaCl, edge-tts, python-dotenv
Procfile                      # Railway process definition
nixpacks.toml                 # Ensures ffmpeg is installed on Railway (legacy builder)
railpack.json                  # Ensures ffmpeg is installed on Railway (current builder)
.env.example
.gitignore                     # Keeps .env, __pycache__/, venvs out of git
```

## Setup

1. **Create a Discord application & bot** at
   https://discord.com/developers/applications, enable the
   **Message Content Intent** and **Server Members Intent** under
   Bot → Privileged Gateway Intents. Both are required:
   * **Server Members Intent** — needed for reliable member display
     names (join/leave announcements, `/fun`, `/tts`) and for role-based
     access checks (`utils/permissions.py`).
   * **Message Content Intent** — needed only for the live chat-to-voice
     relay (`/tts start`), which reads the text of messages from members
     who've opted in. It is *not* used for command parsing — this bot is
     entirely slash-command-based.
   If you skip this step, the bot fails to log in with a clear
   `discord.PrivilegedIntentsRequired` error explaining exactly which
   toggle to flip (see `bot.py`).
2. Invite the bot with **both** the `bot` and `applications.commands`
   scopes (the second one is required — this bot is slash-command-only,
   with autocomplete on every option). Required permissions: View Channel,
   Connect, Speak, Send Messages, Embed Links, Use Slash Commands.
3. Copy `.env.example` to `.env` and fill in `DISCORD_BOT_TOKEN` (and
   optionally `DEFAULT_VOICE_CHANNEL_ID`, `ALLOWED_ROLE_IDS`,
   `BOT_UPDATES_CHANNEL_ID` — see the intents/permissions note in step 1
   for why the privileged intents matter).
4. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
   This installs `discord.py[voice]`, `PyNaCl` (voice encryption),
   `edge-tts` (speech generation), and `python-dotenv` (loads your `.env`
   file automatically at startup — no extra step needed).

   You also need **ffmpeg** installed locally for voice playback:
   ```bash
   # Debian/Ubuntu
   sudo apt install ffmpeg
   # macOS (Homebrew)
   brew install ffmpeg
   # Windows: download from https://ffmpeg.org/download.html and add
   # the bin/ folder to your PATH
   ```
   Confirm it's on your `PATH` with `ffmpeg -version`. On Railway this is
   handled automatically by `nixpacks.toml` / `railpack.json`.
5. Run it:
   ```bash
   python bot.py
   ```
   On success you'll see `[Bot] Logged in as <name> (ID: ...)` in the
   console. If you see `DISCORD_BOT_TOKEN environment variable is
   required but was not set`, double-check your `.env` file exists in
   the same folder as `bot.py` and actually has a value on the
   `DISCORD_BOT_TOKEN=` line.

## Deploying on Railway

1. Push this project to a GitHub repo and create a new Railway project
   from it (or `railway init` + `railway up`).
2. Set the `DISCORD_BOT_TOKEN` environment variable (and any optional ones
   from `.env.example`) in Railway's Variables tab.
3. Railway will use `nixpacks.toml` to install ffmpeg and `Procfile` to run
   `python bot.py` as a worker process. No exposed HTTP port is needed.

## Slash commands, autocomplete & the help panel

This bot is **slash-command-only** — type `/` in Discord and every
command shows up with inline descriptions, and options like `duration`,
`key`, and `sound` show a **live suggestion dropdown** as you type (e.g.
typing `/vc join duration:` suggests `30m`, `1h`, `2h`, ...). This is what
handles command discovery/recommendations — no need to memorize exact
syntax. There is no `!`-prefixed (or any other prefix) text-command form;
plain chat messages are never parsed as commands.

Run `/wisp help` for an interactive panel: pick a category from the
dropdown to see that feature's full command list with examples, right in
the same message. (`/wisp help` and the owner-only `/wisp sync` are
general, bot-wide commands, kept under their own `/wisp` group since
`/vc` and `/voice` already each have their own feature-scoped `help`
subcommand.)

**First-time setup note:** slash commands need to be "synced" to Discord
once before they show up. The bot does this automatically on its first
`on_ready`. A **global** sync (the default) can take up to ~1 hour to
appear on every server the very first time — this is a Discord platform
limit, not something the bot controls. For instant testing on one server
while developing, set a `SYNC_GUILD_ID` env var to that server's ID and
restart; slash commands appear there within seconds. The bot owner can also
run `/wisp sync` at any time to force an immediate resync.


All `/vc`, `/speak`, `/voice`, `/tts`, and `/fun` commands are restricted to
members holding one of these roles (configured in `config.py`, overridable
via `ALLOWED_ROLE_IDS`):

| Role | ID |
|---|---|
| Director | 1533497768738426930 |
| Admin | 1530540710938546387 |
| Developer | 1534879889688231988 |
| Moderator | 1530540772670050427 |
| Crew | 1530541060579921920 |
| Safehouse | 1530543072054607883 |
| Booster | 1535225767712260186 |

> **Deploying to a different server?** These specific role IDs (and the
> default `BOT_UPDATES_CHANNEL_ID` below) belonged to the original server
> this bot was built for and almost certainly don't exist on yours. If you
> don't set `ALLOWED_ROLE_IDS` in `.env`, **no one but the server owner**
> will be able to use `/vc`, `/speak`, `/voice`, `/tts`, or `/fun` (the
> owner-bypass in `utils/permissions.py` is what saves you from being
> locked out). Set `ALLOWED_ROLE_IDS` to a comma-separated list of your
> own role IDs to grant access to anyone else. Similarly, if
> `BOT_UPDATES_CHANNEL_ID` doesn't point at a real channel the bot can
> see, it just logs a warning once and continues without channel
> logging — it never crashes because of this.

The server owner can always use the commands as a safety net, regardless
of roles (see `utils/permissions.py` if you want to remove that
exception).

## Voice privacy — the bot cannot hear anything

This bot only ever **sends** audio to a voice channel (TTS announcements,
funny sounds, live chat-to-voice) — it never captures or processes
incoming audio from a voice channel. Structurally, the standard
`discord.py[voice]` library used here has no capability to receive voice
audio at all; that requires a separate, unrelated extension that this
project does not install or import anywhere. There is no `Sink`,
`.listen()`, recording, or transcription code in this codebase. Nothing a
member says out loud in the voice channel is ever read, stored, or
transmitted by the bot.

## Bot status channel

All bot-related status updates — connects, session start/end, timers,
reconnects, scheduling, announcement queue events, and errors — are
mirrored into channel `1533032863556177962` in addition to the console,
via a logging handler (`utils/discord_log_handler.py`) attached to this
project's own loggers. Bursts of events within a ~1 second window are
batched into a single message to avoid flooding the channel. Override the
channel with `BOT_UPDATES_CHANNEL_ID` in your `.env`. If the bot can't
access that channel (missing permissions, wrong ID), it logs a warning to
the console and simply continues without channel updates — it never
crashes because of this.

### Voice connection — `/vc`

| Command | Description |
|---|---|
| `/vc stay` | Join and remain indefinitely; auto-reconnects on drop. |
| `/vc join duration:<duration>` | Join now, auto-leave after duration. E.g. `/vc join duration:30m`, `duration:2h`, `duration:1d`, `duration:45 minutes`. |
| `/vc after <delay> for <duration>` | Schedule a future session. E.g. `/vc after 2h for 30m`. |
| `/vc at <time> for <duration>` | Schedule at a clock time (auto-picks today/tomorrow, **interpreted in UTC** — see note below). E.g. `/vc at 8:00PM for 2h`. |
| `/vc extend <duration>` | Extend the current timer. |
| `/vc reduce <duration>` | Reduce the remaining timer. |
| `/vc cancel` | Cancel the active timer or pending schedule. |
| `/vc leave` | Disconnect immediately, disable auto-reconnect. |
| `/vc reconnect` | Force an immediate reconnect attempt. |
| `/vc status` | Show connection/session/queue status. |
| `/vc help` | Full command reference embed. |

> **Note on `/vc at`:** clock times like `8:00PM` are parsed against the
> bot process's UTC clock (`utils/time_parser.py`), not any particular
> member's local timezone — Discord doesn't tell bots what timezone a
> user is in. Convert to UTC before scheduling, or just use `/vc after
> <delay> for <duration>` if that's easier to reason about.

Supported duration formats: `30m`, `45m`, `2h`, `3 hours`, `1 day`,
`90 minutes`, `2d6h30m`, `1d 2h 30m`.

### Announcements — `/speak`

| Command | Description |
|---|---|
| `/speak toggle` | Toggle announcements on/off. |
| `/speak on` / `/speak off` | Explicitly enable/disable. |
| `/speak join` | Only announce joins. |
| `/speak leave` | Only announce leaves. |
| `/speak both` | Announce both joins and leaves. |
| `/speak test` | Play a test announcement. |
| `/speak status` | Show current settings. |
| `/speak help` | Full command reference embed. |

When enabled, the bot speaks "**{DisplayName} joined the voice
channel.**" / "**{DisplayName} left the voice channel.**" for real (non-bot,
non-self) members entering/leaving its current channel. Mute, deafen,
streaming, and camera changes never trigger an announcement.

### Funny Sounds — `/fun`

| Command | Description |
|---|---|
| `/fun list` | List the 5 available funny sounds. |
| `/fun joining-sound <name>` | Play `<name>` when someone joins. |
| `/fun leaving-sound <name>` | Play `<name>` when someone leaves. |
| `/fun both <name>` | Play `<name>` for both joins and leaves. |
| `/fun stop` | Turn funny sounds off. |
| `/fun status` | Show current setup. |
| `/fun help` | Full command reference embed. |

`<name>` can be the sound's short key (e.g. `chacha`), its number from
`/fun list` (e.g. `3`), or a loose match on its display name.

When enabled, the bot speaks the joining/leaving member's display name
via TTS, then immediately plays the configured sound clip — e.g. "**Alex**"
followed by the clip. This shares the same per-guild playback queue as
`/speak`, so if both features are enabled at once the bot plays the
regular announcement, then the name + funny sound, back-to-back rather
than talking over itself.

### Voice Selection — `/voice`

| Command | Description |
|---|---|
| `/voice status` | Show the voice currently in use for this server. |
| `/voice list` | List every selectable voice and its key. |
| `/voice change <key>` | Switch this server's voice, e.g. `/voice change hindi-male`. |
| `/voice reset` | Go back to the configured default (American male). |
| `/voice help` | Full command reference embed. |

The selected voice is used for `/speak` announcements and `/speak test`.
It defaults to `en-US-GuyNeural` (American male) and is per-guild,
in-memory only — a restart resets it back to the default. The full catalog
(`utils/voice_catalog.py`) — English (US/UK), Hindi, Bangla, Spanish, and
Arabic:

| Key | Voice ID | Description |
|---|---|---|
| `english-male` | `en-US-GuyNeural` | English (US) — Guy, Male *(default)* |
| `english-female` | `en-US-AriaNeural` | English (US) — Aria, Female |
| `english-uk-male` | `en-GB-RyanNeural` | English (UK) — Ryan, Male |
| `english-uk-female` | `en-GB-SoniaNeural` | English (UK) — Sonia, Female |
| `hindi-male` | `hi-IN-MadhurNeural` | Hindi (India) — Madhur, Male |
| `hindi-female` | `hi-IN-SwaraNeural` | Hindi (India) — Swara, Female |
| `bangla-male` | `bn-BD-PradeepNeural` | Bangla (Bangladesh) — Pradeep, Male |
| `bangla-female` | `bn-BD-NabanitaNeural` | Bangla (Bangladesh) — Nabanita, Female |
| `bangla-in-male` | `bn-IN-BashkarNeural` | Bangla (India) — Bashkar, Male |
| `bangla-in-female` | `bn-IN-TanishaaNeural` | Bangla (India) — Tanishaa, Female |
| `spanish-male` | `es-ES-AlvaroNeural` | Spanish (Spain) — Alvaro, Male |
| `spanish-female` | `es-ES-ElviraNeural` | Spanish (Spain) — Elvira, Female |
| `arabic-male` | `ar-SA-HamedNeural` | Arabic (Saudi Arabia) — Hamed, Male |
| `arabic-female` | `ar-SA-ZariyahNeural` | Arabic (Saudi Arabia) — Zariyah, Female |

(Use `/voice list` in Discord at any time for the live, always-up-to-date
version of this table — the copy above can drift if `utils/voice_catalog.py`
is edited later.)

This is separate from the live `/tts start` pool below, which always
cycles through its own Hindi/Bangla voices regardless of this setting.

### Live Chat-to-Voice — `/tts`

| Command | Description |
|---|---|
| `/tts start` | Activate live TTS for **you**, in the channel you ran it in. |
| `/tts stop` | Deactivate live TTS for you. |
| `/tts status` | Show everyone currently active and their assigned voice. |
| `/tts help` | Full command reference embed. |

Once you run `/tts start`, everything *you* type afterwards in that same
text channel is spoken in the bot's voice channel automatically — you
never have to prefix messages with a command. Only you are affected;
nobody else's messages are read unless they run `/tts start` too.

* If the bot isn't already connected to a voice channel, `/tts start`
  auto-joins whichever channel you're currently in (you need to be in one
  the first time). If the bot's already elsewhere, join that channel for
  your speech to be heard.
* Every line is spoken as **"\<name\> said, \<message\>"** so it's always
  clear who's talking.
* Your own slash commands (like `/tts stop`) never show up as chat
  messages, so they're never spoken — running `/tts stop` in that
  channel silently turns it off rather than being read aloud.
* Messages are cleaned up before speaking: mentions are read as real
  names, custom emoji are read by name, links become "a link", spoilers
  are redacted to "spoiler", and very long messages are truncated
  (`utils/text_sanitize.py`).
* **If more than one person has it active at once** (same guild or
  different ones), each gets a different voice from a small Hindi/Bangla
  pool (`cogs/voice_tts.py::VOICE_POOL`) so they're easy to tell apart —
  see the table below.
* Shares the same per-guild playback queue as `/speak`/`/fun`, so live
  lines never overlap or talk over an announcement or a funny sound.

| Voice ID | Description |
|---|---|
| `hi-IN-MadhurNeural` | Hindi (India) — Madhur, Male |
| `hi-IN-SwaraNeural` | Hindi (India) — Swara, Female |
| `bn-IN-BashkarNeural` | Bengali (India) — Bashkar, Male |
| `bn-IN-TanishaaNeural` | Bengali (India) — Tanishaa, Female |
| `bn-BD-PradeepNeural` | Bengali (Bangladesh) — Pradeep, Male |
| `bn-BD-NabanitaNeural` | Bengali (Bangladesh) — Nabanita, Female |

## Language & voice tuning

* **Default voice**: `en-US-GuyNeural` — a natural American male voice
  used for `/speak` announcements and `/fun` name callouts,
  unless a member has switched it with `/voice change` (see `/voice`
  above). It also reads Hindi/Bangla/Hinglish text intelligibly if a
  server prefers to switch to one of those voices instead.
* **Neutral tone**: rate/pitch are left at edge-tts's stock `+0%`/`+0Hz`.
  Both are plain env vars (`TTS_RATE`, `TTS_PITCH`) if you want to tune
  a slower/deeper delivery.
* **Per-server voice switching**: `/voice change <key>` (table above) lets
  anyone with bot access change the announcement voice at any time,
  no redeploy needed.
* **Live TTS voice pool**: `/tts` draws from 6 Hindi + Bangla (India &
  Bangladesh) voices (table above) so simultaneous speakers are
  distinguishable by ear; edit `VOICE_POOL` in `cogs/voice_tts.py` to
  change the set. This pool is independent of `/voice change`.
* **Script support**: names and messages in Devanagari, Bengali script,
  or romanized Hinglish/Banglish all pass through untouched —
  `utils/text_sanitize.py` filters by Unicode category (letters +
  combining marks + digits) rather than the ASCII-biased `\w` regex
  class, so Hindi/Bangla combining vowel signs (matras) are never
  stripped out.
* All of `TTS_VOICE`, `TTS_RATE`, `TTS_VOLUME`, `TTS_PITCH` are
  overridable via environment variables (see `.env.example`) if you want
  a different baked-in default voice.

## Reliability notes

- A watchdog task checks every 15 seconds that any guild which should be
  connected still is, and reconnects with capped exponential backoff if
  not — this covers disconnects, websocket failures, and being moved or
  kicked, in addition to the immediate reconnect triggered by
  `on_voice_state_update`.
- All connect/disconnect/reconnect operations for a guild are serialized
  behind a per-guild `asyncio.Lock`, and `guild.voice_client` (discord.py's
  own per-guild singleton) is always checked before connecting, so
  duplicate voice clients cannot occur.
- The announcement queue is one worker task per guild pulling from an
  `asyncio.Queue`, so announcements always play in order, never overlap,
  and a burst of joins/leaves/live-TTS messages queues up cleanly. A
  failed playback is retried once, then skipped (logged) rather than
  stalling the queue.
  `/speak`, `/fun`, and `/tts` share this same per-guild queue
  (one `AnnouncementQueueManager` instance, wired up in `bot.py`), so all
  three features can be enabled together without ever colliding.
- TTS audio is cached in-memory per unique (text, voice, rate, volume,
  pitch) combination so repeated phrases (or `/speak test`) don't re-hit
  the network, and each playback's temp file is deleted immediately after
  use.

## Extending an existing bot instead

If you actually have an existing bot and want to merge this in rather than
run it standalone, see the docstring at the top of `bot.py` — it explains
exactly which pieces to copy over and how to add the five cogs to your
existing `commands.Bot` instance without touching your current commands.
