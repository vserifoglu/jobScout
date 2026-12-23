"""Load `config.json`: the settings. Everything is optional: what is missing has a default, and the
word lists come from `scout/defaults.py`.

`load()` reads the file fresh on every call, so an edit applies without a restart.
`output_dir()` is the folder postings are written into (`output.dir`).
"""

import os
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, PrivateAttr, ValidationError, field_validator

from scout import defaults, paths
from scout.protocol import Strict


class ConfigError(Exception):
    """`config.json` is missing or invalid; the message names the file and the first problem."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _compile(pattern: str) -> re.Pattern:
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error as e:
        raise ValueError(f"invalid regex {pattern!r}: {e}") from None


class ParseConfig(Strict):
    """Word lists for the flags. Patterns are Python regexes, matched case-insensitively.

    The regexes are compiled when the config loads, so a broken one fails there, named in the error.
    """

    guard_patterns: list[str] = defaults.GUARD_PATTERNS
    hidden_characters: str = defaults.HIDDEN_CHARACTERS
    german_stopwords: list[str] = defaults.GERMAN_STOPWORDS
    german_ratio: Annotated[float, Field(gt=0, le=1)] = defaults.GERMAN_RATIO
    asks_for_german_patterns: list[str] = defaults.ASKS_FOR_GERMAN_PATTERNS

    _guard: list[re.Pattern] = PrivateAttr(default_factory=list)
    _hidden: re.Pattern | None = PrivateAttr(default=None)
    _asks_for_german: list[re.Pattern] = PrivateAttr(default_factory=list)

    @field_validator("guard_patterns", "asks_for_german_patterns")
    @classmethod
    def _patterns_compile(cls, patterns: list[str]) -> list[str]:
        for pattern in patterns:
            _compile(pattern)
        return patterns

    @field_validator("hidden_characters")
    @classmethod
    def _hidden_compiles(cls, pattern: str) -> str:
        _compile(pattern)
        return pattern

    def model_post_init(self, context) -> None:
        self._guard = [_compile(p) for p in self.guard_patterns]
        self._hidden = _compile(self.hidden_characters)
        self._asks_for_german = [_compile(p) for p in self.asks_for_german_patterns]

    @property
    def guard(self) -> list[re.Pattern]:
        return self._guard

    @property
    def hidden(self) -> re.Pattern:
        return self._hidden

    @property
    def asks_for_german(self) -> list[re.Pattern]:
        return self._asks_for_german


class OutputConfig(Strict):
    """Where postings go: the shared folder. Another program may move ready files out of it.

    `dir`: `~` is expanded; a relative path is relative to the data folder (`paths.DATA`).
    """

    dir: Annotated[str, Field(min_length=1)]


GERMAN_LEVELS = ("none", "A", "B1", "B2", "C1", "C2")  # A = A1 or A2; low to high


class ModelConfig(Strict):
    """The model pass of the filter (`scout/llm.py`)."""

    name: Annotated[str, Field(min_length=1)] = "claude-haiku-5-5"
    env_file: Annotated[str, Field(min_length=1)] = "~/.config/scout/claude.env"  # file holding CLAUDE_CODE_OAUTH_TOKEN; `~` is expanded
    timeout_seconds: Annotated[int, Field(ge=5, le=300)] = 60
    max_chars: Annotated[int, Field(ge=1000, le=50000)] = 12000  # description characters sent
    max_budget_usd: Annotated[float, Field(gt=0, le=1)] = 0.05  # per call
    on_error: Literal["keep", "reject"] = "keep"  # model failed or answered nonsense


class FilterConfig(Strict):
    """What counts as eligible for the user. A missing section turns the filter off, and a rule that
    isn't set (`null` or an empty list) checks nothing."""

    enabled: bool = False
    max_german_level: Literal["none", "A", "B1", "B2", "C1", "C2"] | None = None  # more than this is rejected
    german_required_no_level: Literal["keep", "reject"] = "keep"  # "German required", no level to compare
    optional_words: list[str] = defaults.OPTIONAL_WORDS  # regexes: "a plus", "von Vorteil": German named but not required
    fluent_words: list[str] = defaults.FLUENT_WORDS  # regexes for "fluent German" wording without a level: counted as C1
    onsite_countries: list[str] = []  # ISO codes: on-site or hybrid work must be in one of them
    remote_accept: list[Literal["germany", "eu"]] = []  # remote is fine when limited to one of these
    on_unclear: Literal["keep", "reject"] = "keep"  # the posting doesn't say
    model: ModelConfig = ModelConfig()

    _optional: list[re.Pattern] = PrivateAttr(default_factory=list)
    _fluent: list[re.Pattern] = PrivateAttr(default_factory=list)

    @field_validator("optional_words", "fluent_words")
    @classmethod
    def _optional_compile(cls, patterns: list[str]) -> list[str]:
        for pattern in patterns:
            _compile(pattern)
        return patterns

    @field_validator("onsite_countries")
    @classmethod
    def _codes(cls, codes: list[str]) -> list[str]:
        for code in codes:
            if not re.fullmatch(r"[A-Z]{2}", code):
                raise ValueError(f"{code!r} is not a two-letter country code in capitals")
        return codes

    def model_post_init(self, context) -> None:
        self._optional = [_compile(p) for p in self.optional_words]
        self._fluent = [_compile(p) for p in self.fluent_words]

    @property
    def optional(self) -> list[re.Pattern]:
        return self._optional

    @property
    def fluent(self) -> list[re.Pattern]:
        return self._fluent


