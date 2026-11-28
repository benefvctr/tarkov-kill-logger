"""config.toml: four settings for most people, a few more under [advanced]."""
from __future__ import annotations

import csv
import json
import re
import shutil
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass
class Config:
    obs_password: str = ""
    twitch_channel: str = ""
    sheet_url: str = ""
    tarkov_folder: str = ""
    obs_host: str = "localhost"
    obs_port: int = 4455
    obs_source: str = ""
    sheet_tab: str = "Logger"
    lead_seconds: int = 30


class ConfigError(Exception):
    pass


_QUOTED = re.compile(r"""^(\s*[A-Za-z_]+\s*=\s*)"([^"']*\\[^"']*)"(\s*(?:#.*)?)$""")


def _repair_backslashes(text: str) -> str:
    r"""key = "D:\Games\EFT" is a TOML error; key = 'D:\Games\EFT' is what was meant."""
    out = []
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        m = _QUOTED.match(body)
        if m:
            try:
                tomllib.loads(body)
            except tomllib.TOMLDecodeError:
                line = f"{m.group(1)}'{m.group(2)}'{m.group(3)}" + line[len(body):]
        out.append(line)
    return "".join(out)


def _parse(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        fixed = _repair_backslashes(text)
        try:
            data = tomllib.loads(fixed)
        except tomllib.TOMLDecodeError:
            raise ConfigError(f"{path.name} has a mistake: {exc}. Put text values in quotes, for example "
                              f"twitch_channel = \"leth1\", and folders in single quotes, for example "
                              "tarkov_folder = 'D:\\Battlestate Games\\EFT'.") from exc
        path.write_text(fixed, encoding="utf-8")
        print(f"Fixed the backslashes in {path.name} (folders go in single quotes).")
        return data


def _toml_string(value: str) -> str:
    return json.dumps(value)     # a JSON string is a valid TOML basic string


def load(path: Path | str, default: Path | str | None = None,
         ask: Callable[[str], str] | None = None) -> Config:
    """Read config.toml. On first run copy the default and ask for the OBS password."""
    path = Path(path)
    first_run = False
    if not path.exists():
        if default is None or not Path(default).exists():
            raise FileNotFoundError(f"{path} is missing")
        shutil.copyfile(default, path)
        first_run = True
    data = _parse(path)
    flat = {k: v for k, v in data.items() if not isinstance(v, dict)}
    flat.update(data.get("advanced", {}))
    known = Config.__dataclass_fields__
    cfg = Config(**{k: v for k, v in flat.items() if k in known})
    if first_run and ask is not None and not cfg.obs_password:
        print("First run. OBS > Tools > WebSocket Server Settings: tick Enable WebSocket server,")
        print("click Show Connect Info and copy the Server Password.")
        try:
            pw = ask("Paste the OBS websocket password (leave blank if authentication is off): ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nNo password entered; set obs_password in config.toml if OBS asks for one.")
            pw = ""
        if pw:
            text = path.read_text(encoding="utf-8")
            text = re.sub(r'(?m)^obs_password\s*=\s*""', lambda m: f"obs_password = {_toml_string(pw)}", text, count=1)
            path.write_text(text, encoding="utf-8")
            cfg.obs_password = pw
    return cfg


def load_roster(path: Path | str) -> dict[str, str]:
    """roster.csv: nickname,channel. Lines starting with # are ignored."""
    path = Path(path)
    if not path.exists():
        return {}
    out: dict[str, str] = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = [r for r in csv.reader(f) if r and not r[0].lstrip().startswith("#")]
    for r in rows:
        if len(r) < 2 or r[0].strip().lower() == "nickname":
            continue
        nick, channel = r[0].strip(), r[1].strip().lower()
        channel = channel.rsplit("/", 1)[-1] if "twitch.tv/" in channel else channel
        if nick and channel:
            out[nick.lower()] = channel
    return out
