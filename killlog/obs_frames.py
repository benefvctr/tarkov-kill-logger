"""Read-only access to OBS through its built-in websocket (OBS 28+).

The tool only ever sends the requests in ALLOWED_REQUESTS. None of them change
a scene, a source, a setting or the stream; ObsConnection refuses anything else.
"""
from __future__ import annotations

import base64
import io
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable

from PIL import Image, ImageStat

ALLOWED_REQUESTS = frozenset({"GetVersion", "GetStreamStatus", "GetInputList", "GetInputSettings",
                              "GetCurrentProgramScene", "GetSourceScreenshot", "GetProfileParameter"})


class ObsUnavailable(Exception):
    pass


class ObsRequestFailed(Exception):
    """OBS answered, but refused one request (e.g. a screenshot of a source that is not showing)."""


@dataclass(frozen=True)
class StreamInfo:
    active: bool
    started_at: datetime | None
    delay_s: int


class ObsConnection:
    """The only path to OBS: read-only requests on the allowlist."""

    def __init__(self, req_client) -> None:
        self._req = req_client

    @classmethod
    def connect(cls, host: str, port: int, password: str, timeout: float = 5) -> "ObsConnection":
        import obsws_python

        # obsws-python logs connection details (password included) and tracebacks; keep it quiet.
        logging.getLogger("obsws_python").setLevel(logging.CRITICAL + 1)
        return cls(obsws_python.ReqClient(host=host, port=int(port), password=password, timeout=timeout))

    def call(self, request: str, data: dict | None = None) -> dict:
        if request not in ALLOWED_REQUESTS:
            raise PermissionError(f"{request} is not one of the read-only OBS requests this tool may send")
        try:
            return self._req.send(request, data, raw=True) or {}
        except Exception as exc:
            if type(exc).__name__ == "OBSSDKRequestError":     # OBS answered with an error code
                raise ObsRequestFailed(str(exc)) from exc
            raise

    def close(self) -> None:
        try:
            self._req.base_client.ws.close()
        except Exception:
            pass


def _decode(data_uri: str) -> Image.Image:
    b64 = data_uri.split(",", 1)[1] if "," in data_uri else data_uri
    return Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")


def _is_black(img: Image.Image) -> bool:
    return ImageStat.Stat(img.convert("L").resize((64, 36))).mean[0] < ObsFrames.BLACK_MEAN


class ObsFrames:
    PROGRAM = "<program scene>"
    BLACK_MEAN = 4
    BLACK_LIMIT = 20          # consecutive black grabs (10 s at 2/s) before giving up on the game source
    FAIL_LIMIT = 3            # consecutive refused screenshots before giving up on the game source
    REPICK_GRABS = 60         # on the program scene because no capture had a picture: look again this often

    def __init__(self, connect: Callable[[], object], source: str = "", log: Callable[[str], None] = print) -> None:
        self._connect = connect
        self._client = None
        self.configured = source
        self.source: str | None = None
        self._black = 0
        self._failed = 0
        self._no_picture = False   # on the program scene only because no Tarkov capture had a picture
        self._since_pick = 0
        self.tarkov_inputs: list[str] = []
        self.log = log

    def _call(self, request: str, data: dict | None = None) -> dict:
        if self._client is None:
            try:
                self._client = self._connect()
            except Exception as exc:
                raise ObsUnavailable(f"OBS is not reachable ({exc or type(exc).__name__})") from exc
        try:
            return self._client.call(request, data) or {}
        except (PermissionError, ObsRequestFailed):
            raise
        except Exception as exc:
            client, self._client, self.source = self._client, None, None
            if hasattr(client, "close"):
                client.close()
            raise ObsUnavailable(f"OBS stopped answering ({exc or type(exc).__name__})") from exc

    def version(self) -> str:
        v = self._call("GetVersion")
        return f"OBS {v.get('obsVersion', '?')}, websocket {v.get('obsWebSocketVersion', '?')}"

    def _shot(self, name: str, width: int) -> Image.Image:
        d = self._call("GetSourceScreenshot", {"sourceName": name, "imageFormat": "png",
                                               "imageWidth": int(width), "imageCompressionQuality": -1})
        try:
            return _decode(d.get("imageData", ""))
        except Exception as exc:
            raise ObsRequestFailed(f"OBS sent a picture of '{name}' that could not be read") from exc

    def pick_source(self, configured: str = "") -> str:
        """The configured source, else a Tarkov capture that gives a picture, else the program scene."""
        self._no_picture = False
        if configured:
            return configured
        inputs = self._call("GetInputList").get("inputs", [])
        found: list[str] = []
        for kind in ("game_capture", "window_capture"):
            for inp in inputs:
                if inp.get("inputKind") != kind:
                    continue
                name = inp.get("inputName", "")
                settings = self._call("GetInputSettings", {"inputName": name}).get("inputSettings", {})
                if "escapefromtarkov" in json.dumps(settings).lower():
                    found.append(name)
        self.tarkov_inputs = found
        black: str | None = None
        for name in found:                      # a capture in an unused scene is 0x0 and refuses screenshots
            try:
                img = self._shot(name, 64)
            except ObsRequestFailed:
                continue
            if not _is_black(img):
                return name
            black = black or name
        if black:
            return black
        self._no_picture = bool(found)
        return self.PROGRAM

    def _program_scene(self) -> str:
        d = self._call("GetCurrentProgramScene")
        return d.get("currentProgramSceneName") or d.get("sceneName") or ""

    def _use(self, source: str) -> None:
        if source != self.source:
            where = "the program scene (no Tarkov game capture with a picture)" if source == self.PROGRAM                 else f"OBS source '{source}'"
            self.log(f"Reading frames from {where}.")
        self.source, self._black, self._failed, self._since_pick = source, 0, 0, 0

    def grab(self, width: int) -> Image.Image:
        if self.source is None:
            self._use(self.pick_source(self.configured))
        elif self.source == self.PROGRAM and self._no_picture and self._since_pick >= self.REPICK_GRABS:
            self._use(self.pick_source(self.configured))
        self._since_pick += 1
        name = self._program_scene() if self.source == self.PROGRAM else self.source
        try:
            img = self._shot(name, width)
        except ObsRequestFailed:
            if self.source != self.PROGRAM:
                self._failed += 1
                if self._failed >= self.FAIL_LIMIT:
                    self.log(f"OBS gives no picture of source '{self.source}'; using the program scene instead.")
                    self._use(self.PROGRAM)
                    self._no_picture = not self.configured
            raise
        self._failed = 0
        if self.source != self.PROGRAM and _is_black(img):
            self._black += 1
            if self._black >= self.BLACK_LIMIT:
                self.log(f"OBS source '{self.source}' keeps giving black frames; "
                         f"using the program scene instead.")
                self._use(self.PROGRAM)
        else:
            self._black = 0
        return img

    def stream_info(self, now: datetime | None = None) -> StreamInfo:
        now = now or datetime.now().astimezone()
        s = self._call("GetStreamStatus")
        active = bool(s.get("outputActive"))
        started = now - timedelta(milliseconds=int(s.get("outputDuration") or 0)) if active else None
        delay = 0
        try:
            on = self._call("GetProfileParameter", {"parameterCategory": "Output", "parameterName": "DelayEnable"})
            if str(on.get("parameterValue", "")).lower() == "true":
                sec = self._call("GetProfileParameter", {"parameterCategory": "Output", "parameterName": "DelaySec"})
                delay = int(float(sec.get("parameterValue") or 0))
        except (ValueError, TypeError, ObsRequestFailed):
            delay = 0
        return StreamInfo(active, started, delay)