class ServerConfig(Strict):
    """Where the local server listens: `scout serve`, `scout status`, `make check-live`. `port` is read at start."""

    port: Annotated[int, Field(ge=1024, le=65535)]


class Config(Strict):
    parse: ParseConfig = ParseConfig()
    output: OutputConfig | None = None  # missing: `companies/` in the scout folder
    filter: FilterConfig | None = None  # missing: no filter
    server: ServerConfig | None = None  # missing: `paths.PORT` (8765)


def load() -> Config:
    path = paths.CONFIG
    try:
        raw = path.read_bytes()
    except OSError as e:
        raise ConfigError(f"{path}: can't read it ({e.strerror or e})") from e
    try:
        return Config.model_validate_json(raw)
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "(top level)"
        raise ConfigError(f"{path}: {where}: {first['msg']}") from e


def server_port() -> int:
    """The port the server listens on: `server.port` in `config.json`, else `paths.PORT`.

    Raises `ConfigError` for a broken config; callers that must still run (`scout serve`, `scout status`) catch it.
    """
    cfg = load()
    return cfg.server.port if cfg.server is not None else paths.PORT


def output_dir(cfg: Config | None = None) -> Path:
    """The folder postings are written into, resolved. `cfg` is loaded fresh if not given.

    No `output` section: `paths.COMPANIES`. Otherwise `output.dir`, `~` expanded, a relative
    path resolved against `paths.DATA`. Raises `ConfigError` for a broken config, and for a
    folder that is, or holds, the home, scout or data folder: pruning removes empty folders
    in the output folder.
    """
    if cfg is None:
        cfg = load()
    if cfg.output is None:
        return _guarded(paths.COMPANIES)
    try:
        folder = Path(cfg.output.dir).expanduser()
    except RuntimeError as e:  # `~` with no home directory to expand it to
        raise ConfigError(f"{paths.CONFIG}: output.dir: can't expand {cfg.output.dir!r} ({e})") from e
    if not folder.is_absolute():
        folder = paths.DATA / folder
    return _guarded(Path(os.path.normpath(folder)))


def _guarded(folder: Path) -> Path:
    """`folder`, unless it is, or lies above, the home, scout or data folder (symlinks followed)."""
    real = Path(os.path.realpath(folder))
    for name, protected in (
        ("home folder", os.path.expanduser("~")),
        ("scout folder", paths.ROOT),
        ("data folder (SCOUT_HOME)", paths.DATA),
    ):
        protected = Path(os.path.realpath(protected))
        if protected.is_relative_to(real):
            what = f"is the {name}" if protected == real else f"holds the {name}"
            raise ConfigError(
                f"{paths.CONFIG}: output.dir: {str(folder)!r} {what}; scout removes empty folders "
                "in the output folder, so give it a folder of its own"
            )
    return folder


if __name__ == "__main__":  # `make check-live` reads the port this way: prints it, or the reason on stderr
    import sys

    try:
        print(server_port())
    except ConfigError as err:
        print("FAIL " + " ".join(err.message.split()), file=sys.stderr)
        sys.exit(1)
