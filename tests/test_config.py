"""`config.json` and its loader (`scout/config.py`)."""

import json
from pathlib import Path

import pytest

from scout import config, paths


@pytest.fixture
def config_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(paths, "CONFIG", path)
    return path


PARSE = config.ParseConfig().model_dump()


def write(path, ratio):
    path.write_text(json.dumps({"parse": {**PARSE, "german_ratio": ratio}}), encoding="utf-8")


def test_example_config_loads(monkeypatch):
    monkeypatch.setattr(paths, "CONFIG", paths.EXAMPLES / "config.json")
    cfg = config.load()
    assert cfg.parse.guard_patterns
    assert cfg.output.dir == "job-postings" and cfg.server.port == paths.PORT


def test_example_config_layout():
    text = (paths.EXAMPLES / "config.json").read_text(encoding="utf-8")
    assert text == json.dumps(json.loads(text), indent=2) + "\n"


def test_example_config_is_short_and_makes_no_choice_for_the_user():
    example = json.loads((paths.EXAMPLES / "config.json").read_text(encoding="utf-8"))
    assert set(example) == {"output", "server", "filter"}  # no word lists
    assert example["filter"] == {"enabled": False, "max_german_level": None, "onsite_countries": [], "remote_accept": []}


def test_empty_config_has_every_default(config_file):
    config_file.write_text("{}", encoding="utf-8")
    cfg = config.load()
    assert cfg.parse.guard and cfg.parse.asks_for_german and cfg.parse.german_stopwords
    assert cfg.filter is None and cfg.output is None and cfg.server is None


def test_one_word_list_can_be_replaced_alone(config_file):
    config_file.write_text('{"parse": {"guard_patterns": ["mine"]}}', encoding="utf-8")
    cfg = config.load()
    assert cfg.parse.guard_patterns == ["mine"]
    assert cfg.parse.asks_for_german_patterns == config.ParseConfig().asks_for_german_patterns


def test_scout_paths_copy_loads(scout_paths):
    assert paths.CONFIG == scout_paths / "config.json"
    assert config.load().parse.guard_patterns


def test_scout_paths_points_everything_into_tmp(scout_paths):
    for name in ("ROOT", "DATA", "CLIPS", "INBOX", "DONE", "REJECTED", "PIPELINE_LOCK", "COMPANIES", "SITES", "BANNED",
                 "CONFIG", "SEARCH_PAGE", "PROGRESS", "EXTENSION", "MANIFEST", "PROTOCOL_SCHEMAS", "DIST"):
        assert getattr(paths, name).is_relative_to(scout_paths), name
    for folder in (paths.INBOX, paths.DONE, paths.REJECTED, paths.COMPANIES):
        assert folder.is_dir()
    for f in (paths.SITES, paths.BANNED, paths.CONFIG, paths.MANIFEST, paths.PIPELINE_LOCK):
        assert f.is_file()
    assert not paths.PROGRESS.exists()


def test_extra_key_fails(config_file):
    config_file.write_text(json.dumps({"parse": PARSE, "x": 1}), encoding="utf-8")
    with pytest.raises(config.ConfigError) as e:
        config.load()
    assert "x: " in str(e.value)


def test_missing_file(config_file):
    with pytest.raises(config.ConfigError) as e:
        config.load()
    assert "config.json" in str(e.value)


def test_broken_json(config_file):
    config_file.write_text('{"parse": {', encoding="utf-8")
    with pytest.raises(config.ConfigError) as e:
        config.load()
    assert "config.json" in str(e.value)


def test_read_fresh_on_every_call(config_file):
    write(config_file, 0.1)
    assert config.load().parse.german_ratio == 0.1
    write(config_file, 0.2)
    assert config.load().parse.german_ratio == 0.2


# --- output: where postings go ---------------------------------------------


def write_output(path, output):
    """A valid config with `output` set to `output` (the raw JSON value)."""
    data = {"parse": PARSE, "output": output}
    path.write_text(json.dumps(data), encoding="utf-8")


def test_no_output_section_is_companies_in_the_root(scout_paths):
    assert config.load().output is None
    assert config.output_dir() == scout_paths / "companies" == paths.COMPANIES


def test_output_dir_with_tilde_is_home_expanded(scout_paths, monkeypatch):
    home = scout_paths / "home"
    monkeypatch.setenv("HOME", str(home))
    write_output(paths.CONFIG, {"dir": "~/x"})
    assert config.output_dir() == home / "x"


def test_output_dir_trailing_slash_is_dropped(scout_paths, monkeypatch):
    monkeypatch.setenv("HOME", str(scout_paths / "home"))
    write_output(paths.CONFIG, {"dir": "~/dev-projects/job-postings/"})
    assert config.output_dir() == scout_paths / "home" / "dev-projects" / "job-postings"


def test_relative_output_dir_is_under_the_root(scout_paths):
    write_output(paths.CONFIG, {"dir": "rel"})
    assert config.output_dir() == paths.ROOT / "rel" == scout_paths / "rel"


def test_absolute_output_dir_is_used_as_is(scout_paths):
    write_output(paths.CONFIG, {"dir": str(scout_paths / "shared")})
    assert config.output_dir() == scout_paths / "shared"


def test_output_dir_is_read_fresh(scout_paths):
    write_output(paths.CONFIG, {"dir": "a"})
    assert config.output_dir() == scout_paths / "a"
    write_output(paths.CONFIG, {"dir": "b"})
    assert config.output_dir() == scout_paths / "b"


