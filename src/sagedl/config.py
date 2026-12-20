"""Configuration and local state paths for sagedl."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .errors import ConfigError

DEFAULT_OUTPUT_DIR = "~/Downloads/SageDocuments"
DEFAULT_FILENAME_TEMPLATE = "{period}_{type}.pdf"
LEGACY_FILENAME_TEMPLATE = "{period}-{date}_{type}.pdf"


@dataclass
class Config:
    base_url: str = ""
    username: str = ""
    output_dir: str = DEFAULT_OUTPUT_DIR
    filename_template: str = DEFAULT_FILENAME_TEMPLATE
    # Cloudflare clearance data captured from a real browser. Sage's API sits
    # behind Cloudflare, so these are sometimes needed for requests to pass.
    cloudflare_user_agent: str = ""
    cf_clearance: str = ""
    cf_bm: str = ""

    def output_path(self) -> Path:
        return Path(os.path.expanduser(self.output_dir)).resolve()

    def require_base_url(self) -> str:
        if not self.base_url:
            raise ConfigError(
                "base_url is not configured. Run 'sagedl import-har <file.har>' first."
            )
        return self.base_url.rstrip("/")


def config_dir() -> Path:
    env = os.environ.get("SAGEDL_CONFIG_DIR")
    if env:
        return Path(os.path.expanduser(env))
    xdg = os.environ.get("XDG_CONFIG_HOME")
    root = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return root / "sagedl"


def data_dir() -> Path:
    env = os.environ.get("SAGEDL_DATA_DIR")
    if env:
        return Path(os.path.expanduser(env))
    xdg = os.environ.get("XDG_DATA_HOME")
    root = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return root / "sagedl"


def config_path() -> Path:
    return config_dir() / "config.toml"


def session_path() -> Path:
    return config_dir() / "session.json"


def manifest_path() -> Path:
    return data_dir() / "manifest.db"


def load_config(path: Path | None = None) -> Config:
    path = path or config_path()
    if not path.exists():
        return Config()
    try:
        with path.open("rb") as fh:
            raw = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"Cannot read config {path}: {exc}") from exc

    cf = raw.get("cloudflare", {})
    if not isinstance(cf, dict):
        cf = {}
    filename_template = str(raw.get("filename_template", DEFAULT_FILENAME_TEMPLATE))
    if filename_template == LEGACY_FILENAME_TEMPLATE:
        # Migrate configs created before the creation date was removed from
        # the default filename template.
        filename_template = DEFAULT_FILENAME_TEMPLATE
    return Config(
        base_url=str(raw.get("base_url", "")),
        username=str(raw.get("username", "")),
        output_dir=str(raw.get("output_dir", DEFAULT_OUTPUT_DIR)),
        filename_template=filename_template,
        cloudflare_user_agent=str(cf.get("user_agent", "")),
        cf_clearance=str(cf.get("cf_clearance", "")),
        cf_bm=str(cf.get("cf_bm", "")),
    )


def _toml_string(value: str) -> str:
    # JSON string escaping is valid TOML basic-string escaping.
    import json

    return json.dumps(value)


def save_config(config: Config, path: Path | None = None) -> None:
    path = path or config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    content = "\n".join(
        [
            f"base_url = {_toml_string(config.base_url)}",
            f"username = {_toml_string(config.username)}",
            f"output_dir = {_toml_string(config.output_dir)}",
            f"filename_template = {_toml_string(config.filename_template)}",
            "",
            "[cloudflare]",
            f"user_agent = {_toml_string(config.cloudflare_user_agent)}",
            f"cf_clearance = {_toml_string(config.cf_clearance)}",
            f"cf_bm = {_toml_string(config.cf_bm)}",
            "",
        ]
    )
    tmp = path.with_suffix(".toml.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
