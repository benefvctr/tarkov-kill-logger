import base64
import io
from datetime import datetime, timedelta

import pytest
from PIL import Image

from killlog.obs_frames import ALLOWED_REQUESTS, ObsConnection, ObsFrames, ObsRequestFailed, ObsUnavailable


def _png(color, size=(1920, 1080)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


class FakeObs:
    def __init__(self, inputs=None, settings=None, colors=None, active=True, duration_ms=3_600_000,
                 delay=("false", "0")):
        self.inputs = inputs if inputs is not None else [
            {"inputName": "Webcam", "inputKind": "dshow_input"},
            {"inputName": "EFT", "inputKind": "game_capture"}]
        self.settings = settings or {"EFT": {"window": "EscapeFromTarkov:UnityWndClass:EscapeFromTarkov.exe"},
                                     "Webcam": {}}
        self.colors = colors or {}
        self.calls = []
        self.active, self.duration_ms, self.delay = active, duration_ms, delay

    def call(self, req, data=None):
        assert req in ALLOWED_REQUESTS
        self.calls.append((req, data))
        if req == "GetInputList":
            return {"inputs": self.inputs}
        if req == "GetInputSettings":
            return {"inputSettings": self.settings.get(data["inputName"], {}), "inputKind": ""}
        if req == "GetCurrentProgramScene":
            return {"currentProgramSceneName": "Gameplay", "sceneName": "Gameplay"}
        if req == "GetSourceScreenshot":
            return {"imageData": _png(self.colors.get(data["sourceName"], (90, 90, 90)))}
        if req == "GetStreamStatus":
            return {"outputActive": self.active, "outputDuration": self.duration_ms}
        if req == "GetProfileParameter":
            value = self.delay[0] if data["parameterName"] == "DelayEnable" else self.delay[1]
            return {"parameterValue": value, "defaultParameterValue": None}
        if req == "GetVersion":
            return {"obsVersion": "31.0.0", "obsWebSocketVersion": "5.5.0"}
        raise AssertionError(req)


def test_pick_source_finds_tarkov_game_capture():
    f = ObsFrames(lambda: FakeObs(), log=lambda m: None)
    assert f.pick_source("") == "EFT"


def test_pick_source_configured_wins():
    obs = FakeObs(inputs=[{"inputName": "My Game", "inputKind": "game_capture"},
                          {"inputName": "EFT", "inputKind": "game_capture"}])
    assert ObsFrames(lambda: obs, log=lambda m: None).pick_source("My Game") == "My Game"


def test_pick_source_falls_back_to_program_scene():
    obs = FakeObs(inputs=[{"inputName": "Webcam", "inputKind": "dshow_input"}])
    f = ObsFrames(lambda: obs, log=lambda m: None)
    assert f.pick_source("") == ObsFrames.PROGRAM
    img = f.grab(1920)
    assert obs.calls[-1][1]["sourceName"] == "Gameplay" and img.size == (1920, 1080)


def test_grab_asks_for_width_only():
    obs = FakeObs()
    f = ObsFrames(lambda: obs, log=lambda m: None)
    f.grab(640)
    data = obs.calls[-1][1]
    assert data["imageWidth"] == 640 and "imageHeight" not in data and data["imageFormat"] == "png"


def test_black_frames_switch_to_program_scene():
    msgs = []
    obs = FakeObs(colors={"EFT": (0, 0, 0)})
    f = ObsFrames(lambda: obs, log=msgs.append)
    for _ in range(5):                        # a short fade to black after a raid is normal
        f.grab(1920)
    assert f.source == "EFT"
    for _ in range(ObsFrames.BLACK_LIMIT - 5):
        f.grab(1920)
    assert f.source == ObsFrames.PROGRAM
    assert any("black" in m and "program scene" in m for m in msgs)
    f.grab(1920)
    assert obs.calls[-1][1]["sourceName"] == "Gameplay"


def test_unreachable_obs_raises_and_retries_later():
    tries = []

    def connect():
        tries.append(1)
        raise ConnectionRefusedError("no OBS")

    f = ObsFrames(connect, log=lambda m: None)
    with pytest.raises(ObsUnavailable):
        f.grab(1920)
    with pytest.raises(ObsUnavailable):
        f.grab(1920)
    assert len(tries) == 2


def test_stream_info_reads_delay():
    now = datetime(2026, 11, 28, 12, 0).astimezone()
    f = ObsFrames(lambda: FakeObs(duration_ms=600_000, delay=("true", "20")), log=lambda m: None)
    info = f.stream_info(now)
    assert info.active and info.delay_s == 20 and info.started_at == now - timedelta(minutes=10)


def test_connection_refuses_requests_outside_the_allowlist():
    class Req:
        def send(self, *a, **k):
            raise AssertionError("must not be sent")

    conn = ObsConnection(Req())
    for bad in ("SetCurrentProgramScene", "StartStream", "SetInputSettings", "StopRecord"):
        with pytest.raises(PermissionError):
            conn.call(bad)
    assert ALLOWED_REQUESTS == {"GetVersion", "GetStreamStatus", "GetInputList", "GetInputSettings",
                                "GetCurrentProgramScene", "GetSourceScreenshot", "GetProfileParameter"}


class FailingObs(FakeObs):
    """GetSourceScreenshot on a source in `fail` errors the way OBS does for a 0x0 source."""

    def __init__(self, fail=(), **kw):
        super().__init__(**kw)
        self.fail = set(fail)

    def call(self, req, data=None):
        if req == "GetSourceScreenshot" and data["sourceName"] in self.fail:
            self.calls.append((req, data))
            raise ObsRequestFailed("GetSourceScreenshot returned code 702 (Failed to render)")
        return super().call(req, data)


TWO_EFT = dict(inputs=[{"inputName": "EFT old", "inputKind": "game_capture"},
                       {"inputName": "EFT", "inputKind": "game_capture"}],
               settings={"EFT old": {"window": "EscapeFromTarkov.exe"}, "EFT": {"window": "EscapeFromTarkov.exe"}})


def test_source_request_error_keeps_the_connection():
    connects = []
    obs = FailingObs(fail={"EFT"})

    def connect():
        connects.append(1)
        return obs

    f = ObsFrames(connect, source="EFT", log=lambda m: None)
    for _ in range(2):
        with pytest.raises(ObsRequestFailed):
            f.grab(1920)
    assert len(connects) == 1


def test_failing_source_switches_to_program_scene():
    msgs = []
    f = ObsFrames(lambda: FailingObs(fail={"EFT"}), source="EFT", log=msgs.append)
    for _ in range(ObsFrames.FAIL_LIMIT):
        with pytest.raises(ObsRequestFailed):
            f.grab(1920)
    assert f.source == ObsFrames.PROGRAM
    assert f.grab(1920).size == (1920, 1080)
    assert any("program scene" in m for m in msgs)


def test_pick_source_skips_a_capture_that_cannot_give_a_picture():
    obs = FailingObs(fail={"EFT old"}, **TWO_EFT)
    assert ObsFrames(lambda: obs, log=lambda m: None).pick_source("") == "EFT"
    assert all(d["imageWidth"] == 64 for r, d in obs.calls if r == "GetSourceScreenshot")


def test_pick_source_prefers_a_capture_that_is_not_black():
    obs = FakeObs(colors={"EFT old": (0, 0, 0)}, **TWO_EFT)
    assert ObsFrames(lambda: obs, log=lambda m: None).pick_source("") == "EFT"
    all_black = FakeObs(colors={"EFT old": (0, 0, 0), "EFT": (0, 0, 0)}, **TWO_EFT)
    assert ObsFrames(lambda: all_black, log=lambda m: None).pick_source("") == "EFT old"


def test_connection_turns_obs_request_errors_into_request_failed():
    from obsws_python.error import OBSSDKRequestError

    class Req:
        def send(self, *a, **k):
            raise OBSSDKRequestError("GetSourceScreenshot", 702, "Failed to render")

    with pytest.raises(ObsRequestFailed, match="702"):
        ObsConnection(Req()).call("GetSourceScreenshot", {})


def test_program_scene_retries_a_capture_that_had_no_picture():
    obs = FailingObs(fail={"EFT"})            # Tarkov not running yet: its capture is 0x0
    f = ObsFrames(lambda: obs, log=lambda m: None)
    f.grab(640)
    assert f.source == ObsFrames.PROGRAM and f.tarkov_inputs == ["EFT"]
    obs.fail.clear()                          # Tarkov started
    for _ in range(ObsFrames.REPICK_GRABS):
        f.grab(640)
    assert f.source == "EFT"
