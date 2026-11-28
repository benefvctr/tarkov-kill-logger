# Tarkov Kill Logger

Logs every PMC you kill in Escape from Tarkov, with links into the victim's Twitch VOD,
so you can cut a "killing streamers" video later without scrubbing hours of footage.

After each raid it reads the post-raid **kill list** ("YOUR KILL LIST") from OBS and writes
one row per PMC kill to `kills.csv` (and optionally a Google Sheet):

| column | what it is |
|---|---|
| `victim`, `level`, `faction`, `status` | as shown in the kill list (`???` when there was no dogtag) |
| `elapsed` | raid time of the kill, from the kill list |
| `channel` | the victim's Twitch channel, when it is certain (your roster, or a channel with that name that was streaming at the time) |
| `channel_guess` | a likely channel to confirm by hand (a close name among live Tarkov streams, or a channel that exists but was offline) |
| `victim_raid_start_link` | the victim's VOD, 30 s before the raid started |
| `victim_death_link` | the victim's VOD, 30 s before you killed them (their reaction follows) |
| `my_vod_link` | your own VOD at the same moment |
| `screenshot` | the saved kill-list frame in `captures\` |
| `notes` | why a link is missing (`no VOD`, `twitch lookup failed`, ...) |

`stage` is `1` on Sat Nov 28 2026 and `2` on Sun Nov 29 (your PC's date).

## What it reads, and what it never touches

- **Reads** Tarkov's own log files (to know when a raid starts and ends), OBS pictures of
  your game through OBS's built-in websocket, and public Twitch data.
- **Never touches the game.** No memory reading, no injection, no input, nothing attached to
  `EscapeFromTarkov.exe`. It opens log files like a text editor would.
- **Never changes OBS.** It only sends read-only requests (version, stream status, source list,
  one source's settings, current scene, screenshot, profile setting). The code refuses anything else
  (`killlog/obs_frames.py`, `ALLOWED_REQUESTS`).
- **No screenshots during raids.** It asks OBS for pictures only from the moment a raid ends until
  the kill list has been read (or 5 minutes), 2 per second.

## Setup (5 minutes)

1. **Download** the zip from [Releases](../../releases), right-click > Extract All, and put the
   folder somewhere short, like `C:\KillLogger`.
2. **OBS:** Tools > WebSocket Server Settings > tick **Enable WebSocket server** > Apply.
   Click **Show Connect Info** and copy the password.
3. **Double-click `run.cmd`.** The first time it installs Python (if needed) and its packages,
   then asks for the OBS password and writes it to `config.toml`. Close it after it starts.
4. **Check:** double-click `check.cmd` (same as `run.cmd --check`). Every line should say OK.
   Run it with OBS open, ideally with Tarkov running, and once more after your first raid: the
   Tarkov logs line should then count that raid.
5. **Play:** start `run.cmd` (or the "Kill Logger" desktop shortcut) before your first raid and
   leave the window open. It prints a line when a raid starts and ends, and one per PMC kill.
   If you have both the live and the tournament client installed, either start order works: the
   logger follows whichever one wrote a log last and switches within 10 s when the other one
   starts. Starting the tournament client before the logger is the cleanest.

`config.toml` has four settings: `obs_password`, `twitch_channel`, `sheet_url` (optional) and
`tarkov_folder` (only if `--check` cannot find your Tarkov logs; put the folder in single
quotes, like `tarkov_folder = 'D:\Battlestate Games\EFT'`).

### One habit after each raid

**Scroll the kill list to the bottom before you click NEXT.** Tarkov shows about 10 rows at a
time; rows you never scroll to are never on screen, so they cannot be logged. If a list was not
scrolled all the way, the window says `Kill list may be cut off`.

## Try it without going live

Point it at any recording of a kill list, a file or a Twitch VOD link:

```
run.cmd --test "https://www.twitch.tv/videos/2915230172" --start 1:27:28 --duration 40
```

It prints every kill list it finds. PMC rows are marked `*`; those are the rows the logger saves.

## Google Sheet (optional)

1. Create a Google Sheet. Extensions > Apps Script.
2. Replace the code with `sheet/Code.gs` from this folder, and save.
3. Deploy > New deployment > type **Web app**. Execute as **Me**, Who has access **Anyone**. Deploy,
   and allow access when Google asks.
4. Copy the Web app URL (it ends in `/exec`) into `config.toml` as `sheet_url`.
5. Run `run.cmd --check`: the sheet line should say OK.

Rows go to a tab named `Logger`. If the internet or Google is down, rows wait in
`sheet_queue.jsonl` and are sent later; `kills.csv` always gets them first.

## Names that are not the Twitch channel

If a player's in-game name is not their Twitch name, copy `roster.example.csv` to `roster.csv`
and add a line `nickname,channel`. The roster always wins.

## Files it writes

- `kills.csv`: the log. You can open it in Excel while the logger runs: new rows wait and go in
  within a minute of closing Excel. If Excel still has it open when you stop the logger, those
  rows go to `kills_pending_<time>.csv` next to it instead; copy them into `kills.csv`.
- `captures\`: every kill-list frame it read, with the raw text next to it, so nothing is lost
  even if a row was misread.
- `config.toml`, `roster.csv`, `sheet_queue.jsonl`: your settings and the sheet's retry queue.

## Notes

- Links land 30 seconds before the moment (`lead_seconds` in `config.toml`).
- If your OBS uses a stream delay, `--check` reports it and your own VOD links include it.
- A victim with VODs turned off gets a channel but no links (`notes`: `no VOD`).
- Windows OCR needs an English language pack (standard on English Windows); `--check` tests it
  on a sample kill list.
