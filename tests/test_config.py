from pathlib import Path

from killlog.config import load, load_roster

ROOT = Path(__file__).resolve().parent.parent


def test_first_run_copies_default_and_saves_password(tmp_path):
    cfg_path = tmp_path / "config.toml"
    cfg = load(cfg_path, ROOT / "config.default.toml", ask=lambda q: 'pa"ss\\word')
    assert cfg.obs_password == 'pa"ss\\word' and cfg.obs_port == 4455 and cfg.lead_seconds == 30
    again = load(cfg_path, ROOT / "config.default.toml", ask=lambda q: (_ for _ in ()).throw(AssertionError()))
    assert again.obs_password == 'pa"ss\\word'


def test_blank_password_is_allowed(tmp_path):
    cfg = load(tmp_path / "config.toml", ROOT / "config.default.toml", ask=lambda q: "")
    assert cfg.obs_password == "" and cfg.sheet_tab == "Logger"


def test_roster(tmp_path):
    p = tmp_path / "roster.csv"
    p.write_text("nickname,channel\n# comment\nVaseLineYautja,https://www.twitch.tv/Vaseline_TV\nRat-TTV,ratshooter\n,\n",
                 encoding="utf-8")
    assert load_roster(p) == {"vaselineyautja": "vaseline_tv", "rat-ttv": "ratshooter"}
    assert load_roster(tmp_path / "missing.csv") == {}


def test_first_run_without_console_input_does_not_crash(tmp_path):
    def no_input(q):
        raise EOFError

    cfg = load(tmp_path / "config.toml", ROOT / "config.default.toml", ask=no_input)
    assert cfg.obs_password == "" and (tmp_path / "config.toml").exists()


def _write(tmp_path, body):
    p = tmp_path / "config.toml"
    p.write_text(body, encoding="utf-8")
    return p


def test_windows_path_in_double_quotes_is_repaired(tmp_path):
    # obs_password holds a valid TOML escape (a\\b means a, backslash, b) and must be left alone
    p = _write(tmp_path, 'obs_password = "a\\\\b"\n' + r'tarkov_folder = "D:\Battlestate Games\EFT"  # mine' + "\n")
    cfg = load(p)
    assert cfg.tarkov_folder == r"D:\Battlestate Games\EFT" and cfg.obs_password == "a\\b"
    assert r"tarkov_folder = 'D:\Battlestate Games\EFT'  # mine" in p.read_text(encoding="utf-8")
    assert load(p).tarkov_folder == r"D:\Battlestate Games\EFT"


def test_broken_config_gives_a_friendly_error(tmp_path):
    import pytest

    from killlog.config import ConfigError

    p = _write(tmp_path, 'obs_password = ""\ntwitch_channel = leth1\n')
    with pytest.raises(ConfigError) as err:
        load(p)
    assert "config.toml" in str(err.value) and "line 2" in str(err.value)


def test_default_config_folder_is_a_single_quoted_string():
    text = (ROOT / "config.default.toml").read_text(encoding="utf-8")
    assert "tarkov_folder = ''" in text
