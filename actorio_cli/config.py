import json
import os
from dataclasses import dataclass, asdict
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_BASE_URL = "https://ai.actorio.com"
# Served everyone until 2026-12-16; now only for testing.
TEST_HOST = "clitest.actorio.com"
# The last day customers can use TEST_HOST, as announced to them by email.
TEST_HOST_LAST_DAY = "31 January 2027"



def is_test_site(base_url: str | None) -> bool:
    return bool(base_url) and urlsplit(base_url).hostname == TEST_HOST


DEFAULT_PATH = Path.home() / ".actorio" / "config.json"


@dataclass
class Config:
    base_url: str
    token: str
    token_label: str


def load_config() -> "Config | None":
    path = DEFAULT_PATH
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    return Config(**data)


def save_config(cfg: Config) -> None:
    path = DEFAULT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(cfg), indent=2))
    os.chmod(path, 0o600)