def test_output_dir_takes_a_loaded_config(scout_paths):
    write_output(paths.CONFIG, {"dir": "a"})
    cfg = config.load()
    write_output(paths.CONFIG, {"dir": "b"})
    assert config.output_dir(cfg) == scout_paths / "a"


@pytest.mark.parametrize(
    "output, problem",
    [
        ({"dir": ""}, "output.dir"),
        ({"dir": "x", "extra": 1}, "output.extra"),
        ({"dir": 5}, "output.dir"),
        ({"dir": ["x"]}, "output.dir"),
        ({}, "output.dir"),
        ("x", "output"),
    ],
)
def test_broken_output_section_is_a_config_error(scout_paths, output, problem):
    write_output(paths.CONFIG, output)
    with pytest.raises(config.ConfigError) as e:
        config.output_dir()
    assert str(e.value).startswith(f"{paths.CONFIG}: {problem}")


@pytest.fixture
def places(scout_paths, monkeypatch):
    """A home folder and a scout folder side by side under `tmp_path/u`."""
    home, root = scout_paths / "u" / "home", scout_paths / "u" / "scout"
    home.mkdir(parents=True)
    root.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(paths, "ROOT", root)
    monkeypatch.setattr(paths, "DATA", root)  # as without SCOUT_HOME
    return scout_paths / "u"


@pytest.mark.parametrize(
    "value, problem",
    [
        ("~", "is the home folder"),
        ("{u}/home/", "is the home folder"),
        (".", "is the scout folder"),
        ("{u}/scout", "is the scout folder"),
        ("..", "holds the home folder"),  # above both
        ("{u}", "holds the home folder"),
        ("/", "holds the home folder"),
        ("~/x/..", "is the home folder"),
        ("postings/..", "is the scout folder"),
        ("{u}/link-home", "is the home folder"),
        ("{u}/link-scout", "is the scout folder"),
        ("{u}/link-up", "holds the home folder"),
    ],
)
def test_output_dir_refuses_home_scout_and_above(places, value, problem):
    (places / "link-home").symlink_to(places / "home")
    (places / "link-scout").symlink_to(places / "scout")
    (places / "link-up").symlink_to(places)
    write_output(paths.CONFIG, {"dir": value.format(u=places)})
    with pytest.raises(config.ConfigError) as e:
        config.output_dir()
    assert str(e.value).startswith(f"{paths.CONFIG}: output.dir: ")
    assert problem in str(e.value)


def test_output_dir_refuses_a_folder_above_the_scout_folder_only(places, monkeypatch):
    monkeypatch.setattr(paths, "ROOT", places / "code" / "scout")
    monkeypatch.setattr(paths, "DATA", places / "code" / "scout")
    write_output(paths.CONFIG, {"dir": ".."})
    with pytest.raises(config.ConfigError) as e:
        config.output_dir()
    assert "holds the scout folder" in str(e.value)


def test_output_dir_sees_a_symlinked_home(places, monkeypatch):
    (places / "link-home").symlink_to(places / "home")
    monkeypatch.setenv("HOME", str(places / "link-home"))
    write_output(paths.CONFIG, {"dir": str(places / "home")})
    with pytest.raises(config.ConfigError):
        config.output_dir()


@pytest.mark.parametrize("value", ["~/postings", "companies", "{u}/elsewhere", "{u}/home-2"])
def test_output_dir_allows_other_folders(places, value):
    write_output(paths.CONFIG, {"dir": value.format(u=places)})
    assert config.output_dir().is_absolute()


def test_scout_paths_never_reaches_the_real_shared_folder(scout_paths):
    """The fixture's config copy has no `output` (even though there is one in the real
    config.json), and `~` is a folder in tmp_path."""
    assert "output" not in json.loads(paths.CONFIG.read_text(encoding="utf-8"))
    assert Path.home() == scout_paths / "home"
    assert config.output_dir() == scout_paths / "companies"


# -- the server's port: `server.port`, 1024 to 65535; missing: paths.PORT (8765) --

def set_server(path, server):
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["server"] = server
    path.write_text(json.dumps(cfg), encoding="utf-8")


def test_server_port_without_section_is_the_default(scout_paths):
    assert config.load().server is None
    assert config.server_port() == 8765 == paths.PORT


def test_server_port_from_config(scout_paths):
    set_server(paths.CONFIG, {"port": 9001})
    assert config.server_port() == 9001


@pytest.mark.parametrize("port", [0, 1023, 65536, "9001", 9001.5])
def test_server_port_out_of_range_or_not_a_whole_number_fails(scout_paths, port):
    set_server(paths.CONFIG, {"port": port})
    with pytest.raises(config.ConfigError) as e:
        config.server_port()
    assert str(paths.CONFIG) in e.value.message and "server.port" in e.value.message


def test_server_section_refuses_other_keys(scout_paths):
    set_server(paths.CONFIG, {"port": 9001, "host": "0.0.0.0"})  # the server listens on 127.0.0.1 only
    with pytest.raises(config.ConfigError):
        config.server_port()


def test_server_port_is_read_fresh(scout_paths):
    set_server(paths.CONFIG, {"port": 9001})
    assert config.server_port() == 9001
    set_server(paths.CONFIG, {"port": 9002})
    assert config.server_port() == 9002
