from vmt import config as config_mod
from vmt.config import load_config


def test_locale_defaults_to_us_english(tmp_path, monkeypatch):
    monkeypatch.setattr(config_mod, "CONFIG_PATH", tmp_path / "absent.toml")
    monkeypatch.delenv("VMT_LOCALE", raising=False)
    assert load_config(tmp_path).locale == "en-US"


def test_locale_from_config_file_and_env(tmp_path, monkeypatch):
    cfg = tmp_path / "config.toml"
    cfg.write_text('locale = "de-DE"\n')
    monkeypatch.setattr(config_mod, "CONFIG_PATH", cfg)
    monkeypatch.delenv("VMT_LOCALE", raising=False)
    assert load_config(tmp_path).locale == "de-DE"
    monkeypatch.setenv("VMT_LOCALE", "es-US")
    assert load_config(tmp_path).locale == "es-US"


def test_logs_and_bin_live_under_the_data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config_mod, "CONFIG_PATH", tmp_path / "absent.toml")
    monkeypatch.setenv("VMT_DATA_DIR", str(tmp_path / "d"))
    cfg = load_config(tmp_path)
    assert cfg.logs_dir == tmp_path / "d" / "logs"
    assert cfg.bin_dir == tmp_path / "d" / "bin"
