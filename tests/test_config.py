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
