import base64
import io

from PIL import Image

from killlog.check import check_obs
from killlog.obs_frames import ObsFrames, ObsRequestFailed


def _png(color):
    buf = io.BytesIO()
    Image.new("RGB", (64, 36), color).save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


class Obs:
    def __init__(self, fail=()):
        self.fail = set(fail)

    def call(self, req, data=None):
        if req == "GetVersion":
            return {"obsVersion": "31.0.0", "obsWebSocketVersion": "5.5.0"}
        if req == "GetInputList":
            return {"inputs": [{"inputName": "EFT", "inputKind": "game_capture"}]}
        if req == "GetInputSettings":
            return {"inputSettings": {"window": "EscapeFromTarkov.exe"}}
        if req == "GetCurrentProgramScene":
            return {"currentProgramSceneName": "Gameplay"}
        if req == "GetSourceScreenshot":
            if data["sourceName"] in self.fail:
                raise ObsRequestFailed("GetSourceScreenshot returned code 702")
            return {"imageData": _png((90, 90, 90))}
        if req == "GetStreamStatus":
            return {"outputActive": False, "outputDuration": 0}
        if req == "GetProfileParameter":
            return {"parameterValue": "false"}
        raise AssertionError(req)


def _run(obs, source=""):
    said = []
    check_obs(ObsFrames(lambda: obs, source=source, log=lambda m: None), source,
              ok=lambda m: said.append(("ok", m)), warn=lambda m: said.append(("warn", m)),
              bad=lambda m: said.append(("bad", m)))
    return said


def test_check_says_the_capture_has_no_picture_until_tarkov_runs():
    said = _run(Obs(fail={"EFT"}))
    assert not [m for lvl, m in said if lvl == "bad"]
    assert any(lvl == "warn" and "'EFT'" in m and "Tarkov" in m for lvl, m in said)


def test_check_flags_a_configured_source_obs_refuses():
    said = _run(Obs(fail={"Gameplay Cam"}), source="Gameplay Cam")
    assert any(lvl == "bad" and "obs_source" in m for lvl, m in said)


def test_check_happy_path():
    said = _run(Obs())
    assert [lvl for lvl, m in said] == ["ok", "ok", "ok"]
