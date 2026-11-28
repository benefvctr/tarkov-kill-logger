import imageio_ffmpeg
import pytest
from PIL import Image

from killlog.__main__ import parse_time
from killlog.testmode import run_test


@pytest.mark.parametrize("text,sec", [("0", 0), ("90", 90), ("1:30", 90), ("01:02:03", 3723), ("1h2m3s", 3723),
                                      ("45m", 2700)])
def test_parse_time(text, sec):
    assert parse_time(text) == sec


def test_run_test_prints_rows_from_a_video(tmp_path, fixtures):
    frame = Image.open(fixtures / "killlist" / "customs_3.png").convert("RGB")
    blank = Image.new("RGB", (1920, 1080), (10, 10, 10))
    clip = tmp_path / "vod.mp4"
    w = imageio_ffmpeg.write_frames(str(clip), (1920, 1080), fps=2, quality=10, macro_block_size=1)
    w.send(None)
    for img in [blank] * 2 + [frame] * 4 + [blank] * 4:
        w.send(img.tobytes())
    w.close()
    out = []
    assert run_test(str(clip), fps=2, out=out.append) == 0
    text = "\n".join(out)
    assert "Kill list on screen at 00:00:01" in text
    assert "ExtractCamper68" in text and "00:03:12" in text


def test_run_test_says_when_nothing_found(tmp_path):
    clip = tmp_path / "blank.mp4"
    w = imageio_ffmpeg.write_frames(str(clip), (320, 180), fps=2, macro_block_size=1)
    w.send(None)
    for _ in range(4):
        w.send(bytes(320 * 180 * 3))
    w.close()
    out = []
    assert run_test(str(clip), fps=2, out=out.append) == 1
    assert any("No kill list found" in m for m in out)


def test_broken_config_prints_a_message_instead_of_a_traceback(tmp_path, monkeypatch, capsys):
    import killlog.__main__ as cli

    (tmp_path / "config.toml").write_text('twitch_channel = leth1\n', encoding="utf-8")
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    assert cli.main(["--check"]) == 2
    assert "config.toml has a mistake" in capsys.readouterr().out
