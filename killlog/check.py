"""--check: confirm everything works before going live."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from PIL import Image, ImageStat

from .config import Config


def run_check(cfg: Config, root: Path, out: Callable[[str], None] = print) -> int:
    from .killlist import read_frame
    from .obs_frames import ObsConnection, ObsFrames, ObsUnavailable
    from .ocr import OcrUnavailable, WindowsOcr
    from .output import SheetError, ping
    from .tarkovlog import LogTailer, RaidEnded, RaidStarted, find_logs_root
    from .twitch import Gql, TwitchError

    failures: list[str] = []

    def ok(msg: str) -> None:
        out(f"  OK    {msg}")

    def warn(msg: str) -> None:
        out(f"  NOTE  {msg}")

    def bad(msg: str) -> None:
        out(f"  FAIL  {msg}")
        failures.append(msg)

    out("Checking the kill logger setup.\n")

    out("Windows OCR")
    try:
        ocr = WindowsOcr()
    except OcrUnavailable as exc:
        bad(f"Windows OCR is not available: {exc}")
    else:
        sample = root / "tests" / "fixtures" / "killlist" / "customs_3.png"
        if sample.exists():
            frame = read_frame(Image.open(sample).convert("RGB"), ocr)
            names = [r.name for r in frame.rows] if frame else []
            if "ExtractCamper68" in names:
                ok(f"reads a sample kill list ({len(names)} rows)")
            else:
                bad("Windows OCR could not read the sample kill list. Is English installed under "
                    "Settings > Time and language > Language and region?")
        else:
            ok("ready")

    out("\nTarkov logs")
    logs = find_logs_root(cfg.tarkov_folder)
    if logs is None:
        bad("Tarkov logs not found. Set tarkov_folder in config.toml to the folder that has "
            "EscapeFromTarkov.exe in it, then run --check again.")
    else:
        tailer = LogTailer(logs)
        events = tailer.poll()
        ok(f"newest log: {tailer.current_file}")
        starts = [e for e in events if isinstance(e, RaidStarted)]
        ends = [e for e in events if isinstance(e, RaidEnded)]
        if starts:
            ok(f"it shows {len(starts)} raid start(s) and {len(ends)} raid end(s); "
               f"last raid started {starts[-1].at:%a %b %d %H:%M}")
        else:
            warn("no raids in the newest log yet. That is normal before your first raid; after one raid, "
                 "run --check again and this line should count it.")

    out("\nOBS")
    frames = ObsFrames(lambda: ObsConnection.connect(cfg.obs_host, cfg.obs_port, cfg.obs_password),
                       source=cfg.obs_source, log=lambda m: None)
    try:
        ok(f"connected to {frames.version()}")
        src = frames.pick_source(cfg.obs_source)
        if src == ObsFrames.PROGRAM:
            warn("no Tarkov game capture found, so the tool reads the program scene. That works if the "
                 "kill list is visible on stream; to read the game directly, start Tarkov and run --check "
                 "again, or set obs_source in config.toml.")
        else:
            ok(f"reading frames from source '{src}'")
        img = frames.grab(1920)
        if ImageStat.Stat(img.convert("L").resize((64, 36))).mean[0] < ObsFrames.BLACK_MEAN:
            warn(f"that source is black right now ({img.width}x{img.height}). Normal if Tarkov is not running.")
        else:
            ok(f"got a {img.width}x{img.height} picture from it")
        info = frames.stream_info()
        if info.delay_s:
            ok(f"stream delay of {info.delay_s} s is added to your own VOD links")
    except ObsUnavailable as exc:
        bad(f"{exc}. In OBS: Tools > WebSocket Server Settings > tick Enable WebSocket server, "
            "then copy the password (Show Connect Info) into config.toml as obs_password.")

    out("\nTwitch")
    if not cfg.twitch_channel:
        warn("twitch_channel is blank in config.toml, so there will be no links into your own VOD")
    else:
        try:
            me = Gql().user(cfg.twitch_channel)
        except TwitchError as exc:
            bad(f"Twitch lookup failed ({exc}). Check the internet connection.")
        else:
            if me is None:
                bad(f"Twitch channel '{cfg.twitch_channel}' not found. Fix twitch_channel in config.toml.")
            else:
                ok(f"lookups work ({me.display_name}: {len(me.videos)} recent VODs)")
                if not me.videos:
                    warn("no saved VODs. Turn on Store past broadcasts (Twitch Creator Dashboard > Settings > "
                         "Stream) so links into your own VOD work.")

    out("\nOutput")
    try:
        with open(root / "kills.csv", "a", encoding="utf-8"):
            pass
        ok(f"kills.csv can be written ({root / 'kills.csv'})")
    except OSError as exc:
        bad(f"kills.csv cannot be written ({exc}). Close it in Excel or move the folder.")
    if cfg.sheet_url:
        try:
            reply = ping(cfg.sheet_url)
            if reply.get("ok"):
                ok(f"Google Sheet script answers (sheet '{reply.get('sheet', '?')}')")
            else:
                bad(f"Google Sheet script answered {reply}")
        except (SheetError, OSError) as exc:
            bad(f"Google Sheet URL does not work: {exc}")
    else:
        ok("no Google Sheet set; kills go to kills.csv only")

    out("")
    if failures:
        out(f"{len(failures)} problem(s) to fix before going live (FAIL lines above).")
        return 1
    out("All set. Start the logger with run.cmd before your first raid and leave the window open.")
    return 0


def check_ocr() -> int:
    """For setup.ps1: 0 ready, 2 path too long, 3 no OCR language, 1 other."""
    from .ocr import OcrUnavailable, WindowsOcr
    try:
        WindowsOcr()
    except OcrUnavailable as exc:
        print(exc)
        return {"path_too_long": 2, "no_language": 3}.get(exc.reason, 1)
    except Exception as exc:
        print(exc)
        return 1
    return 0
